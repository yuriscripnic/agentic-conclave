# Reaction Economy Completion — design

Date: 2026-12-31
Programme: Part V - Full SRD 5.2 Completeness, row 35.
Authorities: `CLAUDE.md`, SRD 5.2 (CC-BY-4.0), `docs/rules-coverage.md`, the
reaction-economy design (`2026-10-19-reaction-economy-design.md`), the
effect-modifier-layer design (`2026-12-31-effect-modifier-layer-design.md`,
rows 33-34 complete before this row), the R9 spell design, and the existing
`src/domain/combat/state.py` / `actions/` code.

## 1. Scope

Close the four reaction-economy leftovers recorded by row 29:

1. **Reaction-cast spells.** Activate `feather_fall`, `shield`, and
   `counterspell` (`casting_time = "reaction"`), keyed off the existing
   per-combatant reaction pool. `shield`'s +5 AC rides the row-33
   `ActiveEffect` / `EffectModifiers(ac_bonus=5)` layer.
2. **Readied actions.** Replace the free-text, never-firing readied mark with
   a closed trigger vocabulary, a closed readied-response vocabulary, and a
   deterministic trigger hook evaluated by `MoveResolver`; the response is a
   reaction (spends the pool; the mark still expires at the actor's next turn
   start).
3. **Weapon reach > 5 ft.** Add an additive `reach_ft` property to the weapon
   model, loader, command carry, persistence document, and data rows; use it
   for opportunity-attack reach and melee attack range.
4. **Composition root and human path.** Wire `ReactionTurnService`, party
   agent profiles, and enemy reaction profiles in `src/session/factory.py`;
   expose pending reactions and the human `take`/`decline` answer through the
   CLI, FastAPI, and web UI (interfaces only, no rules logic).

Non-goals / documented deviations are listed in §7.

## 2. Reaction trigger and window model

### 2.1 Trigger types (`domain/combat/state.py`)

`Combat.pending_reactions` becomes `list[ReactionTrigger]`, where
`ReactionTrigger = OpportunityAttackTrigger | ReadiedActionTrigger |
ReactionSpellTrigger`. The existing `OpportunityAttackTrigger` fields stay
exactly as they are (no new required field — existing equality tests stay
green). New frozen dataclasses:

```python
@dataclass(frozen=True)
class ReadiedActionTrigger:
    actor_id: CharacterId       # owner of the readied action
    trigger: str                # ReadyTrigger value
    target_id: CharacterId      # hostile whose move satisfied the trigger

@dataclass(frozen=True)
class ReactionSpellTrigger:
    actor_id: CharacterId       # caster entitled to the reaction spell
    spell_id: str               # "shield" | "counterspell" | "feather_fall"
    source_id: CharacterId | None = None      # attacker / countered caster
    source_spell_id: str = ""                 # counterspell: the countered spell
    falling_ids: tuple[CharacterId, ...] = () # feather_fall: ordered falling ids
```

`Combat.raise_reaction(trigger: ReactionTrigger) -> ReactionTrigger` appends
and returns the stored object; `Combat.remove_reaction(trigger) -> None`
removes by identity (`is`). Triggers are identified by object identity in a
suspension, not by a new id field.

### 2.2 Suspended resolutions

A trigger that must take effect *before* the triggering action finishes
(shield, counterspell) suspends the resolution instead of running after it:

```python
@dataclass(frozen=True)
class SuspendedAttackRoll:
    roll: int
    recorded_bonus: int     # bonus recorded on AttackResolved (incl. bless/bane)
    total: int
    target_ac: int          # AC at roll time, cover included, before reactions
    critical: bool
    mode: RollMode

@dataclass(frozen=True)
class SuspendedWeaponAttack:
    proposal: AttackProposal          # Attack / OA / ReadiedAttack proposal
    attack_bonus: int                 # base bonus reused for Extra Attack repeats
    roll: SuspendedAttackRoll
    target_square: Square | None
    attacks_remaining: int            # Extra Attack repeats still pending
    trigger: ReactionSpellTrigger     # the shield trigger that paused it

@dataclass(frozen=True)
class SuspendedSpellCast:
    proposal: SpellCastProposal
    targets: tuple[CharacterId, ...]
    squares: tuple[Square, ...] | None
    phase: str                        # "counterspell" | "shield"
    triggers: tuple[ReactionSpellTrigger, ...] = ()   # phase "counterspell"
    attack: SuspendedAttackRoll | None = None         # phase "shield"
    attack_target: CharacterId | None = None
    target_index: int = 0
```

`Combat.suspended_resolution: SuspendedWeaponAttack | SuspendedSpellCast |
None = None`. While it is set:

- `validate_turn` rejects every non-reaction proposal with error code
  `"reaction_pending"`; `GameService.submit_action` returns a rejected
  `TurnReport` with that code and mutates nothing.
- `CombatEngine.advance_turn` returns immediately (no turn advance; defensive
  guard — the application never calls it while suspended).
- `validate_turn(reaction=True)` itself is allowed (a reaction answers the
  suspension).

`CombatEngine.resume_suspended(game, combat, collector, *,
reaction_taken: bool) -> ValidationResult` clears the suspension and finishes
the paused work with no new d20 roll (all roll results live in the snapshot):

