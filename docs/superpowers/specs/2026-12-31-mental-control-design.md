# Mental Control — design

Date: 2026-12-31
Programme: Part V - Full SRD 5.2 Completeness, row 38.
Authorities: `CLAUDE.md`, SRD 5.2 (CC-BY-4.0), `docs/rules-coverage.md`, the R9
spell design (`2026-10-16-rules-core-r9-spells-design.md`), the R4/R27
conditions design (`2026-10-19-conditions-completion-design.md`), the row-33
effect-modifier layer design (`2026-12-31-effect-modifier-layer-design.md`),
the row-32 petrified/staged-save and damage-type design, and the row-36
mobility/teleport design (`Combat.vanished` and `blink_return_square`). Rows
32-37 are complete at execution time.

## 1. Scope

Activate the 12 deferred SRD 5.2 charm, domination, command and forced-behaviour
spells:

| Spell | Lvl | Classes (shipped) | Save | Conc | Duration (rounds) | Contract |
|---|---|---|---|---|---|---|
| `charm_person` | 1 | wizard | WIS adv | no | 600 | humanoid only; CHARMED, ends on caster-side damage |
| `charm_monster` | 4 | wizard | WIS adv | no | 600 | any creature; CHARMED, ends on caster-side damage |
| `dominate_person` | 5 | wizard | WIS | yes | 10 | humanoid only; CHARMED + controlled turn; damage repeat save |
| `dominate_monster` | 8 | wizard | WIS | yes | 600 | any creature; same as dominate_person |
| `command` | 1 | cleric | WIS | no | 1 | closed one-word command resolved on the target's next turn |
| `suggestion` | 2 | wizard | WIS | yes | 4800 | closed directive effect; completes on compliance |
| `mass_suggestion` | 6 | wizard | WIS | no | 14400 | 12 targets, one shared closed directive |
| `geas` | 5 | cleric, wizard | WIS | no | 432000 | CHARMED + closed directive; 5d10 psychic counter-punishment |
| `calm_emotions` | 2 | cleric | CHA | yes | 10 | sphere(20) humanoids; choice suppress\|indifferent |
| `zone_of_truth` | 2 | cleric | CHA | no | 100 | sphere(15); `cannot_lie` mark on failed save |
| `hypnotic_pattern` | 3 | wizard | WIS | yes | 10 | cube(30); CHARMED + INCAPACITATED + speed 0; ends on any damage |
| `banishment` | 4 | cleric, wizard | CHA | yes | 10 | INCAPACITATED + `Combat.vanished`; returns when spell ends |

Out of scope: new `ConditionType` members (the 15 SRD conditions are shipped;
the mental states here are spell effects on top of them), a dialogue/social
engine (lying, bargaining, attitude, "Friendly", language comprehension),
planar origins/home-plane detection, material components, free-form natural
language suggestions, class-list completion (row 48), any LLM in the rules
path, and any new dependency.

## 2. Engine rulings

### 2.1 Conditions vs effects

No `ConditionType` is added. `BANISHED`, `DOMINATED`, `SUGGESTED` etc. are
`ActiveEffect.kind` values in the row-33 effect store, paired with the existing
conditions they grant. New domain-pure module `src/domain/rules/mental.py`:

```python
CONTROL_KINDS = frozenset({
    "charm", "command", "suggestion", "dominate", "geas",
    "calm_emotions", "zone_of_truth", "hypnotic_pattern", "banish",
})
COMMAND_WORDS = ("approach", "drop", "flee", "grovel", "halt")
SUGGESTION_DIRECTIVES = COMMAND_WORDS + ("attack_nearest",)
GEAS_DIRECTIVES = ("approach", "halt", "attack_nearest")
CALM_CHOICES = ("suppress", "indifferent")
CHOICE_KINDS = {
    "command": COMMAND_WORDS,
    "suggestion": SUGGESTION_DIRECTIVES,
    "geas": GEAS_DIRECTIVES,
    "calm_emotions": CALM_CHOICES,
}
AOE_CONTROL_KINDS = frozenset({
    "calm_emotions", "zone_of_truth", "hypnotic_pattern",
})
CREATURE_TYPE_FILTER_KINDS = frozenset({
    "charm", "dominate", "calm_emotions",
})
UNDEAD_IMMUNE_KINDS = frozenset({"command"})
SAVE_ADVANTAGE_KINDS = frozenset({"charm"})
GRANTED_CONDITIONS: dict[str, tuple[ConditionType, ...]] = {
    "charmed": (ConditionType.CHARMED,),
    "dominated": (ConditionType.CHARMED,),
    "geas": (ConditionType.CHARMED,),
    "hypnotic_pattern": (ConditionType.CHARMED, ConditionType.INCAPACITATED),
    "banished": (ConditionType.INCAPACITATED,),
}
```

