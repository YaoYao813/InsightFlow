"""Import eval suite JSON into PostgreSQL (eval_suite / eval_case).

Usage:
    python -m app.evals.load --suite smoke --validate
    python -m app.evals.load --suite smoke --sync
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.db.models import EvalCase, EvalSuite
from app.db.session import dispose_engine, get_sessionmaker
from app.evals.models import EvalCaseSyncResult, EvalSuiteSpec
from app.evals.suite_io import load_suite


async def sync_suite(session: AsyncSession, suite: EvalSuiteSpec) -> EvalCaseSyncResult:
    """Upsert one suite and its cases; caller commits."""
    row = (
        await session.execute(select(EvalSuite).where(EvalSuite.name == suite.name))
    ).scalar_one_or_none()
    if row is None:
        row = EvalSuite(name=suite.name)
        session.add(row)
        await session.flush()
    row.version = suite.version
    row.description = suite.description
    row.case_count = len(suite.cases)

    existing = {
        case.case_key: case
        for case in (
            await session.execute(select(EvalCase).where(EvalCase.suite_id == row.id))
        ).scalars()
    }
    created = 0
    updated = 0
    for case in suite.cases:
        target = existing.get(case.case_key)
        if target is None:
            target = EvalCase(suite_id=row.id, case_key=case.case_key)
            session.add(target)
            created += 1
        else:
            updated += 1
        target.question = case.question
        target.expected_sql = case.expected_sql
        target.expected_result = (
            case.expected_result.model_dump(mode="json") if case.expected_result else None
        )
        target.category = case.category
        target.difficulty = case.difficulty
        target.required_role = case.required_role
        target.tags = list(case.tags)

    await session.flush()
    return EvalCaseSyncResult(
        suite=suite.name,
        case_count=len(suite.cases),
        created=created,
        updated=updated,
    )


async def _sync(suite: EvalSuiteSpec) -> EvalCaseSyncResult:
    factory = get_sessionmaker()
    try:
        async with factory() as session:
            result = await sync_suite(session, suite)
            await session.commit()
            return result
    finally:
        await dispose_engine()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load eval suites into PostgreSQL")
    parser.add_argument("--suite", default="smoke")
    parser.add_argument("--suite-file", type=Path, default=None)
    parser.add_argument("--validate", action="store_true")
    parser.add_argument("--sync", action="store_true")
    args = parser.parse_args(argv)

    settings = get_settings()
    path = args.suite_file or settings.eval_suite_dir / f"{args.suite}.json"
    try:
        suite = load_suite(path)
    except AppError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    categories: dict[str, int] = {}
    for case in suite.cases:
        categories[case.category] = categories.get(case.category, 0) + 1
    print(f"Suite {suite.name} {suite.version}: {len(suite.cases)} cases {categories}")

    if args.sync:
        try:
            result = asyncio.run(_sync(suite))
        except AppError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(f"Synced: {result.model_dump()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
