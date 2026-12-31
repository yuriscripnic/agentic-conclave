# Effect Modifier Layer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the single-slot numeric buff store with a general active-effect modifier layer and activate 27 SRD 5.2 buff/debuff spells on top of it.

**Architecture:** Six tasks in dependency order: (1) effects core + consult sites + migration of the four existing buff spells; (2) choice plumbing + defensive buffs; (3) roll-modifier spells; (4) attack/damage reaction buffs; (5) granted actions/movement (`jump`, `true_strike`, `dragons_breath`); (6) coverage report/register. Closed effect kinds and choices are validated by the loader; effects resolve through the deterministic domain only.

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-31-effect-modifier-layer-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies; SRD 5.2 CC-BY-4.0 content only.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- **Keep every response SHORT (one line between tool calls)** — commit incrementally.
- Full suite (`pytest -q`) green before each task's final commit (baseline after row 32: 1558-ish passed, 3 deselected, 1 warning). Conformance and coverage freshness gates stay green.
- Do not touch the PART II GATE / FROZEN blocks, the Implementation Plan doc, or anything outside the files a task names.

## Review Focus

1. **Same-spell effects replace, different spells coexist** — casting a buff twice replaces it; two kinds on one target combine (sums/OR/unions). Test: Task 1, `test_same_spell_effect_replaces_and_other_spells_coexist`.
2. **Every consult reads the one combined lookup** — AC, attack, save, check, damage, movement, healing, death saves each call `modifiers_for`/`combine_modifiers`; no site re-derives from `Combat.effects`. Tasks 1-5 pin one test per site.
3. **Concentration removes only that caster's spell effects; durations tick** — breaking concentration drops the caster's effect on every target; non-concentration effects expire at `rounds_remaining` zero. Test: Task 1, `test_concentration_break_removes_effects_of_that_spell_only`, `test_non_concentration_effect_expires_on_target_turn_end`.
4. **Choice values are validated against the closed per-spell tuple and stored** — missing/unknown choice rejects before slots are spent. Test: Task 2, `test_choice_required_and_closed_on_choice_spells`.
5. **One-shot modifiers are consumed exactly once** — guidance/resistance d4 adds to one check/save then removes the effect; death_ward triggers once; sanctuary rolls its save before the attack. Tests: Tasks 3-4.
6. **The register stays in lockstep** — all 27 spells active, bucket counts drop accordingly, report regenerates byte-for-byte, deviations recorded. Test: Task 6.

## File Structure

```text
src/domain/rules/effects.py                  # EffectModifiers, EFFECT_KINDS, CHOICE_KINDS, combine/lookups (T1)
src/domain/combat/state.py                   # ActiveEffect, Combat.effects (T1)
src/domain/combat/engine.py                  # effect ticks, repeat saves, death-save advantage (T1, T3, T4)
src/domain/combat/concentration.py           # clear effects of broken spell (T1)
src/domain/rules/spells.py                   # choice fields, effect helpers (T1, T2)
src/domain/rules/defense.py                  # effective_ac modifiers param (T1)
src/domain/rules/actions/attack.py           # modes/bonus/damage, mirror image, fire shield, sanctuary (T1, T3, T4)
src/domain/rules/actions/spell_cast.py       # spell attacks, saves, healing, new verbs, effects apply (T1-T5)
src/domain/rules/actions/generic.py / move.py # movement, jump, checks (T1, T3, T5)
src/domain/rules/actions/base.py             # SpellCastProposal.choice, BreathWeaponProposal, ActionType (T2, T5)
src/domain/rules/actions/breath.py           # BreathWeaponResolver (T5)
src/application/commands.py / game_service.py / interfaces DTOs # choice threading (T2)
src/infrastructure/rules/loader.py           # effect kinds/choices/verbs validation (T1-T5)
data/rules/dnd5e-srd-5.2/spells.toml         # 27 rows activated (T2-T5)
data/rules/dnd5e-srd-5.2/statblocks.toml     # creature_type (T2)
src/infrastructure/rules/coverage_report.py / docs/rules-coverage.md (T6)
tests/domain/... / tests/infrastructure/rules/test_ruleset_loader.py / tests/conformance/...
```

### Task 1: Effects core, consult sites, existing-buff migration

**Files:** Create `src/domain/rules/effects.py`; Modify `src/domain/combat/state.py`, `src/domain/combat/engine.py`, `src/domain/combat/concentration.py`, `src/domain/rules/defense.py`, `src/domain/rules/actions/attack.py`, `src/domain/rules/actions/spell_cast.py`, `src/domain/rules/actions/generic.py`, `src/domain/rules/actions/move.py`, `src/infrastructure/rules/loader.py`; Test `tests/domain/test_effects.py` (new), `tests/domain/test_spell_cast.py`, `tests/domain/test_combat.py`, `tests/domain/test_defense.py` and the existing buff test files (named updates for `Combat.buffs`/`ActiveBuff`).

