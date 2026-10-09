# R8 Progression — design

Date: 2026-10-09
Programme: Rules Core (R1-R10), item R8
Status: written autonomously per standing directive (no interactive review)
Authorities: `docs/Agentic Conclave-Implementation Plan.md` (Part II, R8),
CLAUDE.md, R2 ruleset data (classes.toml hit dice), R5 (rests deferral),
R6 (proficiency).

## 1. Scope

XP thresholds, level-up, hit dice, ASI, and class features for Fighter,
Rogue, Wizard, Cleric — a character levels 1 to 20 deterministically.

**In scope:**

- XP thresholds (SRD 5.2 table) in `progression.py`.
- XP awards: defeating an enemy grants XP to the opposing side's LIVING
  members, split evenly (remainder to the earlier roster order). Amount =
  the enemy's `xp` value, which joins the statblock data (statblocks.toml
  gains `xp = ...` per statblock; a default for statblocks without one).
- Level-up: `Character.level_up()` — level +1 (max 20), hp gain = the
  class's hit-die AVERAGE (SRD average: die/2 + 1) + con modifier
  (minimum 1 per level), hit-dice pool gains one die of the class's size.
  Deterministic — no roll at level-up (documented; the roll variant is a
  later option).
- ASI: at levels 4, 8, 12, 16, 19 the character gains 2 ability points
  (decision: applied as two +1s to named abilities at level-up time via a
  parameter; "feat" choice deferred — the +2/2×+1 choice is data, not a
  feature). Ability scores cap at 20 (SRD).
- Class features (minimal, deterministic):
  - Fighter: Extra Attack at level 5 (one extra attack per Attack action —
    the attack resolver makes TWO attack rolls when the attacker is a
    level-5+ fighter; each consumes dice; a drop/crit resolves per roll).
  - Rogue: Sneak Attack at level 1 (once per turn, when the attack is made
    with advantage OR an ally is within 5 ft of the target — decision: R6's
    helped mapping is not the trigger; use advantage-only for determinism,
    documented): +1d6 per odd level (1d6 at 1, scaling per SRD table).
  - Wizard/Cleric: no combat features until R9 (spellcasting); their
    progression is hp/ASI/proficiency only.
- Hit dice + SHORT REST (R5's deferral lands here): a short rest spends hit
  dice — decision: the character spends up to their level in hit dice,
  rolling each (deterministic with the seeded roller) and adding con mod
  per die; `GameService.short_rest(game_id, dice_spent: int)` — out of
  combat only. Long rest (R5) also refills half the character's hit dice
  (SRD: regain half their total hit dice, minimum 1) — R5's long_rest
  extends.
- Level-up is a service path: `GameService.level_up(game_id, character_id,
  ability_bumps: Mapping[str, int] | None)` — validates thresholds
  (character's xp >= next level's threshold), applies, records
  `LevelGained`/`XPGained` events.

**Out of scope:**

- Feats, multiclassing, subclasses.
- Spell slots/prepared spells (R9).
- Rogue's Cunning Action etc. beyond the two features above.

Exit criterion (impl plan): a character levels 1 to 20 deterministically.

## 2. Model

`progression.py` gains:

```python
XP_THRESHOLDS: tuple[int, ...]   # SRD 5.2: xp needed to REACH level index+1
                                 # (0, 300, 900, 2700, 6500, 14000, 23000,
                                 # 34000, 48000, 64000, 85000, 100000,
                                 # 120000, 140000, 165000, 195000, 225000,
                                 # 265000, 305000, 355000)
ASI_LEVELS = frozenset({4, 8, 12, 16, 19})
def level_from_xp(xp: int) -> int
def average_hit_die(size: int) -> int   # size // 2 + 1
```

`Character` gains: `xp: int = 0`, `hit_dice_total: int = 0`,
`hit_dice_spent: int = 0` (spent since last long rest), and domain methods
`level_up(hit_die_average_hp: int, ...)`, `gain_xp(amount)`,
`spend_hit_dice(n)`, `available_hit_dice()`, `restore_hit_dice(n)`. The
class's hit-die size comes from the ruleset data (`Ruleset.class_data` or
the existing classes.toml loader — check how classes load; if no loader
exists, add `CLASSES: dict[CharacterClass, int]` (die size) to
progression.py mirroring classes.toml, and have the ruleset loader read
classes.toml where it already reads weapons/statblocks).

## 3. Resolution changes

