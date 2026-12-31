# Effect Modifier Layer — design

Date: 2026-12-31
Programme: Part V - Full SRD 5.2 Completeness, row 33.
Authorities: `CLAUDE.md`, SRD 5.2 (CC-BY-4.0), `docs/rules-coverage.md`, the R9
spell design, the condition and reaction-economy designs.

## 1. Scope

Replace the single-slot numeric buff store (`Combat.buffs` / `ActiveBuff`)
with a general active-effect layer: multiple concurrent effects per character,
each carrying a closed `EffectModifiers` row and a closed `kind`, consulted at
the existing rule sites. Activate the 27 buff/debuff spells that need it:

`mage_armor`, `blur`, `mirror_image`, `invisibility`, `greater_invisibility`,
`fire_shield`, `mind_blank`, `foresight`, `death_ward`,
`freedom_of_movement`, `protection_from_evil_and_good`,
`protection_from_poison`, `protection_from_energy`, `stoneskin`,
`warding_bond`, `beacon_of_hope`, `bane`, `ray_of_enfeeblement`,
`enhance_ability`, `magic_weapon`, `jump`, `enlarge_reduce`,
`dragons_breath`, `guidance`, `resistance`, `true_strike`, `sanctuary`.

Out of scope: `shield`/reactions (row 35), condition-vocabulary growth other
than what these rows need, sense/light mechanics (row 37), persistent
zones/templates (rows 42-44).

## 2. Data model

`src/domain/rules/effects.py` (new, domain-pure):

```python
@dataclass(frozen=True)
class EffectModifiers:
    ac_bonus: int = 0
    ac_base: int = 0                       # 0 = none; else base AC = ac_base + DEX mod
    attacks_against_disadvantage: bool = False
    attack_roll_advantage: bool = False
    attack_roll_disadvantage: bool = False
    attack_bonus: int = 0                  # flat attack roll bonus (magic weapon)
    damage_bonus: int = 0                  # flat weapon/spell-attack damage bonus
    damage_dice_bonus: tuple[int, int] = (0, 0)  # signed count, size
    check_advantage: bool = False          # all ability checks
    check_advantage_abilities: frozenset[AbilityType] = frozenset()
    check_disadvantage_abilities: frozenset[AbilityType] = frozenset()
    save_advantage: bool = False
    save_advantage_abilities: frozenset[AbilityType] = frozenset()
    save_disadvantage_abilities: frozenset[AbilityType] = frozenset()
    save_penalty_die: tuple[int, int] = (0, 0)        # bane: (1, 4)
    attack_roll_penalty_die: tuple[int, int] = (0, 0)  # bane: (1, 4)
    check_bonus_die: tuple[int, int] = (0, 0)   # guidance: (1, 4), consumed once
    save_bonus_die: tuple[int, int] = (0, 0)    # resistance: (1, 4), consumed once
    damage_resistances: frozenset[str] = frozenset()
    damage_immunities: frozenset[str] = frozenset()
    condition_immunities: frozenset[ConditionType] = frozenset()
    strength_attack_disadvantage: bool = False  # ray_of_enfeeblement
    death_save_advantage: bool = False          # beacon_of_hope
    healing_maximized: bool = False             # beacon_of_hope
    save_advantage_vs_damage_types: frozenset[str] = frozenset()
    save_advantage_vs_conditions: frozenset[str] = frozenset()
    ignores_difficult_terrain: bool = False
```

`ActiveEffect` (in `src/domain/combat/state.py`):

```python
@dataclass
class ActiveEffect:
    spell_id: str
    caster_id: CharacterId
    target_id: CharacterId
    kind: str
    modifiers: EffectModifiers = field(default_factory=EffectModifiers)
    value: int = 0                # kind-specific scalar (duplicates, motes)
    choice: str = ""              # closed per-spell choice (cold/fire, enlarge/reduce, ability)
    rounds_remaining: int | None = None
    save_ability: AbilityType | None = None   # end-of-turn repeat save
    save_dc: int = 0
    concentration: bool = False
```

