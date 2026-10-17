# Bridge Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Re-integrate the Part III agent stack onto the Rules Core interfaces (grid, conditions, spells) and unfreeze Part III.

**Architecture:** Perception extends under the §20 asymmetry rule; the agent decision vocabulary grows to the shipped action set with the engine remaining the sole authority; the fallback becomes grid-aware; enemies join the same agent pipeline; Part III's frozen status lifts in the roadmap docs.

**Tech Stack:** Python 3, pytest; existing domain/application/ai code; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-17-rules-core-bridge-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory (§1-§5 layering, §20 information asymmetry, §27-§28 proposal-then-validate, §33 no hidden chain-of-thought); TDD; seeded determinism.
- The LLM proposes; the engine decides — agent-level mapping validates only what perception carries; everything else is engine authority.
- Reused error codes only; no new error types beyond the existing agent-layer ones.
- No new third-party dependencies.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- Run the full suite (`pytest -q`) before each task's final commit; the suite must stay green (currently 1346 passed, 3 deselected). The R10 conformance suite is part of it.

## Review Focus

1. **Opponent HP/AC and hidden conditions never reach a prompt** — perception tests assert absence, not just presence of the allowed fields. Test: Task 1, `test_opponent_briefs_carry_no_hp_ac_or_hidden_conditions`.
2. **Every new action type flows through `submit_action` → engine validation** — no second mutation path for move/cast/dash/dodge/disengage decisions. Test: Task 2, `test_each_action_type_submits_through_the_service`.
3. **The fallback never proposes an illegal action** — engine-validated in test, deterministic given a seed. Test: Task 3, `test_fallback_proposals_are_engine_legal`.
4. **Enemies and party agents run the identical pipeline** — no second decision path. Test: Task 4, `test_enemies_run_the_agent_pipeline`.
5. **Observable-conditions set is closed** — an opponent condition outside the observable set (e.g. a future hidden one) must not leak; the test pins the set membership. Test: Task 1, `test_observable_conditions_set_is_closed`.

---

## File Structure

```text
src/application/agents/perception.py        # + squares, distances, observable conditions, spell state
src/application/agents/character_agent.py   # DECISION_SCHEMA, multi-action map_decision, prompt
src/application/agents/agent_turn_service.py# schema swap; fallback integration
src/application/agents/perception.py        # grid-aware fallback (first_living_opponent -> nearest_target)
src/domain/combat/engine.py                 # stand-up -> heal_and_wake (Task 5 carry-in)
src/infrastructure/rules/ruleset.py         # + spells() accessor (Task 5 carry-in)
src/infrastructure/rules/coverage_report.py # stop reading _spells (Task 5 carry-in)
tests/conformance/test_spell_conformance.py # stop reading _spells (Task 5 carry-in)
tests/conformance/_gates.py                 # bound comment (Task 5 carry-in)
tests/application/agents/test_perception.py # extend
tests/application/agents/test_character_agent.py # extend
tests/application/agents/test_agent_turn_service.py # extend
tests/integration/test_spell_scenario.py    # re-express enemies through the pipeline
docs/superpowers/plans/README.md            # rows 3-12 unfrozen (Task 5)
docs/Agentic Conclave-Implementation Plan.md # Part III annotations removed (Task 5)
```

### Task 1: Perception upgrade

**Files:**
- Modify: `src/application/agents/perception.py`
- Test: `tests/application/agents/test_perception.py` (extend)

**Interfaces:**
- Consumes: `GameView`/`CharacterView` (positions, conditions, prepared_spells, spell_slots), Board positions via the view.
- Produces: `AgentPerception` gains `self_square: Square | None`, `opponents` briefs gain `square: Square | None` + `distance_ft: int | None` + `observable_conditions: tuple[str, ...]`; `AgentPerception` gains `prepared_spells: tuple[str, ...]` and `spell_slots_remaining: tuple[int, ...]`. Observable set (closed, module constant): paralyzed, prone, restrained, unconscious, stunned, grappled, petrified.

- [ ] **Step 1: Write the failing tests** — `test_perception_carries_squares_and_distances` (Chebyshev × 5 ft per R1); `test_opponent_briefs_carry_no_hp_ac_or_hidden_conditions` (assert absence); `test_observable_conditions_set_is_closed` (an off-set condition on an opponent does not appear); `test_off_board_actors_report_none`; `test_spell_state_is_own_only`.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(agents): grid- and spell-aware perception under the asymmetry rule`.

### Task 2: Decision vocabulary

**Files:**
- Modify: `src/application/agents/character_agent.py`
- Test: `tests/application/agents/test_character_agent.py` (extend)

**Interfaces:**
- Consumes: Task 1 perception fields; domain proposal types (`MoveProposal`, `SpellCastProposal`, `DashProposal`, `DodgeProposal`, `DisengageProposal` — exact names from `src/domain/rules/actions/`).
- Produces: `DECISION_SCHEMA` (replaces `ATTACK_DECISION_SCHEMA`; keep the old name as an alias only if a test imports it — check and update those imports); `map_decision(data, perception) -> AgentDecision` dispatching on `action_type`; updated system prompt.

- [ ] **Step 1: Write the failing tests** — one per action type mapping to the right proposal (`test_attack_maps`, `test_move_maps`, `test_cast_spell_maps`, `test_dash_dodge_disengage_maps`); agent-level rejections: `test_unprepared_spell_rejects_at_agent_level`, `test_malformed_square_rejects_at_agent_level`, `test_unknown_target_rejects_at_agent_level`; `test_each_action_type_submits_through_the_service` (Review Focus 2 — via AgentTurnService with a scripted gateway, asserting the engine validated, including one engine-side rejection path).
- [ ] **Step 2: FAIL** → **Step 3: implement** (schema, dispatch, prompt; agent-level validation uses only perception fields) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(agents): multi-action decision vocabulary with engine-side validation`.