`mental_effect_kind(control_kind) -> str` maps charm→`charmed`,
suggestion→`suggestion`, dominate→`dominated`, geas→`geas`,
calm_emotions→`calm_emotions`, zone_of_truth→`zone_of_truth`,
hypnotic_pattern→`hypnotic_pattern`, banish→`banished`; `command` creates no
effect (it stores a `Compulsion`).

### 2.2 Active-effect extensions and damage hooks

`EffectModifiers` gains additive fields `speed_zero: bool = False`,
`cannot_lie: bool = False`, `indifferent: bool = False` (combine: OR).
`EFFECT_KINDS` gains the eight mental-kind keys: `charmed`, `dominated`,
`suggestion`, `geas`, `calm_emotions`, `banished` (empty rows), `zone_of_truth`
(`cannot_lie=True`), `hypnotic_pattern` (`speed_zero=True`).

`ActiveEffect` gains additive fields:

```python
damage_end: str = ""              # "" | "any" | "caster_side"
repeat_save_on_damage: bool = False
```

`mental.py` helpers pin the per-kind rows:

- `control_conditions(control_kind)` → `GRANTED_CONDITIONS` tuple.
- `control_modifiers(control_kind, choice)` → `calm_emotions`+`suppress`:
  `condition_immunities={CHARMED, FRIGHTENED}`; `indifferent`:
  `indifferent=True`; else the kind's `EFFECT_KINDS` row.
- `damage_end_for(control_kind, choice)` → `charm`: `"caster_side"`;
  `hypnotic_pattern`: `"any"`; `calm_emotions`+`indifferent`: `"caster_side"`;
  else `""`.
- `creature_type_allowed(control_kind, creature_type, filter)` → False when
  `filter` is set and differs; False when kind is in `UNDEAD_IMMUNE_KINDS` and
  `creature_type == "undead"`; else True.

`apply_damage_and_drop(..., source_id: CharacterId | None = None)` gains the
optional source actor (default `None`, untyped callers unchanged). Attack and
spell damage call sites pass the acting character's id. After positive damage
is applied and `DamageApplied` recorded, `domain.combat.mental`
`apply_damage_mental_hooks(game, combat, collector, target, applied, source_id,
dice)` runs:

1. **Damage-end**: for each active effect on the target whose `damage_end` is
   `"any"`, or `"caster_side"` when `source_id` is the effect's caster or on
   the caster's side, remove the effect (`remove_effect_entry`) and strip its
   granted conditions through `remove_effect_conditions(..., reason="damaged")`.
2. **Repeat save on damage** (`dominate`): for each effect with
   `repeat_save_on_damage`, roll a fresh ability check for its `save_ability`
   against `save_dc` (seeded with `dice`; no modifiers, R4 fresh-roll rule),
   recording `RecoverySaveRequested`/`RecoverySaveResolved`
   (`condition_type=effect.kind`). On success remove the effect, strip its
   granted conditions, and if its caster is concentrating on that spell call
   `break_concentration(caster, collector, "target_saved", combat, game)`.
   `"target_saved"` is added to `BREAK_REASONS`.

`remove_effect_conditions(game, collector, effects, *, combat=None,
reason="removed")` is generalised: for each removed effect, strip each
condition in `GRANTED_CONDITIONS.get(effect.kind, ())` only when no remaining
effect on that target still grants the same condition, and record
`ConditionRemoved(..., reason=reason)`. When `effect.kind == "banished"` the
banishment is ended (§2.7). The existing invisibility path keeps its behaviour.

