# Mobility and Teleport Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Activate the 11 deferred SRD 5.2 mobility and teleport spells (`fly`, `levitate`, `spider_climb`, `misty_step`, `dimension_door`, `blink`, `reverse_gravity`, `telekinesis`, `floating_disk`, `knock`, `rope_trick`) on the row-33 effect layer and a deterministic 2D mobility/teleport primitive.

**Architecture:** Seven tasks in dependency order: (1) movement modes and a single speed consult (`fly`, `levitate`, `spider_climb`); (2) the `teleport` verb with a destination square (`misty_step`, `dimension_door`); (3) `blink` and the `Combat.vanished` Ethereal flag; (4) `reverse_gravity` via a new `aoe_save_buff` verb; (5) `telekinesis` STR-save push + RESTRAINED effect; (6) utility outcomes (`floating_disk`, `knock`, `rope_trick`); (7) coverage report/register/conformance lockstep. No vertical axis, object entities, or new dependencies are invented; deviations are registered.

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-31-mobility-and-teleport-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies; no LLM in rules; SRD 5.2 CC-BY-4.0 content only.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- **Keep every response SHORT (one line between tool calls)** — commit incrementally.
- Run `pytest -q` at the start of each task; the full suite must be green before each task's final commit. Conformance and the coverage-report freshness gate stay green. Rows 33-35 are complete at execution time: use their shipped `Combat.effects`, `ActiveEffect`, `EffectModifiers`, `EFFECT_KINDS`, `save_buff`, `remove_effect_conditions`; do not re-implement them.
- Do not touch the PART II GATE / FROZEN blocks, the Implementation Plan doc, or anything outside the files a task names.

## Review Focus

1. **One speed consult and closed movement modes** — `effective_speed_ft`/`movement_modes` in `mobility.py` drive turn-start budgets, Dash and MoveResolver; fly speed uses `ActiveEffect.value` with +20/slot; levitate/reverse gravity set `speed_zero`. Tests: Task 1, `test_fly_grants_sixty_foot_fly_speed_and_upcasts_plus_twenty`, `test_levitate_failed_con_save_suspends_target_and_stops_movement`.
2. **Teleport validates its destination before the slot and bypasses OAs** — destination required, in bounds, non-wall, unoccupied, within range, seen when sight-required; positions update directly with `Teleported` and no OA triggers. Tests: Task 2, `test_misty_step_teleports_thirty_feet_without_opportunity_attacks`, `test_dimension_door_carries_one_willing_ally_to_a_landing_square`.
3. **Blink rolls at end of turn and the vanished state is untargetable** — seeded d6, 4-6 vanishes, returns within 10 ft at start of next turn or expiry; attack/spell/OA gates consult `Combat.vanished`. Tests: Task 3, `test_blink_rolls_d6_at_turn_end_and_vanishes_on_four_to_six`, `test_vanished_character_cannot_be_targeted_and_returns_within_ten_feet`.
4. **Reverse gravity is a concentration AoE save that suspends failures** — cylinder(50) within 100 ft, DEX save, failure gets `reverse_gravity` speed zero, break restores movement. Test: Task 4, `test_reverse_gravity_grounds_failed_dex_savers_in_the_cylinder`.
5. **Telekinesis uses the shared save path, pushes 30 ft and holds RESTRAINED** — STR save, collision-clipped push, effect kind stripped with its condition on break only for its source. Test: Task 5, `test_telekinesis_moves_and_restrains_failed_strength_saver`.
6. **Utility outcomes create no invented object state** — `floating_disk`, `knock`, `rope_trick` cast without a target/board and record `SpellEffectApplied(kind="utility")`. Test: Task 6, `test_utility_mobility_spells_record_utility_without_targets`.
7. **The register stays in lockstep** — 11 rows active, bucket shrinks by 11, deviations listed, report regenerates byte-for-byte. Test: Task 7, freshness + `test_mobility_spell_rows_match_srd`.

---

## File Structure

