# Backlog Hardening — design

Programme: Part IV Backlog Resumption, row 25.

Authorities: `docs/superpowers/plans/README.md` (Part IV ordering), the Bridge
final review's deferred-minor triage and recommendations, the R10 conformance
suite (standing gate — every change here keeps it green).

## 1. Scope

Clear the deck before rules-content work: the Part III backlog items the Bridge
final review carried, the cheap test-hygiene minors the three final reviews
triaged, the suite's one deprecation warning, and the historical markers on the
finished freeze. No game-behavior changes except where a backlog item is itself
a behavior correction (perception distances under a non-default ruleset).

Out of scope: rules deviations (row 26), new conditions (row 27), evaluation
metrics (row 31), the co_varnames passive-score proxy (stays until the −5 rule
lands), per-symbol import-block style (formatter-forced churn).

## 2. Code changes

1. **Perception distances honor the ruleset diagonal rule** (Bridge final
   review, Important-adjacent): `build_perception` gains a `diagonal_rule`
   parameter (default `"5_10_5"`), threaded from `AgentTurnService` via
   `GameService.ruleset`; opponent `distance_ft` and any fallback distance
   use it. In a `5_5_5` game the numbers an agent reasons from match the
   engine's cost model. Pinned by a perception test with a non-default rule.
2. **`ruleset.spells()` returns a read-only view** (Bridge final review #4):
   `MappingProxyType` over the registry (or an equivalent immutable view).
   The accessor test's identity assert becomes mapping-equality; the
   conformance split test and coverage report keep working unchanged.
3. **`_deferred_actors` keyed per game** (Bridge final review #5):
   `GameService` stores `dict[GameId, frozenset[CharacterId]]`; `defer_turns_to`
   and the chain check the owning game's set. Existing deferral tests unchanged.
4. **Fallback lookup consolidation** (Bridge final review #6):
   `deterministic_fallback` reuses the context `nearest_target` already
   derives (self view, opponent list, positions, squares) instead of
   re-deriving it; `_actor_view`/`_opponents_of` near-copies of perception's
   helpers collapse onto shared module helpers in `fallback.py`.
5. **Schema array bounds** (Bridge final review #3): `square`/`origin` in
   `DECISION_SCHEMA` gain `minItems: 2, maxItems: 2` so the gateway rejects
   malformed arrays before mapping.

## 3. Test-hygiene batch (one task, mechanical)

From the R9/R10/Bridge final reviews' "leave"-triaged minors that are pure
hygiene: the dead first `_scene` build in the cover-on-saves conformance test;
the guiding-bolt draft-note comment; the `_events` alias in
`tests/domain/test_concentration.py`; the misdescribed name of
`test_save_condition_rejects_a_defeated_target_state` (rename to match the
not-active branch it exercises); seed-hunt loop comments naming the expected
hit rate; the per-file `DATA`/`_ruleset()` duplication in the actions/
conditions/death conformance files (switch to `_helpers.load_srd_ruleset()`);
the non-discriminating `test_nearest_target_from_enemy_side` comment reworded
to state what it actually pins. Behavior-neutral: same seeds, same assertions.

## 4. Suite warning

The suite reports one pre-existing `StarletteDeprecationWarning`. Investigate
its source; if it is a call-shape fix (e.g. a deprecated argument), fix it;
if it requires a dependency upgrade, document the required upgrade in the plan
completion note instead of upgrading (dependency changes are their own
decision). The suite output must end pristine or carry a documented reason.

## 5. Historical markers

The PART II GATE and FROZEN ADAPTER LICENCE blockquotes in
`docs/superpowers/plans/README.md` and `docs/Agentic Conclave-Implementation
Plan.md` gain a one-line `(historical — satisfied by R10 + the Bridge, 2026-10)`
note so no future reader treats the freeze as active. CLAUDE.md stays untouched.

## 6. Errors / Testing

No new error types. Every change is covered by an existing or new focused test;
the full suite and the conformance suite stay green; the coverage report
freshness gate must stay green (the diagonal-rule and accessor changes must
not alter its output).
