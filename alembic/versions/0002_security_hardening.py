"""Security hardening: role flags and role-data-source grants.

The initial revision materializes live metadata, so this revision must be
idempotent: on a fresh database 0001 may already have created these objects.

Revision ID: 0002_security_hardening
Revises: 0001_initial
Create Date: 2026-11-28
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0002_security_hardening"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

_ROLE_FLAGS = {
    "enforce_rls": sa.Column(
        "enforce_rls", sa.Boolean(), nullable=False, server_default=sa.false()
    ),
    "enforce_masking": sa.Column(
        "enforce_masking", sa.Boolean(), nullable=False, server_default=sa.false()
    ),
    "bypass_rls": sa.Column("bypass_rls", sa.Boolean(), nullable=False, server_default=sa.false()),
    "bypass_masking": sa.Column(
        "bypass_masking", sa.Boolean(), nullable=False, server_default=sa.false()
    ),
}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {column["name"] for column in inspector.get_columns("role")}
    for name, column in _ROLE_FLAGS.items():
        if name not in columns:
            op.add_column("role", column)

    tables = set(inspector.get_table_names())
    if "role_data_source" not in tables:
        op.create_table(
            "role_data_source",
            sa.Column("role_id", sa.Uuid(), nullable=False),
            sa.Column("data_source_id", sa.Uuid(), nullable=False),
            sa.Column("can_query", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["role_id"], ["role.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["data_source_id"], ["data_source.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("role_id", "data_source_id"),
        )
        op.create_index("idx_role_data_source_source", "role_data_source", ["data_source_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "role_data_source" in tables:
        op.drop_index("idx_role_data_source_source", table_name="role_data_source")
        op.drop_table("role_data_source")
    columns = {column["name"] for column in inspector.get_columns("role")}
    for name in _ROLE_FLAGS:
        if name in columns:
            op.drop_column("role", name)
