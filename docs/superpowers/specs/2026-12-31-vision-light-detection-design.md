# Vision, Light and Detection — design

Date: 2026-12-31
Programme: Part V - Full SRD 5.2 Completeness, row 37.
Authorities: `CLAUDE.md`, SRD 5.2 (CC-BY-4.0), `docs/rules-coverage.md`, the R9
spell design (`2026-10-16-rules-core-r9-spells-design.md`), the R1 grid design,
and the row 33 (`2026-12-31-effect-modifier-layer-design.md`) and row 36
(`2026-12-31-mobility-and-teleport-design.md`) designs. Rows 33-36 are complete
at execution time: this plan builds on `Combat.effects` / `ActiveEffect` /
`EffectModifiers` / `EFFECT_KINDS` / `INVISIBILITY_KINDS` / `remove_effect_conditions`,
`Combat.vanished`, and the row-36 `mode`/resolver treatment of self-range buffs.

## 1. Scope

Activate the 17 deferred vision/sense and light/obscurity spells:

| Spell | Lvl | Cast | Verb / kind | Contract pinned here |
|---|---|---|---|---|
| `detect_evil_and_good` | 1 | action | `detect` / `evil_and_good` | self, concentration 10 min; scans creature types within 30 ft |
| `detect_poison_and_disease` | 1 | action (ritual) | `detect` / `poison_and_disease` | self, concentration 10 min; scans poisoned creatures within 30 ft |
| `darkvision` | 2 | action | `buff` / `darkvision` | touch ally; sense `darkvision` 60 ft; 8 h |
| `detect_thoughts` | 2 | action | `detect` / `thoughts` | self, concentration 1 min; scans thinking creatures within 30 ft |
| `locate_object` | 2 | action | `detect` / `object` | self, concentration 10 min; no object entities → empty result |
| `see_invisibility` | 2 | action | `buff` / `see_invisibility` | self; see invisible creatures; 1 h |
| `clairvoyance` | 3 | action | `sensor` | remote sensor at a board square within range and sight; concentration 10 min |
| `nondetection` | 3 | action | `buff` / `nondetection` | touch ally; `divination_warded`; 8 h |
| `arcane_eye` | 4 | action | `sensor` | remote sensor on an unoccupied square within 30 ft; concentration 1 h |
| `locate_creature` | 4 | action | `detect` / `creature` | self, concentration 1 h; named target within 1000 ft gives bearing |
| `mislead` | 5 | action | `buff` / `mislead` | self; INVISIBLE condition + fixed decoy marker; concentration 1 h |
| `scrying` | 5 | action | `scry` | target WIS save vs DC; failure places a scrying sensor; concentration 10 min |
| `true_seeing` | 6 | action | `buff` / `true_seeing` | touch ally; sense `truesight` 120 ft; 1 h |
| `fog_cloud` | 1 | action | `vision_zone` | sphere(20) at 120 ft; heavily obscured; concentration 1 h |
| `darkness` | 2 | action | `vision_zone` | sphere(15) at 60 ft; magical darkness; concentration 10 min |
| `daylight` | 3 | action | `vision_zone` | sphere(60) at 60 ft; light; concentration 1 h |
| `sleet_storm` | 3 | action | `vision_zone` | cylinder(20) at 150 ft; heavily obscured + difficult terrain + sleet; concentration 1 min |

New vocabulary: four `SPELL_EFFECTS` verbs (`vision_zone`, `detect`, `sensor`,
`scry`), two additive `EffectModifiers` fields (`senses`,
`divination_warded`), five effect kinds (`darkvision`, `see_invisibility`,
`true_seeing`, `nondetection`, `mislead`), one additive `SpellData` field
(`detection_kind`), one additive `ActiveEffect` field (`detection`), three
combat records/maps (`Combat.zones`, `Combat.sensors`, `Combat.sleet_entered`),
six events (`ZoneCreated`, `ZoneDispelled`, `ZoneRemoved`, `SensorPlaced`,
`SensorRemoved`, `DetectionResolved`), and additive view/perception fields
(`CombatView.detections`/`.sensors`/`.zones`, `AgentPerception.detections`/
`.sensors`, `DetectionView`/`SensorView`/`ZoneView`).

Out of scope: an ambient light map (bright/dim illumination levels outside
these four zones), vertical height/altitude, objects and object entities,
illusions/decoy behaviour, disease entities, creature-description parsing,
remote viewing through sensors, scent/tremorsense/blindsight, class-list
completion (row 48), material components (programme non-goal), and any LLM/AI
in rules.

## 2. Engine rulings (the questions this row must answer)

### 2.1 Senses, invisibility, ethereal and divination wards

`EffectModifiers` gains additive fields `senses: frozenset[str] =
frozenset()` and `divination_warded: bool = False`; `combine_modifiers` unions
`senses` and ORs `divination_warded`. Closed token set:

```python
SENSES = frozenset({"darkvision", "see_invisibility", "truesight"})
SENSE_RANGE_FT = {"darkvision": 60, "see_invisibility": 0, "truesight": 120}
# 0 means line-of-sight-wide (no range cap) on a board.
```