**Interfaces:** Spec §2 (`EffectModifiers`, `ActiveEffect`, `Combat.effects`, helpers, `EFFECT_KINDS`) and §3 consult sites. Retire `ActiveBuff`/`Combat.buffs`/`spell_buff_bonus`/`spell_buff_speed_double`; `longstrider`/`expeditious_retreat`/`shield_of_faith`/`haste` become kinds with the same mechanical outcomes (`haste` kind recognised at the AC/movement consult). `_buff`/`_apply_buff` write `ActiveEffect` entries (same-spell replace; concentration flag; non-concentration duration from `duration_rounds`); concentration cleanup removes the caster's matching effects.

- [ ] **Step 1: failing tests** — `test_same_spell_effect_replaces_and_other_spells_coexist`; `test_combine_modifiers_sums_and_unions`; `test_concentration_break_removes_effects_of_that_spell_only`; `test_non_concentration_effect_expires_on_target_turn_end`; migrated-buff pins (`test_shield_of_faith_adds_two_to_ac_while_concentration_holds`, `test_longstrider_adds_ten_feet_to_the_movement_budget`, `test_haste_doubles_speed_and_adds_two_ac`, `test_buff_expires_after_duration_rounds`, `test_buff_clears_on_concentration_break`) pass on the new store.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** (focused then full suite)
- [ ] **Step 5: full suite + commit** — `feat(rules): active effect modifier layer`.

### Task 2: Choice plumbing + defensive buff spells (12)

**Files:** Modify `src/domain/rules/actions/base.py`, `src/domain/rules/spells.py`, `src/application/commands.py`, `src/application/game_service.py`, interfaces spell-cast DTO, `src/infrastructure/rules/loader.py`, `src/domain/character/character.py` (creature_type), persistence mapping if Character fields serialize, `data/rules/dnd5e-srd-5.2/spells.toml`, `data/rules/dnd5e-srd-5.2/statblocks.toml`; Test `tests/infrastructure/rules/test_ruleset_loader.py`, `tests/domain/test_spell_cast.py`, `tests/domain/test_effects.py`, `tests/domain/test_combat.py`, `tests/conformance/test_spell_conformance.py`.

**Spells:** mage_armor, blur, foresight, mind_blank, protection_from_poison, protection_from_energy, stoneskin, enhance_ability, freedom_of_movement, invisibility, greater_invisibility, protection_from_evil_and_good.

**Interfaces:** `SpellCastProposal.choice: str = ""`; `SpellData.choices: tuple[str, ...] = ()`; `CHOICE_KINDS` selects choice-dependent modifiers; `Character.creature_type: str = "humanoid"` additive (statblocks rows set `"humanoid"`); protection_from_evil_and_good checks the SRD creature-type list; invisibility removes INVISIBLE when its target makes an attack roll or casts a spell (greater_invisibility does not) and removes the condition when the effect is removed by concentration/duration. `_dispatch_effect` applies `buff` effects to the target (self/touch/range per row). Loader validates choices and new rows.

- [ ] **Step 1: failing tests** — `test_choice_required_and_closed_on_choice_spells`; `test_mage_armor_sets_base_ac_13_plus_dex_without_armor`; `test_blur_gives_attacks_against_disadvantage`; `test_foresight_grants_advantage_and_disadvantage_against`; `test_mind_blank_immune_to_psychic_and_charmed`; `test_protection_from_energy_resists_chosen_type`; `test_stoneskin_resists_physical_types`; `test_invisibility_ends_on_attack_and_on_concentration_break`; `test_protection_from_evil_blocks_fiend_attacks_and_charm`; loader tests.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS**
- [ ] **Step 5: full suite + commit** — `feat(rules): defensive buff spells on the effect layer`.

### Task 3: Roll-modifier spells (8)

**Files:** Modify `src/domain/rules/actions/spell_cast.py`, `src/domain/rules/actions/attack.py`, `src/domain/rules/actions/generic.py`, `src/domain/combat/engine.py`, `src/domain/rules/checks.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py`, `tests/domain/test_combat.py`, `tests/domain/test_effects.py`, `tests/infrastructure/rules/test_ruleset_loader.py`.

**Spells:** guidance, resistance, bane (save_buff, 3 targets), ray_of_enfeeblement (save_buff + end-of-turn CON repeat save), enlarge_reduce (choice), magic_weapon, warding_bond, beacon_of_hope.

**Interfaces:** Save/check/attack call sites consult `modifiers_for` per spec §3; `save_buff` verb threads multiple targets and stores `ActiveEffect(save_ability, save_dc)` for repeat saves; guidance/resistance bonus dice add to one check/save and remove the effect; bane subtracts 1d4 on attack rolls and saves; ray_of_enfeeblement `strength_attack_disadvantage`; enlarge_reduce ±`damage_dice_bonus` and STR check/save modes; magic_weapon `attack_bonus`/`damage_bonus` scaling by slot level per SRD 5.2; warding_bond AC/save bonus, resistance to all damage, same-amount transfer while within 60 ft, ends if caster drops to 0; beacon_of_hope range-checked WIS-save advantage, death-save advantage, maximized healing.

