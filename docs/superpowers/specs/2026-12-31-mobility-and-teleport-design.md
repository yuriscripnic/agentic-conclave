# Mobility and Teleport — design

Date: 2026-12-31
Programme: Part V - Full SRD 5.2 Completeness, row 36.
Authorities: `CLAUDE.md`, SRD 5.2 (CC-BY-4.0), `docs/rules-coverage.md`, the R9
spell design (`2026-10-16-rules-core-r9-spells-design.md`), the R1 grid design,
and the row-33 effect-modifier design (`2026-12-31-effect-modifier-layer-design.md`).
Rows 33-35 are complete at execution time; this plan builds on their effect
store (`Combat.effects`, `ActiveEffect`, `EffectModifiers`, `EFFECT_KINDS`,
`save_buff`, `remove_effect_conditions`) and never re-invents it.

## 1. Scope

Activate the 11 deferred mobility/teleport spells:

| Spell | Lvl | Cast | Verb / kind | Contract pinned here |
|---|---|---|---|---|
| `fly` | 3 | action | `buff` / `fly` | touch ally: fly speed 60 ft (+20/slot above 3), concentration 10 min |
| `levitate` | 2 | action | `save_buff` / `levitate` | one creature within 60 ft: CON save; failure suspended (speed 0), concentration 10 min |
| `spider_climb` | 2 | action | `buff` / `spider_climb` | touch ally: climb mode, climb speed = walking speed, concentration 1 h |
| `misty_step` | 2 | bonus action | `teleport` | self; destination unoccupied and seen, within 30 ft |
| `dimension_door` | 4 | action | `teleport` | self + optional willing ally within 5 ft; destination within 500 ft |
| `blink` | 3 | action | `buff` / `blink` | self; 1 min; d6 at end of each turn: 4-6 vanish, return within 10 ft next turn/expiry |
| `reverse_gravity` | 7 | action | `aoe_save_buff` / `reverse_gravity` | cylinder(50) within 100 ft: DEX save; failure suspended (speed 0), concentration 1 min |
| `telekinesis` | 5 | action | `telekinesis` | one creature within 60 ft: STR save; failure pushed 30 ft away + RESTRAINED, concentration 10 min |
| `floating_disk` | 1 | action (ritual) | `utility` | created-disk outcome marker; 1 h |
| `knock` | 2 | action | `utility` | unlock outcome marker; 60 ft |
| `rope_trick` | 2 | action | `utility` | extradimensional-space outcome marker; touch; 1 h |

New vocabulary: three `SPELL_EFFECTS` verbs (`teleport`, `telekinesis`,
`aoe_save_buff`), two additive `EffectModifiers` fields (`movement_modes`,
`speed_zero`), six effect kinds (`fly`, `spider_climb`, `levitate`,
`reverse_gravity`, `telekinesis`, `blink`), four additive `SpellData` fields
(`teleport_range_ft`, `teleport_carries_ally`, `teleport_requires_sight`,
`buff_value_per_slot`), one proposal field (`destination`), one combat stop
(`Combat.vanished`), and three events (`Teleported`, `BlinkRolled`,
`BlinkReturned`).

Out of scope: a vertical axis, altitudes, falling damage, difficult terrain,
object/lock/door entities, extradimensional spaces, planar travel, the
repeated per-turn telekinesis action, upcast extra targets for
`spider_climb`, willing-target save waivers, unshipped class lists (row 48),
and material components (programme-wide non-goal).

## 2. Engine rulings (the questions this row must answer)

### 2.1 Non-walking movement on the 2D grid

`EffectModifiers` gains additive fields `movement_modes: frozenset[str] =
frozenset()` and `speed_zero: bool = False`; `combine_modifiers` unions
`movement_modes` and ORs `speed_zero`. Closed token set:
`MOVEMENT_MODES = frozenset({"walk", "fly", "climb", "levitate"})`.

New domain-pure module `src/domain/rules/mobility.py` exposes:

