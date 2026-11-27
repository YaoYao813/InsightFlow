"""Pydantic contracts for semantic YAML files."""

from __future__ import annotations

from pydantic import ConfigDict, Field

from app.core.schemas import BaseSchema

BUILTIN_ROLES: frozenset[str] = frozenset({"admin", "finance", "operations", "analyst", "viewer"})
METRIC_STATUSES: frozenset[str] = frozenset({"draft", "approved", "deprecated"})


class ColumnSpec(BaseSchema):
    data_type: str
    nullable: bool = True
    description: str = ""
    pii: bool = False
    allowed: bool = True


class TableSpec(BaseSchema):
    description: str = ""
    allowed: bool = True
    columns: dict[str, ColumnSpec]


class DataSourceSpec(BaseSchema):
    name: str
    type: str
    dialect: str
    connection_secret_ref: str
    is_read_only: bool = True


class WarehouseSchema(BaseSchema):
    data_source: DataSourceSpec
    tables: dict[str, TableSpec]
    # dimension name -> "table.column"
    dimensions: dict[str, str] = Field(default_factory=dict)


class MetricSpec(BaseSchema):
    display_name: str
    description: str
    sql_expression: str
    source_table: str
    default_time_column: str | None = None
    dimensions: list[str] = Field(default_factory=list)
    owner: str
    access_roles: list[str]
    status: str = "approved"
    version: int = 1


class GlossaryTermSpec(BaseSchema):
    term: str
    synonyms: list[str] = Field(default_factory=list)
    definition: str
    examples: str | None = None
    owner: str | None = None
    status: str = "approved"


class JoinSpec(BaseSchema):
    left_table: str
    right_table: str
    join_type: str = "inner"
    condition: str
    cardinality: str | None = None
    is_default: bool = False
    description: str | None = None


class SemanticBundle(BaseSchema):
    """Everything the semantic layer knows, before it is synced to PostgreSQL."""

    model_config = ConfigDict(from_attributes=True, extra="forbid", populate_by_name=True)

    warehouse: WarehouseSchema = Field(alias="schema")
    metrics: dict[str, MetricSpec]
    glossary: list[GlossaryTermSpec] = Field(default_factory=list)
    joins: list[JoinSpec] = Field(default_factory=list)

    def metric_dimensions(self, metric_name: str) -> list[tuple[str, str]]:
        """Return resolved (dimension_name, column_ref) pairs for a metric."""
        spec = self.metrics[metric_name]
        return [(name, self.warehouse.dimensions[name]) for name in spec.dimensions]