- weapon attack: spends the action/reaction if not already spent, recomputes
  final hit with `final_ac = effective_ac(target, modifiers_for(...)) +
  cover_bonus` (a natural-20 `critical` always hits; otherwise
  `hit = not natural_1 and total >= final_ac`; the snapshot stores the natural
  roll to preserve the nat-1 rule), records `AttackResolved` once with the
  final `target_ac` and `hit`, applies damage only on a hit, then runs the
  remaining Extra Attack repeats;
- spell cast, phase `counterspell`: when not countered, spends the slot and
  dispatches effects + concentration exactly as the normal cast path; when
  countered (see §3.5) the slot is not spent and no effect runs;
- spell cast, phase `shield` (spell attack or magic missile): recomputes the
  hit/damage as above; for `magic_missile`, skips damage to the triggering
  target when `reaction_taken` is true (SRD 5.2 shield: no damage from Magic
  Missile).

The seed stream is untouched by a reaction window: roll snapshots capture the
d20; only the reaction's own save (counterspell's Con save) and later damage
rolls consume dice, in the trigger's FIFO order (§2.5).

### 2.3 Reaction proposals and engine dispatch (`domain/rules/actions/base.py`)

- `ActionType.READIED_ATTACK = "readied_attack"`, `ACTION_CATEGORY[...] =
  ActionCategory.REACTION`; `ReadiedAttackProposal(AttackProposal)` with
  `action_type -> READIED_ATTACK`.
- `ReactionSpellProposal(SpellCastProposal)` with additive fields
  `trigger_kind: str = ""` (`"shield"` / `"counterspell"` /
  `"feather_fall"`) and `source_spell_id: str = ""`; its `action_type` stays
  `ActionType.CAST_SPELL` so slot validation and spell lookup are reused.
- `ReactionProposal = OpportunityAttackProposal | ReadiedAttackProposal |
  ReactionSpellProposal`.
- `CombatEngine.validate` / `resolve` pass `reaction=True` for
  `OPPORTUNITY_ATTACK`, `READIED_ATTACK`, and every `ReactionSpellProposal`
  to `AttackResolver` / `SpellCastResolver`.
- New pure helper `domain/rules/actions/reaction.py`:
  `build_reaction_proposal(trigger, ruleset) -> ReactionProposal` (OA →
  `OpportunityAttackProposal(target=mover, provoking_square=from)`; readied
  `weapon_attack` → `ReadiedAttackProposal(target=target_id)`; reaction
  spell → `ReactionSpellProposal(actor=actor_id, spell_id=..., slot_level=
  spell.level, target_id=self for shield / source_id for counterspell,
  target_ids=falling_ids[:5] for feather_fall, trigger_kind=...,
  source_spell_id=...)`).
- `validate_turn(..., reaction: bool = False, allow_self_target: bool = False)`
  keeps the row-29 checks; `allow_self_target=True` (spell reactions only)
  skips the "cannot react against itself" and side-difference checks when
  `target_id == actor_id` (shield).

`GameService` never builds proposals for reaction spells/readied responses:
it asks the decider or the human, then resolves the proposal for the trigger.

### 2.4 Errors

Reuse `action_unavailable` (pool spent/incapacitated), `invalid_action`
(wrong casting time/unprepared/no slot/closed-vocabulary violation),
`invalid_target`, `out_of_range`, `not_your_turn`, `combat_not_active`. New
error code: `"reaction_pending"` (§2.2). Application errors stay
`InvalidActionError` (wrong actor / no pending trigger) and
`CombatNotActiveError`. A rejected reaction proposal spends no reaction, no
slot, and mutates no state.

### 2.5 Ordering

Trigger producers append in deterministic order: opportunity-attack triggers
first (`combat.positions` iteration order), then readied triggers
(`combat.positions` iteration order), then reaction-spell triggers
(`combat.entries` initiative order). `pending_reactions` is FIFO:
`submit_reaction` answers index 0; the AI drain skips human-owned entries and
answers AI-owned ones in queue order. A suspension remembers its trigger
object(s) by identity; the suspended resolution resumes only after its last
relevant trigger is answered (an earlier unrelated party trigger in the queue
is answered first).

## 3. Reaction-cast spells

### 3.1 Casting path (`actions/spell_cast.py`)

- `_CASTABLE_CASTING_TIMES` becomes `{"action", "bonus_action", "reaction"}`.
  `SpellCastResolver.validate(..., reaction: bool = False)`:
  - a `casting_time == "reaction"` spell is accepted only on a
    `ReactionSpellProposal` (and vice versa: a reaction proposal for a
    non-reaction spell is rejected `invalid_action`);
  - reaction casts run `validate_turn(..., reaction=True,
    allow_self_target=True)`, check caster class/known spell/slot through the
    existing `_spell`/`_caster_check`/`_slot_check` helpers, and skip
    `_casting_time_check`'s action/bonus branch;
  - `resolve(..., reaction=True)` spends `combat.spend_reaction(actor.id)`
    once validation passes (before slot spend/effects), never the turn's
    action/bonus pool; if `spell.level > 0` the slot is spent and
    `SlotSpent` recorded as usual (except shielded/counterspelled cases
    below).
