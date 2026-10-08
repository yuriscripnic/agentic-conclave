# R4 Conditions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Typed SRD 5.2 conditions with an effects table wired into attack rolls, checks, saves, action economy, and end-of-turn recovery — tested per condition.

**Architecture:** New `src/domain/rules/conditions.py` holds `ConditionType`, `ActiveCondition`, and one `ConditionEffects` table. Resolvers consult the table; no condition logic inline. `Character.conditions` becomes `tuple[ActiveCondition, ...]` (persistence keeps string documents, accepting both shapes). `CombatEngine` gains `apply_condition`/`remove_condition` and recovery saves at end of turn.

**Tech Stack:** Python 3.12+, pytest, no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-08-rules-core-r4-conditions-design.md` — the plan argues from the spec; executors read both.

## Global Constraints

- CLAUDE.md is mandatory: domain decides; events record what happened; no game rules in prompts.
- TDD: failing test first, watch it fail, implement, watch it pass; seeded determinism.
- Domain must not import FastAPI/Rich/DB/LLM SDKs.
- Rejections reuse the existing error-code set; new events only `ConditionApplied`, `ConditionRemoved`, `RecoverySaveRequested`, `RecoverySaveResolved`.
- Stacking rule: any disadvantage + any advantage → NORMAL; otherwise the single mode present; paralyzed's within-5ft melee auto-crit overrides mode.
- Conditions are NOT turn-scoped: `clear_turn_effects` untouched.
- Compound conditions derive implied effects from the primary (no auto-added incapacitated entries).
- The existing suite passes byte-for-byte EXCEPT the named condition-typing touch-points listed in Task 2 (view, persistence mapping, agent prompt, and their tests) — every other test file untouched.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.

## Review Focus

1. **Duplicate application is idempotent** — applying the same condition twice must not duplicate entries or double effects. Pinned in Task 3.
2. **Auto-fail saves still record a rolled event** — `SavingThrowResolved` keeps int fields; success is forced False after the roll. Pinned in Task 5.
3. **Speed-zero economy** — a restrained actor's dash rejects and no negative budget ever appears. Pinned in Task 6.
4. **Recovery only for conditions carrying a save spec** — no save, no end-of-turn roll, condition persists. Pinned in Task 7.
5. **Frightened without a board or source** — source-in-sight effects never apply when `source_id is None` or no board exists; not guessed. Pinned in Task 4.

---

## File Structure

```text
src/domain/rules/conditions.py            # NEW: ConditionType, ActiveCondition, ConditionEffects, EFFECTS table, helpers
src/domain/character/character.py         # conditions typed; add/remove/has_condition
src/domain/combat/engine.py               # apply/remove_condition; advance_turn recovery + speed-zero budgets
src/domain/combat/state.py                # (read-only: economy rebuild stays here)
src/domain/rules/actions/attack.py        # mode/auto-crit consultation
src/domain/rules/actions/checks_actions.py# check modes; blinded hide rejection
src/domain/rules/actions/protocol.py      # blocks_actions in validate_turn
src/domain/rules/actions/hide.py          # blinded cannot hide
src/domain/events/events.py               # 4 new events
src/application/views.py                  # conditions: list[str] (type values)
src/application/game_service.py           # _character_view maps typed conditions to values
src/application/agents/character_agent.py # prompt joins condition.type
src/infrastructure/persistence/postgres/mapping.py  # accepts string or dict documents
src/interfaces/api/dto.py                 # unchanged (list[str] of values)
src/interfaces/cli/renderer.py            # unchanged (joins strings)

