# Conditions and Power Words Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Activate the 15 deferred SRD 5.2 condition/forced-behavior and power-word spells (`color_spray`, `grease`, `hideous_laughter`, `sleep`, `phantasmal_force`, `bestow_curse`, `fear`, `slow`, `confusion`, `phantasmal_killer`, `eyebite`, `irresistible_dance`, `symbol`, `power_word_stun`, `power_word_kill`) through a closed impairment vocabulary, deterministic forced behavior, placed hazards/glyphs and no new condition types.

**Architecture:** Seven tasks in dependency order: (1) closed impairment vocabulary, modifier/state fields, events, data fields and loader validation; (2) `save_impairment` resolver + condition/forced spells (color_spray, hideous_laughter, sleep, fear, slow, confusion); (3) remaining save-impairment spells (phantasmal_force, phantasmal_killer, irresistible_dance, bestow_curse); (4) eyebite retargeting and power-word thresholds; (5) grease hazard (difficult terrain/enter/end-turn) and symbol glyph (placement/trigger/one-shot sphere); (6) new actions (`shake_awake`, `repeat_save`, `study`), application projection and forced-behavior agent pipeline; (7) coverage report, deviations register and conformance. No new `ConditionType`; no new dependency; all rules in the domain.

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-31-conditions-power-words-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies; SRD 5.2 CC-BY-4.0 content only.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- Keep every response SHORT (one line between tool calls); commit incrementally.
- Full suite (`pytest -q`) green before each task's final commit (baseline: the current post-row-38 suite). Conformance and coverage-report freshness gates stay green.
- Do not touch the PART II GATE / FROZEN blocks, the Implementation Plan doc, or anything outside the files a task names.
- Rows 32-38 are complete at execution time: row 33 `EffectModifiers`/`ActiveEffect`, row 36 `mobility.effective_speed_ft`/`Combat.vanished`, row 37 `vision.movement_cost_ft`/`is_difficult_terrain_at`, row 38 `domain.rules.mental`/`domain.combat.mental` (`Compulsion`, `forced_pass`, `compliant_square`, `remove_effect_conditions`, `GRANTED_CONDITIONS`, `damage_end`) exist and are extended, never contradicted.

## Review Focus

1. **No new condition types; closed vocabularies only** — the 15 SRD conditions stay the registry; new states are effect kinds/modifiers validated by the loader. Test: Task 1, `test_impairment_vocabulary_is_closed_and_conditions_stay_fifteen`, `test_loader_rejects_unknown_impairment_kind_and_misplaced_fields`.
2. **Failed saves apply exactly the SRD condition sets; successes apply nothing except phantasmal killer half damage** — seeded saves, shared `_target_save`, SRD durations. Tests: Task 2 `test_color_spray_cone_blinds_failed_savers_until_casters_next_turn`, `test_hideous_laughter_prones_incapacitates_and_repeats_saves`, `test_sleep_incapacitates_then_unconscious_on_second_failed_save`; Task 3 `test_phantasmal_killer_save_damage_disadvantage_and_repeat_saves`.
3. **Repeat saves, damage-triggered saves and concentration cleanup share one lifecycle** — end-of-turn fresh saves, hideous laughter's damage save with advantage, sleep wake on damage, concentration strips conditions/forced behavior. Tests: Task 2 `test_hideous_laughter_damage_save_has_advantage_and_can_end`, `test_concentration_break_strips_impairment_conditions_and_forced_behavior`; Task 3 `test_phantasmal_force_deals_periodic_psychic_damage_at_casters_turn_start`.
4. **Forced behavior is deterministic and enforced in the domain, never the LLM** — confusion d10 table, fear/eyebite dash-away gate, dance speed 0 + collect action, curse forced Dodge; row-38 compulsion priority. Tests: Task 2 `test_fear_cone_drops_weapon_frightens_and_forces_dash_away`, `test_slow_cube_halves_speed_penalties_and_repeats_save`, `test_confusion_sphere_blocks_bonus_reaction_and_rolls_behavior_table`; Task 3 `test_irresistible_dance_charges_modes_and_action_repeat_save`, `test_bestow_curse_choices`; Task 6 `test_repeat_save_and_study_actions_end_effects`.
5. **Power-word thresholds are checked before any effect/damage; eyebite retarget is slot-free and resisted-set-gated** — hp <= 150 Stunned else Speed 0; hp <= 100 dies else 12d12 psychic; retarget spends action not slot. Tests: Task 4 `test_power_word_stun_threshold_and_repeat_save`, `test_power_word_kill_threshold_and_psychic_damage`, `test_eyebite_applies_asleep_panicked_or_sickened_and_retargets`.
6. **Placed hazards and glyphs are persistent combat records with deterministic hooks** — grease difficult terrain/entry/end-turn/expiry; symbol placement/trigger/one-shot sphere/six effects. Tests: Task 5 `test_grease_creates_difficult_terrain_and_prones_on_cast_enter_end_turn`, `test_symbol_glyph_placement_trigger_and_effect_choices`.
7. **New actions and application projection stay deterministic and self-only** — shake_awake/repeat_save/study resolvers; forced behavior reaches the actor's view/perception but never opponents; fallback proposes a legal action. Tests: Task 6 `test_shake_awake_ends_sleep_and_eyebite_asleep_within_5ft`, `test_repeat_save_and_study_actions_end_effects`, `test_forced_behavior_projected_to_actor_view_and_never_to_opponents`, `test_agent_fallback_produces_forced_proposal`.
8. **The register stays in lockstep** — 15 spells active, expected counts/bucket updated from the regenerated report, conditions 15/15, 11 deviation lines, freshness + conformance green. Test: Task 7, freshness + deviation tests + `test_conditions_power_words_conformance`.

