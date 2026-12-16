"""Postgres-backed scheduled messages for administrator-owned sessions."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.config import get_settings
from app.dependencies.auth import AdminUser  # noqa: TC001
from app.dependencies.control_plane import ControlPlane  # noqa: TC001
from app.models.auth import TokenData
from app.models.workloads import AgentMessageRequest
from app.routes.workloads import _audit, _authorize_agent_session, post_agent_message

if TYPE_CHECKING:
    from fastapi import FastAPI

router = APIRouter(tags=["schedules"])
SESSION_PATH = "/v1/agents/{name}/sessions/{session_id}/schedule"
log = logging.getLogger(__name__)


class ResumeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    next_at: AwareDatetime


class ScheduleInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    message: str = Field(min_length=1, max_length=8000)
    next_at: AwareDatetime
    every_minutes: int | None = Field(default=None, ge=1, le=525600)


class Schedule(ScheduleInput):
    state: str
    last_run_id: UUID | None
    last_at: datetime | None


class ScheduleOverview(Schedule):
    agent_name: str
    session_id: UUID
    last_run_status: str | None
    needs_attention: bool
    attention_reason: (
        Literal[
            "dispatch_failed",
            "dispatch_stalled",
            "overdue",
            "queue_stalled",
            "run_failed",
            "run_lost",
        ]
        | None
    )


# Use the same priority and ownership rules for the badge and the detailed list.
# A single schedule may have a failed previous run and a late next delivery.
_OWNED = """
    WITH owned AS (
        SELECT s.session_id, a.agent_name, s.message, s.next_at, s.every_minutes,
               s.state, s.last_at, s.last_run_id, r.status AS last_run_status,
               CASE
                 WHEN s.state = 'failed' THEN 'dispatch_failed'
                 WHEN s.state = 'dispatching' AND
                      (s.last_at IS NULL OR s.last_at < now() - interval '5 minutes')
                      THEN 'dispatch_stalled'
                 WHEN s.state = 'active' AND s.next_at < now() - interval '5 minutes'
                      THEN 'overdue'
                 WHEN r.status = 'queued' AND r.created_at < now() - interval '5 minutes'
                      THEN 'queue_stalled'
                 WHEN r.status = 'failed' THEN 'run_failed'
                 WHEN r.status = 'lost' THEN 'run_lost'
               END AS attention_reason
        FROM session_schedules s
        JOIN agent_sessions a ON a.session_id = s.session_id
        LEFT JOIN runs r ON r.run_id = s.last_run_id AND r.session_id = s.session_id
        WHERE a.user_subject = $1
    )
"""


@router.get("/v1/schedules/attention")
async def schedule_attention(request: Request, user: AdminUser) -> dict[str, int]:
    """Count personal incidents without returning prompts or run details."""
    if user.api_key_id:
        raise HTTPException(403, "Use an administrator login.")
    count = await request.app.state.control_plane.pool.fetchval(
        _OWNED + "SELECT count(attention_reason) FROM owned", user.subject
    )
    return {"count": count}


@router.get("/v1/schedules")
async def list_schedules(
    request: Request,
    user: AdminUser,
    state: Literal[
        "all", "active", "paused", "failed", "dispatching", "completed", "attention"
    ] = "all",
    agent: str = Query("", max_length=120),
    limit: int = Query(25, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> list[ScheduleOverview]:
    """List only the signed-in administrator's own scheduled conversations."""
    if user.api_key_id:
        raise HTTPException(403, "Use an administrator login.")
    rows = await request.app.state.control_plane.pool.fetch(
        _OWNED
        + """
        SELECT *, attention_reason IS NOT NULL AS needs_attention FROM owned
        WHERE strpos(lower(agent_name), lower($2)) > 0
          AND ($3 = 'all' OR state = $3 OR ($3 = 'attention' AND attention_reason IS NOT NULL))
        ORDER BY needs_attention DESC, (state = 'active') DESC,
                 CASE WHEN state = 'active' THEN next_at END ASC,
                 last_at DESC NULLS LAST, session_id
        LIMIT $4 OFFSET $5
        """,
        user.subject,
        agent.strip(),
        state,
        limit,
        offset,
    )
    return [ScheduleOverview.model_validate(dict(row)) for row in rows]


async def authorize(
    name: str, session_id: UUID, plane: ControlPlane, user: AdminUser
) -> None:
    session = await _authorize_agent_session(name, str(session_id), plane, user)
    if user.api_key_id or session.user != user.subject:
        raise HTTPException(403, "Use an administrator login and your own session.")


@router.get(SESSION_PATH)
async def get_schedule(
    name: str, session_id: UUID, request: Request, plane: ControlPlane, user: AdminUser
) -> Schedule | None:
    await authorize(name, session_id, plane, user)
    row = await request.app.state.control_plane.pool.fetchrow(
        "SELECT * FROM session_schedules WHERE session_id=$1", session_id
    )
    return schedule(row) if row else None


def schedule(row: Any) -> Schedule:
    return Schedule.model_validate({key: row[key] for key in Schedule.model_fields})


@router.put(SESSION_PATH)
async def save_schedule(
    name: str,
    session_id: UUID,
    body: ScheduleInput,
    request: Request,
    plane: ControlPlane,
    user: AdminUser,
) -> Schedule:
    await authorize(name, session_id, plane, user)
    if body.next_at <= datetime.now(UTC):
        raise HTTPException(422, "Choose a future start time.")
    row = await request.app.state.control_plane.pool.fetchrow(
        """
        INSERT INTO session_schedules(session_id, revision, message, next_at, every_minutes, state)
        VALUES ($1,$2,$3,$4,$5,'active')
        ON CONFLICT (session_id) DO UPDATE SET revision=EXCLUDED.revision,
            message=EXCLUDED.message, next_at=EXCLUDED.next_at,
            every_minutes=EXCLUDED.every_minutes, state='active'
        RETURNING *
    """,
        session_id,
        uuid4(),
        body.message,
        body.next_at,
        body.every_minutes,
    )
    await _audit(plane, user, "schedule.saved", "agent_session", str(session_id))
    return schedule(row)