- `SpellData.until_turn_start: bool = False`; `ActiveEffect.until_turn_start:
  bool = False`. `_apply_buff` copies it and stores
  `rounds_remaining = None` when true. `tick_duration_effects` skips
  `until_turn_start` effects. New `effects.expire_turn_start_effects(combat,
  actor_id) -> list[ActiveEffect]` removes effects on `actor_id` with
  `until_turn_start=True`, called in `CombatEngine.advance_turn` right after
  `clear_turn_effects(candidate)` (start of the owner's next turn).
- `EFFECT_KINDS["shield"] = EffectModifiers(ac_bonus=5)`. Because every AC
  consult already reads `modifiers_for(...)`, shield's AC bonus applies to
  every attack (including the triggering one).

### 3.2 Loader rules (`infrastructure/rules/loader.py`)

- Active `casting_time == "reaction"` rows must use effect `"buff"`,
  `"counter_spell"`, or `"slow_fall"`; any other combination is a
  `RulesetError`.
- `until_turn_start` is read (bool, default false) and accepted only on
  `effect == "buff"` rows with `duration_rounds == 0` and `concentration ==
  false`; `_buff_duration` allows `until_turn_start` in place of a positive
  duration.
- `SPELL_EFFECTS` gains `"counter_spell"` and `"slow_fall"`.
  `counter_spell` requires `range_ft == 60`, `duration_rounds == 0`, no
  dice/save/condition/buff fields, level 3. `slow_fall` requires positive
  `duration_rounds`, `max_targets >= 1` (reusing the row-34 field, which the
  row-34 loader validation is extended to allow on `slow_fall`), no
  dice/save/condition/buff fields, `targets_count == 1` (the resolver uses
  `target_ids` up to `max_targets`).
- `buff_kind` validation already closes on `EFFECT_KINDS`; the new `"shield"`
  kind is therefore validated automatically (loader accepts any
  `EFFECT_KINDS` key; compute AC from the modifier row, `buff_value` stays 0).
- Deferred rows still validate identity only (unchanged).

### 3.3 Data rows (`data/rules/dnd5e-srd-5.2/spells.toml`)

Replace the deferred rows with full SRD 5.2 rows (`classes` lists only the
currently shipped class; row 48 adds the remaining class lists):

| Field | feather_fall | shield | counterspell |
|---|---|---|---|
| level / classes | 1 / `["wizard"]` | 1 / `["wizard"]` | 3 / `["wizard"]` |
| casting_time | `"reaction"` | `"reaction"` | `"reaction"` |
| range_ft / aoe | 60 / `""` | 0 / `""` | 60 / `""` |
| concentration / ritual | false / false | false / false | false / false |
| effect | `"slow_fall"` | `"buff"` | `"counter_spell"` |
| buff_kind / buff_value | `""` / 0 | `"shield"` / 0 | `""` / 0 |
| duration_rounds | 10 | 0 | 0 |
| until_turn_start | false | true | false |
| max_targets | 5 | 0 | 0 |
| damage fields / scaling | 0 / 0 / `""` / none | same | same |
| save/condition fields | `""` | `""` | `""` |
| status | `"active"` | `"active"` | `"active"` |

SRD 5.2 classes (for row 48): Feather Fall bard/sorcerer/wizard; Shield
sorcerer/wizard; Counterspell bard/sorcerer/warlock/wizard.

### 3.4 Shield (SRD 5.2: reaction when hit by an attack roll or targeted by
Magic Missile; +5 AC until the start of your next turn, including against the
triggering attack, and no damage from Magic Missile)

- **Eligibility** (`reaction_spell_available` in
  `actions/reaction_spells.py`): ruleset present, actor knows `shield`, has a
  level-1 slot, `combat.can_take_reaction(actor)`, not defeated, not
  `blocks_actions`, and no `shield` effect already active on the actor.
- **Trigger sites**:
  - `AttackResolver._resolve_single_attack`: after the d20 roll when the
    provisional result is a hit against a shield-eligible target (weapon attack
    or spell attack path shares the helper).
  - `SpellCastResolver` `magic_missile` cast: before applying damage to a
    shield-eligible target.
  In both, append `ReactionSpellTrigger(actor_id=target.id, spell_id="shield",
  source_id=attacker_or_caster_id)`, record `ReactionSpellTriggered`, store the
  suspension (`SuspendedWeaponAttack` / `SuspendedSpellCast(phase="shield")`)
  and return `ValidationResult.ok()` without damage.
- **Answer** (`take=True`): resolve the `ReactionSpellProposal` built from
  the trigger (`target_id=actor`, slot 1): validation, `spend_reaction`,
  `SlotSpent`, `_apply_buff` writes `ActiveEffect(spell_id="shield", kind=
  "shield", modifiers=EFFECT_KINDS["shield"], until_turn_start=True,
  rounds_remaining=None)`, records `SpellCast` + `SpellEffectApplied(kind=
  "buff")`. Then `resume_suspended(..., reaction_taken=result.valid)`:
  final hit uses `effective_ac` (now +5) + cover; `AttackResolved.target_ac`
  is the raised AC, `hit` is the final verdict (a natural 20 still hits; an
  original crit never becomes a miss). On a miss no damage is rolled; the
  attacker's action/reaction was still spent. On the magic-missile window,
  `reaction_taken=True` skips the damage to the triggering target.
- **Decline** records `ReactionSpellDeclined`, then resumes with
  `reaction_taken=False`. A rejected shield cast (e.g. slot gone) also pops
  the trigger, records `ActionRejected`, and resumes with
  `reaction_taken=False`; no reaction/slot is spent.
- **Expiry**: `until_turn_start` removes the effect at the start of the
  caster's next turn (`advance_turn`), i.e. exactly "until the start of your
  next turn" — no end-of-turn tick.

