# Reaction Economy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the per-combatant reaction pool and opportunity attacks: leaving melee reach without Disengaging offers the enemy a reaction, answered through the agent decision pipeline (or declined), resolved by the existing AttackResolver.

**Architecture:** Domain: `Combat` gains a per-combatant reaction pool (`reaction_used`, `pending_reactions`), `ActionType.OPPORTUNITY_ATTACK`, a `reaction=True` validation path in `validate_turn`/`AttackResolver`, and the MoveResolver trigger scan emitting `OpportunityAttackTriggered`. Application: `GameService` drains pending triggers, surfaces them in the view, and answers them via `submit_reaction`; a new `ReactionTurnService` asks AI agents through the structured decision pipeline with a deterministic decline fallback. No new resolver class, no new dependencies.

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-19-reaction-economy-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies; SRD 5.2 CC-BY-4.0 content only.
- Agents propose, the domain decides — the LLM **never** auto-executes an opportunity attack; the deterministic fallback is DECLINE.
- Do not touch the Part II gate / FROZEN ADAPTER LICENCE markers; roadmap-consistency tests stay green.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- Full suite (`pytest -q`) green before each task's final commit (currently 1390 passed, 3 deselected, 1 warning). The R10 conformance suite and the coverage-report freshness gate stay green.
- **Keep every response SHORT (one line between tool calls)** — a prior agent died twice on the 32000 output-token cap. Commit incrementally.

## Review Focus

1. **One reaction per combatant per round, spent only on a successful resolve** — a spent reaction is not restored by anyone else's turn, only by the spender's own turn start; a rejected OA proposal never spends it. Tests: Task 2, `test_reaction_pool_spends_once_per_round`, `test_rejected_opportunity_attack_does_not_spend_reaction`.
2. **The trigger is exactly "left reach without Disengaging"** — a move within reach, a Disengaging move, and an incapacitated enemy raise no trigger; the squares recorded are the mover's old and new squares. Test: Task 3, `test_disengaging_move_raises_no_trigger`, `test_move_within_reach_raises_no_trigger`, `test_incapacitated_enemy_raises_no_trigger`.
3. **The LLM never auto-executes an OA** — every attack on a trigger arrives as an `OpportunityAttackProposal` through the decision pipeline; model failure/timeout/invalid decision yields `OpportunityAttackDeclined` and no state change beyond the popped trigger. Tests: Task 5, `test_model_failure_falls_back_to_decline`, `test_invalid_decision_retries_then_declines`.
4. **The OA resolution is the attack chain** — `AttackResolved`/`DamageApplied` events, no duplicate resolution event, reaction pool spent once. Test: Task 2, `test_opportunity_attack_resolves_through_attack_chain`.
5. **Invalid reaction answers cannot corrupt state** — a wrong actor answering a trigger, or an answer with no pending trigger, raises and mutates nothing. Test: Task 4, `test_submit_reaction_wrong_actor_is_rejected`.

---

## File Structure

```text
src/domain/rules/actions/base.py            # OPPORTUNITY_ATTACK type + proposal (T1)
src/domain/rules/actions/protocol.py        # reaction=True validate path (T2)
src/domain/combat/state.py                  # reaction pool + trigger dataclass (T2)
src/domain/combat/engine.py                 # pool reset at own turn start; resolver map (T2)
src/domain/rules/actions/attack.py          # reaction parameter (T2)
src/domain/rules/actions/move.py            # trigger scan (T3)
src/domain/events/events.py                 # Triggered/Declined events (T3)
src/application/game_service.py             # drain + submit_reaction + view (T4)
src/application/views.py                    # PendingReactionView (T4)
src/application/commands.py                 # SubmitReactionCommand (T4)
src/application/agents/reaction_service.py  # ReactionTurnService (T5)
src/application/agents/character_agent.py   # opportunity_attack decision mapping (T5)
tests/domain/test_opportunity_attack.py     # new (T1-T3)
tests/conformance/test_actions_conformance.py  # economy update + OA block (T2, T3)
tests/application/test_game_service.py      # extend (T4)
tests/application/agents/test_reaction_service.py  # new (T5)
docs/superpowers/plans/README.md            # row 29 → Done (T6)
```