```python
MOVEMENT_MODES = frozenset({"walk", "fly", "climb", "levitate"})
def movement_modes(combat, character_id) -> frozenset[str]
    # {"walk"} unless the character's condition effects set speed_zero;
    # union every active effect's modifiers.movement_modes
def effective_speed_ft(combat, character) -> int
    # 0 if condition effects speed_zero or modifiers.speed_zero;
    # walk = character.speed_ft, doubled by haste, plus speed_bonus;
    # if an active "fly" effect exists: fly = its ActiveEffect.value
    #   (max if several), doubled by haste, plus speed_bonus; max(walk, fly)
def blink_return_square(combat, origin: Square, *, diagonal_rule="5_10_5") -> Square | None
    # origin if in bounds, not a wall, unoccupied; else the unoccupied,
    # non-wall in-bounds square within 10 ft minimising
    # (distance_ft(origin, square), square); else nearest anywhere;
    # None if no unoccupied square exists
def teleport_destination_error(combat, actor_id, destination, *,
    max_range_ft, requires_sight, diagonal_rule="5_10_5") -> tuple[str, str] | None
    # (reason, error_code) or None (rules in §2.2)
def carried_landing_square(combat, destination, *, moving: frozenset, diagonal_rule="5_10_5") -> Square | None
    # first unoccupied non-wall in-bounds square (Square sort order) within
    # 5 ft of destination, treating every id in ``moving`` as vacating and
    # destination as occupied by the caster; None if none
```