Turn-economy speed zero consults both condition rows and modifiers:
`effects_for(actor).speed_zero or modifiers_for(combat, candidate).speed_zero`
yields a 0-ft movement budget in `CombatEngine.advance_turn`.

### 2.3 `save_control` verb and data fields

`SPELL_EFFECTS` gains `"save_control"`. `SpellData` gains additive fields
`control_kind: str = ""` and `creature_type_filter: str = ""`.

Loader validation for `"save_control"` rows: `control_kind` in
`CONTROL_KINDS`; `save_ability` in `SPELL_SAVE_ABILITIES`; `save_success` in
`{"", "none"}`; `duration_rounds >= 1`; zero damage dice and empty
`damage_type`/`condition`; `scaling == "none"`; `choices` required and drawn
from `CHOICE_KINDS[control_kind]` exactly for choice kinds and rejected
otherwise; `aoe` non-empty exactly for `AOE_CONTROL_KINDS`;
`creature_type_filter` only for `CREATURE_TYPE_FILTER_KINDS` and either `""`
or `"humanoid"` (required `"humanoid"` for `calm_emotions`); `targets_count >
1` allowed only for `suggestion` (mass_suggestion). `control_kind` and
`creature_type_filter` are rejected (must be empty) on every other effect.

Resolution: `SpellCastResolver` handles `save_control` for single targets,
multi-target (`targets_count > 1`, `target_ids` in order), and `aoe` rows
(derive squares with `_aoe_squares`, targets `_aoe_affected` filtered by
`creature_type_allowed`). Each target makes one save through the shared save
machinery (`_target_save`, seeded, bless/modifiers included); charm saves roll
with advantage (`SAVE_ADVANTAGE_KINDS`). A failed save dispatches to
`apply_control_effect(game, combat, collector, actor, target, spell,
proposal)` in `domain.combat.mental`; a successful save does nothing. Single
target rows check `creature_type_allowed` in validation before the slot is
spent (`invalid_target`); AoE rows silently skip non-matching creatures.

### 2.4 Charm family

`charm_person`/`charm_monster` on a failed save: `apply_condition(CHARMED,
source_id=caster)` (no save fields, no duration cap) and `add_effect(
ActiveEffect(kind="charmed", spell_id, caster_id, target_id,
rounds_remaining=spell.duration_rounds, damage_end="caster_side"))`; record
`SpellEffectApplied(kind="charmed")`. The CHARMED targeting gate (R27) blocks
attacking the charmer. When the target takes damage from the charmer or an
ally of the charmer, the damage-end hook removes the effect and the CHARMED
condition (`reason="damaged"`), recording `ConditionRemoved`. The effect's
non-concentration duration ticks down at the target's turn end; expiry strips
CHARMED through `remove_effect_conditions`. A new cast replaces the same-spell
effect (row-33 stacking). The "advantage if you or your allies are fighting
it" clause is applied unconditionally because control spells in this engine
target the opposing side in active combat (deviation).

### 2.5 Command, suggestion and geas directives

`Compulsion` (in `src/domain/combat/state.py`):

```python
@dataclass
class Compulsion:
    kind: str              # "command" | "suggestion" | "geas"
    source_id: CharacterId
    spell_id: str
    directive: str         # closed vocabulary value
    save_dc: int = 0
```

`Combat` gains `compulsions: dict[CharacterId, Compulsion]` (one per target;
a newer command replaces an old one), `compulsion_complied: set[CharacterId]`
and `forced_pass: set[CharacterId]`.

- **command**: failed WIS save (undead: no effect, no compulsion) stores
  `compulsions[target] = Compulsion(kind="command", source_id=caster,
  spell_id, directive=proposal.choice, save_dc=dc)` and records
  `CompulsionApplied(character_id, source_id, spell_id, kind="command",
  directive)`. It lasts until the end of the target's next turn.
