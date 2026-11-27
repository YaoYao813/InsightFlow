"""Build a deterministic DuckDB star-schema snapshot for local development.

This script *creates* the read-only analytics snapshot. It does not connect to
FlashMall or any OLTP database.

Usage:
    python -m app.data.build_warehouse [--output PATH] [--seed 42] [--orders 1800] [--force]
"""

from __future__ import annotations

import argparse
import calendar
import os
import random
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import duckdb

from app.core.config import get_settings
from app.core.logging import get_logger, setup_logging

logger = get_logger(__name__)

DEFAULT_SEED = 42
DEFAULT_ORDER_COUNT = 1800
YEAR = 2025
START_DATE = date(YEAR, 1, 1)
END_DATE = date(YEAR, 12, 31)

CHANNELS: list[tuple[int, str, str]] = [
    (1, "自然流量", "自然流量"),
    (2, "搜索引擎", "广告"),
    (3, "信息流广告", "广告"),
    (4, "社交媒体", "私域"),
    (5, "私域社群", "私域"),
    (6, "活动会场", "活动"),
]
CHANNEL_WEIGHTS = [0.32, 0.18, 0.22, 0.10, 0.10, 0.08]

CATEGORIES: list[tuple[int, str, list[str]]] = [
    (1, "数码", ["星火", "云舟", "极光"]),
    (2, "家电", ["清风", "恒美", "家和"]),
    (3, "服饰", ["织语", "轻岚", "白昼"]),
    (4, "美妆", ["花间", "素研", "澄光"]),
    (5, "食品", ["稻香", "山野", "晨露"]),
    (6, "家居", ["木里", "栖居", "暖屋"]),
]
USER_LEVELS = ["普通", "银卡", "金卡", "钻石"]
USER_LEVEL_WEIGHTS = [0.55, 0.25, 0.15, 0.05]
REGIONS = {
    "华东": [("浙江省", "杭州市"), ("江苏省", "南京市"), ("上海市", "上海市")],
    "华北": [("北京市", "北京市"), ("天津市", "天津市"), ("山东省", "青岛市")],
    "华南": [("广东省", "广州市"), ("广东省", "深圳市"), ("福建省", "厦门市")],
    "华中": [("湖北省", "武汉市"), ("湖南省", "长沙市"), ("河南省", "郑州市")],
    "西南": [("四川省", "成都市"), ("重庆市", "重庆市"), ("云南省", "昆明市")],
}
REFUND_REASONS = ["七天无理由", "商品质量问题", "物流延迟", "尺码不合适", "价格保护"]
HOLIDAYS = {
    (1, 1),
    (5, 1),
    (5, 2),
    (5, 3),
    (10, 1),
    (10, 2),
    (10, 3),
    (10, 4),
    (10, 5),
    (10, 6),
    (10, 7),
}
MONTH_WEIGHTS = [1, 1, 1, 1, 1, 1.7, 1, 1, 1, 1, 2.4, 1.3]


