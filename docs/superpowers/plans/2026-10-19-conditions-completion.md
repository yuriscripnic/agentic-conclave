# Conditions Completion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `charmed` and `exhaustion` to the condition registry with the mechanical subset the existing resolver vocabulary can express; document the rest as deferred; petrified stays deferred.

**Architecture:** One domain module change (`conditions.py` registry), one targeting gate in the attack/spell-attack validations, one application-path special case (`apply_condition` level 6 → `confirm_death`), one event field addition, one coverage-report/docs task. No new resolvers, errors, or dependencies.

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-19-conditions-completion-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies; SRD 5.2 CC-BY-4.0 content only.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- Full suite (`pytest -q`) green before each task's final commit (currently 1390 passed, 3 deselected, 1 warning). The R10 conformance suite and the coverage-report freshness gate stay green; roadmap-consistency tests stay green.
- **Keep every response SHORT (one line between tool calls)** — a prior agent died twice on the 32000 output-token cap. Commit incrementally.
- Do not touch the PART II GATE / FROZEN ADAPTER LICENCE blocks or their historical markers.

## Review Focus

1. **A charmed actor cannot attack or spell-attack their charmer** — rejection happens in validation, before any roll, with `invalid_target`. Tests: Task 2, `test_charmed_cannot_attack_the_charmer`, `test_charmed_cannot_spell_attack_the_charmer`.
2. **Exhaustion levels change only what the vocabulary can express** — level 2 disadv checks, level 3 + disadv attacks, level 5 speed 0, level 6 death; levels 1/3-save/4 nowhere. Tests: Task 3, `test_exhaustion_level_two_disadvantages_ability_checks`, `test_exhaustion_level_three_disadvantages_attacks`, `test_exhaustion_level_five_zeroes_speed`, `test_exhaustion_level_six_kills_at_application`.
3. **Level 6 death goes through the one shared death path** — `confirm_death` records `CharacterDefeated` and pays XP; no `EXHAUSTED` condition is stored on the corpse. Test: Task 3, `test_exhaustion_level_six_kills_at_application`.
4. **Escalation replaces, never duplicates** — a higher re-application updates the level; equal/lower is a no-op; non-exhaustion re-application stays idempotent. Test: Task 4, `test_exhaustion_escalation_replaces_the_level`, `test_exhaustion_de_escalation_is_a_no_op`.
5. **The coverage report documents every deferral** — charmed social-advantage and exhaustion 1/3-save/4 appear in the deviations register; the freshness test regenerates byte-for-byte. Test: Task 5, `tests/docs/test_rules_coverage.py`.

---

## File Structure

```text
src/domain/rules/conditions.py            # CHARMED/EXHAUSTED types, level field, rows (T1)
src/domain/rules/actions/attack.py        # charmed targeting gate (T2)
src/domain/rules/actions/spell_cast.py    # charmed targeting gate, spell attacks (T2)
src/domain/combat/conditions.py           # level validation, level-6 death, escalation (T3, T4)
src/domain/events/events.py               # exhaustion_level field (T4)
tests/domain/test_conditions.py           # table-level rows (T1)
tests/conformance/test_conditions_conformance.py  # played-through cases (T2, T3)
tests/domain/test_conditions.py           # escalation (T4)
src/infrastructure/rules/coverage_report.py       # register + section text (T5)
docs/rules-coverage.md                    # regenerated (T5)
docs/superpowers/plans/README.md          # row 27 marked done (T5)
```

### Task 1: registry — charmed and exhausted types

**Files:** Modify `src/domain/rules/conditions.py`; Test `tests/domain/test_conditions.py` (extend).

**Interfaces:** `ConditionType` gains `CHARMED = "charmed"`, `EXHAUSTED = "exhausted"`; `ActiveCondition` gains `exhaustion_level: int | None = None`; module-level `EXHAUSTION_EFFECTS: dict[int, ConditionEffects]` keyed 1..6 (levels 1 and 4 carry the empty row — their effects are deferred; level 2 sets `your_ability_checks=DISADVANTAGE`; level 3 adds `your_attack_rolls=DISADVANTAGE`; level 5 sets `speed_zero=True`; level 6 empty — it is an application-time death, not a row); `EFFECTS` gains `CHARMED: ConditionEffects()`; `effects_for(character)` special-cases `EXHAUSTED` to combine `EXHAUSTION_EFFECTS[condition.exhaustion_level or 1]`.

