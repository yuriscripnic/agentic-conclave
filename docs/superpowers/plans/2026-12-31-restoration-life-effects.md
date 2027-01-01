# Restoration and Life Effects Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Activate 14 deferred SRD 5.2 restoration/life spells (`heal`, `mass_heal`, `power_word_heal`, `regenerate`, `spare_the_dying`, `revivify`, `resurrection`, `true_resurrection`, `raise_dead`, `lesser_restoration`, `greater_restoration`, `remove_curse`, `aid`, `false_life`) by extending the deterministic vitality model and spell vocabulary.

**Architecture:** Six tasks in dependency order: (1) vitality overlays on `HitPoints`/`Character` (temporary HP, max-HP increase/decrease, revive) plus `apply_damage_and_drop` temp-first damage and persistence mapping; (2) extended `heal` verb (flat, dice+flat, pool, to-max, condition ending) and its four rows; (3) `restore_condition`/`remove_curse` plus the `condition_choice` proposal/command field and three rows; (4) `stabilize`/`revive` and four rows; (5) `temp_hp`/`hp_bonus`, `Combat.hp_bonuses`, engine tick/end cleanup, long-rest temp reset and two rows; (6) coverage report, deviation register and conformance in lockstep. Everything runs on the committed domain interfaces — the row-33 effect modifier layer is optional synergy only.

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-31-restoration-life-effects-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies; SRD 5.2 CC-BY-4.0 content only; no LLM in rules.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- **Keep every response SHORT (one line between tool calls)** — commit incrementally.
- Run `pytest -q` at the start of each task and confirm the full suite is green before that task's final commit (baseline grows with row 33; use the actual pre-task count). The conformance suite and the coverage-report freshness gate stay green.
- Do not touch the PART II GATE / FROZEN blocks, the Implementation Plan doc, `tests/domain/test_effects.py` (row 33), or anything outside the files a task names.

## Review Focus

1. **Temporary HP absorbs first and never hides massive damage** — `apply_damage` consumes temporary HP first; the massive-damage remainder subtracts temp absorption; `DamageApplied` payload stays byte-identical when no temp exists. Test: Task 1, `test_temporary_hp_absorbs_damage_before_current_hp`, `test_massive_damage_uses_damage_beyond_temp_and_current`, `test_damage_applied_payload_omits_zero_temp_fields`.
2. **Flat healing has no dice and upcasts flat** — `heal` restores exactly 70 (100 in a 9th-level slot) without touching the dice stream; `mass_heal` fills named targets in order; `power_word_heal` fills to max. Tests: Task 2, `test_heal_restores_flat_70_without_dice`, `test_heal_upcast_adds_flat_10_per_slot`, `test_mass_heal_pool_fills_targets_in_order_and_ends_conditions`, `test_power_word_heal_fills_to_max_and_ends_listed_conditions`.
3. **Restoration ends exactly one condition from the closed row list** — chosen `condition_choice` validated before the slot; greater_restoration decrements exhaustion by one level. Tests: Task 3, `test_lesser_restoration_ends_one_listed_condition`, `test_restore_condition_rejects_unlisted_choice`, `test_greater_restoration_reduces_exhaustion_by_one_level`.
4. **Revival requires a genuinely dead target and re-enters turn order** — dying creatures rejected before the slot; revived character takes turns again. Tests: Task 4, `test_revivify_revives_dead_creature_with_1_hp`, `test_revive_rejects_living_or_dying_target`, `test_revived_character_takes_turns_again`.
5. **aid's bonus never leaks and false_life never stacks** — bonus reverts at duration tick and at combat end; temp HP keeps the larger pool; long rest clears temp. Tests: Task 5, `test_aid_bonus_expires_on_turn_tick_and_combat_end`, `test_temporary_hp_does_not_stack_keeps_larger`, `test_long_rest_clears_temporary_hp`.
6. **The register stays in lockstep** — active/deferred counts and buckets move in lockstep (expected 98 active / 187 deferred from the 84/201 base after row 33; adjust to the regenerated report), the two emptied buckets vanish, deviations listed, report regenerates byte-for-byte. Test: Task 6, `test_report_lists_documented_deviations` + freshness.

