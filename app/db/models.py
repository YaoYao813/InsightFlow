"""SQLAlchemy 2 models for the PostgreSQL metadata layer (DATABASE.md §3).

Types stay dialect-agnostic so unit/integration tests can run on SQLite while
production migrations target PostgreSQL (JSONB / UUID / TIMESTAMPTZ).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JSONType = JSON().with_variant(JSONB(), "postgresql")
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    """Timezone-aware UTC timestamp (business display uses Asia/Shanghai)."""
    from datetime import UTC

    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Declarative base with stable constraint names for Alembic."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UUIDPrimaryKeyMixin:
    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)


class CreatedAtMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )


class TimestampMixin(CreatedAtMixin):
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
        server_default=func.now(),
    )


# ---------------------------------------------------------------------------
# Users & permissions
# ---------------------------------------------------------------------------


class AppUser(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "app_user"
    __table_args__ = (Index("idx_app_user_status", "status"),)

    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")


class Role(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "role"

    name: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    scopes: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    enforce_rls: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    enforce_masking: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bypass_rls: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bypass_masking: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class UserRole(Base):
    __tablename__ = "user_role"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    role_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("role.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )


class RoleDataSource(Base):
    """Explicit role -> data source grant (default deny)."""

    __tablename__ = "role_data_source"
    __table_args__ = (Index("idx_role_data_source_source", "data_source_id"),)

    role_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("role.id", ondelete="CASCADE"), primary_key=True
    )
    data_source_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("data_source.id", ondelete="CASCADE"), primary_key=True
    )
    can_query: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=func.now()
    )


class RlsPolicy(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "rls_policy"

    role_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("role.id", ondelete="CASCADE")
    )
    data_source_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("data_source.id", ondelete="CASCADE")
    )
    table_name: Mapped[str] = mapped_column(String(128), nullable=False)
    filter_expression: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ColumnMaskPolicy(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "column_mask_policy"

    role_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("role.id", ondelete="CASCADE")
    )
    column_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("column_catalog.id", ondelete="CASCADE"), nullable=False
    )
    mask_type: Mapped[str] = mapped_column(String(16), nullable=False)
    config: Mapped[dict[str, Any] | None] = mapped_column(JSONType)


# ---------------------------------------------------------------------------
# Data sources & schema catalog
# ---------------------------------------------------------------------------


class DataSource(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "data_source"

    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    type: Mapped[str] = mapped_column(String(16), nullable=False)
    dialect: Mapped[str] = mapped_column(String(16), nullable=False)
    connection_secret_ref: Mapped[str] = mapped_column(String(255), nullable=False)
    is_read_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")


class TableCatalog(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "table_catalog"
    __table_args__ = (
        UniqueConstraint("data_source_id", "schema_name", "table_name", name="uq_table_catalog"),
    )

    data_source_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("data_source.id", ondelete="CASCADE"), nullable=False
    )
    schema_name: Mapped[str] = mapped_column(String(64), nullable=False, default="main")
    table_name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    row_count_estimate: Mapped[int | None] = mapped_column(BigInteger)


class ColumnCatalog(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "column_catalog"
    __table_args__ = (UniqueConstraint("table_id", "column_name", name="uq_column_catalog"),)

    table_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("table_catalog.id", ondelete="CASCADE"), nullable=False
    )
    column_name: Mapped[str] = mapped_column(String(128), nullable=False)
    data_type: Mapped[str] = mapped_column(String(64), nullable=False)
    nullable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_pii: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


# ---------------------------------------------------------------------------
# Semantic layer
# ---------------------------------------------------------------------------


class MetricDefinition(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "metric_definition"

    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    sql_expression: Mapped[str] = mapped_column(Text, nullable=False)
    source_table: Mapped[str] = mapped_column(String(128), nullable=False)
    default_time_column: Mapped[str | None] = mapped_column(String(64))
    owner: Mapped[str | None] = mapped_column(String(64))
    access_roles: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class MetricDimension(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "metric_dimension"
    __table_args__ = (UniqueConstraint("metric_id", "dimension_name", name="uq_metric_dimension"),)

    metric_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("metric_definition.id", ondelete="CASCADE"), nullable=False
    )
    dimension_name: Mapped[str] = mapped_column(String(64), nullable=False)
    column_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)


class GlossaryTerm(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "glossary_term"

    term: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    synonyms: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    definition: Mapped[str] = mapped_column(Text, nullable=False)
    examples: Mapped[str | None] = mapped_column(Text)
    owner: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="approved")


class JoinRelation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "join_relation"

    left_table: Mapped[str] = mapped_column(String(128), nullable=False)
    right_table: Mapped[str] = mapped_column(String(128), nullable=False)
    join_type: Mapped[str] = mapped_column(String(16), nullable=False, default="inner")
    condition: Mapped[str] = mapped_column(Text, nullable=False)
    cardinality: Mapped[str | None] = mapped_column(String(16))
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    description: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------------------
# Conversations & run traces
# ---------------------------------------------------------------------------


class Conversation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "conversation"
    __table_args__ = (Index("idx_conversation_user", "user_id", "last_message_at"),)

    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    title: Mapped[str | None] = mapped_column(String(255))
    data_source_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("data_source.id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Message(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "message"
    __table_args__ = (Index("idx_message_conversation", "conversation_id", "created_at"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversation.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tool_calls: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONType)
    tool_call_id: Mapped[str | None] = mapped_column(String(128))
    tokens: Mapped[int | None] = mapped_column(Integer)


class AgentRun(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "agent_run"
    __table_args__ = (
        Index("idx_agent_run_user", "user_id", "created_at"),
        Index("idx_agent_run_status", "status"),
    )

    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("conversation.id", ondelete="SET NULL")
    )
    request_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    question: Mapped[str] = mapped_column(Text, nullable=False)
    intent: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    model: Mapped[str | None] = mapped_column(String(64))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    step_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    replan_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    answer: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    result_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSONType)


class ToolCall(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "tool_call"
    __table_args__ = (Index("idx_tool_call_run", "agent_run_id"),)

    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("agent_run.id", ondelete="CASCADE")
    )
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    arguments: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    result_summary: Mapped[str | None] = mapped_column(Text)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    error: Mapped[str | None] = mapped_column(Text)
    latency_ms: Mapped[int | None] = mapped_column(Integer)


class QueryAudit(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    """Append-only audit record. Application code must never UPDATE/DELETE."""

    __tablename__ = "query_audit"
    __table_args__ = (
        Index("idx_query_audit_user", "user_id", "created_at"),
        Index("idx_query_audit_status", "status"),
        Index("idx_query_audit_hash", "sql_hash"),
    )

    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("agent_run.id", ondelete="SET NULL")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    data_source_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("data_source.id", ondelete="SET NULL")
    )
    question: Mapped[str | None] = mapped_column(Text)
    sql_text: Mapped[str] = mapped_column(Text, nullable=False)
    sql_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    tables: Mapped[list[str] | None] = mapped_column(JSONType)
    row_count: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    block_reason: Mapped[str | None] = mapped_column(Text)
    result_preview: Mapped[str | None] = mapped_column(Text)


# ---------------------------------------------------------------------------
# Memory
# ---------------------------------------------------------------------------


class MemoryItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "memory_item"
    __table_args__ = (Index("idx_memory_scope", "scope", "owner_user_id", "status"),)

    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="CASCADE")
    )
    org_id: Mapped[str | None] = mapped_column(String(64))
    memory_type: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_ref: Mapped[str | None] = mapped_column(String(255))
    source: Mapped[str | None] = mapped_column(String(64))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(3, 2), default=Decimal("1.00"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MemoryCandidate(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "memory_candidate"

    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="CASCADE")
    )
    memory_type: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("agent_run.id", ondelete="SET NULL")
    )
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------------------------------------------------------------------------
# RAG knowledge base
# ---------------------------------------------------------------------------


class RagDocument(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "rag_document"
    __table_args__ = (
        UniqueConstraint("source_type", "source_id", "version", name="uq_rag_document_source"),
    )

    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    data_source_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("data_source.id", ondelete="SET NULL")
    )
    access_roles: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)
    version: Mapped[str] = mapped_column(String(16), nullable=False, default="v1")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class RagChunk(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "rag_chunk"
    __table_args__ = (
        UniqueConstraint("document_id", "ordinal", name="uq_rag_chunk_ordinal"),
        Index("idx_rag_chunk_document", "document_id"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("rag_document.id", ondelete="CASCADE"), nullable=False
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_metadata: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSONType)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


class EvalSuite(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "eval_suite"

    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    version: Mapped[str] = mapped_column(String(16), nullable=False, default="v1")
    case_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class EvalCase(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "eval_case"
    __table_args__ = (UniqueConstraint("suite_id", "case_key", name="uq_eval_case"),)

    suite_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("eval_suite.id", ondelete="CASCADE"), nullable=False
    )
    case_key: Mapped[str] = mapped_column(String(64), nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    expected_sql: Mapped[str | None] = mapped_column(Text)
    expected_result: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSONType)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    difficulty: Mapped[str | None] = mapped_column(String(16))
    required_role: Mapped[str | None] = mapped_column(String(32))
    tags: Mapped[list[str]] = mapped_column(JSONType, nullable=False, default=list)


class EvalRun(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "eval_run"

    suite_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("eval_suite.id", ondelete="CASCADE"), nullable=False
    )
    model: Mapped[str | None] = mapped_column(String(64))
    prompt_version: Mapped[str | None] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="running")
    total_cases: Mapped[int | None] = mapped_column(Integer)
    passed_cases: Mapped[int | None] = mapped_column(Integer)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONType)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )


class EvalResult(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "eval_result"
    __table_args__ = (Index("idx_eval_result_run", "eval_run_id"),)

    eval_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("eval_run.id", ondelete="CASCADE"), nullable=False
    )
    case_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("eval_case.id", ondelete="SET NULL")
    )
    generated_sql: Mapped[str | None] = mapped_column(Text)
    execution_ok: Mapped[bool | None] = mapped_column(Boolean)
    result_match: Mapped[bool | None] = mapped_column(Boolean)
    score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    failure_category: Mapped[str | None] = mapped_column(String(32))
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    trace: Mapped[dict[str, Any] | None] = mapped_column(JSONType)


# ---------------------------------------------------------------------------
# Feedback
# ---------------------------------------------------------------------------


class UserFeedback(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "user_feedback"

    message_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("message.id", ondelete="CASCADE")
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL")
    )
    rating: Mapped[int | None] = mapped_column(SmallInteger)
    comment: Mapped[str | None] = mapped_column(Text)