- **suggestion / mass_suggestion**: failed save stores `ActiveEffect(
  kind="suggestion", choice=directive, concentration=spell.concentration,
  rounds_remaining=None if concentration else spell.duration_rounds,
  caster_id, target_id, spell_id)` and records `CompulsionApplied`.
  mass_suggestion shares one directive across all 12 targets (deviation). The
  spell ends when the target complies with the directive or concentration
  breaks.
- **geas**: failed WIS save applies CHARMED (`source_id=caster`) and stores
  `ActiveEffect(kind="geas", choice=directive, rounds_remaining=432000,
  value=1)` plus `CompulsionApplied`. `value` is the once-per-combat psychic
  punishment flag. Casting time is resolved as an action (deviation).

Directives are enforced deterministically in the domain, never by the LLM:

- **Turn start** (`CombatEngine.advance_turn` after seating the new actor and
  rebuilding the economy, calling `domain.combat.mental.
  apply_compulsion_turn_start(game, combat, collector, actor_id)`):
  - `drop`: call `Character.drop_weapon()` (new: sets `equipped_weapon=None`,
    returns the dropped weapon id), zero the movement budget and mark the
    action spent (`ActionEconomy.use(ActionType.ATTACK)`), add actor to
    `forced_pass`.
  - `grovel`: `apply_condition(PRONE, source_id=source)` through the shared
    rule, zero movement and spend the action, add actor to `forced_pass`.
  - `halt`: rebuild the economy with `movement_budget_ft=0`; the action
    remains available.
  - `approach` / `flee`: if no square exists that is strictly closer/farther
    to/from the source and free, end the compulsion/effect with reason
    `"removed"` (`CompulsionEnded`); otherwise the gate enforces it.
  - `attack_nearest`: if no eligible target exists, end with reason
    `"removed"`; otherwise the gate enforces it.
- **Validation gate** (`domain/rules/actions/compulsion.py`
  `validate_compulsion(game, combat, proposal)` called from `validate_turn`):
  - command/suggestion directed `halt`: reject `MoveProposal`
    (`action_unavailable`); `drop`/`grovel`: reject every non-free action
    (the economy is already spent; explicit reason `action_unavailable`);
    `approach`/`flee`: reject any non-`MoveProposal`, and reject a move whose
    destination is not strictly closer/farther to/from the source's square
    (`action_unavailable`); `attack_nearest`: reject non-`AttackProposal`
    (`action_unavailable`) and attacks not targeting the nearest eligible
    creature — the nearest living, non-banished creature other than the actor
    and the source, ties by roster order (`invalid_target`).
  - geas never rejects; its punishment is a resolve hook.
- **Compliance and expiry**: after a valid resolve, `CombatEngine.resolve`
  calls `record_compulsion_compliance(combat, proposal)`; a compliant
  command/suggestion action marks the actor in `compulsion_complied` (halt
  counts as complied at turn end because the gate blocked movement; drop and
  grovel are marked at turn start). In `advance_turn` for the ending actor,
  `expire_turn_compulsions` deletes a command `Compulsion` and records
  `CompulsionEnded(reason="turn_end")`; a suggestion whose actor complied is
  removed from the effect store, breaks the caster's concentration on that
  spell if concentration-held (`reason="spell_ended"`), and records
  `CompulsionEnded(reason="completed")`; `forced_pass` and
  `compulsion_complied` entries for that actor are discarded.
- **Geas punishment**: `CombatEngine.resolve` calls
  `apply_compulsion_trigger(game, combat, collector, proposal, dice)` before
  the resolver. When the acting creature has a `geas` effect with `value == 1`
  and its directive is countered (`halt`: any `MoveProposal`; `approach`: any
  non-move or move not closer; `attack_nearest`: any non-attack or attack not
  on the nearest eligible creature), roll seeded 5d10, apply psychic damage
  with `apply_damage_and_drop(..., damage_type="psychic",
  source_id=effect.caster_id)`, set `value = 0`, and record
  `CompulsionTriggered(character_id, spell_id, directive)`; the proposal then
  resolves normally (unless the target is dead). One punishment per combat
  (deviation from once per day).