```text
src/domain/rules/mobility.py                 # MOVEMENT_MODES, effective_speed_ft, movement_modes,
                                             # teleport_destination_error, carried_landing_square,
                                             # blink_return_square, TELEKINESIS_MOVE_FT (T1-T3)
src/domain/rules/effects.py                  # EffectModifiers fields, EFFECT_KINDS, RESTRAINED_KINDS (T1, T4, T5)
src/domain/combat/state.py                   # Combat.vanished (T3)
src/domain/combat/engine.py                  # effective_speed_ft, blink roll/return hooks (T1, T3)
src/domain/combat/concentration.py           # RESTRAINED_KINDS stripping (T5)
src/domain/rules/spells.py                   # SPELL_EFFECTS + SpellData teleport/buff fields (T1-T5)
src/domain/rules/actions/base.py             # SpellCastProposal.destination (T2)
src/domain/rules/actions/move.py             # modes gate + vanished OA skip (T1, T3)
src/domain/rules/actions/generic.py          # Dash uses effective_speed_ft (T1)
src/domain/rules/actions/attack.py           # vanished attacker/target guard (T3)
src/domain/rules/actions/spell_cast.py       # buff scaling, teleport, blink guards, aoe_save_buff,
                                             # telekinesis, utility bypass (T1-T6)
src/domain/events/events.py                  # Teleported, BlinkRolled, BlinkReturned (T2, T3)
src/application/commands.py / game_service.py # destination threading (T2)
src/interfaces/api/app.py                    # ActionRequest.destination (T2)
src/infrastructure/rules/loader.py           # new verbs/fields validation (T1-T5)
data/rules/dnd5e-srd-5.2/spells.toml         # 11 rows activated (T1-T6)
src/infrastructure/rules/coverage_report.py  # deviations, counts (T7)
tests/docs/test_rules_coverage.py            # buckets + deviations tuple (T7)
docs/rules-coverage.md                       # regenerated (T7)
tests/domain/test_mobility.py                # new (T1, T2, T3, T5)
tests/domain/test_effects.py / test_spell_cast.py / test_combat.py / test_events.py
tests/domain/test_concentration.py
tests/infrastructure/rules/test_ruleset_loader.py
tests/application/test_game_service.py
tests/conformance/test_spell_conformance.py
```

### Task 1: Movement modes and speed consult — `fly`, `levitate`, `spider_climb`

**Files:** Create `src/domain/rules/mobility.py`; Modify `src/domain/rules/effects.py`, `src/domain/rules/spells.py`, `src/domain/rules/actions/spell_cast.py`, `src/domain/combat/engine.py`, `src/domain/rules/actions/generic.py`, `src/domain/rules/actions/move.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_mobility.py` (new), `tests/domain/test_effects.py`, `tests/domain/test_spell_cast.py`, `tests/domain/test_combat.py`, `tests/infrastructure/rules/test_ruleset_loader.py`.

**Interfaces:** Spec §2.1, §3, §5. `EffectModifiers.movement_modes: frozenset[str]`, `EffectModifiers.speed_zero: bool` (combine unions/ORs). `EFFECT_KINDS` adds `fly`, `spider_climb`, `levitate`; `levitate` has `movement_modes={"levitate"}`, `speed_zero=True`. `mobility.MOVEMENT_MODES`; `mobility.movement_modes(combat, character_id) -> frozenset[str]`; `mobility.effective_speed_ft(combat, character) -> int` (0 on condition `speed_zero` or modifier `speed_zero`; walk doubled by haste + `speed_bonus`; fly = max `ActiveEffect.value` of kind `fly`, doubled by haste + bonus, max(walk, fly)). `SpellData.buff_value_per_slot: int = 0` (`>= 0`); `_apply_buff` computes `value = buff_value + buff_value_per_slot * (slot_level - spell.level)`. Loader: `buff_value_per_slot` non-negative int, valid only on buff/save_buff/aoe_save_buff rows. Engine `advance_turn` and `DashResolver._apply` use `effective_speed_ft`; `MoveResolver.validate` rejects an empty `movement_modes` set (`action_unavailable`, "has no movement mode"). Data rows: `fly` (level 3, action, range 5, conc, 100, buff kind `fly`, value 60, per-slot 20), `spider_climb` (2, action, 5, conc, 600, kind `spider_climb`), `levitate` (2, action, 60, conc, 100, `save_buff`, `save_ability="con"`, `save_success="none"`, kind `levitate`, `targets_count=1`).

