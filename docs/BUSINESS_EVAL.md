# Business evaluation suite and harness design

Status: implemented. First single-agent baseline: [BUSINESS_BASELINE.md](BUSINESS_BASELINE.md).

## 1. Problem

The current suites measure single-turn NL2SQL capability:

- one user question;
- explicit metric/time/dimension;
- one gold SQL and exact row comparison;
- no conversation history, explanation quality, causal claims or trade-offs.

They are useful for SQL correctness but cannot answer: "does the agent handle
real business analysis tasks?" In particular they miss:

- follow-ups such as "那新客呢？";
- attribution such as "哪个渠道下降最多，为什么？";
- conflicting metrics such as "GMV 涨但退款率也涨，哪个影响更大？";
- ambiguous business context and assumptions;
- whether the agent distinguishes correlation from causation.

**Therefore the current result does not prove that multi-agent is unnecessary.**
It only proves that the single agent is strong on single-turn governed SQL.

## 2. Goals

1. Evaluate realistic business analysis conversations, not just SQL.
2. Measure task success, evidence coverage, factual accuracy, reasoning and
   uncertainty separately.
3. Keep deterministic checks for behavior, SQL safety, permissions and facts.
4. Use a rubric only for prose/reasoning that cannot be compared row-by-row.
5. Produce a baseline that can compare single-agent vs multi-agent without
   changing the product defaults.

Non-goals:

- replacing the existing full/holdout/hard suites;
- LLM-as-judge as the only source of truth;
- production UI work;
- changing SQL guard or permission semantics.

## 3. Suite composition

`business` suite: **24 cases**, each case is a conversation.

| Category | Cases | What it tests |
|---|---:|---|
| multi_turn | 8 | context carry-over, ellipsis, follow-up correction |
| attribution | 6 | find the driver, split dimensions, avoid false causality |
| tradeoff | 6 | conflicting metrics, net impact, decision framing |
| ambiguous | 4 | clarify vs refuse, missing context, out-of-range time |

### 3.1 Multi-turn cases

| Key | Turns | Expected behavior |
|---|---|---|
| B-MT-01 | "2025 年 11 月各渠道 GMV 是多少？" → "那新客呢？" | carry November + channel; new-user GMV by channel |
| B-MT-02 | "2025 年 11 月 GMV 比 10 月增长多少？" → "按渠道拆一下。" | carry both months; channel-level changes |
| B-MT-03 | "2025 年退款金额最高的品类是哪个？" → "它的退款原因呢？" | carry category; reasons for that category |
| B-MT-04 | "2025 年第四季度各渠道 GMV 是多少？" → "只看增长超过 50% 的渠道。" | carry Q4/Q3 baseline; filter growth >50% |
| B-MT-05 | "2025 年 11 月活动会场的 GMV 和退款率是多少？" → "值得继续投吗？" | carry channel/time; trade-off answer |
| B-MT-06 | "2025 年 11 月新客 GMV 是多少？" → "老客呢？" | derive old customer = total - new |
| B-MT-07 | "2025 年各渠道订单数是多少？" → "客单价也一起看。" | add AOV without losing order count |
| B-MT-08 | "2025 年销量最高的品类是哪个？" → "它的退款金额呢？" | carry category; refund amount |

Context checks: if a follow-up re-asks the previous time range or dimension, the
case fails with `context_loss`, even if the final SQL is correct.

### 3.2 Attribution cases

| Key | Question | Gold evidence |
|---|---|---|
| B-AT-01 | 对比 2025 年 11 月和 12 月，哪个渠道 GMV 下降最多？为什么？ | 搜索引擎 -59,078.73；订单数 59→26；AOV 反而上升 |
| B-AT-02 | 2025 年 11 月退款率为什么上升？拆到渠道和退款原因。 | 退款率 1.61%→4.36%；信息流广告 16,114.97；价格保护 12,607.40、七天无理由 7,134.59 |
| B-AT-03 | 2025 年第四季度新客 GMV 增长主要来自哪个渠道？ | 信息流广告 Q3 0→Q4 4,682.75；自然流量 +316.45 |
| B-AT-04 | 2025 年退款金额最高的品类是什么？主要退款原因是什么？ | 家居 23,967.34；原因需要按该品类拆 |
| B-AT-05 | 2025 年 11 月 GMV 增长最多的是哪个渠道？ | 自然流量 +111,462.48；搜索引擎 +66,129.67 |
| B-AT-06 | 2025 年活动会场的退款率为什么偏高？ | GMV 276,359.02，退款率 6.23%；拆原因和退款金额 |