---

## File Structure

```text
src/domain/character/vitals.py                  # temporary HP, max increase/decrease (T1)
src/domain/character/character.py               # vitality ops + revive (T1, T5)
src/domain/combat/damage.py                     # temp-first remainder (T1)
src/domain/events/events.py                     # DamageApplied temp fields (T1)
src/infrastructure/persistence/postgres/mapping.py  # hit_points.temporary (T1)
src/domain/rules/spells.py                      # SpellData fields + SPELL_EFFECTS (T2-T5)
src/domain/rules/actions/spell_cast.py          # heal extensions, new verbs, checks (T2-T5)
src/domain/rules/actions/base.py                # SpellCastProposal.condition_choice (T3)
src/application/commands.py / game_service.py   # condition_choice, long-rest temp clear (T3, T5)
src/domain/combat/state.py / engine.py          # ActiveHitPointBonus, tick, _end cleanup (T5)
src/infrastructure/rules/loader.py              # new fields/verbs validation (T2-T5)
data/rules/dnd5e-srd-5.2/spells.toml            # 14 rows activated (T2-T5)
src/infrastructure/rules/coverage_report.py     # deviations, counts (T6)
tests/docs/test_rules_coverage.py               # buckets + deviations tuple (T6)
docs/rules-coverage.md                          # regenerated (T6)
tests/domain/test_vitals.py / test_character.py / test_damage.py / test_events.py
tests/domain/test_spell_cast.py / test_combat.py / test_spell_data.py
tests/infrastructure/rules/test_ruleset_loader.py / tests/infrastructure/test_postgres_mapping.py
tests/application/test_game_service.py / tests/conformance/test_spell_conformance.py
```

### Task 1: Vitality overlays — temporary HP, max-HP bonus, revive

**Files:** Modify `src/domain/character/vitals.py`, `src/domain/character/character.py`, `src/domain/combat/damage.py`, `src/domain/events/events.py`, `src/infrastructure/persistence/postgres/mapping.py`; Test `tests/domain/test_vitals.py` (extend), `tests/domain/test_character.py` (extend), `tests/domain/test_damage.py` (extend), `tests/domain/test_events.py` (extend), `tests/infrastructure/test_postgres_mapping.py` (extend).

**Interfaces:** Spec §2. `HitPoints.temporary: int = 0` (validation `>= 0`); `apply_damage` absorbs temp first; `with_temporary_hp(amount)` keeps `max(old, amount)`; `with_maximum_increase(amount)` adds to current and maximum; `with_maximum_decrease(amount)` lowers maximum (floor 1) and clamps current; `apply_healing` preserves temporary. `Character.grant_temporary_hp(amount)`, `clear_temporary_hp()`, `increase_hit_point_maximum(amount)`, `decrease_hit_point_maximum(amount)`, `revive(hit_points)` (requires `_dead`, clears it, sets current, keeps maximum/temporary). `apply_damage_and_drop` computes `remaining = applied - (temp_before - temp_after) - hp_before`; `DamageApplied` gains `temp_hp_before: int = 0`, `temp_hp_after: int = 0` with `to_payload` deleting both when `temp_hp_before == 0`. Persistence mapping writes `hit_points.temporary` and defaults legacy documents to 0.

- [ ] **Step 1: failing tests** — `test_temporary_hp_absorbs_damage_before_current_hp`; `test_temporary_hp_does_not_stack_keeps_larger`; `test_increase_and_decrease_max_hp_clamp_current`; `test_revive_clears_dead_and_sets_hp`; `test_revive_rejects_non_dead_character`; `test_massive_damage_uses_damage_beyond_temp_and_current`; `test_damage_applied_records_temporary_hp_fields`; `test_damage_applied_payload_omits_zero_temp_fields`; `test_character_document_round_trips_temporary_hp_and_defaults_legacy_zero`.
- [ ] **Step 2: FAIL** → **Step 3: implement** (vitals, character ops, damage remainder, event fields, mapping) → **Step 4: PASS** (focused then full suite) →
- [ ] **Step 5: full suite + commit** — `feat(domain): temporary hp, max-hp bonus and revive operations`.