- [x] **Step 1: failing tests** — `test_movement_modes_union_and_speed_zero`; `test_fly_grants_sixty_foot_fly_speed_and_upcasts_plus_twenty` (turn budget 60, 80 in a 4th-level slot; valid target is a living ally); `test_levitate_failed_con_save_suspends_target_and_stops_movement` (seeded CON save; effect stored concentration; MoveResolver rejects with 0 budget; concentration break clears it); `test_spider_climb_grants_climb_mode_and_concentration_break_ends_it` (climb mode present, walking budget unchanged, effect cleared on break); loader tests `test_buff_value_per_slot_validated_on_buff_rows_only`.
- [x] **Step 2: FAIL** → **Step 3: implement** (module, fields, kinds, scaling, speed consult sites, loader, 3 rows) → **Step 4: PASS** (focused then full suite)
- [x] **Step 5: full suite + commit** — `feat(rules): movement modes and fly, levitate, spider climb`.

### Task 2: Teleport primitive — `misty_step`, `dimension_door`

**Files:** Modify `src/domain/rules/mobility.py`, `src/domain/rules/spells.py`, `src/domain/rules/actions/base.py`, `src/domain/rules/actions/spell_cast.py`, `src/domain/events/events.py`, `src/application/commands.py`, `src/application/game_service.py`, `src/interfaces/api/app.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_mobility.py`, `tests/domain/test_spell_cast.py`, `tests/domain/test_events.py`, `tests/application/test_game_service.py`, `tests/infrastructure/rules/test_ruleset_loader.py`.

**Interfaces:** Spec §2.2, §3-§5. `SPELL_EFFECTS` adds `teleport`; `SpellData` adds `teleport_range_ft: int = 0`, `teleport_carries_ally: bool = False`, `teleport_requires_sight: bool = True` (`teleport_range_ft >= 0`). `SpellCastProposal.destination: Square | None = None`; `SubmitActionCommand.destination: tuple[int, int] | None = None`; `ActionRequest.destination`; `GameService._proposal_from` parses `Square(*destination)`. Events: `Teleported(character_id, spell_id, from_square, to_square)` (past tense; one per mover, caster first). `mobility.teleport_destination_error(combat, actor_id, destination, *, max_range_ft, requires_sight, diagonal_rule="5_10_5") -> tuple[str, str] | None`; `mobility.carried_landing_square(combat, destination, *, moving, diagonal_rule="5_10_5") -> Square | None`. `_teleport_geometry_check` order per spec §2.2 (board + actor position, destination present, in bounds, non-wall, unoccupied, not current square, range, sight, optional carried ally within 5 ft same side alive with a landing square). `_teleport(game, combat, collector, actor, spell, proposal)` sets `combat.positions` directly, records `Teleported` per mover, triggers no opportunity attacks and spends no movement. `_dispatch_effect` routes `teleport`; `_TARGETED_EFFECTS` does NOT gain `teleport`; `_targets` returns the named ally or `()`. Loader validates `teleport` rows and rejects teleport fields on other effects (spec §3). Data rows: `misty_step` (2, `bonus_action`, range 0, `teleport_range_ft=30`, sight true, carries false), `dimension_door` (4, action, range 500, `teleport_range_ft=500`, sight false, carries true).

- [x] **Step 1: failing tests** — `test_misty_step_teleports_thirty_feet_without_opportunity_attacks` (bonus action spent, action kept, caster at destination, `Teleported` recorded, `pending_reactions` empty next to an enemy, movement budget untouched); `test_misty_step_rejects_wall_occupied_out_of_range_and_unseen_destinations` (slot not spent; destination required); `test_dimension_door_carries_one_willing_ally_to_a_landing_square` (ally within 5 ft moves to first unoccupied square within 5 ft of destination; ally beyond 5 ft or enemy rejected); `test_teleport_destination_threaded_from_command_and_api`; loader tests `test_teleport_fields_validated_and_rejected_elsewhere`.
- [x] **Step 2: FAIL** → **Step 3: implement** (helpers, fields, destination threading, geometry, dispatch, events, loader, 2 rows) → **Step 4: PASS**
- [x] **Step 5: full suite + commit** — `feat(rules): teleport primitive with misty step and dimension door`.

### Task 3: Blink and the Ethereal state

