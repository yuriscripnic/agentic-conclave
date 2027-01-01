# Illusions — design

Date: 2026-12-31
Programme: Part V - Full SRD 5.2 Completeness, row 40.
Authorities: `CLAUDE.md`, SRD 5.2 (CC-BY-4.0), `docs/rules-coverage.md`, the R9
spell design (`2026-10-16-rules-core-r9-spells-design.md`), the row-33
effect-modifier layer design (`2026-12-31-effect-modifier-layer-design.md`),
the row-36 mobility design (`2026-12-31-mobility-and-teleport-design.md`), the
row-37 vision/light/detection design
(`2026-12-31-vision-light-detection-design.md`), and the row-39
conditions/power-words design (`2026-12-31-conditions-power-words-design.md`).
Rows 32-39 are complete at execution time: this plan builds on
`Combat.effects` / `ActiveEffect` / `EffectModifiers`, `Combat.zones` /
`Combat.sensors` / `RemoteSensor`, `vision.py` (`senses_for`, `SENSE_RANGE_FT`,
`sight_check_disadvantage`), `domain.rules.mobility.effective_speed_ft`,
`CombatEngine._sleet_storm_*` turn/move hooks, and row 39's `ActionType.STUDY`
/ `StudyResolver`.

## 1. Scope

Activate the 8 deferred SRD 5.2 illusion spells:

| Spell | Lvl | Cast | Range | Area | Conc | Dur (rounds) | Deterministic contract |
|---|---|---|---|---|---|---|---|
| `minor_illusion` | 0 | action | 30 | "" | no | 10 | one `Illusion` at the origin square (sound/image not distinguished) |
| `silent_image` | 1 | action | 60 | `cube(15)` | yes | 100 | figment cube; movable by action |
| `major_image` | 3 | action | 120 | `cube(20)` | yes | 100 | figment cube; movable by action |
| `programmed_illusion` | 6 | action | 120 | `cube(30)` | no | 0 (until dispelled) | dormant figment cube; fixed enter/turn-start trigger; 50-round performance, 100-round cooldown |
| `project_image` | 7 | action | 2640000 | "" | yes | 14400 | projection record on an unoccupied square; movable up to twice Speed by action |
| `disguise_self` | 1 | action | 0 | "" | no | 600 | appearance illusion on the caster |
| `seeming` | 5 | action | 30 | "" | no | 4800 | appearance illusion on 1-12 visible creatures |
| `hallucinatory_terrain` | 4 | action | 300 | `cube(150)` | no | 14400 | terrain illusion cube; entering a square or Study reveals it |

`mislead` belongs to row 37 (`Combat.sensors`/`RemoteSensor`) and is not part
of this row.

New vocabulary: one `SPELL_EFFECTS` verb (`illusion`), one additive
`SpellData` field (`targets_up_to`), one combat record/map
(`Combat.illusions`, `Illusion`), five events (`IllusionCreated`,
`IllusionMoved`, `IllusionRemoved`, `IllusionTriggered`, `IllusionDiscerned`),
two `ActionType` members (`MOVE_ILLUSION`, `STUDY_ILLUSION`) with their
proposals/resolvers, additive view/perception fields
(`CombatView.illusions`, `AgentPerception.illusions`, `IllusionView`).

Out of scope: a 3D/sensory scene model, an appearance/description vocabulary,
objects and touch actions, attack targeting of illusions, remote viewing or
spell casting through `project_image`, `dispel_magic` (row 47), turning
illusions into conditions or statblock changes, class-list completion
(row 48), material components (programme non-goal), and any LLM/AI in rules.

## 2. Engine rulings

### 2.1 Illusion model and closed vocabulary

New domain-pure module `src/domain/rules/illusions.py`:

