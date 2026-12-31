# Petrified Condition — design

Date: 2026-12-31
Programme: Part V - Full SRD 5.2 Completeness, row 32.
Authorities: `CLAUDE.md`, SRD 5.2 (CC-BY-4.0), `docs/rules-coverage.md`,
`2026-10-19-conditions-completion-design.md` (the R4/R27 condition pattern),
`2026-10-16-rules-core-r9-spells-design.md` (spell data/resolver pattern).

## 1. Scope

Ship the last SRD 5.2 condition and the foundational damage layer it needs:

- `ConditionType.PETRIFIED` with the full mechanical SRD 5.2 row.
- A damage-type resistance/immunity layer: damage types become a closed
  vocabulary; `apply_damage_and_drop` halves (resistance) or nulls (immunity)
  typed damage before any HP loss, and `DamageApplied` records the type.
- Condition immunity: an immune target silently ignores a condition
  application (successful no-op, no `ConditionApplied`, no stored row).
- A staged-save condition tracker (repeated end-of-turn saves that commit a
  final condition) and its first consumer `flesh_to_stone` (the SRD petrifying
  spell), whose intermediate condition is `restrained` and final condition is
  `petrified`.

Out of scope: `greater_restoration`/`remove_curse` (row 34 adds condition
removal), petrifying monster statblocks, temporary-HP or max-HP machinery.

## 2. Damage types and resistance

New module `src/domain/rules/damage.py`:

```python
DAMAGE_TYPES: frozenset[str] = frozenset({
    "acid", "bludgeoning", "cold", "fire", "force", "lightning",
    "necrotic", "piercing", "poison", "psychic", "radiant", "slashing",
    "thunder",
})

def resisted_amount(amount: int, damage_type: str | None,
                    *, resistances: frozenset[str],
                    immunities: frozenset[str]) -> int:
    """SRD 5.2 resistance (halve, round down) / immunity (zero)."""
```

- An absent/empty/unknown type is unaffected (`amount` unchanged).
- Immunity is checked before resistance.
- Rounding is down (`amount // 2`), matching the SRD "round down" rule.

`ConditionEffects` gains three additive fields (defaults empty frozensets):

```python
damage_resistances: frozenset[str] = field(default_factory=frozenset)
damage_immunities: frozenset[str] = field(default_factory=frozenset)
condition_immunities: frozenset[ConditionType] = field(default_factory=frozenset)
```

`combine(rows)` unions all three across active condition rows.
`EFFECTS[PETRIFIED]` sets:

```python
ConditionEffects(
    attacks_against_you=RollMode.ADVANTAGE,
    auto_fail_saves=frozenset({AbilityType.STRENGTH, AbilityType.DEXTERITY}),
    speed_zero=True,
    blocks_actions=True,                      # Incapacitated
    damage_resistances=DAMAGE_TYPES,          # Resistance to all damage
    condition_immunities=frozenset({ConditionType.POISONED}),
)
```

## 3. Damage application

`src/domain/combat/damage.py`:

```python
def apply_damage_and_drop(
    game, combat, collector, target, damage, dice,
    is_critical: bool = False,
    *, damage_type: str | None = None,
) -> None:
```

- The effective amount is derived once at entry with `effects_for(target)`
  and `resisted_amount(damage, damage_type, ...)`.
- `DamageApplied` records `amount=applied` and a new additive field
  `damage_type: str = ""`; `hp_before`/`hp_after`, the massive-damage check,
  the automatic-death-save path and the concentration save DC all use
  `applied` (zero damage never forces a concentration save or drop path).
- Existing callers pass their type: weapon attacks (`weapon.damage_type`),
  spell attack/save/auto damage and AoE resolution (`spell.damage_type`).
  Callers that conceptually deal untyped damage (test helpers, fall damage)
  keep the default and behave exactly as before.
- `DamageApplied` in `src/domain/events/events.py` gains the field with default
  `""` so existing constructions remain valid.

## 4. Condition immunity

`src/domain/combat/conditions.py::apply_condition`: after the target lookup
and before duplicate handling, if `condition.type` is in
`effects_for(target).condition_immunities`, return `ValidationResult.ok()`
without storing the condition and without recording `ConditionApplied` — an
immune creature is simply unaffected. The application still consumes the
caller's slot/save as normal (the spell was cast).

