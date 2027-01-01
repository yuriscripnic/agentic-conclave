# Restoration and Life Effects — design

Date: 2026-12-31
Programme: Part V - Full SRD 5.2 Completeness, row 34.
Authorities: `CLAUDE.md`, SRD 5.2 (CC-BY-4.0), `docs/rules-coverage.md`, the R9
spell design (`2026-10-16-rules-core-r9-spells-design.md`), the petrified row
(`2026-12-31-petrified-condition-design.md`), and the row-33 effect-modifier
design (`2026-12-31-effect-modifier-layer-design.md`, optional synergy only).

## 1. Scope

Activate the 14 deferred healing / restoration / revival spells:

| Spell | Level | Verb introduced |
|---|---|---|
| `heal`, `mass_heal`, `power_word_heal`, `regenerate` | 6 / 9 / 9 / 7 | extended `heal` (flat, pool, to-max, dice+flat, ends conditions) |
| `lesser_restoration`, `greater_restoration`, `remove_curse` | 2 / 5 / 3 | `restore_condition`, `remove_curse` + `condition_choice` |
| `spare_the_dying` | 0 | `stabilize` |
| `revivify`, `resurrection`, `true_resurrection`, `raise_dead` | 3 / 7 / 9 / 5 | `revive` |
| `false_life`, `aid` | 1 / 2 | `temp_hp`, `hp_bonus` + vitality overlays |

New domain state: temporary HP on the `HitPoints` value object, maximum-HP
increase/decrease and `revive` operations on `Character`, a combat-scoped
`ActiveHitPointBonus` for `aid`, and additive `SpellData`/proposal fields. All
new effects are deterministic (seeded dice only, no LLM in rules) and validated
by the loader against closed vocabularies.

Out of scope: material components (programme-wide non-goal, no component
data), out-of-combat casting (every non-ritual spell resolves inside active
combat, unchanged engine scope), curse/disease/attunement state (no condition
vocabulary exists; `remove_curse` and the disease clauses are pinned no-ops /
deviations), the row-33 modifier layer (not required; optional synergy only,
§7), and class-list completion for the 8 unshipped classes (row 48).

## 2. Vitality model

### 2.1 `HitPoints` (`src/domain/character/vitals.py`)

Additive field with default 0 so every existing construction stays valid:

```python
@dataclass(frozen=True)
class HitPoints:
    current: int
    maximum: int
    temporary: int = 0

    def __post_init__(self) -> None:
        # existing checks + temporary >= 0

    def apply_damage(self, amount: int) -> HitPoints:
        # SRD: temporary HP are lost first, leftover carries to current HP
        absorbed = min(self.temporary, amount)
        remaining = amount - absorbed
        return HitPoints(
            current=max(0, self.current - remaining),
            maximum=self.maximum,
            temporary=self.temporary - absorbed,
        )

    def apply_healing(self, amount: int) -> HitPoints:   # unchanged; keeps temporary
    def with_temporary_hp(self, amount: int) -> HitPoints:
        # non-stacking: temporary = max(self.temporary, amount) (pinned choice)
    def with_maximum_increase(self, amount: int) -> HitPoints:
        # current + amount, maximum + amount, temporary unchanged
    def with_maximum_decrease(self, amount: int) -> HitPoints:
        # maximum = max(1, maximum - amount); current = min(current, new maximum)
```

Temporary HP is independent of `maximum` (it may exceed it). `is_defeated`
stays `current == 0`.

### 2.2 `Character` operations (`src/domain/character/character.py`)

```python
def grant_temporary_hp(self, amount: int) -> None    # amount >= 1; with_temporary_hp
def clear_temporary_hp(self) -> None                 # long-rest reset
def increase_hit_point_maximum(self, amount: int) -> None   # amount >= 1
def decrease_hit_point_maximum(self, amount: int) -> None   # amount >= 1
def revive(self, hit_points: int) -> None
    # requires self._dead and hit_points >= 1; clears _dead (is_marked_dead
    # becomes False) and sets current = min(hit_points, maximum), keeping
    # maximum and temporary as they are
```