```python
ILLUSION_KINDS = frozenset({
    "minor_illusion", "silent_image", "major_image", "programmed_illusion",
    "project_image", "disguise_self", "seeming", "hallucinatory_terrain",
})
APPEARANCE_ILLUSIONS = frozenset({"disguise_self", "seeming"})
MOVABLE_ILLUSIONS = frozenset({"silent_image", "major_image", "project_image"})
PHYSICAL_REVEAL_SPELLS = frozenset({
    "minor_illusion", "silent_image", "major_image", "programmed_illusion",
    "project_image", "hallucinatory_terrain",
})
PROGRAMMED_TRIGGER_SPELL = "programmed_illusion"
ILLUSION_PERFORMANCE_ROUNDS = 50     # 5 minutes
ILLUSION_COOLDOWN_ROUNDS = 100       # 10 minutes
STUDY_CREATURE_RANGE_FT = 30
STUDY_ILLUSION_RANGE_FT = 60
TRUESIGHT_RANGE_FT = 120             # SENSE_RANGE_FT["truesight"]
ILLUSION_DISCERN_SOURCES = frozenset({"study", "physical"})
ILLUSION_END_REASONS = frozenset({"duration", "concentration", "replaced"})
```

`Combat` gains one map keyed like `Combat.zones` (one record per caster/spell;
a recast replaces; `dict` preserves insertion order for deterministic
iteration):

```python
@dataclass(frozen=True)
class Illusion:
    spell_id: str
    caster_id: CharacterId
    origin: Square | None = None          # figment/projection/terrain anchor
    squares: tuple[Square, ...] = ()      # template squares (cube) or (origin,)
    target_ids: tuple[CharacterId, ...] = ()  # appearance illusions' subjects
    level: int = 0
    save_dc: int = 0                      # caster's spell save DC at cast time
    concentration: bool = False
    rounds_remaining: int | None = None   # None = concentration or permanent
    active: bool = True                   # False only for dormant programmed
    cooldown_remaining: int = 0           # programmed post-performance lockout
    aware: frozenset[CharacterId] = frozenset()  # observers who discerned it
```

`Combat.illusions: dict[tuple[CharacterId, str], Illusion] = field(default_factory=dict)`.
`(caster_id, spell_id)` is the key. A spell's kind is its closed `spell_id`
(the row-37 sensor convention); no separate `illusion_kind` data field is
needed. `character.concentrating_on` and the row-33 effect cleanup are not
reused for the record: illusions live only in `Combat.illusions`.

Pure helpers in `illusions.py` (state mutation only through these; no dice):

```python
def illusion_key(caster_id, spell_id) -> tuple[CharacterId, str]
def get_illusion(combat, caster_id, spell_id) -> Illusion | None
def put_illusion(combat, illusion: Illusion) -> None
def remove_illusion(combat, caster_id, spell_id) -> Illusion | None
def remove_illusion_state_of_caster(combat, caster_id, spell_id) -> list[Illusion]
def illusions_of_caster(combat, caster_id) -> list[Illusion]
def appearance_illusion_on(combat, target_id) -> Illusion | None
def illusions_at_square(combat, square, *, active_only=True) -> list[Illusion]
def illusion_squares(board, origin, spec, anchor=None) -> tuple[Square, ...]
    # spec "" -> (origin,); else template_squares(board, origin, spec,
    # anchor if anchor is not None else origin, None), sorted
def anchor_squares(combat, illusion) -> tuple[Square, ...]
    # appearance: positions of target_ids; else squares or (origin,) if origin
def is_illusion_discerned(combat, observer_id, illusion, *, diagonal_rule="5_10_5") -> bool
    # True if observer is the caster, in illusion.aware, or has truesight:
    # senses_for(combat, observer_id) contains "truesight" AND (no board,
    # observer/anchor square missing, empty anchors, or any anchor square
    # within SENSE_RANGE_FT["truesight"] of the observer's square)
def mark_illusion_aware(illusion, observer_id) -> Illusion
def reveal_illusion_to(combat, collector, illusion, observer_id, source="physical") -> bool
    # no-op False for the caster or an already-aware observer; else replace
    # the stored record and record IllusionDiscerned(source=source)
def discern_on_enter(combat, actor_id, collector) -> list[Illusion]
    # positioned actor only: for each other caster's active record with
    # spell_id in PHYSICAL_REVEAL_SPELLS whose squares (or origin) contain
    # the actor's square, reveal it to the actor with source="physical"
def trigger_programmed_illusions(combat, actor_id, collector) -> list[Illusion]
    # positioned actor only: for each dormant (active=False) programmed_illusion
    # with cooldown_remaining == 0, caster_id != actor_id, and actor square in
    # squares (or origin): replace with active=True,
    # rounds_remaining=ILLUSION_PERFORMANCE_ROUNDS, cooldown_remaining=0 and
    # record IllusionTriggered(character_id=caster_id, spell_id, origin)
def tick_caster_illusions(combat, caster_id) -> tuple[list[Illusion], list[Illusion]]
    # returns (expired, dormant_finished). Skips concentration records. For
    # active timed records: rounds_remaining -= 1; at 0, programmed records
    # become active=False, rounds_remaining=None,
    # cooldown_remaining=ILLUSION_COOLDOWN_ROUNDS (dormant_finished); all
    # others are removed (expired). For inactive records with
    # cooldown_remaining > 0: decrement it in place (replace).
```