- [ ] **Step 1: failing tests** — `test_guidance_d4_applies_to_next_ability_check_once`; `test_resistance_d4_applies_to_next_saving_throw_once`; `test_bane_subtracts_d4_from_attacks_and_saves_up_to_three_targets`; `test_ray_of_enfeeblement_disadvantages_strength_attacks_and_repeat_save_ends_it`; `test_enlarge_reduce_changes_damage_by_d4_and_strength_modes`; `test_magic_weapon_bonus_applies_to_attack_and_damage`; `test_warding_bond_bonuses_and_damage_transfer`; `test_beacon_of_hope_advantage_and_maximized_healing`; loader/save_buff tests.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS**
- [ ] **Step 5: full suite + commit** — `feat(rules): roll-modifier buff spells`.

### Task 4: Attack/damage reaction buffs (4)

**Files:** Modify `src/domain/rules/actions/attack.py`, `src/domain/combat/damage.py`, `src/domain/combat/engine.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py`, `tests/domain/test_combat.py`, `tests/domain/test_effects.py`.

**Spells:** fire_shield (choice cold/fire), death_ward, mirror_image, sanctuary.

**Interfaces:** fire_shield retaliates 2d8 other type on melee hit within 5 ft and resists the chosen type; death_ward intercepts drop-to-0 in `apply_damage_and_drop` (HP 1, effect removed, `SpellEffectApplied(kind="death_ward_triggered")`); mirror_image redirects a hit on d6 >= 3 per remaining duplicate, decrements `value`, ends at 0; sanctuary forces a WIS save vs caster DC before an attack roll targeting the warded creature (failure → attack lost, action consumed, event recorded). Loader validates rows.

- [ ] **Step 1: failing tests** — `test_fire_shield_resists_chosen_type_and_retaliates_on_melee_hit`; `test_death_ward_drops_to_one_hp_once`; `test_mirror_image_redirects_hits_and_ends_at_zero`; `test_sanctuary_blocks_attacks_on_failed_save`; loader tests.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS**
- [ ] **Step 5: full suite + commit** — `feat(rules): reactive buff spells`.

### Task 5: Granted actions and movement (3)

**Files:** Modify `src/domain/rules/actions/base.py`, `src/domain/combat/engine.py`, `src/domain/rules/actions/generic.py`, `src/domain/rules/actions/move.py`, `src/domain/rules/actions/spell_cast.py`, `src/application/commands.py`, `src/application/game_service.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Create `src/domain/rules/actions/breath.py`; Test `tests/domain/test_spell_cast.py`, `tests/domain/test_effects.py`, `tests/domain/test_combat.py`, `tests/conformance/test_actions_conformance.py`, `tests/infrastructure/rules/test_ruleset_loader.py`.

**Spells:** jump, true_strike, dragons_breath.

**Interfaces:** jump effect: once per turn spend 10 ft movement for a move up to 30 ft (turn-scoped use flag reset at actor turn start); `weapon_attack` verb: one equipped-weapon attack using casting ability, radiant damage, cantrip scaling extra 1d6/2d6/3d6; `ActionType.BREATH_WEAPON` + `BreathWeaponProposal` + `BreathWeaponResolver` consuming the action and resolving a 15-ft cone Dex-save 2d6+scaling fire damage; `dragons_breath` effect stores scaling dice in `value`; action category/engine registration.

- [ ] **Step 1: failing tests** — `test_jump_spends_ten_feet_for_thirty_foot_move_once_per_turn`; `test_true_strike_attacks_with_casting_ability_and_scales_radiant`; `test_dragons_breath_cone_action_requires_effect_and_deals_damage`; loader tests.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS**
- [ ] **Step 5: full suite + commit** — `feat(rules): jump, true strike and dragon's breath`.

### Task 6: Coverage report, register, conformance

**Files:** Modify `src/infrastructure/rules/coverage_report.py`, `tests/docs/test_rules_coverage.py`, `tests/conformance/test_spell_conformance.py`; Regenerate `docs/rules-coverage.md`.

- [ ] **Step 1: update the report** — active/deferred counts and every touched reason bucket shrink in lockstep (27 spells active; verify from the generated report); action list includes `breath_weapon` (20 actions); add the spec §5 deviations (invisibility/greater caveats, enlarge_reduce size, dragons_breath cone-only, protection_from_evil condition check, contest checks, weapon-only damage riders, etc.); extend conformance with one seeded case per new verb/field.
- [ ] **Step 2: regenerate** `docs/rules-coverage.md`; freshness gate byte-for-byte.
- [ ] **Step 3: full suite + commit** — `docs(rules): record the effect modifier layer in the coverage report`.

## Self-Review Checklist

- Spec §2-§3 → Task 1; §4 + choice → Task 2; §5 rows → Tasks 2-5; §6 → Tasks 2-5 data/loader + Task 6 report. ✔
- Review Focus 1-6 have owning tests. ✔
- No new dependencies; closed vocabularies validated. ✔
