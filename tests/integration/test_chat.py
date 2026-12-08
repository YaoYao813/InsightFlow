"""Chat SSE: auth, agent success, clarification and LLM failure."""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import InMemoryRateLimiter
from app.db.models import AgentRun, AppUser, Conversation, DataSource, Message, QueryAudit, ToolCall
from app.db.repositories.conversations import ConversationRepository
from app.llm.fake import FakeLlmClient


def _intent_response(
    *,
    metrics: list[str],
    start: str | None = None,
    end: str | None = None,
    needs_clarification: bool = False,
) -> dict:
    return {
        "intent": "metric_query",
        "metrics": metrics,
        "time_range": {"start": start, "end": end} if start and end else None,
        "dimensions": [],
        "needs_clarification": needs_clarification,
        "clarification_question": None,
        "clarification_options": [],
    }


async def test_chat_requires_authentication(api_client: httpx.AsyncClient) -> None:
    response = await api_client.post("/api/v1/chat", json={"message": "2025 年 GMV 是多少？"})
    assert response.status_code == 401


async def test_chat_success_streams_events_and_persists(
    api_client_factory,  # noqa: ANN001
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
    session_factory,  # noqa: ANN001
) -> None:
    llm = FakeLlmClient(
        [
            _intent_response(metrics=["order_count"], start="2025-11-01", end="2025-11-30"),
            {
                "sql": (
                    "SELECT COUNT(DISTINCT order_id) AS order_count FROM fact_order "
                    "WHERE order_status <> 'cancelled' "
                    "AND order_date_key >= DATE '2025-11-01' "
                    "AND order_date_key < DATE '2025-12-01'"
                ),
                "explanation": "统计 2025 年 11 月支付订单数",
            },
        ]
    )
    client = await api_client_factory(llm)
    response = await client.post(
        "/api/v1/chat",
        json={"message": "2025 年 11 月支付订单数是多少？"},
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    body = response.text
    assert "event: status" in body
    assert "event: tool_call" in body
    assert "event: sql" in body
    assert "event: table" in body
    assert "event: citation" in body
    assert "event: message" in body
    assert "event: done" in body
    assert "order_count" in body
    assert "error" not in body.split("event: done")[0].split("event: table")[0]

    async with session_factory() as session:
        runs = list((await session.execute(select(AgentRun))).scalars())
        assert len(runs) == 1
        assert runs[0].status == "success"
        assert runs[0].answer
        assert runs[0].prompt_tokens == 2
        assert runs[0].completion_tokens == 2
        assert runs[0].step_count >= 7
        assert runs[0].result_snapshot is not None
        snapshot = runs[0].result_snapshot
        assert snapshot["columns"][0]["name"] == "order_count"
        assert snapshot["row_count"] == 1
        assert len(snapshot["rows"]) == 1

        conversations = list((await session.execute(select(Conversation))).scalars())
        assert len(conversations) == 1
        messages = list((await session.execute(select(Message))).scalars())
        assert {message.role for message in messages} == {"user", "assistant"}

        tool_calls = list((await session.execute(select(ToolCall))).scalars())
        assert {"sql_validate", "sql_execute"} <= {call.tool_name for call in tool_calls}
        assert all(call.success for call in tool_calls)

        audits = list((await session.execute(select(QueryAudit))).scalars())
        assert len(audits) == 1
        assert audits[0].status == "allowed"
        assert audits[0].row_count == 1


async def test_chat_clarifies_ambiguous_time(
    api_client_factory,  # noqa: ANN001
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
    session_factory,  # noqa: ANN001
) -> None:
    llm = FakeLlmClient([_intent_response(metrics=["gmv"])])
    client = await api_client_factory(llm)
    response = await client.post(
        "/api/v1/chat",
        json={"message": "本月 GMV 是多少？"},
        headers=auth_headers,
    )
    body = response.text
    assert "event: clarify" in body
    assert "请" in body or "时间范围" in body
    assert "event: sql" not in body
    assert "event: done" in body
    assert '"status": "clarify"' in body

    async with session_factory() as session:
        run = (await session.execute(select(AgentRun))).scalars().first()
        assert run is not None
        assert run.status == "clarify"
        assert run.result_snapshot is None


async def test_chat_refuses_out_of_domain_question(
    api_client_factory,  # noqa: ANN001
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
    session_factory,  # noqa: ANN001
) -> None:
    llm = FakeLlmClient(
        [
            {
                "intent": "unknown",
                "metrics": [],
                "time_range": None,
                "dimensions": [],
                "needs_clarification": False,
            }
        ]
    )
    client = await api_client_factory(llm)
    response = await client.post(
        "/api/v1/chat",
        json={"message": "今天天气怎么样？"},
        headers=auth_headers,
    )
    body = response.text
    assert "event: refusal" in body
    assert "event: sql" not in body
    assert '"status": "refused"' in body

    async with session_factory() as session:
        run = (await session.execute(select(AgentRun))).scalars().first()
        assert run is not None
        assert run.status == "refused"


async def test_chat_reports_missing_llm_key(
    api_client: httpx.AsyncClient,
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    response = await api_client.post(
        "/api/v1/chat",
        json={"message": "2025 年 GMV 是多少？"},
        headers=auth_headers,
    )
    body = response.text
    assert response.status_code == 200
    assert "event: error" in body
    assert '"code": 3001' in body
    assert "LLM is not configured" in body
    assert '"status": "error"' in body


async def test_chat_rate_limit_returns_429(
    api_client_factory,  # noqa: ANN001
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
    app_settings,  # noqa: ANN001
) -> None:
    client = await api_client_factory(
        settings=app_settings.model_copy(update={"chat_rate_limit": 1}),
        rate_limiter=InMemoryRateLimiter(),
    )
    first = await client.post(
        "/api/v1/chat",
        json={"message": "2025 年 GMV 是多少？"},
        headers=auth_headers,
    )
    assert first.status_code == 200
    second = await client.post(
        "/api/v1/chat",
        json={"message": "2025 年 GMV 是多少？"},
        headers=auth_headers,
    )
    assert second.status_code == 429
    assert second.json()["code"] == 1005
    assert int(second.headers["Retry-After"]) >= 1


@pytest.mark.parametrize("message", ["", "x" * 2001])
async def test_chat_validates_message(
    api_client: httpx.AsyncClient,
    auth_headers: dict[str, str],
    message: str,
) -> None:
    response = await api_client.post(
        "/api/v1/chat", json={"message": message}, headers=auth_headers
    )
    assert response.status_code == 400
    assert response.json()["code"] == 1001


async def test_chat_injects_l1_history(
    api_client_factory,  # noqa: ANN001
    seeded_session: AsyncSession,
    auth_headers: dict[str, str],
    session_factory,  # noqa: ANN001
) -> None:
    alice = (
        await seeded_session.execute(select(AppUser).where(AppUser.username == "alice"))
    ).scalar_one()
    source = (
        await seeded_session.execute(select(DataSource).where(DataSource.name == "local_duckdb"))
    ).scalar_one()
    conversations = ConversationRepository(session_factory)
    conversation = await conversations.get_or_create(
        user_id=alice.id,
        conversation_id=None,
        data_source_id=source.id,
        title="历史会话",
    )
    await conversations.add_message(conversation.id, role="user", content="上一轮问的是渠道 GMV")
    await conversations.add_message(
        conversation.id, role="assistant", content="上一轮结论：广告渠道下降"
    )

    llm = FakeLlmClient(
        [
            _intent_response(metrics=["order_count"], start="2025-01-01", end="2025-12-31"),
            {
                "sql": (
                    "SELECT COUNT(DISTINCT order_id) AS order_count FROM fact_order "
                    "WHERE order_status <> 'cancelled' "
                    "AND order_date_key BETWEEN DATE '2025-01-01' AND DATE '2025-12-31'"
                )
            },
        ]
    )
    client = await api_client_factory(llm)
    response = await client.post(
        "/api/v1/chat",
        json={"message": "那订单数呢？", "conversation_id": str(conversation.id)},
        headers=auth_headers,
    )
    assert response.status_code == 200
    assert "event: table" in response.text
    intent_prompt = llm.calls[0][1].content
    assert "上一轮问的是渠道 GMV" in intent_prompt
    assert "上一轮结论：广告渠道下降" in intent_prompt
