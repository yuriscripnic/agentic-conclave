# Deviation Closures Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the six row-26 SRD deviations the vocabulary already supports — cantrip level scaling, cover on spell saves + sacred flame's bypass, the dropped riders (sunburst, ray_of_sickness, guiding bolt, thunderwave push), Extra Attack at 17, bless's d4 on death saves — and shrink the deviations register accordingly.

**Architecture:** Six independent behavior corrections in the rules engine (domain + spells data + loader) plus one register/report task. Each closure rewrites the conformance test that currently pins the deviation. No agent-facing surface changes; no new events, errors, or dependencies.

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-19-deviation-closures-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies; SRD 5.2 CC-BY-4.0 content only.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- **Keep every response SHORT (one line between tool calls) — a prior agent died twice on the 32000 output-token cap. Commit incrementally.**
- Full suite (`pytest -q`) green before each task's final commit (currently 1390 passed, 3 deselected, 1 warning). The conformance suite and the coverage-report freshness gate stay green.
- Each deviation-pinning conformance test is UPDATED (renamed where the name states the deviation) in the same task that changes the behavior — a task is not done while a test still pins the old behavior.
- Do not touch the PART II GATE / FROZEN blocks, the Implementation Plan doc, or anything outside the files a task names.

## Review Focus

1. **Cantrips scale with character level, never with slots** — a level-11 wizard's fire bolt rolls 2d10; slot math is untouched for non-cantrips. Test: Task 1, `test_cantrips_scale_with_character_level`.
2. **Cover bumps Dex spell saves; sacred flame bypasses** — same covered board: fire bolt-style Dex save gains +5, sacred flame's does not. Tests: Task 2, `test_cover_bumps_dex_spell_saves`, `test_sacred_flame_bypasses_cover`.
3. **Riders land exactly per the SRD text** — sunburst blinds only failed saves and only standing creatures; ray_of_sickness saves only on a hit; guiding bolt's advantage is granted to the next attack by another attacker and consumed once; thunderwave pushes only failed saves and never into a wall/occupant. Tests: Task 3 (`test_sunburst_blinds_on_a_failed_save`, `test_ray_of_sickness_poisons_on_a_hit_failed_save`), Task 4 (`test_guiding_bolt_grants_advantage_to_the_next_attack`), Task 5 (`test_thunderwave_pushes_on_a_failed_save`).
4. **Extra Attack's third attack appears only at 17+** — level 5 still makes exactly two; level 17 makes three; no chaining. Tests: Task 6, the updated progression-conformance level-17 case.
5. **Bless rides death saves without breaking the nat-20/nat-1 specials** — the d4 joins the total, the natural keeps driving the specials. Test: Task 7, `test_bless_d4_rides_death_saves`.
6. **The register is the single source of truth** — the closed entries are gone from the report and the register test in lockstep; the report regenerates byte-for-byte. Test: Task 8, `test_report_lists_documented_deviations` + freshness.

---

## File Structure

```text
src/domain/rules/spells.py                    # cantrip tiers, cover_bypass field (T1, T2)
src/domain/rules/actions/spell_cast.py        # scaling call sites, cover bump, riders, push (T1-T3, T5)
src/domain/rules/actions/attack.py            # illumination consumption (T4)
src/domain/combat/state.py                    # illuminated marker + clear rule (T4)
src/domain/combat/engine.py                   # bless d4 on death saves (T7)
src/infrastructure/rules/loader.py            # cover_bypass, condition vocab relaxations (T2, T3)
data/rules/dnd5e-srd-5.2/spells.toml          # sunburst/ray_of_sickness/sacred_flame rows (T2, T3)
src/infrastructure/rules/coverage_report.py   # deviations register (T8)
tests/docs/test_rules_coverage.py             # register tuple (T8)
docs/rules-coverage.md                        # regenerated (T8)
tests/conformance/test_spell_conformance.py   # updated + new conformance tests (T1-T5)
tests/conformance/test_progression_conformance.py  # level-17 Extra Attack (T6)
tests/domain/test_spells.py / test_combat.py  # unit pins (T1, T4, T7)
```

### Task 1: Cantrip level scaling (smallest risk, pure domain)

**Files:** Modify `src/domain/rules/spells.py`, `src/domain/rules/actions/spell_cast.py`; Test `tests/domain/test_spells.py` (extend), `tests/conformance/test_spell_conformance.py` (update).

**Interfaces:** `spell_damage_dice(spell: SpellData, slot_level: int, *, character_level: int) -> tuple[int, int]` — new keyword-only param, default behavior unchanged for `slot_level`/`none`; cantrip tier table `_CANTRIP_TIERS` (1-4 → 1, 5-10 → 2, 11-16 → 3, 17-20 → 4). `SpellCastResolver._damage_dice(spell, slot_level, actor)` passes `actor.level` and drops its `scaling == "cantrip"` special case.