`Combat.effects: dict[CharacterId, list[ActiveEffect]]` — keyed by target.
Stacking rule: a new effect with the same `(target_id, spell_id)` replaces the
old one (SRD: magical effects of the same spell don't stack); effects of
different spells coexist. `Combat.buffs` / `ActiveBuff` and the old
`spell_buff_bonus`/`spell_buff_speed_double` lookups are retired; the four
existing buff spells (`longstrider`, `expeditious_retreat`, `shield_of_faith`,
`haste`) are expressed as `kind`s with their existing modifiers (speed bonus
stored in `value`, `haste` kind recognised at the movement/AC consult).
Existing tests referencing `Combat.buffs` / `ActiveBuff` are updated as named
test updates in the task; their behavioural pins stay.

Pure helpers in `effects.py`:
- `combine_modifiers(rows) -> EffectModifiers` — sums ints/tuples, ORs booleans,
  unions frozensets.
- `active_effects(combat, character_id) -> list[ActiveEffect]`.
- `modifiers_for(combat, character_id) -> EffectModifiers` — combined modifiers
  of all active effects on that character.
- `EFFECT_KINDS: dict[str, EffectModifiers]` — the closed kind table; the
  loader validates `buff_kind` against `EFFECT_KINDS`.
- `remove_effect(combat, character_id, kind) -> ActiveEffect | None` and
  `remove_effects_of_caster(combat, caster_id, spell_id)` for concentration
  breaks.

## 3. Consultation sites (single lookup each)

- **AC** (`domain/rules/defense.py::effective_ac`): takes `modifiers:
  EffectModifiers | None = None`; `ac_base` overrides the unarmored authored
  AC to `ac_base + dex_mod` (armor equipped still wins over `ac_base`); plus
  `ac_bonus`. Shield slot bonus stays additive.
- **Attack roll** (`actions/attack.py`): attacker side folds
  `attack_roll_advantage/disadvantage` into `_attacker_mode`, adds
  `attack_bonus`, subtracts a rolled `attack_roll_penalty_die` (one seeded
  roll per attack evaluation); target side folds `attacks_against_disadvantage`
  into `_target_mode`; `strength_attack_disadvantage` applies when the
  weapon's ability is STRENGTH. Damage adds `damage_bonus` and rolls
  `damage_dice_bonus` (abs(count) dice, signed) into weapon damage.
- **Spell attack rolls** (`spell_cast.py`): same attacker bonus/die/mode
  terms; the target's `attacks_against_disadvantage`; damage adds
  `damage_bonus` and `damage_dice_bonus` to `spell_attack_damage` attacks.
- **Saving throws**: `_target_save` and the other saving-throw call sites in
  `src/domain` consult `modifiers_for` for `save_advantage`,
  `save_advantage_abilities`, `save_disadvantage_abilities`, subtract the
  rolled `save_penalty_die`, and consume `save_bonus_die` (adds the rolled d4
  and removes the effect, once). `save_advantage_vs_damage_types` /
  `save_advantage_vs_conditions` apply when the call site passes the matching
  damage type or condition.
- **Ability checks**: the check call sites (`ability_check` action, hide,
  search) consult `check_advantage`/`check_advantage_abilities`/
  `check_disadvantage_abilities`, add and consume `check_bonus_die`, and use
  the checked ability. Contest sites without an ability context keep existing
  behaviour (documented deviation).
- **Damage application** (`combat/damage.py`): resistances/immunities union
  condition effects with `modifiers_for(target)`; `death_ward` on the target
  intercepts a drop to 0 HP from damage: HP ends at 1, the effect is removed,
  and `SpellEffectApplied(kind="death_ward_triggered")` is recorded;
  `warding_bond` transfer and `fire_shield` retaliation are handled at the
  damage/attack sites with caster/target range checks.
- **Healing** (`spell_cast.py` healing call sites): when the target carries
  `healing_maximized`, dice-only healing takes `count * size` instead of
  rolling (beacon_of_hope).
- **Death saves** (`engine.py::_roll_death_save`): `death_save_advantage`
  rolls with `RollMode.ADVANTAGE`.
- **Movement** (`generic.py`, `move.py`): speed bonus/doubling reads the new
  store; the `jump` effect lets the actor spend 10 ft of movement for one move
  of up to 30 ft per turn (once per turn, reset with turn-scoped state).
- **Concentration / durations** (`concentration.py`, `engine.py`): breaking
  concentration removes every effect of that caster with the matching spell id
  (and any condition grants tied to it, §4 invisibility); non-concentration
  effects tick `rounds_remaining` at the end of the target's turn and expire
  at zero; effects with `save_ability`/`save_dc` roll a fresh end-of-turn save
  (`RecoverySaveRequested`/`RecoverySaveResolved`) and are removed on success.

## 4. Choice and new effect verbs

- `SpellCastProposal.choice: str = ""` (additive; threaded through
  `SubmitActionCommand.choice`, `GameService`, the API request DTO where
  spells are accepted, and `_dispatch_effect`).
- `SpellData.choices: tuple[str, ...] = ()` — closed per-spell choice values;
  loader requires a non-empty choice for rows with choices and rejects values
  outside the tuple. The chosen value is stored on the `ActiveEffect.choice`
  (and, where the modifier differs, in `modifiers`).
- New `SPELL_EFFECTS` verb `"save_buff"`: like `save_condition` but applies an
  `ActiveEffect(kind=buff_kind)` to each target that fails the save; supports
  `targets_count` (bane: 3) and an optional end-of-turn repeat save
  (`save_dc` stored). Used by bane and ray_of_enfeeblement.
- New `SPELL_EFFECTS` verb `"weapon_attack"` (`true_strike`): make one attack
  with the equipped weapon using the spellcasting ability for attack and
  damage rolls; cantrip scaling adds extra radiant damage dice; damage type is
  `"radiant"` (SRD choice simplified to radiant; deviation note).
- New `ActionType.BREATH_WEAPON = "breath_weapon"` + `BreathWeaponProposal`
  (`base.py`) and `BreathWeaponResolver` (new module `actions/breath.py`):
  validates the actor has a `dragons_breath` effect, spends the action, and
  resolves a 15-ft cone (`cone` template) of `value` d6 fire against Dex saves
  half damage; the effect records the cast's scaling dice in `value`.
  `ACTION_CATEGORY` maps it to `ACTION`; the engine registers the resolver.
- `SpellData` gains no new kind field beyond `buff_kind`/`buff_value`; the
  loader maps `buff_kind` → `EFFECT_KINDS` and, for choice-bearing kinds,
  requires `choice` in `SpellData.choices` and selects the modifier variant
  through `CHOICE_KINDS` in `effects.py`.

## 5. Per-spell contracts (engine behavior shipped; deviation noted)

| Spell | Effect verb | Kind / behaviour |
|---|---|---|
| mage_armor | buff | `mage_armor`: `ac_base=13` (no armor worn → AC 13+DEX; armor wins); 8 h |
| blur | buff | `blur`: `attacks_against_disadvantage`; concentration 1 min |
| mirror_image | buff | `mirror_image`: `value=3` duplicates; on a hit against the target, roll d6 per remaining duplicate; on 3+ one duplicate is destroyed and the attack misses; end at 0 duplicates; 1 min |
| invisibility | buff | `invisibility`: applies `INVISIBLE` condition to the target; ends when that target makes an attack roll, casts a spell, or concentration breaks; concentration 1 h |
| greater_invisibility | buff | `greater_invisibility`: applies `INVISIBLE` condition; does not end on the target attacking/casting; ends on concentration break; concentration 1 min |
| fire_shield | buff | choice `cold`/`fire`; `fire_shield`: resistance to the chosen type (stored `choice`); on a melee hit within 5 ft against the target, the attacker takes 2d8 of the other type (seeded); 10 min |
| mind_blank | buff | `mind_blank`: `damage_immunities={psychic}`, `condition_immunities={charmed}`; 24 h |
| foresight | buff | `foresight`: attack roll advantage, `check_advantage`, `save_advantage`, `attacks_against_disadvantage`; 8 h |
| death_ward | buff | `death_ward`: intercepts a drop to 0 HP → HP 1, effect removed, event; 8 h |
| freedom_of_movement | buff | `freedom_of_movement`: `condition_immunities={paralyzed, restrained}`, `ignores_difficult_terrain`; auto-escape of magical/nonmagical grapple not modeled (existing Escape action stays); 1 h |
| protection_from_evil_and_good | buff | `protection_from_evil`: against creatures whose `creature_type` is in the SRD list (aberration, celestial, elemental, fey, fiend, undead): they have disadvantage on attacks against the target and cannot charm/frighten it; add additive `Character.creature_type` (default `"humanoid"`, statblocks.toml rows set `"humanoid"`); concentration 10 min |
| protection_from_poison | buff | `protection_from_poison`: `save_advantage_vs_conditions={poisoned}`, `save_advantage_vs_damage_types={poison}`, `damage_resistances={poison}`; 1 h |
| protection_from_energy | buff | choice `acid`/`cold`/`fire`/`lightning`/`thunder`; `damage_resistances={choice}`; concentration 1 h |
| stoneskin | buff | `stoneskin`: `damage_resistances={bludgeoning, piercing, slashing}`; concentration 1 h |
| warding_bond | buff | `warding_bond`: target +1 AC and +1 saves (`ac_bonus=1`, save bonus), damage resistance to all types while within 60 ft of caster; when target takes damage within 60 ft, caster takes the same amount (untyped); ends if caster drops to 0 HP or distance > 60 ft at damage time; 1 h |
| beacon_of_hope | buff | `beacon_of_hope`: allies within 30 ft of caster: `save_advantage_abilities={WIS}`, `death_save_advantage`, `healing_maximized`; concentration 1 min (range checked at consult time) |
| bane | save_buff | `targets_count=3`; CHA save; on failure `bane`: subtract 1d4 from attack rolls and saving throws; concentration 1 min |
| ray_of_enfeeblement | save_buff | CON save; on failure `ray_of_enfeeblement`: `strength_attack_disadvantage`; end-of-turn CON repeat save; concentration 1 min |
| enhance_ability | buff | choice ability (`str`..`cha`); `check_advantage_abilities={choice}`; concentration 1 h |
| magic_weapon | buff | `magic_weapon`: `attack_bonus=+bonus`, `damage_bonus=+bonus` on the target's equipped weapon attacks; bonus +1 (+2/+3 at higher slots per SRD 5.2); 1 h |
| jump | buff | `jump`: spend 10 ft of movement for one move of up to 30 ft, once per turn; 1 min |
| enlarge_reduce | buff | choice `enlarge`/`reduce`; enlarge: STR check/save advantage, +1d4 weapon/spell-attack damage; reduce: STR check/save disadvantage, -1d4 damage; size categories not modeled; concentration 1 min |
| dragons_breath | buff | `dragons_breath`: granted `BREATH_WEAPON` action (15-ft cone, Dex save half, 2d6 fire +1d6 per slot above 2nd stored in `value`); concentration 1 min |
| guidance | buff | `guidance`: `check_bonus_die=(1,4)` consumed on the target's next ability check; concentration 1 min |
| resistance | buff | `resistance`: `save_bonus_die=(1,4)` consumed on the target's next saving throw; concentration 1 min |
| true_strike | weapon_attack | one weapon attack using the casting ability; radiant damage, +1d6/2d6/3d6 radiant at cantrip tiers 5/11/17 |
| sanctuary | buff | `sanctuary`: an attacker targeting the warded creature with an attack roll must first succeed a WIS save vs the caster's spell DC or the attack is lost (attacks only; area effects unaffected); 1 min |

## 6. Data and loading

Every activated spell gets its full SRD 5.2 row (`level`, `classes`, `casting_time`,
`range_ft`, `aoe`, `concentration`, `ritual`, `effect`, `buff_kind`, `choice`s,
`duration_rounds`, `status="active"`); durations in rounds (10 min = 100, 1 h = 600,
8 h = 4800, 24 h = 14400). Loader: `buff` on a new kind requires
`duration_rounds > 0`; `save_buff` requires `buff_kind`, `save_ability`,
`targets_count >= 1`; `weapon_attack` requires no damage dice fields beyond
scaling; `choices` must be non-empty exactly for choice-bearing kinds/spells.
Spells with `subclass`-only availability stay in their class list per SRD.
The coverage report regenerates: 27 spells move from deferred to active across
the affected buckets; deviations registered per §5.

## 7. Task split (plan)

1. Effects core: `effects.py`, `ActiveEffect`, `Combat.effects`, retire
   `ActiveBuff`/`buffs`, migrate longstrider/expeditious_retreat/
   shield_of_faith/haste, consult sites (AC, movement, attack modes/bonus,
   damage resistance, saves basic, concentration/duration cleanup), tests.
2. Choice plumbing + defensive buff spells: `choice` on proposals/commands,
   `choices` in SpellData/loader; mage_armor, blur, foresight, mind_blank,
   protection_from_poison, protection_from_energy, stoneskin, enhance_ability,
   freedom_of_movement, invisibility, greater_invisibility (and
   `creature_type` + protection_from_evil_and_good).
3. Roll modifiers: guidance, resistance, bane, ray_of_enfeeblement,
   enlarge_reduce, magic_weapon, warding_bond, beacon_of_hope.
4. Attack/damage reactions: fire_shield, death_ward, mirror_image, sanctuary.
5. Granted actions/movement: jump, true_strike, dragons_breath
   (`BREATH_WEAPON` action/resolver).
6. Coverage report, register, conformance.


