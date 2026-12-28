# Evaluation Metrics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the deterministic §65 metric gaps — rule adherence, invalid tool calls, rejection breakdown by action type, memory-retrieval volume — as an extension of the existing Phase 18 evaluation framework.

**Architecture:** Pure aggregation over data the runner already collects: one field added to `EventSummary` and `InvocationSummary`, one new `TurnSummary` dataclass reduced from `PendingTurn.agent_report`, four new metrics in `compute_metrics`, two new keys in the JSON report. No new instrumentation, no new scenario, no new dependency.

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-19-evaluation-metrics-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies. Do not touch the Part II gate / FROZEN blocks; roadmap-consistency tests stay green.
- No real LLM in tests — `FakeModelGateway` / scripted gateways only; the `live` marker stays deselected.
- Full suite (`pytest -q`) green before each task's final commit (currently 1390 passed, 3 deselected, 1 warning). The R10 conformance suite and the coverage-report freshness gate stay green.
- **Keep every response SHORT (one line between tool calls)** — a prior agent died twice on the 32000 output-token cap. Commit incrementally.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.

## Review Focus

1. **`None` means "not computable"** — a run with zero agent turns yields `rule_adherence`, `fallback_rate`, `memory_retrievals_per_turn` of `None`, never 0. Test: Task 2, `test_rule_adherence_is_none_without_agent_turns`.
2. **Invalid-decision arithmetic is exact** — accepted on attempt 2 ⇒ 1 invalid; fallback after 3 attempts ⇒ 3 invalid. Test: Task 2, `test_invalid_decision_count_counts_every_failed_attempt`.
3. **The action-type breakdown comes from the event payload**, not from string-matching reasons. Test: Task 1, `test_rejections_are_broken_down_by_action_type`.
4. **Reports carry the new data without losing the old** — `turn_reports` strings and all existing metrics keys unchanged. Test: Task 4, `test_report_includes_turn_summaries_and_action_type_breakdown`.
5. **Everything computes offline** — the offline scenario suite asserts the new metrics end-to-end through `run_scenario` with scripted gateways. Test: Task 5, `test_offline_scenario_reports_new_metrics`.

---

## File Structure

```text
src/evaluation/model.py          # EventSummary.action_type; TurnSummary; RunRecord.turns; ScenarioResult.rejection_action_types (T1, T2)
src/evaluation/runner.py         # summarize action_type, turns, rejection_action_types, retrieval_count (T1, T2, T3)
src/evaluation/metrics.py        # rule_adherence, fallback_rate, invalid_decision_count, memory_retrievals_per_game/turn (T2, T3)
src/evaluation/report.py         # payload: turns, rejection_action_types (T4)
src/evaluation/cli.py            # console rows for new metrics (T4)
tests/evaluation/test_metrics.py     # (T1, T2, T3)
tests/evaluation/test_runner.py      # (T1, T2, T3)
tests/evaluation/test_report.py      # (T4)
tests/evaluation/test_offline_scenarios.py  # (T5)
```

### Task 1: action_type on EventSummary + rejection breakdown

**Files:** Modify `src/evaluation/model.py`, `src/evaluation/runner.py`, `src/evaluation/metrics.py`; Test `tests/evaluation/test_runner.py`, `tests/evaluation/test_metrics.py` (extend).

**Interfaces:** `EventSummary` gains `action_type: str | None = None`; `ScenarioResult` gains `rejection_action_types: Mapping[str, int] = field(default_factory=dict)`; runner builds it beside `_rejection_reasons` from the `action_rejected` payload's `action_type`; `compute_metrics` unchanged for existing keys.

