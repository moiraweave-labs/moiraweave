"""Private reference material for model conversations."""

from alembic import op

revision = "20261216_0003"
down_revision = "20261214_0002"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE session_documents (
            session_id uuid PRIMARY KEY REFERENCES agent_sessions(session_id) ON DELETE CASCADE,
            document jsonb NOT NULL
        )
    """)


def downgrade() -> None:
    op.drop_table("session_documents")
