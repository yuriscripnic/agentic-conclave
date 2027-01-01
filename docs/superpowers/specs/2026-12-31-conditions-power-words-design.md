# Conditions and Power Words — design

Date: 2026-12-31
Programme: Part V - Full SRD 5.2 Completeness, row 39.
Authorities: `CLAUDE.md`, SRD 5.2 (CC-BY-4.0), `docs/rules-coverage.md`, the R4/R27
conditions design (`2026-10-19-conditions-completion-design.md`), the row-32
petrified/staged-save design, row-33 effect-modifier layer, row-36
mobility/teleport, row-37 vision/light and row-38 mental-control designs. Rows
32-38 are complete at execution time.

## 1. Scope

Activate the 15 deferred SRD 5.2 debuff-condition and power-word spells:

| Spell | Lvl | Classes (shipped) | Save | Conc | Rounds | Verb / kind | Contract |
|---|---|---|---|---|---|---|---|
| `color_spray` | 1 | wizard | con | no | 1 | `save_impairment` / `blinded_eot` | 15-ft cone; fail BLINDED until end of caster's next turn |
| `grease` | 1 | wizard | dex | no | 10 | `ground_hazard` / `grease` | 10-ft square, difficult terrain; Prone on cast, enter, end turn |
| `hideous_laughter` | 1 | wizard | wis | yes | 10 | `save_impairment` / `hideous_laughter` | Prone + Incapacitated; repeat end-of-turn and damage saves |
| `sleep` | 1 | wizard | wis | yes | 10 | `save_impairment` / `sleep` | 5-ft-radius sphere; Incapacitated then Unconscious on repeat |
| `phantasmal_force` | 2 | wizard | int | yes | 10 | `save_impairment` / `phantasmal_force` | 2d8 psychic on each caster turn; Study ends it |
| `bestow_curse` | 3 | cleric, wizard | wis | yes | 10 | `save_impairment` / `bestow_curse` | touch; one of four closed curse effects |
| `fear` | 3 | wizard | wis | yes | 10 | `save_impairment` / `fear` | 30-ft cone; drop item, Frightened, forced Dash away |
| `slow` | 3 | wizard | wis | yes | 10 | `save_impairment` / `slowed` | 40-ft cube; slowed modifiers; end-of-turn repeat save |
| `confusion` | 4 | wizard | wis | yes | 10 | `save_impairment` / `confused` | 10-ft-radius sphere; d10 behavior table each turn |
| `phantasmal_killer` | 4 | wizard | wis | yes | 10 | `save_impairment` / `phantasmal_killer` | 4d10 psychic, check/attack disadvantage, repeat damage |
| `eyebite` | 6 | wizard | wis | yes | 10 | `save_impairment` / `eyebite` | Asleep, Panicked or Sickened; repeat action retarget |
| `irresistible_dance` | 6 | wizard | wis | yes | 10 | `save_impairment` / `irresistible_dance` | Charmed, dance in place, action to collect itself |
| `symbol` | 7 | cleric, wizard | per effect | no | 0 | `glyph` / `symbol` | placed glyph; six closed effects in a 60-ft sphere |
| `power_word_stun` | 8 | wizard | none | no | 0 | `power_word` / `power_word_stun` | hp <= 150 Stunned, else Speed 0 until caster's next turn |
| `power_word_kill` | 9 | wizard | none | no | 0 | `power_word` / `power_word_kill` | hp <= 100 dies, else 12d12 psychic |

Out of scope: new `ConditionType` members (all 15 SRD conditions are complete),
new `ConditionEffects` fields, a general glyph/trap subsystem, an illusion
subsystem, dialogue/social effects, material components, class-list completion
(row 48), any LLM in the rules path, and any new dependency.

## 2. Engine rulings

### 2.1 Conditions vs effect kinds

No `ConditionType` or `ConditionEffects` row changes. Every spell state maps to
an existing condition plus, where needed, a row-33/36/38 `ActiveEffect` kind and
closed `EffectModifiers` row. Reused conditions: BLINDED (`color_spray`), PRONE
(`grease`, `hideous_laughter`), INCAPACITATED (`hideous_laughter`, `sleep`,
`symbol` Pain), UNCONSCIOUS (`sleep`, `eyebite` Asleep, `symbol` Sleep),
FRIGHTENED (`fear`, `eyebite` Panicked, `symbol` Fear), POISONED (`eyebite`
Sickened), CHARMED (`irresistible_dance`), STUNNED (`power_word_stun`, `symbol`
Stunning). `SLOWED`, `CONFUSED`, `ASLEEP` etc. are not condition types; they are
`ActiveEffect.kind` values, matching row 38's ruling.

`src/domain/rules/impairment.py` (new, domain-pure) holds the closed vocabulary
(`ALL_ABILITIES = frozenset(AbilityType)` is defined in `impairment.py`/`effects.py`):