def _money(value: Decimal | float | int) -> Decimal:
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _create_schema(conn: duckdb.DuckDBPyConnection) -> None:
    conn.execute(
        """
        CREATE TABLE dim_date (
            date_key DATE PRIMARY KEY,
            year INTEGER NOT NULL,
            quarter INTEGER NOT NULL,
            month INTEGER NOT NULL,
            week INTEGER NOT NULL,
            day_of_week INTEGER NOT NULL,
            is_weekend BOOLEAN NOT NULL,
            is_holiday BOOLEAN NOT NULL
        );
        CREATE TABLE dim_user (
            user_id BIGINT PRIMARY KEY,
            username VARCHAR NOT NULL,
            email_masked VARCHAR,
            phone_masked VARCHAR,
            register_time TIMESTAMP NOT NULL,
            user_level VARCHAR NOT NULL,
            region VARCHAR NOT NULL,
            channel VARCHAR NOT NULL
        );
        CREATE TABLE dim_product (
            product_id BIGINT PRIMARY KEY,
            product_name VARCHAR NOT NULL,
            category_id BIGINT NOT NULL,
            category_name VARCHAR NOT NULL,
            brand VARCHAR NOT NULL,
            original_price DECIMAL(18,2) NOT NULL,
            status VARCHAR NOT NULL
        );
        CREATE TABLE dim_channel (
            channel_id BIGINT PRIMARY KEY,
            channel_name VARCHAR NOT NULL,
            channel_type VARCHAR NOT NULL
        );
        CREATE TABLE fact_order (
            order_id BIGINT PRIMARY KEY,
            order_no VARCHAR NOT NULL,
            user_id BIGINT NOT NULL,
            channel_id BIGINT NOT NULL,
            order_date_key DATE NOT NULL,
            order_time TIMESTAMP NOT NULL,
            order_status VARCHAR NOT NULL,
            order_amount DECIMAL(18,2) NOT NULL,
            discount_amount DECIMAL(18,2) NOT NULL,
            pay_amount DECIMAL(18,2) NOT NULL,
            pay_time TIMESTAMP,
            cancel_time TIMESTAMP,
            is_new_user BOOLEAN NOT NULL,
            province VARCHAR NOT NULL,
            city VARCHAR NOT NULL
        );
        CREATE TABLE fact_order_item (
            order_item_id BIGINT PRIMARY KEY,
            order_id BIGINT NOT NULL,
            product_id BIGINT NOT NULL,
            quantity INTEGER NOT NULL,
            unit_price DECIMAL(18,2) NOT NULL,
            item_amount DECIMAL(18,2) NOT NULL,
            discount_amount DECIMAL(18,2) NOT NULL
        );
        CREATE TABLE fact_refund (
            refund_id BIGINT PRIMARY KEY,
            order_id BIGINT NOT NULL,
            order_item_id BIGINT,
            refund_time TIMESTAMP NOT NULL,
            refund_amount DECIMAL(18,2) NOT NULL,
            refund_reason VARCHAR NOT NULL,
            refund_status VARCHAR NOT NULL
        );
        CREATE TABLE fact_seckill_event (
            event_id BIGINT PRIMARY KEY,
            product_id BIGINT NOT NULL,
            seckill_price DECIMAL(18,2) NOT NULL,
            stock INTEGER NOT NULL,
            start_time TIMESTAMP NOT NULL,
            end_time TIMESTAMP NOT NULL,
            status VARCHAR NOT NULL,
            sold_count INTEGER NOT NULL,
            gmv DECIMAL(18,2) NOT NULL
        );
        CREATE TABLE fact_inventory_snapshot (
            snapshot_id BIGINT PRIMARY KEY,
            product_id BIGINT NOT NULL,
            snapshot_time TIMESTAMP NOT NULL,
            stock INTEGER NOT NULL,
            locked_stock INTEGER NOT NULL,
            available_stock INTEGER NOT NULL
        );
        """
    )


def _build_dimensions(rng: random.Random) -> dict[str, list[tuple[Any, ...]]]:
    dates: list[tuple[Any, ...]] = []
    cursor = START_DATE
    while cursor <= END_DATE:
        iso = cursor.isocalendar()
        dates.append(
            (
                cursor,
                cursor.year,
                (cursor.month - 1) // 3 + 1,
                cursor.month,
                iso.week,
                cursor.isoweekday(),
                cursor.isoweekday() >= 6,
                (cursor.month, cursor.day) in HOLIDAYS,
            )
        )
        cursor += timedelta(days=1)

    users: list[tuple[Any, ...]] = []
    for user_id in range(1, 241):
        region = rng.choice(list(REGIONS))
        level = rng.choices(USER_LEVELS, weights=USER_LEVEL_WEIGHTS, k=1)[0]
        register = datetime(YEAR - 1, 1, 1) + timedelta(
            days=rng.randint(0, 640), seconds=rng.randint(0, 86_399)
        )
        users.append(
            (
                user_id,
                f"user_{user_id:03d}",
                f"u{user_id:03d}***@example.com",
                f"138****{user_id:04d}",
                register,
                level,
                region,
                rng.choice(["自然流量", "搜索引擎", "信息流广告", "社交媒体", "活动会场"]),
            )
        )

    products: list[tuple[Any, ...]] = []
    for product_id in range(1, 61):
        category_id, category_name, brands = CATEGORIES[(product_id - 1) % len(CATEGORIES)]
        price = _money(rng.randint(29, 2999) + rng.choice([0, 0.5, 0.9]))
        products.append(
            (
                product_id,
                f"{category_name}-{rng.choice(brands)}-{product_id:02d}",
                category_id,
                category_name,
                rng.choice(brands),
                price,
                "on_sale" if rng.random() > 0.08 else "off_sale",
            )
        )

    channels: list[tuple[Any, ...]] = [(cid, name, ctype) for cid, name, ctype in CHANNELS]
    return {"dim_date": dates, "dim_user": users, "dim_product": products, "dim_channel": channels}


