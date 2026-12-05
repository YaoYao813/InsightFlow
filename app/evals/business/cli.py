"""CLI for business-conversation evaluation."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.agents.factory import build_agent_runner
from app.core.auth import UserContext
from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.db.models import AppUser, DataSource, Role, UserRole
from app.db.session import dispose_engine, get_sessionmaker
from app.evals.business.models import BusinessSuiteSpec
from app.evals.business.report import write_report
from app.evals.business.runner import BusinessEvalRunner
from app.llm.factory import build_llm_client
from app.memory.repository import MemoryRepository
from app.rag.retrieval import load_retriever
from app.semantic.catalog import get_catalog


async def _load_user(settings: Settings) -> UserContext:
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
    return UserContext(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        roles=[role.name for role in roles],
        scopes=scopes,
        data_sources=sources,
    )


async def _run(
    settings: Settings,
    suite: BusinessSuiteSpec,
    *,
    use_rag: bool,
    use_memory: bool,
    report_dir: Path,
    write: bool,
) -> int:
    user = await _load_user(settings)
    factory = get_sessionmaker(settings)
    retriever = None
    if use_rag:
        async with factory() as session:
            retriever = await load_retriever(session, get_catalog(settings.semantic_dir), settings)
    memories = []
    if use_memory:
        memories = await MemoryRepository(factory).active_for_user(user.id, org_id="default")

    llm = build_llm_client(settings)
    agent = build_agent_runner(settings, llm=llm)
    try:
        report = await BusinessEvalRunner(
            agent,
            user,
            retriever=retriever,
            memories=memories,
        ).run_suite(suite)
    finally:
        close_llm = getattr(llm, "aclose", None)
        if close_llm is not None:
            await close_llm()
        await dispose_engine()

    print(json.dumps(report.metrics.model_dump(), ensure_ascii=False, indent=2))
    if write:
        json_path, md_path = write_report(report, report_dir)
        print(f"report: {json_path}")
        print(f"report: {md_path}")
    return 0 if report.metrics.passed_cases == report.metrics.total_cases else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a business conversation eval suite")
    parser.add_argument("--suite", default="business")
    parser.add_argument("--suite-file", type=Path, default=None)
    parser.add_argument("--warehouse", type=Path, default=None)
    parser.add_argument("--report-dir", type=Path, default=None)
    parser.add_argument("--no-report", action="store_true")
    parser.add_argument("--no-rag", action="store_true")
    parser.add_argument("--no-memory", action="store_true")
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
    if not settings.llm_api_key:
        print("business eval requires LLM_API_KEY (put it in .env)")
        return 2
    suite_path = args.suite_file or settings.eval_suite_dir / f"{args.suite}.json"
    payload = json.loads(suite_path.read_text(encoding="utf-8"))
    suite = BusinessSuiteSpec.model_validate(payload)
    return asyncio.run(
        _run(
            settings,
            suite,
            use_rag=not args.no_rag,
            use_memory=not args.no_memory,
            report_dir=args.report_dir or Path("app/evals/reports"),
            write=not args.no_report,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
