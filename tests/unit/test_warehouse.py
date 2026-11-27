"""DuckDB warehouse determinism, quality and read-only guarantees."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from app.data.build_warehouse import build_warehouse
from app.data.olap import check_connection, connect_read_only


def _scalar(path: Path, sql: str):  # noqa: ANN202
    connection = duckdb.connect(str(path), read_only=True)
    try:
        return connection.execute(sql).fetchone()[0]
    finally:
        connection.close()


def test_expected_row_counts(warehouse_path: Path) -> None:
    assert _scalar(warehouse_path, "SELECT COUNT(*) FROM dim_date") == 365
    assert _scalar(warehouse_path, "SELECT COUNT(*) FROM fact_order") == 1800
    assert _scalar(warehouse_path, "SELECT COUNT(*) FROM fact_order_item") == 2710
    assert _scalar(warehouse_path, "SELECT COUNT(*) FROM fact_refund") == 182
    assert _scalar(warehouse_path, "SELECT COUNT(*) FROM fact_seckill_event") == 24
    assert _scalar(warehouse_path, "SELECT COUNT(*) FROM fact_inventory_snapshot") == 720


def test_primary_keys_are_unique(warehouse_path: Path) -> None:
    for table, key in [
        ("dim_user", "user_id"),
        ("dim_product", "product_id"),
        ("fact_order", "order_id"),
        ("fact_order_item", "order_item_id"),
        ("fact_refund", "refund_id"),
        ("fact_inventory_snapshot", "snapshot_id"),
    ]:
        duplicates = _scalar(
            warehouse_path,
            f"SELECT COUNT(*) - COUNT(DISTINCT {key}) FROM {table}",
        )
        assert duplicates == 0, table


def test_amount_consistency(warehouse_path: Path) -> None:
    bad = _scalar(
        warehouse_path,
        """
        SELECT COUNT(*) FROM fact_order
        WHERE order_status <> 'cancelled'
          AND pay_amount <> order_amount - discount_amount
        """,
    )
    assert bad == 0
    assert _scalar(warehouse_path, "SELECT COUNT(*) FROM fact_order WHERE pay_amount < 0") == 0


def test_dates_are_inside_2025(warehouse_path: Path) -> None:
    minimum, maximum = (
        duckdb.connect(str(warehouse_path), read_only=True)
        .execute("SELECT MIN(order_date_key), MAX(order_date_key) FROM fact_order")
        .fetchone()
    )
    assert str(minimum) >= "2025-01-01"
    assert str(maximum) <= "2025-12-31"


def test_connection_is_read_only(warehouse_path: Path) -> None:
    ok, detail = check_connection(warehouse_path)
    assert ok, detail
    connection = connect_read_only(warehouse_path)
    try:
        with pytest.raises(duckdb.Error):
            connection.execute("DELETE FROM fact_order")
    finally:
        connection.close()


def test_build_is_deterministic(tmp_path: Path, warehouse_path: Path) -> None:
    second = tmp_path / "warehouse-2.duckdb"
    build_warehouse(second, seed=42, force=True)
    query = "SELECT SUM(pay_amount), COUNT(*) FROM fact_order"
    first_value = _scalar_pair(warehouse_path, query)
    second_value = _scalar_pair(second, query)
    assert first_value == second_value
    assert sum(first_value) > 0


def _scalar_pair(path: Path, sql: str) -> tuple[Decimal, int]:
    connection = duckdb.connect(str(path), read_only=True)
    try:
        row = connection.execute(sql).fetchone()
        return Decimal(row[0]), int(row[1])
    finally:
        connection.close()