- [x] **Step 1: failing tests** — `test_rejected_events_carry_action_type` (a scripted run with a rejected non-attack or attack proposal yields `EventSummary.action_type` from the payload); `test_rejections_are_broken_down_by_action_type` (`result.rejection_action_types == {"attack": 2, ...}` exact dict).
- [x] **Step 2: FAIL** → **Step 3: implement** (field, `_summarize_event` branch, `_rejection_action_types` collector wired into both the ok and error paths of `run_scenario`) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(evaluation): rejection breakdown by action type`.

### Task 2: TurnSummary + rule adherence, fallback rate, invalid decisions

**Files:** Modify `src/evaluation/model.py`, `src/evaluation/runner.py`, `src/evaluation/metrics.py`; Test `tests/evaluation/test_metrics.py`, `tests/evaluation/test_runner.py` (extend).

**Interfaces:** New frozen dataclass `TurnSummary` (`actor_name: str, accepted: bool, proposal_source: str, action_attempts: int, rejection_count: int, memory_retrieved: int`); `RunRecord` gains `turns: tuple[TurnSummary, ...] = ()`; runner collects `PendingTurn.agent_report` in `_run_once`/`_drain` via a shared list and reduces it with `_summarize_turn(report: AgentTurnReport) -> TurnSummary`. New metrics in `compute_metrics`:

```python
def _rule_adherence(runs: tuple[RunRecord, ...]) -> float | None: ...
def _fallback_rate(runs: tuple[RunRecord, ...]) -> float | None: ...
def _invalid_decision_count(runs: tuple[RunRecord, ...]) -> int: ...
```

Keys: `rule_adherence`, `fallback_rate`, `invalid_decision_count`.

- [ ] **Step 1: failing tests** — `test_rule_adherence_is_accepted_over_attempted_agent_turns` (scripted run with one accepted and one fallback turn ⇒ exact fraction); `test_rule_adherence_is_none_without_agent_turns` (GM-only steps ⇒ `None`); `test_invalid_decision_count_counts_every_failed_attempt` (accepted on attempt 2 ⇒ 1; fallback turn of 3 attempts ⇒ 3; total exact); `test_fallback_rate_measures_fallback_turns`.
- [ ] **Step 2: FAIL** → **Step 3: implement** (`TurnSummary`, runner collection, three metric functions added to `compute_metrics`) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(evaluation): rule adherence, fallback rate, and invalid-decision metrics`.

### Task 3: memory retrieval volume

**Files:** Modify `src/evaluation/model.py`, `src/evaluation/runner.py`, `src/evaluation/metrics.py`; Test `tests/evaluation/test_metrics.py` (extend).

**Interfaces:** `InvocationSummary` gains `retrieval_count: int` (copied from `LLMInvocation.retrieval_count` in `_summarize_invocation`); new metrics `memory_retrievals_per_game` (`_memory_retrievals_per_game(runs) -> int | None`, sum over runs / run count, `None` without runs) and `memory_retrievals_per_turn` (`float | None`, mean `TurnSummary.memory_retrieved` over agent turns, `None` without agent turns).

- [ ] **Step 1: failing tests** — `test_memory_retrievals_per_game_sums_retrieval_counts`; `test_memory_retrievals_per_turn_averages_turn_retrievals` (exact mean; `None` when no agent turns).
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(evaluation): memory retrieval volume metrics`.

### Task 4: report and CLI surface

**Files:** Modify `src/evaluation/report.py`, `src/evaluation/cli.py`; Test `tests/evaluation/test_report.py`, `tests/evaluation/test_eval_cli.py` (extend).

- [ ] **Step 1: failing tests** — `test_report_includes_turn_summaries_and_action_type_breakdown` (payload has per-run `turns` and top-level `rejection_action_types`; existing `turn_reports` strings and metric keys unchanged); `test_cli_table_shows_new_metrics` (the Rich table renders the new metric rows for a scripted result).
- [ ] **Step 2: FAIL** → **Step 3: implement** (payload keys; one table section) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(evaluation): report turns and action-type breakdown`.

### Task 5: end-to-end offline proof + spec cross-reference

**Files:** Modify `tests/evaluation/test_offline_scenarios.py` (extend); Modify `docs/superpowers/specs/2026-09-10-evaluation-design.md` (one-line amendment in §2 Decision 1 pointing at this plan for the deferred/added metric set).

- [ ] **Step 1: failing test** — `test_offline_scenario_reports_new_metrics` (run `goblin-skirmish` offline at seed 42 through `run_scenario`; assert the new metric keys exist with the seeded ground-truth values — e.g. `rule_adherence == 1.0`, `invalid_decision_count == 0`, `fallback_rate == 0.0` — and that a run with a forced scripted rejection yields the exact non-trivial values).
- [ ] **Step 2: FAIL** → **Step 3: implement** — no production change expected; if it fails, fix the aggregation that Tasks 1-4 got wrong (not the test) → **Step 4: PASS** →
- [ ] **Step 5: full suite (incl. coverage freshness) + commit** — `test(evaluation): end-to-end metric proofs and spec cross-reference`.

## Self-Review Checklist

- Spec §3.1 → Task 1; §3.2 → Task 2; §3.3 → Task 3; §3.4 → Task 4; §5 end-to-end proof → Task 5; §4 deferrals are documented, not implemented. ✔
- Review Focus 1-5 have owning tests. ✔
- No new scenario, no new dependency, no runner driving-path change beyond reading `PendingTurn.agent_report`. ✔
- No step writes a body the signature+tests determine. ✔