### 2.6 Domination

`dominate_person`/`dominate_monster` on a failed WIS save: apply CHARMED
(`source_id=caster`) and `ActiveEffect(kind="dominated", spell_id, caster_id,
target_id, concentration=True, save_ability=WIS, save_dc=dc,
repeat_save_on_damage=True)`; record `SpellEffectApplied(kind="dominated")`.
The dominated creature cannot attack the controller (CHARMED gate). The
controlled turn is a decision-pipeline concern (§2.9): the controller's agent
profile decides what the dominated creature does on the dominated creature's
own initiative turn; the resulting proposal still has `actor_id` = the
dominated creature and is validated by the rules engine. The SRD's "on your
turn you can issue commands" and "use your action for total control" clauses
are represented by this ownership model; the creature keeps its own turn
(deviation). Damage triggers the repeat save (§2.2); a success ends the spell
and the caster's concentration. Concentration break removes the effect and
CHARMED.

### 2.7 Banishment

`banishment` on a failed CHA save: apply INCAPACITATED (`apply_condition`),
`add_effect(ActiveEffect(kind="banished", spell_id, caster_id, target_id,
concentration=True))`, record `SpellEffectApplied(kind="banished")`. If the
target has a position, store `combat.vanished[target.id] =
combat.positions[target.id]` (row-36 map) and treat the id as inactive:

- `CombatEngine.advance_turn` skips banished candidates like the dead
  (`inactive = dead | banished`); the banished creature takes no turns.
- `validate_turn` rejects a banished actor (`action_unavailable`).
- Attack and spell target validation reject banished targets
  (`invalid_target`); row-36 vanished guards cover positioned targets and an
  explicit banished check covers board-less combats.
- `_aoe_affected` excludes vanished (row 36), hence banished, creatures.

When the effect ends for any reason (concentration break, duration expiry,
removal), `remove_effect_conditions` calls the banishment restore: pop the
vanished origin square, place the creature at `blink_return_square(combat,
origin)` (row 36; fallback origin square), remove INCAPACITATED
(`reason="removed"`), and record `BanishmentEnded(character_id, spell_id,
to_square)`. No planar origin exists in the engine, so every banished creature
returns when the spell ends (the "not on its home plane for 1 minute" clause
is a deviation). Upcast extra targets are not modelled (deviation).

### 2.8 AoE control

Shared `save_control` AoE path with `creature_type_filter` applied to targets:

- **calm_emotions** (`sphere(20)`, humanoids only, CHA save, choice required):
  failure adds `ActiveEffect(kind="calm_emotions", choice, concentration=True,
  damage_end="caster_side" if choice=="indifferent" else "")` with
  `control_modifiers`; `suppress` removes any existing CHARMED/FRIGHTENED from
  the target (`ConditionRemoved(reason="suppressed")`) and its modifiers make
  the target immune to both for the duration; `indifferent` stores the
  `indifferent` mark, which ends when the caster or an ally damages the
  target. Suppressed conditions do not return when the spell ends (deviation);
  indifference has no social consequence beyond the mark (deviation).
- **zone_of_truth** (`sphere(15)`, any creature, CHA save, 100 rounds
  non-concentration): failure adds `ActiveEffect(kind="zone_of_truth",
  cannot_lie=True, rounds_remaining=100)`; record `SpellEffectApplied(
  kind="zone_of_truth")`. The static zone, later-entry/start-of-turn saves,
  and lie enforcement in dialogue are not modelled beyond the mark (deviation).
- **hypnotic_pattern** (`cube(30)`, any creature, WIS save, concentration):
  failure applies CHARMED and INCAPACITATED (`source_id=caster`) and adds
  `ActiveEffect(kind="hypnotic_pattern", speed_zero=True, concentration=True,
  damage_end="any")`; record `SpellEffectApplied(kind="hypnotic_pattern")`.
  Speed 0 holds through the speed-zero consult (§2.2). Any damage ends the
  effect for that creature and strips both conditions (`reason="damaged"`);
  concentration break strips them through `remove_effect_conditions`. The
  action-to-shake-out clause is not modelled (deviation).