- [x] **Step 1: failing tests** — `test_cantrip_tiers_match_srd` (parametrised levels 1/4/5/10/11/16/17/20 → 1/1/2/2/3/3/4/4 dice); rename `test_cantrips_never_scale_with_character_level` → `test_cantrips_scale_with_character_level` and flip the level-11 expectation to 2d10 (mirror-stream pinning kept; a level-1 case pins no change).
- [x] **Step 2: FAIL** → **Step 3: implement** (tier table + keyword param; update both `_damage_dice` call sites) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(domain): cantrips scale their damage with character level`.

### Task 2: Cover on spell saves + sacred flame bypass

**Files:** Modify `src/domain/rules/spells.py`, `src/domain/rules/actions/spell_cast.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/conformance/test_spell_conformance.py` (update), loader test file (extend).

**Interfaces:** `SpellData.cover_bypass: bool = False`; loader validates `cover_bypass` only on `save_damage`/`aoe_save_damage` rows (RulesetError otherwise); `_resolve_save_on` bumps the saver's modifier by `cover_between(caster_square, target_square)` (HALF +2, THREE_QUARTERS +5) when `spell.save_ability == "dex"` and not `spell.cover_bypass`. `sacred_flame` gains `cover_bypass = true`.

- [x] **Step 1: failing tests** — split `test_cover_is_not_applied_to_spell_saves` into `test_cover_bumps_dex_spell_saves` (three-quarters cover: the save modifier carries +5, the pinned save now fails) and `test_sacred_flame_bypasses_cover` (same board, DC stays 13); loader test `test_cover_bypass_rejected_on_non_save_effects`.
- [x] **Step 2: FAIL** → **Step 3: implement** (field + loader validation + Dex bump + data row) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): cover applies to dex spell saves; sacred flame bypasses it`.

### Task 3: Sunburst blindness + ray_of_sickness poison (condition riders)

**Files:** Modify `src/infrastructure/rules/loader.py`, `src/domain/rules/actions/spell_cast.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/conformance/test_spell_conformance.py` (extend), loader tests.

**Interfaces:** `_CONDITION_EFFECTS` gains `aoe_save_damage`; `spell_attack_damage` rows may carry `save_ability`/`condition`/`duration_rounds` when a condition is set (`save_success` must stay empty). `_resolve_save_on` applies the spell's condition on a failed save through the shared `apply_condition` path (skipped for a target defeated by the damage). `_spell_attack_damage` rolls the post-hit save on a hit when the row carries a condition. Data: sunburst `condition = "blinded"`, `duration_rounds = 10`; ray_of_sickness `condition = "poisoned"`, `save_ability = "con"`, `duration_rounds = 1`.

- [x] **Step 1: failing tests** — `test_sunburst_blinds_on_a_failed_save` (two-goblin AoE: failing goblin blinded, succeeding one not); `test_ray_of_sickness_poisons_on_a_hit_failed_save` (hit+fail → poisoned; hit+save → damage only; miss → no save d20 consumed); loader test `test_aoe_save_damage_rows_may_carry_a_condition`.
- [x] **Step 2: FAIL** → **Step 3: implement** (loader vocab + both resolver branches + data rows) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): apply sunburst blindness and ray of sickness poison riders`.

### Task 4: Guiding bolt's advantage rider

**Files:** Modify `src/domain/combat/state.py`, `src/domain/rules/actions/attack.py`, `src/domain/rules/actions/spell_cast.py`; Test `tests/conformance/test_spell_conformance.py` (update), `tests/domain/test_combat.py` (extend).

**Interfaces:** `Combat.illuminated: dict[CharacterId, CharacterId]`; `clear_turn_effects` drops the caster's grants (same turn-scoped lifecycle as dodge/disengage). `_spell_attack_damage` sets `illuminated[target] = caster` + `SpellEffectApplied(kind="rider")` on a hit. Attack-mode computation (attack.py and spell_cast.py's `_attack_mode`): target illuminated by someone other than the attacker → ADVANTAGE, then pop (consumed once).

- [x] **Step 1: failing tests** — rename `test_guiding_bolt_resolves_as_plain_spell_attack_damage` → `test_guiding_bolt_grants_advantage_to_the_next_attack` (the fighter's next attack rolls with advantage and consumes the marker; a second attack rolls normally); `test_illumination_expires_at_the_casters_next_turn`; `test_casters_own_attack_gets_no_illumination_advantage`.
- [x] **Step 2: FAIL** → **Step 3: implement** (field + clear rule + grant + consumption) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): guiding bolt grants advantage to the next attack against the target`.

