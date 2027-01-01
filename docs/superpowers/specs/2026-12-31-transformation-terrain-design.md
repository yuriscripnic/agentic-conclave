# Transformation and Terrain — design

Date: 2026-12-31
Programme: Part V - Full SRD 5.2 Completeness, row 41.
Authorities: `CLAUDE.md`, SRD 5.2 (CC-BY-4.0), `docs/rules-coverage.md`, the R9
spell design (`2026-10-16-rules-core-r9-spells-design.md`), the row-33
effect-modifier design (`2026-12-31-effect-modifier-layer-design.md`), the
row-36 mobility design (`2026-12-31-mobility-and-teleport-design.md`), the
row-37 vision/zone design (`2026-12-31-vision-light-detection-design.md`), the
row-40 illusions design (`2026-12-31-illusions-design.md`), and the row-32
petrified design (`2026-12-31-petrified-condition-design.md`).
Rows 32-40 are complete at execution time: this plan builds on `Combat.effects`
/ `ActiveEffect` / `EffectModifiers`, `HitPoints.temporary` and
`Character.grant_temporary_hp` (row 34), `mobility.effective_speed_ft` /
`movement_modes` (row 36), `Combat.zones` / `is_difficult_terrain_at` /
`movement_cost_ft` (row 37), `Combat.illusions` (row 40) and
`Combat.staged_conditions` (row 32).

## 1. Scope

Activate the 12 deferred SRD 5.2 transformation, terrain and creation spells:

| Spell | Lvl | Classes | Cast | Range | Area | Conc | Dur (rounds) | Verb |
|---|---|---|---|---|---|---|---|---|
| `alter_self` | 2 | wizard | action | 0 (self) | — | yes | 600 | `buff` / `alter_self` |
| `gaseous_form` | 3 | wizard | action | 5 (touch) | — | yes | 600 | `buff` / `gaseous_form` |
| `polymorph` | 4 | wizard | action | 60 | — | yes | 600 | `transform` |
| `stone_shape` | 4 | cleric, wizard | action | 5 (touch) | — | no | 0 | `terrain` |
| `creation` | 5 | wizard | action | 30 | — | no | 600 | `create_object` |
| `passwall` | 5 | wizard | action | 5 (touch) | — | no | 600 | `terrain` |
| `magic_jar` | 6 | wizard | action | 100 | — | no | 0 (until dispelled) | `magic_jar` |
| `move_earth` | 6 | wizard | action | 120 | `cube(40)` | yes | 1200 | `terrain` |
| `earthquake` | 8 | cleric | action | 500 | `sphere(100)` | yes | 10 | `terrain` |
| `shapechange` | 9 | wizard | action | 0 (self) | — | yes | 600 | `transform` |
| `true_polymorph` | 9 | wizard | action | 30 | — | yes | 600 | `transform` |
| `fabricate` | 4 | wizard | action | 120 | — | no | 0 | `create_object` |

New vocabulary: four `SPELL_EFFECTS` verbs (`transform`, `terrain`,
`create_object`, `magic_jar`); five additive `EffectModifiers` fields
(`cannot_attack`, `cannot_cast_spells`, `natural_weapon_dice`,
`natural_weapon_damage_type`, `natural_weapon_ability`) with two new
`EFFECT_KINDS` (`alter_self`, `gaseous_form`) and one `CHOICE_KINDS` entry;
five combat-state records/maps (`Combat.transforms`, `Combat.terrain_zones`,
`Combat.terrain_changes`, `Combat.created_objects`, `Combat.magic_jars`);
three new domain modules (`rules/transformation.py`, `rules/terrain.py`,
`rules/creation.py`); seven events; two `Character` form operations; no new
`ActionType` and no new `SpellData` field (row 33's `choices` carries form ids
and terrain modes).

Out of scope: the monster manual (forms are a closed template table, not full
SRD statblocks), 3D elevation/altitudes, destructible structures and stone
depth, inventory object/item creation (objects are non-blocking markers; row
42 may extend the record), soul/control transfer, dispel magic (row 47), a
voluntary dismiss action, class-list completion for unshipped classes (row
48), material components (programme non-goal), and any LLM/AI in rules.

## 2. Engine rulings

### 2.1 Form templates and transformation state

New domain-pure module `src/domain/rules/transformation.py` holds a closed
form table (like `EFFECT_KINDS`) validated by the loader:

```python
FORM_KINDS = frozenset({"beast", "object"})
SIZE_CATEGORIES = frozenset({"tiny", "small", "medium", "large", "huge"})
TRANSFORM_FORM_KINDS: dict[str, frozenset[str]] = {
    "polymorph": frozenset({"beast"}),
    "shapechange": frozenset({"beast"}),
    "true_polymorph": frozenset({"beast", "object"}),
}
TRANSFORM_END_REASONS = frozenset(
    {"concentration", "damage", "death", "replaced"}
)

@dataclass(frozen=True)
class FormTemplate:
    form_id: str
    name: str
    kind: str                     # FORM_KINDS member
    creature_type: str            # "beast" | "object"
    size: str                     # SIZE_CATEGORIES member
    strength: int
    dexterity: int
    constitution: int
    armor_class: int
    speed_ft: int
    max_hp: int                   # form temporary-HP pool
    challenge_rating_eighths: int = 0   # CR x 8 (0,1,2,4,8,16,24)
    fly_speed_ft: int = 0
    natural_weapon_dice: tuple[int, int] = (0, 0)
    natural_weapon_damage_type: str = ""
    blocks_actions: bool = False

FORM_TEMPLATES: dict[str, FormTemplate] = { ... }   # closed, see below
```