### 3.5 Counterspell (SRD 5.2: reaction when you see a creature within 60 ft
casting a spell with V/S/M components; the caster makes a Constitution saving
throw against your spell save DC; on a failure the spell dissipates with no
effect, the action/Bonus Action/Reaction used is wasted, and a slot used for
it is not expended)

- **Window**: at the start of `SpellCastResolver.resolve` for a non-
  `ReactionSpellProposal` cast, after validation, targets are computed and
  `SpellCast` is recorded but *before* slot spend and effect dispatch. The
  casting action/bonus action is spent here (wasted if countered). Scan
  `combat.entries` (initiative order) for eligible counterspellers: different
  side from the caster, alive, not `blocks_actions`, `can_take_reaction`,
  knows `counterspell`, has a level-3 slot, and (when `combat.board is not
  None`) within 60 ft and `line_of_sight` to the caster. If any, append one
  `ReactionSpellTrigger(actor_id=..., spell_id="counterspell",
  source_id=caster.id, source_spell_id=spell.spell_id)` per candidate, record
  `ReactionSpellTriggered` each, set `SuspendedSpellCast(phase="counterspell",
  triggers=tuple(candidates))` and return `ok()`.
- **Answer** (`take=True`): resolve `ReactionSpellProposal` built from the
  trigger (`target_id=caster`, slot 3, `trigger_kind="counterspell"`,
  `source_spell_id=...`): validation (target within 60 ft/LOS), spends the
  counterspeller's reaction and level-3 slot, records `SpellCast` + `SlotSpent`,
  then rolls the caster's Constitution saving throw against the
  counterspeller's spell save DC using the shared `_saving_throw` helper
  (effect modifiers included; seeded d20), recording
  `SpellSaveResolved(character_id=caster, spell_id="counterspell",
  ability="con", ...)`.
  - **Failure**: record `SpellCountered(caster_id=caster,
    spell_id=<countered spell>, counterspeller_id=counter.spell_id)`; clear
    `combat.suspended_resolution`; remove every remaining `counterspell`
    trigger belonging to that suspension (identity); the countered spell's
    slot is not spent and no effect/concentration happens. Its action/bonus
    action stays spent.
  - **Success**: the countered spell is not countered; the counterspell
    reaction and slot stay spent. Resume the suspended cast when no
    unanswered `counterspell` trigger for the suspension remains; otherwise
    wait for the next one.
- **Decline**: record `ReactionSpellDeclined`; resume the cast when no other
  `counterspell` trigger for the suspension remains. If there are none
  initially, the cast proceeds with no suspension.
- **Not counterable**: `ReactionSpellProposal` casts (no counterspell of a
  counterspell — recursion bound and documented deviation). Component data
  is not modeled: every non-reaction cast is eligible (deviation, §7).

### 3.6 Feather Fall (SRD 5.2: reaction when you or a creature you can see
within 60 ft falls; up to five falling creatures slow to 60 ft/round; a
creature landing before the spell ends takes no falling damage and lands on
its feet)

The engine has no vertical position, falling rate, or fall damage, so no
physics are invented. Deterministic minimal contract:

- `CombatEngine.raise_fall_trigger(game, combat, collector, falling_ids)
  -> tuple[ReactionSpellTrigger, ...]`: the only producer (no rule calls it
  today; row 36+ vertical movement may). For each `combat.entries`-ordered
  viewer with live reaction, non-incapacitated, knowing `feather_fall` and a
  level-1 slot, and (board present) at least one falling id within 60 ft with
  line of sight — or the viewer itself among `falling_ids` — append a
  `ReactionSpellTrigger(actor_id=viewer, spell_id="feather_fall",
  falling_ids=tuple(falling_ids))`, record `ReactionSpellTriggered`.
- **Answer** (`take=True`): resolve `ReactionSpellProposal` built from the
  trigger with `target_ids = falling_ids[:5]` (deterministic first five):
  validation (1..5 living targets, each within 60 ft + line of sight when a
  board exists; self allowed), spend reaction + level-1 slot, record
  `SpellCast` + `SlotSpent`, then for each target store
  `ActiveEffect(spell_id="feather_fall", kind="feather_fall",
  rounds_remaining=10)` and record `SpellEffectApplied(kind="utility")`.
  The effect is a pure marker (no modifier); it ticks down at the target's
  end-of-turn like any non-concentration row. Decline records
  `ReactionSpellDeclined`.
- **Deviation**: descent rate, on-feet landing, and fall-damage prevention
  are not modeled; the active spell is castable via its reaction trigger
  entry point and leaves the SRD-visible marker.

### 3.7 Events (`domain/events/events.py`, past tense)

New frozen events: `ReactionSpellTriggered(actor_id, spell_id, source_id:
CharacterId | None = None)`, `ReactionSpellDeclined(actor_id, spell_id,
source_id: CharacterId | None = None)`, `SpellCountered(caster_id, spell_id,
counterspeller_id)`. Shield/counterspell/feather-fall casts emit the existing
`SpellCast`, `SlotSpent`, `SpellEffectApplied`, and `SpellSaveResolved`
chain; attack outcomes emit the existing `AttackResolved`/`DamageApplied`
chain once, after the window. No duplicate resolution event.

## 4. Readied actions