```python
IMPAIRMENT_KINDS = frozenset({
    "blinded_eot", "hideous_laughter", "sleep", "phantasmal_force", "fear",
    "slowed", "confused", "phantasmal_killer", "bestow_curse",
    "irresistible_dance", "eyebite", "power_word_stun", "power_word_kill",
    "grease", "symbol",
})
IMPAIRMENT_VERBS = {
    "save_impairment": frozenset({
        "blinded_eot", "hideous_laughter", "sleep", "phantasmal_force", "fear",
        "slowed", "confused", "phantasmal_killer", "bestow_curse",
        "irresistible_dance", "eyebite",
    }),
    "power_word": frozenset({"power_word_stun", "power_word_kill"}),
    "ground_hazard": frozenset({"grease"}),
    "glyph": frozenset({"symbol"}),
}
SYMBOL_EFFECTS = ("death", "discord", "fear", "pain", "sleep", "stunning")
SYMBOL_EFFECT_KINDS = {
    "death": "symbol_death", "discord": "symbol_discord",
    "fear": "symbol_fear", "pain": "symbol_pain",
    "sleep": "symbol_sleep", "stunning": "symbol_stunning",
}
IMPAIRMENT_CHOICES = {
    "bestow_curse": ("str", "dex", "con", "int", "wis", "cha",
                     "attack_disadvantage", "forced_dodge", "extra_damage"),
    "eyebite": ("asleep", "panicked", "sickened"),
}
AOE_IMPAIRMENT_KINDS = frozenset(
    {"blinded_eot", "sleep", "fear", "slowed", "confused"}
)
IMPAIRMENT_CONCENTRATION = {
    "blinded_eot": False, "hideous_laughter": True, "sleep": True,
    "phantasmal_force": True, "fear": True, "slowed": True, "confused": True,
    "phantasmal_killer": True, "bestow_curse": True,
    "irresistible_dance": True, "eyebite": True,
    "power_word_stun": False, "power_word_kill": False,
    "grease": False, "symbol": False,
}
IMPAIRMENT_GRANTED_CONDITIONS = {
    "blinded_eot": (ConditionType.BLINDED,),
    "hideous_laughter": (ConditionType.PRONE, ConditionType.INCAPACITATED),
    "sleep": (ConditionType.INCAPACITATED, ConditionType.UNCONSCIOUS),
    "fear": (ConditionType.FRIGHTENED,),
    "irresistible_dance": (ConditionType.CHARMED,),
    "eyebite_asleep": (ConditionType.UNCONSCIOUS,),
    "eyebite_panicked": (ConditionType.FRIGHTENED,),
    "eyebite_sickened": (ConditionType.POISONED,),
    "symbol_discord": (),
    "symbol_fear": (ConditionType.FRIGHTENED,),
    "symbol_pain": (ConditionType.INCAPACITATED,),
    "symbol_sleep": (ConditionType.UNCONSCIOUS,),
    "symbol_stunning": (ConditionType.STUNNED,),
}
WAKEABLE_KINDS = frozenset({"sleep", "eyebite_asleep", "symbol_sleep"})
FORCED_BEHAVIOR_KINDS = frozenset(
    {"confusion_move", "confusion_idle", "confusion_attack", "must_dash_away"}
)
```

Helpers in `impairment.py`: `symbol_save_ability(effect) -> str` (death con,
discord/fear/sleep/stunning wis, pain con), `symbol_condition(effect) ->
ConditionType | None`, `symbol_damage(effect) -> tuple[int, int, str]` (death
`(10, 10, "necrotic")`), `symbol_duration_rounds(effect) -> int` (discord/fear/
pain/stunning 10, sleep 100, death 0), `bestow_curse_modifiers(choice) ->
EffectModifiers`.

### 2.2 EffectModifiers and ActionEconomy additions

`EffectModifiers` gains six additive bool fields (combine OR): `speed_halved`,
`attacks_against_advantage`, `no_reactions`, `no_bonus_actions`,
`action_or_bonus_only`, `one_attack_per_action`. `ac_bonus` already sums ints
(-2 is legal); `save_disadvantage_abilities`, `check_disadvantage_abilities`,
`attack_roll_disadvantage` and `speed_zero` exist from rows 33/36/38.

`EFFECT_KINDS` adds: `slowed` (`speed_halved=True`, `ac_bonus=-2`,
`save_disadvantage_abilities={DEX}`, `no_reactions=True`,
`action_or_bonus_only=True`, `one_attack_per_action=True`), `confused`
(`no_bonus_actions=True`, `no_reactions=True`), `irresistible_dance`
(`speed_zero=True`, `save_disadvantage_abilities={DEX}`,
`attack_roll_disadvantage=True`, `attacks_against_advantage=True`),
`irresistible_dance_short` (`speed_zero=True`), `phantasmal_killer`
(`attack_roll_disadvantage=True`, `check_disadvantage_abilities=ALL_ABILITIES`),
`discord` (`attack_roll_disadvantage=True`,
`check_disadvantage_abilities=ALL_ABILITIES`), `power_word_stun_speed_zero`
(`speed_zero=True`), plus empty rows for `blinded_eot`, `hideous_laughter`,
`sleep`, `phantasmal_force`, `fear`, `bestow_curse`, and the `eyebite_*` /
`symbol_*` kinds. `CHOICE_KINDS["bestow_curse"]` maps the six ability tokens to
`check_disadvantage_abilities={ability}, save_disadvantage_abilities={ability}`;
the other three tokens map to `EffectModifiers()` (their hooks follow).

`target_attack_roll_mode(modifiers)` in `effects.py` combines
`attacks_against_advantage` and `attacks_against_disadvantage` through
`combine_modes` (both cancel to NORMAL); every target-side attack consult uses
it. Consult sites:
- `mobility.effective_speed_ft`: after zero checks, haste doubling and speed
  bonus, halve the result (`// 2`) when `modifiers_for(...).speed_halved`.
- Turn economy: `ActionEconomy` gains `bonus_actions_blocked: bool = False` and
  `action_or_bonus_only: bool = False`; `use`/`can_take_action`/
  `can_take_bonus_action` enforce them. The engine sets both at turn start
  (and combat start) from `modifiers_for(combat, actor_id)`.
- Reactions: `Combat.can_take_reaction` returns False while
  `modifiers_for(self, character_id).no_reactions` (single gate used by
  opportunity attacks and row-35 reaction casts).
- Attack resolver: `resolve` caps attacks at one when `one_attack_per_action`;
  `_attack_mode` combines DISADVANTAGE when `impairment.source_attack_
  disadvantage(combat, actor_id, target_id)`. `spell_cast._attack_mode` does
  the same source-scoped consult. `effective_ac` already reads `ac_bonus`, so
  Slow's -2 needs no new site.

### 2.3 State and turn anchoring

`ActiveEffect` gains additive fields: `expires_on_turn_of: CharacterId | None =
None`, `expires_turn_phase: str = ""` (`""`/`"start"`/`"end"`), `created_round:
int = 0`, `action_repeat_save: bool = False`.

`src/domain/combat/state.py` gains:

