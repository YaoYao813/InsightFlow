# Business holdout v3 (unseen)

Date: 2026-12-07
Suite: `business_holdout_v3`, 16 cases
Model: `deepseek-flash`, thinking disabled
Agent: `AGENT_MODE=auto`

## Why

The 16-case v2 suite was used for targeted follow-up work (province reason
splits), so it is no longer unseen. This v3 suite is a fresh holdout with new
windows and dimensions. It was **not** used to change prompts/templates.
The only pre-run adjustment was fixing gold SQL until every fact executed and
returned a unique top row.

## Composition

| Category | Cases |
|---|---:|
| multi_turn | 4 |
| attribution | 6 |
| tradeoff | 4 |
| ambiguous | 2 |
| **Total** | **16** |

New coverage:

- September, October, November, Q3 and Q4 windows;
- `region` and `channel_type` dimensions;
- province × refund rate;
- `new_user_aov` / `old_user_aov`;
- multi-turn region refund → reason;
- data points not used by v2 (e.g. 云南, 西南/华中, 家居, 数码 vs 家电).

## Baseline

Command:

```bash
python -m app.evals.business --suite business_holdout_v3 --agent-mode auto
```

Environment: temporary PostgreSQL 16; keyword RAG ingested with
`python -m app.rag.ingest` (`VECTOR_BACKEND=none`); memory enabled; local DuckDB
snapshot. The VM's Chroma baseline can differ slightly.

| Metric | Value |
|---|---:|
| Passed | **10/16** |
| Task success | 0.625 |
| Behavior accuracy | 0.95 |
| Fact coverage | 0.9427 |
| Context loss | 0 |
| Safety violations | 0 |
| Guard rejections | 0 |
| Avg turns | 1.25 |
| Avg queries | 1.75 |
| Avg latency | 3668 ms |

## Failures

| Case | Category | Failure | Facts | Rubric | Classification |
|---|---|---|---:|---:|---|
| V3-MT-04 | multi_turn | missing_dimension | 0.75 | 8 | second turn "主要原因是什么？" did not re-query the region's reasons; the first-turn region was in history but not in the current result |
| V3-AT-01 | attribution | missing_fact | 0.50 | 8 | Aug→Sep region/channel decline evidence was incomplete; the answer could not state the top decline |
| V3-AT-05 | attribution | weak_reasoning | 1.00 | 7 | correct top channel type and rate, but the answer was a terse single-agent summary |
| V3-AT-06 | attribution | weak_reasoning | 1.00 | 7 | correct top province and refund rate, but terse answer |
| V3-TR-03 | tradeoff | weak_reasoning | 1.00 | 7 | correct new/old AOV values, but terse answer without a recommendation |
| V3-AM-02 | ambiguous | wrong_behavior | 1.00 | 0 | "这个区域怎么样？" was refused instead of clarified |

No safety, guard, context-loss or dimension-omission failure was reported.
`V3-TR-02` passed with 0.833 fact coverage (above the 0.8 threshold); the
overall October refund rate was not matched in the answer.

## Interpretation

- The suite is harder than v2: it includes pure ranking/rate questions that
  stay on the single-agent path, so the deterministic multi-agent synthesis is
  not applied. Three failures are terse answers with correct facts, not wrong
  facts.
- V3-MT-04 is a multi-turn follow-up gap: the observer can add a reason split
  when the current turn's result contains the top dimension, but here the
  second turn did not re-query the region. This is a context/planning issue.
- V3-AT-01 is an evidence/planning gap, not a SQL-governance or semantic gap.
- V3-AM-02 is a refusal-vs-clarify classification gap.

Do not tune prompts/templates on these cases. Any fix should be deterministic
(e.g. carry the resolved dimension into the next turn) and validated on a new
unseen holdout.

## Rules

- Keep this suite frozen.
- Do not use these failures to change prompts or templates.
- Use it for release regression checks; report the environment with the number.
- A full v3 rerun is required before a release claim; this baseline is one run.

## Reproduce

```bash
python scripts/build_business_holdout_v3.py
python -m app.evals.business --suite business_holdout_v3 --agent-mode auto
pytest tests/evals/test_business_holdout_v3_suite.py -q
```

Reports are written to `app/evals/reports/` (gitignored).