### 4.1 Closed vocabularies and state (`domain/rules/actions/base.py`, `state.py`)

```python
class ReadyTrigger(StrEnum):
    HOSTILE_ENTERS_REACH = "hostile_enters_reach"
    HOSTILE_LEAVES_REACH = "hostile_leaves_reach"

class ReadyResponse(StrEnum):
    WEAPON_ATTACK = "weapon_attack"

@dataclass(frozen=True)
class ReadiedActionState:
    trigger: str          # ReadyTrigger value, or legacy free text
    response: str = ""    # ReadyResponse value; "" for legacy free text
```

`Combat.readied: dict[CharacterId, ReadiedActionState]`. Legacy free-text
triggers (anything outside `READY_TRIGGERS`) remain accepted and stored with
`response=""` exactly as today — they never fire (backward compatible). A
structured trigger requires `response in READY_RESPONSES` (default
`"weapon_attack"` when omitted). `GenericActionProposal.ready_response: str |
None = None`, `SubmitActionCommand.ready_response: str | None = None`,
`ActionRequest.ready_response: str | None = None`.

`ReadyResolver.validate`: trigger non-empty; if structured, response must be
a closed `READY_RESPONSES` value, else reject `invalid_action`; if free-text,
any non-empty response field is rejected `invalid_action`. `_apply` stores
`ReadiedActionState(trigger, response)`; `ReadiedAction` event gains additive
`response: str = ""` (existing event assertions unchanged).

### 4.2 Trigger matching (`MoveResolver`, after the opportunity-attack scan)

After the move resolves (position updated, `Moved` recorded), for each
positioned owner R with a structured `combat.readied[R]` (iterate
`combat.positions` order), evaluate the mover M against R:

- skip if `R == M`, `R` not in `game.characters`, same side, `R` defeated,
  `effects_for(R).blocks_actions`, or `not combat.can_take_reaction(R)`;
- skip if the mover is hidden (`M in combat.hidden`) or, with a board,
  `line_of_sight(R_square, M_new_square)` is false — the owner must see it;
- reach = `melee_reach_ft(R)` (§5); `before = distance(old, R)`, `after =
  distance(new, R)` under the ruleset diagonal rule;
- trigger matches when `trigger == "hostile_enters_reach"` and
  `before > reach and after <= reach`, or `trigger ==
  "hostile_leaves_reach"` and `before <= reach and after > reach`;
- matching does NOT depend on `combat.disengaging` (Disengage only stops
  opportunity attacks).

On match: append `ReadiedActionTrigger(actor_id=R, trigger=..., target_id=M)`
to `pending_reactions` and record `ReadiedActionTriggered(actor_id=R,
trigger=..., target_id=M)`. Triggers are offered after OA triggers, in
`combat.positions` order (§2.5); they never auto-execute and do not suspend
the move. Only `MoveResolver` moves fire these triggers (forced pushes from
spells do not — documented deviation).

### 4.3 Response execution

`ReadiedAttackProposal(actor_id=trigger.actor_id, target_id=trigger.target_id)`
is resolved through `AttackResolver` with `reaction=True` (one attack, no
Extra Attack, normal range/line-of-sight/cover against the target's current
square). Answering a readied trigger:

- `take=True`: resolve the `ReadiedAttackProposal`. On a valid resolution,
  spend the reaction (inside AttackResolver), consume the readied mark
  (`combat.readied.pop(actor_id, None)`), and keep the existing attack event
  chain. On a rejected resolution nothing is spent and the mark stays.
- `take=False`: record `ReadiedActionDeclined(actor_id, trigger, target_id)`;
  the mark stays until the actor's next turn start (it may trigger again).
- Every answer pops its trigger. The mark still expires via
  `clear_turn_effects` at the actor's next turn start (existing behaviour).

New events: `ReadiedActionTriggered(actor_id, trigger, target_id)` and
`ReadiedActionDeclined(actor_id, trigger, target_id)`.

## 5. Weapon reach

- `Weapon.reach_ft: int = 5` (`domain/character/weapon.py`), validated `>= 5`
  (`__post_init__`). `WeaponSpec.reach_ft: int = 5`; `weapon_spec` copies it;
  `_weapon_from_spec` passes it; `encounter._statblock_command` carries
  `weapon.reach_ft`; postgres `_weapon_document` writes `"reach_ft"` and
  `_weapon_from` reads `document.get("reach_ft", 5)` (legacy documents
  default 5).
- Loader `_weapons`: optional `reach_ft` (default 5), int not bool, `>= 5`.
- Helper `melee_reach_ft(character) -> int`:
  `character.equipped_weapon.reach_ft if weapon else 5`.
- `MoveResolver._trigger_opportunity_attacks`: replace the flat
  `OPPORTUNITY_ATTACK_REACH_FT` comparison with the enemy's
  `melee_reach_ft(enemy)` (`before <= reach` and `after > reach`). The
  constant becomes `DEFAULT_REACH_FT = 5` for unarmed combatants.
- `AttackResolver.validate`: melee range check uses
  `max(weapon.range_ft, weapon.reach_ft)` instead of `weapon.range_ft`.
- `weapons.toml` adds the SRD 5.2 reach weapons: `glaive` (1d10 slashing,
  strength, `range_ft = 5`, `reach_ft = 10`), `halberd` (1d10 slashing,
  strength), `pike` (1d10 piercing, strength), `whip` (1d4 slashing,
  dexterity, `reach_ft = 10`). Existing rows omit `reach_ft` (default 5).