```python
@dataclass
class ForcedBehavior:
    kind: str                          # FORCED_BEHAVIOR_KINDS member
    source_id: CharacterId | None
    spell_id: str
    directive: str = ""                # confusion direction n/e/s/w or ""
    target_id: CharacterId | None = None
    source_square: Square | None = None

@dataclass
class HazardZone:
    spell_id: str
    caster_id: CharacterId
    origin: Square
    squares: tuple[Square, ...]
    save_ability: AbilityType
    save_dc: int
    condition: ConditionType
    difficult_terrain: bool = True
    rounds_remaining: int = 10
    created_round: int = 0

@dataclass
class Glyph:
    spell_id: str
    caster_id: CharacterId
    origin: Square
    effect: str                        # SYMBOL_EFFECTS member
    save_dc: int
```

`Combat` gains `forced_behaviors: dict[CharacterId, ForcedBehavior]` (one per
target, newer replaces), `hazard_zones: dict[tuple[CharacterId, str],
HazardZone]`, `hazard_entered: set[CharacterId]`, `glyphs:
dict[tuple[CharacterId, str], Glyph]`, `eyebite_resisted:
dict[CharacterId, set[CharacterId]]`. `clear_turn_effects(actor_id)` also
discards `actor_id` from `hazard_entered`.

