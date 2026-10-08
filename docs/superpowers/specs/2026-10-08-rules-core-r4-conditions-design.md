# R4 Conditions — design

Date: 2026-10-08
Programme: Rules Core (R1-R10), item R4
Status: written autonomously per standing directive (no interactive review)
Authorities: `docs/Agentic Conclave-Implementation Plan.md` (Part II, R4),
CLAUDE.md, R3 design (`docs/superpowers/specs/2026-10-07-rules-core-r3-actions-design.md`).

## 1. Scope

Typed SRD 5.2 conditions with mechanical effects wired into the resolution
points R1-R3 built. Today `Character.conditions` is a free `tuple[str, ...]`
with string add/remove — no typing, no effects.

**In scope (ten conditions, each with testable mechanical effects):**

```text
blinded  deafened  frightened  incapacitated  invisible
paralyzed  poisoned  prone  restrained  stunned
```

**Out of scope (later R-plans, documented here so they are not silently
missing):**

- `charmed` — no combat mechanic is testable until social interaction exists;
  the type is reserved, not implemented.
- `grappled` — its only mechanical effect (speed 0) arrives with grapple in R6.
- `petrified` — no petrification source can exist before R9; the type is
  reserved.
- `unconscious` — R5 owns the dying/unconscious cycle.
- Prone's get-up cost (half speed) — movement actions do not exist yet; the
  attack-roll effects are implemented, the movement effect is deferred to the
  movement plan.
- Condition sources that would apply them in play (poison weapons, spells,
  grapple) — R6/R9; R4 delivers the machinery plus a domain-level application
  path.

Exit criterion (impl plan): every condition alters rolls, movement or actions
per SRD 5.2, tested per condition.

## 2. Condition model

New module `src/domain/rules/conditions.py`:

```python
class ConditionType(StrEnum):
    BLINDED = "blinded"
    DEAFENED = "deafened"
    FRIGHTENED = "frightened"
    INCAPACITATED = "incapacitated"
    INVISIBLE = "invisible"
    PARALYZED = "paralyzed"
    POISONED = "poisoned"
    PRONE = "prone"
    RESTRAINED = "restrained"
    STUNNED = "stunned"
```

An active condition instance carries what recovery needs:

```python
@dataclass(frozen=True)
class ActiveCondition:
    type: ConditionType
    source_id: CharacterId | None = None   # frightened's fear source
    save_ability: AbilityType | None = None  # repeat-save recovery
    save_dc: int | None = None
```

Storage moves from `Character.conditions: tuple[str, ...]` to
`Character.conditions: tuple[ActiveCondition, ...]`. The public methods
`add_condition`/`remove_condition` become typed
(`add_condition(condition: ActiveCondition)`, `remove_condition(type:
ConditionType)`); `has_condition(type)` is added. The free-string API is not
preserved — conditions were inert strings with no consumer outside the view
layer, and R4 is the plan that types them (the view layer's
`conditions=list(...)` rendering is updated in the same move).

Compound conditions: `paralyzed`/`stunned`/`restrained` imply
`incapacitated` (paralyzed/stunned) — the effects table derives implied
effects from the primary condition rather than auto-adding a second entry,
so removal of the primary removes everything it implied.

## 3. Effects table

One module-level table the resolvers consult; no condition logic inline in
resolvers:

```python
@dataclass(frozen=True)
class ConditionEffects:
    attacks_against_you: RollMode      # attacker rolls at this mode
    your_attack_rolls: RollMode        # you roll at this mode
    your_ability_checks: RollMode
    auto_fail_saves: frozenset[AbilityType]
    auto_fail_checks_sight: bool       # blinded
    auto_fail_checks_hearing: bool     # deafened
    speed_zero: bool                   # restrained
    blocks_actions: bool               # incapacitated (and implied)
    attacks_within_5ft_auto_crit: bool # paralyzed
    attacks_within_5ft_advantage: bool # paralyzed, stunned
    fright_source_in_sight_disadvantage: bool  # frightened
```

Per SRD 5.2:

| Condition | attacks vs you | your attacks | your checks | saves | other |
|---|---|---|---|---|---|
| blinded | ADVANTAGE | DISADVANTAGE | sight auto-fail | — | — |
| deafened | — | — | hearing auto-fail | — | — |
| frightened | — | DISADVANTAGE (source in sight) | DISADVANTAGE (source in sight) | — | source tracked |
| incapacitated | — | — | — | — | blocks actions |
| invisible | DISADVANTAGE | ADVANTAGE | — | — | — |
| paralyzed | within 5 ft: auto-crit-hit on melee; else ADVANTAGE | — | — | STR/DEX auto-fail | speed 0, blocks actions |
| poisoned | — | DISADVANTAGE | DISADVANTAGE | — | — |
| prone | within 5 ft: ADVANTAGE; 5+ ft ranged: DISADVANTAGE | DISADVANTAGE | — | — | get-up deferred |
| restrained | ADVANTAGE | DISADVANTAGE | — | DEX auto-fail | speed 0 |
| stunned | within 5 ft: ADVANTAGE | — | — | STR/DEX auto-fail | blocks actions |

