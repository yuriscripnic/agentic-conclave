# Spell Vocabulary Growth Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Activate 12 deferred SRD spells in three machinery buckets — multi-target casts (5), duration-tracked numeric buffs (4), cylinder AoE (3) — and shrink the not-in-vocabulary coverage counts accordingly.

**Architecture:** Three independent machinery extensions in the rules engine (domain + spells data + loader), ordered by spells-unlocked per machinery: multi-target proposals first, then the buff store, then the cylinder template. No new effect verbs (the buckets extend fields and templates, not `SPELL_EFFECTS`); no agent-facing surface changes beyond the additive `target_ids` command field. Assumes the parallel deviation-closures plan's condition riders on `aoe_save_damage`/`spell_attack_damage` already exist (Task 4 consumes the aoe rider).

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-19-spell-vocabulary-growth-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies; SRD 5.2 CC-BY-4.0 content only.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- **Keep every response SHORT (one line between tool calls)** — a prior agent died twice on the 32000 output-token cap. Commit incrementally.
- Full suite (`pytest -q`) green before each task's final commit (currently 1390 passed, 3 deselected, 1 warning). The conformance suite and the coverage-report freshness gate stay green.
- Do not touch the PART II GATE / FROZEN blocks, the Implementation Plan doc, or anything outside the files a task names.

## Review Focus

1. **Multi-target validation is all-or-nothing before the slot is spent** — one out-of-range target rejects the whole cast; nothing mutates. Test: Task 1, `test_multi_target_cast_rejects_when_any_target_is_invalid`.
2. **Multi rolls consume the dice stream in proposal order** — scorching ray's three attacks roll in `target_ids` order, pinned seed-for-seed. Test: Task 1, `test_scorching_ray_rolls_in_target_order`.
3. **A buff expires by duration and by concentration break, never silently persists** — longstrider ticks off; shield_of_faith's bonus vanishes when the caster breaks concentration. Tests: Task 2, `test_buff_expires_after_duration_rounds`, `test_buff_clears_on_concentration_break`.
4. **Buff consult sites are the single lookup** — AC and movement both read `spell_buff_bonus`/`spell_buff_speed_double`; no site re-derives. Test: Task 2, the AC/speed unit pins.
5. **The cylinder honors line of effect** — creatures behind walls in the radius are unaffected. Test: Task 3, `test_cylinder_excludes_squares_without_line_of_effect`.
6. **The register is the single source of truth** — the twelve activations leave the report and register in lockstep; the report regenerates byte-for-byte. Test: Task 5, `test_report_lists_documented_deviations` + freshness.

---

## File Structure

```text
src/domain/rules/actions/base.py               # SpellCastProposal.target_ids (T1)
src/domain/rules/spells.py                     # targets_count/buff fields, buff lookups (T1, T2)
src/domain/rules/actions/spell_cast.py         # multi-target dispatch, buff application (T1, T2)
src/domain/combat/state.py                     # Combat.buffs + ActiveBuff (T2)
src/domain/combat/engine.py                    # buff duration tick + clear (T2)
src/domain/rules/defense.py                    # effective_ac buff_bonus param (T2)
src/domain/rules/actions/generic.py            # movement budget buff (T2)
src/domain/space/templates.py                  # cylinder template (T3)
src/infrastructure/rules/loader.py             # targets_count/buff_kind/cylinder validation (T1-T3)
src/application/game_service.py                # target_ids threading (T1)
data/rules/dnd5e-srd-5.2/spells.toml           # 12 rows activated (T1-T4)
src/infrastructure/rules/coverage_report.py    # register shrink (T5)
tests/docs/test_rules_coverage.py              # register tuple (T5)
docs/rules-coverage.md                         # regenerated (T5)
tests/domain/test_spell_cast.py / test_spells.py / test_combat.py / test_templates.py
tests/infrastructure/rules/test_ruleset_loader.py
tests/conformance/test_spell_conformance.py
```

### Task 1: Multi-target casts (mass_healing_word, prayer_of_healing, mass_cure_wounds, scorching_ray, chain_lightning)