def _order_datetime(rng: random.Random) -> datetime:
    month = rng.choices(range(1, 13), weights=MONTH_WEIGHTS, k=1)[0]
    day = rng.randint(1, calendar.monthrange(YEAR, month)[1])
    return datetime.combine(
        date(YEAR, month, day), time(rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59))
    )


def _build_facts(
    rng: random.Random,
    order_count: int,
    users: list[tuple[Any, ...]],
    products: list[tuple[Any, ...]],
) -> dict[str, list[tuple[Any, ...]]]:
    user_rows = {row[0]: row for row in users}
    orders: list[dict[str, Any]] = []
    items: list[tuple[Any, ...]] = []
    item_id = 0

    for order_id in range(1, order_count + 1):
        order_time = _order_datetime(rng)
        user_id = rng.randint(1, 240)
        channel_id = rng.choices([cid for cid, _, _ in CHANNELS], weights=CHANNEL_WEIGHTS, k=1)[0]
        chosen_products = rng.sample(products, k=rng.choices([1, 2, 3], weights=[0.6, 0.3, 0.1])[0])
        order_amount = Decimal("0.00")
        order_items: list[dict[str, Any]] = []
        for product in chosen_products:
            product_id = product[0]
            original_price = Decimal(product[5])
            quantity = rng.choices([1, 2, 3], weights=[0.78, 0.17, 0.05])[0]
            unit_price = _money(original_price * Decimal(str(rng.uniform(0.72, 0.99))))
            item_amount = _money(unit_price * quantity)
            order_amount += item_amount
            item_id += 1
            order_items.append(
                {
                    "order_item_id": item_id,
                    "product_id": product_id,
                    "quantity": quantity,
                    "unit_price": unit_price,
                    "item_amount": item_amount,
                }
            )

        discount = _money(order_amount * Decimal(str(rng.uniform(0.0, 0.15))))
        pay_amount = _money(order_amount - discount)
        roll = rng.random()
        if roll < 0.08:
            status = "cancelled"
            pay_amount = Decimal("0.00")
            discount = Decimal("0.00")
            cancel_time = order_time + timedelta(minutes=rng.randint(5, 180))
        else:
            status = "refunded" if roll < 0.18 else "paid"
            cancel_time = None

        pay_time = order_time + timedelta(minutes=rng.randint(1, 60))
        region = user_rows[user_id][6]
        province, city = rng.choice(REGIONS[region])
        orders.append(
            {
                "order_id": order_id,
                "order_no": f"IF{YEAR}{order_id:08d}",
                "user_id": user_id,
                "channel_id": channel_id,
                "order_date_key": order_time.date(),
                "order_time": order_time,
                "order_status": status,
                "order_amount": order_amount,
                "discount_amount": discount,
                "pay_amount": pay_amount,
                "pay_time": None if status == "cancelled" else pay_time,
                "cancel_time": cancel_time,
                "is_new_user": False,
                "province": province,
                "city": city,
            }
        )
        share = discount / len(order_items)
        for item in order_items:
            items.append(
                (
                    item["order_item_id"],
                    order_id,
                    item["product_id"],
                    item["quantity"],
                    item["unit_price"],
                    item["item_amount"],
                    _money(share),
                )
            )

    # First valid order per user marks a new customer; refunded orders still count.
    first_seen: dict[int, int] = {}
    for order in sorted(orders, key=lambda row: row["order_time"]):
        if order["order_status"] == "cancelled":
            continue
        if order["user_id"] not in first_seen:
            first_seen[order["user_id"]] = order["order_id"]
    for order in orders:
        order["is_new_user"] = first_seen.get(order["user_id"]) == order["order_id"]

    order_rows = [
        (
            order["order_id"],
            order["order_no"],
            order["user_id"],
            order["channel_id"],
            order["order_date_key"],
            order["order_time"],
            order["order_status"],
            order["order_amount"],
            order["discount_amount"],
            order["pay_amount"],
            order["pay_time"],
            order["cancel_time"],
            order["is_new_user"],
            order["province"],
            order["city"],
        )
        for order in orders
    ]

    items_by_order: dict[int, list[tuple[Any, ...]]] = {}
    for item in items:
        items_by_order.setdefault(item[1], []).append(item)

    refunds: list[tuple[Any, ...]] = []
    refund_id = 0
    for order in orders:
        if order["order_status"] != "refunded":
            continue
        candidates = items_by_order.get(order["order_id"], [])
        if not candidates:
            continue
        item = rng.choice(candidates)
        ratio = Decimal(str(rng.uniform(0.4, 1.0)))
        amount = _money(Decimal(item[5]) * ratio)
        refund_time = order["order_time"] + timedelta(
            days=rng.randint(1, 25), minutes=rng.randint(0, 600)
        )
        if refund_time.date() > END_DATE:
            refund_time = datetime.combine(END_DATE, time(23, 59, 59))
        refund_id += 1
        status_roll = rng.random()
        refund_status = (
            "success"
            if status_roll < 0.85
            else ("processing" if status_roll < 0.95 else "rejected")
        )
        if refund_status != "success":
            amount = Decimal("0.00")
        refunds.append(
            (
                refund_id,
                order["order_id"],
                item[0],
                refund_time,
                amount,
                rng.choice(REFUND_REASONS),
                refund_status,
            )
        )

    seckill: list[tuple[Any, ...]] = []
    seckill_dates = [
        (6, 1),
        (6, 18),
        (9, 9),
        (11, 1),
        (11, 11),
        (12, 12),
    ] * 4
    for event_id, (month, day) in enumerate(seckill_dates[:24], start=1):
        product = rng.choice(products)
        start = datetime.combine(date(YEAR, month, day), time(rng.choice([0, 10, 20]), 0, 0))
        duration_hours = rng.choice([2, 4, 12])
        end = start + timedelta(hours=duration_hours)
        stock = rng.randint(100, 1200)
        sold = rng.randint(int(stock * 0.25), stock)
        price = _money(Decimal(product[5]) * Decimal(str(rng.uniform(0.45, 0.75))))
        status = "ended" if end < datetime(YEAR, 12, 31) else "running"
        seckill.append(
            (
                event_id,
                product[0],
                price,
                stock,
                start,
                end,
                status,
                sold,
                _money(price * sold),
            )
        )

    inventory: list[tuple[Any, ...]] = []
    snapshot_id = 0
    for product in products:
        for month in range(1, 13):
            day = calendar.monthrange(YEAR, month)[1]
            snapshot_time = datetime.combine(date(YEAR, month, day), time(23, 0, 0))
            stock = rng.randint(50, 2500)
            locked = rng.randint(0, min(stock, 300))
            snapshot_id += 1
            inventory.append(
                (snapshot_id, product[0], snapshot_time, stock, locked, stock - locked)
            )

    return {
        "fact_order": order_rows,
        "fact_order_item": items,
        "fact_refund": refunds,
        "fact_seckill_event": seckill,
        "fact_inventory_snapshot": inventory,
    }