### 2.3 Damage application (`src/domain/combat/damage.py`)

`apply_damage_and_drop` reads `temp_before = target.hit_points.temporary`,
`hp_before = target.hit_points.current`, calls `target.apply_damage(applied)`
(which consumes temporary HP first), and computes
`remaining = applied - (temp_before - temp_after) - hp_before` for the
massive-damage check. The drop path (`current == 0`), automatic death-save
failure, and massive damage are unchanged; a hit absorbed entirely by
temporary HP leaves `current` untouched and triggers no drop. The
concentration save still uses `applied` (total damage taken, `applied > 0`).

`DamageApplied` (`src/domain/events/events.py`) gains two additive fields
`temp_hp_before: int = 0` and `temp_hp_after: int = 0`; `to_payload` deletes
both keys when `temp_hp_before == 0` (the `exhaustion_level` pattern), so every
existing payload stays byte-identical.

### 2.4 Persistence (`src/infrastructure/persistence/postgres/mapping.py`)

`_character_document` writes `hit_points.temporary`; `_hit_points_from` reads
`temporary` with a legacy default of 0 (missing key → 0; non-int or negative
still raises as today). Existing round-trip tests stay green.

## 3. Spell data model and loader

`SpellData` additive fields (all defaults empty/0; closed semantics):

```python
# heal
flat_heal: int = 0                 # flat HP restored; 0 = roll dice
flat_heal_per_slot: int = 0        # +flat per slot level above base
heal_dice_bonus: int = 0           # +N added to rolled healing dice
heal_uses_caster_modifier: bool = True  # False = dice + heal_dice_bonus only
heal_to_max: bool = False          # restore current to maximum (no dice/flat)
heal_pool: int = 0                 # shared pool split across named targets
# variable target count: 0 = fixed targets_count; -1 = unbounded (>=1);
# >0 = at most N (>=1)
max_targets: int = 0
# condition ending (ordered; order is the deterministic priority for "one")
ends_conditions: tuple[str, ...] = ()
# revive
revive_hp: int = 0                 # 1 for revivify; 0 = restore to maximum
# temp_hp
temp_hp_die_count: int = 0
temp_hp_die_size: int = 0
temp_hp_bonus: int = 0
temp_hp_per_slot: int = 0
# hp_bonus
hp_bonus: int = 0
hp_bonus_per_slot: int = 0
```

`SPELL_EFFECTS` gains `"restore_condition"`, `"remove_curse"`, `"stabilize"`,
`"revive"`, `"temp_hp"`, `"hp_bonus"`. `"heal"` is extended, not replaced.

Proposal/command (additive):

```python
# src/domain/rules/actions/base.py
SpellCastProposal.condition_choice: str = ""
# src/application/commands.py
SubmitActionCommand.condition_choice: str | None = None
# src/application/game_service.py::_proposal_from threads condition_choice or ""
```

Loader validation (`src/infrastructure/rules/loader.py`):

- `heal` rows must declare **exactly one** healing source: dice
  (`damage_die_count >= 1`, valid `damage_die_size`, non-empty `damage_type`,
  e.g. `"healing"`), `flat_heal > 0`, `heal_pool > 0`, or `heal_to_max = true`.
  Non-dice heal rows require `damage_die_count == 0`, `damage_die_size == 0`,
  `damage_type == ""`, and `scaling = "none"`. `flat_heal_per_slot` requires
  `flat_heal > 0`; `heal_dice_bonus` requires dice; `heal_pool > 0` requires
  `max_targets != 0`. `heal_uses_caster_modifier` is read only on dice rows.
- `ends_conditions` is a list of distinct `ConditionType` values, valid only
  on `heal`, `restore_condition` and `revive`; required non-empty on
  `restore_condition`; rejected on every other effect.
- `restore_condition`: no dice, no damage type, no save fields, no buff/staged
  fields; closed `ends_conditions`; `concentration = false`.
- `remove_curse`: no extra fields; targeted ally.
- `stabilize`: no dice/conditions/extra fields; targeted.
- `revive`: `revive_hp >= 0`; `ends_conditions` optional; targeted;
  `concentration = false`, duration 0.