## 6. Application, composition root and interfaces

### 6.1 GameService and domain trigger answering

- `ReactionDecider` protocol (application port):
  `decide(game, combat, trigger: ReactionTrigger) -> ReactionProposal | None`
  and `is_agent_controlled(actor_id: CharacterId) -> bool`.
- `CombatEngine.answer_reaction(game, combat, trigger, collector, *, take,
  proposal=None) -> ValidationResult` (domain, no LLM) owns one trigger's
  answer:
  1. verify `trigger is combat.pending_reactions[0]` (identity; FIFO), pop it;
  2. `take=True`: resolve `proposal` (must match the trigger's actor/type;
     application validates decider output before passing); on a valid readied
     response consume `combat.readied[actor]`; on a rejected proposal spend
     nothing and mutate nothing beyond the pop;
  3. `take=False`: record the trigger-specific decline event
     (`OpportunityAttackDeclined`, `ReadiedActionDeclined`,
     `ReactionSpellDeclined`);
  4. finish the suspended resolution when this trigger was its last pending
     one: shield always resumes with `reaction_taken = (take and result.valid)`;
     counterspell resumes when no `counterspell` trigger of the suspension
     remains and the cast was not countered (countered failure already cleared
     the suspension in §3.5). Resuming calls `resume_suspended`.
  5. never advances the turn (application owns turn flow).
- `GameService._drain_pending_reactions`: iterates `pending_reactions` in
  order. An owner is AI-owned when it is on the enemy side, or the decider
  reports `is_agent_controlled(owner)` (agent-controlled party member). AI
  triggers are popped/answered immediately: with a decider, ask it and
  validate the returned proposal against the trigger (mismatch, exception,
  model failure, or invalid decision → deterministic decline fallback); enemy
  triggers with no decider decline immediately (row-29 behaviour). Human-owned
  party triggers stay queued. If the oldest blocking trigger of a suspension
  belongs to a human, stop draining and return; combat remains suspended.
  If combat ends, clear `pending_reactions`, `suspended_resolution`, and the
  pending-completion marker.
- `GameService.submit_action`: if `combat.suspended_resolution is not None`,
  return a rejected `TurnReport(error_code="reaction_pending")` with no
  mutation. After a resolution that suspends, do not advance the turn. Track
  the continuation in `GameService` (`pending_completion`: `"player_action"`
  for a submitted action, `"enemy_chain"` for an enemy-chain step). One shared
  `_finish_resolution` helper: if suspended → stop; otherwise drain AI
  triggers, apply the pending completion (`advance_turn`, then
  `_run_enemy_chain` or continue the enemy chain), stopping again if a new
  suspension or human-owned suspended trigger blocks. `_run_enemy_chain` and
  `submit_action` both route through it; `advance_turn` is never called with a
  suspension set.
- `GameService.submit_reaction`: validates game running / combat active /
  pending non-empty / owner owns the oldest trigger (existing errors); builds
  the proposal with `build_reaction_proposal(trigger, self._ruleset)` when
  `take=True`, calls `engine.answer_reaction`, then `_finish_resolution` so a
  resumed turn / enemy chain completes inside the same response. `accepted`,
  `error_code`, `reason` reflect the reaction's validation result (decline is
  accepted=True). Existing OA semantics and tests stay unchanged.

### 6.2 Agent decision pipeline (`ReactionTurnService`, `CharacterAgent`)

- `ReactionContext` additive fields (defaults preserve existing OA tests):
  `trigger: ReactionTrigger | None = None`, `trigger_kind: str =
  "opportunity_attack"`, `spell_id: str = ""`, `spell_level: int = 0`,
  `source_spell_id: str = ""`, `falling_ids: tuple[str, ...] = ()`.
  `ReactionContext.mover` remains the OpponentBrief for the trigger target
  (mover/target/attacker/caster); for `feather_fall` it may be the first
  falling creature when visible.
- `DECISION_SCHEMA.action_type` enum adds `"readied_action"` and
  `"reaction_spell"`. `CharacterAgent.build_reaction_system_prompt(
  trigger_kind="opportunity_attack")` and `build_reaction_user_prompt(
  context, rejection=None)` describe the exact trigger:
  - OA: unchanged choices `opportunity_attack` | `decline`;
  - readied: `readied_action` | `decline`, target fixed to the trigger
    target; system prompt states the readied trigger and the fixed response
    (`weapon_attack`);
  - reaction spell: `reaction_spell` | `decline`, spell fixed by the trigger
    (shield/counterspell/feather_fall); user prompt names the trigger context
    (who hit/ cast what within 60 ft/ is falling) and DCs/range facts.
  `map_reaction_decision` branches on `context.trigger_kind`, fixes actor and
  targets from context (never from the model), and builds
  `OpportunityAttackProposal`, `ReadiedAttackProposal`, or
  `ReactionSpellProposal` (slot level = `context.spell_level`,
  `trigger_kind`, `source_spell_id`, `falling_ids[:5]`).
- `ReactionTurnService.decide(game, combat, trigger)` accepts every
  `ReactionTrigger`, building the matching `ReactionContext` with
  `build_perception(..., require_active=False)`; unknown/absent context or
  model error/timeout/retries exhausted still returns `None` (deterministic
  decline). It never mutates state. `register` accepts both `AgentProfile` and
  the new `EnemyAgentProfile`.

