"""Unit tests for semantic YAML loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from app.core.config import PROJECT_ROOT
from app.core.errors import SemanticValidationError
from app.semantic.loader import load_bundle, load_validated_bundle
from app.semantic.models import MetricSpec, SemanticBundle
from app.semantic.validator import validate_bundle

SEMANTIC_DIR = PROJECT_ROOT / "app" / "semantic"


def test_repository_semantic_layer_is_valid() -> None:
    bundle = load_validated_bundle(SEMANTIC_DIR)
    assert len(bundle.metrics) >= 10
    assert len(bundle.warehouse.tables) == 9
    assert len(bundle.glossary) >= 5
    assert len(bundle.joins) >= 5
    assert {
        "gmv",
        "aov",
        "new_user_aov",
        "old_user_aov",
        "refund_rate",
        "repurchase_rate",
        "old_user_gmv",
    } <= set(bundle.metrics)


def test_metric_dimensions_resolve_to_columns() -> None:
    bundle = load_validated_bundle(SEMANTIC_DIR)
    resolved = dict(bundle.metric_dimensions("gmv"))
    assert resolved["channel"] == "dim_channel.channel_name"
    assert resolved["category"] == "dim_product.category_name"
    assert resolved["date"] == "dim_date.date_key"
    assert "user_level" in bundle.metrics["refund_amount"].dimensions


def test_refund_metrics_expose_province_and_region() -> None:
    bundle = load_validated_bundle(SEMANTIC_DIR)
    for name in ("refund_amount", "refund_order_count", "refund_rate"):
        dimensions = set(bundle.metrics[name].dimensions)
        assert {"province", "region"} <= dimensions
        resolved = dict(bundle.metric_dimensions(name))
        assert resolved["province"] == "fact_order.province"
        assert resolved["region"] == "dim_user.region"


def test_new_and_old_user_aov_metrics_are_defined() -> None:
    bundle = load_validated_bundle(SEMANTIC_DIR)
    for name, flag in (("new_user_aov", "is_new_user"), ("old_user_aov", "NOT")):
        metric = bundle.metrics[name]
        assert flag in metric.sql_expression
        assert "province" in metric.dimensions
        resolved = dict(bundle.metric_dimensions(name))
        assert resolved["province"] == "fact_order.province"
        assert resolved["region"] == "dim_user.region"


def test_metric_contract_fields_are_present() -> None:
    bundle = load_validated_bundle(SEMANTIC_DIR)
    for name, metric in bundle.metrics.items():
        assert metric.owner, name
        assert metric.access_roles, name
        assert metric.description, name
        assert metric.source_table in bundle.warehouse.tables
        if metric.default_time_column:
            columns = bundle.warehouse.tables[metric.source_table].columns
            assert metric.default_time_column in columns


def _invalid_metric(**overrides) -> MetricSpec:
    payload = {
        "display_name": "坏指标",
        "description": "test",
        "sql_expression": "SUM(pay_amount)",
        "source_table": "fact_order",
        "dimensions": ["channel"],
        "owner": "finance",
        "access_roles": ["finance"],
    }
    payload.update(overrides)
    return MetricSpec.model_validate(payload)


def _bundle_with(semantic_bundle: SemanticBundle, **metrics) -> SemanticBundle:
    return semantic_bundle.model_copy(update={"metrics": {**semantic_bundle.metrics, **metrics}})


def test_unknown_source_table_is_rejected(semantic_bundle: SemanticBundle) -> None:
    bundle = _bundle_with(
        semantic_bundle,
        bad=_invalid_metric(source_table="secret_table"),
    )
    errors = validate_bundle(bundle)
    assert any("source_table" in error for error in errors)


def test_unknown_role_is_rejected(semantic_bundle: SemanticBundle) -> None:
    bundle = _bundle_with(
        semantic_bundle,
        bad=_invalid_metric(access_roles=["finance", "hacker"]),
    )
    errors = validate_bundle(bundle)
    assert any("unknown access_roles" in error for error in errors)


def test_missing_role_and_owner_are_rejected(semantic_bundle: SemanticBundle) -> None:
    bundle = _bundle_with(
        semantic_bundle,
        bad=_invalid_metric(access_roles=[], owner=" "),
    )
    errors = validate_bundle(bundle)
    assert any("access_roles must not be empty" in error for error in errors)
    assert any("owner is required" in error for error in errors)


def test_unknown_dimension_is_rejected(semantic_bundle: SemanticBundle) -> None:
    bundle = _bundle_with(
        semantic_bundle,
        bad=_invalid_metric(dimensions=["nonexistent"]),
    )
    errors = validate_bundle(bundle)
    assert any("unknown dimension" in error for error in errors)


def test_time_column_must_exist(semantic_bundle: SemanticBundle) -> None:
    bundle = _bundle_with(
        semantic_bundle,
        bad=_invalid_metric(default_time_column="does_not_exist"),
    )
    errors = validate_bundle(bundle)
    assert any("default_time_column" in error for error in errors)


def test_read_only_invariant_is_validated(semantic_bundle: SemanticBundle) -> None:
    schema = semantic_bundle.warehouse.model_copy(
        update={
            "data_source": semantic_bundle.warehouse.data_source.model_copy(
                update={"is_read_only": False}
            )
        }
    )
    bundle = semantic_bundle.model_copy(update={"warehouse": schema})
    errors = validate_bundle(bundle)
    assert any("is_read_only must be true" in error for error in errors)


def test_duplicate_glossary_terms_are_rejected(semantic_bundle: SemanticBundle) -> None:
    duplicate = semantic_bundle.glossary[0]
    bundle = semantic_bundle.model_copy(update={"glossary": [*semantic_bundle.glossary, duplicate]})
    errors = validate_bundle(bundle)
    assert any("duplicate term" in error for error in errors)


def test_invalid_yaml_raises_semantic_error(tmp_path: Path) -> None:
    semantic_dir = tmp_path / "semantic"
    (semantic_dir / "schema").mkdir(parents=True)
    (semantic_dir / "metrics").mkdir()
    (semantic_dir / "schema" / "warehouse.yaml").write_text(
        "data_source: [broken\n", encoding="utf-8"
    )
    with pytest.raises(SemanticValidationError):
        load_bundle(semantic_dir)


def test_missing_metrics_section_raises(tmp_path: Path) -> None:
    semantic_dir = tmp_path / "semantic"
    (semantic_dir / "schema").mkdir(parents=True)
    (semantic_dir / "metrics").mkdir()
    (semantic_dir / "schema" / "warehouse.yaml").write_text(
        yaml.safe_dump(
            {
                "data_source": {
                    "name": "x",
                    "type": "duckdb",
                    "dialect": "duckdb",
                    "connection_secret_ref": "env:X",
                    "is_read_only": True,
                },
                "tables": {"t": {"columns": {"id": {"data_type": "BIGINT"}}}},
                "dimensions": {},
            }
        ),
        encoding="utf-8",
    )
    (semantic_dir / "metrics" / "bad.yaml").write_text("other: {}\n", encoding="utf-8")
    with pytest.raises(SemanticValidationError, match="missing 'metrics'"):
        load_bundle(semantic_dir)