### Task 3: Grid-aware fallback

**Files:**
- Modify: `src/application/agents/perception.py` (or a new `fallback.py` if cleaner — implementer's call, one file)
- Test: `tests/application/agents/test_perception.py` (extend)

**Interfaces:**
- Consumes: Task 1 squares/distances; Task 2 proposal types.
- Produces: `deterministic_fallback(view, actor_id, ruleset) -> AgentDecision` — nearest living opponent (ties by id order); move one greedy step toward it if out of reach; prepared damage cantrip cast if in range and actor is a caster; plain attack otherwise.

- [ ] **Step 1: Write the failing tests** — `test_fallback_targets_the_nearest_opponent` (tie-break pinned), `test_fallback_moves_toward_when_out_of_reach`, `test_fallback_casts_a_prepared_cantrip_in_range`, `test_fallback_never_casts_for_a_fighter`, `test_fallback_proposals_are_engine_legal` (Review Focus 3 — each fallback proposal submitted through the service is accepted or rejected by the engine, never crashed on).
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(agents): grid-aware deterministic fallback policy`.

### Task 4: Enemy integration + scenario re-expression

**Files:**
- Modify: `tests/integration/test_spell_scenario.py`, `src/application/agents/agent_turn_service.py` (only if the pipeline needs an enemy-side entry point — prefer none)
- Test: `tests/integration/test_spell_scenario.py` (re-express)

**Interfaces:**
- Consumes: Tasks 1-3.
- Produces: the 9d scenario with enemies through `AgentTurnService` (scripted gateways or fallback), both sides on the grid with spells and conditions in play, deterministic end; the R9 "attacks first, never moves" MVP policy retired.

- [ ] **Step 1: Write the failing scenario** — `test_enemies_run_the_agent_pipeline` (Review Focus 4: enemy turns flow through AgentTurnService, evidenced by AgentTurnReport records); re-express the wizard+cleric scenario so both sides use the full vocabulary; keep the deterministic end (seeded).
- [ ] **Step 2: FAIL** → **Step 3: implement** (minimal service changes if needed) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(agents): enemies join the agent pipeline; scenario re-expressed on the grid`.

### Task 5: Unfreeze Part III + R10 carry-ins

**Files:**
- Modify: `src/domain/combat/engine.py` (stand-up → `heal_and_wake`), `src/infrastructure/rules/ruleset.py` (+ `spells()` accessor), `src/infrastructure/rules/coverage_report.py` (stop reading `_spells`), `tests/conformance/test_spell_conformance.py` (same), `tests/conformance/_gates.py` (bound comment), `docs/superpowers/plans/README.md` (rows 3-12 → `Complete (unfrozen at the Bridge)`), `docs/Agentic Conclave-Implementation Plan.md` (remove Part III Frozen annotations from Phase 9-21 headings)
- Test: `tests/docs/test_rules_coverage.py` (freshness re-run), `tests/conformance/` (green)

**Interfaces:**
- Consumes: R10 coverage report freshness gate (regenerating the report after the accessor change must keep it byte-identical or the committed file is regenerated in the same commit).
- Produces: Part III unfrozen in the roadmap documents; the three R10 carry-ins landed.

- [ ] **Step 1: Write the failing tests** — `test_ruleset_spells_accessor_matches_private_registry` (public accessor == `_spells` content); the stand-up consolidation is covered by existing death-save tests (assert they still pass unchanged — no new test needed, the behavior is already pinned).
- [ ] **Step 2: FAIL** → **Step 3: implement** carry-ins → regenerate `docs/rules-coverage.md` if the accessor changes its output (it must not — same data, same rendering) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(rules): ruleset spells accessor and wake-up consolidation`.
- [ ] **Step 6: docs commits** — `docs(plans): unfreeze Part III at the Bridge` (README rows 3-12) and the implementation-plan annotation removal in the same or a second commit.

## Self-Review Checklist (run before execution)

- Spec §2 → Task 1; §3 → Task 2; §4 → Task 3; §5 → Task 4; §6+§7 → Task 5. ✔
- Review Focus 1-4 have owning tests; Focus 5 (closed set) in Task 1. ✔
- No step writes a function body the signature+tests determine. ✔
- Proposal-type names must be verified against `src/domain/rules/actions/` at Task 2 time (the plan names them from the R3/R9 pattern; the implementer confirms exact names). ✔