### 6.3 Composition root (`src/session/factory.py`)

- `application/agents/profiles.py`: `EnemyAgentProfile` (fields
  `character_name`, `character_class`, `persona`, `objective`,
  `model_profile`) and `load_enemy_profiles(path) -> dict[str,
  EnemyAgentProfile]` reading the additive `[enemy_agents.<statblock_id>]`
  tables in `config/agents.toml` (keys ignored by `load_agent_profiles`);
  validates the same string/class constraints as `AgentProfile` without
  stats. `config/agents.toml` gains entries for `goblin_scout`,
  `goblin_skulker`, `orc_brute` (character names "Goblin Scout", "Goblin
  Skulker", "Orc Brute"; `character_class = "fighter"`; short persona and
  objective; `model_profile = "cheap"`).
- `build_session`/`_wire_party`: when `agent_mode is not None`, construct
  `ReactionTurnService(service, runtime, model_catalog, agent_profiles,
  telemetry=telemetry)` (it registers itself as the service's reaction
  decider), register every party agent actor id with its `AgentProfile`, and
  after adding encounter enemies register each enemy actor id whose
  character name matches an `EnemyAgentProfile.character_name`
  (case-insensitive). `GameSession` gains additive
  `reaction_service: ReactionTurnService | None = None`. When `agent_mode is
  None`, no reaction service is built: enemy triggers keep the deterministic
  decline fallback and party triggers stay pending for the human.
- Fake mode uses the same scripted gateway; a reaction decision that is not a
  legal response to the trigger falls back to decline deterministically.

### 6.4 Human path: view, session, CLI, API, web

- `PendingReactionView` keeps `enemy_id` (trigger owner), `mover_id` (trigger
  target/source), `message`, and gains additive `kind: str =
  "opportunity_attack"` (`"opportunity_attack"` | `"readied_action"` |
  `"reaction_spell"`) and `spell_id: str = ""`. OA views keep the exact
  existing message and defaults so existing equality tests stay green.
  Messages: readied `"{owner} may take a readied attack against {target}"`;
  reaction spell `"{owner} may cast {spell_id}"` (+ `" against {source}"`
  when a source exists).
- `src/session/play.py`: `parse_input` accepts `react take` and `react
  decline` (anything else → `usage`); `apply_input` answers the oldest
  pending trigger for its view owner via `GameService.submit_reaction`
  (`InputOutcome(kind="reaction", turn_report=...)`; domain errors map to
  `kind="error"`). `advance` stops (returns `None`) when
  `combat.suspended_resolution` is set and the oldest blocking trigger is
  human-owned (party actor not agent-controlled).
- CLI (`interfaces/cli/renderer.py`, `app.py`): `render_game_view` prints
  pending reactions when present (e.g. `Pending reaction: {message}` and
  `react take | react decline`); help text lists `react take|decline`;
  `describe_event` adds lines for the new events. No rules logic.
- API (`interfaces/api/dto.py`, `app.py`): `PendingReactionResponse` and
  `GameViewResponse.pending_reactions`; `ActionRequest.ready_response` passed
  into `SubmitActionCommand`; new `POST /api/v1/games/{game_id}/reactions`
  with body `ReactionRequest(take: bool)` (Idempotency-Key scoped to
  `games/{game_id}/reactions`): under the per-game lock, reads the view,
  answers `view.pending_reactions[0]` (owner = its `enemy_id`) through
  `SubmitReactionCommand`, returns `TurnReportResponse`; no pending trigger
  maps to the existing `InvalidActionError` response. Routes stay thin.
- Web (`interfaces/web/static/game.html`, `app.js`): a hidden-by-default
  `#reaction-panel` listing `view.pending_reactions` with Take / Decline
  buttons (textContent only, fresh Idempotency-Key, immediate refresh);
  `EVENT_FORMATTERS` covers the new wire event types (the web gate test
  enumerates them). No game rules in JS.

## 7. Documented deviations and non-goals

- **Readied vocabulary is intentionally narrow**: triggers are only
  `hostile_enters_reach` and `hostile_leaves_reach`; the only response is
  `weapon_attack`. Readied spells (with concentration), readied movement,
  readied release-object, arbitrary/DM triggers, and readied responses to
  non-movement events are deferred. Legacy free-text triggers remain stored
  but never fire.
- **Readied triggers fire only on grid `move`**, not on forced movement from
  spell pushes; visibility requires `line_of_sight` on a board (hidden mover
  suppresses) and ignores Disengage.
- **Counterspell** has no component data: every non-reaction cast is
  counterable; only opposing-side creatures are offered the reaction
  (same-side/ally counterspell is not offered because reaction validation
  requires an opposing-side target); a counterspell itself cannot be
  counterspelled (single-level window; recursion avoided); on failure the
  caster's action/bonus action/reaction is wasted and its slot is not expended
  (SRD 5.2); when the counterspell save succeeds the counterspell's slot and
  reaction remain spent.
- **Shield** triggers on weapon attack rolls, spell attack rolls, and Magic
  Missile; +5 AC applies to the triggering attack (a natural 20 still hits);
  a shield effect is not re-offered while already active; taking shield
  against Magic Missile negates that cast's damage to the warded target.
- **Feather Fall** has no vertical/falling model: the reaction exists only
  through `CombatEngine.raise_fall_trigger` (no rule calls it yet); the effect
  is a 10-round marker on up to five targets; descent rate, landing on feet,
  and fall-damage prevention are not modeled.
