"""PostgreSQL-only security integration checks (CI service container)."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import select

from app.core.config import PROJECT_ROOT, Settings
from app.db.init import seed
from app.db.models import DataSource, Role, RoleDataSource
from app.db.repositories.policies import SecurityPolicyRepository
from app.db.session import dispose_engine, get_sessionmaker
from app.semantic.loader import sync_bundle
from app.semantic.models import SemanticBundle
from app.sql.executor import ReadOnlyExecutor
from app.sql.policies import get_default_guard_policy

pytestmark = pytest.mark.postgres

SEMANTIC_DIR = PROJECT_ROOT / "app" / "semantic"


@pytest.fixture(scope="module")
def postgres_settings(warehouse_path) -> Settings:  # noqa: ANN001
    url = os.environ.get("POSTGRES_TEST_URL")
    if not url:
        pytest.skip("POSTGRES_TEST_URL is not set")
    return Settings(
        database_url=url,
        duckdb_path=warehouse_path,
        semantic_dir=SEMANTIC_DIR,
        redis_url="",
        app_env="test",
        jwt_secret="test-jwt-secret-that-is-long-enough-for-hs256",
        vector_backend="none",
        embedding_backend="none",
    )


async def test_postgres_rls_and_masking(
    postgres_settings: Settings,
    semantic_bundle: SemanticBundle,
) -> None:
    factory = get_sessionmaker(postgres_settings)
    try:
        async with factory() as session:
            await seed(session, demo_password="test-password")
            await sync_bundle(session, semantic_bundle)
            await seed(session, demo_password="test-password")
            await session.commit()

            source = (
                await session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
            ).scalar_one()
            operations = (
                await session.execute(select(Role).where(Role.name == "operations"))
            ).scalar_one()
            grant = (
                await session.execute(
                    select(RoleDataSource).where(
                        RoleDataSource.role_id == operations.id,
                        RoleDataSource.data_source_id == source.id,
                    )
                )
            ).scalar_one()
            assert grant.can_query is True

            repository = SecurityPolicyRepository(factory)
            policy_set = await repository.load(["operations"], source.id)
            assert policy_set.flags.enforce_rls is True
            assert policy_set.flags.enforce_masking is True
            assert policy_set.flags.bypass_rls is False

        executor = ReadOnlyExecutor(
            postgres_settings.duckdb_path,
            get_default_guard_policy(SEMANTIC_DIR, postgres_settings.query_max_rows),
            timeout_ms=5000,
        )
        result = executor.execute(
            "SELECT COUNT(*) AS n FROM fact_order",
            rls_rules=policy_set.rls_rules,
            mask_rules=policy_set.mask_rules,
            require_rls_coverage=True,
            required_pii=policy_set.pii_columns,
        )
        assert result.rows == [[1320]]
        assert result.rls_applied is True

        masked = executor.execute(
            "SELECT email_masked FROM dim_user ORDER BY user_id LIMIT 1",
            rls_rules=policy_set.rls_rules,
            mask_rules=policy_set.mask_rules,
            require_rls_coverage=True,
            required_pii=policy_set.pii_columns,
        )
        assert masked.rows[0][0] == "u****.com"
    finally:
        await dispose_engine()


async def test_postgres_rag_ingest_and_retrieval(
    postgres_settings: Settings,
    semantic_bundle: SemanticBundle,
) -> None:
    from app.rag.ingest import build_all_documents
    from app.rag.repository import RagRepository
    from app.rag.retrieval import load_retriever
    from app.semantic.catalog import get_catalog

    factory = get_sessionmaker(postgres_settings)
    try:
        async with factory() as session:
            await seed(session, demo_password="test-password")
            await sync_bundle(session, semantic_bundle)
            await seed(session, demo_password="test-password")
            await session.commit()
            source = (
                await session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
            ).scalar_one()
            documents = build_all_documents(
                semantic_dir=SEMANTIC_DIR,
                docs_root=PROJECT_ROOT,
                include_docs=False,
            )
            stats = await RagRepository(session).ingest(documents, data_source_id=source.id)
            await session.commit()
            assert stats.created + stats.updated + stats.skipped == len(documents)
            retriever = await load_retriever(session, get_catalog(SEMANTIC_DIR))
            hits = retriever.search(
                "GMV 口径",
                roles=["finance"],
                data_source_id=source.id,
                top_k=5,
            )
            assert any(hit.source_type == "metric" and hit.source_id == "gmv" for hit in hits)
    finally:
        await dispose_engine()