## File Structure

```text
src/domain/rules/impairment.py                 # closed vocab, kinds, grants, symbol/power helpers (T1, T3, T4)
src/domain/rules/effects.py                    # 6 modifier fields, EFFECT_KINDS, CHOICE_KINDS, target mode (T1)
src/domain/rules/spells.py                     # SPELL_EFFECTS + impairment_kind/hp_threshold (T1)
src/domain/rules/actions/base.py               # ActionEconomy flags, SpellCastProposal.retarget, new ActionTypes (T1, T4, T6)
src/domain/combat/state.py                     # ActiveEffect fields, ForcedBehavior/HazardZone/Glyph, Combat maps (T1)
src/domain/events/events.py                    # 5 new frozen events (T1)
src/domain/combat/impairment.py                # apply_save_impairment, hooks, expiry, glyph/hazard runtime (T2-T5)
src/domain/rules/actions/forced.py             # validate_forced_behavior gate (T2)
src/domain/rules/actions/impairment_actions.py # ShakeAwake/RepeatSave/Study resolvers (T6)
src/domain/rules/mobility.py                   # effective_speed_ft halving consult (T2)
src/domain/rules/actions/attack.py             # target mode, one-attack cap, source disadvantage, curse rider (T2, T3)
src/domain/rules/actions/spell_cast.py         # save_impairment/power_word/ground_hazard/glyph dispatch, retarget (T2-T5)
src/domain/rules/actions/generic.py            # (only if action registration touches it)
src/domain/combat/conditions.py                # apply_condition only if turn-anchored/cleanup needs it (T2)
src/domain/combat/engine.py                    # turn hooks, repeat saves, damage hooks, action resolvers (T2-T6)
src/domain/combat/concentration.py             # generalized remove_effect_conditions + impairment cleanup (T2)
src/domain/combat/damage.py                    # impairment damage hooks call after row-38 hooks (T2)
src/domain/rules/actions/protocol.py           # validate_forced_behavior call after validate_compulsion (T2)
src/domain/rules/vision.py                     # difficult terrain OR hazard lookup (T5)
src/application/commands.py / game_service.py  # retarget threading, views, forced_proposal fallback (T4, T6)
src/application/views.py / agents/perception.py / agents/character_agent.py / agents/turn_service.py # forced projection (T6)
src/interfaces/api/app.py                      # ActionRequest.retarget (T6)
src/infrastructure/rules/loader.py             # impairment verb/field validation (T1)
data/rules/dnd5e-srd-5.2/spells.toml           # 15 rows activated (T2-T5)
src/infrastructure/rules/coverage_report.py    # counts, actions, deviations (T7)
docs/rules-coverage.md                         # regenerated (T7)
tests/domain/test_impairment.py (new) / test_effects.py / test_spell_cast.py / test_combat.py / test_actions.py / test_events.py / test_mobility.py / test_zones.py
tests/application/test_game_service.py / agents/test_perception.py / interfaces/test_api.py
tests/infrastructure/rules/test_ruleset_loader.py
tests/docs/test_rules_coverage.py
tests/conformance/test_spell_conformance.py
```