**Files:** Modify `src/domain/rules/actions/base.py`, `src/domain/rules/spells.py`, `src/domain/rules/actions/spell_cast.py`, `src/infrastructure/rules/loader.py`, `src/application/game_service.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py` (extend), `tests/infrastructure/rules/test_ruleset_loader.py` (extend), `tests/conformance/test_spell_conformance.py` (extend).

**Interfaces:** `SpellCastProposal.target_ids: tuple[CharacterId, ...] = ()`; `SpellData.targets_count: int = 1`; loader: `targets_count > 1` only on `heal`/`spell_attack_damage`/`save_damage` rows with empty `aoe` (RulesetError otherwise). Validation: `len(target_ids) == targets_count`, each target identity/range/LOS-checked independently before the slot is spent; resolution applies the effect per target in proposal order. `SubmitActionCommand` gains an additive optional `target_ids: tuple[tuple[int, int] | CharacterId, ...] = ()` threaded into the proposal. Data rows: `mass_healing_word` (heal, 3 targets, 1d4+mod), `prayer_of_healing` (heal, 6, 2d8+mod), `mass_cure_wounds` (heal, 6, 5d8+mod), `scorching_ray` (spell_attack_damage, 3 targets, 3d6 fire), `chain_lightning` (save_damage, 4 targets, 10d8 lightning, dex half).

- [x] **Step 1: failing tests** — `test_multi_target_heal_restores_each_named_ally`; `test_multi_target_count_must_match_targets_count` (2 named for a 3-target row → `invalid_action`); `test_multi_target_cast_rejects_when_any_target_is_invalid` (one out-of-range ally → whole cast rejected, slot untouched); `test_scorching_ray_rolls_in_target_order` (pinned seed: three `AttackResolved` events in proposal order); `test_chain_lightning_saves_each_target_independently`; loader test `test_targets_count_rejected_on_unsupported_effects`.
- [x] **Step 2: FAIL** → **Step 3: implement** (field + per-target loops in `_heal`/`_spell_attack_damage`/`_save_damage` dispatch; loader validation; service threading; data rows) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): multi-target spell casts activate five SRD spells`.

### Task 2: Duration-tracked numeric buffs (longstrider, expeditious_retreat, shield_of_faith, haste)

**Files:** Modify `src/domain/rules/spells.py`, `src/domain/combat/state.py`, `src/domain/combat/engine.py`, `src/domain/rules/defense.py`, `src/domain/rules/actions/generic.py`, `src/domain/rules/actions/spell_cast.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py` (extend), `tests/domain/test_combat.py` (extend), `tests/domain/test_defense.py` (extend), `tests/infrastructure/rules/test_ruleset_loader.py` (extend), `tests/conformance/test_spell_conformance.py` (extend).

**Interfaces:** `ActiveBuff(spell_id, caster_id, kind, value, rounds_remaining)` on `Combat.buffs: dict[CharacterId, ActiveBuff]` (one per character; a second buff replaces the first); `spell_buff_bonus(combat, character_id, kind) -> int` and `spell_buff_speed_double(combat, character_id) -> bool` in `domain/rules/spells.py`; non-concentration buffs tick at the end-of-turn duration site (engine's condition tick block); concentration buffs clear on every break path; `effective_ac(character, *, buff_bonus: int = 0)`; movement-budget sites add the flat bonus / double the base (speed-zero interplay preserved). `_buff` writes the store + `SpellEffectApplied(kind="buff")`. Data rows: `longstrider` (buff, speed +10, duration 480 rounds), `expeditious_retreat` (buff, speed +30, concentration, bonus action, duration 600), `shield_of_faith` (buff, ac +2, concentration, duration 600), `haste` (concentration, duration 600). Haste carries two riders on one row, so its closed kind is `haste` (a fourth kind): `spell_buff_bonus(combat, id, "haste")` returns 2 (AC) and `spell_buff_speed_double` recognizes it. Loader: `buff_kind` in `{"ac", "speed", "haste"}`, `buff_value` ≥ 0 (0 for `haste`), duration or concentration required.

- [x] **Step 1: failing tests** — `test_shield_of_faith_adds_two_to_ac_while_concentration_holds`; `test_longstrider_adds_ten_feet_to_the_movement_budget`; `test_haste_doubles_speed_and_adds_two_ac`; `test_buff_expires_after_duration_rounds`; `test_buff_clears_on_concentration_break`; `test_second_buff_replaces_the_first`; loader test `test_buff_rows_carry_a_closed_buff_kind`.
- [x] **Step 2: FAIL** → **Step 3: implement** (store + lookups + tick/clear + consult sites + loader + data rows) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): duration-tracked numeric buffs activate four SRD spells`.