**Files:** Modify `src/domain/combat/state.py`, `src/domain/combat/engine.py`, `src/domain/events/events.py`, `src/domain/rules/mobility.py`, `src/domain/rules/effects.py`, `src/domain/rules/actions/attack.py`, `src/domain/rules/actions/move.py`, `src/domain/rules/actions/spell_cast.py`, `src/infrastructure/rules/loader.py` (only if `blink` needs acceptance; `EFFECT_KINDS` + buff checks cover it), `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_mobility.py`, `tests/domain/test_combat.py`, `tests/domain/test_spell_cast.py`, `tests/domain/test_effects.py`, `tests/domain/test_events.py`, `tests/infrastructure/rules/test_ruleset_loader.py`.

**Interfaces:** Spec §2.4, §3, §5. `Combat.vanished: dict[CharacterId, Square]` (vanished id -> origin square). `EFFECT_KINDS["blink"] = EffectModifiers()`. Events: `BlinkRolled(character_id, roll: int, vanished: bool)`, `BlinkReturned(character_id, to_square: Square)`. `mobility.blink_return_square(combat, origin, *, diagonal_rule="5_10_5") -> Square | None` (origin if free, else nearest open square within 10 ft by `(distance_ft, Square sort order)`, else nearest anywhere, else None). `CombatEngine._roll_blink(game, combat, collector, actor_id)`: called in `_roll_recovery_saves` after the condition loop and before `tick_duration_effects`; when the actor has a `blink` effect and is not vanished, rolls seeded 1d6, records `BlinkRolled`; on 4-6 stores `combat.vanished[actor_id]` only if positioned (otherwise records `vanished=False`). After `tick_duration_effects`, an expired `blink` effect while vanished calls `_return_from_blink`. `advance_turn` calls `_return_from_blink` for a vanished candidate right after seating `turn_index` and before `clear_turn_effects`/`TurnStarted`. `_return_from_blink(game, combat, collector, character_id)` moves to `blink_return_square`, deletes the vanished entry, records `BlinkReturned`; if None stays vanished. Untargetability guards: `AttackResolver.validate` rejects vanished attacker or target (`invalid_target`); `SpellCastResolver.validate` rejects a vanished actor casting a targeted effect or AoE (`invalid_action`, "you are on the Ethereal Plane"), `_identity_check`/`_bless_target_check`/`_heal_target_check` reject vanished targets, `_aoe_affected` excludes vanished ids; `MoveResolver._trigger_opportunity_attacks` skips vanished mover and vanished enemies. Data row: `blink` (level 3, action, range 0, concentration false, duration 10, `buff`, `buff_kind="blink"`).

- [x] **Step 1: failing tests** — `test_blink_rolls_d6_at_turn_end_and_vanishes_on_four_to_six` (seeded: 1-3 records `vanished=False`; 4-6 stores `combat.vanished` and `BlinkRolled`); `test_vanished_character_cannot_be_targeted_and_returns_within_ten_feet` (attack/spell target rejected; at start of next turn returns to origin or first free within 10 ft and records `BlinkReturned`); `test_blink_expiry_returns_vanished_character` (rounds_remaining reaches 0 on the tenth turn end; effect expired and return recorded); `test_vanished_mover_does_not_trigger_opportunity_attacks`; loader test `test_blink_row_loads_as_self_buff`.
- [x] **Step 2: FAIL** → **Step 3: implement** (state, event, helper, engine hooks, guards, row) → **Step 4: PASS**
- [x] **Step 5: full suite + commit** — `feat(rules): blink ethereal vanish and return`.

### Task 4: Reverse gravity (`aoe_save_buff`)

**Files:** Modify `src/domain/rules/spells.py`, `src/domain/rules/effects.py`, `src/domain/rules/actions/spell_cast.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py`, `tests/domain/test_effects.py`, `tests/infrastructure/rules/test_ruleset_loader.py`.

**Interfaces:** Spec §2.5, §3-§5. `SPELL_EFFECTS` adds `aoe_save_buff`; `EFFECT_KINDS["reverse_gravity"] = EffectModifiers(speed_zero=True)`. `resolve` routes `aoe_save_buff` through the `aoe_save_damage` squares/targets branch; `_dispatch_effect` calls `_aoe_save_buff(game, combat, collector, actor, spell, proposal, squares)`: for each id in `_aoe_affected`, `_target_save` (DEX); on failure add `ActiveEffect(spell_id, caster_id=actor.id, target_id=target.id, kind=spell.buff_kind, modifiers=effect_modifiers_for(spell.buff_kind), concentration=True)` and record `SpellEffectApplied(kind="buff")`. `resolve` starts concentration normally (`targets_for_concentration=()`). Loader: `aoe_save_buff` in `_SAVE_EFFECTS`; requires non-empty `aoe`, `concentration=true`, `duration_rounds >= 1`, valid `save_ability`, `save_success` in `SAVE_SUCCESSES`, valid `buff_kind`; rejects damage dice/type/bonus and `buff_kind` on other non-buff effects per spec §3. Data row: `reverse_gravity` (level 7, action, range 100, `aoe="cylinder(50)"`, concentration true, duration 10, `save_ability="dex"`, `save_success="none"`, `buff_kind="reverse_gravity"`).

