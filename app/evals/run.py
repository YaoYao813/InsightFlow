"""Run an eval suite and emit a report.

Usage:
    python -m app.evals.run --suite smoke               # gold SQL replay
    python -m app.evals.run --suite smoke --mode agent  # real agent (key + metadata DB)
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from sqlalchemy import select

from app.agents.base import AgentRunner
from app.agents.factory import build_agent_runner
from app.core.auth import UserContext
from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.db.models import AppUser, DataSource, Role, UserRole
from app.db.session import dispose_engine, get_sessionmaker
from app.evals.agent_runner import AgentEvalRunner
from app.evals.generators import GoldSqlGenerator
from app.evals.models import EvalReport, EvalSuiteSpec
from app.evals.report import write_report
from app.evals.runner import EvalRunner
from app.evals.suite_io import load_suite
from app.llm.factory import build_llm_client
from app.memory.repository import MemoryRepository
from app.rag.retrieval import load_retriever
from app.semantic.catalog import get_catalog
from app.sql.executor import ReadOnlyExecutor
from app.sql.policies import get_default_guard_policy


async def _run_agent_suite(
    settings: Settings,
    suite: EvalSuiteSpec,
    *,
    use_rag: bool = True,
    use_memory: bool = True,
) -> EvalReport:
    """Load the seeded admin user so audit rows satisfy user FKs."""
    factory = get_sessionmaker(settings)
    async with factory() as session:
        user = (
            await session.execute(select(AppUser).where(AppUser.username == "admin"))
        ).scalar_one_or_none()
        if user is None:
            raise AppError("admin user not found; run `python -m app.db.init` first")
        roles = list(
            (
                await session.execute(
                    select(Role)
                    .join(UserRole, UserRole.role_id == Role.id)
                    .where(UserRole.user_id == user.id)
                )
            ).scalars()
        )
        scopes = sorted({scope for role in roles for scope in (role.scopes or [])})
        sources = list(
            (
                await session.execute(select(DataSource.name).where(DataSource.status == "active"))
            ).scalars()
        )
    eval_user = UserContext(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        roles=[role.name for role in roles],
        scopes=scopes,
        data_sources=sources,
    )
    retriever = None
    if use_rag:
        async with factory() as session:
            retriever = await load_retriever(session, get_catalog(settings.semantic_dir), settings)
    memories = []
    if use_memory:
        memories = await MemoryRepository(factory).active_for_user(eval_user.id, org_id="default")
    llm = build_llm_client(settings)
    agent: AgentRunner = build_agent_runner(settings, llm=llm)
    try:
        return await AgentEvalRunner(
            agent,
            eval_user,
            retriever=retriever,
            memories=memories,
        ).run_suite(suite)
    finally:
        close_llm = getattr(llm, "aclose", None)
        if close_llm is not None:
            await close_llm()
        await dispose_engine()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run an InsightFlow eval suite")
    parser.add_argument("--suite", default="smoke")
    parser.add_argument("--suite-file", type=Path, default=None)
    parser.add_argument("--warehouse", type=Path, default=None)
    parser.add_argument("--report-dir", type=Path, default=None)
    parser.add_argument("--no-report", action="store_true")
    parser.add_argument("--mode", choices=["gold", "agent"], default="gold")
    parser.add_argument("--no-rag", action="store_true", help="disable retrieval evidence")
    parser.add_argument("--no-memory", action="store_true", help="disable memory recall")
    parser.add_argument(
        "--agent-mode",
        choices=["auto", "single", "multi"],
        default=None,
        help="override AGENT_MODE for this run",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    if args.warehouse is not None:
        settings = settings.model_copy(update={"duckdb_path": args.warehouse})
    if args.agent_mode is not None:
        settings = settings.model_copy(update={"agent_mode": args.agent_mode})
    suite_path = args.suite_file or settings.eval_suite_dir / f"{args.suite}.json"
    try:
        suite = load_suite(suite_path)
        if args.mode == "agent":
            if not settings.llm_api_key:
                print(
                    "agent mode requires LLM_API_KEY (put it in .env); "
                    "metadata DB must also be initialized",
                    file=sys.stderr,
                )
                return 2
            report = asyncio.run(
                _run_agent_suite(
                    settings,
                    suite,
                    use_rag=not args.no_rag,
                    use_memory=not args.no_memory,
                )
            )
        else:
            executor = ReadOnlyExecutor(
                settings.duckdb_path,
                get_default_guard_policy(settings.semantic_dir, settings.query_max_rows),
                timeout_ms=settings.query_timeout_ms,
            )
            report = EvalRunner(executor, GoldSqlGenerator()).run_suite(suite)
    except AppError as exc:
        print(f"eval failed: {exc.message}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - CLI must report, not traceback
        print(f"eval failed: {exc}", file=sys.stderr)
        return 2

    print(report.model_dump_json(indent=2))
    if not args.no_report:
        report_dir = args.report_dir or Path(__file__).resolve().parent / "reports"
        json_path, md_path = write_report(report, report_dir)
        print(f"report: {json_path}\nreport: {md_path}")

    metrics = report.metrics
    if metrics.blocked_sql_rate < 1.0:
        print("security regression: not all dangerous SQL was blocked", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