@router.post(SESSION_PATH + "/pause")
async def pause_schedule(
    name: str, session_id: UUID, request: Request, plane: ControlPlane, user: AdminUser
) -> Schedule:
    await authorize(name, session_id, plane, user)
    row = await request.app.state.control_plane.pool.fetchrow(
        """UPDATE session_schedules SET state='paused', revision=$2
        WHERE session_id=$1 AND state='active' RETURNING *""",
        session_id,
        uuid4(),
    )
    if not row:
        if not await request.app.state.control_plane.pool.fetchval(
            "SELECT 1 FROM session_schedules WHERE session_id=$1", session_id
        ):
            raise HTTPException(404, "Schedule not found.")
        raise HTTPException(409, "Schedule is no longer active. Refresh and try again.")
    await _audit(plane, user, "schedule.paused", "agent_session", str(session_id))
    return schedule(row)


@router.post(SESSION_PATH + "/resume")
async def resume_schedule(
    name: str,
    session_id: UUID,
    body: ResumeInput,
    request: Request,
    plane: ControlPlane,
    user: AdminUser,
) -> dict[str, str]:
    await authorize(name, session_id, plane, user)
    if body.next_at <= datetime.now(UTC):
        raise HTTPException(422, "Choose a future start time.")
    pool = request.app.state.control_plane.pool
    resumed = await pool.fetchval(
        """UPDATE session_schedules SET state='active', revision=$2, next_at=$3
        WHERE session_id=$1 AND state='paused' AND $3 > clock_timestamp()
        RETURNING next_at""",
        session_id,
        uuid4(),
        body.next_at,
    )
    if not resumed:
        if not await pool.fetchval(
            "SELECT 1 FROM session_schedules WHERE session_id=$1", session_id
        ):
            raise HTTPException(404, "Schedule not found.")
        raise HTTPException(
            409, "Refresh the schedule and choose a future time for a paused delivery."
        )
    await _audit(plane, user, "schedule.resumed", "agent_session", str(session_id))
    return {"state": "active", "next_at": resumed.isoformat()}


@router.delete(SESSION_PATH)
async def delete_schedule(
    name: str, session_id: UUID, request: Request, plane: ControlPlane, user: AdminUser
) -> None:
    await authorize(name, session_id, plane, user)
    await request.app.state.control_plane.pool.execute(
        "DELETE FROM session_schedules WHERE session_id=$1", session_id
    )
    await _audit(plane, user, "schedule.deleted", "agent_session", str(session_id))


# Commit the claim before enqueueing. An interrupted dispatch needs explicit
# rescheduling, so a gateway restart cannot repeat a possibly delivered message.
CLAIM = """
    WITH due AS (
        SELECT session_id FROM session_schedules
        WHERE state='active' AND next_at<=now()
        ORDER BY next_at LIMIT 1 FOR UPDATE SKIP LOCKED
    )
    UPDATE session_schedules s SET state='dispatching', last_at=now()
    FROM due, agent_sessions a
    WHERE s.session_id=due.session_id AND a.session_id=s.session_id
    RETURNING s.*, a.agent_name, a.user_subject, a.status
"""


async def dispatch_one(app: FastAPI) -> bool:
    plane = app.state.control_plane
    row = await plane.pool.fetchrow(CLAIM)
    if not row:
        return False
    subject = row["user_subject"]
    session_id = str(row["session_id"])
    try:
        user = await plane.get_user(subject)
        settings = get_settings()
        authorized = (
            (user.role == "admin" and user.disabled_at is None)
            if user
            else (
                settings.demo_auth_enabled
                and subject == settings.demo_username
                and settings.demo_role == "admin"
            )
        )
        if not authorized or row["status"] != "active":
            raise ValueError("Inactive session or administrator")
        response = await post_agent_message(
            row["agent_name"],
            session_id,
            AgentMessageRequest(
                message=row["message"],
                context={"scheduled_for": row["next_at"].isoformat()},
            ),
            app.state.redis,
            plane,
            TokenData(subject=subject, role="admin"),
        )
    except Exception:
        log.exception("Scheduled message failed for session %s", session_id)
        await plane.pool.execute(
            "UPDATE session_schedules SET state='failed' WHERE revision=$1 AND session_id=$2",
            row["revision"],
            row["session_id"],
        )
    else:
        await plane.pool.execute(
            """
            UPDATE session_schedules SET last_run_id=$3,
              state=CASE WHEN every_minutes IS NULL THEN 'completed' ELSE 'active' END,
              next_at=CASE WHEN every_minutes IS NULL THEN next_at ELSE
                next_at + (floor(extract(epoch FROM now()-next_at)/(60*every_minutes))+1)
                    * make_interval(mins=>every_minutes) END
            WHERE revision=$1 AND session_id=$2
        """,
            row["revision"],
            row["session_id"],
            UUID(response.run_id),
        )
    return True


async def run_scheduler(app: FastAPI) -> None:
    while True:
        try:
            if await dispatch_one(app):
                continue
        except Exception:
            log.exception("Schedule polling failed")
        await asyncio.sleep(5)
