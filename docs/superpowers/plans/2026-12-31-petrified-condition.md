# Petrified Condition Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the last SRD 5.2 condition (`petrified`), a damage-type resistance/immunity layer, condition immunity, a staged-save condition tracker, and the `flesh_to_stone` spell that consumes them.

**Architecture:** Three layers in dependency order: (1) closed damage-type vocabulary + resistance/immunity applied in `apply_damage_and_drop`, with `DamageApplied` carrying the type and `ConditionEffects` gaining resistance/immunity fields; (2) `Combat.staged_conditions` + end-of-turn save hook + the `staged_condition` spell effect and `flesh_to_stone` row; (3) the coverage report/register update. No new dependencies; all domain logic deterministic.

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-31-petrified-condition-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies; SRD 5.2 CC-BY-4.0 content only.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- **Keep every response SHORT (one line between tool calls)** — a prior agent died twice on the 32000 output-token cap. Commit incrementally.
- Full suite (`pytest -q`) green before each task's final commit (baseline: 1536 passed, 3 deselected, 1 warning). The conformance suite and the coverage-report freshness gate stay green.
- Do not touch the PART II GATE / FROZEN blocks, the Implementation Plan doc, or anything outside the files a task names.

## Review Focus

1. **Resistance halves and immunity nulls before HP loss** — `apply_damage_and_drop` applies `resisted_amount` once at entry; every downstream path (DamageApplied, massive damage, concentration DC, death) uses the resistant amount. Test: Task 1, `test_petrified_halves_typed_damage`.
2. **Untyped damage is unchanged** — callers without a damage type keep today's behaviour exactly. Test: Task 1 existing suite + `test_untyped_damage_is_not_resisted`.
3. **Condition immunity is a silent successful no-op** — no stored condition, no `ConditionApplied` event. Test: Task 1, `test_immune_condition_application_is_a_noop`.
4. **Staged saves are fresh end-of-turn rolls, three to commit** — failures accumulate to petrified, successes to freed; concentration break frees a staged target but keeps a committed petrified one. Tests: Task 2, `test_flesh_to_stone_reaches_petrified_after_three_failed_saves`, `test_flesh_to_stone_frees_after_three_successful_saves`, `test_concentration_break_frees_restrained_not_petrified`.
5. **The register stays in lockstep** — 15 of 15 conditions; `flesh_to_stone` active; the transformation bucket count drops; report regenerates byte-for-byte. Test: Task 3, freshness + deviation tests.

---

## File Structure

```text
src/domain/rules/damage.py                     # DAMAGE_TYPES, resisted_amount (T1)
src/domain/rules/conditions.py                 # PETRIFIED, ConditionEffects resistance/immunity fields, combine (T1)
src/domain/combat/conditions.py                # condition immunity no-op in apply_condition (T1)
src/domain/combat/damage.py                    # resisted_amount in apply_damage_and_drop (T1)
src/domain/events/events.py                    # DamageApplied.damage_type additive field (T1)
src/domain/rules/actions/attack.py             # pass weapon.damage_type (T1)
src/domain/rules/actions/spell_cast.py         # pass spell.damage_type (T1)
src/domain/combat/state.py                     # StagedCondition, Combat.staged_conditions (T2)
src/domain/combat/engine.py                    # staged end-of-turn saves + concentration-break cleanup (T2)
src/domain/combat/concentration.py             # staged cleanup on break (T2)
src/domain/rules/spells.py                     # SpellData staged fields, SPELL_EFFECTS (T2)
src/infrastructure/rules/loader.py             # staged_condition validation (T2)
data/rules/dnd5e-srd-5.2/spells.toml           # flesh_to_stone active row (T2)
src/infrastructure/rules/coverage_report.py    # 15/15, active counts, deviations (T3)
tests/docs/test_rules_coverage.py              # counts + deviations tuple (T3)
docs/rules-coverage.md                         # regenerated (T3)
tests/domain/test_conditions.py / test_damage.py / test_spell_cast.py / test_combat.py
tests/conformance/test_spell_conformance.py
```

### Task 1: Damage-type resistance layer, PETRIFIED, condition immunity

**Files:** Create `src/domain/rules/damage.py`; Modify `src/domain/rules/conditions.py`, `src/domain/combat/conditions.py`, `src/domain/combat/damage.py`, `src/domain/events/events.py`, `src/domain/rules/actions/attack.py`, `src/domain/rules/actions/spell_cast.py`; Test `tests/domain/test_conditions.py` (extend), `tests/domain/test_damage.py` (extend or create), `tests/domain/test_spell_cast.py` (extend), `tests/domain/test_combat.py` (extend).

**Interfaces:** `domain.rules.damage.DAMAGE_TYPES` (13 lowercase type strings) and `resisted_amount(amount, damage_type, *, resistances, immunities) -> int` (unknown/empty type unchanged; immunity → 0; resistance → `amount // 2` rounded down; immunity checked first). `ConditionEffects` gains `damage_resistances`, `damage_immunities`, `condition_immunities` (all `frozenset`, defaults empty; `combine` unions). `ConditionType.PETRIFIED` with the spec §2 row. `apply_condition` no-ops successfully when the target's combined `condition_immunities` contains the condition type. `apply_damage_and_drop(..., damage_type: str | None = None)` computes the resisted amount once at entry and threads it through every downstream path; `DamageApplied` gains `damage_type: str = ""`. Weapon attacks pass `weapon.damage_type`; spell attack/save/auto/AoE damage passes `spell.damage_type`.