Attack modifier stacking: multiple conditions affecting the same roll
combine conservatively — any DISADVANTAGE source wins over any ADVANTAGE
source (SRD: advantages/disadvantages cancel only pairwise; with several of
each the roll is normal, but R4's rule: if any disadvantage applies and any
advantage applies they cancel to NORMAL, else the single mode present wins).
Auto-crit (paralyzed within 5 ft, melee only) overrides mode entirely.

## 4. Resolution points

- `AttackResolver.resolve`: consults the table for attacker (your_attack_rolls,
  frightened source-in-sight) and target (attacks_against_you, paralyzed
  auto-crit within 5 ft melee, prone adjacency). The existing dodge/hidden
  logic stays; stacking rule from §3 applies after it.
- Check resolvers (`AbilityCheckResolver`/`SearchResolver`/`HideResolver`):
  attacker-side mode; blinded auto-fails sight-based checks (hide is
  sight-based: a blinded character cannot hide by sight — hide is rejected
  `action_unavailable` when blinded); deafened auto-fails hearing checks (no
  hearing check exists yet — the table carries the flag; tested at table
  level).
- `SavingThrowResolver`: `auto_fail_saves` membership → `success=False`
  without rolling (the roll still happens? No: an auto-fail saves no roll —
  the event records roll=None? Events pin ints. Decision: the save is still
  rolled for the record but `success=False` regardless — simplest honest
  event shape, keeps `SavingThrowResolved` fields ints).
- Action economy: `validate_turn` rejects with `action_unavailable` when the
  actor has a `blocks_actions` condition. Restrained/paralyzed speed 0:
  `advance_turn` builds the new economy with `movement_budget_ft=0` when the
  actor has a speed-zero condition; dash validates against the (zero)
  remaining movement, so dash while restrained is refused naturally.
- Frightened source-in-sight: needs a board; without a board the
  disadvantage does not apply (no sight information) — documented, not
  guessed.

## 5. Application, removal, recovery

Events (new, following the R3 pattern):

```text
ConditionApplied(character_id, condition_type, source_id)
ConditionRemoved(character_id, condition_type, reason)   # reason: "removed"|"recovered"|"defeated"
RecoverySaveRequested(character_id, condition_type, ability, dc)
RecoverySaveResolved(character_id, condition_type, roll, modifier, total, dc, success)
```

Application path: `CombatEngine.apply_condition(game, combat, collector,
target_id, condition)` — validates the target exists/alive, adds to the
character, records `ConditionApplied`. This is the domain entry R6/R9 will
call; no CLI verb (a player cannot poison themselves).

Removal: `CombatEngine.remove_condition(...)` with the same shape.

Recovery: conditions carrying `save_ability`+`save_dc` trigger a repeat save
at the END of the afflicted character's turn (SRD end-of-turn recovery):
`advance_turn`, just before `TurnEnded` is recorded for the actor, rolls one
save per such condition; success removes the condition and records
`ConditionRemoved(reason="recovered")`; failure keeps it and records
`RecoverySaveResolved(success=False)`. Conditions without a save spec last
until explicitly removed.

`clear_turn_effects` (R3) is untouched — conditions are not turn-scoped
state.

## 6. Errors and events

Rejections reuse the existing code set (`invalid_target`, `invalid_action`,
`action_unavailable`, `combat_not_active`, `not_your_turn`). New events only
the three in §5. No new error types.

## 7. Testing

TDD throughout; seeded dice.

- Per condition: the effects table row is pinned directly (table-level test)
  AND its resolution-point effect is pinned at least once (attack mode,
  check mode, save auto-fail, speed 0, or action block).
- Stacking: disadvantage+advantage → NORMAL; two disadvantages → DISADVANTAGE;
  paralyzed auto-crit overrides mode.
- Recovery: end-of-turn save success removes and events; failure keeps;
  conditions without save spec persist across turns.
- Incapacitated blocks: a stunned actor's attack proposal rejects
  `action_unavailable`.
- Speed zero: a restrained actor's dash rejects; the economy budget is 0.
- Existing suite byte-for-byte: `conditions` typing change must keep the
  view layer and every existing test green (the string-typed tests that
  assert `conditions == ("poisoned",)` are updated to the typed form — this
  is the one planned test-file touch, named in the plan).

## 8. Failure modes

- Applying an unknown/duplicate condition → duplicate is a no-op (idempotent
  application), unknown type unrepresentable by construction (StrEnum).
- Removing a condition the character lacks → `ValidationError` (existing
  behavior, kept).
- Frightened with `source_id=None` → the source-in-sight effects never apply.
- A condition applied to a defeated character → rejected `invalid_target`.
