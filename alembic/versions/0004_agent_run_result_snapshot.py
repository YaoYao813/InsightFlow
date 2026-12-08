"""Store a bounded report snapshot on agent runs for deterministic exports.

Revision ID: 0004_agent_run_result_snapshot
Revises: 0003_rag_knowledge_base
Create Date: 2026-12-07
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0004_agent_run_result_snapshot"
down_revision = "0003_rag_knowledge_base"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {column["name"] for column in inspector.get_columns("agent_run")}
    if "result_snapshot" not in columns:
        op.add_column(
            "agent_run",
            sa.Column("result_snapshot", postgresql.JSONB(), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {column["name"] for column in inspector.get_columns("agent_run")}
    if "result_snapshot" in columns:
        op.drop_column("agent_run", "result_snapshot")