- [x] **Step 1: failing tests** — `test_resisted_amount_halves_and_rounds_down`; `test_resisted_amount_immunity_is_zero_even_with_resistance`; `test_resisted_amount_unknown_or_missing_type_is_unchanged`; `test_petrified_condition_effects_are_the_srd_row` (auto-fail STR/DEX saves, advantage against, speed zero, blocks actions, resists all `DAMAGE_TYPES`, immune to poisoned); `test_petrified_halves_typed_damage` (DamageApplied amount + hp); `test_untyped_damage_is_not_resisted`; `test_immune_condition_application_is_a_noop` (no stored condition, no `ConditionApplied`, result ok; poison condition on a petrified target); `test_damage_applied_records_damage_type` (weapon + spell paths record the type).
- [x] **Step 2: FAIL** → **Step 3: implement** (module, fields, combine, PETRIFIED row, immunity gate, threading, event field) → **Step 4: PASS** (focused then full suite) →
- [x] **Step 5: full suite + commit** — `feat(rules): petrified condition with damage resistance and condition immunity`.

### Task 2: Staged-save conditions and `flesh_to_stone`

**Files:** Modify `src/domain/combat/state.py`, `src/domain/combat/engine.py`, `src/domain/combat/concentration.py`, `src/domain/rules/spells.py`, `src/domain/rules/actions/spell_cast.py`, `src/infrastructure/rules/loader.py`, `data/rules/dnd5e-srd-5.2/spells.toml`; Test `tests/domain/test_spell_cast.py` (extend), `tests/domain/test_combat.py` (extend), `tests/infrastructure/rules/test_ruleset_loader.py` (extend), `tests/conformance/test_spell_conformance.py` (extend).

**Interfaces:** `StagedCondition` dataclass and `Combat.staged_conditions: dict[CharacterId, StagedCondition]` per spec §5. End-of-turn hook in `CombatEngine._roll_recovery_saves`: before the ordinary condition-recovery loop, for the acting character's tracker roll one fresh `ability_check` for `save_ability` vs `save_dc` (record `RecoverySaveRequested`/`RecoverySaveResolved` with `condition_type = tracker.condition.value`); increment counters; at `successes_to_end` remove the initial condition (`"recovered"`) and drop the tracker; at `failures_to_commit` remove the initial condition, `apply_condition` the final condition with `source_id=caster_id` and no save/duration fields, drop the tracker, record `SpellEffectApplied(kind="condition")`. On every concentration break path, drop trackers of that caster whose final condition has not committed, removing their initial condition with reason `"removed"`; committed conditions stay. `SPELL_EFFECTS` adds `"staged_condition"`; `SpellData` adds `initial_condition: str = ""`, `stage_fail_threshold: int = 0`, `stage_success_threshold: int = 0`; loader validates staged fields per spec §6. `_dispatch_effect` gains `_staged_condition`: initial save with the shared save machinery (bless d4 included), success → no effect, failure → apply `initial_condition` and store tracker; concentration starts as usual. `spells.toml` row per spec §6.

- [ ] **Step 1: failing tests** — `test_flesh_to_stone_initial_save_success_does_nothing`; `test_flesh_to_stone_initial_save_fail_restrains_and_tracks` (restrained, tracker stored, slot spent, concentration held); `test_flesh_to_stone_reaches_petrified_after_three_failed_saves` (seeded; restrained removed, petrified applied, tracker gone, `ConditionApplied` recorded); `test_flesh_to_stone_frees_after_three_successful_saves` (restrained removed `"recovered"`, tracker gone, no petrified); `test_concentration_break_frees_restrained_not_petrified`; loader tests `test_staged_condition_requires_valid_thresholds_and_conditions` and `test_staged_fields_rejected_on_other_effects`.
- [ ] **Step 2: FAIL** → **Step 3: implement** (state, hooks, concentration cleanup, effect verb, resolver, loader, data row) → **Step 4: PASS** (focused then full suite) →
- [ ] **Step 5: full suite + commit** — `feat(rules): staged-save conditions and flesh to stone`.

### Task 3: Coverage report, register, conformance

**Files:** Modify `src/infrastructure/rules/coverage_report.py`, `tests/docs/test_rules_coverage.py`, `tests/conformance/test_spell_conformance.py`; Regenerate `docs/rules-coverage.md`.

- [ ] **Step 1: update the report** — conditions 15 of 15 with petrified listed; remove the `petrified is not shipped` deviation; active/deferred spell counts 57/228; the transformation bucket 14 → 13; add the spec §7 deviation notes (petrified narrative clauses; flesh_to_stone initial-save speed-0 rider and Magic-action retry not modeled; committed petrification persists); extend conformance for flesh_to_stone and petrified resistance.
- [ ] **Step 2: regenerate** `docs/rules-coverage.md` via the report builder; freshness gate byte-for-byte.
- [ ] **Step 3: full suite + commit** — `docs(rules): record the petrified condition in the coverage report`.

## Self-Review Checklist

- Spec §2-§3 → Task 1 (types, resistance, PETRIFIED effects, threading); §4 → Task 1 (immunity); §5-§6 → Task 2 (staged tracker, effect, loader, row); §7 → Task 3 (report/register/conformance). ✔
- Review Focus 1-5 have owning tests. ✔
- No new dependencies; closed vocabularies stay closed. ✔
- No step writes a body the signature+tests determine. ✔
