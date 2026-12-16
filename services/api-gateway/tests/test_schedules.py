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
    assert (
        await auth_client.post(path + "/resume", json={"next_at": body["next_at"]})
    ).status_code == 403


@pytest.mark.parametrize("endpoint", ["/v1/schedules", "/v1/schedules/attention"])
async def test_schedule_overview_requires_admin_login(
    endpoint: str, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOIRA_API_KEYS", "local-test-key:testuser:admin")
    get_settings.cache_clear()
    assert (await client.get(endpoint)).status_code == 401
    result = await client.get(
        endpoint, headers={"Authorization": "Bearer local-test-key"}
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
        resume = path + "/resume"
        restart = {"next_at": (datetime.now(UTC) + timedelta(days=2)).isoformat()}
        assert (await auth_client.post(resume, json=restart)).status_code == 404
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

        async def check_alert(reason: str | None) -> None:
            summary = await auth_client.get(overview + "/attention")
            assert summary.json() == {"count": int(reason is not None)}
            alerts = (await auth_client.get(overview + "?state=attention")).json()
            assert [item["attention_reason"] for item in alerts] == (
                [reason] if reason else []
            )

        await db.pool.execute(
            "UPDATE session_schedules SET state='failed' WHERE session_id=$1", other
        )
        await check_alert(None)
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
        await check_alert("dispatch_stalled")
        assert (await auth_client.post(path + "/pause")).status_code == 409
        await auth_client.put(path, json=body)
        await auth_client.post(path + "/pause")
        due = "UPDATE session_schedules SET next_at=now()-interval '25 hours' WHERE session_id=$1"
        await db.pool.execute(due, sid)
        await check_alert(None)
        assert not await dispatch_one(api_app)
        for invalid in (
            {"next_at": "2000-01-01T00:00:00Z"},
            {"next_at": "2037-01-01T00:00:00"},
            {**restart, "message": "replace"},
        ):
            assert (await auth_client.post(resume, json=invalid)).status_code == 422
        results = await asyncio.gather(
            *(auth_client.post(resume, json=restart) for _ in range(2))
        )
        assert sorted(r.status_code for r in results) == [200, 409]
        assert next(r.json() for r in results if r.status_code == 200) == {
            "state": "active",
            **restart,
        }
        assert not await dispatch_one(api_app)
        current = (await auth_client.get(path)).json()
        assert current["message"] == body["message"] and current["every_minutes"] == 60
        assert datetime.fromisoformat(current["next_at"]) == datetime.fromisoformat(
            restart["next_at"]
        )
        await db.pool.execute(due, sid)
        await check_alert("overdue")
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
        await check_alert(None)
        await db.pool.execute(
            "UPDATE runs SET created_at=now()-interval '6 minutes' WHERE run_id=$1",
            result["last_run_id"],
        )
        await check_alert("queue_stalled")
        await db.pool.execute(
            "UPDATE runs SET status='running' WHERE run_id=$1", result["last_run_id"]
        )
        await check_alert(None)
        await db.pool.execute(
            "UPDATE runs SET status='lost' WHERE run_id=$1", result["last_run_id"]
        )
        await check_alert("run_lost")
        await db.pool.execute(
            "UPDATE runs SET status='failed' WHERE run_id=$1", result["last_run_id"]
        )
        await check_alert("run_failed")
        await db.pool.execute(due, sid)
        await check_alert("overdue")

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
        await check_alert("dispatch_failed")
        assert len(await db.list_agent_messages(sid)) == 2
        assert (await auth_client.delete(path)).status_code == 200
        assert (await auth_client.get(path)).json() is None
        await check_alert(None)
    finally:
        await db.close()