Turn-anchored expiry is `impairment.expire_turn_anchored_effects(game, combat,
collector, actor_id, phase)`: remove effects with `expires_on_turn_of ==
actor_id`, `expires_turn_phase == phase` and `combat.round_number >
effect.created_round`, stripping granted conditions. Engine calls it with
`("end", ending actor)` in `advance_turn` before seating the next actor and
`("start", seated actor)` after seating/economy rebuild. This models "until
end of your next turn" (`color_spray`) and "until start of your next turn"
(`power_word_stun`'s Speed 0 branch) without target-relative drift.

### 2.4 New verbs and `save_impairment`

`SPELL_EFFECTS` gains `save_impairment`, `power_word`, `ground_hazard`,
`glyph`; `SpellData` gains `impairment_kind: str = ""` and `hp_threshold: int =
0`. `SpellCastProposal` gains `retarget: bool = False` (eyebite only, §2.11).

`save_impairment` resolves single-target rows through the normal targeted
geometry and AoE rows (`aoe` non-empty) through the existing
`_aoe_squares`/`_aoe_affected` template path (rows 37/38 generalised that
branch). The caster is always excluded; allies are not spared (existing AoE
convention). Each target makes one save through the shared `_target_save`
seeded machinery (bless/effect modifiers/cover-less), recording
`SpellSaveResolved`; on failure `impairment.apply_save_impairment(game, combat,
collector, actor, target, spell, proposal)` applies the kind's effect and records
`SpellEffectApplied(kind=spell.impairment_kind)`. A successful save does nothing
except `phantasmal_killer` (half damage, spell ends). `save_impairment` rows
carry the target's `condition`/`damage` fields only where §2.5 says so; the
impairment kind table is the authority.

`save_impairment` joins `_TARGETED_EFFECTS`, `_SAVE_EFFECTS`, the resolver's
pre-dispatch concentration-break set (so a concentration cast frees the old
spell before storing its own effects), and the AoE dispatch branch. Resolution
stores impairment effects through `impairment.apply_impairment_effect(...,
caster_id, spell_id, target_id, kind, modifiers, choice, rounds_remaining,
concentration, save_ability, save_dc, damage_end, action_repeat_save,
expires_on_turn_of, expires_turn_phase, created_round, value)`; the helper
applies every `IMPAIRMENT_GRANTED_CONDITIONS[kind]` condition through
`apply_condition` (stripping on failure as the shared rule dictates), stores
the `ActiveEffect` with `add_effect`, and records `SpellEffectApplied`. Impairment
effects always store `save_dc` (used by end-of-turn, damage-triggered, action
and start-of-turn saves), `rounds_remaining=None` for concentration effects and
`spell.duration_rounds` for non-concentration ones.

### 2.5 Per-spell contracts

All save-based rows use the shared seeded `_target_save`; "fresh" saves below
are fresh ability checks with no modifiers/bless, matching row 37's sleet rule.

- **color_spray** — 15-ft cone (range 0, `cone(15)`), CON save. Failure stores
  `ActiveEffect(kind="blinded_eot", concentration=False,
  expires_on_turn_of=caster, expires_turn_phase="end",
  created_round=combat.round_number, rounds_remaining=None)` and applies
  BLINDED (`source_id=caster`). Expiry at end of the caster's next turn removes
  the effect and strips BLINDED. Success does nothing. Caster excluded.
- **grease** — `ground_hazard` places a `HazardZone` over `cube(10)` at range 60
  for 10 rounds, non-concentration, with `save_ability=dex`,
  `condition=PRONE`, `difficult_terrain=True`. On cast every living non-caster
  creature in the squares makes a DEX save (failure PRONE). A mover entering
  the area as a transition (triggered at most once per turn through
  `hazard_entered`) and a creature ending its turn in the area also make the
  save. `HazardCreated`/`HazardRemoved` record placement/expiry; the zone ticks
  at the end of the caster's turn (skipping its creation round).
- **hideous_laughter** — one target, WIS save. Failure applies PRONE and
  INCAPACITATED, stores `ActiveEffect(kind="hideous_laughter",
  concentration=True, save_ability=WIS, save_dc=dc, rounds_remaining=None)`;
  end-of-turn WIS repeat save (`_roll_effect_saves`) and a damage-triggered WIS
  save with ADVANTAGE (below) both end the spell on the target on success,
  stripping both conditions. The "can't stand up" clause is moot: the engine
  has no stand-up action. Upcast extra targets are not modelled.
- **sleep** — `sphere(5)` (5-ft radius), WIS save. Failure applies INCAPACITATED
  (no save fields/duration), stores `ActiveEffect(kind="sleep",
  concentration=True, damage_end="any")` and a `StagedCondition(spell_id=
  "sleep", caster_id=caster, condition=UNCONSCIOUS, initial_condition=
  INCAPACITATED, save_ability=WIS, save_dc=dc, failures_to_commit=1,
  successes_to_end=1)`. The end-of-turn staged save removes INCAPACITATED on
  success or commits UNCONSCIOUS on failure. Damage removes the effect (row-38
  `damage_end="any"` hook) and strips both conditions plus the tracker;
  concentration break removes the effect and strips both; `shake_awake` (§2.12)
  does the same. The sleep-immunity/elf clause is not modelled.
- **phantasmal_force** — one target, INT save. Failure stores
  `ActiveEffect(kind="phantasmal_force", concentration=True)`; at the start of
  each of the caster's later turns `apply_turn_start` rolls seeded 2d8 psychic
  and applies it to the target (`damage_type="psychic", source_id=caster`).
  Success does nothing. The phantasm has no board object: the target is treated
  as within 5 ft of it. `study` (§2.12) with an Investigation check against the
  spell DC ends the effect on success.
- **fear** — 30-ft cone (`cone(30)`), WIS save. Failure calls
  `Character.drop_weapon()` (row 38), applies FRIGHTENED (`source_id=caster`),
  stores `ActiveEffect(kind="fear", concentration=True)` and a
  `ForcedBehavior(kind="must_dash_away", source_id=caster, spell_id="fear")`.
  At the start of each target turn the behavior spends Dash and grants the dash
  movement; the gate only admits moves ending strictly farther from the caster
  (skipped when no farther square exists). At end of turn, if
  `fear_source_in_sight` is false, a fresh WIS save ends the effect on that
  target; success strips FRIGHTENED and the behavior and breaks concentration
  only when no same-spell effect remains.
- **slow** — `cube(40)`, WIS save (every non-caster in the cube). Failure stores
  `ActiveEffect(kind="slowed", concentration=True, save_ability=WIS,
  save_dc=dc)`; its modifiers halve speed, give -2 AC, DEX save disadvantage,
  no reactions, action-or-bonus-only and one attack per action. End-of-turn WIS
  repeat save ends the spell on the target (last one breaks concentration with
  `reason="target_saved"`). Somatic 25% failure is not modelled.
- **confusion** — `sphere(10)`, WIS save. Failure stores
  `ActiveEffect(kind="confused", concentration=True, save_ability=WIS,
  save_dc=dc)` with `no_bonus_actions`/`no_reactions`. At the start of each
  target turn `apply_turn_start` rolls seeded d10: 1 → `confusion_move` with a
  seeded d4 cardinal direction (n/e/s/w), action spent; 2-6 →
  `confusion_idle` (`forced_pass`, movement 0, action spent); 7-8 →
  `confusion_attack` against a seeded random living creature within 5 ft
  (movement 0; `forced_pass` when none is in reach); 9-10 → no behavior (target
  chooses). `ForcedBehaviorApplied` records the roll/behavior. End-of-turn WIS
  repeat save ends the effect.
- **phantasmal_killer** — one target within 120 ft, WIS save. Failure takes
  scaled 4d10 psychic (`+1d10` per slot above 4; `value` stores the dice count)
  and stores `ActiveEffect(kind="phantasmal_killer", concentration=True,
  save_ability=WIS, save_dc=dc, value=dice_count)`. Success takes half damage
  and the spell ends (no effect). End-of-turn WIS repeat save: failure takes the
  same scaled psychic damage again; success ends the effect on the target.
- **eyebite** — see §2.11. WIS save; choice `asleep`/`panicked`/`sickened`.
  Failure applies the matching effect kind (`eyebite_asleep`,
  `eyebite_panicked`, `eyebite_sickened`, all `concentration=True`):
  Asleep applies UNCONSCIOUS with `damage_end="any"` and wakes on damage or
  `shake_awake`; Panicked applies FRIGHTENED plus `must_dash_away`, ending at
  end of turn when the target is at least 60 ft from the caster and cannot see
  them; Sickened applies POISONED. Success adds the target to
  `Combat.eyebite_resisted[caster]`.
- **irresistible_dance** — one target, WIS save. Failure applies CHARMED
  (`source_id=caster`) and stores `ActiveEffect(kind="irresistible_dance",
  concentration=True, save_ability=WIS, save_dc=dc, action_repeat_save=True)`;
  modifiers set `speed_zero`, DEX save disadvantage, attack disadvantage and
  `attacks_against_advantage`. The target can spend its action on `repeat_save`
  (§2.12) to roll a fresh WIS save ending the effect on success. Success on the
  initial save instead stores non-concentration
  `ActiveEffect(kind="irresistible_dance_short", rounds_remaining=1)`
  (`speed_zero=True`), dancing until the end of its next turn with no Charmed.
- **symbol** — see §2.9. `glyph` verb; the row's choice selects one of the six
  effects; no `save_ability`/damage in the row (the impairment table owns them).
- **power_word_stun** — see §2.10. No save; `hp_threshold=150`. Target hp <=
  150: apply STUNNED through `apply_condition` with `save_ability=CON,
  save_dc=dc` (end-of-turn CON recovery save ends it). Otherwise store
  `ActiveEffect(kind="power_word_stun_speed_zero", speed_zero=True,
  expires_on_turn_of=caster, expires_turn_phase="start",
  created_round=combat.round_number)`.
- **power_word_kill** — see §2.10. No save; `hp_threshold=100`. Target hp <=
  100: `confirm_death(game, combat, collector, target.id)` (no damage roll).
  Otherwise roll seeded 12d12 psychic and `apply_damage_and_drop(...,
  damage_type="psychic", source_id=caster)`. `SpellEffectApplied` records each.
- **bestow_curse** — touch (range 5), WIS save. Failure stores
  `ActiveEffect(kind="bestow_curse", concentration=True, choice=token,
  save_dc=dc)` with `CHOICE_KINDS["bestow_curse"]` modifiers: ability tokens give
  disadvantage on checks and saves with that ability; `attack_disadvantage`
  gives disadvantage on attack rolls against the caster (source-scoped helper);
  `forced_dodge` rolls a fresh WIS save at the start of each target turn and on
  failure spends the Dodge action (sets `combat.dodging` and
  `economy.use(ActionType.DODGE)`, movement remains); `extra_damage` adds a
  separate seeded 1d8 necrotic damage instance after the caster deals attack or
  spell damage to the target (`after_attack_or_spell_damage`). Higher-slot
  duration/concentration changes are not modelled.

### 2.6 Forced behavior and coordination with row 38

Row 39 does not overload `Combat.compulsions`. It adds
`Combat.forced_behaviors` plus `domain.rules.actions.forced.
validate_forced_behavior(game, combat, proposal) -> ValidationResult | None`,
called from `protocol.validate_turn` immediately after row 38's
`validate_compulsion`. It reuses row 38's `Combat.forced_pass`,
`mental.compliant_square`, `Character.drop_weapon`, the turn-start hook point
and the application `CompulsionBrief` projection. If a row-38 compulsion is
active for the actor (`mental.active_compulsion(combat, actor_id)` is not
None), row-39 turn-start behavior hooks are skipped for that turn; row-38
commands keep priority.

- `confusion_*`: at turn start roll d10 with seeded `dice.roll(1, 10)`; 1 rolls
  d4 for direction (`1=n,2=e,3=s,4=w`) and sets `confusion_move` (action spent
  via `economy.use(ActionType.ATTACK)`); 2-6 sets `confusion_idle` and
  `forced_pass` with movement 0/action spent; 7-8 picks a seeded random living
  creature within 5 ft (`dice.roll(1, 100)` modulo roster order) and sets
  `confusion_attack` (movement 0; if none, `forced_pass`); 9-10 none. Gate:
  `confusion_move` rejects non-`MoveProposal` and moves whose destination delta
  is not the rolled cardinal direction (`action_unavailable`); `confusion_idle`
  rejects every action; `confusion_attack` admits only one `AttackProposal`
  against the stored target (`invalid_target` otherwise); movement gates use
  `action_unavailable`.
- `must_dash_away` (fear, eyebite Panicked, symbol Fear): at turn start, if
  `compliant_square(game, combat, actor_id, source_id, toward=False)` (or a
  farther square from `source_square`) exists, spend the Dash action
  (`economy.use(ActionType.DASH)`) and add the dash movement from
  `effective_speed_ft`; store the behavior. Gate: only `MoveProposal` whose
  destination is strictly farther from the source square (`action_unavailable`
  otherwise). If no farther square exists, no behavior is stored and the turn
  proceeds normally.
- Dance uses `speed_zero`; collecting itself is the `repeat_save` action.
- Bestow Curse's forced Dodge is applied directly at turn start (fresh WIS save;
  failure sets `combat.dodging`, spends `ActionType.DODGE`, records
  `ForcedBehaviorApplied(behavior="dodge")`); movement remains available.