### Task 5: Thunderwave push

**Files:** Modify `src/domain/rules/actions/spell_cast.py`; Test `tests/conformance/test_spell_conformance.py` (update), `tests/domain/test_spell_cast.py` (extend).

**Interfaces:** `_push(game, combat, collector, creature_id, origin, diagonal_rule)` — walk squares directly away from the origin up to 10 ft (ruleset diagonal rule); move to the farthest in-bounds, non-wall, unoccupied square; none → no push. Called after a failed save for a creature still standing; records `Moved`; costs no movement/action.

- [x] **Step 1: failing tests** — rename `test_thunderwave_push_is_unimplemented` → `test_thunderwave_pushes_on_a_failed_save` (failed save: the goblin's square moves 10 ft away, `Moved` recorded; made save: no movement); `test_push_stops_at_a_wall_or_occupant` (pin the exact ruling: last open square along the ray, or no move when the first square out is blocked — decide once and document in the test docstring).
- [x] **Step 2: FAIL** → **Step 3: implement** (the `_push` helper, wired into `_resolve_save_on`'s failure branch) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): thunderwave pushes failed saves 10 feet from the origin`.

### Task 6: Extra Attack's third attack at 17

**Files:** Modify `src/domain/rules/actions/attack.py`; Test `tests/conformance/test_progression_conformance.py` (update), `tests/domain/test_combat.py` (extend).

**Interfaces:** `_extra_attack(actor) -> bool` becomes `_extra_attack_count(actor: Character) -> int` (0 / 1 at 5-16 / 2 at 17+); the resolver loops `range(count)` instead of the single `if`. The loop calls `_resolve_single_attack` directly — no chaining.

- [x] **Step 1: failing tests** — the progression-conformance parametrised case: level 17 expects 3 attacks; delete the "Documented deviation" comment; new `test_level17_fighter_makes_three_attacks_no_chaining` in `tests/domain/test_combat.py` (level 5's two-attack pin untouched).
- [x] **Step 2: FAIL** → **Step 3: implement** (`_extra_attack_count` + loop) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): fighter Extra Attack gains its third attack at level 17`.

### Task 7: Bless's d4 on death saving throws

**Files:** Modify `src/domain/combat/engine.py`; Test `tests/conformance/test_spell_conformance.py` (update), `tests/domain/test_combat.py` (extend).

**Interfaces:** `_roll_death_save` adds `bless_d4_bonus(game, actor_id, self._dice)` to the natural d20; nat-20/nat-1 specials stay natural-keyed; the ≥10 success threshold applies to the total. Docstring corrected.

- [x] **Step 1: failing tests** — rename `test_bless_d4_never_rides_death_saves` → `test_bless_d4_rides_death_saves` (inverted: the blessed run's save total differs where the d4 matters, and the stream shifts — the shift is now the proof); `test_bless_death_save_nat_20_still_stands_up` and `test_bless_death_save_nat_1_still_double_fails` pin the specials against the rider.
- [x] **Step 2: FAIL** → **Step 3: implement** (one line + docstring) → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): bless's d4 applies to death saving throws`.

### Task 8: Deviations register + coverage report (last; mechanical)

**Files:** Modify `src/infrastructure/rules/coverage_report.py`, `tests/docs/test_rules_coverage.py`; Regenerate `docs/rules-coverage.md`.

- [x] **Step 1: shrink both register tuples in lockstep** — remove the six closed entries (thunderwave push, bless-on-death-saves, guiding bolt, cantrips, sacred flame/cover-on-saves, sunburst/ray_of_sickness dropped riders, Extra Attack at 17); correct the class-feature/sellines that described closed deviations (Extra Attack line, spell effect table lines).
- [x] **Step 2: regenerate** `docs/rules-coverage.md` via the report builder; freshness gate must pass byte-for-byte.
- [x] **Step 3: full suite + commit** — `docs(rules): close the six implemented deviations in the coverage report`.

## Self-Review Checklist

- Spec §2 C1 → Task 1; C2 → Task 2; C3a/C3b → Task 3; C3c → Task 4; C3d → Task 5; C4 → Task 6; C5 → Task 7; C6 → Task 8. ✔
- Review Focus 1-6 have owning tests. ✔
- Every deviation-pinning test is renamed/rewritten in the task that closes it. ✔
- No step writes a body the signature+tests determine. ✔
- Tasks ordered smallest-risk first: pure-math cantrip scaling, then data-backed save bump, then condition riders, then the new Combat marker, then board push, then attack loop, then one-line bless, then the register. ✔
