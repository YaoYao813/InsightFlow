"""Health/readiness endpoints."""

from __future__ import annotations

import httpx


async def test_health(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body == {"status": "ok", "service": "insightflow", "version": "0.1.0"}


async def test_ready(api_client: httpx.AsyncClient, metadata_engine) -> None:  # noqa: ANN001
    response = await api_client.get("/ready")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert body["checks"]["postgres"] == "ok"
    assert body["checks"]["olap"] == "ok"
    assert body["checks"]["redis"] == "disabled"
    assert body["checks"]["vector"] == "disabled"


async def test_ready_reports_empty_vector_index(
    api_client_factory,  # noqa: ANN001
    app_settings,  # noqa: ANN001
    tmp_path,  # noqa: ANN001
) -> None:
    settings = app_settings.model_copy(
        update={
            "vector_backend": "chroma",
            "embedding_backend": "fastembed",
            "chroma_path": tmp_path / "chroma",
        }
    )
    client = await api_client_factory(settings=settings)
    response = await client.get("/ready")
    assert response.status_code == 200
    assert response.json()["checks"]["vector"] == "empty"


async def test_ready_reports_vector_count(
    api_client_factory,  # noqa: ANN001
    app_settings,  # noqa: ANN001
    tmp_path,  # noqa: ANN001
) -> None:
    from app.rag.vector_store import ChromaVectorStore, VectorRecord

    chroma_path = tmp_path / "chroma"
    store = ChromaVectorStore(chroma_path)
    store.upsert(
        [
            VectorRecord(
                id="chunk-1",
                text="GMV 成交总额",
                embedding=[1.0, 0.0],
                metadata={"source_type": "metric"},
            )
        ]
    )
    settings = app_settings.model_copy(
        update={
            "vector_backend": "chroma",
            "embedding_backend": "fastembed",
            "chroma_path": chroma_path,
        }
    )
    client = await api_client_factory(settings=settings)
    response = await client.get("/ready")
    assert response.status_code == 200
    assert response.json()["checks"]["vector"] == "ok:1"


async def test_docs_disabled_in_production(
    api_client_factory,  # noqa: ANN001
    app_settings,  # noqa: ANN001
) -> None:
    production = app_settings.model_copy(
        update={
            "app_env": "production",
            "jwt_secret": "x" * 40,
            "llm_api_key": "test-key",
        }
    )
    client = await api_client_factory(settings=production)
    for path in ("/docs", "/redoc", "/openapi.json"):
        response = await client.get(path)
        assert response.status_code == 404, path


async def test_request_id_roundtrip(api_client: httpx.AsyncClient) -> None:
    response = await api_client.get("/health", headers={"X-Request-ID": "req_test_123"})
    assert response.headers["X-Request-ID"] == "req_test_123"