- Every behavior is cleared at the actor's turn end (`advance_turn` ending-actor
  cleanup) and when the granting effect is removed (`on_effect_removed`).

### 2.7 Repeat saves, damage hooks and cleanup

- `_roll_effect_saves`: effects with `action_repeat_save=True` are skipped
  (their save is an action). For row-39 kinds, success calls
  `impairment.on_repeat_save_success(game, combat, collector, effect)`: remove
  the exact effect, strip its granted conditions and forced behavior; if
  `effect.concentration` and the caster still concentrates on that spell and no
  same-spell effect from that caster remains, `break_concentration(caster,
  collector, "target_saved", combat, game)`.
- Damage hooks: after row 38's `apply_damage_mental_hooks` runs for positive
  damage, `impairment.apply_damage_hooks(game, combat, collector, target_id,
  applied, source_id, dice)` rolls hideous_laughter's damage-triggered WIS save
  with ADVANTAGE (fresh d20 with `RollMode.ADVANTAGE` against `effect.save_dc`;
  `RecoverySaveRequested/Resolved`, `condition_type="hideous_laughter"`;
  success removes the effect and conditions). Sleep/Asleep/symbol Sleep wake
  through row 38's `damage_end="any"` hook, whose `remove_effect_conditions`
  call strips granted conditions and calls
  `impairment.on_effect_removed(combat, effect)` to drop forced behaviors and
  any `StagedCondition` owned by that spell/target.
- `remove_effect_conditions` (row 38) is extended to union
  `mental.GRANTED_CONDITIONS` and `IMPAIRMENT_GRANTED_CONDITIONS` and to call
  `impairment.on_effect_removed(combat, effect)` when `combat` is supplied.
  `ConditionRemoved.reason` gains `"shaken"` (row 38 already has `"damaged"`).
- Duration expiry of non-concentration impairment effects uses the existing
  `tick_duration_effects` + `remove_effect_conditions` path (symbol effects,
  discord); turn-anchored effects use §2.3.

### 2.8 Grease hazard and difficult terrain

`ground_hazard` requires `aoe="cube(10)"`, range 60, `duration_rounds=10`,
non-concentration; placement uses `template_squares(board, origin, "cube(10)",
anchor, None)` centered on the chosen point (existing AoE geometry). The hazard
is stored at `combat.hazard_zones[(caster_id, "grease")]` (recast replaces).
`impairment.hazard_at(combat, square) -> tuple[HazardZone, ...]` and
`impairment.is_difficult_terrain_at(combat, square) -> bool` are pure lookups;
`vision.movement_cost_ft`/`is_difficult_terrain_at` (row 37) is extended to OR
the hazard lookup so `MoveResolver` charges doubled cost unless
`ignores_difficult_terrain`. Engine hooks: cast-time initial saves via the
resolver; after a valid `MOVE`, `impairment.after_move(...)` triggers an entry
save when the destination square is in a hazard and `actor_id` is not yet in
`combat.hazard_entered` this turn; `apply_end_of_turn` triggers the save when
the ending actor stands in the hazard; `advance_turn` at the caster's turn end
ticks hazards (decrement `rounds_remaining`, skip `created_round`, remove at 0
with `HazardRemoved`). Saves are fresh ability checks recording
`SpellSaveResolved(ability="dex", spell_id="grease"...)`; failures apply PRONE
through `apply_condition(source_id=caster)`.

### 2.9 Symbol glyph