### Task 1: Impairment vocabulary, state, modifiers, events and loader validation

**Files:** Create `src/domain/rules/impairment.py`; Modify `src/domain/rules/effects.py`, `src/domain/rules/spells.py`, `src/domain/rules/actions/base.py`, `src/domain/combat/state.py`, `src/domain/events/events.py`, `src/infrastructure/rules/loader.py`; Test `tests/domain/test_impairment.py` (new), `tests/domain/test_effects.py`, `tests/domain/test_actions.py`, `tests/domain/test_events.py`, `tests/infrastructure/rules/test_ruleset_loader.py`.

**Interfaces:** Spec §2.1-§2.3, §2.6, §2.11, §3. `domain.rules.impairment`: `IMPAIRMENT_KINDS`, `IMPAIRMENT_VERBS`, `SYMBOL_EFFECTS`, `SYMBOL_EFFECT_KINDS`, `IMPAIRMENT_CHOICES`, `AOE_IMPAIRMENT_KINDS`, `IMPAIRMENT_CONCENTRATION`, `IMPAIRMENT_GRANTED_CONDITIONS`, `WAKEABLE_KINDS`, `FORCED_BEHAVIOR_KINDS`, `symbol_save_ability`, `symbol_condition`, `symbol_damage`, `symbol_duration_rounds`, `bestow_curse_modifiers`. `EffectModifiers` gains `speed_halved`, `attacks_against_advantage`, `no_reactions`, `no_bonus_actions`, `action_or_bonus_only`, `one_attack_per_action` (combine ORs); `EFFECT_KINDS` gains the spec §2.2 keys; `CHOICE_KINDS["bestow_curse"]`; `target_attack_roll_mode` combines advantage/disadvantage. `SPELL_EFFECTS` adds `save_impairment`, `power_word`, `ground_hazard`, `glyph`; `SpellData` adds `impairment_kind: str = ""`, `hp_threshold: int = 0`. `ActionEconomy` adds `bonus_actions_blocked`, `action_or_bonus_only` and enforces them in `use`/`can_take_action`/`can_take_bonus_action`. `ActiveEffect` adds `expires_on_turn_of`, `expires_turn_phase`, `created_round`, `action_repeat_save`. `ForcedBehavior`, `HazardZone`, `Glyph` dataclasses; `Combat` gains `forced_behaviors`, `hazard_zones`, `hazard_entered`, `glyphs`, `eyebite_resisted`; `clear_turn_effects` discards from `hazard_entered`; `can_take_reaction` refuses `no_reactions`. Events: `ForcedBehaviorApplied`, `HazardCreated`, `HazardRemoved`, `GlyphPlaced`, `GlyphTriggered` with spec §2.11 fields. Loader `_impairment_fields`, `_choices`/`_damage_dice`/`_damage_type`/`_save_ability`/`_save_success`/`_condition`/`_repeat_save` extension per spec §3.

- [ ] **Step 1: failing tests** — `test_impairment_vocabulary_is_closed_and_conditions_stay_fifteen`; `test_effect_modifiers_combine_new_flags_and_target_mode`; `test_action_economy_flags_block_bonus_and_mixed_use`; `test_active_effect_turn_anchor_fields_default_off`; `test_loader_rejects_unknown_impairment_kind_and_misplaced_fields`; `test_loader_validates_impairment_choices_and_hp_thresholds`; `test_impairment_events_are_frozen_and_json_safe`; `test_new_spell_verbs_load_closed_kinds`.
- [ ] **Step 2: FAIL** → **Step 3: implement** (module, fields, combine, state dataclasses/maps, events, loader validation) → **Step 4: PASS** (focused then full suite) →
- [ ] **Step 5: full suite + commit** — `feat(rules): impairment vocabulary and conditions-power-words foundation`.