Closed templates (SRD 5.2 statblock values verified against the CC-BY-4.0 text
in Task 1 before the conformance test pins them):

| form_id | kind | type | size | STR/DEX/CON | AC | speed | fly | HP | CR | attack |
|---|---|---|---|---|---|---|---|---|---|---|
| `beast_eagle` | beast | beast | small | 6/15/10 | 12 | 10 | 60 | 4 | 0 | 1d4 slashing |
| `beast_wolf` | beast | beast | medium | 12/15/12 | 12 | 40 | 0 | 11 | 1/4 | 1d6 piercing |
| `beast_brown_bear` | beast | beast | large | 19/10/16 | 11 | 40 | 0 | 34 | 1 | 2d6 slashing |
| `object_statue` | object | object | medium | 1/1/1 | 15 | 0 | 0 | 20 | 0 | none |

`object_statue` has `blocks_actions=True` and no natural weapon. Helpers:

```python
def form_template(form_id: str) -> FormTemplate      # missing -> ValidationError
def form_cr_allowed(template: FormTemplate, target_level: int) -> bool
    # template.challenge_rating_eighths <= target_level * 8
def active_transform(combat, character_id) -> Transformation | None
def transformation_blocks_actions(combat, character_id) -> bool
def transformation_fly_speed(combat, character_id) -> int
def begin_transform(game, combat, collector, target: Character,
                    template: FormTemplate, *, spell_id: str,
                    caster_id: CharacterId) -> Transformation
def revert_transform(game, combat, collector, target_id: CharacterId,
                     *, reason: str) -> Transformation | None
def remove_transforms_of_caster(game, combat, collector, caster_id,
                                spell_id) -> list[Transformation]
```

`Combat` gains `transforms: dict[CharacterId, Transformation]` keyed by
target id (one form per creature). In `src/domain/combat/state.py`:

```python
@dataclass(frozen=True)
class FormSnapshot:
    ability_scores: AbilityScores
    armor_class: int
    speed_ft: int
    creature_type: str
    equipped_weapon: Weapon | None
    equipped_armor: Item | None
    equipped_shield: Item | None
    temporary_hp: int

@dataclass
class Transformation:
    spell_id: str
    caster_id: CharacterId
    target_id: CharacterId
    form_id: str
    snapshot: FormSnapshot
    form_hp: int
```

`Character` gains two explicit form operations (same keyword set; `adopt_form`
validates `speed_ft >= 0`) so no resolver mutates fields ad hoc:

```python
def adopt_form(self, *, ability_scores: AbilityScores, armor_class: int,
               speed_ft: int, creature_type: str,
               equipped_weapon: Weapon | None, equipped_armor: Item | None,
               equipped_shield: Item | None, temporary_hp: int) -> None
def restore_form(self, *, ability_scores: AbilityScores, armor_class: int,
                 speed_ft: int, creature_type: str,
                 equipped_weapon: Weapon | None, equipped_armor: Item | None,
                 equipped_shield: Item | None, temporary_hp: int) -> None
```

`adopt_form` sets those fields and grants temporary hp non-stacking
(`HitPoints.with_temporary_hp(temporary_hp)`); `restore_form` restores the
fields and sets `temporary = temporary_hp` (the old pool, dropping any
remaining form pool).

`begin_transform` reverts any existing transform on the target first
(`reason="replaced"`), snapshots the fields above, replaces STR/DEX/CON with
the template's while **preserving INT/WIS/CHA** (and level, class, skills,
proficiencies, spells, conditions, inventory), sets `armor_class`,
`speed_ft`, `creature_type`, swaps `equipped_weapon` for a synthetic
`Weapon(weapon_id=f"{form_id}_natural", name=f"{template.name} natural
weapon", damage_die_count=n, damage_die_size=s, ability=STRENGTH,
range_ft=5, damage_type=template.natural_weapon_damage_type)` when the
template has a natural attack (else `None`), sets armor/shield to `None`
(gear melds), grants temporary hp `template.max_hp`, stores the
`Transformation` with `form_hp = template.max_hp`, and records
`TransformationStarted(character_id=target.id, caster_id=caster_id,
spell_id=spell_id, form_id=template.form_id)`.

`revert_transform` pops the record (no-op `None` when absent), restores the
snapshot through `Character.restore_form`, and records
`TransformationEnded(character_id=target_id, spell_id=..., reason=reason)`
(reason validated against `TRANSFORM_END_REASONS`). Revert triggers:

- **Damage** (`domain/combat/damage.py::apply_damage_and_drop`, after
  `DamageApplied` and the death-ward check): if the target has a
  transformation and (`hit_points.temporary == 0` or `hit_points.current ==
  0`), revert with `reason="damage"`. Damage already flowed through
  `HitPoints.apply_damage`, so the form pool absorbs first and any excess
  carried into the creature's own hp before stats are restored.
- **Death** (`domain/combat/death.py::confirm_death`, before
  `break_concentration`): revert with `reason="death"`.