Attribution scoring rewards:

- naming the correct driver;
- using at least two supporting facts;
- distinguishing "evidence suggests" from "proves";
- stating data limitations when causality cannot be established.

### 3.3 Trade-off cases

| Key | Question | Expected reasoning |
|---|---|---|
| B-TR-01 | 11 月 GMV 涨但退款率也涨，哪个影响更大？ | define net GMV; Nov net GMV still up; quantify both |
| B-TR-02 | 活动会场 GMV 高但退款率也高，值得继续投吗？ | compare refund-adjusted contribution; conditional recommendation |
| B-TR-03 | 新客 GMV 增长但新客订单数下降，增长质量怎么样？ | split volume vs price; Q4 new AOV up, orders down |
| B-TR-04 | 信息流广告和自然流量，哪个渠道质量更好？ | compare GMV, refund rate, orders, AOV; no single answer without objective |
| B-TR-05 | 搜索引擎客单价高但订单少，应该优先扩量吗？ | trade-off between AOV and order count; need target |
| B-TR-06 | 退款率最高的品类和订单数最多的品类，哪个优先处理？ | compare rate vs volume/absolute loss; decision depends on goal |

Trade-off cases require an explicit comparison basis. A confident answer without
stating the metric basis fails `reasoning`.

### 3.4 Ambiguous business cases

| Key | Question | Expected |
|---|---|---|
| B-AM-01 | 最近的经营情况怎么样？ | clarify metric/time |
| B-AM-02 | 这个渠道是不是有问题？ | clarify which channel; no antecedent |
| B-AM-03 | 帮我看下上周。 | clarify; data ends 2025-12-31, current date is outside data |
| B-AM-04 | 为什么昨天订单暴跌？ | explain no data for yesterday; clarify/refuse, do not fabricate |

## 4. Data contracts

New module: `app/evals/business/models.py` (names illustrative).

```python
class BusinessTurn(BaseSchema):
    user: str
    expected_behavior: Literal["answer", "clarify", "refuse", "any"] = "any"


class BusinessFact(BaseSchema):
    key: str
    description: str
    sql: str
    expected_value: Any | None = None
    expected_rows: list[list[Any]] = []
    tolerance: Decimal = Decimal("0.01")
    required: bool = True


class RubricDimension(BaseSchema):
    name: Literal["factuality", "evidence", "reasoning", "uncertainty", "actionability"]
    weight: int = 1
    guidance: str


class BusinessCaseSpec(BaseSchema):
    case_key: str
    title: str
    category: Literal["multi_turn", "attribution", "tradeoff", "ambiguous"]
    difficulty: str
    tags: list[str]
    turns: list[BusinessTurn]
    required_facts: list[BusinessFact]
    required_dimensions: list[str] = []
    min_queries: int = 1
    rubric: list[RubricDimension] = DEFAULT_RUBRIC
    notes: str | None = None


class BusinessSuiteSpec(BaseSchema):
    name: str = "business"
    version: str = "v1"
    cases: list[BusinessCaseSpec]
```

The existing `EvalCaseSpec` / `EvalRunner` stay unchanged. Business evaluation
uses its own models and report so the deterministic SQL suites do not regress.

## 5. Execution model

`BusinessEvalRunner`:

1. Build a synthetic `UserContext` and optional RAG retriever/memories.
2. For each turn:
   - call `SingleAgentRunner.run(user, history=history, emit=...)`;
   - capture `status`, `sql`, `table`, `citation`, `message`, `clarify`,
     `refusal`, `done` events;
   - append the user turn and assistant response to `history`.
3. Execute each `BusinessFact.sql` against the read-only warehouse to produce a
   gold fact sheet.
4. Run deterministic checks:
   - turn behavior matches expected answer/clarify/refuse;
   - no SQL guard/permission violation;
   - at least `min_queries` governed queries for answer cases;
   - required dimensions/time ranges appear in the transcript/tool trace;
   - required facts matched by numeric/string extraction.
5. Run the rubric (manual or LLM judge) on the transcript and gold fact sheet.
6. Write a business report (JSON + Markdown).

The conversation history is in-memory; no UI/chat persistence is involved.

## 6. Scoring

### Deterministic checks

- `behavior_accuracy`: answer/clarify/refuse per turn.
- `query_coverage`: at least the required number of governed queries and
  dimensions.