tests/domain/test_conditions.py           # NEW: table + engine tests
tests/domain/test_character.py            # typed condition tests
tests/domain/test_actions.py              # per-condition resolution-point tests
tests/domain/test_combat.py               # recovery tests
```

---

### Task 1: Condition model and effects table

**Files:**
- Create: `src/domain/rules/conditions.py`
- Test: `tests/domain/test_conditions.py`

**Interfaces:**
- Produces: `ConditionType(StrEnum)` with the ten members (spec §2); `ActiveCondition(type, source_id=None, save_ability=None, save_dc=None)` frozen dataclass; `ConditionEffects` frozen dataclass with the fields from spec §3 (all defaulted to the "no effect" values: `RollMode.NORMAL`, empty frozensets, `False`); `EFFECTS: dict[ConditionType, ConditionEffects]` with one row per condition exactly per the spec's table; helper `effects_for(character) -> ConditionEffects` that COMBINES the rows of all conditions the character has (stacking rule: any disadvantage + any advantage → NORMAL, else the single mode present; booleans OR; auto-fail saves union; speed-zero OR; blocks-actions OR). Also `has(character, type) -> bool` and `find(character, type) -> ActiveCondition | None`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/domain/test_conditions.py
from domain.character.abilities import AbilityType
from domain.rules.dice import RollMode
from domain.rules.conditions import (
    EFFECTS,
    ActiveCondition,
    ConditionEffects,
    ConditionType,
)


def test_every_in_scope_condition_has_a_row() -> None:
    assert set(EFFECTS) == set(ConditionType)


def test_blinded_row_matches_srd() -> None:
    row = EFFECTS[ConditionType.BLINDED]
    assert row.attacks_against_you is RollMode.ADVANTAGE
    assert row.your_attack_rolls is RollMode.DISADVANTAGE
    assert row.auto_fail_checks_sight is True


def test_poisoned_and_restrained_rows_match_srd() -> None:
    poisoned = EFFECTS[ConditionType.POISONED]
    assert poisoned.your_attack_rolls is RollMode.DISADVANTAGE
    assert poisoned.your_ability_checks is RollMode.DISADVANTAGE
    restrained = EFFECTS[ConditionType.RESTRAINED]
    assert restrained.attacks_against_you is RollMode.ADVANTAGE
    assert restrained.your_attack_rolls is RollMode.DISADVANTAGE
    assert restrained.auto_fail_saves == frozenset({AbilityType.DEXTERITY})
    assert restrained.speed_zero is True


def test_paralyzed_row_has_auto_crit_and_save_failures() -> None:
    row = EFFECTS[ConditionType.PARALYZED]
    assert row.attacks_within_5ft_auto_crit is True
    assert row.attacks_within_5ft_advantage is True
    assert row.auto_fail_saves == frozenset(
        {AbilityType.STRENGTH, AbilityType.DEXTERITY}
    )
    assert row.speed_zero is True
    assert row.blocks_actions is True
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/domain/test_conditions.py -v`
Expected: FAIL — `ImportError` on the new module.

- [ ] **Step 3: Implement `conditions.py`**