- **Concentration** (`domain/combat/concentration.py::break_concentration`,
  after effects and staged cleanup): `remove_transforms_of_caster(game,
  combat, collector, caster_id, spell_id)` reverts every record whose
  `caster_id`/`spell_id` match with `reason="concentration"` (each record
  records its own `TransformationEnded`). Skipped when `game is None`
  (staged-cleanup convention).

Consult sites for the form: `protocol.validate_turn` adds
`or transformation_blocks_actions(combat, actor.id)` to both the action and
reaction `blocks_actions` checks (object forms cannot act);
`mobility.effective_speed_ft` returns 0 when
`transformation_blocks_actions`, and includes a fly speed from
`transformation_fly_speed` (max with other sources, doubled by haste, plus
speed bonus) in both `movement_modes` (`"fly"`) and `effective_speed_ft`;
`effective_ac` already reads `Character.armor_class` when no armor is
equipped, and active effect AC modifiers still apply on top of the template
AC (documented interaction).

### 2.2 Modifier-only forms: `alter_self` and `gaseous_form`

These change modifiers/actions, not stats, so they ride the row-33 effect
store via the existing `buff` verb (one `ActiveEffect` on the target;
concentration lifecycle unchanged). `EffectModifiers` gains additive fields:

```python
cannot_attack: bool = False
cannot_cast_spells: bool = False
natural_weapon_dice: tuple[int, int] = (0, 0)
natural_weapon_damage_type: str = ""
natural_weapon_ability: str = "strength"    # AbilityType value
```

`combine_modifiers` ORs the two booleans and takes the first row in order
with non-empty `natural_weapon_dice` for the three natural-weapon fields.
`EFFECT_KINDS["alter_self"] = EffectModifiers()` and
`EFFECT_KINDS["gaseous_form"] = EffectModifiers(movement_modes=
frozenset({"fly"}), damage_resistances=frozenset({"bludgeoning", "piercing",
"slashing"}), save_advantage_abilities=frozenset({STRENGTH, DEXTERITY,
CONSTITUTION}), cannot_attack=True, cannot_cast_spells=True)`.

```python
CHOICE_KINDS["alter_self"] = {
    "aquatic": EffectModifiers(movement_modes=frozenset({"swim"})),
    "appearance": EffectModifiers(),
    "natural_weapons": EffectModifiers(
        natural_weapon_dice=(1, 6),
        natural_weapon_damage_type="slashing",
    ),
}
```

`mobility.MOVEMENT_MODES` gains `"swim"` (no drowning/swim rule).
`gaseous_form` stores `ActiveEffect.value = 10` (from `buff_value`); in
`_apply_buff`, `alter_self` with choice `natural_weapons` replaces
`natural_weapon_ability=self._caster_ability(actor).value`.

`AttackResolver`: reject when `modifiers_for(actor).cannot_attack` (reason
"you cannot attack", `action_unavailable`); if `actor.equipped_weapon is
None` and `natural_weapon_dice[0] >= 1` (and `proposal.weapon_id in (None,
"natural_weapon")`), use a synthetic `Weapon(weapon_id="natural_weapon",
name="Natural Weapon", damage_die_count=n, damage_die_size=s,
ability=AbilityType(natural_weapon_ability), range_ft=5,
damage_type=natural_weapon_damage_type)` for validation, attack and damage
(single helper `_weapon_for(actor, modifiers)` replacing direct
`equipped_weapon` reads). `SpellCastResolver.validate` rejects with
`invalid_action`/"you cannot cast spells" when
`modifiers_for(combat, actor.id).cannot_cast_spells`.

`gaseous_form` ends when the target drops to 0 hp: in `apply_damage_and_drop`,
after the damage/ward records, if the target has a `gaseous_form` effect and
`hit_points.current == 0`, remove that effect and, when it was concentration
and the caster still concentrates on the spell,
`break_concentration(caster, collector, "spell_ended", combat, game)`
(`BREAK_REASONS` already carries `"spell_ended"`). `mobility.
effective_speed_ft` treats `gaseous_form` like `fly`, reading its
`ActiveEffect.value` (10 ft) as the fly speed.

### 2.3 Terrain model

The board (`Board(walls, cover)`, a frozen dataclass) already owns walls and
cover, and every geometry consult (`line_of_sight`, `cover_between`,
`template_squares`, `MoveResolver`) reads `combat.board`, so terrain mutation
is a deterministic board replacement. New module
`src/domain/rules/terrain.py`:

```python
TERRAIN_SPELL_IDS = frozenset(
    {"stone_shape", "passwall", "move_earth", "earthquake"}
)
TERRAIN_CHOICES: dict[str, frozenset[str]] = {
    "stone_shape": frozenset({"block", "open"}),
    "move_earth": frozenset({"trench", "ridge"}),
}
PASSWALL_MAX_SQUARES = 4            # 20 ft deep

@dataclass(frozen=True)
class TerrainZone:
    spell_id: str
    caster_id: CharacterId
    kind: str                    # closed: "difficult"
    origin: Square | None
    squares: tuple[Square, ...]
    save_dc: int = 0
    rounds_remaining: int | None = None

@dataclass(frozen=True)
class TerrainChange:
    spell_id: str
    caster_id: CharacterId
    kind: str                    # closed: "opening" | "wall" | "cover"
    squares: tuple[Square, ...]
    added_walls: tuple[Square, ...] = ()
    removed_walls: tuple[Square, ...] = ()
    previous_cover: tuple[tuple[Square, CoverLevel], ...] = ()
    concentration: bool = False
    rounds_remaining: int | None = None
```

