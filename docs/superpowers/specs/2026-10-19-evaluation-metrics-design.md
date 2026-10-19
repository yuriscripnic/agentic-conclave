# Evaluation Metrics — design

Programme: Part IV Backlog Resumption, row 31 ("evaluation-metrics").

Authorities: `CLAUDE.md` §65 (metric set) and §66 (game correctness vs AI quality),
§33-§35 (observability, correlation ids), the approved evaluation framework design
(`docs/superpowers/specs/2026-09-10-evaluation-design.md`, Phase 18 — implemented),
and the existing `src/evaluation/` package. This design **extends** the framework; it
does not redesign it.

## 1. Scope

Row 31 asks for the §65 metric set: legal action rate, invalid tool calls, rule
adherence, memory relevance, information leakage, cost/latency per game. The Phase 18
framework already measures most of it:

| §65 metric | Status today | Where |
|---|---|---|
| legal action rate | measured | `metrics.legal_action_rate` (attack proposals + `ActionRejected`) |
| invalid tool calls | partially (retry_count only) | gap → `invalid_decision_count` (§3.2) |
| rule adherence | partially (attack-only, per-event) | gap → `rule_adherence`, `rejections_by_action_type` (§3.1) |
| agent consistency | measured | `metrics.consistency_agreement` |
| memory relevance | not measured | volume proxy now, true relevance deferred (§4) |
| information leakage | not measured | deferred — needs a hidden-info scenario (§4) |
| human instruction adherence | measured (check) | `instruction-following` scenario checks |
| party cooperation | measured | `cooperation-smoke` checks + `party_message_count` |
| latency / tokens / cost per game | measured | `latency_ms_p50/p95`, `tokens_per_game`, `cost_per_game_usd` |
| decision quality | not measured | deferred — no LLM judge in the framework (§4) |

In scope: the four deterministic gaps above, computed by aggregation over the existing
`RunRecord` data, landing in the existing JSON report and console table. Out of scope:
any LLM judge, any new scenario with hidden information, any new dependency, any change
to the runner's session-driving path beyond reading one field it already has.

## 2. Signals (all already emitted; nothing new is instrumented)

1. **`AgentTurnReport`** (`src/application/agents/agent_turn_service.py`): `accepted`,
   `proposal_source` ("model" | "fallback"), `action_attempts`, `rejection_reasons`,
   `memory_retrieved`. The runner already receives these — `session.play.PendingTurn`
   carries `agent_report` — it currently reduces them to a "accepted/rejected" string.
2. **`ActionRejected` events** carry `action_type` (the only *_requested event is
   `AttackRequested`; every other action resolves directly), so a per-action-type
   rejection breakdown is available from the event payload the runner already reduces.
3. **`LLMInvocation.retrieval_count`** exists but `InvocationSummary` drops it.

## 3. Code changes

### 3.1 EventSummary.action_type + rejections_by_action_type

`EventSummary` gains `action_type: str | None = None`. `runner._summarize_event` sets it
from the `action_rejected` payload. `ScenarioResult` gains
`rejection_action_types: Mapping[str, int]` (built by the runner beside
`_rejection_reasons`), and the report payload carries it. `legal_action_rate` keeps its
current definition (docstring updated: the breakdown now exists; per-action-type rates
are read from `rejection_action_types` against the corresponding *_requested events).

### 3.2 TurnSummary: rule adherence, fallback, invalid decisions

New frozen dataclass `TurnSummary` in `evaluation/model.py`:
`actor_name, accepted, proposal_source, action_attempts, rejection_count,
memory_retrieved`. The runner collects `PendingTurn.agent_report` (when not None) and
reduces it; `RunRecord` gains `turns: tuple[TurnSummary, ...]` (the existing
`turn_reports` strings stay for report readability). New metrics in `compute_metrics`:

- `rule_adherence` — accepted agent decisions / total agent decisions, averaged over
  runs; `None` when there were no agent turns. This is §65 "rule adherence" at the
  decision level: every proposal that reached the engine either passed validation or
  was rejected, regardless of action type.
- `fallback_rate` — turns with `proposal_source == "fallback"` / agent turns; `None`
  when no agent turns.
- `invalid_decision_count` — per turn: `action_attempts - 1` if accepted, else
  `action_attempts` (every attempt of a fallback turn was invalid). This is §65
  "invalid tool calls": structured decisions that failed schema/mapping validation or
  engine validation, deterministically derived without new telemetry.

### 3.3 Memory volume metrics

`InvocationSummary` gains `retrieval_count: int`; the runner copies it from
`LLMInvocation`. New metrics: `memory_retrievals_per_game` (sum over runs / run count)
and `memory_retrievals_per_turn` (mean `TurnSummary.memory_retrieved` over agent turns;
`None` when no agent turns). These are §65 "memory relevance" proxies: retrieval volume
and coverage. True relevance (did the retrieved memory influence the decision) needs a
judge or a targeted probe scenario — deferred (§4).

### 3.4 Report and CLI

`report._payload` includes `rejection_action_types` and per-run `turns`; the console
table in `cli.py` gains rows for the new metrics. No format redesign.

## 4. Deferred, with reasons

- **Information leakage probes** — a real probe needs a scenario with hidden world
  information (an unperceived NPC) and a check that no agent context, memory, or
  message reveals it. The framework's scenarios contain no hidden information, and
  `RunRecord` deliberately never captures agent context (§34). Deferred until a
  hidden-information scenario exists; the existing `agents-attack-enemies` roster check
  remains the standing guard against targeting unknown names.
- **Memory relevance (true)** — needs either an LLM judge or a knowledge-placement
  scenario with a known-answer probe. No judge exists; deferred.
- **Decision quality** — §65 explicitly separates game correctness from AI quality;
  judging decision quality requires an LLM judge the framework does not have. Deferred.
- **Committed baselines / cross-model comparison reports** — out of scope in the
  original design; unchanged.

## 5. Errors / Testing

No new error types. Every metric is computed by pure functions over `RunRecord`, proven
by `FakeModelGateway`/scripted-gateway-driven offline scenario runs (existing
`tests/evaluation/` infrastructure): a scripted run with a known rejection, a fallback
turn, and known retrieval counts asserts each metric's exact value; `None` semantics
(no agent turns, no retrievals) are asserted, never a fake 0. The R10 conformance suite
and the coverage-report freshness gate stay green; roadmap-consistency tests are
untouched (row 31's text is not edited by this plan).