## 5. Staged-save conditions

`Combat` gains `staged_conditions: dict[CharacterId, StagedCondition]`, with
(in `src/domain/combat/state.py`):

```python
@dataclass
class StagedCondition:
    spell_id: str
    caster_id: CharacterId
    condition: ConditionType          # final condition (PETRIFIED)
    initial_condition: ConditionType  # intermediate condition (RESTRAINED)
    save_ability: AbilityType
    save_dc: int
    failures_to_commit: int
    successes_to_end: int
    failures: int = 0
    successes: int = 0
```

Engine behaviour (the end-of-turn hook in `CombatEngine._roll_recovery_saves`,
before the ordinary condition-recovery loop, one fresh save per staged entry,
seeded through the same `self._checks` as recovery saves):

1. Roll an ability check for `save_ability` vs `save_dc` (a *fresh* roll: no
   condition auto-fail or roll-mode modifier carried over, same ruling as R4
   recovery saves).
2. Success: `successes += 1`; failure: `failures += 1`. Record a
   `RecoverySaveRequested`/`RecoverySaveResolved` pair (condition_type =
   the staged entry's final condition value) so event history shows the roll.
3. `successes >= successes_to_end`: remove the initial condition (reason
   `"recovered"`), delete the tracker.
4. `failures >= failures_to_commit`: remove the initial condition, apply the
   final condition through `apply_condition` with `source_id = caster_id`,
   no save ability/DC and no duration cap (it persists until removed by a
   future restoration spell or effect), delete the tracker, and record
   `SpellEffectApplied(character_id, spell_id, kind="condition")`.
5. When the caster's concentration ends (any break path), any tracker whose
   `caster_id` is that caster and whose final condition has not yet been
   committed is deleted and its initial condition removed with reason
   `"removed"`; an already-committed petrified condition stays.

The staged spell's `restrained` carries no `save_ability` / `save_dc` of its
own — only the tracker does — so the generic recovery loop does not roll it.

## 6. `flesh_to_stone` spell row

New closed effect value `"staged_condition"` in `SPELL_EFFECTS`, and
`SpellData` gains additive fields:

```python
initial_condition: str = ""       # staged_condition only
stage_fail_threshold: int = 0     # staged_condition only (e.g. 3)
stage_success_threshold: int = 0  # staged_condition only (e.g. 3)
```

Loader validation: `staged_condition` rows require `condition`,
`initial_condition` (both valid `ConditionType` values, distinct), positive
`stage_fail_threshold` and `stage_success_threshold`, a `save_ability`, a
positive `duration_rounds`, and no damage dice; other effects reject non-empty
staged fields.

`spells.toml` row (SRD 5.2, CC-BY-4.0):

```toml
spell_id = "flesh_to_stone"
name = "Flesh to Stone"
level = 6
classes = ["wizard"]
casting_time = "action"
range_ft = 60
aoe = ""
concentration = true
ritual = false
effect = "staged_condition"
condition = "petrified"
initial_condition = "restrained"
stage_fail_threshold = 3
stage_success_threshold = 3
save_ability = "con"
save_success = "none"
duration_rounds = 10
status = "active"
```

Resolution: on a successful initial save the spell ends with no effect
(document: the SRD's speed-0-until-next-turn rider is not modeled); on a
failed save the target gains `restrained` and a `StagedCondition` tracker is
stored. The spell spends the slot and starts concentration as usual.

## 7. Documentation / conformance

- Coverage report: conditions implemented 15 of 15; the `petrified` deviation
  line is removed; `flesh_to_stone` moves from deferred to active (57 active,
  228 deferred); the "transformation or terrain change" bucket drops 14 → 13.
- New documented deviations: petrified's narrative clauses (weight ×10,
  aging stops) have no mechanical substrate; `flesh_to_stone`'s initial-save
  speed-0 rider and the Magic-action retry clause are not modeled — a staged
  target gets one end-of-turn save per turn and a committed petrification
  persists until removed.
- The conformance suite adds seeded cases for resistance (half/immune),
  condition immunity, and the staged-save progression.