`Combat` gains `terrain_zones: dict[tuple[CharacterId, str], TerrainZone]`
and `terrain_changes: dict[tuple[CharacterId, str], TerrainChange]`, keyed
`(caster_id, spell_id)` like `Combat.zones`. Pure helpers:

```python
def passwall_squares(board, origin: Square, direction: str) -> tuple[Square, ...]
    # contiguous wall squares starting at origin along direction (n/e/s/w),
    # at most PASSWALL_MAX_SQUARES; requires origin on a wall square
def terrain_zone_at(combat, square) -> tuple[TerrainZone, ...]   # insertion order
def is_terrain_difficult_at(combat, square) -> bool
def mutate_board(combat, collector, *, caster_id, spell_id, kind, squares,
                 add_walls=(), remove_walls=(), cover=None) -> None
def apply_terrain_change(combat, collector, *, caster_id, spell_id, kind,
                         squares, add_walls=(), remove_walls=(), cover=None,
                         concentration=False, duration_rounds=None) -> TerrainChange
def add_terrain_zone(combat, collector, zone: TerrainZone) -> TerrainZone
def restore_terrain_change(combat, collector, change: TerrainChange) -> None
def remove_terrain_state_of_caster(combat, collector, caster_id,
                                   spell_id) -> None
def tick_terrain_state(combat, collector, actor_id) -> None
def earthquake_saves(game, combat, collector, dice, caster_id, spell_id) -> None
```

`mutate_board` validates every square is in bounds, computes
`walls = (board.walls | set(add_walls)) - set(remove_walls)`; adding a wall
to a cover square drops that cover and records it in `previous_cover`; `cover`
is a `Square -> CoverLevel` mapping applied after walls (wall squares
skipped), with prior non-NONE values recorded in `previous_cover`; every
mutation records `TerrainChanged(character_id=caster_id, spell_id=spell_id,
kind=kind, squares=squares)`. `apply_terrain_change` calls `mutate_board`
then stores a `TerrainChange` under `(caster_id, spell_id)` (replacing an
existing restorable record after restoring it). `restore_terrain_change`
inverts the deltas (removes `added_walls`, restores `removed_walls`, restores
`previous_cover` entries and removes cover set by the change), deletes the
record, and records `TerrainRestored(character_id=..., spell_id=...,
squares=...)`. `add_terrain_zone` stores a zone under `(caster_id, spell_id)`
(replacing any existing entry with the same key) and records
`TerrainChanged(kind=zone.kind, squares=zone.squares)`; zone removal records
`TerrainRestored`. `tick_terrain_state(combat, collector, actor_id)` runs at
the end of `actor_id`'s turn (`CombatEngine.advance_turn`): it decrements
every zone and change whose `caster_id == actor_id` and `rounds_remaining` is
not None, restoring/removing at 0. `remove_terrain_state_of_caster(combat,
collector, caster_id, spell_id)` removes that key's zone and restores its
change; `break_concentration` calls it after effects, staged and transform
cleanup. `is_terrain_difficult_at` is OR-ed into the row-37
`vision.is_difficult_terrain_at` consult so `movement_cost_ft` doubles cost
in earthquake/move-earth zones (unless `ignores_difficult_terrain`).

`earthquake_saves(game, combat, collector, dice, caster_id, spell_id)` reads
the `(caster_id, spell_id)` zone; if absent returns. In roster order
(`game.party_ids` then `game.enemy_ids`, skipping dead/defeated/positionless
creatures), for every creature whose `combat.positions` square is in
`zone.squares`: roll a fresh `CheckResolver(dice).saving_throw(modifier=
character.ability_scores.modifier(DEXTERITY), dc=zone.save_dc, mode=NORMAL)`,
record `SpellSaveResolved(character_id, spell_id, ability="dex", total, dc,
success)`, and on failure `apply_condition(..., ActiveCondition(type=
ConditionType.PRONE, source_id=caster_id))`. Then, in the same roster order,
every non-dead creature in the area with `concentrating_on is not None` rolls
the same fresh check for CONSTITUTION (`ability="con"`) and on failure
`break_concentration(character, collector, "earthquake", combat, game)`
(`BREAK_REASONS` gains `"earthquake"`). No bless/effect modifiers apply
(fresh-check convention of the row-37 sleet storm saves).

Engine hook in `CombatEngine.advance_turn`, after recovery saves and before
`TurnEnded`: if `combat.terrain_zones` holds an `earthquake` zone whose
`caster_id == actor_id`, call `earthquake_saves(..., self._dice, actor_id,
"earthquake")`; then `tick_terrain_state(combat, collector, actor_id)` and
`tick_created_objects(combat, collector, actor_id)`.

The `terrain` spell verb resolves per `spell_id` (all require a battle map
and reject before slot spend otherwise):

- `stone_shape` (instant, permanent): `proposal.origin` is one square within
  5 ft of the caster with line of sight. Choice `"open"` requires a wall
  square and removes it (`remove_walls=(origin,)`); `"block"` requires an
  unoccupied non-wall square and adds a wall (`add_walls=(origin,)`). Uses
  `mutate_board` (no restore record).
