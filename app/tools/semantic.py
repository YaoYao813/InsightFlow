"""Semantic-layer tools available to the agent: metric/schema/search."""

from __future__ import annotations

from pydantic import Field

from app.core.schemas import BaseSchema
from app.semantic.catalog import SemanticCatalog, get_catalog
from app.semantic.models import MetricSpec
from app.tools.registry import ToolContext, ToolSpec


class MetricInfo(BaseSchema):
    name: str
    display_name: str
    description: str
    sql_expression: str
    source_table: str
    default_time_column: str | None = None
    dimensions: list[str] = Field(default_factory=list)
    access_roles: list[str] = Field(default_factory=list)


class MetricLookupArgs(BaseSchema):
    names: list[str] = Field(default_factory=list)
    query: str | None = None
    dimensions: list[str] = Field(default_factory=list)


class MetricLookupResult(BaseSchema):
    metrics: list[MetricInfo] = Field(default_factory=list)


class ColumnInfo(BaseSchema):
    name: str
    data_type: str
    nullable: bool
    description: str = ""
    is_pii: bool = False


class TableInfo(BaseSchema):
    name: str
    description: str = ""
    columns: list[ColumnInfo] = Field(default_factory=list)


class SchemaLookupArgs(BaseSchema):
    tables: list[str] = Field(default_factory=list)
    query: str | None = None


class SchemaLookupResult(BaseSchema):
    tables: list[TableInfo] = Field(default_factory=list)
    missing_tables: list[str] = Field(default_factory=list)


class SemanticHit(BaseSchema):
    source_type: str
    source_id: str
    title: str
    snippet: str
    score: int = 0


class SemanticSearchArgs(BaseSchema):
    query: str = Field(min_length=1, max_length=500)
    top_k: int = Field(default=6, ge=1, le=20)


class SemanticSearchResult(BaseSchema):
    hits: list[SemanticHit] = Field(default_factory=list)


def _metric_info(name: str, spec: MetricSpec) -> MetricInfo:
    return MetricInfo(
        name=name,
        display_name=spec.display_name,
        description=spec.description,
        sql_expression=spec.sql_expression,
        source_table=spec.source_table,
        default_time_column=spec.default_time_column,
        dimensions=list(spec.dimensions),
        access_roles=list(spec.access_roles),
    )


class MetricLookupTool:
    spec = ToolSpec(
        name="metric_lookup",
        description="Look up metric definitions and semantics",
        required_scopes=["metric:read"],
    )

    def __init__(self, catalog: SemanticCatalog | None = None) -> None:
        self.catalog = catalog or get_catalog()

    async def run(self, args: BaseSchema, context: ToolContext) -> MetricLookupResult:
        if not isinstance(args, MetricLookupArgs):
            raise TypeError("metric_lookup expects MetricLookupArgs")
        accessible = self.catalog.accessible_metrics(context.roles)
        if args.names:
            chosen = {name: accessible[name] for name in args.names if name in accessible}
        elif args.query:
            chosen = {
                name: spec
                for name, spec, _ in self.catalog.search_metrics(
                    args.query, context.roles, top_k=20
                )
            }
        else:
            chosen = dict(accessible)
        if args.dimensions:
            wanted = set(args.dimensions)
            chosen = {
                name: spec for name, spec in chosen.items() if wanted.intersection(spec.dimensions)
            }
        return MetricLookupResult(
            metrics=[_metric_info(name, spec) for name, spec in sorted(chosen.items())]
        )


class SchemaLookupTool:
    spec = ToolSpec(
        name="schema_lookup",
        description="Look up allowed tables and columns",
        required_scopes=["schema:read"],
    )

    def __init__(self, catalog: SemanticCatalog | None = None) -> None:
        self.catalog = catalog or get_catalog()

    async def run(self, args: BaseSchema, context: ToolContext) -> SchemaLookupResult:
        if not isinstance(args, SchemaLookupArgs):
            raise TypeError("schema_lookup expects SchemaLookupArgs")
        schema = self.catalog.bundle.warehouse.tables
        if args.tables:
            names = [name for name in args.tables if name in schema]
            missing = [name for name in args.tables if name not in schema]
        else:
            names = sorted(schema)
            missing = []
        if args.query:
            lowered = args.query.lower()
            names = [
                name
                for name in names
                if lowered in name.lower()
                or lowered in schema[name].description.lower()
                or any(lowered in column.lower() for column in schema[name].columns)
            ]
        tables = [
            TableInfo(
                name=name,
                description=schema[name].description,
                columns=[
                    ColumnInfo(
                        name=column_name,
                        data_type=column.data_type,
                        nullable=column.nullable,
                        description=column.description,
                        is_pii=column.pii,
                    )
                    for column_name, column in schema[name].columns.items()
                ],
            )
            for name in names
        ]
        return SchemaLookupResult(tables=tables, missing_tables=missing)


class SemanticSearchTool:
    spec = ToolSpec(
        name="semantic_search",
        description="Search metrics, glossary and schema descriptions",
        required_scopes=["chat:ask"],
    )

    def __init__(self, catalog: SemanticCatalog | None = None) -> None:
        self.catalog = catalog or get_catalog()

    async def run(self, args: BaseSchema, context: ToolContext) -> SemanticSearchResult:
        if not isinstance(args, SemanticSearchArgs):
            raise TypeError("semantic_search expects SemanticSearchArgs")
        hits: list[SemanticHit] = []
        for name, spec, score in self.catalog.search_metrics(
            args.query, context.roles, top_k=args.top_k
        ):
            hits.append(
                SemanticHit(
                    source_type="metric",
                    source_id=name,
                    title=spec.display_name,
                    snippet=f"{spec.description} 表达式：{spec.sql_expression}",
                    score=score,
                )
            )
        for term in self.catalog.search_glossary(args.query, top_k=args.top_k):
            hits.append(
                SemanticHit(
                    source_type="glossary",
                    source_id=term.term,
                    title=term.term,
                    snippet=term.definition,
                    score=1,
                )
            )
        lowered = args.query.lower()
        for table_name, table in self.catalog.bundle.warehouse.tables.items():
            columns = ", ".join(table.columns)
            if (
                lowered in table_name.lower()
                or lowered in table.description.lower()
                or lowered in columns.lower()
            ):
                hits.append(
                    SemanticHit(
                        source_type="schema",
                        source_id=table_name,
                        title=table_name,
                        snippet=table.description or columns,
                        score=1,
                    )
                )
        hits.sort(key=lambda hit: -hit.score)
        return SemanticSearchResult(hits=hits[: args.top_k])