### 2.2 Casting, storage and lifecycle

All 8 rows use `effect = "illusion"`. `SpellCastResolver` gets
`_apply_illusion(game, combat, collector, actor, spell, proposal)` called in
`resolve` **after** the existing `if spell.concentration:` block (so a new
concentration cast first breaks the old concentration and its cleanup removes
the old record; a same-spell recast never deletes its own fresh record).
`_dispatch_effect` returns immediately for `spell.effect == "illusion"`;
`_targets` returns `(actor.id,)` for `disguise_self`, `tuple(proposal.target_ids)`
for `seeming`, and `()` for the other six. `illusion` is not added to
`_TARGETED_EFFECTS`.

Stored records:

| spell | origin/squares | target_ids | concentration | rounds_remaining | active |
|---|---|---|---|---|---|
| `minor_illusion` | `(origin,)` | `()` | false | 10 | true |
| `silent_image` | cube(15) | `()` | true | None | true |
| `major_image` | cube(20) | `()` | true | None | true |
| `programmed_illusion` | cube(30) | `()` | false | None | false |
| `project_image` | `(origin,)` | `()` | true | None | true |
| `disguise_self` | `None` / `()` | `(actor.id,)` | false | 600 | true |
| `seeming` | `None` / `()` | `proposal.target_ids` | false | 4800 | true |
| `hallucinatory_terrain` | cube(150) | `()` | false | 14400 | true |

`save_dc = self._dc(actor)` on every record; `level = spell.level`. Before
storing, an existing record at `(actor.id, spell.spell_id)` is removed and
`IllusionRemoved(character_id=actor.id, spell_id, reason="replaced")` is
recorded. Store via `put_illusion`, then record `IllusionCreated(character_id=
actor.id, spell_id, origin=origin, squares=squares, target_ids=target_ids)` and
`SpellEffectApplied(kind="illusion")` — `character_id` is each affected target
for `disguise_self`/`seeming` (one event per target), and the caster for the
other six.

Durations (non-concentration) tick at the end of the **caster's** turn in
`CombatEngine.advance_turn` (before `TurnEnded`, after recovery saves); expired
records record `IllusionRemoved(..., reason="duration")`. Concentration records
never tick (the engine-wide concentration-duration deviation) and are removed
by `concentration.break_concentration` (after the row-37 vision cleanup) via
`remove_illusion_state_of_caster`, recording
`IllusionRemoved(..., reason="concentration")`. `programmed_illusion` is
permanent until it triggers and completes a performance; after
`ILLUSION_PERFORMANCE_ROUNDS` it returns dormant and its
`cooldown_remaining` counts down on the caster's later turn ends; while
dormant or cooling down it is imperceptible and cannot be studied.

### 2.3 Discernment: Study, truesight and physical interaction

