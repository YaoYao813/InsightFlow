"""Read-only DuckDB connection factory.

InsightFlow never writes the analytics warehouse at query time. The build
script creates the snapshot file; every runtime connection is read-only.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from app.core.errors import SqlExecutionError


def connect_read_only(db_path: Path | str) -> duckdb.DuckDBPyConnection:
    """Open the warehouse read-only; raise a readable error if it is missing."""
    path = Path(db_path)
    if not path.exists():
        raise SqlExecutionError(
            f"analytics warehouse not found at {path}; run "
            "`python -m app.data.build_warehouse` first"
        )
    connection = duckdb.connect(str(path), read_only=True)
    try:
        connection.execute("SET TimeZone='Asia/Shanghai'")
    except duckdb.Error:
        # Timezone is a display concern; never fail a query because of it.
        pass
    return connection


def check_connection(db_path: Path | str) -> tuple[bool, str]:
    """Return (ok, detail) for readiness checks."""
    try:
        connection = connect_read_only(db_path)
    except Exception as exc:  # noqa: BLE001 - readiness must report, not raise
        return False, str(exc)
    try:
        connection.execute("SELECT 1").fetchone()
        return True, "ok"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    finally:
        connection.close()