### Task 2: `save_impairment` resolver and condition/forced spells

**Files:** Create `src/domain/combat/impairment.py`, `src/domain/rules/actions/forced.py`; Modify `src/domain/rules/actions/spell_cast.py`, `src/domain/rules/actions/attack.py`, `src/domain/rules/actions/protocol.py`, `src/domain/rules/mobility.py`, `src/domain/rules/effects.py`, `src/domain/combat/state.py`, `src/domain/combat/engine.py`, `src/domain/combat/concentration.py`, `src/domain/combat/damage.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_impairment.py` (extend), `tests/domain/test_spell_cast.py`, `tests/domain/test_combat.py`, `tests/domain/test_effects.py`, `tests/domain/test_mobility.py`, `tests/domain/test_actions.py`, `tests/domain/test_zones.py` (or combat), `tests/conformance/test_spell_conformance.py`.

**Interfaces:** Spec §2.4-§2.8. `domain.combat.impairment`: `apply_save_impairment(game, combat, collector, actor, target, spell, proposal) -> None`; `apply_impairment_effect(game, combat, collector, *, caster_id, spell_id, target_id, kind, modifiers, choice="", rounds_remaining=None, concentration=False, save_ability=None, save_dc=0, damage_end="", action_repeat_save=False, expires_on_turn_of=None, expires_turn_phase="", created_round=0, value=0) -> ActiveEffect`; `apply_turn_start(game, combat, collector, actor_id, dice) -> None`; `apply_end_of_turn(game, combat, collector, actor_id, dice) -> None`; `apply_damage_hooks(game, combat, collector, target_id, applied, source_id, dice) -> None`; `on_repeat_save_success(game, combat, collector, effect) -> None`; `on_effect_removed(combat, effect) -> None`; `expire_turn_anchored_effects(game, combat, collector, actor_id, phase) -> list[ActiveEffect]`. `domain.rules.actions.forced.validate_forced_behavior(game, combat, proposal) -> ValidationResult | None` called in `validate_turn` after `validate_compulsion`; confusion/fear/curse behaviors per spec §2.6. Engine: turn-start/end hooks, `_roll_effect_saves` skip `action_repeat_save` and delegate row-39 success to `on_repeat_save_success`, run `apply_damage_hooks` after row 38's damage hooks, economy flags at turn start/start. `remove_effect_conditions` unions grants and calls `on_effect_removed`; `SpellCastResolver` handles `save_impairment` single-target + AoE, pre-dispatch concentration break, and dispatch. Data rows activated: `color_spray`, `hideous_laughter`, `sleep`, `fear`, `slow`, `confusion` (full rows spec §4).
- [ ] **Step 1: failing tests** — `test_color_spray_cone_blinds_failed_savers_until_casters_next_turn`; `test_hideous_laughter_prones_incapacitates_and_repeats_saves`; `test_hideous_laughter_damage_save_has_advantage_and_can_end`; `test_sleep_incapacitates_then_unconscious_on_second_failed_save`; `test_fear_cone_drops_weapon_frightens_and_forces_dash_away`; `test_slow_cube_halves_speed_penalties_and_repeats_save`; `test_confusion_sphere_blocks_bonus_reaction_and_rolls_behavior_table`; `test_concentration_break_strips_impairment_conditions_and_forced_behavior`; loader/conformance row tests.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** (focused then full suite)
- [ ] **Step 5: full suite + commit** — `feat(rules): save impairment resolver and condition debuffs`.

### Task 3: Phantasmal, dance and curse spells

**Files:** Modify `src/domain/combat/impairment.py`, `src/domain/rules/actions/spell_cast.py`, `src/domain/rules/actions/attack.py`, `src/domain/rules/effects.py`, `src/domain/combat/engine.py`, `src/domain/combat/damage.py`, `src/domain/rules/impairment.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_impairment.py`, `tests/domain/test_spell_cast.py`, `tests/domain/test_combat.py`, `tests/domain/test_actions.py`, `tests/conformance/test_spell_conformance.py`.