### 2.9 Agent decision layer and information asymmetry

The rules engine remains the authority; agents only receive their own control
state and never opponent hidden state. Additive application DTOs:

- `application.views.ControlView(kind: str, directive: str, source_id: str)`;
  `CharacterView` gains `effects: tuple[str, ...] = ()` (sorted active-effect
  kinds), `controls: tuple[ControlView, ...] = ()` (command compulsion or
  suggestion/geas effect for that character), `controller_id: str | None =
  None` (caster of a `dominated` effect). Filled by `GameService._character_view
  (character, combat=None)` from `Combat.effects`/`Combat.compulsions`.
- `application.agents.perception.CompulsionBrief(kind, directive, source_id,
  source_square: Square | None)`; `AgentPerception` gains `compulsions:
  tuple[CompulsionBrief, ...]`, `effect_marks: tuple[str, ...]` (from
  `self_view.effects`) and `controller_id: str | None`. `OpponentBrief` and
  `OBSERVABLE_CONDITIONS` are unchanged: no opponent controls/effects ever
  enter a perception.
- `CharacterAgent(profile, *, controlled_actor: str | None = None)`:
  `build_user_prompt` lists own compulsions and effect marks (`zone_of_truth`
  → "You cannot speak a deliberate lie"; `calm_emotions` indifferent) and
  states that the rules engine rejects non-compliant actions; the system
  prompt notes compulsion compliance. `controlled_actor` notes the agent is
  directing another creature through Dominate.
- `AgentTurnService.take_turn`: if `perception.controller_id` names a
  registered agent profile other than the active actor, that controller
  profile (and its model profile) drives the decision, with
  `controlled_actor=<actor id>`; proposals still carry the active actor id.
- Deterministic fallback: `GameService.compliant_proposal(game_id, actor_id)`
  returns a legal `AttackProposal`/`MoveProposal` for an active compulsion
  using `domain.rules.mental.compliant_square(...)` (free square in bounds
  strictly closer/farther to the source, deterministic order) and
  `nearest_attack_target(...)`; `AgentTurnService._fallback` submits it when
  `perception.compulsions` is non-empty, otherwise existing fallback/yield
  rules apply. `GameService.submit_action` auto-advances an active actor in
  `combat.forced_pass` (like the downed auto-pass) and exposes
  `active_actor_forced_pass(game_id) -> bool`.

## 3. Per-spell data rows

Every row carries the full SRD 5.2 mechanical fields; `classes` lists only
shipped classes (wizard, cleric) that the SRD list includes, row 48 completes
the lists. `effect = "save_control"` for all 12; `damage_die_count = 0`,
`damage_die_size = 0`, `damage_type = ""`, `scaling = "none"`,
`save_success = "none"`, `condition = ""` unless noted.

| spell_id | Lvl | classes | range | aoe | conc | rounds | control_kind | choices | filter | targets_count |
|---|---|---|---|---|---|---|---|---|---|---|
| charm_person | 1 | wizard | 30 | "" | false | 600 | charm | — | humanoid | 1 |
| charm_monster | 4 | wizard | 30 | "" | false | 600 | charm | — | "" | 1 |
| dominate_person | 5 | wizard | 60 | "" | true | 10 | dominate | — | humanoid | 1 |
| dominate_monster | 8 | wizard | 60 | "" | true | 600 | dominate | — | "" | 1 |
| command | 1 | cleric | 60 | "" | false | 1 | command | 5 words | — | 1 |
| suggestion | 2 | wizard | 30 | "" | true | 4800 | suggestion | 6 directives | — | 1 |
| mass_suggestion | 6 | wizard | 60 | "" | false | 14400 | suggestion | 6 directives | — | 12 |
| geas | 5 | cleric, wizard | 60 | "" | false | 432000 | geas | 3 directives | — | 1 |
| calm_emotions | 2 | cleric | 60 | sphere(20) | true | 10 | calm_emotions | suppress, indifferent | humanoid | 1 |
| zone_of_truth | 2 | cleric | 60 | sphere(15) | false | 100 | zone_of_truth | — | "" | 1 |
| hypnotic_pattern | 3 | wizard | 120 | cube(30) | true | 10 | hypnotic_pattern | — | "" | 1 |
| banishment | 4 | cleric, wizard | 30 | "" | true | 10 | banish | — | "" | 1 |

