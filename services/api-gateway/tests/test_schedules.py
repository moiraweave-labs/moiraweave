"""Schedule authorization, validation and PostgreSQL claim semantics."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from moiraweave_shared.control_plane import connect_postgres_control_plane, utc_now_iso

from app.routes.schedules import dispatch_one

if TYPE_CHECKING:
    from fastapi import FastAPI
    from httpx import AsyncClient
    from moiraweave_shared.control_plane import InMemoryControlPlaneRepository


async def test_schedule_validation_and_ownership(
    auth_client: AsyncClient, control_plane: InMemoryControlPlaneRepository
) -> None:
    sid = str(uuid4())
    await control_plane.create_agent_session(
        sid, "example", "somebody-else", metadata={}, created_at=utc_now_iso()
    )
    path = f"/v1/agents/example/sessions/{sid}/schedule"
    body = {"message": "hello", "next_at": "2037-01-01T10:00:00Z"}
    for change in (
        {"message": " "},
        {"next_at": "2037-01-01T10:00:00"},
        {"every_minutes": 0},
    ):
        assert (await auth_client.put(path, json={**body, **change})).status_code == 422
    assert (await auth_client.put(path, json=body)).status_code == 403
    assert (await auth_client.delete(path)).status_code == 403


@pytest.mark.skipif(
    os.getenv("MOIRAWEAVE_POSTGRES_MIGRATION_DSN_IS_DISPOSABLE") != "1"
    or not os.getenv("MOIRAWEAVE_POSTGRES_MIGRATION_DSN"),
    reason="requires disposable PostgreSQL",
)
async def test_real_schedules(auth_client: AsyncClient, api_app: FastAPI) -> None:
    dsn = os.environ["MOIRAWEAVE_POSTGRES_MIGRATION_DSN"]
    db = await connect_postgres_control_plane(dsn)
    api_app.state.control_plane = db
    try:
        await db.upsert_user("testuser", "unused", "admin", "tests")
        await auth_client.post(
            "/v1/workloads",
            json={
                "metadata": {"name": "timer"},
                "spec": {"type": "agent-service", "image": "test"},
            },
        )
        session = await auth_client.post("/v1/agents/timer/sessions", json={})
        sid = session.json()["session_id"]
        path = f"/v1/agents/timer/sessions/{sid}/schedule"
        body = {
            "message": "check",
            "next_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
            "every_minutes": 60,
        }
        assert (await auth_client.put(path, json=body)).status_code == 200
        assert (await auth_client.post(path + "/pause")).json()["state"] == "paused"
        due = "UPDATE session_schedules SET next_at=now()-interval '25 hours' WHERE session_id=$1"
        await db.pool.execute(due, sid)
        assert not await dispatch_one(api_app)
        assert (await auth_client.put(path, json=body)).status_code == 200
        await db.pool.execute(due, sid)
        assert (
            sum(await asyncio.gather(*(dispatch_one(api_app) for _ in range(4)))) == 1
        )
        await db.close()
        db = await connect_postgres_control_plane(dsn)
        api_app.state.control_plane = db
        assert not await dispatch_one(api_app)
        result = (await auth_client.get(path)).json()
        assert result["state"] == "active" and result["last_run_id"]
        assert len(await db.list_agent_messages(sid)) == 1
        assert (
            await auth_client.put(path, json={**body, "every_minutes": None})
        ).status_code == 200
        await db.pool.execute(due, sid)
        assert await dispatch_one(api_app)
        assert (await auth_client.get(path)).json()["state"] == "completed"
        assert not await dispatch_one(api_app)
        await auth_client.put(path, json=body)
        await db.pool.execute(due, sid)
        await db.update_user("testuser", role="viewer")
        assert await dispatch_one(api_app)
        assert (await auth_client.get(path)).json()["state"] == "failed"
        assert len(await db.list_agent_messages(sid)) == 2
        assert (await auth_client.delete(path)).status_code == 200
        assert (await auth_client.get(path)).json() is None
    finally:
        await db.close()