- [x] **Step 1: failing tests** — `test_reverse_gravity_grounds_failed_dex_savers_in_the_cylinder` (seeded saves; failed saver carries `reverse_gravity` speed zero and fails MoveResolver; successful saver moves normally; caster excluded); `test_reverse_gravity_concentration_break_restores_movement` (break removes the effect on every affected target); loader tests `test_aoe_save_buff_requires_cylinder_conc_and_save_fields`, `test_aoe_save_buff_rejected_on_other_effects`.
- [x] **Step 2: FAIL** → **Step 3: implement** (verb, kind, resolver branch, row, loader) → **Step 4: PASS**
- [x] **Step 5: full suite + commit** — `feat(rules): reverse gravity aoe save buff`.

### Task 5: Telekinesis

**Files:** Modify `src/domain/rules/spells.py`, `src/domain/rules/effects.py`, `src/domain/rules/actions/spell_cast.py`, `src/domain/rules/mobility.py`, `src/domain/combat/concentration.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py`, `tests/domain/test_effects.py`, `tests/domain/test_concentration.py`, `tests/infrastructure/rules/test_ruleset_loader.py`.

**Interfaces:** Spec §2.6, §3-§5. `SPELL_EFFECTS` adds `telekinesis`; `EFFECT_KINDS["telekinesis"] = EffectModifiers()`; `RESTRAINED_KINDS = frozenset({"telekinesis"})`; `mobility.TELEKINESIS_MOVE_FT = 30`. `_TARGETED_EFFECTS` adds `telekinesis`; `_dispatch_effect` calls `_telekinesis(game, combat, collector, actor, target, spell)`: `_target_save` (STR) then on failure `_push(game, combat, collector, target.id, actor_square, self._diagonal_rule, max_feet=TELEKINESIS_MOVE_FT)`, `add_effect(ActiveEffect(spell_id, caster_id=actor.id, target_id=target.id, kind="telekinesis", modifiers=effect_modifiers_for("telekinesis"), concentration=True))`, `apply_condition(..., ActiveCondition(type=ConditionType.RESTRAINED, source_id=actor.id))`, record `SpellEffectApplied(kind="telekinesis")`; success does nothing (slot already spent by `resolve`). `_push` gains `max_feet: int = 10` iterating `1..max_feet // 5` (default unchanged). `concentration.remove_effect_conditions` strips RESTRAINED for `RESTRAINED_KINDS` only when the condition's `source_id == effect.caster_id`, recording `ConditionRemoved(reason="removed")`. Loader: `telekinesis` in `_SAVE_EFFECTS`; requires `range_ft >= 1`, empty `aoe`, `concentration=true`, `duration_rounds >= 1`, `save_ability="str"`, `save_success="none"`, `targets_count=1`. Data row: `telekinesis` (level 5, action, range 60, concentration true, duration 100, `save_ability="str"`, `save_success="none"`).

- [x] **Step 1: failing tests** — `test_telekinesis_moves_and_restrains_failed_strength_saver` (seeded failure: target pushed along the ray, RESTRAINED applied with caster source, `SpellEffectApplied(kind="telekinesis")`, moved event; success: no push/condition/effect); `test_telekinesis_push_stops_at_walls_and_occupants` (collision-clipped 30 ft ray); `test_telekinesis_restrained_stripped_only_for_its_caster_on_break` (another RESTRAINED source survives concentration break); loader tests `test_telekinesis_requires_str_save_conc_and_range`.
- [x] **Step 2: FAIL** → **Step 3: implement** (verb, kind, push extension, resolver, stripping, loader, row) → **Step 4: PASS**
- [x] **Step 5: full suite + commit** — `feat(rules): telekinesis strength save push and restrain`.

### Task 6: Utility mobility outcomes — `floating_disk`, `knock`, `rope_trick`