- `temp_hp`: requires `temp_hp_die_count >= 0` (with a valid die size when
  count > 0), `temp_hp_bonus >= 0`, `temp_hp_per_slot >= 0`, at least one
  positive source; `range_ft == 0` (self-cast), no dice in the damage fields.
- `hp_bonus`: requires `hp_bonus >= 1`, `hp_bonus_per_slot >= 0`,
  `duration_rounds >= 1`, targeted, no save/dice fields.
- `max_targets`: valid only on `heal` and `hp_bonus`; value `-1` or `>= 1`;
  when non-zero `targets_count` must stay 1. Reject `max_targets < -1`.
- Every field above is rejected (`RulesetError`) when set on an effect that
  does not own it.

## 4. Resolver behaviour (`src/domain/rules/actions/spell_cast.py`)

Target checks in `_single_target_geometry_check`: `_heal_target_check`
(unchanged: non-dead same-side creature) is reused for `heal`, `hp_bonus`,
`restore_condition` and `remove_curse`; `stabilize` and `revive` get their own
checks below. `_TARGETED_EFFECTS` gains `restore_condition`, `remove_curse`,
`stabilize`, `revive`, `hp_bonus`; `temp_hp` is self-cast (range 0, target
optional, dispatch uses the actor). Range/LOS/board checks stay the existing
shared block, so dead targets must still sit in `combat.positions` when a
board exists.

**`_variable_target_geometry_check`** (`max_targets != 0`, wired in
`_geometry_check` before the `targets_count > 1` branch): require
`len(target_ids) >= 1`; if `max_targets > 0` require `len <= max_targets`;
reject duplicate ids (`invalid_action` "duplicate target"); validate every
named target with `_single_target_geometry_check` on a replaced proposal
before the slot is spent. `_targets` returns `tuple(proposal.target_ids)` for
these rows and `resolve` loops per target in proposal order.

**`_heal`** (one resolution per target):

1. `heal_to_max`: `amount = maximum - current`; call `heal_and_wake` only when
   `amount > 0`.
2. `flat_heal > 0`: `amount = flat_heal + flat_heal_per_slot * (slot_level -
   spell.level)`; `heal_and_wake(target, combat, collector, amount)`.
3. otherwise dice: `count, size = _damage_dice(spell, slot_level, actor)`;
   `rolled = dice.roll(count, size).total`; `bonus = heal_dice_bonus +
   (caster ability modifier if heal_uses_caster_modifier else 0)`;
   `amount = max(1, rolled + bonus)`; `heal_and_wake`.
4. Then `_end_conditions(collector, target, spell.ends_conditions)`: for each
   listed type the target has, `target.remove_condition(type)` and record
   `ConditionRemoved(character_id=target.id, condition_type=...,
   reason="removed")`. Healing precedes condition removal.

**`mass_heal` pool** (`heal_pool > 0`): `resolve` routes the whole target list
to `_heal_pool` instead of per-target dispatch: `pool = spell.heal_pool`; for
each named target in proposal order, `grant = min(maximum - current, pool)`,
`pool -= grant`, call `heal_and_wake` when `grant > 0`, then end its
`ends_conditions`; a zero grant still ends conditions on that target. The
caster-chosen division is pinned as a documented deviation.