Per-observer state is `Illusion.aware`; awareness persists until the record is
replaced or removed (no re-belief). `is_illusion_discerned` is the single
consult for truesight: `true_seeing` (row 37's `truesight` sense) automatically
discerns any illusion within 120 ft of its anchor (`anchor_squares`; without a
board or anchor positions, any truesight sees through every illusion). This
supersedes row 37's note that truesight's illusion clause was unmodeled.

New action `ActionType.STUDY_ILLUSION = "study_illusion"` (category ACTION,
`StudyIllusionProposal(actor_id, target_id=None, square=None)`) is the SRD
Study action aimed at an illusion; row 39's self-only `study` action stays
unchanged. Validation requires exactly one of `target_id`/`square`:
- `target_id`: the target exists and `appearance_illusion_on(combat,
  target_id)` returns an active record (else `invalid_target` "no illusion to
  study"); any creature, including the actor, may be named. With a board, both
  must be positioned and within `STUDY_CREATURE_RANGE_FT` (30 ft) with wall
  line of sight; missing/out-of-range/LOS reject `invalid_target` /
  `out_of_range` / `no_line_of_sight`.
- `square`: a board is required; the first active illusion (other than
  appearance records; insertion order) whose `origin == square` or whose
  `squares` contain `square` is the subject (else `invalid_target` "no
  illusion to study"). The actor may be inside the illusion's squares/origin;
  otherwise within `STUDY_ILLUSION_RANGE_FT` (60 ft) and line of sight from
  the actor's square.
Resolution spends the action, rolls Intelligence (Investigation) against the
illusion's `save_dc` using the same modifiers as `AbilityCheckResolver`
(INT modifier + proficiency bonus if proficient in Investigation, guidance d4
consumed once, `check_roll_mode` for INT, row-37
`sight_check_disadvantage(combat, actor.id)`, blinded sight auto-fail), and
records `AbilityCheckRequested(ability=INT, skill="investigation")` /
`AbilityCheckResolved`. It always records `IllusionDiscerned(character_id=
actor.id, spell_id, caster_id=illusion.caster_id, success=check.success,
source="study")`; on success adds the actor to `aware`.

Physical interaction is deterministic: a positioned creature that enters
(non-MOVE grid resolution or `move_illusion` onto it) or starts its turn in a
non-appearance record's `squares`/origin is revealed to that creature
(`IllusionDiscerned(source="physical")`); the caster is never marked. There is
no touch/interact action and no appearance physical-inspection path (Study
only). Programmed triggers are checked before physical reveal so a creature
that triggers the illusion immediately sees through it.

### 2.4 Moving an illusion (`move_illusion`)

New action `ActionType.MOVE_ILLUSION = "move_illusion"` (category ACTION) and
`MoveIllusionProposal(actor_id, spell_id, square)` in `base.py`. New resolver
`MoveIllusionResolver` in `src/domain/rules/actions/illusion_actions.py`
(`__init__(self, ruleset: Ruleset | None = None, diagonal_rule="5_10_5")`,
`action_type = ActionType.MOVE_ILLUSION`), registered in
`CombatEngine.__init__` and exported from `domain.rules.actions`.

Validation order (all rejections before spending the action):
`validate_turn`; board required (`invalid_action`, "moving an illusion needs a
battle map"); actor positioned (`invalid_action`); record exists via
`get_illusion(combat, actor.id, spell_id)` (`invalid_action`, "you have no
such illusion"); `spell_id in MOVABLE_ILLUSIONS` (`invalid_action`, "that
illusion cannot be moved"); a concentration record requires
`actor.concentrating_on == spell_id` (`invalid_action`); destination in bounds
and not a wall (`invalid_target`); for `silent_image`/`major_image` the
destination is within the spell row's `range_ft` of the actor (`out_of_range`)
and has wall line of sight from the actor (`no_line_of_sight`); for
`project_image` the distance from the record's current `origin` is at most
`2 * effective_speed_ft(combat, actor)` (`out_of_range`) with no LOS
requirement. `silent_image`/`major_image` need `self._ruleset` (reject
`invalid_action` "no ruleset is loaded" when absent).

Resolution: uses the action (`combat.economy.use(ActionType.MOVE_ILLUSION)`),
recomputes `squares = illusion_squares(board, square, spell.aoe, square)`
(project_image's empty `aoe` yields `(square,)`), replaces the record preserving
`aware`/`active`/`level`/`save_dc`, records
`IllusionMoved(character_id=actor.id, spell_id, origin=square,
squares=squares)`, then reveals the moved illusion to any other positioned
creature whose square is in the new squares (`source="physical"`).

### 2.5 Engine hooks and concentration cleanup

- `CombatEngine.resolve`: after resolving a valid `MoveProposal`, call
  `_illusion_entered(game, combat, collector, mover_id)` (mirrors row 37's
  `_sleet_storm_entered`): `trigger_programmed_illusions(combat, actor_id,
  collector)` then `discern_on_enter(combat, actor_id, collector)`. Any other
  action leaves illusions untouched.
- `CombatEngine.start` (first actor after `TurnStarted`) and
  `CombatEngine.advance_turn` (each new actor after `TurnStarted`): call
  `_illusion_turn_start(game, combat, collector, actor_id)` with the same two
  calls.
- `CombatEngine.advance_turn` before `TurnEnded` (after
  `_roll_recovery_saves`): call `_illusion_turn_end(combat, collector,
  actor_id)` -> `tick_caster_illusions`; record `IllusionRemoved(character_id=
  actor_id, spell_id, reason="duration")` for each expired record.
- `concentration.break_concentration`: after the row-37 vision cleanup, call
  `_clear_illusion_state_of(caster.id, spell_id, combat, collector)` which
  removes `remove_illusion_state_of_caster(combat, caster_id, spell_id)` and
  records `IllusionRemoved(character_id=caster_id, spell_id,
  reason="concentration")` per removed record. Recasting a concentration
  illusion follows the §2.2 ordering (break first, then `_apply_illusion`).
- No other consult site reads `Combat.illusions`: illusions do not block
  movement, occupancy, line of sight, target validation, or change row-37
  `is_difficult_terrain_at`; they grant no conditions and no attack modifiers.

### 2.6 Application projection

`application.views.IllusionView` (frozen):
`spell_id: str`, `caster_id: str | None`, `origin: tuple[int, int] | None`,
`squares: tuple[tuple[int, int], ...]`, `target_ids: tuple[str, ...]`,
`active: bool`, `concentration: bool`, `rounds_remaining: int | None`.
`CombatView.illusions: tuple[IllusionView, ...] = ()` lists every record in
insertion order (for the UI/GM). `AgentPerception.illusions:
tuple[IllusionView, ...] = ()` lists only records where the actor is the caster
or `is_illusion_discerned(combat, actor_id, illusion)` is true; unseen illusions
are not projected (there is no apparent-image substrate, so agents receive no
prompt representation of an illusion they have not discerned).
`GameService._proposal_from` maps `action_type == "move_illusion"` to
`MoveIllusionProposal(actor_id, spell_id, Square(*square))` (requiring
`spell_id` and `square`, else `InvalidActionError`) and
`action_type == "study_illusion"` to `StudyIllusionProposal(actor_id,
target_id=command.target_id, square=Square(*command.square) if command.square
else None)` before the generic-action fallback; both use existing
`SubmitActionCommand` carry fields (`spell_id`, `square`, `target_id`).

## 3. Data model, loader validation and events

```python
# src/domain/rules/spells.py (additive)
SPELL_EFFECTS |= {"illusion"}
SpellData.targets_up_to: bool = False   # 1..targets_count targets allowed

# src/domain/combat/state.py (additive)
Combat.illusions: dict[tuple[CharacterId, str], Illusion] = {}
# Illusion dataclass per §2.1

# src/domain/events/events.py (past-tense frozen events)
IllusionCreated(character_id, spell_id, origin: Square | None = None,
                squares: tuple[Square, ...] = (),
                target_ids: tuple[CharacterId, ...] = ())
IllusionMoved(character_id, spell_id, origin: Square,
              squares: tuple[Square, ...] = ())
IllusionRemoved(character_id, spell_id, reason: str = "")
IllusionTriggered(character_id, spell_id, origin: Square | None = None)
IllusionDiscerned(character_id, spell_id, caster_id: CharacterId,
                  success: bool = True, source: str = "study")
# character_id in IllusionDiscerned is the observer (the acting creature).
```

Loader validation (`src/infrastructure/rules/loader.py`):
`_MULTI_TARGET_EFFECTS |= {"illusion"}` so `seeming` may carry
`targets_count = 12` with empty `aoe`; new `_illusion_fields` validates every
`effect == "illusion"` row: `spell_id in ILLUSION_KINDS`, empty `choices` /
`buff_kind` / `condition` / `save_ability` / `save_success` / `damage_type`,
zero damage dice, and the per-spell shape:

| spell_id | range_ft | aoe | concentration | duration_rounds | targets | targets_up_to |
|---|---|---|---|---|---|---|
| `minor_illusion` | >= 1 | "" | false | >= 1 | 1 | false |
| `silent_image` | >= 1 | `cube(15)` | true | >= 1 | 1 | false |
| `major_image` | >= 1 | `cube(20)` | true | >= 1 | 1 | false |
| `programmed_illusion` | >= 1 | `cube(30)` | false | 0 | 1 | false |
| `project_image` | >= 1 | "" | true | >= 1 | 1 | false |
| `disguise_self` | 0 | "" | false | >= 1 | 1 | false |
| `seeming` | >= 1 | "" | false | >= 1 | 12 | true |
| `hallucinatory_terrain` | >= 1 | `cube(150)` | false | >= 1 | 1 | false |

`targets_up_to` is read as a boolean (default false) and rejected
(`RulesetError`) on every non-`seeming` row; any mismatch in the table above
raises `RulesetError`. `_scaling` still requires `scaling = "cantrip"` at
level 0 and `"none"` elsewhere; deferred rows keep loading on identity fields.

## 4. Resolver contracts, geometry and events

- `_geometry_check` gains an early branch before `weapon_attack`/`aoe`:
  `if spell.effect == "illusion": return self._illusion_geometry_check(...)`.
  `_illusion_geometry_check`:
  - `disguise_self`: `range_ft == 0`; require `proposal.target_id ==
    proposal.actor_id` (`invalid_target`, "disguise_self targets yourself");
    no board.
  - `seeming`: `proposal.target_ids` must have 1..`targets_count` (12) unique
    ids (`invalid_action` "the spell needs between 1 and 12 targets"); each
    target exists and is not dead (`invalid_target`); with a board each target
    must be positioned, within `range_ft` (30 ft) of the caster, and have wall
    line of sight (`invalid_target` / `out_of_range` / `no_line_of_sight`);
    without a board only the identity checks apply. No side restriction.
  - all other six: board required (`invalid_action`, "an illusion needs a
    battle map"); actor positioned; origin = `proposal.origin` when given, else
    the square of `proposal.target_id` when given (the target must exist and
    be positioned, else `invalid_target`); missing origin is `invalid_target`
    "the spell needs an origin square"; origin in bounds, not a wall, within
    `range_ft`, and wall line of sight from the caster (`invalid_target`);
    `project_image` additionally requires an unoccupied square (`invalid_target`,
    "origin is occupied").
- `_apply_illusion`: computes `origin`/`squares` (placement: `anchor =
  positions[proposal.target_id]` when that target is positioned else origin;
  `illusion_squares(board, origin, spell.aoe, anchor)`), sets
  `save_dc = self._dc(actor)`, target ids, concentration/rounds/active per
  §2.2 (the computed origin/squares/target ids ride `IllusionCreated`),
  replaces any existing record (recording `IllusionRemoved(reason=
  "replaced")`), stores it and records `SpellEffectApplied(kind="illusion")`
  per §2.2. `resolve` calls it after the concentration block for every
  `spell.effect == "illusion"`.
- `MoveIllusionResolver` and `IllusionStudyResolver` follow §2.4 and §2.3;
  both are registered in `CombatEngine.__init__`, exported from
  `domain.rules.actions` (`_LAZY`/`__all__`), listed in
  `coverage_report._resolver_classes` (action list gains `move_illusion` and
  `study_illusion`).
- Events are the five frozen past-tense classes above; existing
  `SpellCast`/`SlotSpent`/`ConcentrationStarted`/`ConcentrationBroken`/
  `AbilityCheckRequested`/`AbilityCheckResolved` chains stay unchanged.
  `SpellEffectApplied.kind` uses `"illusion"` only. `IllusionRemoved.reason` is
  in `ILLUSION_END_REASONS`; `IllusionDiscerned.source` is in
  `ILLUSION_DISCERN_SOURCES`.

## 5. The 8 spell rows (SRD 5.2, CC-BY-4.0)

All rows: `status = "active"`, `casting_time = "action"`, `ritual = false`,
`effect = "illusion"`, empty damage/save/condition/choice fields
(`damage_die_count/size 0`, `damage_type ""`, `save_ability ""`,
`save_success ""`, `condition ""`, `scaling = "none"` except `minor_illusion`
level 0 which requires `scaling = "cantrip"`), `classes = ["wizard"]` (the
only shipped class that has each spell; row 48 completes the SRD lists).
`targets_count = 1` except `seeming` (`12`, `targets_up_to = true`).
`project_image` range is 500 miles encoded as `range_ft = 2640000`.
Durations in rounds: 10 min = 100, 1 h = 600, 8 h = 4800, 24 h = 14400;
`programmed_illusion` "until dispelled" is `duration_rounds = 0` (permanent,
no concentration).

| `spell_id` | Lvl | range_ft | aoe | conc | dur | targets_up_to |
|---|---|---|---|---|---|---|
| `minor_illusion` | 0 | 30 | "" | false | 10 | false |
| `silent_image` | 1 | 60 | `cube(15)` | true | 100 | false |
| `major_image` | 3 | 120 | `cube(20)` | true | 100 | false |
| `programmed_illusion` | 6 | 120 | `cube(30)` | false | 0 | false |
| `project_image` | 7 | 2640000 | "" | true | 14400 | false |
| `disguise_self` | 1 | 0 | "" | false | 600 | false |
| `seeming` | 5 | 30 | "" | false | 4800 | true (targets_count 12) |
| `hallucinatory_terrain` | 4 | 300 | `cube(150)` | false | 14400 | false |

Execution begins by verifying each row against the CC-BY-4.0 SRD 5.2 text
(level, class list, casting time, range, area, concentration, duration,
save/attack absence). Verified points: `minor_illusion` is a cantrip lasting 1
minute; `silent_image` is concentration 10 min in a 15-ft cube;
`major_image` is concentration 10 min in a 20-ft cube;
`programmed_illusion` is until dispelled in a 30-ft cube with no concentration;
`project_image` is concentration up to 1 day at 500 miles; `disguise_self` is
1 hour at Self; `seeming` is 8 hours at 30 ft (the 12-target cap is an engine
bound; if the SRD says "any number", record that cap in the deviation line);
`hallucinatory_terrain` is 24 hours at 300 ft in a 150-ft cube. If wording
differs during verification, update the data row and the deviation register
together; never silently ship an unverified clause.

## 6. Documented deviations (register entries)

Added to the coverage report `_DEVIATIONS` tuple and the
`tests/docs/test_rules_coverage.py` `DEVIATIONS` substrings in Task 6:

- deterministic illusions are records, not a sensory scene: they never block
  movement, occupancy, line of sight, or target validation, cannot be attacked
  or damaged, and use 2D cube templates (no height);
- `disguise_self` and `seeming` change appearance only (no condition,
  invisibility, statblock, or creature-type change); `seeming` assumes named
  targets are willing (no unwilling Charisma save) and caps targets at 12;
  appearance physical inspection is not modeled (Study only);
- Study is exposed as `study_illusion` (row 39's `study` stays self-only),
  with pinned ranges 30 ft for appearance creatures and 60 ft for
  square-anchored illusions plus line of sight; awareness is per observer and
  persists until the illusion ends or is recast; studying an already-discerned
  illusion still rolls;
- truesight automatically discerns visual illusions within 120 ft of their
  anchor (no board: all); this supersedes row 37's unmodeled truesight
  illusion clause;
- physical interaction is entering or starting a turn in an illusion's
  square(s) (or moving an image onto a creature), which reveals it to that
  creature; there is no touch/interact action;
- `minor_illusion`'s sound and image share one record at the origin square
  (no 5-ft cube extent, discrete sounds, or dismiss action);
- `silent_image` and `major_image` move only through `move_illusion` (action)
  to a square within range with line of sight; appearance alteration,
  `major_image`'s temperature/smell, and narrative behavior are not modeled;
- `programmed_illusion` is permanent with a fixed trigger (first non-caster
  entering or starting its turn in the cube); its scripted performance is 50
  rounds and reactivation cooldown 100 rounds; "until dispelled" has no
  dispel path until row 47;
- `project_image` is a concentration record on an unoccupied square; image
  damage/2d6 psychic feedback, remote seeing/hearing, sense switching, and
  casting through the image are not modeled; its action move covers up to
  twice Speed via `effective_speed_ft`, and the 500-mile range still requires
  a battle map;
- `hallucinatory_terrain` is a 2D 150-ft cube that does not change actual
  difficult terrain, movement, or row-37 zone lookups; entering any area
  square reveals it physically;
- every illusion row except `disguise_self`/`seeming` requires a battle map
  and line of sight from the caster to the origin (SRD requires sight only for
  `major_image`/`project_image`; extended here); non-concentration illusions
  tick at the end of the caster's turn and concentration illusions persist
  while concentration holds; rows list only wizard until row 48; material
  components are programme-wide non-goals.

## 7. Testing, events, coverage

New focused domain test modules (names are contracts):
`tests/domain/test_illusions.py` —
`test_illusion_vocabulary_is_closed_and_state_is_isolated`,
`test_illusion_squares_use_cube_template_and_single_square_fallback`,
`test_truesight_discerns_illusions_within_120_feet`,
`test_mark_aware_and_tick_illusions_exhaust_duration_and_cooldown`,
`test_entering_an_illusion_reveals_it_physically`,
`test_programmed_illusion_triggers_on_enter_and_turn_start`,
`test_programmed_illusion_performance_and_cooldown_tick_on_casters_turn_end`,
`test_non_concentration_illusion_expires_at_duration`,
`test_move_illusion_relocates_movable_illusions_within_range`,
`test_move_illusion_project_image_uses_twice_speed`,
`test_move_illusion_action_is_registered_and_spends_action`,
`test_move_illusion_rejects_invalid_targets_without_spending_action`,
`test_study_illusion_defines_appearance_illusion_with_investigation_check`,
`test_study_illusion_rejects_unknown_or_out_of_range_illusion`,
`test_study_illusion_consumes_action_and_respects_sight_disadvantage`.
Extend `tests/domain/test_spell_cast.py` (`test_minor_illusion_creates_timed_figment_record`,
`test_silent_image_and_major_image_are_concentration_cubes`,
`test_programmed_illusion_is_dormant_and_permanent`,
`test_project_image_requires_unoccupied_square_and_concentration`,
`test_disguise_self_and_seeming_create_appearance_records`,
`test_seeming_accepts_up_to_twelve_visible_targets`,
`test_hallucinatory_terrain_covers_cube_and_ticks_duration`,
`test_illusion_casts_reject_without_board_or_target_before_slot`),
`tests/domain/test_combat.py` /
`tests/domain/test_concentration.py` (`test_concentration_break_removes_illusions`,
`test_illusion_turn_hooks_reveal_and_trigger_in_combat`),
`tests/domain/test_events.py` (`test_illusion_events_are_frozen_and_past_tense`),
`tests/infrastructure/rules/test_ruleset_loader.py`
(`test_loader_validates_illusion_rows`,
`test_loader_rejects_illusion_fields_and_uses`,
`test_loader_rejects_targets_up_to_on_other_effects`,
`test_illusion_rows_load_active_with_srd_fields`),
`tests/application/test_game_service.py`
(`test_game_view_exposes_illusion_views`,
`test_move_illusion_and_study_illusion_actions_round_trip`),
`tests/application/agents/test_perception.py`
(`test_perception_projects_only_own_or_discerned_illusions`),
`tests/interfaces/web/test_event_feed.py`
(`test_event_formatters_cover_illusion_events`), and
`tests/conformance/test_spell_conformance.py`
(`test_illusion_spell_rows_match_srd`,
`test_illusion_cast_duration_and_move_conformance`,
`test_study_truesight_and_physical_discernment_conformance`,
`test_programmed_illusion_trigger_and_cooldown_conformance`; seeded d20s pin
Study checks). No LLM involved.

Coverage (Task 6; adjust to whatever the regenerated report shows): rows 33-39
are complete before this row; expected counts are 156 active / 129 deferred of
285 before row 40 and **164 active / 121 deferred** after. The
`"sustained illusion is not in implemented vocabulary"` bucket drops 4 -> 0
(remove it from `_DEFERRED_GAPS` and `DEFERRED_BUCKETS`);
`"effect is not in implemented vocabulary"` shrinks by 1 (`minor_illusion`) and
`"transformation or terrain change is not in implemented vocabulary"` shrinks
by 3 (`disguise_self`, `seeming`, `hallucinatory_terrain`); remove any bucket
that reaches zero. The action list gains `move_illusion` and `study_illusion`
(update the action count assertion in `tests/docs/test_rules_coverage.py`);
update `DEFERRED_BUCKETS` and the `test_active_deferred_split_matches_curation`
counts, regenerate `docs/rules-coverage.md`, and keep the freshness gate and
conformance suite green.

## 8. Task split (plan)

1. Illusion vocabulary, `Illusion` record, pure helpers, events, `SpellData`
   field, loader validation and web event formatters.
2. `illusion` spell verb + geometry/`_apply_illusion` + the 8 active data rows.
3. `move_illusion` action/resolver, engine registration, application mapping.
4. `study_illusion` action/resolver, views/perception projection.
5. Engine hooks: physical reveal, programmed trigger, turn-end ticks,
   concentration cleanup.
6. Coverage report, deviations register, conformance and freshness gate.
