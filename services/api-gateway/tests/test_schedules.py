"""Schedule authorization, validation and PostgreSQL claim semantics."""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from moiraweave_shared.control_plane import connect_postgres_control_plane, utc_now_iso

from app.config import get_settings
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


async def test_schedule_overview_requires_admin_login(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOIRA_API_KEYS", "local-test-key:testuser:admin")
    get_settings.cache_clear()
    assert (await client.get("/v1/schedules")).status_code == 401
    result = await client.get(
        "/v1/schedules", headers={"Authorization": "Bearer local-test-key"}
    )
    assert result.status_code == 403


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
        overview = "/v1/schedules"
        assert (await auth_client.post(path + "/pause")).status_code == 409
        other = str(uuid4())
        await db.create_agent_session(
            other, "timer", "other", metadata={}, created_at=utc_now_iso()
        )
        await db.pool.execute(
            """INSERT INTO session_schedules
            (session_id,revision,message,next_at,state)
            VALUES ($1,$2,'private',now(),'paused')""",
            other,
            uuid4(),
        )
        items = (await auth_client.get(overview + "?state=paused&agent=TIM")).json()
        assert [item["session_id"] for item in items] == [sid]
        assert items[0]["needs_attention"] is False
        for suffix in (
            "?agent=missing",
            "?state=active",
            "?offset=1",
            "?state=attention",
        ):
            assert (await auth_client.get(overview + suffix)).json() == []
        assert (await auth_client.get(overview + "?limit=101")).status_code == 422
        await db.pool.execute(
            "UPDATE session_schedules SET state='dispatching',last_at=now() WHERE session_id=$1",
            sid,
        )
        assert (await auth_client.get(overview + "?state=attention")).json() == []
        await db.pool.execute(
            "UPDATE session_schedules SET last_at=now()-interval '6 minutes' WHERE session_id=$1",
            sid,
        )
        assert (await auth_client.get(overview + "?state=attention")).json()[0][
            "state"
        ] == "dispatching"
        assert (await auth_client.post(path + "/pause")).status_code == 409
        await auth_client.put(path, json=body)
        await auth_client.post(path + "/pause")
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
        items = (await auth_client.get(overview)).json()
        assert items[0]["last_run_id"] == result["last_run_id"]
        assert items[0]["last_run_status"] == "queued"
        await db.pool.execute(
            "UPDATE runs SET status='failed' WHERE run_id=$1", result["last_run_id"]
        )
        assert (await auth_client.get(overview + "?state=attention")).json()[0][
            "state"
        ] == "active"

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
        assert (await auth_client.get(overview + "?state=attention")).json()[0][
            "state"
        ] == "failed"
        assert len(await db.list_agent_messages(sid)) == 2
        assert (await auth_client.delete(path)).status_code == 200
        assert (await auth_client.get(path)).json() is None
    finally:
        await db.close()