New kinds in `EFFECT_KINDS`: `"darkvision": EffectModifiers(senses=
frozenset({"darkvision"}))`, `"see_invisibility": EffectModifiers(senses=
frozenset({"see_invisibility"}))`, `"true_seeing": EffectModifiers(senses=
frozenset({"truesight", "see_invisibility", "darkvision"}))`,
`"nondetection": EffectModifiers(divination_warded=True)`, `"mislead":
EffectModifiers()`. `INVISIBILITY_KINDS` gains `"mislead"` (so concentration
break/removal strips its INVISIBLE condition through `remove_effect_conditions`).
`end_invisibility_on_action` ends kinds in `INVISIBILITY_ACTION_END_KINDS =
frozenset({"invisibility", "mislead"})`; `greater_invisibility` still never
ends on action. `darkvision`, `see_invisibility`, `true_seeing`, `nondetection`
are non-concentration buffs ticking `rounds_remaining` at the target's turn
end; `mislead` is a concentration buff (stored after `_start_concentration`
like every row-33 concentration buff). A self-range buff names the caster as
`proposal.target_id` (row 33 convention; `see_invisibility` and `mislead` are
`range_ft = 0`).

No new condition is invented: INVISIBLE stays the row-33 condition and its
condition row is suppressed at the consult site when the viewer can see the
subject. New domain-pure module `src/domain/rules/vision.py` exposes:

```python
def senses_for(combat, character_id) -> frozenset[str]
    # modifiers_for(combat, character_id).senses
def has_sense_within(combat, viewer_id, sense, target_square, *,
                     viewer_square=None, diagonal_rule="5_10_5") -> bool
    # sense in senses_for; range 0 -> True (line of sight is checked by callers);
    # otherwise require a board, both squares, and distance_ft <= SENSE_RANGE_FT
def can_see_invisible(combat, viewer_id, subject_id, *,
                      diagonal_rule="5_10_5") -> bool
    # a board with both positions: truesight within 120 or see_invisibility;
    # without board/positions: true when either sense is present
def can_see_ethereal(combat, viewer_id, subject_id, *,
                     diagonal_rule="5_10_5") -> bool
    # truesight within 120 ft only (§2.1: see_invisibility reveals invisible,
    # not ethereal, in this engine)
def invisible_applies(combat, viewer_id, subject_id, *,
                      diagonal_rule="5_10_5") -> bool
    # subject.has_condition(INVISIBLE) and not can_see_invisible(...)
def ethereal_target_allowed(combat, viewer_id, target_id, *,
                            diagonal_rule="5_10_5") -> bool
    # True when target_id is not in combat.vanished, or the viewer has
    # truesight within 120 ft (row-36 vanished guard exception)
def divination_warded(combat, character_id) -> bool
    # modifiers_for(...).divination_warded
```

Consult sites (one lookup each, no condition abuse):
- `AttackResolver._target_mode`: a target's INVISIBLE condition row contributes
  only when `invisible_applies(combat, attacker_id, target.id)`; otherwise
  `NORMAL`.
- `AttackResolver._attacker_mode(game, combat, actor, weapon=None,
  target_id=None)`: an attacker's own INVISIBLE row contributes only when
  `target_id is None or invisible_applies(combat, target_id, actor.id)`;
  `_attack_mode` passes `proposal.target_id`. `SpellCastResolver._attack_mode`
  applies the same two suppressions (viewer = target / actor).
- `AttackResolver.validate`: the row-36 vanished-target rejection is lifted
  when `ethereal_target_allowed(combat, actor.id, proposal.target_id)`;
  a vanished attacker stays rejected.
- `SpellCastResolver._identity_check`, `_bless_target_check`,
  `_heal_target_check`: the row-36 vanished-target rejection lifts when
  `ethereal_target_allowed(combat, actor.id, proposal.target_id)`;
  `_aoe_affected` still skips vanished creatures (area does not see).
- `divination_warded` is consulted by `detect` scans, `locate_creature` and
  `scry` validation (a warded target is rejected `invalid_target` before the
  slot is spent). `nondetection` does not stop attacks, `see_invisibility`,
  or `true_seeing`.

### 2.2 Light/obscurity zones and `sleet_storm`

`Combat.zones: dict[tuple[CharacterId, str], ObscurityZone]` maps
`(caster_id, spell_id)` to a frozen record:

```python
@dataclass(frozen=True)
class ObscurityZone:
    spell_id: str            # "fog_cloud" | "darkness" | "daylight" | "sleet_storm"
    caster_id: CharacterId
    origin: Square
    squares: tuple[Square, ...]   # template_squares result, sorted
    level: int               # spell level for the dispel rule
    save_dc: int = 0         # caster's spell save DC for sleet saves
```

Closed zone rules in `vision.py` (no map ambient light model):

```python
@dataclass(frozen=True)
class ZoneRule:
    heavily_obscured: bool = False
    magical_darkness: bool = False
    light: bool = False
    difficult_terrain: bool = False
    sleet: bool = False

ZONE_RULES = {
    "fog_cloud": ZoneRule(heavily_obscured=True),
    "darkness": ZoneRule(heavily_obscured=True, magical_darkness=True),
    "daylight": ZoneRule(light=True),
    "sleet_storm": ZoneRule(heavily_obscured=True, difficult_terrain=True, sleet=True),
}
DISPEL_LEVEL_MAX = 3
```