- [ ] **Step 1: failing tests** — `test_charmed_row_is_empty_gating_only`, `test_exhaustion_rows_match_srd_levels` (2/3/5 modes, 1/4/6 empty), `test_effects_for_derives_the_exhaustion_row_from_the_level`.
- [ ] **Step 2: FAIL** → **Step 3: implement** the registry change → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(rules): add charmed and exhausted conditions to the registry`.

### Task 2: the charmed targeting gate

**Files:** Modify `src/domain/rules/actions/attack.py`, `src/domain/rules/actions/spell_cast.py`; Test `tests/conformance/test_conditions_conformance.py` (extend).

**Interfaces:** In `AttackResolver` target validation and the `SpellCastResolver` spell-attack target validation, after the own-side check: if the actor carries `CHARMED` with `source_id == proposal.target_id`, reject `ValidationResult.reject("you are charmed by the target", "invalid_target")` before any roll. Reuse the existing `_find`-style condition lookup; no new helper module.

- [ ] **Step 1: failing tests** — `test_charmed_cannot_attack_the_charmer` (seeded pair proves no d20 was consumed); `test_charmed_cannot_spell_attack_the_charmer`; `test_charmed_still_attacks_others`; `test_charmed_without_a_source_gates_nothing`.
- [ ] **Step 2: FAIL** → **Step 3: implement** the gate in both resolvers → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(rules): the charmed cannot attack or spell-attack their charmer`.

### Task 3: exhaustion resolution points

**Files:** Modify `src/domain/combat/conditions.py`; Test `tests/conformance/test_conditions_conformance.py` (extend).

**Interfaces:** `apply_condition` validates an `EXHAUSTED` condition carries `exhaustion_level` in 1..6 (else reject "exhaustion requires a level in 1..6", `invalid_action`) and special-cases level 6: call `confirm_death(game, combat, collector, target_id)` and return ok without attaching the condition. Levels 1-5 attach through the existing path unchanged (the roll-mode and speed-zero effects already flow via `effects_for`).

- [ ] **Step 1: failing tests** — `test_exhaustion_level_two_disadvantages_ability_checks` (lower of a seeded pair on a Wisdom check); `test_exhaustion_level_three_disadvantages_attacks` (lower of a seeded pair); `test_exhaustion_level_five_zeroes_speed` (`combat.economy.movement_budget_ft == 0` at turn start); `test_exhaustion_level_six_kills_at_application` (`CharacterDefeated` recorded, XP paid, no `EXHAUSTED` stored); `test_exhaustion_application_requires_a_level_in_range`.
- [ ] **Step 2: FAIL** → **Step 3: implement** the validation + level-6 branch → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(rules): exhaustion levels resolve at their existing points`.

### Task 4: event field + escalation rule

**Files:** Modify `src/domain/events/events.py`, `src/domain/combat/conditions.py`; Test `tests/domain/test_conditions.py` (extend).

**Interfaces:** `ConditionApplied` and `ConditionRemoved` gain `exhaustion_level: int | None = None` (None on every existing path keeps payloads identical). In `apply_condition`, when the target already has `EXHAUSTED`: a strictly higher new level replaces the stored condition and records `ConditionApplied` with the new level; equal or lower is a no-op recording nothing. Non-exhaustion duplicate rule unchanged.

- [ ] **Step 1: failing tests** — `test_exhaustion_escalation_replaces_the_level` (2 → 3: stored level 3, event carries `exhaustion_level=3`); `test_exhaustion_de_escalation_is_a_no_op` (3 → 2: stored level 3, no event); `test_condition_applied_event_carries_exhaustion_level_only_for_exhaustion`.
- [ ] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(rules): exhaustion reapplication escalates the level`.

### Task 5: coverage report + roadmap

**Files:** Modify `src/infrastructure/rules/coverage_report.py`; regenerate `docs/rules-coverage.md`; update `docs/superpowers/plans/README.md` row 27.

- [ ] **Step 1: update the report** — conditions section text (implemented count 14 of 15; "Not implemented: petrified."), the charmed/exhaustion paragraph replaced by the implemented statement, and four new `_DEVIATIONS` entries per spec §6 (charmed social-advantage; charmed narrative text; exhaustion 1/3-save/4; level-6-only transition).
- [ ] **Step 2: regenerate** `docs/rules-coverage.md` (the freshness test must pass byte-for-byte).
- [ ] **Step 3: mark row 27 done** in `docs/superpowers/plans/README.md` (same shape as rows 25-26's completion notes) →
- [ ] **Step 4: full suite incl. roadmap-consistency + coverage freshness + commit** — `docs(rules): coverage report for charmed and exhaustion`.

## Self-Review Checklist

- Spec §3 → Task 1; §4 charmed gate → Task 2; §4 exhaustion points + level 6 → Task 3; §4 escalation + events → Task 4; §6 → Task 5. ✔
- Review Focus 1-5 have owning tests. ✔
- No step writes a body the signature+tests determine. ✔
- No new `ConditionEffects` fields; petrified untouched. ✔