**`_restore_condition`**: `_restore_condition_check` runs inside validation
after target identity, before the slot is spent. If
`proposal.condition_choice` is set it must be in `spell.ends_conditions`
(else `invalid_action` "condition is not removable by this spell") and present
on the target (else `invalid_target` "the target does not have that
condition"); if empty, the first present type in `spell.ends_conditions` order
is chosen, and if none is present reject `invalid_target` "the target has no
removable condition". Resolution ends exactly one condition: `EXHAUSTED`
decrements one track level — record `ConditionRemoved` with the old
`exhaustion_level` and, when the old level > 1, re-apply
`ActiveCondition(type=EXHAUSTED, exhaustion_level=old-1)` and record
`ConditionApplied(source_id=None, exhaustion_level=old-1)`; every other type
is removed with reason `"removed"`. Record
`SpellEffectApplied(kind="restore_condition")`.

**`_remove_curse`**: deterministic no-op on a valid ally; record only
`SpellEffectApplied(kind="remove_curse")` (no curse state exists).

**`_stabilize`** (`spare_the_dying`, effect `stabilize`):
`_stabilize_target_check` requires a non-dead target at 0 HP with a live
`combat.dying` tracker (else `invalid_target`); no side restriction (SRD names
any creature). Resolution deletes `combat.dying[target.id]`, records
`Stabilized(character_id=...)` and `SpellEffectApplied(kind="stabilize")`. A
cantrip spends no slot.

**`_revive`** (effect `revive`): `_revive_target_check` requires
`target.is_dead()` (a dying 0-HP creature is not dead → `invalid_target` "the
target is not dead"); no side restriction. Resolution:
`new_hp = spell.revive_hp if > 0 else target.hit_points.maximum`;
`target.revive(new_hp)`; `combat.dying.pop(target.id, None)`; record
`HealingApplied(character_id, amount=new_hp, hp_before=0, hp_after=new_hp)`
and `SpellEffectApplied(kind="revive")`; then `_end_conditions(collector,
target, spell.ends_conditions)`. The revived character re-enters turn order
(`_dead_ids` no longer lists it), and combat cannot end from a side wipe while
it is alive again.

**`_temp_hp`** (`false_life`, effect `temp_hp`): self-cast; rolls
`temp_hp_die_count` × `temp_hp_die_size` (0 dice allowed), adds
`temp_hp_bonus + temp_hp_per_slot * (slot_level - spell.level)`; if > 0 calls
`actor.grant_temporary_hp(amount)` (keeping the larger existing pool); records
`SpellEffectApplied(kind="temp_hp")`.

**`_hp_bonus`** (`aid`, effect `hp_bonus`): per target, `bonus = hp_bonus +
hp_bonus_per_slot * (slot_level - spell.level)`; if the target already holds
an entry in `combat.hp_bonuses`, first call
`target.decrease_hit_point_maximum(old.bonus)` and drop it (same-spell
replace, no stacking); then `target.increase_hit_point_maximum(bonus)` and
store `ActiveHitPointBonus(spell_id, caster_id=actor.id, bonus,
rounds_remaining=spell.duration_rounds or None)` keyed by target in
`combat.hp_bonuses`; record `SpellEffectApplied(kind="hp_bonus")`.

Engine (`src/domain/combat/state.py`, `src/domain/combat/engine.py`):

```python
@dataclass
class ActiveHitPointBonus:
    spell_id: str
    caster_id: CharacterId
    bonus: int
    rounds_remaining: int | None
# Combat.hp_bonuses: dict[CharacterId, ActiveHitPointBonus] = field(default_factory=dict)
```

In `_roll_recovery_saves`, after the buff tick, the acting character's
`hp_bonuses` entry decrements `rounds_remaining`; at zero call
`decrease_hit_point_maximum(bonus)` and delete the entry. `_end` gains a
`game` first argument (`_end(self, game, combat, collector, winner_side)`;
both call sites in `advance_turn` already have `game`) and reverts every
remaining bonus before recording `CombatEnded`. `GameService.long_rest` calls
`character.clear_temporary_hp()` for each living party member (temp HP end on
a long rest).

## 5. The 14 spell rows (SRD 5.2, CC-BY-4.0)

All rows: `status = "active"`, `concentration = false`, `ritual = false`,
`aoe = ""`, `save_ability = ""`, `save_success = ""`, `condition = ""`
(unless noted). `classes` keep only classes `classes.toml` defines today
(cleric/wizard); row 48 completes the SRD lists.

| `spell_id` | Lvl | Cast | Range | Effect and fields | SRD text pinned |
|---|---|---|---|---|---|
| `heal` | 6 | action | 60 | `heal`; `flat_heal=70`, `flat_heal_per_slot=10`, `scaling="none"`, `ends_conditions=[blinded, charmed, deafened, frightened, paralyzed, poisoned]`, `classes=["cleric"]` | regain 70 HP; upcast +10; ends the six conditions |
| `mass_heal` | 9 | action | 60 | `heal`; `heal_pool=700`, `max_targets=-1`, `scaling="none"`, same six `ends_conditions`, `classes=["cleric"]` | restore up to 700 HP among any number of creatures you can see; ends the six conditions |
| `power_word_heal` | 9 | action | 60 | `heal`; `heal_to_max=true`, `ends_conditions=[charmed, frightened, paralyzed, stunned]`, `classes=["cleric"]` | one creature regains all HP; those four conditions end |
| `regenerate` | 7 | action | 5 | `heal`; dice 4d8, `damage_type="healing"`, `scaling="none"`, `heal_dice_bonus=15`, `heal_uses_caster_modifier=false`, `duration_rounds=4800`, `classes=["cleric"]` | touch; regains 4d8+15 HP; 1-hour riders are deviations (§6) |
| `spare_the_dying` | 0 | action | 15 | `stabilize`; `scaling="cantrip"`, `classes=["cleric"]` | choose a 0-HP non-dead creature in range; it becomes Stable |
| `revivify` | 3 | action | 5 | `revive`; `revive_hp=1`, `classes=["cleric"]` | touch a creature dead within the last minute; revives with 1 HP |
| `resurrection` | 7 | action | 5 | `revive`; `revive_hp=0`, `ends_conditions=[poisoned]`, `classes=["cleric"]` | touch dead creature; returns with all HP; neutralizes poison (1-hour cast modeled as action, §6) |
| `true_resurrection` | 9 | action | 5 | `revive`; `revive_hp=0`, `ends_conditions=[poisoned]`, `classes=["cleric"]` | touch dead creature; revived with all HP; poisons neutralized (1-hour cast modeled as action, §6) |
| `raise_dead` | 5 | action | 5 | `revive`; `revive_hp=1`, `ends_conditions=[poisoned]`, `classes=["cleric"]` | touch dead creature; returns with 1 HP; poisons neutralized (1-hour cast modeled as action; 10-day clause unmodeled, §6) |
| `lesser_restoration` | 2 | bonus_action | 5 | `restore_condition`; `ends_conditions=[blinded, deafened, paralyzed, poisoned]`, `classes=["cleric"]` | touch; end one listed condition |
| `greater_restoration` | 5 | action | 5 | `restore_condition`; `ends_conditions=[exhausted, charmed, petrified]`, `classes=["cleric"]` | touch; remove one exhaustion level, charm, or petrification |
| `remove_curse` | 3 | action | 5 | `remove_curse`; `classes=["cleric", "wizard"]` | touch; all curses end (no curse state: recorded no-op, §6) |
| `aid` | 2 | action | 30 | `hp_bonus`; `max_targets=3`, `hp_bonus=5`, `hp_bonus_per_slot=5`, `duration_rounds=4800`, `classes=["cleric"]` | up to three creatures; max and current HP +5, +5 per slot above 2; 8 hours |
| `false_life` | 1 | action | 0 | `temp_hp`; `temp_hp_die_count=2`, `temp_hp_die_size=4`, `temp_hp_bonus=4`, `temp_hp_per_slot=5`, `duration_rounds=600`, `classes=["wizard"]` | self; gain 2d4+4 temporary HP, +5 per slot above 1; 1 hour |

`scaling="none"` is required on flat/pool/to-max `heal` rows; `regenerate`
keeps `scaling="none"` (its 4d8 never upcasts). `temp_hp` rows use their own
dice fields, so `damage_die_count/size/type` stay 0/0/`""`. `duration_rounds`
on `regenerate`/`false_life` is data-only (no tick); `aid`'s duration drives
the engine tick.

## 6. Documented deviations (row 34 register entries)

Each line is added to the coverage report's `_DEVIATIONS` tuple and the
`tests/docs/test_rules_coverage.py` `DEVIATIONS` substrings (Task 6):

- `mass_heal`'s 700-point pool is allocated to the named targets in proposal
  order up to each target's missing Hit Points; the caster's chosen division
  is not modeled.
- `power_word_heal`'s Prone reaction stand-up is not modeled; the target
  stays Prone.
- `aid` targets are restricted to the caster's side, and its 8-hour bonus is
  combat-scoped: it ends when combat ends or after its duration ticks out.
- `regenerate`'s one-hour riders (advantage on saves to avoid/end the six
  conditions, the first drop to 0 becoming 1, and instant-death negation) are
  not modeled; only the 4d8+15 immediate healing ships.
- `revivify`, `resurrection` and `true_resurrection` ignore the
  time-since-death limits and the old-age and missing-body clauses; a dead
  target on the board is revivable regardless of elapsed rounds.
- `resurrection`'s -4 penalty to D20 Tests and its long-rest decay are not
  modeled; `true_resurrection` has no replacement-body clause.
- `raise_dead`'s one-hour casting time is modeled as an action and its
  ten-day limit and willingness clause are not modeled; its poison
  neutralization is the `poisoned` end only.
- `resurrection`'s and `true_resurrection`'s one-hour casting times are
  modeled as actions (like `prayer_of_healing`'s 10-minute cast).
- `resurrection` and `true_resurrection` have no disease, magical-contagion
  or curse vocabulary: only `poisoned` is ended on revival.
- `remove_curse` succeeds as a recorded no-op: the engine has no curse,
  cursed-item or attunement state.
- `greater_restoration` has no Hit-Point-maximum-reduction vocabulary: it
  removes one exhaustion level, `charmed`, or `petrified`.
- `lesser_restoration` and `greater_restoration` end one condition per cast;
  without a `condition_choice` the first present condition in the row's
  `ends_conditions` order is ended, and a cast with no removable condition is
  rejected before the slot is spent.
- `false_life`'s 1-hour duration is not ticked; temporary Hit Points persist
  until consumed or a long rest, and the SRD keep-or-replace choice is pinned
  to keeping the larger pool.
- Revive spells clear the dead marker and restore HP, but do not reverse XP
  already awarded at death.
- `spells.toml` rows list only the shipped cleric/wizard classes until the
  class framework (row 48) completes the SRD class lists.
- Material components (diamonds, prayer wheel, white cloth, alcohol) are
  out of scope programme-wide; no component data exists.

## 7. Synergy, events, testing, coverage

**Optional row-33 synergy (not required).** If the effect-modifier layer has
landed, `aid`'s bonus and `regenerate`'s riders could later migrate to
`ActiveEffect`/`EffectModifiers`, and `_heal` is the healing call site where
`beacon_of_hope`'s `healing_maximized` hook (row 33) would apply. Row 34
imports nothing from `domain.rules.effects` and passes all tests on the
committed interfaces.

**Events.** No new event classes. Reuse `Stabilized`, `HealingApplied`,
`ConditionRemoved`, `ConditionApplied`, `SpellEffectApplied` (kinds
`stabilize`, `revive`, `restore_condition`, `remove_curse`, `temp_hp`,
`hp_bonus`); add the two optional temp fields to `DamageApplied` only.

**Testing.** Focused domain tests (`test_vitals.py`, `test_character.py`,
`test_damage.py`, `test_events.py`, `test_spell_cast.py`, `test_combat.py`),
loader tests (`test_ruleset_loader.py`), service tests
(`test_game_service.py`), persistence round-trip (`test_postgres_mapping.py`),
and conformance cases (`tests/conformance/test_spell_conformance.py`). Seeds
pin every dice stream (`regenerate` 4d8, `false_life` 2d4). No LLM involved.

**Coverage counts (Task 6; adjust to the regenerated report).** 14 rows move
deferred → active from the 84 active / 201 deferred base after row 33
(**expected ~98 active / 187 deferred** of 285; verify against the regenerated
report). Buckets: `"effect is not in implemented vocabulary"` shrinks by the
non-bucket activations; `"flat no-dice healing is not in implemented
vocabulary"` and `"max-HP or temporary-HP change is not in implemented
vocabulary"` disappear. The conformance split assertion and
the `DEFERRED_BUCKETS` map change in lockstep, and `docs/rules-coverage.md`
regenerates byte-for-byte with the new deviation lines.