**Files:** Modify `src/domain/rules/actions/spell_cast.py`, `src/infrastructure/rules/loader.py` (only if utility validation needs a rejection test; no new style field), `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py`, `tests/infrastructure/rules/test_ruleset_loader.py`, `tests/domain/test_spells.py`.

**Interfaces:** Spec §2.7, §5. Existing `utility` verb and `_utility` unchanged (records `SpellEffectApplied(kind="utility")` on the caster). `_single_target_geometry_check` gains an early return for `spell.effect == "utility" and proposal.target_id is None` before the range/target block (no target, LOS or board required). Data rows (all wizard, action, `scaling="none"`, empty save/condition, `ritual=false` except floating_disk): `floating_disk` (level 1, range 30, duration 600, `ritual=true`), `knock` (level 2, range 60, duration 0), `rope_trick` (level 2, range 5, duration 600).

- [ ] **Step 1: failing tests** — `test_utility_mobility_spells_record_utility_without_targets` (each casts on a board with no target_id, spends its slot, records `SpellEffectApplied(kind="utility")`; floating_disk casts as ritual data-only in combat); `test_utility_range_row_casts_without_board`; loader test `test_utility_mobility_rows_match_srd` (levels, ranges, durations, ritual flag); existing utility rows with explicit targets keep working (`test_existing_utility_targeted_cast_unchanged`).
- [ ] **Step 2: FAIL** → **Step 3: implement** (geometry early return, 3 rows) → **Step 4: PASS**
- [ ] **Step 5: full suite + commit** — `feat(rules): floating disk, knock and rope trick utility outcomes`.

### Task 7: Coverage report, register, conformance

**Files:** Modify `src/infrastructure/rules/coverage_report.py`, `tests/docs/test_rules_coverage.py`, `tests/conformance/test_spell_conformance.py`; Regenerate `docs/rules-coverage.md`.

- [ ] **Step 1: update the report** — regenerate the active/deferred counts and every deferred-reason bucket from the loaded registry (all 11 rows carried `"effect is not in implemented vocabulary"`, so that bucket shrinks by 11 from its pre-row value; adjust to whatever the regenerated report shows; the working estimate 80/205 is superseded by the arithmetic in spec §7 — 111 active / 174 deferred if rows 33-35 shipped as designed). Update `tests/docs/test_rules_coverage.py` `DEFERRED_BUCKETS` sum, `DEVIATIONS` substrings, and the conformance split assertion in lockstep. Add every spec §6 deviation bullet to `_DEVIATIONS`. Action list stays 19.
- [ ] **Step 2: conformance** — extend `tests/conformance/test_spell_conformance.py` with `test_mobility_spell_rows_match_srd` (all 11 rows: level, casting_time, range, aoe, concentration, duration, effect fields, `status="active"`, wizard class), `test_fly_grants_a_60_foot_fly_speed` (seeded), `test_misty_step_teleports_without_opportunity_attack`, `test_blink_vanishes_and_returns` (seeded d6), `test_reverse_gravity_grounds_failed_savers` (seeded), `test_telekinesis_push_and_restrain` (seeded), `test_utility_mobility_rows_record_utility`.
- [ ] **Step 3: regenerate** `docs/rules-coverage.md` via the report builder; freshness gate passes byte-for-byte.
- [ ] **Step 4: full suite + commit** — `docs(rules): record mobility and teleport spells in the coverage report`.

## Self-Review Checklist

- Spec §2.1 → Task 1; §2.2 → Task 2; §2.4 → Task 3; §2.5 → Task 4; §2.6 → Task 5; §2.7 → Task 6; §3 interfaces → Tasks 1-6; §5 rows → Tasks 1-6; §6 deviations + §7 counts/conformance → Task 7. ✔
- Review Focus 1-7 each name an owning test. ✔
- Closed vocabularies (`SPELL_EFFECTS`, `EFFECT_KINDS`, `MOVEMENT_MODES`, `RESTRAINED_KINDS`, teleport fields) loader-validated; no new dependency; domain-pure; seeded dice only; past-tense events (`Teleported`, `BlinkRolled`, `BlinkReturned`); no LLM in rules. ✔
- No vertical axis, difficult terrain, lock/object entity, plane simulation, or upcast extra target invented; each simplification has a deviation bullet. ✔
- No step writes a body the signature + tests determine. ✔