def _csv_value(value: Any) -> Any:
    if value is None:
        return "\\N"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def _insert(conn: duckdb.DuckDBPyConnection, table: str, rows: list[tuple[Any, ...]]) -> None:
    """Bulk load through a temporary CSV; row-wise binding is very slow in DuckDB."""
    if not rows:
        return
    import csv
    import tempfile

    handle = tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".csv",
        prefix=f"{table}_",
        delete=False,
        newline="",
        encoding="utf-8",
    )
    path = Path(handle.name)
    try:
        with handle:
            writer = csv.writer(handle)
            writer.writerows([_csv_value(value) for value in row] for row in rows)
        escaped = str(path).replace("'", "''")
        conn.execute(f"COPY {table} FROM '{escaped}' (FORMAT CSV, HEADER FALSE, NULL '\\N')")
    finally:
        path.unlink(missing_ok=True)


def validate_warehouse(conn: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Run basic data-quality checks; raise AssertionError on corruption."""
    counts = {
        table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        for table in (
            "dim_date",
            "dim_user",
            "dim_product",
            "dim_channel",
            "fact_order",
            "fact_order_item",
            "fact_refund",
            "fact_seckill_event",
            "fact_inventory_snapshot",
        )
    }
    assert counts["dim_date"] == 365, f"dim_date should cover {YEAR}: {counts['dim_date']}"
    assert counts["fact_order"] > 0, "fact_order is empty"
    assert counts["fact_order_item"] >= counts["fact_order"], "order items missing"
    assert counts["fact_refund"] > 0, "fact_refund is empty"

    orphan_orders = conn.execute(
        """
        SELECT COUNT(*) FROM fact_order o
        LEFT JOIN dim_user u ON o.user_id = u.user_id
        LEFT JOIN dim_channel c ON o.channel_id = c.channel_id
        LEFT JOIN dim_date d ON o.order_date_key = d.date_key
        WHERE u.user_id IS NULL OR c.channel_id IS NULL OR d.date_key IS NULL
        """
    ).fetchone()[0]
    assert orphan_orders == 0, f"{orphan_orders} orders have broken dimension keys"

    bad_amounts = conn.execute(
        """
        SELECT COUNT(*) FROM fact_order
        WHERE order_status <> 'cancelled'
          AND pay_amount <> order_amount - discount_amount
        """
    ).fetchone()[0]
    assert bad_amounts == 0, f"{bad_amounts} orders have inconsistent amounts"

    negative_amounts = conn.execute(
        "SELECT COUNT(*) FROM fact_order WHERE pay_amount < 0 OR order_amount < 0"
    ).fetchone()[0]
    assert negative_amounts == 0, "negative amounts found"

    bad_inventory = conn.execute(
        """
        SELECT COUNT(*) FROM fact_inventory_snapshot
        WHERE available_stock <> stock - locked_stock OR available_stock < 0
        """
    ).fetchone()[0]
    assert bad_inventory == 0, "inventory snapshot inconsistency"
    return counts


def build_warehouse(
    output: Path | str | None = None,
    *,
    seed: int = DEFAULT_SEED,
    orders: int = DEFAULT_ORDER_COUNT,
    force: bool = False,
) -> dict[str, int]:
    """Build the warehouse snapshot and return row counts."""
    target = Path(output) if output is not None else get_settings().duckdb_path
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and not force:
        logger.info(
            "warehouse already exists; use --force to rebuild",
            extra={"extra_fields": {"path": str(target)}},
        )
        connection = duckdb.connect(str(target), read_only=True)
        try:
            return {
                table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in (
                    "dim_date",
                    "fact_order",
                    "fact_order_item",
                    "fact_refund",
                    "fact_seckill_event",
                    "fact_inventory_snapshot",
                )
            }
        finally:
            connection.close()

    rng = random.Random(seed)
    dimensions = _build_dimensions(rng)
    facts = _build_facts(rng, orders, dimensions["dim_user"], dimensions["dim_product"])

    temp = target.with_name(f"{target.stem}.building{target.suffix}")
    if temp.exists():
        temp.unlink()
    connection = duckdb.connect(str(temp))
    try:
        _create_schema(connection)
        for table, rows in {**dimensions, **facts}.items():
            _insert(connection, table, rows)
        connection.execute("CHECKPOINT")
        counts = validate_warehouse(connection)
    finally:
        connection.close()

    os.replace(temp, target)
    logger.info(
        "warehouse built",
        extra={"extra_fields": {"path": str(target), "counts": counts, "seed": seed}},
    )
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the DuckDB analytics snapshot")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--orders", type=int, default=DEFAULT_ORDER_COUNT)
    parser.add_argument("--force", action="store_true", help="rebuild existing snapshot")
    args = parser.parse_args(argv)
    setup_logging()
    counts = build_warehouse(args.output, seed=args.seed, orders=args.orders, force=args.force)
    print(f"Warehouse ready: {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