### Task 1: Action type and proposal

**Files:** Modify `src/domain/rules/actions/base.py`; Test `tests/domain/test_opportunity_attack.py` (new, first cases).

**Interfaces:** `ActionType.OPPORTUNITY_ATTACK = "opportunity_attack"`; `ACTION_CATEGORY[ActionType.OPPORTUNITY_ATTACK] is ActionCategory.REACTION`; `@dataclass(frozen=True) class OpportunityAttackProposal(AttackProposal)` overriding `action_type`.

- [x] **Step 1: failing tests** — `test_opportunity_attack_is_a_reaction_category_action` (category mapping); `test_opportunity_attack_proposal_carries_attack_fields` (subclass of `AttackProposal`, `action_type` property).
- [x] **Step 2: FAIL** → **Step 3: implement** the enum member, category entry, and proposal subclass → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): add the opportunity attack action type`.

### Task 2: Per-combatant reaction pool + reaction validation path

**Files:** Modify `src/domain/combat/state.py`, `src/domain/combat/engine.py`, `src/domain/rules/actions/protocol.py`, `src/domain/rules/actions/attack.py`; Tests `tests/domain/test_opportunity_attack.py` (extend), `tests/conformance/test_actions_conformance.py` (update).

**Interfaces:** `Combat.reaction_used: set[CharacterId]`, `Combat.pending_reactions: list[OpportunityAttackTrigger]`, `Combat.can_take_reaction(character_id: CharacterId) -> bool`, `Combat.spend_reaction(character_id: CharacterId) -> None`; `validate_turn(game, combat, proposal, category=None, *, reaction: bool = False)`; `AttackResolver.validate(..., reaction: bool = False)` and `AttackResolver.resolve(..., reaction: bool = False)`; `CombatEngine` maps `OPPORTUNITY_ATTACK` to the same `AttackResolver` and passes `reaction=True`; `advance_turn` discards the new actor's id from `reaction_used`. `ActionEconomy.reaction_taken` and its REACTION branch are removed; the conformance economy test's reaction asserts move to the `Combat` pool.

- [x] **Step 1: failing tests** — `test_reaction_pool_spends_once_per_round`; `test_reaction_available_again_after_own_turn_starts`; `test_rejection_path_does_not_spend_reaction` (validate-only call); `test_incapacitated_combatant_cannot_take_a_reaction`; `test_opportunity_attack_resolves_through_attack_chain` (seeded scene, goblin moves out of the hero's reach, hero's proposal resolves, `AttackResolved`+`DamageApplied` recorded, pool spent).
- [x] **Step 2: FAIL** → **Step 3: implement** the pool, the `reaction=True` validation path (skip the active-actor check; check the pool, defeat, `blocks_actions`, side difference), the engine resolver mapping, the pool reset in `advance_turn`, and remove `ActionEconomy.reaction_taken` (update the conformance economy test's reaction lines to the `Combat` pool) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(combat): per-combatant reaction pool and reaction validation path`.

### Task 3: MoveResolver trigger + events

**Files:** Modify `src/domain/rules/actions/move.py`, `src/domain/events/events.py`; Tests `tests/domain/test_opportunity_attack.py` (extend), `tests/conformance/test_actions_conformance.py` (new OA block).

**Interfaces:** `OpportunityAttackTriggered(mover_id, enemy_id, from_square, to_square)` and `OpportunityAttackDeclined(enemy_id, mover_id)` events; `MoveResolver.resolve` appends `OpportunityAttackTrigger(mover_id, enemy_id, from_square, to_square)` to `combat.pending_reactions` and records `OpportunityAttackTriggered` for each hostile, non-defeated, non-incapacitated positioned enemy with `distance_ft(old, enemy) <= 5` and `distance_ft(new, enemy) > 5` and mover not in `combat.disengaging`. Add the conformance block pinning the SRD OA sentence in the seeded scene.