### Task 3: Cylinder AoE template (flame_strike, ice_storm, stinking_cloud)

**Files:** Modify `src/domain/space/templates.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_templates.py` (extend), `tests/infrastructure/rules/test_ruleset_loader.py` (extend), `tests/conformance/test_spell_conformance.py` (extend).

**Interfaces:** `cylinder(radius_ft)` joins the template spec pattern and `_ARGUMENT_COUNTS` (1 argument): squares within `radius_ft` of the origin (5e diagonal rule) in line of effect — sphere's disc semantics, no vertical extension. `_aoe_save_damage` dispatches unchanged (stinking_cloud rides the deviation-closures aoe condition rider: `condition = "poisoned"`, `save_ability = "con"`, `duration_rounds = 10`). Data rows: `flame_strike` (cylinder(10), dex, half, fire 4d6), `ice_storm` (cylinder(20), dex, half, bludgeoning 2d8+2d6 — modeled as a single row with the primary damage type and a documented split-damage simplification), `stinking_cloud` (cylinder(20), con, none-success, poisoned).

- [x] **Step 1: failing tests** — `test_cylinder_template_matches_sphere_disc_squares` (same radius → same square set); `test_cylinder_excludes_squares_without_line_of_effect`; `test_flame_strike_saves_and_damages_the_cylinder`; `test_stinking_cloud_poisons_failed_saves_in_the_cylinder`; loader test `test_cylinder_template_parses_one_argument`.
- [x] **Step 2: FAIL** → **Step 3: implement** (template + loader + data rows) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): cylinder AoE template activates three SRD spells`.

### Task 4: Deferred reasons refreshed on the remaining rows

**Files:** `data/rules/dnd5e-srd-5.2/spells.toml` (reason text only).

- [x] **Step 1: update `deferred_reason`** on rows whose reason changed shape (e.g. spells now blocked only by sustained-effect machinery say so explicitly; cylinder rows that stay deferred name vision-blocking or sustained as the blocker) →
- [x] **Step 2: full suite + commit** — `chore(rules): refresh deferred reasons after the vocabulary growth`.

### Task 5: Coverage report + register (last; mechanical)

**Files:** Modify `src/infrastructure/rules/coverage_report.py`, `tests/docs/test_rules_coverage.py`; Regenerate `docs/rules-coverage.md`.

- [x] **Step 1: shrink the not-in-vocabulary counts in lockstep** — multi-target 59 → 54, effect-not-in-vocabulary 84 → 80, cylinder 15 → 12 (exact numbers asserted by the test, adjusted to whatever the regenerated report shows); add the new deviation notes (haste's extra-Attack rider unimplemented, chain_lightning's jump geometry unmodeled, cylinder height unrepresented, ice_storm split damage simplified, haste's detrimental end deferred) to the documented-deviations register.
- [x] **Step 2: regenerate** `docs/rules-coverage.md` via the report builder; freshness gate byte-for-byte.
- [x] **Step 3: full suite + commit** — `docs(rules): record the spell vocabulary growth in the coverage report`.

## Self-Review Checklist

- Spec §2 → Task 1; §3 → Task 2; §4 → Task 3; §5 → Task 4 (reason text); §6 register → Task 5. ✔
- Review Focus 1-6 have owning tests. ✔
- No new effect verbs; the closed vocabulary stays closed. ✔
- No step writes a body the signature+tests determine. ✔
- Tasks ordered by unlock-per-machinery: multi-target, buffs, cylinder, then the mechanical register. ✔