### Task 2: Extended `heal` verb — heal, mass_heal, power_word_heal, regenerate

**Files:** Modify `src/domain/rules/spells.py`, `src/domain/rules/actions/spell_cast.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py` (extend), `tests/domain/test_spell_data.py` (extend), `tests/infrastructure/rules/test_ruleset_loader.py` (extend).

**Interfaces:** Spec §3 and §4 `_heal`. `SpellData` gains `flat_heal`, `flat_heal_per_slot`, `heal_dice_bonus`, `heal_uses_caster_modifier=True`, `heal_to_max`, `heal_pool`, `max_targets`, `ends_conditions: tuple[str, ...]`. `_variable_target_geometry_check`, `_targets`/`resolve` honoring `max_targets` (loop per target; `heal_pool > 0` routes to `_heal_pool`), `_heal_pool`, `_end_conditions(collector, target, ends_conditions)`. Loader: exactly one heal source per `heal` row; non-dice heal rows have zero dice and empty `damage_type`; `flat_heal_per_slot` requires `flat_heal`; `heal_dice_bonus` requires dice; `heal_pool` requires `max_targets != 0`; `ends_conditions` closed and valid only on `heal`/`restore_condition`/`revive`; `max_targets` valid only on `heal`/`hp_bonus` (`-1` or `>= 1`, `targets_count == 1`). Data rows per spec §5: `heal` (flat 70, +10/slot, six conditions), `mass_heal` (pool 700, `max_targets=-1`, six conditions), `power_word_heal` (`heal_to_max`, four conditions), `regenerate` (4d8 + 15, no caster modifier, duration 4800).

- [ ] **Step 1: failing tests** — `test_heal_restores_flat_70_without_dice`; `test_heal_upcast_adds_flat_10_per_slot`; `test_heal_ends_the_six_conditions_on_target`; `test_mass_heal_pool_fills_targets_in_order_and_ends_conditions`; `test_mass_heal_rejects_duplicate_targets`; `test_power_word_heal_fills_to_max_and_ends_listed_conditions`; `test_regenerate_rolls_4d8_plus_15_without_caster_modifier`; loader tests `test_heal_requires_exactly_one_healing_source`, `test_restoration_fields_rejected_on_other_effects`, `test_max_targets_validation`.
- [ ] **Step 2: FAIL** → **Step 3: implement** (fields, resolver branches, loader rules, four data rows) → **Step 4: PASS** (focused then full suite) →
- [ ] **Step 5: full suite + commit** — `feat(rules): flat, pool and to-max healing activate four SRD spells`.

### Task 3: Condition restoration — lesser_restoration, greater_restoration, remove_curse

**Files:** Modify `src/domain/rules/actions/base.py`, `src/application/commands.py`, `src/application/game_service.py`, `src/domain/rules/spells.py`, `src/domain/rules/actions/spell_cast.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py` (extend), `tests/application/test_game_service.py` (extend), `tests/infrastructure/rules/test_ruleset_loader.py` (extend).

**Interfaces:** Spec §3-§4. `SPELL_EFFECTS` gains `"restore_condition"` and `"remove_curse"`; `SpellCastProposal.condition_choice: str = ""`; `SubmitActionCommand.condition_choice: str | None = None` threaded in `_proposal_from`; `_TARGETED_EFFECTS` adds both verbs and `_heal_target_check` applies. `_restore_condition_check(game, spell, proposal)` validates the closed choice / deterministic first-present selection before the slot; `_restore_condition` ends exactly one condition (EXHAUSTED decrements one level via `ConditionRemoved` + `ConditionApplied` with `exhaustion_level`; others removed with reason `"removed"`), records `SpellEffectApplied(kind="restore_condition")`. `_remove_curse` records `SpellEffectApplied(kind="remove_curse")` only. Loader: `restore_condition` requires non-empty closed `ends_conditions` and no dice/save fields; `remove_curse` rejects extra fields. Data rows: `lesser_restoration` (bonus_action, `ends_conditions=[blinded, deafened, paralyzed, poisoned]`), `greater_restoration` (`ends_conditions=[exhausted, charmed, petrified]`), `remove_curse`.

