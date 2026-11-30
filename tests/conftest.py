"""Shared pytest fixtures. No network or real LLM calls."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import PROJECT_ROOT, Settings
from app.data.build_warehouse import build_warehouse
from app.db.init import seed
from app.db.models import Base
from app.db.session import dispose_engine, get_engine
from app.semantic.catalog import SemanticCatalog
from app.semantic.loader import load_validated_bundle, sync_bundle
from app.semantic.models import SemanticBundle
from app.sql.executor import ReadOnlyExecutor
from app.sql.guard import GuardPolicy
from app.sql.policies import build_guard_policy

SEMANTIC_DIR = PROJECT_ROOT / "app" / "semantic"
SUITE_DIR = PROJECT_ROOT / "app" / "evals" / "suites"


@pytest.fixture(autouse=True)
async def _dispose_engines() -> AsyncIterator[None]:
    yield
    await dispose_engine()


@pytest.fixture(scope="session")
def warehouse_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("warehouse") / "warehouse.duckdb"
    build_warehouse(path, force=True)
    return path


@pytest.fixture(scope="session")
def semantic_bundle() -> SemanticBundle:
    return load_validated_bundle(SEMANTIC_DIR)


@pytest.fixture(scope="session")
def catalog(semantic_bundle: SemanticBundle) -> SemanticCatalog:
    return SemanticCatalog(semantic_bundle)


@pytest.fixture(scope="session")
def guard_policy(semantic_bundle: SemanticBundle) -> GuardPolicy:
    return build_guard_policy(semantic_bundle.warehouse, max_rows=1000)


@pytest.fixture
def executor(warehouse_path: Path, guard_policy: GuardPolicy) -> ReadOnlyExecutor:
    return ReadOnlyExecutor(warehouse_path, guard_policy, timeout_ms=5000)


@pytest.fixture
def app_settings(tmp_path: Path, warehouse_path: Path) -> Settings:
    return Settings(
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'meta.db').as_posix()}",
        duckdb_path=warehouse_path,
        redis_url="",
        semantic_dir=SEMANTIC_DIR,
        eval_suite_dir=SUITE_DIR,
        llm_api_key="",
        app_env="test",
        jwt_secret="test-jwt-secret-that-is-long-enough-for-hs256",
        vector_backend="none",
        embedding_backend="none",
        chroma_path=tmp_path / "chroma",
        embedding_cache_path=tmp_path / "fastembed_cache",
    )


@pytest.fixture
async def metadata_engine(app_settings: Settings):  # noqa: ANN201
    engine = get_engine(app_settings)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    return engine


@pytest.fixture
async def session_factory(
    metadata_engine,  # noqa: ANN001
) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(metadata_engine, expire_on_commit=False)


@pytest.fixture
async def session(session_factory: async_sessionmaker[AsyncSession]):  # noqa: ANN201
    async with session_factory() as database_session:
        yield database_session


DEMO_PASSWORD = "test-password"


@pytest.fixture(scope="session")
def demo_password() -> str:
    return DEMO_PASSWORD


@pytest.fixture
async def seeded_session(
    session: AsyncSession,
    semantic_bundle: SemanticBundle,
) -> AsyncSession:
    await seed(session, demo_password=DEMO_PASSWORD)
    await sync_bundle(session, semantic_bundle)
    # Mirror production: the second seed installs column masks once the
    # catalog exists.
    await seed(session, demo_password=DEMO_PASSWORD)
    await session.commit()
    return session


@pytest.fixture
async def api_client_factory(app_settings: Settings, metadata_engine):  # noqa: ANN001, ANN201
    import httpx

    from app.main import create_app

    clients: list[httpx.AsyncClient] = []

    async def factory(
        llm_client=None,  # noqa: ANN001
        settings: Settings | None = None,
        rate_limiter=None,  # noqa: ANN001
    ):  # noqa: ANN202
        application = create_app(
            settings or app_settings,
            llm_client=llm_client,
            rate_limiter=rate_limiter,
        )
        transport = httpx.ASGITransport(app=application)
        client = httpx.AsyncClient(transport=transport, base_url="http://test")
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.aclose()


@pytest.fixture
async def api_client(api_client_factory):  # noqa: ANN001, ANN201
    return await api_client_factory()


@pytest.fixture
def auth_headers_factory(api_client, demo_password: str):  # noqa: ANN001, ANN201
    async def factory(username: str) -> dict[str, str]:
        response = await api_client.post(
            "/api/v1/auth/login",
            json={"username": username, "password": demo_password},
        )
        assert response.status_code == 200, response.text
        token = response.json()["data"]["access_token"]
        return {"Authorization": f"Bearer {token}"}

    return factory


@pytest.fixture
async def auth_headers(api_client, seeded_session: AsyncSession) -> dict[str, str]:
    response = await api_client.post(
        "/api/v1/auth/login",
        json={"username": "alice", "password": DEMO_PASSWORD},
    )
    assert response.status_code == 200, response.text
    token = response.json()["data"]["access_token"]
    return {"Authorization": f"Bearer {token}"}