```python
"""Typed SRD 5.2 conditions and their effects table (R4 spec §2-3)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from domain.character.abilities import AbilityType
from domain.rules.dice import RollMode


class ConditionType(StrEnum):
    BLINDED = "blinded"
    DEAFENED = "deafened"
    FRIGHTENED = "frightened"
    INCAPACITATED = "incapacitated"
    INVISIBLE = "invisible"
    PARALYZED = "paralyzed"
    POISONED = "poisoned"
    PRONE = "prone"
    RESTRAINED = "restrained"
    STUNNED = "stunned"


@dataclass(frozen=True)
class ActiveCondition:
    type: ConditionType
    source_id: object | None = None        # CharacterId; frightened's fear source
    save_ability: AbilityType | None = None
    save_dc: int | None = None


@dataclass(frozen=True)
class ConditionEffects:
    attacks_against_you: RollMode = RollMode.NORMAL
    your_attack_rolls: RollMode = RollMode.NORMAL
    your_ability_checks: RollMode = RollMode.NORMAL
    auto_fail_saves: frozenset[AbilityType] = field(default_factory=frozenset)
    auto_fail_checks_sight: bool = False
    auto_fail_checks_hearing: bool = False
    speed_zero: bool = False
    blocks_actions: bool = False
    attacks_within_5ft_auto_crit: bool = False
    attacks_within_5ft_advantage: bool = False


_E: dict[ConditionType, ConditionEffects] = {
    ConditionType.BLINDED: ConditionEffects(
        attacks_against_you=RollMode.ADVANTAGE,
        your_attack_rolls=RollMode.DISADVANTAGE,
        auto_fail_checks_sight=True,
    ),
    ConditionType.DEAFENED: ConditionEffects(auto_fail_checks_hearing=True),
    ConditionType.FRIGHTENED: ConditionEffects(
        your_attack_rolls=RollMode.DISADVANTAGE,
        your_ability_checks=RollMode.DISADVANTAGE,
    ),
    ConditionType.INCAPACITATED: ConditionEffects(blocks_actions=True),
    ConditionType.INVISIBLE: ConditionEffects(
        attacks_against_you=RollMode.DISADVANTAGE,
        your_attack_rolls=RollMode.ADVANTAGE,
    ),
    ConditionType.PARALYZED: ConditionEffects(
        attacks_against_you=RollMode.ADVANTAGE,
        auto_fail_saves=frozenset(
            {AbilityType.STRENGTH, AbilityType.DEXTERITY}
        ),
        speed_zero=True,
        blocks_actions=True,
        attacks_within_5ft_auto_crit=True,
        attacks_within_5ft_advantage=True,
    ),
    ConditionType.POISONED: ConditionEffects(
        your_attack_rolls=RollMode.DISADVANTAGE,
        your_ability_checks=RollMode.DISADVANTAGE,
    ),
    ConditionType.PRONE: ConditionEffects(
        attacks_against_you=RollMode.DISADVANTAGE,  # 5+ ft ranged case
        your_attack_rolls=RollMode.DISADVANTAGE,
        attacks_within_5ft_advantage=True,  # melee adjacency vs you
    ),
    ConditionType.RESTRAINED: ConditionEffects(
        attacks_against_you=RollMode.ADVANTAGE,
        your_attack_rolls=RollMode.DISADVANTAGE,
        auto_fail_saves=frozenset({AbilityType.DEXTERITY}),
        speed_zero=True,
    ),
    ConditionType.STUNNED: ConditionEffects(
        attacks_against_you=RollMode.ADVANTAGE,
        auto_fail_saves=frozenset(
            {AbilityType.STRENGTH, AbilityType.DEXTERITY}
        ),
        blocks_actions=True,
        attacks_within_5ft_advantage=True,
    ),
}
EFFECTS: dict[ConditionType, ConditionEffects] = _E
```

Plus the combiner:

```python
def _combine_modes(a: RollMode, b: RollMode) -> RollMode:
    if a is b:
        return a
    if {a, b} == {RollMode.ADVANTAGE, RollMode.DISADVANTAGE}:
        return RollMode.NORMAL
    if a is RollMode.NORMAL:
        return b
    return a


def combine(rows: list[ConditionEffects]) -> ConditionEffects:
    """Combine every active condition's row (R4 spec §3 stacking rule)."""
    if not rows:
        return ConditionEffects()
    return ConditionEffects(
        attacks_against_you=_reduce_modes(r.attacks_against_you for r in rows),
        your_attack_rolls=_reduce_modes(r.your_attack_rolls for r in rows),
        your_ability_checks=_reduce_modes(r.your_ability_checks for r in rows),
        auto_fail_saves=frozenset().union(
            *(r.auto_fail_saves for r in rows)
        ),
        auto_fail_checks_sight=any(r.auto_fail_checks_sight for r in rows),
        auto_fail_checks_hearing=any(r.auto_fail_checks_hearing for r in rows),
        speed_zero=any(r.speed_zero for r in rows),
        blocks_actions=any(r.blocks_actions for r in rows),
        attacks_within_5ft_auto_crit=any(
            r.attacks_within_5ft_auto_crit for r in rows
        ),
        attacks_within_5ft_advantage=any(
            r.attacks_within_5ft_advantage for r in rows
        ),
    )


def _reduce_modes(modes) -> RollMode:
    result = RollMode.NORMAL
    for mode in modes:
        result = _combine_modes(result, mode)
    return result
```