- `passwall`: `proposal.origin` is a wall square within 5 ft of the caster;
  `proposal.direction` is a closed `n/e/s/w` token (`CONE_DIRECTIONS`) and
  `passwall_squares(board, origin, direction)` yields 1-4 wall squares.
  Removes those walls for 600 rounds via `apply_terrain_change(kind=
  "opening", removed_walls=squares, duration_rounds=600)`.
- `move_earth`: area is the `cube(40)` template from `proposal.origin`
  (validated by the existing `_aoe_geometry_check`/`_aoe_squares`). Choice
  `"trench"` adds a concentration `TerrainZone(kind="difficult", squares=
  squares)`; `"ridge"` applies half cover on every non-wall square via
  `apply_terrain_change(kind="cover", cover={s: CoverLevel.HALF for s in
  squares if not board.is_wall(s)}, concentration=True)`. Either ends on
  concentration break (no permanent-after-duration clause).
- `earthquake`: area is the `sphere(100)` template from `proposal.origin`;
  adds `TerrainZone(kind="difficult", squares=squares, save_dc=self._dc(
  actor), rounds_remaining=spell.duration_rounds)` and immediately calls
  `earthquake_saves(...)` at cast. The zone ticks for 10 rounds at the end
  of the caster's turns (saves run first, then the round decrement/removal).

### 2.4 Created objects and `magic_jar`

New module `src/domain/rules/creation.py` with a minimal typed object record
aligned for row 42 to extend (same key shape as zones/illusions):

```python
@dataclass(frozen=True)
class CreatedObject:
    spell_id: str
    caster_id: CharacterId
    origin: Square
    squares: tuple[Square, ...]
    rounds_remaining: int | None = None   # None = persistent

def add_created_object(combat, collector, obj: CreatedObject) -> CreatedObject
def remove_created_objects_of_caster(combat, collector, caster_id,
                                     spell_id) -> None
def tick_created_objects(combat, collector, actor_id) -> None
```

`Combat.created_objects: dict[tuple[CharacterId, str], CreatedObject]`.
`add_created_object` replaces any existing record at the key and records
`ObjectCreated(character_id=caster_id, spell_id=spell_id, origin=origin,
squares=squares)`. `tick_created_objects` decrements `rounds_remaining` for
records whose `caster_id == actor_id` at the caster's turn end, removing at 0
with `ObjectRemoved(character_id, spell_id, origin, squares)`.
`remove_created_objects_of_caster` drops a key's record with `ObjectRemoved`
(used by future dispel/concentration cleanup; row 41 objects are either
persistent or ticked).

The `create_object` verb: both rows validate `proposal.origin` (a board
square within range, in bounds, not a wall, unoccupied, with line of sight),
store `squares=(origin,)`, and record one `CreatedObject`:
`fabricate` with `duration_rounds=0` → `rounds_remaining=None` (persistent);
`creation` with `duration_rounds=600` → `rounds_remaining=600`. No inventory
item is created and the object is a non-blocking marker.

`magic_jar` uses `Combat.magic_jars: dict[CharacterId, MagicJar]` keyed by
caster id (state.py):

```python
@dataclass(frozen=True)
class MagicJar:
    caster_id: CharacterId
    host_id: CharacterId
    container_square: Square | None = None
```