- [ ] **Step 1: failing tests** — `test_lesser_restoration_ends_one_listed_condition`; `test_lesser_restoration_uses_bonus_action`; `test_lesser_restoration_choice_selects_condition`; `test_restore_condition_rejects_unlisted_choice`; `test_restore_condition_rejects_when_target_lacks_condition`; `test_greater_restoration_reduces_exhaustion_by_one_level`; `test_greater_restoration_removes_petrified_and_charmed`; `test_remove_curse_records_noop_marker`; `test_command_threads_condition_choice`; loader tests `test_restore_condition_requires_closed_conditions`.
- [ ] **Step 2: FAIL** → **Step 3: implement** (verbs, proposal/command field, checks, resolver methods, loader, three rows) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(rules): condition restoration spells and condition choice`.

### Task 4: Stabilization and revival — spare_the_dying, revivify, resurrection, true_resurrection, raise_dead

**Files:** Modify `src/domain/rules/spells.py`, `src/domain/rules/actions/spell_cast.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py` (extend), `tests/infrastructure/rules/test_ruleset_loader.py` (extend).

**Interfaces:** Spec §3-§4. `SPELL_EFFECTS` gains `"stabilize"` and `"revive"`; `SpellData.revive_hp: int = 0`; `_TARGETED_EFFECTS` adds both. `_stabilize_target_check` (non-dead, 0 HP, in `combat.dying`, no side rule); `_stabilize` deletes the tracker, records `Stabilized` + `SpellEffectApplied(kind="stabilize")`. `_revive_target_check` (requires `target.is_dead()`, no side rule); `_revive` computes `new_hp` (`revive_hp` or maximum), calls `target.revive(new_hp)`, pops any dying tracker, records `HealingApplied` + `SpellEffectApplied(kind="revive")`, then `_end_conditions`. Loader: `stabilize` rejects extra fields; `revive` validates `revive_hp >= 0`, optional closed `ends_conditions`, non-concentration, duration 0. Data rows: `spare_the_dying` (cantrip, range 15, `scaling="cantrip"`), `revivify` (`revive_hp=1`), `resurrection` (`revive_hp=0`, `ends_conditions=[poisoned]`), `true_resurrection` (same, action cast per deviation), `raise_dead` (`revive_hp=1`, `ends_conditions=[poisoned]`, 1-hour cast modeled as action per deviation).

- [ ] **Step 1: failing tests** — `test_spare_the_dying_stabilizes_a_dying_creature`; `test_spare_the_dying_rejects_healthy_or_dead_target`; `test_spare_the_dying_has_15ft_range`; `test_revivify_revives_dead_creature_with_1_hp`; `test_revive_rejects_living_or_dying_target`; `test_resurrection_revives_at_full_hp_and_clears_poisoned`; `test_true_resurrection_revives_at_full_hp`; `test_raise_dead_revives_with_1_hp_and_clears_poisoned`; `test_revived_character_takes_turns_again`; loader tests `test_revive_and_stabilize_rows_validate`.
- [ ] **Step 2: FAIL** → **Step 3: implement** (verbs, checks, resolvers, loader, four rows) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(rules): stabilization and revival spells`.

### Task 5: Temporary HP and max-HP bonus — false_life, aid

**Files:** Modify `src/domain/rules/spells.py`, `src/domain/rules/actions/spell_cast.py`, `src/domain/combat/state.py`, `src/domain/combat/engine.py`, `src/domain/character/character.py`, `src/application/game_service.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py` (extend), `tests/domain/test_combat.py` (extend), `tests/application/test_game_service.py` (extend), `tests/infrastructure/rules/test_ruleset_loader.py` (extend).