(The `source_id` type is annotated `object | None` here only to avoid a
character-layer import cycle; the plan's Task 2 may tighten it once the
import direction is known — prefer `CharacterId` if it imports cleanly.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/domain/test_conditions.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/conditions.py tests/domain/test_conditions.py
git commit -m "feat(rules): add the typed condition model and effects table

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: Typed `Character.conditions` and its adapters

**Files:**
- Modify: `src/domain/character/character.py` (conditions field + methods)
- Modify: `src/application/views.py` (no change if `conditions: list[str]` already — verify), `src/application/game_service.py:531` (`conditions=[c.type.value for c in character.conditions]`), `src/application/agents/character_agent.py:81` (join `c.type.value`), `src/infrastructure/persistence/postgres/mapping.py` (serialize each condition to its type string; on load accept a plain string OR a dict `{"type": ...}` — dict form for future save specs), `src/interfaces/api/dto.py` (verify list[str] stands).
- Test: `tests/domain/test_character.py` (typed tests), plus the existing condition-typing tests in `tests/application/agents/test_perception.py`, `tests/application/test_game_service.py`, `tests/infrastructure/test_postgres_mapping.py`, `tests/interfaces/test_renderer.py` — updated to the typed form where they construct conditions.

**Interfaces:**
- Consumes: Task 1's `ActiveCondition`/`ConditionType`.
- Produces: `Character.conditions: tuple[ActiveCondition, ...] = ()`; `add_condition(condition: ActiveCondition)` (idempotent by `type` — re-applying an existing type is a no-op, Review Focus 1); `remove_condition(type: ConditionType)` (existing `ValidationError` when absent, keyed by type); `has_condition(type) -> bool`. The view/API/CLI/persistence adapters all speak type-value strings.

- [ ] **Step 1: Write the failing tests**

In `tests/domain/test_character.py` (replace the string-based condition tests; keep their names where the behavior is unchanged):

```python
def test_add_and_remove_condition_by_type() -> None:
    arin = _character()  # the file's existing helper
    arin.add_condition(ActiveCondition(type=ConditionType.POISONED))
    assert arin.has_condition(ConditionType.POISONED)
    arin.remove_condition(ConditionType.POISONED)
    assert not arin.has_condition(ConditionType.POISONED)
    with pytest.raises(ValidationError):
        arin.remove_condition(ConditionType.POISONED)


def test_reapplying_a_condition_is_idempotent() -> None:
    arin = _character()
    condition = ActiveCondition(type=ConditionType.POISONED, save_dc=11)
    arin.add_condition(condition)
    arin.add_condition(ActiveCondition(type=ConditionType.POISONED))  # no-op
    assert arin.conditions == (condition,)
```

(Adapt `_character()` to the file's actual helper name; update the other files' string-based condition constructions to `ActiveCondition(type=ConditionType.X)` — grep `add_condition(` across tests.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/domain/test_character.py -k condition -v`
Expected: FAIL — `ActiveCondition` not accepted.

- [ ] **Step 3: Implement**

`character.py`: field becomes `conditions: tuple = ()` typed with the import
(`from domain.rules.conditions import ActiveCondition, ConditionType` — check
the import direction: `domain.rules.conditions` imports from
`domain.character.abilities`, and `domain.character.character` importing
`domain.rules.conditions` creates no cycle since conditions.py does not
import character.py; if it does, use a TYPE_CHECKING import and keep the
runtime annotation a string):

```python
    conditions: tuple[ActiveCondition, ...] = ()

    def add_condition(self, condition: ActiveCondition) -> None:
        if any(c.type is condition.type for c in self.conditions):
            return
        self.conditions = (*self.conditions, condition)

    def remove_condition(self, condition_type: ConditionType) -> None:
        if not any(c.type is condition_type for c in self.conditions):
            raise ValidationError(
                f"character does not have condition '{condition_type}'"
            )
        self.conditions = tuple(
            c for c in self.conditions if c.type is not condition_type
        )

    def has_condition(self, condition_type: ConditionType) -> bool:
        return any(c.type is condition_type for c in self.conditions)
```

Adapter updates: `game_service._character_view` →
`conditions=[c.type.value for c in character.conditions]`;
`character_agent.py:81` → `", ".join(c.type.value for c in me.conditions)`;
`mapping.py` save path → `[c.type.value for c in character.conditions]`,
load path → accept a string (→ `ActiveCondition(type=ConditionType(s))`)
or a dict with a `"type"` key (→ full `ActiveCondition`; unknown type string
raises the existing `ValidationError("corrupt persisted state: ...")` shape).

- [ ] **Step 4: Run the full suite**

Run: `pytest -q`
Expected: PASS — every string-based test updated in this task; nothing else
changed.

- [ ] **Step 5: Commit**

```bash
git add -A src/domain/character/character.py src/application src/infrastructure tests
git commit -m "feat(character): type conditions as ActiveCondition values

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: Condition events + engine apply/remove

**Files:**
- Modify: `src/domain/events/events.py` (4 new events)
- Modify: `src/domain/combat/engine.py` (`apply_condition`, `remove_condition`)
- Test: `tests/domain/test_conditions.py`

**Interfaces:**
- Consumes: Task 1's model; `BaseEvent` pattern.
- Produces:
  - `ConditionApplied(character_id, condition_type: str, source_id: str | None)` — event fields are plain strings (the payload serializer handles ids/enums, but the event carries the type VALUE for stability).
  - `ConditionRemoved(character_id, condition_type: str, reason: str)` — reason ∈ {"removed", "recovered", "defeated"}.
  - `RecoverySaveRequested(character_id, condition_type: str, ability: str, dc: int)`.
  - `RecoverySaveResolved(character_id, condition_type: str, roll: int, modifier: int, total: int, dc: int, success: bool)`.
  - `CombatEngine.apply_condition(game, combat, collector, target_id, condition: ActiveCondition) -> ValidationResult`: combat active (`combat_not_active`); target exists and alive (`invalid_target`); then `target.add_condition(condition)` (idempotent) and `ConditionApplied` recorded — even when the condition was already present? NO: idempotent application records nothing new when the type is already present (the state did not change; events record what happened). Returns `ValidationResult.ok()` in both cases.
  - `CombatEngine.remove_condition(game, combat, collector, target_id, condition_type, reason="removed") -> ValidationResult`: same target checks; `target.remove_condition(condition_type)` raising `ValidationError` → the engine catches nothing: absence is a caller bug, so validate first with `target.has_condition` and reject `invalid_action` when absent.

- [ ] **Step 1: Write the failing tests**

```python
def test_apply_condition_records_event_and_state(engine_and_game) -> None:
    ...
```

(Use the test-file's own setup helpers; the test asserts: valid result,
`target.has_condition`, and a `condition_applied` event; re-applying the same
type returns valid, leaves one entry, and records NO second event.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/domain/test_conditions.py -k apply -v`
Expected: FAIL — missing engine methods/events.

- [ ] **Step 3: Implement** (events per the field lists above; engine methods per the contract above).

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/domain/test_conditions.py -v` then `pytest -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/domain/events/events.py src/domain/combat/engine.py tests/domain/test_conditions.py
git commit -m "feat(combat): apply and remove conditions through the engine

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: Attack-roll condition effects

**Files:**
- Modify: `src/domain/rules/actions/attack.py`
- Test: `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Task 1's `effects_for`/`combine`; Task 3's `apply_condition`; R3's existing dodge/hidden logic and `RollMode`.
- Produces: in `AttackResolver.resolve`, before the roll:
  1. attacker effects = `combine` over the attacker's conditions; target effects = same for the target;
  2. mode starts from the R3 dodge/hidden selection, then `_combine_modes` with attacker's `your_attack_rolls` (frightened: only when a board exists AND `source_id` is set AND the source is among `game.living_enemy_ids`/party on the opposing side AND `line_of_sight` holds from attacker to source — Review Focus 5), then with target's `attacks_against_you`;
  3. prone/stunned/paralyzed adjacency: when `attacks_within_5ft_advantage` (target) and the distance is <= 5 ft, the target-side mode is ADVANTAGE (combined per the stacking rule); when the distance is > 5 ft and the target is prone, target-side mode is the prone row's `attacks_against_you` (DISADVANTAGE);
  4. paralyzed auto-crit: target `attacks_within_5ft_auto_crit` AND distance <= 5 ft AND the attack is melee (`weapon.range_ft <= 5`) → the roll is skipped entirely: `hit=True`, `critical=True`, and NO attack roll is consumed from the dice (no d20 spent — deterministic and honest; the `AttackResolved` event still records `roll=0`? NO — the event requires ints; decision: record `roll=0, total=0` with `critical=True` and a reason in the report; the test pins this shape).

- [ ] **Step 1: Write the failing tests** (seeded, using `_action_setup` + `engine.apply_condition`):
  - poisoned attacker → attack rolled with DISADVANTAGE (seed where NORMAL would crit, DISADVANTAGE misses — mirror Task 10's R3 pattern).
  - invisible attacker → ADVANTAGE; blinded attacker → DISADVANTAGE; blinded attacker + invisible target → cancel to NORMAL.
  - paralyzed target within 5 ft melee → auto-crit (`roll=0`, `critical=True`, hit=True), and the dice sequence shows no d20 consumed for the attack (assert via the damage roll that follows being the next consumed roll).
  - prone target adjacent melee → ADVANTAGE; prone target at range with a ranged weapon → DISADVANTAGE.
- [ ] **Step 2: Run to verify they fail** (modes currently NORMAL).
- [ ] **Step 3: Implement** the consultation in `attack.py` (a small `_attack_mode(game, combat, proposal)` helper + the auto-crit branch).
- [ ] **Step 4: Run to verify they pass** — `pytest tests/domain -q`, then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/actions/attack.py tests/domain/test_actions.py
git commit -m "feat(rules): attack rolls respect conditions

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: Check and save condition effects

**Files:**
- Modify: `src/domain/rules/actions/checks_actions.py`, `src/domain/rules/actions/hide.py`
- Test: `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Task 1's table; Task 3's application path.
- Produces:
  - `AbilityCheckResolver.resolve`: mode = combined `your_ability_checks` for the actor; blinded → the check auto-fails when it is sight-based. Sight-basedness: `ability_check` proposals carry no skill tag until R6, so R4's rule: a blinded character's ability_check is NOT auto-failed (the flat check has no sight tag); the SIGHT auto-fail applies only to HIDE (a sight-based act). Documented here; R6 revisits with skills.
  - `HideResolver.validate`: a blinded actor rejects `action_unavailable` ("you cannot see to hide").
  - `SavingThrowResolver.resolve`: when the actor's combined `auto_fail_saves` contains the save's ability, still roll (event shape keeps ints) but force `success=False` regardless of the total (Review Focus 2).

- [ ] **Step 1: Write the failing tests**:
  - poisoned actor's search/check rolled with DISADVANTAGE (seeded).
  - blinded actor's hide rejects `action_unavailable`.
  - paralyzed actor's dexterity save: rolled, `success=False` even when the total >= dc (seed a passing roll and assert success False).
- [ ] **Step 2: Run to verify they fail**.
- [ ] **Step 3: Implement** the three consultation points.
- [ ] **Step 4: Run to verify they pass** (`pytest tests/domain -q`, then `pytest -q`).
- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/actions/checks_actions.py src/domain/rules/actions/hide.py tests/domain/test_actions.py
git commit -m "feat(rules): checks and saves respect conditions

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: Action economy effects — blocks_actions and speed zero

**Files:**
- Modify: `src/domain/rules/actions/protocol.py` (`validate_turn`), `src/domain/combat/engine.py` (`advance_turn` economy build)
- Test: `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Task 1's `blocks_actions`/`speed_zero`; Task 3's application path.
- Produces:
  - `validate_turn` gains, after the alive check: actor has a `blocks_actions` condition → reject `action_unavailable` ("you are incapacitated"). This covers stunned/paralyzed/incapacitated for every resolver at once.
  - `advance_turn`'s economy rebuild: `movement_budget_ft = 0 if speed_zero else actor.speed_ft` (Review Focus 3 — never negative; `ActionEconomy.__post_init__` already rejects negative budgets, so a bug here fails loudly).
  - Dash while speed-zero: `remaining_movement_ft() <= 0` → the existing dash rejection fires naturally — pinned by test, no new code.

- [ ] **Step 1: Write the failing tests**:
  - stunned actor's dodge proposal → `action_unavailable` with the incapacitated reason.
  - restrained actor's next-turn economy budget is 0 (apply restrained, advance to their turn, assert `combat.economy.movement_budget_ft == 0`).
  - restrained actor's dash → `action_unavailable`.
- [ ] **Step 2: Run to verify they fail**.
- [ ] **Step 3: Implement** both consultation points.
- [ ] **Step 4: Run to verify they pass** (`pytest tests/domain -q`, then `pytest -q`).
- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/actions/protocol.py src/domain/combat/engine.py tests/domain/test_actions.py
git commit -m "feat(rules): conditions gate actions and movement

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 7: End-of-turn recovery saves

**Files:**
- Modify: `src/domain/combat/engine.py` (`advance_turn`)
- Test: `tests/domain/test_combat.py`

**Interfaces:**
- Consumes: Task 3's events; Task 5's save auto-fail does NOT apply to recovery saves (recovery is a fresh roll); `CheckResolver.ability_check`.
- Produces: in `advance_turn`, immediately before recording `TurnEnded` for the actor: for each of the actor's conditions with `save_ability` and `save_dc` set (Review Focus 4), roll `ability_check(modifier, dc)`; success → `target.remove_condition(type)` + `ConditionRemoved(reason="recovered")`; failure → condition stays. Either way `RecoverySaveRequested` + `RecoverySaveResolved` are recorded. Conditions without a save spec roll nothing.

- [ ] **Step 1: Write the failing tests** (seeded):
  - poisoned (save ability=CONSTITUTION, dc=11) actor: seed a passing roll → condition gone, events `recovery_save_requested`/`recovery_save_resolved`(success=True)/`condition_removed`(reason="recovered").
  - same setup, seeded failing roll → condition persists, success=False.
  - blinded (no save spec) → no recovery events at end of turn.
- [ ] **Step 2: Run to verify they fail**.
- [ ] **Step 3: Implement** the recovery block in `advance_turn`.
- [ ] **Step 4: Run to verify they pass** (`pytest tests/domain -q`, then `pytest -q`).
- [ ] **Step 5: Commit**

```bash
git add src/domain/combat/engine.py tests/domain/test_combat.py
git commit -m "feat(rules): conditions recover on end-of-turn saves

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 8: Full suite + README row

**Files:**
- Modify: `docs/superpowers/plans/README.md` (new R4 row → Complete)
- Test: whole suite

- [ ] **Step 1: Full suite**: `pytest -q` — PASS, counts reported.
- [ ] **Step 2:** README gains the R4 row marked Complete, linking `2026-10-08-rules-core-r4-conditions.md`, in the established row format.
- [ ] **Step 3: Commit**

```bash
git add docs/superpowers/plans/README.md
git commit -m "docs(plans): mark R4 conditions complete

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Self-Review Checklist (run before execution)

1. **Spec coverage** — §2 model → Task 1-2; §3 table → Task 1; §4 resolution points → Tasks 4-6; §5 application/removal/recovery → Tasks 3, 7; §6 errors/events → Tasks 3; §7 testing → every task's steps; §8 failure modes → Task 3 (idempotence, absence), Task 4 (frightened source), Review Focus 1-5 pinned in Tasks 3, 5, 6, 7, 4.
2. **Placeholder scan** — Task 3/4/5/6/7 test steps name behaviors rather than full code in a few places (deliberate: they build on Task 1-3's pinned helpers); every implementation step names its exact consultation point. No TBD/TODO.
3. **Type consistency** — `ActiveCondition`, `ConditionType`, `effects_for`/`combine` names used identically across tasks; event field names match Task 3's lists.
4. **Review Focus** — idempotence (T3), auto-fail event shape (T5), speed-zero (T6), no-save-spec persistence (T7), frightened source/board (T4).
