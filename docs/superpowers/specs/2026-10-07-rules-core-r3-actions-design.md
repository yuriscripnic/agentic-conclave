# R3 Actions — design

Date: 2026-10-07
Programme: Rules Core (R1-R10), item R3
Status: approved in chat, pending written-spec review
Authorities: `docs/Agentic Conclave-Implementation Plan.md` (Part II, R3),
`docs/superpowers/plans/README.md` row 16, CLAUDE.md.

## 1. Scope

Resolvers and events for the nine inert `ActionType` members:

```text
ability_check  saving_throw  dash  dodge  disengage
help  hide  ready  search  use_item
```

Out of scope for R3 (later R-plans):

- `MOVE` as a validated grid action with events — R3 keeps today's movement
  budget; a grid-move action arrives with the movement work that needs it.
- `BONUS_ACTION`/`REACTION` real members (off-hand attack, opportunity attack) —
  deferred; those need reaction triggers wired into movement.
- Skills, proficiency on checks, passive perception — R6 supplies them; R3
  stubs the checks flat (d20 + ability modifier).
- Inventory semantics for `use_item` — R7; until then `use_item` validates the
  item id against the equipped weapon only and otherwise rejects.

Exit criterion (impl plan): every `ActionType` member has a resolver, events
and a CLI path; no dead enum values. With the deferrals above, the "no dead
enum values" test covers the ten members R3 ships (attack + the nine);
`move` is exercised by the movement budget today and exempted explicitly in
the plan, not silently.

## 2. Architecture: resolver registry

New package `src/domain/rules/actions/` (the existing `actions.py` becomes the
package core: `ActionType`, `ActionCategory`, `ACTION_CATEGORY`, proposals,
`ActionEconomy`, `ValidationResult`).

One resolver protocol:

```python
class ActionResolver(Protocol):
    action_type: ActionType

    def validate(
        self, game: Game, combat: Combat, proposal: ActionProposal
    ) -> ValidationResult: ...

    def resolve(
        self, game: Game, combat: Combat, proposal: ActionProposal,
        collector: EventCollector,
    ) -> ValidationResult: ...
```

`CombatEngine` stays the single entry point (CLAUDE.md §71: the engine
executes). It gains a registry `{ActionType: ActionResolver}` built in
`__init__`; `validate` and `resolve` dispatch by `proposal.action_type`.
The existing attack logic moves verbatim into `AttackResolver` — byte-for-byte
behaviour, pinned by the untouched existing attack tests.

Shared pre-checks lift into one helper every resolver calls first:

```python
def _validate_turn(game, combat) -> ValidationResult:
    # combat active; actor is the active actor; actor alive and able to act;
    # the action's category is available in the economy
```

Proposals: `GenericActionProposal` gains the fields the inert actions need
(`ability: AbilityType | None`, `dc: int | None`, `target_id: CharacterId | None`,
`item_id: str | None`, `trigger: str | None`). Attack keeps its dedicated
`AttackProposal`. A per-action proposal type is added only if a resolver's
validation cannot express its shape with the generic one — smallest type that
validates wins.

## 3. Per-action semantics

Every resolve consumes its economy category exactly as attack does today
(`economy.use(...)` after validation passes, before effects apply).

| Action | Validate (beyond `_validate_turn`) | Resolve → events | State effect |
|---|---|---|---|
| `ability_check` | `ability` present and a real `AbilityType` | `AbilityCheckRequested(actor, ability)` → flat d20 + ability modifier → `AbilityCheckResolved(actor, roll, modifier, total, dc, success)`; `dc=None` means no opposed difficulty, success is `None` | none |
| `saving_throw` | `ability` present; `dc` required | `SavingThrowRequested(actor, ability, dc)` → `SavingThrowResolved(actor, roll, modifier, total, dc, success)` | none |
| `dash` | movement budget > 0 | `DashResolved(actor)` | movement budget grows by the actor's speed for this turn only |
| `dodge` | — | `DodgeResolved(actor)` | `combat.dodging` gains the actor |
| `disengage` | — | `DisengageResolved(actor)` | `combat.disengaging` gains the actor |
| `help` | `target_id` present, alive, same side; on a board within 5 ft of the actor | `HelpResolved(actor, target)` | `combat.helped[target] = actor` |
| `hide` | board present; no enemy line of sight to the actor's square | `HideAttempted(actor)` → flat d20 + dex modifier vs 10 → `HideResolved(actor, hidden)` | `combat.hidden` gains the actor iff hidden |
| `ready` | `trigger` present (non-empty string) | `ReadiedAction(actor, trigger)` | `combat.readied[actor] = trigger` |
| `search` | — | `SearchRequested(actor)` → flat d20 + wis modifier → `SearchResolved(actor, roll, modifier, total)` | none |
| `use_item` | `item_id` present; matches the equipped weapon's id (R7 widens this to inventory) | `ItemUsed(actor, item_id)` | none |