Saves: `charm_person`, `charm_monster`, `dominate_person`, `dominate_monster`,
`command`, `suggestion`, `mass_suggestion`, `geas`, `hypnotic_pattern` → `wis`;
`calm_emotions`, `zone_of_truth`, `banishment` → `cha`. All casting_time =
`action` (geas deviation), ritual = false. Duration conversions: 1 min = 10,
10 min = 100, 8 h = 4800, 24 h = 14400, 30 days = 432000 (30 × 24 × 600).
`mass_suggestion` is non-concentration 24 h; `zone_of_truth` is
non-concentration 10 min. `geas` keeps `classes = ["cleric", "wizard"]` from
the deferred row; `charm_person`/`charm_monster` keep `["wizard"]`;
`command` keeps `["cleric"]`; `calm_emotions`/`zone_of_truth` keep
`["cleric"]`; the others keep their existing class arrays.

## 4. Loader and validation

- `_SAVE_EFFECTS` and `_MULTI_TARGET_EFFECTS` include `"save_control"`;
  `_DICE_EFFECTS` does not. `_choices` accepts `save_control` rows with
  choices validated against `CHOICE_KINDS[control_kind]` exactly when
  `control_kind` is in `CHOICE_KINDS`; choices on non-choice kinds are
  rejected. `_targets_count` allows >1 only for `control_kind == "suggestion"`
  (mass_suggestion) and requires empty `aoe`.
- New `_save_control_fields(row, where)` validates §2.3 and returns
  `(control_kind, creature_type_filter)`; on every non-`save_control` row
  both fields must be absent/empty.
- `_validate_aoe` already accepts `sphere(20)`, `sphere(15)`, `cube(30)`.
- Deferred-reason rows are untouched until their row is activated.

## 5. Events (past tense)

New frozen events in `domain/events/events.py` (all payloads JSON-safe):

- `CompulsionApplied(character_id: CharacterId, source_id: CharacterId,
  spell_id: str, kind: str, directive: str)`
- `CompulsionEnded(character_id: CharacterId, spell_id: str, kind: str,
  directive: str, reason: str)` — reasons `"completed"`, `"turn_end"`,
  `"removed"`.
- `CompulsionTriggered(character_id: CharacterId, spell_id: str,
  directive: str)` — geas psychic punishment fired.
- `BanishmentEnded(character_id: CharacterId, spell_id: str,
  to_square: Square | None)`.

Reused events with additive reason strings: `SpellEffectApplied(kind=...)`
kinds `"charmed"`, `"dominated"`, `"banished"`, `"calm_emotions"`,
`"zone_of_truth"`, `"hypnotic_pattern"`; `ConditionRemoved.reason`
`"damaged"` and `"suppressed"`; `ConcentrationBroken.reason`
`"target_saved"` (added to `BREAK_REASONS`); `RecoverySaveRequested/Resolved`
for damage repeat saves (`condition_type="dominated"`). `CompulsionApplied`
also records command/suggestion/geas compulsion issuance on a failed save.

## 6. Documented deviations (coverage register)

Exact register/test strings (each ships as a report line and a
`DEVIATIONS` entry in `tests/docs/test_rules_coverage.py`):

1. `"charm social clauses"` — the "Friendly" attitude, "target knows it was
   charmed", social-check advantage, language comprehension and narrative
   charm text have no social/dialogue substrate; only the CHARMED targeting
   gate, damage-end and duration are modelled. Charmed is not added to
   `OBSERVABLE_CONDITIONS`.
2. `"charm save advantage"` — the "advantage if you or your allies are
   fighting it" clause is applied unconditionally on charm saves because
   control targets are on the opposing side in active combat.
3. `"command closed words"` — command is limited to the five closed words
   (approach, drop, flee, grovel, halt); the SRD's language-understanding
   requirement is not modelled (undead are excluded); "drop" unequips the
   weapon without placing an item on the board.