Placement (`place_zone(combat, zone, *, collector) -> tuple[ObscurityZone, ...]`
in `vision.py`, called by the resolver after `_start_concentration` broke the
old concentration): the zone is built from `template_squares(board, origin,
spell.aoe, anchor=origin, None)` with `origin` = `proposal.origin` when given
else the caster's square (all four are range > 0 point spells; the proposal
must name an `origin` or `target_id` per the existing AoE geometry rules).
Before storing, the new zone dispels **existing** overlapping zones when:
- new `darkness` and existing `daylight` with `level <= DISPEL_LEVEL_MAX`;
- new `daylight` and existing `darkness` with `level <= DISPEL_LEVEL_MAX`;
- "overlapping" means non-empty intersection of `squares` tuples.
Dispatched zones are removed with `ZoneDispelled(character_id=<existing
caster>, spell_id=<existing spell>, by_spell_id=<new spell>)`; the new zone is
never cancelled by an older one (cast order resolves the mutual SRD clauses).
The new zone replaces an existing `(caster_id, spell_id)` entry and is
recorded with `ZoneCreated(character_id, spell_id, origin, squares)`.
Concentration break calls `remove_vision_state_of_caster(combat, caster_id,
spell_id) -> tuple[list[ObscurityZone], list[RemoteSensor]]` (defined in
`vision.py`, invoked from `concentration.py`): zones removed via
`ZoneRemoved`, sensors via `SensorRemoved`, AFTER effects and staged
cleanup, so a recast frees the old
zone then places the new one (`resolve` places zones/sensors/detection after
`_start_concentration`, mirroring row-33 concentration buffs).

Lookups (pure, domain-pure):
- `zone_at(combat, square) -> tuple[ObscurityZone, ...]` in insertion order;
- `is_heavily_obscured_at(combat, square) -> bool`;
- `is_difficult_terrain_at(combat, square) -> bool`;
- `sleet_zone_at(combat, square) -> ObscurityZone | None` (first insertion
  order sleet zone containing the square).

Sleet storm mechanics (deterministic minimal):
- **Difficult terrain**: `movement_cost_ft(combat, mover_id, from_square,
  to_square, *, diagonal_rule) -> int` doubles the straight-line
  `distance_ft(from_square, to_square)` when the mover's current square or the
  destination square is difficult terrain, unless `modifiers_for(combat,
  mover_id).ignores_difficult_terrain` (freedom_of_movement). `MoveResolver`
  validate and resolve replace their inline `distance_ft` cost with this
  helper (one consult; wall/occupancy/path rules unchanged).
- **Start of turn / first enter**: `CombatEngine._sleet_storm_turn_start(game,
  combat, collector, actor_id)` is called after `TurnStarted` in `start` and
  `advance_turn`; `CombatEngine._sleet_storm_entered(game, combat, collector,
  actor_id)` is called in `CombatEngine.resolve` after a valid `MOVE`
  resolution when the mover's new square is in a sleet zone and `actor_id not
  in combat.sleet_entered` (then adds it; `clear_turn_effects` discards the
  actor so the limit is once per turn). Both pick the first sleet zone at the
  square and roll the SRD Dexterity save with a fresh ability check
  (`modifier = ability mod`, `dc = zone.save_dc`, seeded d20) recording
  `SpellSaveResolved(character_id, spell_id="sleet_storm", ability="dex",
  total, dc, success)`. On failure apply PRONE with `source_id=zone.caster_id`
  via `apply_condition` (records `ConditionApplied`). Dead/defeated creatures
  are skipped. No effect modifiers/bless apply to these two saves (documented
  deviation).
- **Concentration in the storm**: in `_sleet_storm_turn_start`, if the
  creature is concentrating (`character.concentrating_on is not None`), it
  rolls a Constitution save against `zone.save_dc` (same fresh-save helper,
  `SpellSaveResolved(... ability="con" ...)`); on failure
  `break_concentration(caster, collector, "sleet_storm", combat, game)`.
  `BREAK_REASONS` gains `"sleet_storm"`.

### 2.3 Obscurity impact on attacks and sight checks

`vision.py`:
```python
def can_see_through_obscurity(combat, viewer_id, square, *,
    viewer_square=None, diagonal_rule="5_10_5") -> bool
    # True when square is not heavily obscured; when a straight-line
    # 60-ft darkvision/120-ft truesight (range-checked as in §2.1) lets the
    # viewer see through the obscurity there; darkness zones are pierced by
    # darkvision/truesight, fog_cloud and sleet_storm zones by neither.
def obscurity_attack_disadvantage(combat, attacker_id, target_id, *,
    diagonal_rule="5_10_5") -> bool
    # False without a board or when either id lacks a position.
    # True when the attacker's own square is heavily obscured and the
    # attacker cannot see through it, OR the target's square is heavily
    # obscured and the attacker cannot see through it.
def sight_check_disadvantage(combat, character_id) -> bool
    # True when the character's own square is heavily obscured and their
    # senses cannot see through it.