- **Reach** is a property of the equipped melee weapon (`reach_ft`); unarmed
  reach is 5 ft. The path-independent straight-line movement deviation from
  row 29 is unchanged (a hop through reach without ending outside it does not
  provoke).
- **No new AI capability** beyond reaction decisions; enemy/party agent
  reaction prompts go through the existing structured decision pipeline with
  the same deterministic decline fallback. A human reaction has no timeout:
  combat stays suspended until answered (or decline). Out-of-combat reaction
  casting, material components, class-list completion (row 48), and fall /
  vertical physics are out of scope.

## 8. Test plan (names are contracts)

- `tests/domain/test_weapon_reach.py` (new): `test_weapon_reach_defaults_to_five_and_rejects_below_five`, `test_loader_reads_optional_reach_and_defaults_to_five`, `test_reach_weapon_attacks_at_ten_feet_but_not_fifteen`, `test_opportunity_attack_trigger_uses_weapon_reach`, `test_shipped_reach_weapons_match_srd_rows`, `test_weapon_document_round_trips_reach_and_defaults_legacy_five`.
- `tests/domain/test_readied_actions.py` (new): `test_structured_ready_stores_trigger_and_response`, `test_legacy_free_text_trigger_is_kept_and_never_fires`, `test_unknown_trigger_response_is_rejected`, `test_hostile_entering_reach_raises_readied_trigger`, `test_hostile_leaving_reach_raises_readied_trigger`, `test_readied_trigger_does_not_depend_on_disengage`, `test_readied_trigger_requires_unspent_reaction`, `test_readied_attack_proposal_resolves_as_reaction_and_consumes_mark`, `test_readied_attack_rejection_keeps_mark_and_spends_no_reaction`, `test_readied_decline_keeps_mark`.
- `tests/domain/test_reaction_spells.py` (new): `test_reaction_spell_rows_match_srd`, `test_reaction_spell_requires_reaction_proposal`, `test_shield_applies_plus_five_ac_until_next_turn_start`, `test_shield_turns_a_hit_into_a_miss`, `test_shield_does_not_negate_natural_twenty`, `test_shield_expires_at_casters_next_turn_start`, `test_shield_negates_magic_missile_damage`, `test_counterspell_failed_save_counters_without_spending_slot`, `test_counterspell_successful_save_lets_spell_resolve`, `test_counterspell_spends_reaction_and_third_level_slot`, `test_counterspell_window_only_for_opposing_side_within_sixty_feet`, `test_feather_fall_marks_up_to_five_falling_creatures`, `test_feather_fall_trigger_requires_reaction_and_slot`.
- `tests/domain/test_reaction_windows.py` (new): `test_suspended_weapon_attack_rejects_other_actions_until_answered`, `test_suspended_weapon_attack_resumes_without_rerolling_d20`, `test_extra_attack_repeats_resume_after_shield_window`, `test_counterspell_failure_clears_suspension_and_remaining_triggers`, `test_multiple_counterspellers_answered_in_initiative_order`.
- `tests/application/test_game_service.py` (extend): `test_shield_window_surfaces_pending_reaction`, `test_submit_reaction_shield_resumes_attack`, `test_counterspell_window_ai_declines_by_default`, `test_readied_action_trigger_surfaces_and_takes`, `test_suspended_combat_rejects_submit_action_with_reaction_pending`, `test_enemy_chain_stops_while_suspended_and_resumes`.
- `tests/application/agents/test_reaction_service.py` (extend): `test_agent_readied_decision_builds_readied_attack`, `test_agent_shield_decision_builds_reaction_spell_proposal`, `test_agent_counterspell_decision_target_fixed_to_caster`, `test_reaction_spell_model_failure_falls_back_to_decline`, `test_agent_cannot_choose_spell_for_trigger`.
- `tests/session/test_session_factory.py` / `tests/session/test_play.py` (extend): `test_factory_wires_reaction_service_and_enemy_profiles`, `test_factory_without_agent_mode_has_no_reaction_service`, `test_parse_input_react_verb`, `test_apply_input_react_decline_answers_pending_trigger`, `test_advance_stops_for_human_reaction_when_suspended`.
- `tests/interfaces/test_renderer.py`, `tests/interfaces/api/test_app.py`, `tests/interfaces/api/test_dto.py`, `tests/interfaces/web/test_drawer.py` / `test_event_feed.py` (extend): `test_render_game_view_shows_pending_reactions`, `test_reactions_route_answers_oldest_trigger`, `test_reactions_route_idempotent_replay`, `test_game_view_response_includes_pending_reactions`, `test_reaction_panel_posts_take_and_decline_with_fresh_keys`, `test_event_formatters_cover_reaction_events`.
- `tests/conformance/` (extend): `test_shield_conformance`, `test_counterspell_conformance`, `test_readied_attack_conformance`, `test_reach_weapon_opportunity_attack_conformance`; update `tests/conformance/test_actions_conformance.py` `EXPECTED_EVENTS` with `READIED_ATTACK: ("attack_resolved",)` and `_proposal_for` case; update the two readied-state assertions to `.trigger` (named test update).
- `tests/docs/test_rules_coverage.py`: `test_reaction_economy_completion_register` (counts + deviations tuple); freshness gate byte-for-byte.
