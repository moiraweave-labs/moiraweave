"""One persistent timer per agent session."""

from alembic import op

revision = "20261214_0002"
down_revision = "20260612_0001"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE session_schedules (
            session_id uuid PRIMARY KEY REFERENCES agent_sessions(session_id) ON DELETE CASCADE,
            revision uuid NOT NULL,
            message text NOT NULL,
            next_at timestamptz NOT NULL,
            every_minutes integer CHECK (every_minutes BETWEEN 1 AND 525600),
            state text NOT NULL CHECK (state IN ('active','paused','completed','failed','dispatching')),
            last_run_id uuid,
            last_at timestamptz
        )
    """)
    op.execute(
        "CREATE INDEX schedules_due_idx ON session_schedules(next_at) WHERE state='active'"
    )


def downgrade() -> None:
    op.drop_table("session_schedules")