```
`obscurity_attack_disadvantage` folds `RollMode.DISADVANTAGE` into
`AttackResolver._attack_mode` and `SpellCastResolver._attack_mode` (combined
with the existing modes, so advantage+disadvantage cancel per R4 stacking).
`sight_check_disadvantage` folds DISADVANTAGE into `SearchResolver.resolve`
and into `AbilityCheckResolver.resolve` when `proposal.skill` is PERCEPTION
or INVESTIGATION (sight-based checks only; other checks unchanged).
Obscurity never blocks target validation or `line_of_sight` (walls rule) —
this is a documented deviation, since spells requiring "a creature you can
see" still validate by wall line of sight.

### 2.4 Detection spells (`detect`)

`Combat` gains no separate detection map: a detection spell stores an
`ActiveEffect` on the caster with `kind = detection_kind`, `modifiers =
EffectModifiers()`, `concentration = True`, `rounds_remaining = None`, and
`detection = DetectionResult(...)` (new additive field on `ActiveEffect`). The
concentration lifecycle removes it with the spell. `DetectionResult`:

```python
@dataclass(frozen=True)
class DetectionResult:
    spell_id: str
    kind: str                       # DETECTION_KINDS
    target_ids: tuple[CharacterId, ...] = ()
    direction: str = ""             # bearing_token for locate_creature, else ""
    distance_ft: int | None = None
```

`detect` rows all have `range_ft = 0`, `effect = "detect"`, a closed
`SpellData.detection_kind` in `DETECTION_KINDS = frozenset({"evil_and_good",
"poison_and_disease", "thoughts", "object", "creature"})`, concentration
true, `duration_rounds >= 1`. `detection_result(game, combat, actor,
detection_kind, target_id=None, *, diagonal_rule="5_10_5")` in `vision.py`:
- `evil_and_good`: living (`not is_dead()`), non-self creatures within 30 ft
  of the caster (board + positions required, else empty), not
  `divination_warded`, whose `creature_type` is in
  `PROTECTION_FROM_EVIL_TYPES` (the existing closed set), in roster order.
- `poison_and_disease`: living, non-self, not warded creatures within 30 ft
  carrying the POISONED condition, roster order (diseased creatures have no
  condition; no disease model).
- `thoughts`: living, non-self, not warded creatures within 30 ft that are not
  UNCONSCIOUS/INCAPACITATED/PETRIFIED, roster order.
- `object`: always empty (`target_ids=()`, `direction=""`, `distance_ft=None`):
  the engine has no object entities.
- `creature`: named `target_id` must exist; when positioned on the board
  within 1000 ft (`LOCATE_RANGE_FT = 1000`), alive, and not warded, the result
  holds that one id plus `direction = bearing_token(caster_square,
  target_square)` and `distance_ft = distance_ft(...)`; otherwise empty.
  `bearing_token` maps the dominant axis to `"n"/"e"/"s"/"w"` (ties
  `|dx| == |dy|` pick `"e"` for dx >= 0 else `"w"`; zero distance `""`).

Resolution (`_detect`): validate geometry per §4; compute the result at cast
time; store the `ActiveEffect`; record `SpellEffectApplied(kind="detect")` and
`DetectionResolved(character_id=actor.id, spell_id, detection_kind,
target_ids=tuple(str(i) for i in result.target_ids), direction,
distance_ft)` (the `character_id` marks the caster as recipient).

### 2.5 Remote sensors, scrying and mislead

`Combat.sensors: list[RemoteSensor]` (insertion order, one per sensor; a
mislead decoy also lives here):

```python
@dataclass(frozen=True)
class RemoteSensor:
    spell_id: str
    caster_id: CharacterId
    kind: str            # spell_id ("clairvoyance"/"arcane_eye"/"scrying")
                         # or "mislead_decoy"
    square: Square | None = None
    target_id: CharacterId | None = None