Check stubs: flat d20 + ability modifier, no proficiency, no skills, fixed
DC for hide (10). R6 replaces them with real skills; the event shapes above
carry the numbers R6's tests will pin.

## 4. State plumbing

`Combat` (in `domain/combat/state.py`) gains:

```python
dodging: set[CharacterId]
disengaging: set[CharacterId]
hidden: set[CharacterId]
helped: dict[CharacterId, CharacterId]   # helped ally id -> helper id
readied: dict[CharacterId, str]          # actor id -> trigger text
```

`advance_turn` clears the actor's entries in all five structures at the start
of that actor's next turn (one `_clear_turn_effects(actor_id)` helper), so
dodge/disengage/help effects last exactly until the actor's next turn.

`AttackResolver` consumes the effects:

- attack rolls against a dodging target are rolled with disadvantage;
- a hidden character cannot be targeted (`invalid_target`);
- a helped character's next check advantage is recorded but unclaimed until
  R6 (the mapping is the deliverable; no consumer lies about it);
- readied triggers are recorded; firing them is a later plan's work.

## 5. Events

New frozen dataclass events in `domain/events/events.py`, following the
existing `AttackRequested/AttackResolved/DamageApplied` pattern: each carries
ids and rolled numbers, never hidden state. Full list:

```text
AbilityCheckRequested  AbilityCheckResolved
SavingThrowRequested   SavingThrowResolved
DashResolved  DodgeResolved  DisengageResolved
HelpResolved  HideAttempted  HideResolved
ReadiedAction  SearchRequested  SearchResolved  ItemUsed
```

## 6. CLI

`parse_input` gains verbs, all routed through the same
`GameService.submit_action` path as attack (CLAUDE.md §63):

```text
dodge  disengage  hide  search  dash
help <ally>  use <item>  ready <trigger text>
check <ability> [dc]  save <ability> <dc>
```

Unknown or incomplete arguments produce the CLI's existing usage error, never
an exception. Enemy turns and the agent fallback keep proposing only what they
do today (attack), so no agent-layer change is needed.

## 7. Errors

Rejections reuse the existing `ValidationResult` code set (`not_your_turn`,
`action_unavailable`, `invalid_action`, `invalid_target`, `out_of_range`,
`no_line_of_sight`). No new error types unless a resolver cannot express its
rejection with these; the economy's `ActionNotAvailableError` guard is
unchanged.

## 8. Testing

TDD throughout; every test seeded.

- Per resolver: validate-reject cases (wrong turn, economy exhausted, bad
  target/ability/item, hide with line of sight) and resolve-happy cases
  asserting the event sequence and the state effect — then that the effect
  clears on the actor's next turn.
- Attack × effects: dodging target forces disadvantage (seeded low/high
  rolls); hidden target rejects `invalid_target`; disengage/help/readied
  pinned as recorded state and events (their consumers arrive later).
- Byte-for-byte: the existing suite passes unchanged; the attack move is
  invisible to its tests.
- No dead enum values: a parametrized test asserts every member of
  `ActionType` except `move` has a resolver in the engine's registry.
- CLI: one test per verb reaching `submit_action` and producing its event;
  one test per malformed verb producing the usage error.

## 9. Failure modes

- Unknown ability string in a proposal → `invalid_action` rejection, not a
  crash.
- `use_item` with an id that is not the equipped weapon → `invalid_action`
  (R7 widens).
- `hide` on an ungridded encounter → `action_unavailable` (line of sight is
  the mechanic that makes hiding meaningful; without a board it is refused
  rather than silently granted).
- Duplicate resolver registration or a missing one → the no-dead-enum test
  and a registry construction assert fail at engine build time.