**Interfaces:** Spec §2.5-§2.7. Extend `apply_save_impairment` branches: `phantasmal_force` (INT save, effect kind, periodic 2d8 psychic in `apply_turn_start`), `phantasmal_killer` (4d10+slot scaling psychic, half + end on success, effect kind with check/attack disadvantage, end-of-turn fail repeat damage / success ends), `irresistible_dance` (CHARMED + effect kind with modifiers/action_repeat_save; initial success short `irresistible_dance_short` rounds 1), `bestow_curse` (9 closed choices; `bestow_curse_modifiers`; `impairment.source_attack_disadvantage(combat, attacker_id, target_id) -> bool`; `impairment.apply_bestow_curse_dodge(game, combat, collector, actor_id, dice) -> None` in turn-start; `impairment.bestow_curse_extra_die(combat, target_id, caster_id) -> tuple[int, int]` and `after_attack_or_spell_damage(game, combat, collector, caster_id, target_id, damage, dice) -> None` called from attack/spell damage sites). `ActiveEffect.value` stores phantasmal_killer scaled dice count. Data rows activated: `phantasmal_force`, `phantasmal_killer`, `irresistible_dance`, `bestow_curse`.
- [ ] **Step 1: failing tests** — `test_phantasmal_force_deals_periodic_psychic_damage_at_casters_turn_start`; `test_phantasmal_killer_save_damage_disadvantage_and_repeat_saves`; `test_irresistible_dance_charges_modes_and_action_repeat_save`; `test_bestow_curse_choices` (ability/attack/forced dodge/extra damage); `test_bestow_curse_extra_damage_triggers_only_on_casters_attack_or_spell`; loader/conformance row tests.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** (focused then full suite)
- [ ] **Step 5: full suite + commit** — `feat(rules): phantasmal, dance and curse spells`.

### Task 4: Eyebite and power words

**Files:** Modify `src/domain/rules/actions/base.py`, `src/domain/rules/actions/spell_cast.py`, `src/domain/combat/impairment.py`, `src/domain/combat/state.py`, `src/domain/combat/engine.py`, `src/domain/combat/concentration.py`, `src/domain/rules/impairment.py`, `src/domain/events/events.py` (only if an event field is needed), `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_impairment.py`, `tests/domain/test_spell_cast.py`, `tests/domain/test_combat.py`, `tests/domain/test_events.py`, `tests/conformance/test_spell_conformance.py`.

