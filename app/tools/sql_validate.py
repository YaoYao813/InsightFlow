"""sql_validate tool: deterministic governance without execution."""

from __future__ import annotations

from pydantic import Field

from app.core.errors import SqlGuardError
from app.core.schemas import BaseSchema
from app.sql.guard import GuardPolicy, validate_sql
from app.tools.registry import ToolContext, ToolSpec


class SqlValidateArgs(BaseSchema):
    sql: str = Field(min_length=1, max_length=20_000)


class SqlValidateResult(BaseSchema):
    valid: bool
    normalized_sql: str | None = None
    tables: list[str] = Field(default_factory=list)
    limit_applied: int | None = None
    reason: str | None = None


class SqlValidateTool:
    spec = ToolSpec(
        name="sql_validate",
        description="Validate SQL against deterministic governance rules",
        required_scopes=["chat:ask"],
    )

    def __init__(self, policy: GuardPolicy) -> None:
        self.policy = policy

    async def run(self, args: BaseSchema, context: ToolContext) -> SqlValidateResult:
        if not isinstance(args, SqlValidateArgs):
            raise TypeError("sql_validate expects SqlValidateArgs")
        try:
            guarded = validate_sql(args.sql, self.policy)
        except SqlGuardError as exc:
            return SqlValidateResult(valid=False, reason=exc.reason)
        return SqlValidateResult(
            valid=True,
            normalized_sql=guarded.sql,
            tables=list(guarded.tables),
            limit_applied=guarded.limit_applied,
        )