4. `"command upcast targets"` — command's upcast extra targets are not
   modelled (`targets_count = 1`); banishment's upcast extra targets are not
   modelled either.
5. `"suggestion closed directives"` — suggestions are a closed directive
   vocabulary (approach, drop, flee, grovel, halt, attack_nearest); free-form
   suggestions, multi-step plans, self-preservation clauses and "sounds
   reasonable" checks are not modelled; `attack_nearest` only supports weapon
   attacks.
6. `"mass suggestion shared directive"` — mass_suggestion uses one shared
   directive for all 12 targets and requires exactly 12 named targets.
7. `"dominate turn ownership"` — the dominated creature keeps its own
   initiative turn and its controller's agent profile decides its action
   through the standard proposal pipeline; "on your turn" commands and total
   control action are not modelled (human controllers submit the creature's
   action directly).
8. `"geas one-minute cast"` — geas' 1-minute casting time is modelled as an
   action.
9. `"geas daily punishment"` — geas is a closed directive set; its 5d10
   psychic punishment fires once per combat per target instead of once per
   day, when the target resolves an action counter to the directive.
10. `"calm emotions suppression"` — calm_emotions targets humanoids only;
    suppress removes existing Charmed/Frightened (they do not return when the
    spell ends); the indifferent branch is a non-blocking mark with no social
    consequences, ending when the caster or an ally damages the target.
11. `"zone of truth static zone"` — zone_of_truth resolves as a cast-time
    sphere save granting a 100-round `cannot_lie` mark; the persistent zone,
    later-entry/start-of-turn saves and dialogue lie enforcement are not
    modelled.
12. `"hypnotic pattern shake-out"` — hypnotic_pattern's action-to-shake-out
    clause is not modelled; the spell ends for a creature on any damage or
    when concentration ends.
13. `"banishment permanent clause"` — every banished creature returns when
    the spell ends; the "not on its home plane for 1 minute stays banished"
    clause has no planar-origin model.

Also record the general programme non-goals where the report needs them:
material components, open-ended natural-language effects.

## 7. Coverage report and conformance

At execution time rows 32-37 are complete; expected counts from the design
are 128 active / 157 deferred before row 38 and 140 active / 145 deferred
after (285 total) — adjust to whatever the regenerated report shows. The 10
`condition or forced behavior is not in implemented vocabulary` rows
(charm_person, charm_monster, dominate_person, dominate_monster, command,
suggestion, mass_suggestion, geas, hypnotic_pattern, banishment) leave that
bucket and the 2 `effect is not in implemented vocabulary` rows
(calm_emotions, zone_of_truth) leave their bucket; use the regenerated bucket
counts. Conditions stay 15 of 15; no new `ActionType` (19 actions). Add the 13
deviation lines above. The conformance suite gains one seeded case per new
contract (charm damage-end, command gate, suggestion completion, dominate
damage repeat save, geas punishment, calm_emotions suppress, zone_of_truth
mark, hypnotic_pattern damage-end, banishment return, mass_suggestion
multi-target, loader rejections). The coverage freshness gate
(`tests/docs/test_rules_coverage.py`) must pass byte-for-byte.

## 8. Verification against SRD 5.2

Task implementation starts by checking each of the 12 rows against the
CC-BY-4.0 SRD 5.2 text (spell level, school-irrelevant, classes, range, area,
concentration, duration, save, choices). If wording differs (for example
Calm Emotions' branch list or Command's word list), update the data row and
the deviation line together; never silently ship an unverified clause.

## 9. Task split (plan)

1. Mental-control vocabulary, active-effect extensions and loader validation.
2. `save_control` resolver, charm spells and damage-end hooks.
3. Compulsions and directives: command, suggestion, mass_suggestion, geas.
4. Domination, banishment and damage-triggered repeat saves.
5. AoE mental control: calm_emotions, zone_of_truth, hypnotic_pattern.
6. Agent decision pipeline: self-control context, controller turns, fallback.
7. Coverage report, register, conformance.