Validation: target must be a living hostile humanoid (`_identity_check`
plus `target.creature_type == "humanoid"`, else `invalid_target`), within
100 ft with line of sight. Resolution: `self._target_save(...)` (CHA vs the
caster's DC, recorded `SpellSaveResolved`). On a successful save, record
`MagicJarResolved(character_id=target.id, spell_id="magic_jar",
host_id=target.id, possessed=False)` and apply nothing. On failure, apply
`INCAPACITATED` to both host and caster with `apply_condition` (source_id=
caster.id, recording `ConditionApplied`), store `MagicJar(caster_id=actor.id,
host_id=target.id, container_square=combat.positions.get(actor.id) if
combat.board is not None else None)`, and record `MagicJarResolved(...,
possessed=True)`.

### 2.5 Interactions and lifecycle

- **Concentration cleanup order** in `break_concentration`: effects →
  staged trackers → transforms (`remove_transforms_of_caster`) → terrain
  (`remove_terrain_state_of_caster`). Each revert records its own past-tense
  end event; a committed `petrified` condition and transformed conditions on
  the target persist across a revert.
- **Petrified / immunity**: `apply_condition` immunity gates run unchanged;
  transformations add no condition immunity and do not strip conditions.
  `flesh_to_stone`'s staged tracker is untouched by revert triggers.
- **Effect layer**: active effects (row 33) survive a form change and still
  contribute `ac_bonus`/roll/damage modifiers on top of the template stats;
  `gaseous_form`/`alter_self` effects are ordinary `ActiveEffect` rows.
- **Senses/zones (row 37)**: `terrain_zones` difficult terrain is OR-ed into
  `vision.is_difficult_terrain_at`; obscurity, senses and `Combat.zones` are
  otherwise unchanged. Row-40 `hallucinatory_terrain` stays an illusion and
  never creates real difficult terrain.
- **Sizes**: `FormTemplate.size` is recorded on the template/event boundary
  but no engine rule consults size categories (same deviation as
  `enlarge_reduce`).
- **Death**: `confirm_death` reverts a transformation (`reason="death"`)
  before breaking concentration; a caster's concentration break then finds
  no transform for that record.
- **Validation order**: `_choice_check` runs before slot spend; the new
  transform/terrain/create-object/magic_jar checks run in `_geometry_check`
  (still before any slot is spent in `resolve`).

## 3. Data model, loader validation and events

`SPELL_EFFECTS` gains `"transform"`, `"terrain"`, `"create_object"` and
`"magic_jar"`. `SpellData` is unchanged: `choices` (row 33) carries form ids
for `transform` and terrain modes for `terrain`, and rows leave it empty
otherwise.

Events (`src/domain/events/events.py`, frozen dataclasses, past tense):

```python
class TransformationStarted(BaseEvent):
    character_id: CharacterId      # transformed target
    caster_id: CharacterId
    spell_id: str
    form_id: str

class TransformationEnded(BaseEvent):
    character_id: CharacterId
    spell_id: str
    reason: str                    # TRANSFORM_END_REASONS member

class TerrainChanged(BaseEvent):
    character_id: CharacterId      # caster
    spell_id: str
    kind: str                      # "wall"|"opening"|"difficult"|"cover"
    squares: tuple[Square, ...]

class TerrainRestored(BaseEvent):
    character_id: CharacterId
    spell_id: str
    squares: tuple[Square, ...]

class ObjectCreated(BaseEvent):
    character_id: CharacterId
    spell_id: str
    origin: Square
    squares: tuple[Square, ...]

class ObjectRemoved(BaseEvent):
    character_id: CharacterId
    spell_id: str
    origin: Square
    squares: tuple[Square, ...]

class MagicJarResolved(BaseEvent):
    character_id: CharacterId      # host target
    spell_id: str
    host_id: CharacterId
    possessed: bool
```

Loader (`src/infrastructure/rules/loader.py`):

- `_choices` accepts `effect in {"transform", "terrain"}`: for `transform`
  choices must be non-empty, duplicate-free, each a `FORM_TEMPLATES` key,
  each template `kind` in `TRANSFORM_FORM_KINDS[spell_id]` (spell id must be
  one of those three), and the `spell_id` must have `concentration = true`,
  `duration_rounds > 0`, zero damage dice and no condition; for `terrain`,
  `spell_id` must be in `TERRAIN_SPELL_IDS`; `stone_shape`/`move_earth`
  require a non-empty choices subset of `TERRAIN_CHOICES[spell_id]`;
  `passwall`/`earthquake` require empty choices; all terrain rows require
  zero damage dice; `stone_shape`/`passwall` require `concentration = false`
  and `aoe = ""`; `move_earth`/`earthquake` require `concentration = true`,
  `duration_rounds > 0` and a non-empty `aoe`.
- `_create_object` and `magic_jar` rows: zero damage dice, no choices, no
  condition; `magic_jar` requires `duration_rounds == 0`, `concentration =
  false`, one target; `create_object` permits `duration_rounds >= 0`.
- `_save_ability` treats `{"transform", "terrain", "magic_jar"}` like
  `spell_attack_damage`: empty or a valid `SPELL_SAVE_ABILITIES` value
  (`polymorph`/`true_polymorph`: `wis`, `magic_jar`: `cha`, `earthquake`:
  `dex`, `shapechange` and the other terrain rows: empty).
- `_buff_value`/`_buff_kind` need no change (`alter_self` is a
  `CHOICE_KINDS` entry so `_choices` already requires its closed list;
  `gaseous_form` declares `buff_value = 10`).
- `deferred_reason` text is untouched; all 12 rows become `status =
  "active"` with full mechanical fields (no deferred rows bypass
  validation after activation).

## 4. Spell rows (SRD 5.2, CC-BY-4.0)

All 12 rows carry `status = "active"`, `damage_die_count = 0`,
`damage_die_size = 0`, `damage_type = ""`, `scaling = "none"`,
`save_success = ""`, `condition = ""`, `ritual = false`, `targets_count = 1`
unless listed. Verify every field against the CC-BY-4.0 SRD text in Task 1
(cast-time and material-duration corrections belong in the same task).

| spell_id | name | lvl | classes | cast | range_ft | aoe | conc | dur | effect | choices | save | buff_kind/value |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `alter_self` | Alter Self | 2 | wizard | action | 0 | "" | true | 600 | buff | aquatic, appearance, natural_weapons | "" | alter_self / 0 |
| `gaseous_form` | Gaseous Form | 3 | wizard | action | 5 | "" | true | 600 | buff | — | "" | gaseous_form / 10 |
| `polymorph` | Polymorph | 4 | wizard | action | 60 | "" | true | 600 | transform | beast_eagle, beast_wolf, beast_brown_bear | wis | — |
| `stone_shape` | Stone Shape | 4 | cleric, wizard | action | 5 | "" | false | 0 | terrain | block, open | "" | — |
| `fabricate` | Fabricate | 4 | wizard | action | 120 | "" | false | 0 | create_object | — | "" | — |
| `creation` | Creation | 5 | wizard | action | 30 | "" | false | 600 | create_object | — | "" | — |
| `passwall` | Passwall | 5 | wizard | action | 5 | "" | false | 600 | terrain | — | "" | — |
| `magic_jar` | Magic Jar | 6 | wizard | action | 100 | "" | false | 0 | magic_jar | — | cha | — |
| `move_earth` | Move Earth | 6 | wizard | action | 120 | cube(40) | true | 1200 | terrain | trench, ridge | "" | — |
| `earthquake` | Earthquake | 8 | cleric | action | 500 | sphere(100) | true | 10 | terrain | — | dex | — |
| `shapechange` | Shapechange | 9 | wizard | action | 0 | "" | true | 600 | transform | beast_eagle, beast_wolf, beast_brown_bear | "" | — |
| `true_polymorph` | True Polymorph | 9 | wizard | action | 30 | "" | true | 600 | transform | beast_eagle, beast_wolf, beast_brown_bear, object_statue | wis | — |

`creation`'s 1-minute cast is modeled as `action` (existing long-cast
deviation) and its `duration_rounds = 600` is verified against SRD 5.2; if
the SRD text carries a material-dependent duration, the row pins the base
material duration and the deviation register records it.

