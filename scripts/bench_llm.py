"""Measure LLM latency, TTFT and throughput on representative agent prompts.

Usage:
    python scripts/bench_llm.py --runs 5 --stream
    python scripts/bench_llm.py --runs 5 --no-stream

The script only reads the semantic bundle and calls the configured LLM; it does
not touch PostgreSQL, DuckDB or the audit tables.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
import uuid
from dataclasses import dataclass
from typing import Any

from app.context.assembler import ContextAssembler
from app.context.prompts import build_intent_messages, build_sql_messages
from app.core.auth import UserContext
from app.core.config import get_settings
from app.llm.factory import build_llm_client
from app.llm.models import LlmMessage, parse_json_object
from app.semantic.catalog import SemanticCatalog
from app.semantic.loader import load_bundle


@dataclass(frozen=True)
class BenchCase:
    name: str
    kind: str
    question: str
    intent: dict[str, Any] | None = None
    max_tokens: int = 800


CASES = [
    BenchCase(
        name="intent-order-count",
        kind="intent",
        question="2025 年 11 月支付订单数是多少？",
        max_tokens=400,
    ),
    BenchCase(
        name="intent-refund-by-category",
        kind="intent",
        question="2025 年各品类的退款金额是多少？",
        max_tokens=400,
    ),
    BenchCase(
        name="sql-order-count",
        kind="sql",
        question="2025 年 11 月支付订单数是多少？",
        intent={
            "intent": "metric_query",
            "metrics": ["order_count"],
            "time_range": {"start": "2025-11-01", "end": "2025-11-30"},
            "dimensions": [],
            "needs_clarification": False,
        },
    ),
    BenchCase(
        name="sql-refund-by-category",
        kind="sql",
        question="2025 年各品类的退款金额是多少？",
        intent={
            "intent": "metric_query",
            "metrics": ["refund_amount"],
            "time_range": {"start": "2025-01-01", "end": "2025-12-31"},
            "dimensions": ["category"],
            "needs_clarification": False,
        },
    ),
    BenchCase(
        name="sql-gmv-ranking",
        kind="sql",
        question="2025 年 GMV 最高的前 5 个品类是哪些？",
        intent={
            "intent": "ranking",
            "metrics": ["gmv"],
            "time_range": {"start": "2025-01-01", "end": "2025-12-31"},
            "dimensions": ["category"],
            "needs_clarification": False,
        },
    ),
]


def _stats(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, int(len(ordered) * 0.95) - 1))
    return {
        "mean": round(statistics.mean(values), 2),
        "p50": round(statistics.median(values), 2),
        "p95": round(ordered[rank], 2),
        "max": round(max(values), 2),
    }


def _build_messages(
    case: BenchCase,
    assembler: ContextAssembler,
    user: UserContext,
) -> list[LlmMessage]:
    context = assembler.assemble(case.question, user)
    if case.kind == "intent":
        return build_intent_messages(case.question, context, user.roles)
    if case.intent is None:
        raise ValueError(f"{case.name} needs an intent")
    narrowed = assembler.narrow(context, case.intent.get("metrics", []))
    return build_sql_messages(
        case.question,
        narrowed,
        json.dumps(case.intent, ensure_ascii=False),
    )


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    settings = get_settings()
    if not settings.llm_api_key:
        raise SystemExit("LLM_API_KEY is not configured")
    user = UserContext(
        id=uuid.uuid4(),
        username="bench",
        roles=["admin"],
        scopes=["admin:*"],
    )
    catalog = SemanticCatalog(load_bundle(settings.semantic_dir))
    assembler = ContextAssembler(catalog, settings)
    llm = build_llm_client(settings)
    summaries: list[dict[str, Any]] = []
    try:
        for case in CASES:
            messages = _build_messages(case, assembler, user)
            records: list[dict[str, Any]] = []
            for index in range(args.runs):
                started = time.perf_counter()
                response = await llm.complete(
                    messages,
                    json_mode=True,
                    max_tokens=case.max_tokens,
                    stream=args.stream,
                )
                elapsed_ms = (time.perf_counter() - started) * 1000
                try:
                    parse_json_object(response.content)
                    json_valid = True
                except Exception:  # noqa: BLE001 - benchmark records, never raises
                    json_valid = False
                records.append(
                    {
                        "run": index,
                        "latency_ms": response.latency_ms or round(elapsed_ms),
                        "ttft_ms": response.ttft_ms,
                        "connect_ms": response.connect_ms,
                        "prompt_tokens": response.usage.prompt_tokens,
                        "completion_tokens": response.usage.completion_tokens,
                        "json_valid": json_valid,
                    }
                )
            latencies = [float(record["latency_ms"]) for record in records]
            ttfts = [float(record["ttft_ms"]) for record in records if record["ttft_ms"]]
            completion = [record["completion_tokens"] for record in records]
            summaries.append(
                {
                    "name": case.name,
                    "kind": case.kind,
                    "runs": len(records),
                    "latency_ms": _stats(latencies),
                    "ttft_ms": _stats(ttfts),
                    "first_call_connect_ms": records[0]["connect_ms"],
                    "prompt_tokens_mean": round(
                        statistics.mean(record["prompt_tokens"] for record in records), 1
                    ),
                    "completion_tokens_mean": round(statistics.mean(completion), 1),
                    "tokens_per_second_mean": round(
                        statistics.mean(completion) / (statistics.mean(latencies) / 1000), 1
                    ),
                    "json_valid": sum(1 for record in records if record["json_valid"]),
                    "records": records,
                }
            )
    finally:
        close_llm = getattr(llm, "aclose", None)
        if close_llm is not None:
            await close_llm()
    return {
        "model": settings.llm_model,
        "stream": args.stream,
        "runs_per_case": args.runs,
        "cases": summaries,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark InsightFlow LLM prompts")
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--stream", dest="stream", action="store_true", default=True)
    parser.add_argument("--no-stream", dest="stream", action="store_false")
    args = parser.parse_args(argv)
    payload = asyncio.run(_run(args))
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