**Interfaces:** Spec §2.10. `SpellCastProposal.retarget: bool = False`; `SpellCastResolver.validate` accepts retarget only for `eyebite` while `actor.concentrating_on == "eyebite"`, with choice/target/range/resisted-set checks (`invalid_action`/`invalid_target`); resolve spends action, records `SpellCast(slot_level=0)`, skips slot spend and concentration restart, dispatches `apply_save_impairment`; on initial success adds target to `Combat.eyebite_resisted[caster]`; concentration cleanup strips eyebite effects/conditions/forced behaviors and pops `eyebite_resisted`. Effects: `eyebite_asleep` (UNCONSCIOUS, damage_end "any"), `eyebite_panicked` (FRIGHTENED + `must_dash_away`; end-of-turn >=60 ft and no LOS removes it), `eyebite_sickened` (POISONED). `save_impairment` eyebite choices closed. `_dispatch_effect` handles `power_word`; `SpellData.hp_threshold` drives `power_word_stun` (Stunned condition with CON save/dc, else speed-zero turn-anchored effect) and `power_word_kill` (`confirm_death` when hp <= 100, else seeded 12d12 psychic with `source_id`). `effect_modifiers_for`/`impairment` helpers for turn anchor. Data rows activated: `eyebite`, `power_word_stun`, `power_word_kill`.
- [ ] **Step 1: failing tests** — `test_eyebite_applies_asleep_panicked_or_sickened_and_retargets` (seeded save, choices, retarget no-slot/action, resisted set, concentration cleanup); `test_power_word_stun_threshold_and_repeat_save` (150 boundary, stunned + CON end-of-turn save, else speed 0 until start of caster's next turn); `test_power_word_kill_threshold_and_psychic_damage` (100 boundary via `confirm_death`, 101+ 12d12 seeded psychic); loader/conformance row tests.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** (focused then full suite)
- [ ] **Step 5: full suite + commit** — `feat(rules): eyebite and power word spells`.

### Task 5: Grease hazard and symbol glyph

**Files:** Modify `src/domain/combat/impairment.py`, `src/domain/rules/actions/spell_cast.py`, `src/domain/combat/engine.py`, `src/domain/combat/state.py`, `src/domain/rules/actions/move.py` (only if the after-move hook lives there), `src/domain/rules/vision.py`, `src/domain/events/events.py` (only if fields need adjustment), `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_impairment.py`, `tests/domain/test_spell_cast.py`, `tests/domain/test_combat.py`, `tests/domain/test_zones.py`, `tests/domain/test_events.py`, `tests/conformance/test_spell_conformance.py`.

**Interfaces:** Spec §2.8-§2.9, §3. `SpellCastResolver._dispatch_effect` adds `ground_hazard` and `glyph`; `_ground_hazard` builds `template_squares(board, origin, "cube(10)", anchor, None)`, stores `HazardZone` in `combat.hazard_zones[(actor.id, "grease")]`, runs initial fresh DEX saves for living non-casters in squares, records `HazardCreated`; `_glyph` validates board/origin within 5 ft (spec §2.9), stores `combat.glyphs[(actor.id, "symbol")] = Glyph(...)`, records `GlyphPlaced`. `impairment`: `hazard_at`, `is_difficult_terrain_at`, `place_hazard`, `after_move(game, combat, collector, actor_id, dice)`, `check_glyph_at_turn_start(...)`, `trigger_glyph(game, combat, collector, glyph, dice)`, `tick_hazards(combat, caster_id, collector, round_number)`; `apply_end_of_turn` adds grease end-of-turn save and symbol fear/eyebite panicked end checks. `vision.movement_cost_ft`/`is_difficult_terrain_at` ORs `impairment.is_difficult_terrain_at`. Engine `resolve` calls `after_move` after a valid `MOVE`; `advance_turn`/`apply_turn_start` calls `check_glyph_at_turn_start`; `_roll_recovery_saves` calls `apply_end_of_turn`; caster turn-end ticks hazards. `symbol` six effects per spec §2.9 (save ability, damage, condition/effect duration, forced behavior, wake). Data rows activated: `grease`, `symbol`.
- [ ] **Step 1: failing tests** — `test_grease_creates_difficult_terrain_and_prones_on_cast_enter_end_turn` (seeded DEX saves, double move cost, freedom_of_movement bypass, once-per-turn entry, expiry/HazardRemoved); `test_symbol_glyph_placement_trigger_and_effect_choices` (validation/range/board, GlyphPlaced, non-caster trigger only, GlyphTriggered, seeded sphere for all six choices, choice closure); `test_symbol_glyph_no_trigger_on_caster`; loader/conformance row tests.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** (focused then full suite)
- [ ] **Step 5: full suite + commit** — `feat(rules): grease hazard and symbol glyph`.

### Task 6: Actions, application projection and forced-behavior pipeline

**Files:** Modify `src/domain/rules/actions/base.py`, `src/domain/rules/actions/impairment_actions.py` (create), `src/domain/combat/engine.py`, `src/domain/rules/actions/protocol.py`, `src/application/commands.py`, `src/application/game_service.py`, `src/application/views.py`, `src/application/agents/perception.py`, `src/application/agents/character_agent.py`, `src/application/agents/turn_service.py`, `src/interfaces/api/app.py`; Test `tests/domain/test_actions.py`, `tests/application/test_game_service.py`, `tests/application/agents/test_perception.py`, `tests/interfaces/test_api.py`, `tests/conformance/test_spell_conformance.py`.

**Interfaces:** Spec §2.11. `ActionType.SHAKE_AWAKE = "shake_awake"`, `ActionType.REPEAT_SAVE = "repeat_save"`, `ActionType.STUDY = "study"` (`ActionCategory.ACTION`, registered in `CombatEngine.__init__`). `actions/impairment_actions.py`: `ShakeAwakeResolver` (5-ft other target with `WAKEABLE_KINDS` effect, removes effect + conditions with reason `"shaken"`), `RepeatSaveResolver` (active `action_repeat_save` effect; fresh save; `RecoverySaveRequested/Resolved`; success `on_repeat_save_success`), `StudyResolver` (active `phantasmal_force` effect; INT Investigation check; `AbilityCheckRequested/Resolved`; success removes effect and ends concentration if last target). `SubmitActionCommand.retarget: bool = False`, `GameService._proposal_from` threads it to `SpellCastProposal.retarget`; `ActionRequest.retarget: bool = False` in API. `application.views.ForcedBehaviorView(kind, directive, source_id, target_id)`; `CharacterView.forced_behaviors: tuple[ForcedBehaviorView, ...] = ()`; `AgentPerception.forced_behaviors: tuple[CompulsionBrief, ...] = ()` (self-only); `CharacterAgent.build_user_prompt` lists them; `GameService.forced_proposal(game_id, actor_id)` deterministic legal proposal for confusion_move/confusion_attack/must_dash_away or None; `AgentTurnService._fallback` consults it (after/alongside row 38 compulsion fallback) and `OpponentBrief`/`OBSERVABLE_CONDITIONS` unchanged.
- [ ] **Step 1: failing tests** — `test_shake_awake_ends_sleep_and_eyebite_asleep_within_5ft` (range/other-target validation, action cost, conditions removed `"shaken"`); `test_repeat_save_and_study_actions_end_effects` (dance collect success/fail, phantasmal force Study success ends/concentration breaks); `test_forced_behavior_projected_to_actor_view_and_never_to_opponents`; `test_agent_fallback_produces_forced_proposal`; `test_retarget_command_and_api_thread_spell_cast_proposal`; `test_new_action_types_available_through_game_service`.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** (focused then full suite)
- [ ] **Step 5: full suite + commit** — `feat(rules): impairment actions and forced-behavior projection`.

### Task 7: Coverage report, deviations register and conformance

**Files:** Modify `src/infrastructure/rules/coverage_report.py`, `tests/docs/test_rules_coverage.py`, `tests/conformance/test_spell_conformance.py`; Regenerate `docs/rules-coverage.md`.

- [ ] **Step 1: update the report** — active/deferred counts 155/130 expected (adjust to regenerated report); the `condition or forced behavior is not in implemented vocabulary` bucket shrinks by the 15 activated rows; conditions remain 15/15; actions list gains `shake_awake`, `repeat_save`, `study` (update count); append the 11 deviation strings from spec §5 to `_DEVIATIONS` and the freshness test's `DEVIATIONS` tuple; extend conformance with one seeded case per new contract (`test_conditions_power_words_conformance` or per-contract tests).
- [ ] **Step 2: regenerate** `docs/rules-coverage.md` via the report builder; freshness gate byte-for-byte.
- [ ] **Step 3: full suite + commit** — `docs(rules): record conditions and power words in the coverage report`.

## Self-Review Checklist

- Spec §1 → task data rows; §2.1 → Task 1 (no new conditions, vocab); §2.2 → Task 1/2 (modifiers + consult sites); §2.3 → Task 1/2 (state + turn anchoring); §2.4-§2.7 → Tasks 2-3 (resolver, per-spell, forced, cleanup); §2.8-§2.9 → Task 5 (grease, symbol); §2.10 → Task 4 (eyebite, power words); §2.11 → Task 6 (actions, application, events); §3-§4 → Tasks 1-5 loader/data; §5-§6 → Task 7. ✔
- Review Focus 1-8 each have owning named tests. ✔
- No new dependencies; closed vocabularies loader-validated; seeded dice pinned; past-tense events only. ✔
- No step writes a body the signatures and tests determine. ✔