`glyph` rows: `range_ft=5` (touch), `aoe=""`, non-concentration,
`duration_rounds=0`, choices = `SYMBOL_EFFECTS`, casting time action (deviation
from 1 minute). Validation requires a battle map and an `origin` square within
5 ft of the caster (`origin=None` defaults to the caster's square). The resolver
stores `Combat.glyphs[(caster_id, "symbol")] = Glyph(...)` and records
`GlyphPlaced`; a recast replaces. Normal level-7 slot spend.

Trigger (deterministic minimal, documented deviation): the first non-caster
creature that starts its turn on the glyph square or moves onto it triggers the
glyph. Engine calls `impairment.check_glyph_at_turn_start(...)` after seating
and `impairment.after_move(...)` after a valid move. Trigger removes the glyph,
records `GlyphTriggered`, then resolves a one-shot 60-ft-radius sphere
(`template_squares(board, origin, "sphere(60)", origin, None)`) against every
living non-caster creature in the squares in roster order, using fresh ability
checks and recording `SpellSaveResolved(spell_id="symbol", ability=<short>...)`
+ `SpellEffectApplied(kind=SYMBOL_EFFECT_KINDS[choice])`:
- `death`: CON save; fail 10d10 necrotic, success half; damage via
  `apply_damage_and_drop(..., damage_type="necrotic", source_id=caster)`.
- `discord`: WIS save; fail `ActiveEffect(kind="symbol_discord",
  rounds_remaining=10)` with `discord` modifiers (attack disadvantage, all check
  disadvantage); no condition.
- `fear`: WIS save; fail FRIGHTENED + `ActiveEffect(kind="symbol_fear",
  rounds_remaining=10)` + `must_dash_away` with `source_square=glyph.origin`.
- `pain`: CON save; fail `ActiveEffect(kind="symbol_pain",
  rounds_remaining=10)` granting INCAPACITATED.
- `sleep`: WIS save; fail `ActiveEffect(kind="symbol_sleep",
  rounds_remaining=100, damage_end="any")` granting UNCONSCIOUS; wakes on
  damage or `shake_awake`.
- `stunning`: WIS save; fail `ActiveEffect(kind="symbol_stunning",
  rounds_remaining=10)` granting STUNNED.
All active symbol effects are non-concentration and expire through the normal
effect tick (stripping conditions and forced behavior).

### 2.10 Power words and eyebite retarget

- `power_word` validation: no save ability/success, no condition/choices, empty
  `aoe`; `hp_threshold >= 1`; `power_word_kill` carries 12d12 psychic
  (`scaling="none"`), `power_word_stun` carries no dice/type. Thresholds read
  the target's current `hp` before any effect or damage. Power Word Stun's
  Stunned condition has no duration cap but carries `save_ability=CON,
  save_dc=dc` so the existing end-of-turn recovery save ends it. Power Word
  Kill's failed threshold uses `confirm_death` (no damage event); the
  over-threshold branch is a normal seeded 12d12 psychic damage application.
- `eyebite`: `SpellCastProposal.retarget=True` is valid only for
  `spell_id="eyebite"` while `actor.concentrating_on == "eyebite"`, needs the
  action (not a slot; `slot_level` is ignored), a target within 60 ft, a closed
  choice, and a target not in `combat.eyebite_resisted[actor.id]`; validation
  rejects otherwise (`invalid_action`/`invalid_target`). The resolver records
  `SpellCast(slot_level=0)`, spends the action, does not restart concentration,
  and dispatches `apply_save_impairment`. On any eyebite concentration end
  (`break_concentration` cleanup), all eyebite effects/conditions/forced
  behaviors are removed and `Combat.eyebite_resisted.pop(caster_id, None)`.
  Panicked ends on the target when it ends its turn at least 60 ft from the
  caster without line of sight to them (remove effect + FRIGHTENED + forced
  behavior); Asleep wakes on damage (`damage_end="any"`) or `shake_awake`;
  Sickened only POISONED until the spell ends.

### 2.11 Actions, application projection and events

New action types (all `ActionCategory.ACTION`, registered in the engine):
`ActionType.SHAKE_AWAKE = "shake_awake"`, `ActionType.REPEAT_SAVE =
"repeat_save"`, `ActionType.STUDY = "study"`. Resolvers live in
`src/domain/rules/actions/impairment_actions.py`:
- `ShakeAwakeResolver`: target another creature within 5 ft carrying a
  `WAKEABLE_KINDS` effect; spends the action; removes that effect and calls
  `remove_effect_conditions(..., reason="shaken")`.
- `RepeatSaveResolver`: actor has an active effect with
  `action_repeat_save=True`; spends the action; rolls a fresh save against
  `effect.save_ability`/`save_dc` (`RecoverySaveRequested/Resolved`,
  `condition_type=effect.kind`); success calls `on_repeat_save_success`.
- `StudyResolver`: actor has a `phantasmal_force` effect; spends the action;
  rolls an Intelligence (Investigation) check vs `effect.save_dc` (ability
  modifier + proficiency bonus if proficient, `AbilityCheckRequested/
  Resolved`); success removes the effect and ends concentration on that spell if
  it was the last target (`"target_saved"`).

Application: `SubmitActionCommand.retarget: bool = False` and the API
`ActionRequest.retarget: bool = False` thread `SpellCastProposal.retarget`
through `GameService._proposal_from`; new action types flow through the
existing generic-action path. `application.views.ForcedBehaviorView(kind: str,
directive: str, source_id: str | None, target_id: str | None)`;
`CharacterView.forced_behaviors: tuple[ForcedBehaviorView, ...] = ()` filled
from `Combat.forced_behaviors`; `AgentPerception.forced_behaviors:
tuple[CompulsionBrief, ...] = ()` reuses row 38's brief and is filled only from
the actor's own view. `CharacterAgent.build_user_prompt` lists active forced
behaviors; `GameService.forced_proposal(game_id, actor_id)` returns a
deterministic legal proposal for `confusion_move` (a square in the directive),
`confusion_attack` (the stored target) or `must_dash_away` (a compliant farther
square), or None; `AgentTurnService._fallback` uses it before row 38's
compulsion fallback when a forced behavior exists. `OpponentBrief` and
`OBSERVABLE_CONDITIONS` are unchanged.

New frozen events: `ForcedBehaviorApplied(character_id, spell_id, behavior:
str, roll: int = 0, directive: str = "")`, `HazardCreated(character_id,
spell_id, origin: Square, squares: tuple[Square, ...])`,
`HazardRemoved(character_id, spell_id)`, `GlyphPlaced(character_id, spell_id,
origin: Square, effect: str)`, `GlyphTriggered(character_id, spell_id, origin:
Square, effect: str)`. `SpellEffectApplied(kind=...)` uses the impairment kind
(or symbol effect kind); `ConditionRemoved.reason` adds `"shaken"`;
`ConcentrationBroken.reason` reuses `"target_saved"` and `"spell_ended"`.

## 3. Loader and data validation

`src/infrastructure/rules/loader.py` gains `_impairment_fields(row, where,
effect) -> tuple[str, int]` returning `(impairment_kind, hp_threshold)` and
validates the closed set per verb:
- `save_impairment`: `impairment_kind in IMPAIRMENT_VERBS["save_impairment"]`;
  `save_ability` in `SPELL_SAVE_ABILITIES`; `save_success == ""`;
  `condition == ""`; `duration_rounds >= 1`; `concentration` equals
  `IMPAIRMENT_CONCENTRATION[kind]`; `aoe` non-empty exactly for
  `AOE_IMPAIRMENT_KINDS` (range-0 cone rows allowed; single-target rows require
  empty aoe); `targets_count == 1`; damage dice required only for
  `phantasmal_killer` (4d10, `damage_type="psychic"`,
  `scaling="slot_level"`) and zero/empty for every other `save_impairment` row;
  `choices` non-empty and drawn from `IMPAIRMENT_CHOICES[kind]` exactly for
  `bestow_curse`/`eyebite`, empty otherwise; `repeat_save` allowed (WIS/WIS/
  WIS/INT etc. as row says) and `hp_threshold == 0`.
- `power_word`: `impairment_kind in IMPAIRMENT_VERBS["power_word"]`;
  `hp_threshold >= 1`; `save_ability/save_success/condition/aoe/choices` empty;
  `duration_rounds == 0`; `concentration == false`; `power_word_kill` requires
  12d12 `damage_type="psychic"`, `scaling="none"`; `power_word_stun` requires
  zero dice and empty `damage_type`.
- `ground_hazard`: `impairment_kind == "grease"`; `condition == "prone"`;
  `save_ability == "dex"`; `save_success == ""`; `aoe == "cube(10)"`;
  `range_ft >= 1`; `duration_rounds >= 1`; `concentration == false`; no dice/
  type/choices; `hp_threshold == 0`.
- `glyph`: `impairment_kind == "symbol"`; `aoe == ""`; `range_ft == 5`;
  `duration_rounds == 0`; `concentration == false`; `save_ability == ""`;
  `save_success == ""`; `condition == ""`; no dice/type; `hp_threshold == 0`;
  `choices` non-empty, duplicate-free and drawn from `SYMBOL_EFFECTS`.

`impairment_kind` and `hp_threshold` are rejected (must be empty/0) on every
other effect. `_conditional_aoe`/`_damage_dice`/`_damage_type`/`_save_ability`/
`_save_success`/`_condition`/`_repeat_save`/`_choices` learn these verb cases.
`SpellData.__post_init__` rejects negative `hp_threshold`; `SPELL_EFFECTS` gains
the four verbs; `IMP...` vocabularies are imported from
`domain.rules.impairment` (domain purity preserved: loader depends on domain).

## 4. Per-spell data rows

Every row is `status="active"`, `casting_time="action"`, `ritual=false`,
`scaling="none"` unless shown, `damage_die_count/size=0` and
`damage_type=""` unless shown. `classes` lists shipped classes only (row 48
completes full SRD lists).

| spell_id | lvl | classes | range_ft | aoe | conc | rounds | save | effect | impairment_kind | choices | extra |
|---|---|---|---|---|---|---|---|---|---|---|---|
| color_spray | 1 | wizard | 0 | cone(15) | false | 1 | con | save_impairment | blinded_eot | — | — |
| grease | 1 | wizard | 60 | cube(10) | false | 10 | dex | ground_hazard | grease | — | condition "prone" |
| hideous_laughter | 1 | wizard | 30 | "" | true | 10 | wis | save_impairment | hideous_laughter | — | repeat_save |
| sleep | 1 | wizard | 60 | sphere(5) | true | 10 | wis | save_impairment | sleep | — | — |
| phantasmal_force | 2 | wizard | 60 | "" | true | 10 | int | save_impairment | phantasmal_force | — | — |
| bestow_curse | 3 | cleric, wizard | 5 | "" | true | 10 | wis | save_impairment | bestow_curse | 9 curse tokens | — |
| fear | 3 | wizard | 0 | cone(30) | true | 10 | wis | save_impairment | fear | — | — |
| slow | 3 | wizard | 120 | cube(40) | true | 10 | wis | save_impairment | slowed | — | repeat_save |
| confusion | 4 | wizard | 90 | sphere(10) | true | 10 | wis | save_impairment | confused | — | repeat_save |
| phantasmal_killer | 4 | wizard | 120 | "" | true | 10 | wis | save_impairment | phantasmal_killer | — | 4d10 psychic, scaling slot_level, repeat_save |
| eyebite | 6 | wizard | 60 | "" | true | 10 | wis | save_impairment | eyebite | asleep, panicked, sickened | — |
| irresistible_dance | 6 | wizard | 30 | "" | true | 10 | wis | save_impairment | irresistible_dance | — | — |
| symbol | 7 | cleric, wizard | 5 | "" | false | 0 | — | glyph | symbol | death, discord, fear, pain, sleep, stunning | — |
| power_word_stun | 8 | wizard | 60 | "" | false | 0 | — | power_word | power_word_stun | — | hp_threshold 150 |
| power_word_kill | 9 | wizard | 60 | "" | false | 0 | — | power_word | power_word_kill | — | hp_threshold 100, 12d12 psychic |

Casting-time/range encoding deviations: `symbol`'s 1-minute cast is `action`;
`eyebite`'s SRD Range Self with a 60-ft target is encoded as `range_ft=60` for
engine targeting. `symbol` carries no row save/damage; the impairment table
owns its six branches.

## 5. Documented deviations (coverage register)

Exact register/test strings (each ships as a report line and a `DEVIATIONS`
entry in `tests/docs/test_rules_coverage.py`):

1. `"grease hazard triggers and fresh saves"` — the grease patch is a `cube(10)`
   hazard record; entry triggers at most once per turn, cast/entry/end-of-turn
   saves are fresh unmodified ability checks, and the zone ticks at the end of
   the caster's turn.
2. `"hideous laughter upcast targets"` — additional targets per slot above 1
   are not modelled (`targets_count = 1`); the cannot-stand-up clause is moot
   because the engine has no stand-up action.
3. `"sleep sleep-immunity clause"` — creatures that don't sleep or are immune to
   exhaustion are not detected; the 5-ft-radius sphere affects every non-caster
   creature in the area rather than caster-chosen creatures.
4. `"phantasmal force phantasm position"` — the phantasm has no board object;
   the target is treated as within 5 ft of it and 2d8 psychic damage ticks at
   the start of each later caster turn (the 10-ft cube limit is narrative).
5. `"fear forced routing"` — the forced Dash/away uses the `compliant_square`
   farther-square gate, not safest-route pathfinding; the out-of-LOS end-of-turn
   save is a fresh WIS check.
6. `"slow chosen targets and somatic failure"` — slow affects every non-caster
   creature in the 40-ft cube instead of up to six chosen creatures; the 25%
   somatic-component spell failure is not modelled (no component data).
7. `"confusion movement and upcast radius"` — sphere radius stays 10 ft (upcast
   +5 ft not modelled); roll 1 enforces the rolled direction but does not force
   spending the whole movement budget; roll 7-8 picks a seeded random in-reach
   target.
8. `"eyebite retarget action and routing"` — later-turn retargeting requires the
   explicit `SpellCastProposal.retarget` flag (action, no slot); Panicked's
   safest/shortest route uses the farther-square gate; the SRD Range Self is
   encoded as a 60-ft target range.
9. `"irresistible dance movement"` — dancing in place is `speed_zero`; a
   successful initial save's short dance is a one-round speed-zero effect with
   no Charmed.
10. `"symbol casting trigger and sphere"` — 1-minute cast is an action; trigger
    is fixed to the first non-caster entering or starting its turn on the glyph
    square (no custom triggers, object placement, passwords, creature-type
    filters, Perception notice or dim light); the 60-ft sphere resolves once at
    trigger (no persistent retriggering or once-per-turn targeting); one glyph
    per caster/spell; saves are fresh ability checks; Fear's 30-ft movement
    clause uses the forced dash-away gate.
11. `"bestow curse upcast duration and bonus damage"` — higher-slot duration/
    concentration changes are not modelled (always 3rd-level concentration 1
    minute); the extra-damage option applies a separate 1d8 necrotic instance
    after the triggering attack or spell damage; the forced Dodge option spends
    the Dodge action and sets dodging at turn start.

Also record the general programme non-goals where the report needs them:
material components, open-ended natural-language effects.

## 6. Coverage report and conformance

At execution time rows 32-38 are complete; expected counts from the programme
design are 140 active / 145 deferred before row 39 and 155 active / 130
deferred after (285 total) — adjust to whatever the regenerated report shows.
All 15 row-39 spells currently sit in the
`condition or forced behavior is not in implemented vocabulary` bucket; after
activation that bucket shrinks by 15 to 0 (or whatever the regenerated bucket
counts show). Conditions remain 15 of 15. The action list gains `shake_awake`,
`repeat_save` and `study` (update the action count in the report). Add the 11
deviation lines above. Extend `tests/conformance/test_spell_conformance.py`
with one seeded case per new contract: color spray caster-relative expiry,
grease difficult terrain/save, hideous laughter damage save advantage, sleep
staged save/wake, phantasmal force periodic damage, fear forced dash, slow
modifiers/economy, confusion behavior table, phantasmal killer scaling/repeat,
eyebite retarget/resisted, irresistible dance collect, bestow curse choices,
symbol glyph effects, power-word thresholds, and the new loader rejections.
The coverage freshness gate (`tests/docs/test_rules_coverage.py`) must pass
byte-for-byte.

## 7. Verification against SRD 5.2

Task implementation starts by checking each of the 15 rows against the
CC-BY-4.0 SRD 5.2 text (spell level, class list, range, area, concentration,
duration, save, choices). Verified points recorded from SRD 5.2.1:
`phantasmal_force` is an Intelligence save with 2d8 psychic on each of the
caster's turns (no WIS save or speed halving); `bestow_curse` is a Wisdom save
with four options (one chooses an ability); `power_word_stun` threshold is 150
HP, else Speed 0 until the start of your next turn; `power_word_kill` threshold
is 100 HP, else 12d12 psychic; `hideous_laughter`'s upcast adds one target per
slot above 1 (not modeled, deviation 2); `color_spray` has no upcast line;
`sleep` is a 5-ft-radius sphere; `symbol` has six rune choices. If wording
differs during verification, update the data row
and the deviation line together; never silently ship an unverified clause.

## 8. Task split (plan)

1. Impairment vocabulary, state, modifiers, events and loader validation.
2. `save_impairment` resolver and condition/forced spells: color_spray,
   hideous_laughter, sleep, fear, slow, confusion.
3. Remaining `save_impairment` spells: phantasmal_force, phantasmal_killer,
   irresistible_dance, bestow_curse.
4. Eyebite and power words: eyebite retarget, power_word_stun, power_word_kill.
5. Grease hazard and symbol glyph.
6. Actions, application projection and forced-behavior agent pipeline.
7. Coverage report, deviations register and conformance.