```

- `clairvoyance` (`sensor`, range 5280): the proposal must carry an in-bounds
  `origin` within range with wall line of sight from the caster; place
  `RemoteSensor(spell_id="clairvoyance", caster_id, kind="clairvoyance",
  square=origin)`, record `SensorPlaced`.
- `arcane_eye` (`sensor`, range 30): `origin` (else the square of the named
  `target_id` when given) must be in-bounds, non-wall, unoccupied, and within
  30 ft of the caster; wall line of sight is **not** required. Place
  `RemoteSensor(spell_id="arcane_eye", ..., square=origin)`, record
  `SensorPlaced`.
- `scrying` (`scry`, range 0, save `wis`, `save_success="none"`): geometry
  requires `target_id`; the target exists, is not the actor, is not dead, and
  is not `divination_warded` (`invalid_target` "target is warded by
  nondetection"); same-side targets are allowed (it is not a hostile attack).
  Resolution after `_start_concentration` rolls the target's Wisdom save
  through `_target_save` (records `SpellSaveResolved`); on failure place
  `RemoteSensor(spell_id="scrying", caster_id, kind="scrying",
  target_id=target.id)`, record `SensorPlaced`; on success no sensor.
- `mislead` (concentration self `buff`): stores the `mislead` ActiveEffect
  (which applies INVISIBLE through existing `INVISIBILITY_KINDS` handling) and
  places `RemoteSensor(spell_id="mislead", caster_id, kind="mislead_decoy",
  square=actor's square)` when the actor has a position, recording
  `SensorPlaced`.
- Concentration break (and recast) removes sensors through
  `remove_vision_state_of_caster` with `SensorRemoved(character_id=caster,
  spell_id)`.
- No remote-viewing, sensor movement (arcane eye move, mislead decoy move as a
  Bonus Action), decoy-perception or investigate-illusion rules are simulated;
  sensors are board-visible records to their caster only (§6).

## 3. Data model

```python
# src/domain/rules/effects.py (additive)
class EffectModifiers:
    senses: frozenset[str] = frozenset()
    divination_warded: bool = False
# combine_modifiers: senses union, divination_warded any()
EFFECT_KINDS.update({
    "darkvision": EffectModifiers(senses=frozenset({"darkvision"})),
    "see_invisibility": EffectModifiers(senses=frozenset({"see_invisibility"})),
    "true_seeing": EffectModifiers(
        senses=frozenset({"truesight", "see_invisibility", "darkvision"})
    ),
    "nondetection": EffectModifiers(divination_warded=True),
    "mislead": EffectModifiers(),
})
INVISIBILITY_KINDS |= {"mislead"}
INVISIBILITY_ACTION_END_KINDS = frozenset({"invisibility", "mislead"})

# src/domain/combat/state.py (additive)
ActiveEffect.detection: DetectionResult | None = None
Combat.zones: dict[tuple[CharacterId, str], ObscurityZone] = {}
Combat.sensors: list[RemoteSensor] = []
Combat.sleet_entered: set[CharacterId] = set()
# ObscurityZone, RemoteSensor, DetectionResult dataclasses per §2

# src/domain/rules/spells.py (additive)
SPELL_EFFECTS |= {"vision_zone", "detect", "sensor", "scry"}
SpellData.detection_kind: str = ""

# src/domain/combat/concentration.py
BREAK_REASONS |= {"sleet_storm"}
# break_concentration calls remove_vision_state_of_caster after staged cleanup:
#   zones -> ZoneRemoved, sensors -> SensorRemoved

# src/domain/events/events.py (past-tense frozen events)
ZoneCreated(character_id, spell_id, origin: Square, squares: tuple[Square, ...])
ZoneDispelled(character_id, spell_id, by_spell_id: str)
ZoneRemoved(character_id, spell_id)
SensorPlaced(character_id, spell_id, square: Square | None = None,
             target_id: CharacterId | None = None)
SensorRemoved(character_id, spell_id)
DetectionResolved(character_id, spell_id, detection_kind: str,
                  target_ids: tuple[str, ...], direction: str = "",
                  distance_ft: int | None = None)
```

New module `src/domain/rules/vision.py` holds `SENSES`, `SENSE_RANGE_FT`,
`DETECTION_KINDS`, `SENSOR_KINDS = frozenset({"clairvoyance", "arcane_eye"})`,
`LOCATE_RANGE_FT = 1000`, `SCAN_RANGE_FT = 30`, `ZoneRule`, `ZONE_RULES`,
`DISPEL_LEVEL_MAX`, and the pure helpers of §2 (`senses_for`,
`has_sense_within`, `can_see_invisible`, `can_see_ethereal`,
`invisible_applies`, `ethereal_target_allowed`, `divination_warded`,
`zone_at`, `is_heavily_obscured_at`, `is_difficult_terrain_at`,
`sleet_zone_at`, `can_see_through_obscurity`, `obscurity_attack_disadvantage`,
`sight_check_disadvantage`, `movement_cost_ft`, `bearing_token`,
`detection_result`, `place_zone`, `remove_vision_state_of_caster`). No state,
no dice, domain-pure.

Loader validation (`src/infrastructure/rules/loader.py`):
`vision_zone` requires non-empty `aoe`, `concentration = true`,
`duration_rounds >= 1`, `spell_id in ZONE_RULES` (`RulesetError` otherwise),
range `>= 1`, and no dice/save/condition/buff/choice/detection fields;
`detect` requires `range_ft == 0`, empty `aoe`, `concentration = true`,
`duration_rounds >= 1`, `detection_kind in DETECTION_KINDS`, and no
dice/save/condition/buff/choice fields; `sensor` requires `range_ft >= 1`,
empty `aoe`, `concentration = true`, `duration_rounds >= 1`,
`spell_id in SENSOR_KINDS`, no save/condition/buff/dice/choice/detection
fields; `scry` requires `range_ft == 0`, empty `aoe`, `concentration = true`,
`duration_rounds >= 1`, `spell_id == "scrying"`, `save_ability = "wis"`,
`save_success = "none"`, no dice/condition/buff/choice/detection fields, and
joins `_SAVE_EFFECTS`; `detection_kind` is rejected on every other effect
(`RulesetError`). `_buff_kind` accepts the five new `EFFECT_KINDS` keys
automatically; `_buff_duration` still requires duration or concentration.
`aoe` template validation already permits `sphere`/`cylinder`.

## 4. Resolver contracts and events

- `_geometry_check` gains an early branch: `detect`, `sensor`, `scry` route to
  `_vision_geometry_check(game, combat, spell, proposal)`; `vision_zone`
  keeps the existing `spell.aoe` route to `_aoe_geometry_check`.
  `_vision_geometry_check`:
  - `detect`: `detection_kind == "creature"` requires `proposal.target_id`
    naming an existing, non-actor, non-dead character (`invalid_target`);
    every other `detection_kind` rejects a non-None `target_id` with
    `invalid_target` "detection spell takes no target". No board/LOS/range
    check.
  - `sensor`: board required (`invalid_action`, "an area spell needs a battle
    map"); `origin = proposal.origin` or the square of `proposal.target_id`
    (must exist and be positioned); reject missing origin (`invalid_target`
    "the spell needs a target"); reject out-of-bounds/wall/out-of-range
    (`invalid_target`); `clairvoyance` requires `line_of_sight(board,
    actor_square, origin)` (`invalid_target`, "no line of sight to origin");
    `arcane_eye` requires an unoccupied square (`invalid_target`, "origin is
    occupied"). All rejections happen before the slot is spent.
  - `scry`: `proposal.target_id` required, target exists, `!= actor`, not
    dead, not `divination_warded`; all `invalid_target` (ward message "target
    is warded by nondetection"). No board/LOS/range requirement.
- `_TARGETED_EFFECTS` gains `"scry"`; `_targets` returns
  `(proposal.target_id,)` for `"scry"` when present, else `()`. `detect`,
  `sensor`, `vision_zone` are not targeted.
- `resolve`: when `spell.effect == "vision_zone"`, `squares =
  self._aoe_squares(...)` (alongside `aoe_save_damage`) and `targets = ()`.
  When `spell.concentration`, after `_start_concentration` (which broke the
  old concentration and its zone/sensor cleanup) and after the existing
  `buff` branch, call `self._apply_vision_effect(game, combat, collector,
  actor, spell, proposal, squares)` for effects in `_VISION_EFFECTS =
  {"vision_zone", "detect", "sensor", "scry"}`:
  - `vision_zone` → `_place_zone`: build `ObscurityZone(spell_id, actor.id,
    origin, squares, level=spell.level, save_dc=self._dc(actor))`, call
    `place_zone` (records `ZoneDispelled` per removed zone), store keyed
    `(actor.id, spell.spell_id)` and record `ZoneCreated`; record
    `SpellEffectApplied(kind="zone")`.
  - `detect` → `_detect`: `result = detection_result(game, combat, actor,
    spell.detection_kind, proposal.target_id,
    diagonal_rule=self._diagonal_rule)`; `add_effect(combat,
    ActiveEffect(spell_id, actor.id, actor.id,
    kind=spell.detection_kind, modifiers=EffectModifiers(),
    concentration=True, detection=result))`; record
    `SpellEffectApplied(kind="detect")` and `DetectionResolved`.
  - `sensor` → `_place_sensor`: append `RemoteSensor` and record
    `SensorPlaced`; record `SpellEffectApplied(kind="sensor")`.
  - `scry` → `_scry`: roll `_target_save(game, combat, collector, actor,
    target, spell)` (records `SpellSaveResolved`); on failure append
    `RemoteSensor(spell_id="scrying", caster_id=actor.id, kind="scrying",
    target_id=target.id)` and record `SensorPlaced`; record
    `SpellEffectApplied(kind="scry")` either way.
- `_dispatch_effect` returns immediately for `_VISION_EFFECTS` (their state
  lives in the post-concentration step); `mislead` uses the existing `buff`
  path, and `_apply_buff` additionally appends the decoy `RemoteSensor` and
  records `SensorPlaced` when `spell.buff_kind == "mislead"` and the target
  has a position.
- `concentration.break_concentration`: after `_clear_staged_conditions_of`,
  call `_clear_vision_state_of(caster.id, spell_id, combat, collector)` which
  calls `remove_vision_state_of_caster` and records `ZoneRemoved` /
  `SensorRemoved` for each removed record.
- Consult sites touched: `actions/attack.py`, `actions/spell_cast.py`,
  `actions/checks_actions.py`, `actions/move.py`, `combat/engine.py`
  (`start`, `advance_turn`, `resolve`), `combat/concentration.py` only.
- Events (past tense): `ZoneCreated`, `ZoneDispelled`, `ZoneRemoved`,
  `SensorPlaced`, `SensorRemoved`, `DetectionResolved`; existing
  `SpellCast`/`SlotSpent`/`ConcentrationStarted`/`ConcentrationBroken`/
  `SpellSaveResolved`/`ConditionApplied` chains unchanged. `SpellEffectApplied`
  `kind` values used: `"buff"`, `"zone"`, `"detect"`, `"sensor"`, `"scry"`.

## 5. The 17 spell rows (SRD 5.2, CC-BY-4.0)

All rows: `status = "active"`, `scaling = "none"`, empty damage fields
(`damage_die_count/size 0`, `damage_type ""`), `condition = ""`,
`save_success = ""` unless noted, `choices = []`, `ritual = false` unless
noted. `classes` lists only the shipped classes that have the spell (wizard
and/or cleric; row 48 completes the SRD lists). Durations in rounds (10 min =
100, 1 h = 600, 8 h = 4800, 1 min = 10). `range_ft` in feet (1 mile = 5280).

| `spell_id` | Lvl | casting_time | range | aoe | conc | dur | effect & fields |
|---|---|---|---|---|---|---|---|
| `detect_evil_and_good` | 1 | action | 0 | "" | true | 100 | `detect`; `detection_kind="evil_and_good"` |
| `detect_poison_and_disease` | 1 | action | 0 | "" | true | 100 | `detect`; `detection_kind="poison_and_disease"`, `ritual=true` |
| `fog_cloud` | 1 | action | 120 | `sphere(20)` | true | 600 | `vision_zone` |
| `darkness` | 2 | action | 60 | `sphere(15)` | true | 100 | `vision_zone` |
| `darkvision` | 2 | action | 5 | "" | false | 4800 | `buff`; `buff_kind="darkvision"` |
| `detect_thoughts` | 2 | action | 0 | "" | true | 10 | `detect`; `detection_kind="thoughts"` |
| `locate_object` | 2 | action | 0 | "" | true | 100 | `detect`; `detection_kind="object"` |
| `see_invisibility` | 2 | action | 0 | "" | false | 600 | `buff`; `buff_kind="see_invisibility"` |
| `clairvoyance` | 3 | action | 5280 | "" | true | 100 | `sensor` |
| `daylight` | 3 | action | 60 | `sphere(60)` | true | 600 | `vision_zone` |
| `nondetection` | 3 | action | 5 | "" | false | 4800 | `buff`; `buff_kind="nondetection"` |
| `sleet_storm` | 3 | action | 150 | `cylinder(20)` | true | 10 | `vision_zone` |
| `arcane_eye` | 4 | action | 30 | "" | true | 600 | `sensor` |
| `locate_creature` | 4 | action | 0 | "" | true | 600 | `detect`; `detection_kind="creature"` |
| `mislead` | 5 | action | 0 | "" | true | 600 | `buff`; `buff_kind="mislead"` |
| `scrying` | 5 | action | 0 | "" | true | 100 | `scry`; `save_ability="wis"`, `save_success="none"` |
| `true_seeing` | 6 | action | 5 | "" | false | 600 | `buff`; `buff_kind="true_seeing"` |

Classes: `detect_evil_and_good` `["cleric"]`; `detect_poison_and_disease`
`["cleric"]`; `fog_cloud` `["wizard"]`; `darkness` `["wizard"]`; `darkvision`
`["wizard"]`; `detect_thoughts` `["wizard"]`; `locate_object`
`["cleric", "wizard"]`; `see_invisibility` `["wizard"]`; `clairvoyance`
`["cleric", "wizard"]`; `daylight` `["cleric"]`; `nondetection`
`["wizard"]`; `sleet_storm` `["wizard"]`; `arcane_eye` `["wizard"]`;
`locate_creature` `["cleric", "wizard"]`; `mislead` `["wizard"]`; `scrying`
`["cleric", "wizard"]`; `true_seeing` `["cleric", "wizard"]`.

Casting-time deviations: `clairvoyance` and `scrying` are 10-minute casts in
the SRD; the engine has no out-of-combat casting-time model (the existing
"10-minute casting time" deviation), so both rows use `casting_time =
"action"` and cast in combat as an action. Only `detect_poison_and_disease`
keeps `ritual = true` (SRD 5.2 ritual tag); the ritual path is the existing
one.

## 6. Documented deviations (register entries)

Added to the coverage report `_DEVIATIONS` tuple and the
`tests/docs/test_rules_coverage.py` `DEVIATIONS` substrings in Task 6:

- no ambient light model: the four `vision_zone` spells are 2D zones on the
  board; `daylight`'s bright 60-ft radius is the zone (`sphere(60)`), its extra
  60-ft dim radius is not modeled, and ordinary light/darkness outside these
  zones has no light level; `daylight`/`darkness` only interact by overlapping
  dispel (new cast dispels the older eligible zone, level <= 3);
- obscurity is a roll-mode consult only: heavily obscured squares give attack
  rolls disadvantage (attacker or target inside, unless the viewer sees
  through the zone) and Perception/Investigation/Search checks disadvantage;
  obscurity never blocks `line_of_sight` or target validation, never applies
  the Blinded condition, and does not change hiding; `darkvision`/`truesight`
  see through `darkness` zones (range-checked) but not `fog_cloud` or
  `sleet_storm`;
- `sleet_storm` is a 2D `cylinder(20)` disc (no 40-ft height); its difficult
  terrain doubles the straight-line move cost only when the mover's current
  or destination square is in the zone (no path sampling; `ignores_difficult_terrain`
  waives it); its entry trigger fires only on a validated grid `move`, once
  per turn, and its start-of-turn/entry saves are fresh ability checks (no
  effect modifiers or bless), applying only Prone — the Speed 0 rider and
  forced-movement entry are not modeled; the start-of-turn Constitution save
  for concentration is rolled once per turn;
- `detect_evil_and_good`, `detect_poison_and_disease`, `detect_thoughts` scan
  only positioned creatures within 30 ft at cast time (snapshot, no repeat
  action); `detect_thoughts` reports presence only (no surface-thought
  reading, probing, or save); `detect_poison_and_disease` matches the
  POISONED condition (no disease model, no objects); `locate_object` always
  returns no hits (no object entities); `locate_creature` names a target id
  rather than parsing a description, returns one bearing/distance hit within
  1000 ft, and does not model running-water/lead/direct-path clauses;
- `clairvoyance`, `arcane_eye` and `scrying` place `RemoteSensor` records on
  the board; remote seeing/hearing through a sensor is not modeled, sensors do
  not move (no Arcane Eye move action), and scrying's familiarity/connection
  save modifiers and 10-minute casting time are not modeled (cast as an
  action); scrying targets same-side creatures and rejects `divination_warded`
  targets;
- `mislead` grants the INVISIBLE condition and a fixed decoy marker at the
  caster's square; invisibility ends on the caster's attack or spell cast like
  `invisibility` (row 33), the decoy's Bonus Action movement, appearance and
  Investigation/illusion clauses are not modeled;
- `nondetection` sets `divination_warded`, which excludes the creature from
  `detect` scans and rejects it as a `scry` target; it does not ward against
  attacks, `see_invisibility`/`true_seeing`, or sensors placed on a square;
- `true_seeing` grants `truesight` (120 ft: sees invisible, ethereal, through
  magical darkness); shapechanger/illusion/automatic-detection clauses are not
  modeled; `see_invisibility` sees invisible creatures only (not ethereal);
  `darkvision`'s extra target per slot above 2 is not modeled;
- the rows list only the shipped wizard/cleric classes until the class
  framework (row 48) completes the SRD class lists; `clairvoyance`/`scrying`
  10-minute casts become actions (existing 10-minute-casting deviation);
  material components are programme-wide out of scope.

## 7. Testing, events, coverage

New focused domain test modules (names are contracts):
`tests/domain/test_vision.py` (`test_senses_combine_and_darkvision_sees_through_darkness_zone`,
`test_see_invisibility_suppresses_invisible_condition_benefits`,
`test_truesight_sees_invisible_and_ethereal_within_120_feet`,
`test_nondetection_blocks_scry_and_detection_scans`),
`tests/domain/test_zones.py` (`test_fog_cloud_creates_heavily_obscured_zone_and_imposes_attack_disadvantage`,
`test_darkness_and_daylight_dispel_each_other_on_overlap_newest_wins`,
`test_concentration_break_removes_zone`,
`test_sleet_storm_difficult_terrain_doubles_move_cost`,
`test_sleet_storm_turn_start_save_prones_and_breaks_concentration`,
`test_sleet_storm_entry_triggers_once_per_turn`),
`tests/domain/test_detection.py` (`test_detect_evil_and_good_lists_types_within_30_feet`,
`test_detect_poison_and_disease_lists_poisoned_creatures`,
`test_detect_thoughts_lists_conscious_creatures`,
`test_locate_creature_gives_direction_and_distance`,
`test_locate_object_returns_empty`,
`test_detection_skips_warded_creatures`,
`test_detection_results_recorded_only_for_caster`),
`tests/domain/test_sensors.py` (`test_clairvoyance_places_sensor_with_line_of_sight`,
`test_arcane_eye_places_sensor_without_line_of_sight`,
`test_scrying_places_sensor_only_on_failed_save`,
`test_scrying_rejects_warded_target`,
`test_mislead_grants_invisibility_and_fixed_decoy`,
`test_concentration_break_removes_sensors`).
Extend `tests/domain/test_spell_cast.py`, `tests/domain/test_effects.py`,
`tests/domain/test_combat.py`, `tests/domain/test_events.py`,
`tests/infrastructure/rules/test_ruleset_loader.py`
(`test_loader_validates_vision_effect_fields`,
`test_loader_rejects_detection_kind_on_other_effects`,
`test_loader_requires_zone_and_sensor_kinds`),
`tests/application/agents/test_perception.py`
(`test_perception_projects_own_detections_and_sensors_only`),
`tests/application/test_game_service.py`
(`test_game_view_exposes_zones_and_detection_views`), renderer/web event
tests (`test_event_formatters_cover_vision_events`), and
`tests/conformance/test_spell_conformance.py`
(`test_vision_spell_rows_match_srd`, `test_zone_and_sense_conformance`,
`test_detection_and_sensor_conformance`; seeded d20s pin scrying and sleet
saves). No LLM involved.

Coverage (Task 6; adjust to whatever the regenerated report shows): all 17
rows carried a deferred reason in the two vision buckets before this row.
After row 32 the registry is 57 active / 228 deferred; rows 33-36 add 27 + 13
+ 3 + 11 = 54 active if they ship as designed (111 active / 174 deferred, row
36 design §7), so row 37 yields **128 active / 157 deferred of 285**. The
`"vision or sense effect is not in implemented vocabulary"` bucket drops 13 →
0 and `"vision-blocking or light-level effect is not in implemented
vocabulary"` drops 4 → 0; remove both empty buckets from `_DEFERRED_GAPS` and
`DEFERRED_BUCKETS`; regenerate the report bytes in lockstep. No new
`ActionType` is added (all 19 actions stay live).