- [x] **Step 1: failing tests** — `test_leaving_reach_appends_one_trigger_per_hostile_enemy`; `test_disengaging_move_raises_no_trigger`; `test_move_within_reach_raises_no_trigger`; `test_trigger_records_from_and_to_squares`; `test_incapacitated_enemy_raises_no_trigger`; conformance `test_opportunity_attack_trigger_conformance` (move out of reach → exactly one trigger; disengage first → none).
- [x] **Step 2: FAIL** → **Step 3: implement** the events and the post-move scan (pure position/disengage arithmetic; no dice) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): opportunity attack triggers on leaving melee reach`.

### Task 4: Application wiring — drain, submit_reaction, view

**Files:** Modify `src/application/commands.py`, `src/application/game_service.py`, `src/application/views.py`; Test `tests/application/test_game_service.py` (extend).

**Interfaces:** `SubmitReactionCommand(game_id: GameId, actor_id: CharacterId, take: bool)`; `GameService.submit_reaction(command: SubmitReactionCommand) -> TurnReport` — validates the actor owns the oldest pending reaction (`InvalidActionError` otherwise), builds `OpportunityAttackProposal(actor_id=actor_id, target_id=trigger.mover_id)` on take or records `OpportunityAttackDeclined` on decline, resolves via the engine (`reaction=True` path through the OPPORTUNITY_ATTACK mapping), pops the trigger either way; `GameService.submit_action` drains `combat.pending_reactions` after a valid move resolution (before `advance_turn`), discarding leftovers if combat ends; `GameView.pending_reactions: list[PendingReactionView]` with `enemy_id`, `mover_id`.

- [x] **Step 1: failing tests** — `test_move_out_of_reach_surfaces_pending_reaction`; `test_submit_reaction_take_resolves_attack`; `test_submit_reaction_decline_records_declined_event`; `test_pending_reactions_cleared_when_combat_ends`; `test_submit_reaction_wrong_actor_is_rejected` (no mutation, no pool spend).
- [x] **Step 2: FAIL** → **Step 3: implement** the command, the drain in `submit_action`, `submit_reaction`, and the view field → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(application): pending reaction wiring through submit_action and submit_reaction`.

### Task 5: Agent decision pipeline for reactions

**Files:** Create `src/application/agents/reaction_service.py`; Modify `src/application/agents/character_agent.py`; Test `tests/application/agents/test_reaction_service.py` (new).

**Interfaces:** `ReactionTurnService.decide(game, combat, trigger) -> OpportunityAttackProposal | None` — builds the enemy's `ReactionContext` (reuse `perception.build_perception` for the enemy's view; the mover as a single `OpponentBrief`), runs the `CharacterAgent` decision loop with `FakeModelGateway` in tests, retries within the configured retry count on invalid decisions, returns `None` on decline/model error/exhaustion. `DECISION_SCHEMA` gains `"opportunity_attack"` (target fixed to the mover by the mapper, never by the model); the mapper builds `OpportunityAttackProposal` from the context. `GameService` calls the service for AI-controlled enemies; the deterministic fallback is decline.

- [x] **Step 1: failing tests** (FakeModelGateway, no real LLM) — `test_agent_proposal_resolves_opportunity_attack` (agent answers opportunity_attack → proposal resolved through the engine, pool spent); `test_model_failure_falls_back_to_decline` (declined event, no attack, no pool spend); `test_invalid_decision_retries_then_declines`; `test_agent_cannot_attack_a_non_mover_target` (mapper only offers the mover).
- [x] **Step 2: FAIL** → **Step 3: implement** the schema case, the mapper, and `ReactionTurnService` (returns a proposal or None; `GameService` resolves — the service never mutates state) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(agents): reaction decisions through the agent pipeline with decline fallback`.

### Task 6: Roadmap flip

**Files:** `docs/superpowers/plans/README.md` (row 29 → Done with this plan's date).

- [x] **Step 1: flip row 29** →
- [x] **Step 2: roadmap-consistency tests green** →
- [x] **Step 3: full suite + commit** — `docs: mark reaction-economy done`.

## Self-Review Checklist

- Spec §2.1-2.3 → Tasks 1-2; §2.4-2.5 → Task 3; §2.6-2.7 → Tasks 4-5; §3 test names distributed across the tasks. ✔
- Review Focus 1-5 have owning tests. ✔
- No step writes a body the signature+tests determine. ✔
- Deferred items (readied actions, reaction spells, reach > 5 ft, human UI) documented in the spec, not implemented. ✔