## 5. Resolver contracts

`SpellCastResolver` (`src/domain/rules/actions/spell_cast.py`):

- `_TARGETED_EFFECTS` gains `"transform"`, `"magic_jar"`; `_targets` returns
  `(proposal.actor_id,)` for `effect == "transform"` with `range_ft == 0`.
- `validate`: after the existing caster/prepared/choice/slot checks, reject
  `modifiers_for(combat, actor.id).cannot_cast_spells`; `_geometry_check`
  dispatches per effect:
  - `transform`: self-range needs no target/board; range > 0 requires an
    existing target not dead/defeated/hidden, in range with line of sight
    when a board exists, and `form_cr_allowed(template, target.level)`;
  - `terrain` with `aoe`: existing `_aoe_geometry_check` against
    `proposal.origin`; without `aoe`: board required, `proposal.origin` in
    bounds within 5 ft with line of sight, plus per-spell rules (`stone_shape`
    `"open"` needs a wall square, `"block"` an unoccupied non-wall;
    `passwall` needs a wall origin and `proposal.direction in
    CONE_DIRECTIONS`);
  - `create_object`: board required, `proposal.origin` in bounds within
    range, not a wall, unoccupied, line of sight;
  - `magic_jar`: `_identity_check`, then target `creature_type ==
    "humanoid"`, then the shared range/LOS block.
  Every rejection is `invalid_target`/`invalid_action` before any slot is
  spent.
- `resolve`: compute `squares = self._aoe_squares(...)` for
  `effect == "terrain"` with `aoe` (targets stay `()`); include `"transform"`
  and `"terrain"` in the early `break_concentration(actor, collector,
  "new_spell", combat, game)` set (with `staged_condition`, `save_buff`) so a
  recast never clears its own fresh state before dispatch;
  `_start_concentration` still runs after dispatch for concentration rows.
- `_dispatch_effect` adds `_transform`, `_terrain`, `_create_object` and
  `_magic_jar` branches.
- `_transform(game, combat, collector, actor, target, spell, proposal)`: for
  a range > 0 hostile target (`game.side_of(target.id) !=
  game.side_of(actor.id)`) roll `self._target_save(...)` and return on
  success (willing same-side/self targets skip the save); then
  `begin_transform(...)` with `form_template(proposal.choice)`, and record
  `SpellEffectApplied(character_id=target.id, spell_id=spell.spell_id,
  kind="transform")`. Slot/concentration proceed as usual.
- `_terrain(game, combat, collector, actor, spell, proposal, squares)`:
  branches per `spell.spell_id` as §2.3, using `self._dice` for
  `earthquake_saves` and `self._dc(actor)` for the zone DC.
- `_create_object(game, combat, collector, actor, spell, proposal)`: build
  `CreatedObject(spell_id=spell.spell_id, caster_id=actor.id,
  origin=proposal.origin, squares=(proposal.origin,), rounds_remaining=
  spell.duration_rounds or None)` and call `add_created_object`.
- `_magic_jar(game, combat, collector, actor, target, spell)`: as §2.4.

## 6. Documented deviations (register entries)

- Closed form templates (four forms) replace the SRD monster manual; the
  CR/level gate compares `challenge_rating_eighths` against the target's
  character/statblock level (no monster CR/HD exists); mental stats are
  preserved for every form, gear melds (armor/shield/weapon stored and
  restored), and size categories are recorded but have no mechanical effect;
- polymorph/true-polymorph/shapechange grant form hp as a temporary-HP pool
  equal to the form's max hp; excess damage carries into the creature's own
  hp and reverts; revert also fires at 0 hp, death, concentration break and
  replacement; the "until dispelled after concentrating the full duration"
  clause is not modeled and `shapechange` cannot re-shape mid-duration;
- `gaseous_form` grants fly 10 ft, physical-damage resistance, STR/DEX/CON
  save advantage and blocks attacks/spell casts; occupying another creature's
  space, 1-inch openings, object manipulation, equipment melding and a
  voluntary Magic-action end are not modeled;
- `alter_self`: `appearance` has no mechanical effect; `aquatic` adds a swim
  movement-mode token with no drowning/swim rules; `natural_weapons` grants a
  fixed 1d6 slashing natural weapon using the spellcasting ability and only
  when no weapon is equipped; switching options with a Magic action is not
  modeled;
- terrain changes are 2D board walls/cover only: no 3D elevation, pillars,
  tunnels, structure damage, fissures or destructible objects; `stone_shape`
  affects one 5-ft square permanently (open a wall or add a wall on an
  unoccupied square); `passwall` removes up to four contiguous wall squares
  (20 ft) along a cardinal direction for 1 hour and ejects nothing on
  expiry; `move_earth` is a `cube(40)` trench (difficult terrain) or ridge
  (half cover) that ends when concentration breaks (never permanent);
