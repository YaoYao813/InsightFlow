"""RAG documents and chunks.

Idempotent because the initial revision materializes live metadata.

Revision ID: 0003_rag_knowledge_base
Revises: 0002_security_hardening
Create Date: 2026-11-28
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0003_rag_knowledge_base"
down_revision = "0002_security_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "rag_document" not in tables:
        op.create_table(
            "rag_document",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("source_type", sa.String(32), nullable=False),
            sa.Column("source_id", sa.String(128), nullable=False),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("data_source_id", sa.Uuid(), nullable=True),
            sa.Column("access_roles", postgresql.JSONB(), nullable=False),
            sa.Column("version", sa.String(16), nullable=False, server_default="v1"),
            sa.Column("content_hash", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["data_source_id"], ["data_source.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "source_type", "source_id", "version", name="uq_rag_document_source"
            ),
        )
    if "rag_chunk" not in tables:
        op.create_table(
            "rag_chunk",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("document_id", sa.Uuid(), nullable=False),
            sa.Column("ordinal", sa.Integer(), nullable=False),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("token_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("metadata", postgresql.JSONB(), nullable=True),
            sa.Column("content_hash", sa.String(64), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
            sa.ForeignKeyConstraint(["document_id"], ["rag_document.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("document_id", "ordinal", name="uq_rag_chunk_ordinal"),
        )
        op.create_index("idx_rag_chunk_document", "rag_chunk", ["document_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "rag_chunk" in tables:
        op.drop_index("idx_rag_chunk_document", table_name="rag_chunk")
        op.drop_table("rag_chunk")
    if "rag_document" in tables:
        op.drop_table("rag_document")