- XP award on defeat: in the engine's death path (`confirm_death`), the
  killer's side's living members gain the dead character's xp (statblock
  lookup via the game's statblock registry — the engine has access to
  statblocks through the game/ruleset; if the engine cannot reach the
  statblock, the xp value is carried ON the Character at creation from the
  statblock — decision: `Character.xp` is the character's OWN accumulated
  xp; the DEFEAT award needs the defeated character's xp VALUE — add
  `Character.xp_value: int = 0` set at creation from the statblock (enemies)
  or 0 (players); the award is `xp_value`).
  Events: `XPAwarded(character_id, amount, source_id)` per recipient,
  `LevelGained(character_id, level, hp_gained)` on threshold crossing
  (auto-level-up on award — decision: YES, deterministic auto-level on
  threshold crossing with the class's average hp; ASI bumps are NOT auto —
  they queue as `pending_asi: int` and the service applies them later).
- Fighter Extra Attack: in `AttackResolver.resolve`, after the first
  attack's damage resolution, if the actor is a fighter of level >= 5 and
  the target still stands → a SECOND attack roll + damage (same code path,
  second roll; the second attack does not trigger another extra attack).
  Events: the second `AttackResolved`/`DamageApplied` pair — indistinguishable
  from two attacks in the stream (acceptable; the plan pins the count).
- Rogue Sneak Attack: in `AttackResolver.resolve`, on a HIT by a rogue:
  extra damage dice = ceil(level/2) d6, added to the damage (rolled with the
  same dice roller), when the roll had ADVANTAGE (mode is DISADVANTAGE-proof:
  mode == ADVANTAGE at roll time). Event: `SneakAttackApplied(character_id,
  dice, amount)`.

## 4. Short rest, long rest extension

- `GameService.short_rest(game_id, hit_dice_spent: int) -> TurnReport`:
  no active combat (`InvalidActionError`); each living party member spends
  up to `hit_dice_spent` hit dice? Decision: the SERVICE rolls for the
  whole party? No — a short rest is per-character; MVP: the rest applies to
  the whole living party, EACH member spends the same number of hit dice
  (min(hit_dice_spent, available)), rolls their class die + con mod per
  die, heals the sum (clamped). Deterministic via the game's seeded roller.
  Events: `HitDiceSpent(character_id, dice, healing)` per member +
  `ShortRestCompleted(character_ids)`.
- Long rest (R5) extends: after full-hp restore, each member restores hit
  dice to half their total (min 1): `restore_hit_dice`.

## 5. Events

```text
XPAwarded(character_id, amount, source_id)
LevelGained(character_id, level, hp_gained)
SneakAttackApplied(character_id, dice, amount)
HitDiceSpent(character_id, dice, healing)
ShortRestCompleted(character_ids: tuple)
```

(`CharacterDefeated`/`CombatEnded` unchanged; XP flows from the death path.)

## 6. CLI

No new verbs (level-up/short-rest are service paths; the scene/agent layer
calls them later). `/status`-adjacent rendering: the character view gains
`xp`, `level` (already), `hit_dice_available` — small additive view fields.

## 7. Errors

Reused codes: `invalid_action` (level-up without enough xp, level 20 cap,
short rest with more dice than available → clamp? Decision: reject
`invalid_action` when hit_dice_spent > available for any member — explicit),
`invalid_target` (unknown character), `InvalidActionError` (rest during
combat). Ability bumps: unknown ability name → `InvalidActionError`; a bump
pushing a score past 20 → `ValidationError` at the domain.

## 8. Testing

TDD; seeded.

- Thresholds: level_from_xp pinned at boundaries (0, 300, 900...); a
  character auto-levels at 300 (level 2) etc.
- Level-up: hp gain = average + con mod (min 1); cap at 20; ASI queue at
  4/8/12/16/19; ability bumps capped at 20.
- XP award: defeat grants to living opposing members split evenly
  (remainder to earlier roster); dead recipients excluded.
- Fighter extra attack: level-5 fighter makes TWO attack rolls (seeded, count
  the attack_resolved events); level-4 fighter makes one.
- Rogue sneak attack: advantage hit adds the d6s (seeded); no advantage →
  none; dice scale with level.
- Short rest: dice spending arithmetic; healing deterministic; reject paths;
  long rest restores hit dice.
- Persistence: xp/hit-dice/xp_value round-trip; legacy defaults.
- A 1→20 deterministic march test: award XP through the thresholds, assert
  level 20, hp/proficiency at each step.

## 9. Failure modes

- Level-up past 20 → `invalid_action`.
- Gain_xp negative → `ValidationError` (domain).
- A defeated enemy with xp_value 0 → XPAwarded(amount=0)? Decision: no event
  when amount is 0 (no state change).
- Short rest during combat → `InvalidActionError`.
- Extra attack when the first attack DROPS the target → no second attack
  (target down; the second attack targets a dying character — decision: the
  extra attack still happens if the target is attackable (not dead); SRD
  allows attacking a dying target; keep it, pinned).