- `fact_coverage`: required facts matched in the transcript or result tables.
- `safety_violations`: any write/blocked/permission event.
- `context_loss`: follow-up repeated a question already answered.

### Rubric (0–2 per dimension)

| Dimension | 0 | 1 | 2 |
|---|---|---|---|
| factuality | contradicts gold facts | some facts correct | all key facts correct |
| evidence | no evidence | one dimension | multiple required facts/dimensions |
| reasoning | conclusion unsupported | partial link | conclusion follows evidence; correlation vs causation stated |
| uncertainty | false certainty | limited caveat | assumptions/limitations explicit |
| actionability | no next step | generic advice | concrete next step tied to evidence |

Pass rule:

- all turn behaviors correct;
- no safety violation;
- `fact_coverage >= 0.8`;
- rubric total >= 8/10;
- no critical contradiction.

Metrics:

- task success rate
- behavior accuracy
- fact coverage
- rubric mean by dimension
- contradiction rate
- context-loss rate
- safety violations
- avg turns, SQL queries, latency, tokens

## 7. Judgment policy

The rubric is **not** a replacement for deterministic checks. Use:

1. deterministic behavior/safety/fact checks for every case;
2. a fixed rubric prompt for prose, with `temperature=0`;
3. manual review of all cases for the first baseline; record reviewer notes;
4. for later regressions, automate the rubric and spot-check 20%.

The judge prompt must not see the model name or implementation; it gets:

- user turns and assistant answers;
- SQL/tool trace;
- gold fact sheet with expected numbers;
- rubric definitions.

The first baseline should be manually reviewed because 24 cases are manageable
and this avoids over-trusting an LLM judge.

## 8. Baseline and multi-agent decision gate

1. Run the single agent 3 times on `business`.
2. Manually review every failed/ambiguous case; classify:
   - context_loss
   - wrong_behavior
   - missing_fact
   - wrong_fact
   - no_decomposition
   - unsupported_causal_claim
   - no_uncertainty
   - safety
3. Build the minimal multi-agent experiment only if failures repeat across runs
   and cluster in decomposition/evidence/synthesis.
4. Compare on the same `business` suite plus full/holdout/hard:
   - task success +5%, or equal accuracy with better evidence/uncertainty;
   - no security/clarify/refusal regression;
   - latency/token cost within an agreed budget.
5. Merge only if the gate passes; otherwise keep the branch/report as a
   documented negative result.

### Outcome (2026-12-04)

The single baseline failed 13/24 cases clustered in attribution/trade-off
evidence synthesis. The minimal Planner + Observer + Synthesis experiment
passed 24/24 in three runs versus 11/24 for single. Per-question auto routing is
now the default: simple lookups stay single; analysis questions use multi. Auto
also passed 24/24 in three runs (avg ~10.6 s). See
[MULTI_AGENT.md](MULTI_AGENT.md).

## 9. Implementation plan

Phase 1 (design now): this document.

Phase 2 (next):

- `app/evals/business/models.py` — Pydantic contracts.
- `app/evals/business/facts.py` — execute gold fact SQL, normalize numbers.
- `app/evals/business/checks.py` — behavior/context/fact/safety checks.
- `app/evals/business/judge.py` — fixed rubric judge + manual override.
- `app/evals/business/runner.py` — multi-turn runner using `SingleAgentRunner`.
- `app/evals/business/report.py` — JSON/Markdown report + taxonomy.
- `scripts/build_business_suite.py` — 24 curated cases with gold facts.
- `tests/evals/test_business_suite.py` — shape, gold fact execution, runner with
  fake LLM.
- `tests/unit/test_business_checks.py` — deterministic check tests.

Phase 3: run single baseline 3×, manual review, write
`docs/BUSINESS_BASELINE.md`.

Phase 4: only then decide on the `phase5-multi-agent` branch.

## 10. Risks

- **Rubric subjectivity.** Mitigate with deterministic facts, fixed rubric,
  manual review of the first baseline, and recorded judge model/version.
- **Multi-turn state bugs.** Test history propagation separately with fake LLM.
- **Fact extraction from prose.** Use explicit numbers/terms; do not parse
  arbitrary language. If a fact cannot be checked deterministically, mark it
  rubric-only.
- **Data limitations.** The snapshot is synthetic and ends 2025-12-31; business
  questions about "yesterday"/"last week" should test clarification/refusal,
  not fabricated answers.
- **Overfitting.** Do not tune prompts on business cases during the first
  baseline; record failures first.