`CombatEngine.advance_turn` and `DashResolver._apply` both replace their
inline speed arithmetic with `effective_speed_ft(combat, character)` (single
consult site; honouring condition `speed_zero`, haste doubling, flat speed
bonus, and fly speed). `MoveResolver.validate` additionally rejects a mover
whose `movement_modes(combat, actor_id)` is empty (`action_unavailable`,
"has no movement mode"); the destination/cost rules stay the existing
transport-independent straight-line grid rules. Flight, climb and levitation
license the same 2D MoveResolver moves as walking and never bypass walls or
occupied squares (no vertical axis; §6). `spider_climb`'s climb speed equals
walking speed, so it changes no budget; it declares the `climb` mode.
`levitate` and `reverse_gravity` set `speed_zero=True` so their victims cannot
self-propel (fly's own speed is lost while `speed_zero` holds).
`fly` stores its speed in `ActiveEffect.value = buff_value +
buff_value_per_slot * (slot_level - spell.level)` (60 base, +20 per slot
above 3).

### 2.2 Teleport

`SpellCastProposal` gains `destination: Square | None = None`; parsed from
`SubmitActionCommand.destination: tuple[int, int] | None = None` in
`GameService._proposal_from`, and `ActionRequest.destination` in the API DTO.
`SpellData` gains `teleport_range_ft: int = 0`,
`teleport_carries_ally: bool = False`, `teleport_requires_sight: bool = True`.

Teleport validation (`_teleport_geometry_check`, before slot spend, in order):
1. the battle map exists and the actor is in `combat.positions`;
2. `destination` is present (`invalid_action` "teleport needs a destination");
3. `teleport_destination_error`:
   - destination in bounds (`invalid_action` "destination is outside the battle map");
   - not a wall (`invalid_action` "destination is a wall");
   - unoccupied by any character (`invalid_target` "destination is occupied");
   - different from the actor's current square (`invalid_action` "destination is your current square");
   - straight-line `distance_ft(actor_square, destination)` <=
     `teleport_range_ft` (`invalid_target` "destination is out of range");
   - when `teleport_requires_sight`: `line_of_sight(board, actor_square,
     destination)` (`invalid_target` "no line of sight to destination");
4. carried ally: only when `teleport_carries_ally`; `proposal.target_id` may
   be None (caster alone). When set, the target must exist, not be the actor,
   be on the actor's side, be alive and not defeated, be in
   `combat.positions`, and be within 5 ft of the actor (`invalid_target`);
   `carried_landing_square(combat, destination, moving={actor, ally})` must
   exist (`invalid_target` "no room for the carried creature"). A row without
   `teleport_carries_ally` rejects a non-None target_id (`invalid_action`).

Resolution sets `combat.positions` directly and records one `Teleported`
per mover (caster first, carried ally second). Teleport is NOT a
`MoveResolver` move: it spends no movement, never calls
`_trigger_opportunity_attacks`, checks no path/walls/occupancy between
squares, does not alter `hidden`/`disengaging`, and costs the normal action
(misty step: bonus action) and slot. `misty_step` has `range_ft = 0`,
`teleport_requires_sight = true`, `teleport_carries_ally = false`;
`dimension_door` has `range_ft = 500`, `teleport_range_ft = 500`,
`teleport_requires_sight = false` (described/visualised destinations are
restricted to board squares), `teleport_carries_ally = true`.

### 2.3 Concentration and durations

Durations are stored in rounds (10 min = 100, 1 h = 600, 1 min = 10). Row-33
lifecycle is reused unchanged: concentration effects carry `concentration=True`
and `rounds_remaining=None` (the field is data for the SRD cap); breaking
concentration calls `remove_effects_of_caster` and strips granted conditions
via `remove_effect_conditions`. Concentration rows here: `fly` (100),
`levitate` (100), `spider_climb` (600), `reverse_gravity` (10),
`telekinesis` (100). Non-concentration `blink` (10) ticks
`rounds_remaining` at the end of the target's turn like any row-33 buff.
`misty_step`/`dimension_door`/`knock` are instantaneous (0); `floating_disk`
and `rope_trick` carry 600 as data only (no world simulation).

### 2.4 Blink and the Ethereal state

`Combat.vanished: dict[CharacterId, Square] = field(default_factory=dict)`
maps a vanished character to the square they vanished from. `blink` is a
self-range `buff` row (so row-33 validation/dispatch stores
`ActiveEffect(kind="blink", rounds_remaining=10)`).

Engine hooks (`src/domain/combat/engine.py`):
- `_roll_recovery_saves`, after the condition recovery loop and BEFORE
  `tick_duration_effects`, calls `_roll_blink(game, combat, collector,
  actor_id)`: if the actor holds a `blink` effect and is not vanished, roll
  1d6 (seeded); `vanished = roll >= 4`; record
  `BlinkRolled(character_id, roll, vanished)`; when vanished and the actor
  has a position, store `combat.vanished[actor_id] = combat.positions[actor_id]`
  (no position: record `vanished=False`). After `tick_duration_effects`, if an
  expired effect's kind is `"blink"` and the actor is vanished, call
  `_return_from_blink`.
- `advance_turn`, when seating `candidate` (after `turn_index` is set, before
  `clear_turn_effects`/`TurnStarted`), if `candidate in combat.vanished`,
  call `_return_from_blink`.
- `_return_from_blink(game, combat, collector, character_id)`:
  `blink_return_square(combat, origin)`; when it returns a square, set
  `combat.positions[character_id]`, delete the `combat.vanished` entry, and
  record `BlinkReturned(character_id, to_square)`. No square: stay vanished.

Ethereal untargetability (one guard per site): `AttackResolver.validate`
rejects a vanished attacker or target (`invalid_target`); `SpellCastResolver`
rejects a vanished actor casting a targeted effect or AoE (`invalid_action`,
"you are on the Ethereal Plane") and rejects a vanished target in
`_identity_check`, `_bless_target_check`, `_heal_target_check`; `_aoe_affected`
skips vanished creatures; `MoveResolver._trigger_opportunity_attacks` skips a
vanished mover and vanished enemies. A vanished character may still move on
the grid (positions update; no OA triggers) and take non-targeting actions.
Concentration is not involved (blink is non-concentration).

### 2.5 Reverse gravity

`aoe_save_buff` reuses the existing AoE pipeline: `_aoe_geometry_check`
(origin in bounds, within `range_ft`, line of effect, cylinder anchor on the
proposal origin/target square as today), `_aoe_squares` (`cylinder(50)`),
`_aoe_affected` (everyone but the caster, dead and vanished excluded). Each
affected creature rolls a DEX save via `_target_save` (records
`SpellSaveResolved`; effect save modifiers and bless apply). On failure add
`ActiveEffect(spell_id, caster_id, target_id, kind="reverse_gravity",
modifiers=EFFECT_KINDS["reverse_gravity"], concentration=True)` and record
`SpellEffectApplied(kind="buff")`; on success nothing. Concentration starts
through the normal `resolve` path (`targets_for_concentration=()`); a break
removes the effect (`speed_zero`) from every affected target.

### 2.6 Telekinesis

`telekinesis` is a dedicated verb (targeted enemy, shared identity/range/LOS
geometry). Resolution (`_telekinesis`): the target rolls a Strength saving
throw against the spell DC via `_target_save` (SRD 5.2's creature clause).
On failure: push the target up to 30 ft directly away from the caster using
the shared `_push` helper extended with `max_feet: int = 10`
(`TELEKINESIS_MOVE_FT = 30`; deterministic collision-clipped ray, records
`Moved`), then store `ActiveEffect(kind="telekinesis", concentration=True,
modifiers=EFFECT_KINDS["telekinesis"])` on the target, apply the RESTRAINED
condition through `apply_condition` (`ActiveCondition(type=RESTRAINED,
source_id=actor.id)`, records `ConditionApplied`), and record
`SpellEffectApplied(kind="telekinesis")`. On success nothing happens. A
concentration break removes the effect and, for `telekinesis` effects,
`remove_effect_conditions` strips RESTRAINED only when its `source_id` equals
the effect's caster id (`RESTRAINED_KINDS = frozenset({"telekinesis"})`).

Checks/contests answer: the SRD 5.2 creature clause is a Strength saving
throw, resolved through the shared `_target_save`/`CheckResolver.saving_throw`
path (not a contest). The carried-object clause would be a spellcasting-ability
check contested by the bearer's Strength check via
`CheckResolver.contest(caster_spellcasting_mod, bearer_strength_mod)`, but the
engine has no object entities, so it is unreachable and documented (§6).
Per-turn re-contest/switch-target is not modeled (§6).

### 2.7 Created objects and locks (utility outcomes)

`floating_disk`, `rope_trick` and `knock` use the existing `utility` effect
verb: no object, extradimensional space, lock, door or sound entity is
invented. `_single_target_geometry_check` gains an early return for
`spell.effect == "utility" and proposal.target_id is None` (no target, LOS or
board required; range/duration are data-only). `_utility` records
`SpellEffectApplied(kind="utility")` on the caster. Knock therefore has no
lock target model: it is a deterministic recorded unlock outcome; its
nonmagical/Arcane Lock clauses and 300-ft sound are deviations (§6).

## 3. Data model

```python
# src/domain/rules/effects.py (additive)
class EffectModifiers:
    movement_modes: frozenset[str] = frozenset()
    speed_zero: bool = False
# combine_modifiers: movement_modes union, speed_zero any()
EFFECT_KINDS.update({
    "fly": EffectModifiers(movement_modes=frozenset({"fly"})),
    "spider_climb": EffectModifiers(movement_modes=frozenset({"climb"})),
    "levitate": EffectModifiers(movement_modes=frozenset({"levitate"}), speed_zero=True),
    "reverse_gravity": EffectModifiers(speed_zero=True),
    "telekinesis": EffectModifiers(),
    "blink": EffectModifiers(),
})
RESTRAINED_KINDS: frozenset[str] = frozenset({"telekinesis"})

# src/domain/combat/state.py
Combat.vanished: dict[CharacterId, Square] = field(default_factory=dict)

# src/domain/rules/spells.py
SPELL_EFFECTS |= {"teleport", "telekinesis", "aoe_save_buff"}
SpellData fields (additive):
    teleport_range_ft: int = 0
    teleport_carries_ally: bool = False
    teleport_requires_sight: bool = True
    buff_value_per_slot: int = 0
# __post_init__: teleport_range_ft >= 0, buff_value_per_slot >= 0

# src/domain/rules/actions/base.py
SpellCastProposal.destination: Square | None = None
# src/application/commands.py
SubmitActionCommand.destination: tuple[int, int] | None = None
# src/application/game_service.py
#   proposal destination = Square(*command.destination) when given
# src/interfaces/api/app.py
#   ActionRequest.destination: list[int] | None = None (threaded to the command)

# src/domain/events/events.py (past-tense events)
Teleported(character_id, spell_id, from_square: Square, to_square: Square)
BlinkRolled(character_id, roll: int, vanished: bool)
BlinkReturned(character_id, to_square: Square)
```

New module `src/domain/rules/mobility.py` holds `MOVEMENT_MODES`,
`TELEKINESIS_MOVE_FT = 30`, and the five pure helpers of §2.1 (no state, no
dice, domain-pure). `remove_effect_conditions` (concentration.py) handles
both `INVISIBILITY_KINDS` (existing) and `RESTRAINED_KINDS` (remove the
target's RESTRAINED condition only when its `source_id == effect.caster_id`;
record `ConditionRemoved(reason="removed")`).

Loader validation (`src/infrastructure/rules/loader.py`): `SPELL_EFFECTS`
closed-set; `_SAVE_EFFECTS` adds `"aoe_save_buff"` and `"telekinesis"`,
`_CONDITION_EFFECTS` unchanged (neither carries a condition field).
`_buff_kind` requires a valid `EFFECT_KINDS` key on `buff`, `save_buff`
(row 33) and `aoe_save_buff` rows and rejects it elsewhere; `_buff_value`
likewise accepts those three effects; `buff_value_per_slot` is a non-negative
int valid only on those three effects. `aoe_save_buff` requires a non-empty
`aoe`, `concentration = true`, `duration_rounds >= 1`, `save_ability`,
`save_success` in `SAVE_SUCCESSES`, and `buff_kind`; no damage dice/type/bonus.
`telekinesis` requires `range_ft >= 1`, empty `aoe`, `concentration = true`,
`duration_rounds >= 1`, `save_ability = "str"`, `save_success = "none"`, and
`targets_count = 1`. `teleport` requires `teleport_range_ft >= 1`, empty
`aoe`, `concentration = false`, `duration_rounds = 0`, no dice/save/condition/
buff fields; `teleport_carries_ally`/`teleport_requires_sight` and
`teleport_range_ft` are rejected on every other effect (presence in the TOML
row for the booleans). `utility` rows keep their existing validation; no new
field is added. Every new field is rejected when set on an effect that does
not own it (`RulesetError`).

## 4. Resolver contracts and events

- `_dispatch_effect` gains `teleport` -> `_teleport(game, combat, collector,
  actor, spell, proposal)`, `telekinesis` -> `_telekinesis(game, combat,
  collector, actor, target, spell)`, `aoe_save_buff` -> `_aoe_save_buff(game,
  combat, collector, actor, spell, proposal, squares)`; `resolve` routes
  `aoe_save_buff` through the shared `_aoe_squares`/`_aoe_affected` branch
  beside `aoe_save_damage`. `_TARGETED_EFFECTS` adds `telekinesis` (NOT
  `teleport`; its target_id is the optional carried ally). `_targets` returns
  `(proposal.target_id,)` for `teleport` when an ally is named, else `()`.
- `save_buff` (row 33) resolves `levitate`: on a failed CON save store
  `ActiveEffect(kind="levitate", modifiers=EFFECT_KINDS["levitate"],
  concentration=True)` and record `SpellEffectApplied(kind="buff")`; the
  row-33 path is reused unchanged.
- `_apply_buff` computes `value = spell.buff_value + spell.buff_value_per_slot
  * (proposal.slot_level - spell.level)` (no change when per-slot is 0).
- `_push` gains `max_feet: int = 10` and iterates `1..max_feet // 5`
  (thunderwave's default 10 ft is byte-identical).
- Events: `SpellCast`/`SlotSpent` unchanged; `Teleported` per teleport mover;
  `BlinkRolled` each rolled end-of-turn; `BlinkReturned` on every return;
  `SpellSaveResolved` for telekinesis/reverse gravity; `Moved` for the
  telekinesis push; `ConditionApplied`/`ConditionRemoved` for RESTRAINED;
  `SpellEffectApplied(kind="buff")` for levitate/reverse_gravity,
  `kind="telekinesis"` for telekinesis, `kind="utility"` for the three
  utility rows, and row 33's `kind="buff"` for fly/spider_climb/blink.
- `AttackResolver`, `SpellCastResolver`, `MoveResolver`, `engine.advance_turn`
  and `DashResolver` are the only touched existing consult sites (§2.1-§2.4).

## 5. The 11 spell rows (SRD 5.2, CC-BY-4.0)

All rows: `status = "active"`, `scaling = "none"`, empty damage fields
(`damage_die_count/size 0`, `damage_type ""`), `classes = ["wizard"]` (the
only shipped class listing these; row 48 completes SRD lists), `aoe = ""`,
`condition = ""` unless noted. `save_success = ""` unless noted.

| `spell_id` | Lvl | casting_time | range_ft | aoe | conc | dur | effect & fields |
|---|---|---|---|---|---|---|---|
| `fly` | 3 | action | 5 | "" | true | 100 | `buff`; `buff_kind="fly"`, `buff_value=60`, `buff_value_per_slot=20` |
| `levitate` | 2 | action | 60 | "" | true | 100 | `save_buff`; `save_ability="con"`, `save_success="none"`, `buff_kind="levitate"`, `targets_count=1` |
| `spider_climb` | 2 | action | 5 | "" | true | 600 | `buff`; `buff_kind="spider_climb"` |
| `misty_step` | 2 | bonus_action | 0 | "" | false | 0 | `teleport`; `teleport_range_ft=30`, `teleport_requires_sight=true`, `teleport_carries_ally=false` |
| `dimension_door` | 4 | action | 500 | "" | false | 0 | `teleport`; `teleport_range_ft=500`, `teleport_requires_sight=false`, `teleport_carries_ally=true` |
| `blink` | 3 | action | 0 | "" | false | 10 | `buff`; `buff_kind="blink"` |
| `reverse_gravity` | 7 | action | 100 | `cylinder(50)` | true | 10 | `aoe_save_buff`; `save_ability="dex"`, `save_success="none"`, `buff_kind="reverse_gravity"` |
| `telekinesis` | 5 | action | 60 | "" | true | 100 | `telekinesis`; `save_ability="str"`, `save_success="none"` |
| `floating_disk` | 1 | action | 30 | "" | false | 600 | `utility`; `ritual=true` |
| `knock` | 2 | action | 60 | "" | false | 0 | `utility` |
| `rope_trick` | 2 | action | 5 | "" | false | 600 | `utility` |

`ritual = false` on every row except `floating_disk` (SRD 5.2 ritual tag;
cast in combat as an action through the normal path; no out-of-combat
model). `fly` upcast raises the fly speed by 20 ft per slot above 3;
`spider_climb`'s "+1 target per slot above 2" is a deviation (§6).

## 6. Documented deviations (register entries)

Added to the coverage report `_DEVIATIONS` tuple and the
`tests/docs/test_rules_coverage.py` `DEVIATIONS` substrings in Task 7:

- mobility spells use the 2D grid with no vertical axis: `fly`,
  `levitate`, `spider_climb` and `reverse_gravity` record movement modes and
  `speed_zero` only; altitude, ceiling collision, falling/fall damage, prone
  landing, wall/ceiling traversal and difficult terrain are not modeled;
- `fly`'s concentration end does not drop a flying target (no altitude to fall
  from); its upcast speed scaling and the fly speed's use for movement and
  Dash are modeled, but flight never bypasses walls or occupied squares;
- `levitate` targets one creature with a CON save through `save_buff`:
  willing-target waivers/self-levitation, the 500-lb limit, the 20-ft altitude
  change and the push/pull-along-a-surface clause are not modeled; a
  suspended creature simply has speed 0 while concentration holds;
- `spider_climb`'s extra target per slot above 2 is not modeled (the row
  upcasts nothing); climb speed equals walking speed on the 2D grid;
- `misty_step` and `dimension_door` teleport only to in-bounds, unoccupied,
  non-wall board squares; `dimension_door`'s describe/visualise (no-sight)
  destinations are restricted to board squares, a carried creature lands on
  the first unoccupied square within 5 ft of the destination in Square sort
  order instead of sharing the square, and objects/weight limits are not
  modeled;
- `blink`'s Ethereal Plane is a `Combat.vanished` flag: the vanished creature
  cannot target or be targeted by attacks/spells and provokes no opportunity
  attacks; its 60-ft grey-shaded vision and plane-perception clauses are not
  modeled; tie-breaks for the return square use distance then Square sort
  order (not a random choice), and if no unoccupied square exists the return
  is deferred;
- `reverse_gravity` affects everyone in the `cylinder(50)` except the caster
  (existing AoE convention), models "falls upward" as speed 0 for failed DEX
  saves, and does not model upward movement, ceiling collisions or falling
  damage when the spell ends;
- `telekinesis` resolves once at cast as a Strength saving throw and holds
  the target Restrained while concentration lasts (not "until the end of your
  next turn"); the 30-ft move is a deterministic push directly away from the
  caster (collision-clipped), the per-turn repeat Magic action and
  target-switching are not modeled, and the object/worn-object clause
  (spellcasting-ability contest with a bearer's Strength check) has no object
  entities and is unreachable;
- `floating_disk`, `rope_trick` and `knock` are deterministic recorded utility
  outcomes (`SpellEffectApplied(kind="utility")`): no disk, rope,
  extradimensional space, lock/door object or sound is created; `knock`'s
  nonmagical/Arcane Lock unlock clauses and 300-ft sound are not modeled;
- the rows list only the shipped wizard class until the class framework
  (row 48) completes the SRD class lists; material components are
  programme-wide out of scope.

## 7. Testing, events, coverage

Focused domain tests: `tests/domain/test_mobility.py` (new, `mobility.py`
helpers and blink return ordering), `tests/domain/test_spell_cast.py`,
`tests/domain/test_effects.py`, `tests/domain/test_combat.py`,
`tests/domain/test_events.py`, loader tests
`tests/infrastructure/rules/test_ruleset_loader.py`, conformance
`tests/conformance/test_spell_conformance.py` (`test_mobility_spell_rows_match_srd`,
`test_blink_vanishes_and_returns`, `test_fly_grants_a_60_foot_fly_speed`, one
seeded case per verb). Seeds pin blink d6 rolls, reverse-gravity/telekinesis
saves and any push. No LLM involved.

Coverage (Task 7; adjust to whatever the regenerated report shows): all 11
rows carried `deferred_reason = "effect is not in implemented vocabulary"`
before this row. After row 32 the registry is 57 active / 228 deferred;
rows 33-35 add 27 + 13 + 3 = 43 active if they ship as designed (100
active), so row 36 yields **111 active / 174 deferred of 285** (an earlier
working estimate of 80/205 is superseded); the bucket `"effect is not in
implemented vocabulary"` shrinks by 11 from its regenerated pre-row value
and every bucket count and the report bytes are regenerated in lockstep.
No new `ActionType` is added (all 19 actions stay live).