- `earthquake` is difficult terrain plus cast/end-of-caster-turn DEX saves
  (failure prone) and CON saves for concentrating creatures; structure
  damage, fissures and any ground/flying distinction are not modeled; these
  saves are fresh ability checks without effect modifiers or bless;
- `fabricate` and `creation` create a non-blocking 5-ft object marker (no
  inventory item, material quality/value or craftsmanship clause); creation's
  1-minute cast is an action and its material-dependent duration is pinned to
  the SRD base duration;
- `magic_jar` is a 100-ft projection-range CHA-save possession attempt:
  failure incapacitates host and caster and stores a marker record; control
  transfer, soul return, container item, dispel, same-side targets and the
  "until dispelled" lifecycle beyond combat are not modeled;
- rows list only the shipped wizard/cleric classes until the class framework
  (row 48) completes the SRD lists; material components are programme-wide
  out of scope.

## 7. Testing, events, coverage

New focused domain test modules (names are contracts):
`tests/domain/test_transformation.py` —
`test_polymorph_swaps_physical_stats_and_restores_on_revert`,
`test_transformed_creature_reverts_when_form_hp_is_exhausted`,
`test_transformed_creature_reverts_on_zero_hp`,
`test_concentration_break_reverts_polymorph`,
`test_revert_on_death_restores_snapshot`,
`test_object_form_blocks_actions_and_has_zero_speed`,
`test_form_cr_gate_uses_target_level`,
`test_polymorph_hostile_target_saves_and_willing_target_skips_save`,
`test_polymorph_rejects_form_above_target_level_before_slot`,
`test_transformation_started_and_ended_events_are_past_tense`,
`test_form_mental_stats_skills_and_conditions_survive_transform`.
`tests/domain/test_terrain.py` —
`test_stone_shape_block_and_open_mutate_board`,
`test_passwall_opens_wall_squares_and_restores_after_duration`,
`test_passwall_requires_direction_and_wall_origin`,
`test_move_earth_trench_adds_difficult_terrain_zone`,
`test_move_earth_ridge_adds_half_cover_and_restores_on_concentration_break`,
`test_earthquake_difficult_terrain_and_prone_saves_are_seeded`,
`test_earthquake_breaks_concentration_on_failed_con_save`,
`test_earthquake_zone_expires_after_ten_rounds`,
`test_terrain_spells_require_board_before_slot`,
`test_earthquake_zone_doubles_move_cost_unless_freedom_of_movement`.
`tests/domain/test_creation.py` —
`test_fabricate_and_creation_record_objects_and_creation_expires`,
`test_creation_rejects_occupied_or_wall_origin_before_slot`,
`test_magic_jar_possession_incapacitates_on_failed_save`,
`test_magic_jar_resisted_records_no_conditions`,
`test_magic_jar_requires_humanoid_target_before_slot`.
Extend `tests/domain/test_spell_cast.py`
(`test_alter_self_natural_weapon_attacks_with_casting_ability`,
`test_gaseous_form_blocks_attacks_and_casts_and_grants_fly_speed`,
`test_gaseous_form_ends_when_target_drops`,
`test_choose_form_and_terrain_choice_required_before_slot`,
`test_transform_rows_load_active_with_srd_fields`),
`tests/domain/test_effects.py`
(`test_effect_modifiers_combine_cannot_flags_and_natural_weapon`),
`tests/domain/test_combat.py` / `test_concentration.py`
(`test_engine_ticks_terrain_and_earthquake_at_caster_turn_end`,
`test_concentration_break_removes_terrain_state`),
`tests/domain/test_events.py` (`test_transformation_and_terrain_events_are_frozen`),
`tests/infrastructure/rules/test_ruleset_loader.py`
(`test_loader_validates_transform_and_terrain_rows`,
`test_loader_rejects_unknown_form_or_terrain_choice`,
`test_loader_rejects_transform_fields_on_other_effects`),
`tests/domain/test_mobility.py` (fly speed and swim mode),
and `tests/conformance/test_spell_conformance.py`
(`test_transformation_terrain_rows_match_srd`,
`test_transform_conformance_reverts_and_limits`,
`test_terrain_conformance_persists_and_expires`,
`test_creation_and_magic_jar_conformance`; seeded d20s pin saves). No LLM
involved.

Coverage (Task 6; adjust to whatever the regenerated report shows): with rows
33-40 complete, expected counts before this row are 164 active / 121 deferred
of 285 and **176 active / 109 deferred** after row 41. The
`"transformation or terrain change is not in implemented vocabulary"` bucket
drops 10 → 0 (remove it from `_DEFERRED_GAPS` and `DEFERRED_BUCKETS`),
`"effect is not in implemented vocabulary"` drops 1 (`alter_self`) and
`"bespoke spell semantics are not in implemented vocabulary"` drops 1
(`earthquake`); update `DEFERRED_BUCKETS` and the sum/curation assertions in
`tests/docs/test_rules_coverage.py` and
`tests/conformance/test_spell_conformance.py`, add the §6 deviation lines to
`_DEVIATIONS` and the `DEVIATIONS` substrings, and regenerate
`docs/rules-coverage.md` byte-for-byte (freshness gate). No new action.