**Interfaces:** Spec §3-§5. `SPELL_EFFECTS` gains `"temp_hp"` and `"hp_bonus"`; `SpellData` gains `temp_hp_die_count`, `temp_hp_die_size`, `temp_hp_bonus`, `temp_hp_per_slot`, `hp_bonus`, `hp_bonus_per_slot`. `_temp_hp` self-cast (rolls 2d4, adds bonus and slot scaling, `actor.grant_temporary_hp`, records `SpellEffectApplied(kind="temp_hp")`); `_hp_bonus` per target replaces any prior entry in `Combat.hp_bonuses` (decrease old bonus first), increases max/current, stores `ActiveHitPointBonus(spell_id, caster_id, bonus, rounds_remaining)`, records `SpellEffectApplied(kind="hp_bonus")`; `_heal_target_check` reused for `hp_bonus`. `ActiveHitPointBonus` dataclass in `state.py`; `Combat.hp_bonuses: dict[CharacterId, ActiveHitPointBonus]`; `_roll_recovery_saves` ticks the acting actor's entry and reverts at zero; `_end(self, game, combat, collector, winner_side)` reverts all entries (update both `advance_turn` call sites); `GameService.long_rest` calls `clear_temporary_hp` for each living party member. Loader validates the two verbs per spec §3. Data rows: `false_life` (level 1, range 0, 2d4+4, +5/slot, duration 600) and `aid` (level 2, range 30, `max_targets=3`, +5 max/current, +5/slot, duration 4800).

- [ ] **Step 1: failing tests** — `test_false_life_grants_seeded_temporary_hp`; `test_false_life_upcast_adds_five_per_slot`; `test_aid_increases_max_and_current_hp_for_up_to_three_allies`; `test_aid_upcast_adds_five_per_slot`; `test_aid_rejects_more_than_three_targets`; `test_aid_bonus_expires_on_turn_tick_and_combat_end`; `test_aid_recast_replaces_not_stacks`; `test_long_rest_clears_temporary_hp`; loader test `test_temp_hp_and_hp_bonus_rows_validate`.
- [ ] **Step 2: FAIL** → **Step 3: implement** (store, tick, `_end` cleanup, resolver methods, loader, rows) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(rules): false life and aid on the vitality overlays`.

### Task 6: Coverage report, deviation register, conformance (last; mechanical)

**Files:** Modify `src/infrastructure/rules/coverage_report.py`, `tests/docs/test_rules_coverage.py`, `tests/conformance/test_spell_conformance.py`; regenerate `docs/rules-coverage.md`.

- [ ] **Step 1: update the report and tests in lockstep** — append every deviation line of spec §6 to `coverage_report._DEVIATIONS` and add each unique substring to `tests/docs/test_rules_coverage.py::DEVIATIONS`; update `DEFERRED_BUCKETS` to the regenerated counts (expected starting from 84 active / 201 deferred after row 33: 14 rows move, delete the `"flat no-dice healing is not in implemented vocabulary"` and `"max-HP or temporary-HP change is not in implemented vocabulary"` keys, shrink `"effect is not in implemented vocabulary"` by the remaining activations; expected split ~98/187 — adjust to whatever the regenerated report shows); update `tests/conformance/test_spell_conformance.py` `spell_coverage(ruleset)` pin and docstring; add seeded conformance cases `test_heal_flat_and_upcast_conformance`, `test_mass_heal_pool_and_conditions_conformance`, `test_power_word_heal_conformance`, `test_regenerate_dice_conformance`, `test_spare_the_dying_conformance`, `test_revive_ladder_conformance`, `test_restoration_condition_choice_conformance`, `test_false_life_and_aid_conformance` (adjust names/counts to the actual regenerated report).
- [ ] **Step 2: regenerate** `docs/rules-coverage.md` via the report builder; the freshness gate must pass byte-for-byte.
- [ ] **Step 3: full suite + commit** — `docs(rules): record the restoration and life effects in the coverage report`.

## Self-Review Checklist

- Spec §2 → Task 1 (HitPoints, Character ops, damage ordering, mapping); §3 → fields/loader across Tasks 2-5; §4 → resolver split across Tasks 2-5; §5 → data rows in Tasks 2-5; §6 → Task 6 register. ✔
- Review Focus 1-6 each have an owning named test. ✔
- No new dependencies; closed vocabularies stay closed and loader-validated; no new event classes (only additive `DamageApplied` temp fields omitted when zero). ✔
- Row 34 imports nothing from the row-33 effect layer; optional synergy is noted only in spec §7. ✔
- Coverage report counts are stated as expected values and adjusted to the regenerated report. ✔
- No step writes a body the signature plus failing tests do not determine. ✔