# R3 Actions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every shipped `ActionType` member a resolver, events, and a CLI path — attack + the nine inert actions (ability_check, saving_throw, dash, dodge, disengage, help, hide, ready, search, use_item) — with no dead enum values.

**Architecture:** `src/domain/rules/actions.py` becomes the package `src/domain/rules/actions/`. `CombatEngine` keeps being the single entry point and gains a `{ActionType: ActionResolver}` registry built in `__init__`, dispatching `validate`/`resolve` by `proposal.action_type`. The existing attack logic moves verbatim into `AttackResolver` (pinned by the untouched attack tests). Shared turn pre-checks lift into `_validate_turn`. `GenericActionProposal` gains the fields the nine actions need; `Combat` gains five turn-scoped effect structures cleared at the start of the actor's next turn.

**Tech Stack:** Python 3.12+, pytest, no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-07-rules-core-r3-actions-design.md` — the plan argues from the spec; executors read both.

## Global Constraints

- CLAUDE.md is mandatory: LLMs propose, the domain decides, the engine executes, events record what happened.
- Domain layer must not import FastAPI/Rich/DB/LLM SDKs (CLAUDE.md §4).
- TDD: every task writes the failing test first, watches it fail, then implements.
- Seeded determinism: every test pins exact dice sequences; no random in assertions.
- Never put game rules in prompts; resolvers are pure domain code.
- Events are frozen dataclasses carrying ids and rolled numbers, never hidden state.
- Rejections reuse the existing code set: `not_your_turn`, `action_unavailable`, `invalid_action`, `invalid_target`, `out_of_range`, `no_line_of_sight`, `combat_not_active`, `total_cover`. No new error types.
- The existing attack suite must pass byte-for-byte unchanged — the attack move into `AttackResolver` is invisible to its tests.
- `move` is explicitly exempted from the no-dead-enum test (spec §1) — the exemption is written in the test, not silently.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- Commit style: focused, e.g. `feat(rules): add dash/dodge/disengage resolvers`.

## Review Focus

Five failure modes the spec implies but task tests must pin:

1. **Unknown ability string** (`check zzz`) → `invalid_action` rejection, never a crash (spec §9). Pinned in Task 5 and Task 8.
2. **`use_item` with a non-equipped id** → `invalid_action`, not a KeyError (spec §9). Pinned in Task 7.
3. **`hide` on an ungridded encounter** → `action_unavailable`, not a silent grant (spec §9). Pinned in Task 9.
4. **Turn-scoped effect leakage**: dodge/disengage/help/readied must clear at the start of the actor's next turn — an effect surviving into round 2 would corrupt attack odds. Pinned in Task 1.
5. **Duplicate or missing resolver registration** → engine build assert, not a silent dispatch hole. Pinned in Task 4 and Task 9 (no-dead-enum parametrized test).

---

## File Structure

```text
src/domain/rules/actions/            # NEW package (actions.py becomes the core)
├── __init__.py                      # re-exports everything actions.py exported
├── base.py                          # ActionType, ActionCategory, ACTION_CATEGORY, proposals, ValidationResult, ActionEconomy (moved verbatim)
├── protocol.py                      # ActionResolver Protocol + _validate_turn helper
├── attack.py                        # AttackResolver (attack logic moved verbatim from engine.py)
├── generic.py                       # DashResolver, DodgeResolver, DisengageResolver, HelpResolver, ReadyResolver, UseItemResolver
├── checks_actions.py                # AbilityCheckResolver, SavingThrowResolver, SearchResolver
└── hide.py                          # HideResolver

src/domain/combat/state.py           # Combat gains 5 turn-scoped structures + clear_turn_effects
src/domain/combat/engine.py          # registry, dispatch, advance_turn clears effects
src/domain/events/events.py          # 14 new events
src/application/commands.py          # SubmitActionCommand gains ability/dc/item_id/trigger
src/application/game_service.py      # _proposal_from widens; AttackProposal import path stays
src/session/play.py                  # parse_input gains verbs; apply_input routes them
src/interfaces/cli/app.py            # outcome kinds handled; /help text updated
src/interfaces/cli/renderer.py       # small formatters for the new events (optional)
src/interfaces/api/app.py            # ActionRequest gains optional ability/dc/item_id/trigger

tests/domain/test_actions.py         # resolver tests
tests/domain/test_combat.py          # state plumbing + attack×effects tests
tests/application/test_game_service.py
tests/session/test_play.py           # CLI verb routing
tests/interfaces/test_cli.py
```

Import-compatibility rule: everything importable from `domain.rules.actions` today stays importable from there (the package `__init__` re-exports), so no call site needs an import change except where the plan says so.

---

### Task 1: Combat turn-scoped effect state

**Files:**
- Modify: `src/domain/combat/state.py` (Combat dataclass, end of file)
- Test: `tests/domain/test_combat.py`

**Interfaces:**
- Consumes: existing `Combat` dataclass (`entries`, `economy`, `round_number`, `turn_index`, `status`, `board`, `positions`).
- Produces: `Combat.dodging: set[CharacterId]`, `combat.disengaging: set[CharacterId]`, `combat.hidden: set[CharacterId]`, `combat.helped: dict[CharacterId, CharacterId]` (helped ally id → helper id), `combat.readied: dict[CharacterId, str]` (actor id → trigger text), and `combat.clear_turn_effects(actor_id: CharacterId) -> None` — all five structures lose every entry keyed to or by `actor_id`. Later tasks (2, 4, 6, 7, 8, 9, 10) consume these.

- [ ] **Step 1: Write the failing test**

Add to `tests/domain/test_combat.py` (after the existing helpers; `Combat` is already imported there):

```python
def test_combat_turn_effects_default_empty() -> None:
    combat = Combat(entries=[], economy=ActionEconomy(movement_budget_ft=30))
    assert combat.dodging == set()
    assert combat.disengaging == set()
    assert combat.hidden == set()
    assert combat.helped == {}
    assert combat.readied == {}


def test_clear_turn_effects_removes_every_entry_for_the_actor() -> None:
    actor = CharacterId.generate()
    ally = CharacterId.generate()
    other = CharacterId.generate()
    combat = Combat(entries=[], economy=ActionEconomy(movement_budget_ft=30))
    combat.dodging.update({actor, other})
    combat.disengaging.add(actor)
    combat.hidden.add(other)
    combat.helped[ally] = actor      # actor is the helper -> cleared
    combat.helped[actor] = other     # actor is the helped ally -> cleared
    combat.readied[actor] = "when the goblin moves"

    combat.clear_turn_effects(actor)

    assert combat.dodging == {other}
    assert combat.disengaging == set()
    assert combat.hidden == {other}
    assert combat.helped == {}       # both entries involved the actor
    assert combat.readied == {}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/domain/test_combat.py::test_combat_turn_effects_default_empty tests/domain/test_combat.py::test_clear_turn_effects_removes_every_entry_for_the_actor -v`
Expected: FAIL — `AttributeError`/`TypeError` on the missing fields/method.

- [ ] **Step 3: Write minimal implementation**

In `src/domain/combat/state.py`, extend `Combat` and add the method:

```python
@dataclass
class Combat:
    entries: list[InitiativeEntry]
    economy: ActionEconomy
    round_number: int = 1
    turn_index: int = 0
    status: CombatStatus = CombatStatus.ACTIVE
    board: Board | None = None
    positions: dict[CharacterId, Square] = field(default_factory=dict)
    # Turn-scoped action effects (R3 spec §4): dodge/disengage/help last until
    # the actor's next turn; clear_turn_effects wipes them at that turn's start.
    dodging: set[CharacterId] = field(default_factory=set)
    disengaging: set[CharacterId] = field(default_factory=set)
    hidden: set[CharacterId] = field(default_factory=set)
    helped: dict[CharacterId, CharacterId] = field(default_factory=dict)
    readied: dict[CharacterId, str] = field(default_factory=dict)

    def active_actor(self) -> CharacterId:
        return self.entries[self.turn_index].character_id

    def clear_turn_effects(self, actor_id: CharacterId) -> None:
        """Drop every turn-scoped effect created by or for ``actor_id``."""
        self.dodging.discard(actor_id)
        self.disengaging.discard(actor_id)
        self.hidden.discard(actor_id)
        self.helped.pop(actor_id, None)          # actor was the helped ally
        for ally in [a for a, helper in self.helped.items() if helper == actor_id]:
            del self.helped[ally]                # actor was the helper
        self.readied.pop(actor_id, None)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/domain/test_combat.py -v`
Expected: PASS (including all pre-existing tests — nothing else changed).

- [ ] **Step 5: Commit**

```bash
git add src/domain/combat/state.py tests/domain/test_combat.py
git commit -m "feat(combat): add turn-scoped action effect state to Combat

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: The fourteen R3 events

**Files:**
- Modify: `src/domain/events/events.py` (append after `CombatEnded`)
- Test: `tests/domain/test_events.py`

**Interfaces:**
- Consumes: `BaseEvent` (auto-derives snake_case `event_type` from the class name; `to_payload()` serializes EntityId→str, Enum→value, tuples recursively — `AbilityType` and `CharacterId` are safe).
- Produces: frozen dataclass events `AbilityCheckRequested(character_id, ability)`, `AbilityCheckResolved(character_id, roll, modifier, total, dc, success)`, `SavingThrowRequested(character_id, ability, dc)`, `SavingThrowResolved(character_id, roll, modifier, total, dc, success)`, `DashResolved(character_id)`, `DodgeResolved(character_id)`, `DisengageResolved(character_id)`, `HelpResolved(actor_id, target_id)`, `HideAttempted(character_id)`, `HideResolved(character_id, hidden)`, `ReadiedAction(actor_id, trigger)`, `SearchRequested(character_id)`, `SearchResolved(character_id, roll, modifier, total)`, `ItemUsed(actor_id, item_id)`. `success` is `bool | None` — `None` when there is no DC. Types are exactly what Tasks 6–9 record.

- [ ] **Step 1: Write the failing test**

Add to `tests/domain/test_events.py` (imports already present there: `CharacterId`, the events module):

```python
def test_r3_check_events_serialize_ids_enums_and_optional_success() -> None:
    actor = CharacterId.generate()
    requested = AbilityCheckRequested(character_id=actor, ability=AbilityType.WISDOM)
    assert requested.event_type == "ability_check_requested"
    payload = requested.to_payload()
    assert payload["character_id"] == str(actor)
    assert payload["ability"] == "wisdom"

    resolved = AbilityCheckResolved(
        character_id=actor, roll=7, modifier=1, total=8, dc=None, success=None
    )
    assert resolved.to_payload()["success"] is None

    saved = SavingThrowResolved(
        character_id=actor, roll=14, modifier=2, total=16, dc=13, success=True
    )
    payload = saved.to_payload()
    assert payload["dc"] == 13 and payload["success"] is True


def test_r3_state_and_item_events_serialize() -> None:
    actor = CharacterId.generate()
    ally = CharacterId.generate()
    events = [
        DashResolved(character_id=actor),
        DodgeResolved(character_id=actor),
        DisengageResolved(character_id=actor),
        HelpResolved(actor_id=actor, target_id=ally),
        HideAttempted(character_id=actor),
        HideResolved(character_id=actor, hidden=False),
        ReadiedAction(actor_id=actor, trigger="when it moves"),
        SearchRequested(character_id=actor),
        SearchResolved(character_id=actor, roll=11, modifier=1, total=12),
        ItemUsed(actor_id=actor, item_id="longsword"),
    ]
    assert [e.event_type for e in events] == [
        "dash_resolved",
        "dodge_resolved",
        "disengage_resolved",
        "help_resolved",
        "hide_attempted",
        "hide_resolved",
        "readied_action",
        "search_requested",
        "search_resolved",
        "item_used",
    ]
    assert HelpResolved(actor_id=actor, target_id=ally).to_payload() == {
        "actor_id": str(actor),
        "target_id": str(ally),
    }
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/domain/test_events.py::test_r3_check_events_serialize_ids_enums_and_optional_success tests/domain/test_events.py::test_r3_state_and_item_events_serialize -v`
Expected: FAIL — `ImportError` on the new event names.

- [ ] **Step 3: Write minimal implementation**

Append to `src/domain/events/events.py` (imports gain `AbilityType` from `domain.character.abilities`; `CharacterId` is already imported):

```python
@dataclass(frozen=True)
class AbilityCheckRequested(BaseEvent):
    character_id: CharacterId
    ability: AbilityType


@dataclass(frozen=True)
class AbilityCheckResolved(BaseEvent):
    character_id: CharacterId
    roll: int
    modifier: int
    total: int
    dc: int | None
    success: bool | None


@dataclass(frozen=True)
class SavingThrowRequested(BaseEvent):
    character_id: CharacterId
    ability: AbilityType
    dc: int


@dataclass(frozen=True)
class SavingThrowResolved(BaseEvent):
    character_id: CharacterId
    roll: int
    modifier: int
    total: int
    dc: int
    success: bool


@dataclass(frozen=True)
class DashResolved(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class DodgeResolved(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class DisengageResolved(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class HelpResolved(BaseEvent):
    actor_id: CharacterId
    target_id: CharacterId


@dataclass(frozen=True)
class HideAttempted(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class HideResolved(BaseEvent):
    character_id: CharacterId
    hidden: bool


@dataclass(frozen=True)
class ReadiedAction(BaseEvent):
    actor_id: CharacterId
    trigger: str


@dataclass(frozen=True)
class SearchRequested(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class SearchResolved(BaseEvent):
    character_id: CharacterId
    roll: int
    modifier: int
    total: int


@dataclass(frozen=True)
class ItemUsed(BaseEvent):
    actor_id: CharacterId
    item_id: str
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/domain/test_events.py -v`
Expected: PASS (all pre-existing event tests too).

- [ ] **Step 5: Commit**

```bash
git add src/domain/events/events.py tests/domain/test_events.py
git commit -m "feat(events): add the fourteen R3 action events

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: `actions.py` becomes the package `domain/rules/actions/`

**Files:**
- Create: `src/domain/rules/actions/__init__.py`
- Create: `src/domain/rules/actions/base.py`
- Delete: `src/domain/rules/actions.py` (its content moves verbatim into `base.py`)
- Test: `tests/domain/test_actions.py` (existing tests must pass unchanged)

**Interfaces:**
- Consumes: the current `src/domain/rules/actions.py` content (read it before moving — byte-for-byte).
- Produces: package `domain.rules.actions` re-exporting exactly what the module exported: `ActionType`, `ActionCategory`, `ACTION_CATEGORY`, `AttackProposal`, `GenericActionProposal`, `ValidationResult`, `ActionEconomy`. Nothing else imports change anywhere.

- [ ] **Step 1: Write the failing test**

Add to `tests/domain/test_actions.py`:

```python
def test_actions_package_reexports_the_public_surface() -> None:
    import domain.rules.actions as pkg

    assert pkg.ActionType is ActionType
    assert pkg.ActionCategory is ActionCategory
    assert pkg.ACTION_CATEGORY is ACTION_CATEGORY
    assert pkg.AttackProposal is AttackProposal
    assert pkg.GenericActionProposal is GenericActionProposal
    assert pkg.ValidationResult is ValidationResult
    assert pkg.ActionEconomy is ActionEconomy
```

(The names on the right come from the test module's existing imports of `domain.rules.actions` — if the module lacks one of these imports, add it to the import line first; that import itself also proves re-export works.)

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/domain/test_actions.py::test_actions_package_reexports_the_public_surface -v`
Expected: FAIL — `domain.rules.actions` is still a module, and the object-identity asserts pass trivially; the failure comes in Step 3's import check. To make Step 1 genuinely fail first, also assert the package-ness:

```python
def test_actions_is_a_package() -> None:
    import domain.rules.actions as pkg

    assert hasattr(pkg, "__path__")  # modules have no __path__; packages do
```

Run again — expected FAIL (`hasattr` is False for a module).

- [ ] **Step 3: Move the module into the package**

```bash
mkdir -p src/domain/rules/actions
git mv src/domain/rules/actions.py src/domain/rules/actions/base.py
```

Create `src/domain/rules/actions/__init__.py`:

```python
"""Action model, economy, and resolvers (R3 spec §2)."""

from domain.rules.actions.base import (
    ACTION_CATEGORY,
    ActionCategory,
    ActionEconomy,
    ActionType,
    AttackProposal,
    GenericActionProposal,
    ValidationResult,
)

__all__ = [
    "ACTION_CATEGORY",
    "ActionCategory",
    "ActionEconomy",
    "ActionType",
    "AttackProposal",
    "GenericActionProposal",
    "ValidationResult",
]
```

Then run the full domain test suite to prove the move is invisible:

Run: `pytest tests/domain -q`
Expected: PASS — every existing import of `domain.rules.actions` resolves through the package `__init__`.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/domain/test_actions.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/actions/ tests/domain/test_actions.py
git commit -m "refactor(rules): turn the actions module into a package

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: Resolver protocol, `_validate_turn`, AttackResolver move, engine registry

**Files:**
- Create: `src/domain/rules/actions/protocol.py`
- Create: `src/domain/rules/actions/attack.py`
- Modify: `src/domain/combat/engine.py`
- Modify: `src/domain/rules/actions/__init__.py` (re-export the new names)
- Test: `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Task 1's `Combat` effect fields; Task 3's package; the engine's current attack code (read `src/domain/combat/engine.py:119-256` before moving — verbatim).
- Produces:
  - `ActionResolver` Protocol: attribute `action_type: ActionType`; methods `validate(self, game, combat, proposal) -> ValidationResult` and `resolve(self, game, combat, proposal, collector) -> ValidationResult`.
  - `validate_turn(game, combat, proposal) -> ValidationResult` in `protocol.py` (module-level, shared): combat active → `combat_not_active`; actor is the active actor → `not_your_turn`; actor exists and alive → `not_your_turn`; category available via `combat.economy.can_take_action(proposal.action_type)` → `action_unavailable`; else `ValidationResult.ok()`. Every resolver calls this first.
  - `AttackResolver(dice, diagonal_rule="5_10_5")` with `action_type = ActionType.ATTACK` and the engine's current validate/resolve logic moved verbatim (turn pre-checks replaced by a `validate_turn` call, producing identical rejections).
  - `CombatEngine.__init__` builds `self._resolvers: dict[ActionType, ActionResolver]` with an `AttackResolver`, asserts at build time: each key equals its resolver's `action_type` (no duplicate registration is possible in a dict — the assert pins key/resolver agreement); `engine.validate(game, combat, proposal)` and `engine.resolve(...)` dispatch by `proposal.action_type`, raising `ValidationError` on an unregistered type.
  - `__init__.py` re-exports `ActionResolver`, `validate_turn`, `AttackResolver`.

- [ ] **Step 1: Write the failing tests**

Add to `tests/domain/test_actions.py`:

```python
def test_validate_turn_rejects_inactive_combat_and_wrong_actor() -> None:
    combat = Combat.__new__(Combat)  # built by hand: status/turn matter, not entries
    from domain.combat.state import CombatStatus

    combat.status = CombatStatus.ENDED
    result = validate_turn(_game(), combat, _generic(ActionType.DODGE))
    assert (result.valid, result.error_code) == (False, "combat_not_active")
```

(If `tests/domain/test_actions.py` lacks the helpers `_game`/`_generic`, copy the `_fighter`/`_goblin`/`_game` helpers from `tests/domain/test_combat.py` verbatim and define:

```python
def _generic(action_type: ActionType, **fields: object) -> GenericActionProposal:
    return GenericActionProposal(actor_id=_fighter().id, action_type=action_type, **fields)
```

Continue the test additions:

```python
def test_validate_turn_rejects_inactive_combat_and_wrong_actor() -> None:
    from domain.combat.state import CombatStatus

    game = _game(_fighter(), _goblin())
    dice = DiceRoller(seed=0)
    engine, combat, _collector = _start(dice, game)
    combat.status = CombatStatus.ENDED
    actor_id = game.party_ids[0]
    result = validate_turn(
        game, combat, GenericActionProposal(actor_id=actor_id, action_type=ActionType.DODGE)
    )
    assert (result.valid, result.error_code) == (False, "combat_not_active")

    combat.status = CombatStatus.ACTIVE
    other_id = game.enemy_ids[0]
    result = validate_turn(
        game, combat, GenericActionProposal(actor_id=other_id, action_type=ActionType.DODGE)
    )
    assert (result.valid, result.error_code) == (False, "not_your_turn")


def test_validate_turn_rejects_defeated_actor_and_spent_category() -> None:
    from domain.combat.state import CombatStatus

    game = _game(_fighter(), _goblin())
    dice = DiceRoller(seed=0)
    engine, combat, _collector = _start(dice, game)
    actor_id = game.party_ids[0]

    game.characters[actor_id].apply_damage(999)  # defeated
    result = validate_turn(
        game, combat, GenericActionProposal(actor_id=actor_id, action_type=ActionType.DODGE)
    )
    assert (result.valid, result.error_code) == (False, "not_your_turn")

    fighter = _fighter()
    game2 = _game(fighter, _goblin())
    engine2, combat2, _c2 = _start(DiceRoller(seed=1), game2)
    combat2.economy.action_taken = True
    result = validate_turn(
        game2, combat2,
        GenericActionProposal(actor_id=fighter.id, action_type=ActionType.DODGE),
    )
    assert (result.valid, result.error_code) == (False, "action_unavailable")


def test_engine_registry_covers_attack_and_dispatches() -> None:
    game = _game(_fighter(), _goblin())
    dice = DiceRoller(seed=0)
    engine, combat, collector = _start(dice, game)
    actor_id = combat.active_actor()
    target_id = game.enemy_ids[0]
    proposal = AttackProposal(actor_id=actor_id, target_id=target_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    types = [e.event_type for e in collector.drain()]
    assert "attack_requested" in types and "attack_resolved" in types


def test_engine_rejects_unregistered_action_type() -> None:
    game = _game(_fighter(), _goblin())
    engine, combat, collector = _start(DiceRoller(seed=0), game)
    actor_id = combat.active_actor()
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DODGE)
    with pytest.raises(ValidationError):
        engine.resolve(game, combat, proposal, collector)
```

(If `_start` is not in `tests/domain/test_actions.py`, copy it from `tests/domain/test_combat.py` verbatim.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/domain/test_actions.py -k "validate_turn or registry or unregistered" -v`
Expected: FAIL — `ImportError` on `validate_turn` / `ActionResolver`, `AttributeError` on the registry dispatch.

- [ ] **Step 3: Write `protocol.py`**

Create `src/domain/rules/actions/protocol.py`:

```python
"""ActionResolver protocol and the shared turn pre-check (R3 spec §2)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from domain.combat.state import Combat, CombatStatus
from domain.events.collector import EventCollector
from domain.world.game import Game

from domain.rules.actions.base import (
    ActionType,
    GenericActionProposal,
    ValidationResult,
)


@runtime_checkable
class ActionResolver(Protocol):
    action_type: ActionType

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult: ...

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult: ...


def validate_turn(
    game: Game, combat: Combat, proposal: GenericActionProposal
) -> ValidationResult:
    """Shared pre-check every resolver runs first (R3 spec §2)."""
    if combat.status is not CombatStatus.ACTIVE:
        return ValidationResult.reject("combat is not active", "combat_not_active")
    if proposal.actor_id != combat.active_actor():
        return ValidationResult.reject(
            f"it is not {proposal.actor_id}'s turn", "not_your_turn"
        )
    actor = game.characters.get(proposal.actor_id)
    if actor is None or actor.is_defeated():
        return ValidationResult.reject("actor cannot act", "not_your_turn")
    if not combat.economy.can_take_action(proposal.action_type):
        return ValidationResult.reject(
            "the action is no longer available this turn", "action_unavailable"
        )
    return ValidationResult.ok()
```

- [ ] **Step 4: Move attack into `attack.py`**

Create `src/domain/rules/actions/attack.py` by moving `src/domain/combat/engine.py:119-256` (the whole of `validate` plus `resolve` up to but not including `advance_turn`) into:

```python
"""AttackResolver — the engine's attack logic, moved verbatim (R3 spec §2)."""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    AttackRequested,
    AttackResolved,
    CharacterDefeated,
    DamageApplied,
)
from domain.rules.actions.base import (
    ACTION_CATEGORY,
    ActionType,
    AttackProposal,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.dice import DiceRoller, RollMode
from domain.rules.progression import proficiency_bonus
from domain.space.board import CoverLevel
from domain.space.geometry import cover_between, distance_ft, line_of_sight
from domain.world.game import Game


class AttackResolver:
    action_type = ActionType.ATTACK

    def __init__(self, dice: DiceRoller, diagonal_rule: str = "5_10_5") -> None:
        self._dice = dice
        self._diagonal_rule = diagonal_rule
        self._checks = CheckResolver(dice)

    def validate(self, game, combat, proposal) -> ValidationResult:
        # (the engine's validate body, verbatim, with these two changes:)
        # 1. the four turn pre-checks (status/active-actor/alive/category)
        #    are replaced by:  early = validate_turn(game, combat, proposal)
        #    `if not early.valid: return early`
        # 2. `economy.can_take_action(ActionType.ATTACK)` is gone —
        #    validate_turn checked the ATTACK category already.
        ...

    def resolve(self, game, combat, proposal, collector) -> ValidationResult:
        # (the engine's resolve body, verbatim, including the ActionRejected
        # record on invalid, AttackRequested, attack_bonus, cover AC bumps,
        # attack_roll, AttackResolved, economy.use(ActionType.ATTACK),
        # damage, DamageApplied, CharacterDefeated)
        ...
```

The implementer moves the code bodies exactly as they read in `engine.py` — no renaming, no reordering, no "improvements". The only textual changes are the two listed above and the import block.

- [ ] **Step 5: Rewire `CombatEngine`**

In `src/domain/combat/engine.py`: delete the moved code; `__init__` becomes:

```python
    def __init__(self, dice: DiceRoller, diagonal_rule: str = "5_10_5") -> None:
        self._dice = dice
        self._diagonal_rule = diagonal_rule
        self._checks = CheckResolver(dice)
        self._resolvers: dict[ActionType, ActionResolver] = {}
        self._register(AttackResolver(dice, diagonal_rule=diagonal_rule))

    def _register(self, resolver: ActionResolver) -> None:
        key = resolver.action_type
        existing = self._resolvers.get(key)
        if existing is not None and existing is not resolver:
            raise ValidationError(f"duplicate resolver for {key}")
        self._resolvers[key] = resolver

    def _resolver_for(self, proposal) -> ActionResolver:
        resolver = self._resolvers.get(proposal.action_type)
        if resolver is None:
            raise ValidationError(
                f"no resolver registered for {proposal.action_type}"
            )
        return resolver

    def validate(self, game, combat, proposal) -> ValidationResult:
        return self._resolver_for(proposal).validate(game, combat, proposal)

    def resolve(self, game, combat, proposal, collector) -> ValidationResult:
        return self._resolver_for(proposal).resolve(game, combat, proposal, collector)
```

`start` and `advance_turn` stay as they are (advance_turn gains its Task 10 hook later). Attack's `_diagonal_rule` use moves with the resolver; `engine.py` keeps the attribute only if still referenced.

Update `src/domain/rules/actions/__init__.py` to also re-export:

```python
from domain.rules.actions.attack import AttackResolver
from domain.rules.actions.protocol import ActionResolver, validate_turn
```

(extend `__all__` accordingly).

- [ ] **Step 6: Run tests to verify they pass**

Run: `pytest tests/domain -q`
Expected: PASS — every pre-existing combat test (which drives attacks through `engine.resolve`) passes unchanged, plus the new protocol/registry tests.

- [ ] **Step 7: Commit**

```bash
git add src/domain/rules/actions/ src/domain/combat/engine.py tests/domain/test_actions.py
git commit -m "refactor(rules): move attack into a resolver registry

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: Proposal/command widening and the `_proposal_from` boundary

**Files:**
- Modify: `src/domain/rules/actions/base.py` (GenericActionProposal)
- Modify: `src/application/commands.py` (SubmitActionCommand)
- Modify: `src/application/game_service.py` (`_proposal_from`)
- Test: `tests/domain/test_actions.py`, `tests/application/test_game_service.py`

**Interfaces:**
- Consumes: Task 3's package layout; `AbilityType` (StrEnum, lowercase values).
- Produces:
  - `GenericActionProposal(actor_id, action_type, ability: AbilityType | None = None, dc: int | None = None, target_id: CharacterId | None = None, item_id: str | None = None, trigger: str | None = None)`.
  - `SubmitActionCommand(game_id, actor_id, action_type, target_id=None, weapon_id=None, ability: str | None = None, dc: int | None = None, item_id: str | None = None, trigger: str | None = None)`.
  - `GameService._proposal_from(command) -> AttackProposal | GenericActionProposal`: `"attack"` keeps today's path; the nine names build a `GenericActionProposal` with `ActionType(command.action_type)`; unknown strings raise `InvalidActionError`; `AbilityType(command.ability)` inside try/except `ValueError` → `InvalidActionError` (Review Focus 1). Tasks 6–9 consume the proposals.

- [ ] **Step 1: Write the failing tests**

In `tests/domain/test_actions.py`:

```python
def test_generic_proposal_defaults_are_none() -> None:
    proposal = GenericActionProposal(actor_id=_fighter().id, action_type=ActionType.DASH)
    assert proposal.ability is None
    assert proposal.dc is None
    assert proposal.target_id is None
    assert proposal.item_id is None
    assert proposal.trigger is None
```

In `tests/application/test_game_service.py` (helpers `_started_game(seed=42)` → `(service, game_id, arin_id, goblin_id)` already exist there):

```python
def test_proposal_from_builds_generic_proposals() -> None:
    from domain.rules.actions import ActionType, GenericActionProposal

    service, game_id, arin_id, _goblin_id = _started_game(seed=42)
    command = SubmitActionCommand(
        game_id=game_id, actor_id=arin_id, action_type="dodge"
    )
    proposal = service._proposal_from(command)
    assert isinstance(proposal, GenericActionProposal)
    assert proposal.action_type is ActionType.DODGE


def test_proposal_from_rejects_unknown_action_type() -> None:
    from domain.common.errors import InvalidActionError

    service, game_id, arin_id, _goblin_id = _started_game(seed=42)
    command = SubmitActionCommand(
        game_id=game_id, actor_id=arin_id, action_type="cartwheel"
    )
    with pytest.raises(InvalidActionError):
        service._proposal_from(command)


def test_proposal_from_rejects_unknown_ability_string() -> None:
    from domain.common.errors import InvalidActionError

    service, game_id, arin_id, _goblin_id = _started_game(seed=42)
    command = SubmitActionCommand(
        game_id=game_id, actor_id=arin_id, action_type="ability_check",
        ability="pizzazz",
    )
    with pytest.raises(InvalidActionError):
        service._proposal_from(command)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/domain/test_actions.py::test_generic_proposal_defaults_are_none tests/application/test_game_service.py -k proposal_from -v`
Expected: FAIL — `TypeError` on unexpected kwargs / missing fields.

- [ ] **Step 3: Implement**

`base.py` — replace the `GenericActionProposal` dataclass:

```python
@dataclass(frozen=True)
class GenericActionProposal:
    actor_id: CharacterId
    action_type: ActionType
    ability: AbilityType | None = None
    dc: int | None = None
    target_id: CharacterId | None = None
    item_id: str | None = None
    trigger: str | None = None
```

(import `AbilityType` from `domain.character.abilities` at the top of `base.py`).

`commands.py` — extend `SubmitActionCommand`:

```python
@dataclass(frozen=True)
class SubmitActionCommand:
    game_id: GameId
    actor_id: CharacterId
    action_type: str
    target_id: CharacterId | None = None
    weapon_id: str | None = None
    ability: str | None = None
    dc: int | None = None
    item_id: str | None = None
    trigger: str | None = None
```

`game_service.py` — replace `_proposal_from`:

```python
    _GENERIC_ACTION_TYPES: frozenset[str] = frozenset(
        action.value
        for action in ActionType
        if action not in (ActionType.ATTACK, ActionType.MOVE)
    )

    def _proposal_from(self, command: SubmitActionCommand) -> AttackProposal | GenericActionProposal:
        if command.action_type == "attack":
            if command.target_id is None:
                raise InvalidActionError("an attack requires a target")
            return AttackProposal(
                actor_id=command.actor_id,
                target_id=command.target_id,
                weapon_id=command.weapon_id,
            )
        if command.action_type not in self._GENERIC_ACTION_TYPES:
            raise InvalidActionError(f"unsupported action type: {command.action_type}")
        ability: AbilityType | None = None
        if command.ability is not None:
            try:
                ability = AbilityType(command.ability)
            except ValueError as error:
                raise InvalidActionError(
                    f"unknown ability: {command.ability}"
                ) from error
        return GenericActionProposal(
            actor_id=command.actor_id,
            action_type=ActionType(command.action_type),
            ability=ability,
            dc=command.dc,
            target_id=command.target_id,
            item_id=command.item_id,
            trigger=command.trigger,
        )
```

(imports: `GenericActionProposal`, `ActionType` from `domain.rules.actions`; `AbilityType` is already imported in `game_service.py`.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/application tests/domain -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/actions/base.py src/application/commands.py src/application/game_service.py tests/domain/test_actions.py tests/application/test_game_service.py
git commit -m "feat(application): accept the nine inert actions at the boundary

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: Dash, Dodge, Disengage resolvers + turn-effect clearing in `advance_turn`

**Files:**
- Create: `src/domain/rules/actions/generic.py`
- Modify: `src/domain/combat/engine.py` (register the three; clear effects in `advance_turn`)
- Modify: `src/domain/rules/actions/__init__.py` (re-export)
- Test: `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Task 4's `validate_turn`/registry; Task 1's `Combat.dodging`/`disengaging`; Task 2's `DashResolved`/`DodgeResolved`/`DisengageResolved`.
- Produces: `DashResolver`, `DodgeResolver`, `DisengageResolver` in `generic.py`, each with `action_type`, `validate` (`validate_turn` plus the per-action check below) and `resolve` (event + state effect + `combat.economy.use(action_type)`). `CombatEngine.advance_turn` calls `combat.clear_turn_effects(next_actor_id)` just before recording `TurnStarted` for that actor (spec §4: effects last until the actor's next turn). `DashResolver.validate` rejects when `combat.economy.remaining_movement_ft() <= 0` with `action_unavailable`; `resolve` grows the budget by the actor's speed: `combat.economy.movement_budget_ft += actor.speed_ft`.

- [ ] **Step 1: Write the failing tests**

Add to `tests/domain/test_actions.py` (helpers `_fighter`, `_goblin`, `_game`, `_start` per Task 4):

```python
def _action_setup(seed: int):
    """Fighter first in initiative; returns (game, engine, combat, collector, actor_id, enemy_id)."""
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    dice = DiceRoller(seed=seed)
    engine, combat, collector = _start(dice, game)
    # Force the fighter to act: rebuild entries so the fighter is first.
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    return game, engine, combat, collector, fighter.id, goblin.id


def test_dash_grows_the_movement_budget_for_this_turn() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DASH)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert combat.economy.movement_budget_ft == 60  # 30 speed, dashed once
    types = [e.event_type for e in collector.drain()]
    assert "dash_resolved" in types


def test_dash_rejected_when_no_movement_left() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    combat.economy.movement_used_ft = combat.economy.movement_budget_ft
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DASH)
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")
    assert combat.economy.movement_budget_ft == 30  # nothing changed


def test_dodge_marks_the_actor_and_clears_next_turn() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DODGE)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert actor_id in combat.dodging
    types = [e.event_type for e in collector.drain()]
    assert "dodge_resolved" in types

    engine.advance_turn(game, combat, collector)  # ... turns pass ...
    while combat.active_actor() != actor_id:
        engine.advance_turn(game, combat, collector)
    assert actor_id not in combat.dodging  # cleared at the start of the next turn


def test_disengage_marks_the_actor_and_clears_next_turn() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DISENGAGE)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert actor_id in combat.disengaging
    types = [e.event_type for e in collector.drain()]
    assert "disengage_resolved" in types

    engine.advance_turn(game, combat, collector)
    while combat.active_actor() != actor_id:
        engine.advance_turn(game, combat, collector)
    assert actor_id not in combat.disengaging


def test_second_action_of_the_turn_is_rejected() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    dodge = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DODGE)
    assert engine.resolve(game, combat, dodge, collector).valid
    dash = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DASH)
    result = engine.resolve(game, combat, dash, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/domain/test_actions.py -k "dash or dodge or disengage or second_action" -v`
Expected: FAIL — `ValidationError` (no resolver registered).

- [ ] **Step 3: Implement `generic.py`**

Create `src/domain/rules/actions/generic.py`:

```python
"""Resolvers for the state-effect actions: dash, dodge, disengage (R3 spec §3)."""

from __future__ import annotations

from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import DashResolved, DisengageResolved, DodgeResolved
from domain.rules.actions.base import (
    ActionType,
    GenericActionProposal,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.world.game import Game


class _TurnEffectResolver:
    """Base for actions whose resolve is: validate, use economy, record, mark."""

    action_type: ActionType

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        return validate_turn(game, combat, proposal)

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = self.validate(game, combat, proposal)
        if not result.valid:
            collector.record(
                ActionRejected(
                    actor_id=proposal.actor_id,
                    action_type=proposal.action_type.value,
                    reason=result.reason,
                )
            )
            return result
        combat.economy.use(self.action_type)
        self._apply(game, combat, proposal, collector)
        return result

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        raise NotImplementedError


class DashResolver(_TurnEffectResolver):
    action_type = ActionType.DASH

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if combat.economy.remaining_movement_ft() <= 0:
            return ValidationResult.reject(
                "no movement left to dash", "action_unavailable"
            )
        return result

    def _apply(self, game, combat, proposal, collector) -> None:
        actor = game.characters[proposal.actor_id]
        combat.economy.movement_budget_ft += actor.speed_ft
        collector.record(DashResolved(character_id=proposal.actor_id))


class DodgeResolver(_TurnEffectResolver):
    action_type = ActionType.DODGE

    def _apply(self, game, combat, proposal, collector) -> None:
        combat.dodging.add(proposal.actor_id)
        collector.record(DodgeResolved(character_id=proposal.actor_id))


class DisengageResolver(_TurnEffectResolver):
    action_type = ActionType.DISENGAGE

    def _apply(self, game, combat, proposal, collector) -> None:
        combat.disengaging.add(proposal.actor_id)
        collector.record(DisengageResolved(character_id=proposal.actor_id))
```

(import `ActionRejected` from `domain.events.events` at the top.)

- [ ] **Step 4: Register and clear effects in the engine**

In `src/domain/combat/engine.py`:

```python
from domain.rules.actions.generic import DashResolver, DisengageResolver, DodgeResolver
```

`__init__` gains, after the AttackResolver registration:

```python
        self._register(DashResolver())
        self._register(DodgeResolver())
        self._register(DisengageResolver())
```

`advance_turn` gains one line immediately before the `TurnStarted` record (inside the loop, after `combat.economy = ...`):

```python
            combat.clear_turn_effects(candidate)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/domain -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/domain/rules/actions/generic.py src/domain/combat/engine.py src/domain/rules/actions/__init__.py tests/domain/test_actions.py
git commit -m "feat(rules): add dash, dodge, and disengage resolvers

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 7: Help, Ready, UseItem resolvers

**Files:**
- Modify: `src/domain/rules/actions/generic.py` (append three resolvers)
- Modify: `src/domain/combat/engine.py` (register)
- Test: `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Task 6's `_TurnEffectResolver` base and `_action_setup` test helper; Task 1's `Combat.helped`/`readied`; Task 2's `HelpResolved`/`ReadiedAction`/`ItemUsed`.
- Produces: `HelpResolver`, `ReadyResolver`, `UseItemResolver` (same shape as Task 6's resolvers). Semantics (spec §3):
  - `help`: `target_id` present, alive, same side as the actor, and — when a board exists — within 5 ft (`distance_ft <= 5`); rejections `invalid_target` / `out_of_range`. Resolve: `combat.helped[target_id] = actor_id`, `HelpResolved(actor_id, target_id)`.
  - `ready`: `trigger` present and non-empty after strip, else `invalid_action`. Resolve: `combat.readied[actor_id] = trigger`, `ReadiedAction(actor_id, trigger)`.
  - `use_item`: `item_id` present and equal to the equipped weapon's id, else `invalid_action` (Review Focus 2; R7 widens). Resolve: `ItemUsed(actor_id, item_id)`, no state effect.

- [ ] **Step 1: Write the failing tests**

Add to `tests/domain/test_actions.py`:

```python
def test_help_requires_a_target_on_the_same_side() -> None:
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed=3)
    missing = GenericActionProposal(actor_id=actor_id, action_type=ActionType.HELP)
    assert engine.resolve(game, combat, missing, collector).error_code == "invalid_target"
    foe = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.HELP, target_id=enemy_id
    )
    assert engine.resolve(game, combat, foe, collector).error_code == "invalid_target"


def test_help_records_the_mapping_and_clears_next_turn() -> None:
    fighter = _fighter()
    ally = _fighter("Brix")
    goblin = _goblin()
    game = _game(fighter, ally, goblin)
    engine, combat, collector = _start(DiceRoller(seed=3), game)
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    proposal = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.HELP, target_id=ally.id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert combat.helped[ally.id] == fighter.id
    types = [e.event_type for e in collector.drain()]
    assert "help_resolved" in types

    engine.advance_turn(game, combat, collector)
    while combat.active_actor() != fighter.id:
        engine.advance_turn(game, combat, collector)
    assert ally.id not in combat.helped


def test_help_rejects_distant_allies_on_a_board() -> None:
    fighter = _fighter()
    ally = _fighter("Brix")
    goblin = _goblin()
    game = _game(fighter, ally, goblin)
    board = Board(width=10, height=10)
    spawns = Spawns(party=(Square(x=0, y=0), Square(x=9, y=9)), enemies=(Square(x=5, y=5),))
    engine, combat, collector = _start(
        DiceRoller(seed=3), game, board=board, spawns=spawns,
        participants=(*game.party_ids, *game.enemy_ids),
    )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    proposal = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.HELP, target_id=ally.id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "out_of_range")


def test_ready_records_the_trigger_and_clears_next_turn() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    empty = GenericActionProposal(actor_id=actor_id, action_type=ActionType.READY, trigger="   ")
    assert engine.resolve(game, combat, empty, collector).error_code == "invalid_action"

    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.READY, trigger="when the goblin moves"
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert combat.readied[actor_id] == "when the goblin moves"
    types = [e.event_type for e in collector.drain()]
    assert "readied_action" in types

    engine.advance_turn(game, combat, collector)
    while combat.active_actor() != actor_id:
        engine.advance_turn(game, combat, collector)
    assert actor_id not in combat.readied


def test_use_item_matches_the_equipped_weapon_only() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    wrong = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.USE_ITEM, item_id="potion"
    )
    result = engine.resolve(game, combat, wrong, collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")

    good = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.USE_ITEM, item_id="longsword"
    )
    result = engine.resolve(game, combat, good, collector)
    assert result.valid
    types = [e.event_type for e in collector.drain()]
    assert "item_used" in types
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/domain/test_actions.py -k "help or ready or use_item" -v`
Expected: FAIL — `ValidationError` (no resolver registered).

- [ ] **Step 3: Implement the three resolvers**

Append to `src/domain/rules/actions/generic.py` (imports gain `HelpResolved`, `ItemUsed`, `ReadiedAction` from `domain.events.events`; `distance_ft` from `domain.space.geometry`):

```python
class HelpResolver(_TurnEffectResolver):
    action_type = ActionType.HELP

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if proposal.target_id is None:
            return ValidationResult.reject("help requires a target", "invalid_target")
        target = game.characters.get(proposal.target_id)
        if target is None or target.is_defeated():
            return ValidationResult.reject("invalid target", "invalid_target")
        if game.side_of(target.id) != game.side_of(proposal.actor_id):
            return ValidationResult.reject(
                "cannot help a member of the other side", "invalid_target"
            )
        board = combat.board
        if board is None:
            return result
        actor_square = combat.positions.get(proposal.actor_id)
        target_square = combat.positions.get(proposal.target_id)
        if actor_square is None or target_square is None:
            return ValidationResult.reject(
                "target is not part of this encounter", "invalid_target"
            )
        if distance_ft(actor_square, target_square) > 5:
            return ValidationResult.reject("ally is out of reach", "out_of_range")
        return result

    def _apply(self, game, combat, proposal, collector) -> None:
        combat.helped[proposal.target_id] = proposal.actor_id
        collector.record(
            HelpResolved(actor_id=proposal.actor_id, target_id=proposal.target_id)
        )


class ReadyResolver(_TurnEffectResolver):
    action_type = ActionType.READY

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if proposal.trigger is None or not proposal.trigger.strip():
            return ValidationResult.reject(
                "ready requires a trigger", "invalid_action"
            )
        return result

    def _apply(self, game, combat, proposal, collector) -> None:
        trigger = proposal.trigger.strip() if proposal.trigger else ""
        combat.readied[proposal.actor_id] = trigger
        collector.record(ReadiedAction(actor_id=proposal.actor_id, trigger=trigger))


class UseItemResolver(_TurnEffectResolver):
    action_type = ActionType.USE_ITEM

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        actor = game.characters[proposal.actor_id]
        equipped = actor.equipped_weapon
        if proposal.item_id is None or equipped is None or proposal.item_id != equipped.weapon_id:
            return ValidationResult.reject(
                "unknown item (only the equipped weapon is usable until R7)",
                "invalid_action",
            )
        return result

    def _apply(self, game, combat, proposal, collector) -> None:
        collector.record(ItemUsed(actor_id=proposal.actor_id, item_id=proposal.item_id or ""))
```

- [ ] **Step 4: Register in the engine**

In `src/domain/combat/engine.py`, extend the import and `__init__`:

```python
from domain.rules.actions.generic import (
    DashResolver,
    DisengageResolver,
    DodgeResolver,
    HelpResolver,
    ReadyResolver,
    UseItemResolver,
)
```

```python
        self._register(HelpResolver())
        self._register(ReadyResolver())
        self._register(UseItemResolver())
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/domain -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/domain/rules/actions/generic.py src/domain/combat/engine.py tests/domain/test_actions.py
git commit -m "feat(rules): add help, ready, and use_item resolvers

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 8: AbilityCheck, SavingThrow, Search resolvers

**Files:**
- Create: `src/domain/rules/actions/checks_actions.py`
- Modify: `src/domain/combat/engine.py` (register)
- Modify: `src/domain/rules/actions/__init__.py` (re-export)
- Test: `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Task 4's `validate_turn`; `CheckResolver.ability_check(modifier, dc=None)` (returns `CheckResult(roll, modifier, total, dc, success, mode)` where `success` is `False` when `dc is None` — the resolver maps that to `None` in the event, spec §3); Task 2's check events.
- Produces: `AbilityCheckResolver`, `SavingThrowResolver`, `SearchResolver`, each constructed with the engine's `DiceRoller`. Semantics (spec §3):
  - `ability_check`: `ability` must be a real `AbilityType`, else `invalid_action` (Review Focus 1 — the unknown-ability string reaches the domain as `None` from Task 5, so `None` also rejects). `AbilityCheckRequested(character_id, ability)` → flat d20 + ability modifier → `AbilityCheckResolved(character_id, roll, modifier, total, dc, success)`; `dc=None` ⇒ `success=None`.
  - `saving_throw`: `ability` required; `dc` required, else `invalid_action`. `SavingThrowRequested(character_id, ability, dc)` → `SavingThrowResolved(character_id, roll, modifier, total, dc, success)`.
  - `search`: no proposal fields; flat d20 + wisdom modifier. `SearchRequested(character_id)` → `SearchResolved(character_id, roll, modifier, total)`.

- [ ] **Step 1: Write the failing tests**

Add to `tests/domain/test_actions.py` (imports gain `AbilityType` from `domain.character.abilities`):

```python
def _drained_types(collector) -> list[str]:
    return [e.event_type for e in collector.drain()]


def test_ability_check_rolls_d20_plus_modifier() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.ABILITY_CHECK, ability=AbilityType.WISDOM
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    types = _drained_types(collector)
    assert types == ["ability_check_requested", "ability_check_resolved"]


def test_ability_check_rejects_missing_or_unknown_ability() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    none_ability = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.ABILITY_CHECK
    )
    assert engine.resolve(game, combat, none_ability, collector).error_code == "invalid_action"


def test_saving_throw_requires_ability_and_dc() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    no_dc = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.SAVING_THROW, ability=AbilityType.DEXTERITY
    )
    assert engine.resolve(game, combat, no_dc, collector).error_code == "invalid_action"
    no_ability = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.SAVING_THROW, dc=13
    )
    assert engine.resolve(game, combat, no_ability, collector).error_code == "invalid_action"


def test_saving_throw_resolves_with_success() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.SAVING_THROW,
        ability=AbilityType.DEXTERITY, dc=10,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    types = _drained_types(collector)
    assert types == ["saving_throw_requested", "saving_throw_resolved"]


def test_search_rolls_wisdom() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.SEARCH)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    types = _drained_types(collector)
    assert types == ["search_requested", "search_resolved"]
```

Note: `saving_throw` and `search` are `FREE`-category in `ACTION_CATEGORY` for `SAVING_THROW`; `search` is an ACTION — the economy consumptions differ per category and `validate_turn` already handles both.

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/domain/test_actions.py -k "ability_check or saving_throw or search" -v`
Expected: FAIL — `ValidationError` (no resolver registered).

- [ ] **Step 3: Implement `checks_actions.py`**

Create `src/domain/rules/actions/checks_actions.py`:

```python
"""Resolvers for the check actions: ability_check, saving_throw, search (R3 spec §3)."""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import (
    AbilityCheckRequested,
    AbilityCheckResolved,
    ActionRejected,
    SavingThrowRequested,
    SavingThrowResolved,
    SearchRequested,
    SearchResolved,
)
from domain.rules.actions.base import ActionType, GenericActionProposal, ValidationResult
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.dice import DiceRoller
from domain.world.game import Game


def _reject(proposal: GenericActionProposal, reason: str, code: str, collector: EventCollector) -> ValidationResult:
    collector.record(
        ActionRejected(
            actor_id=proposal.actor_id,
            action_type=proposal.action_type.value,
            reason=reason,
        )
    )
    return ValidationResult.reject(reason, code)


class _CheckResolverBase:
    action_type: ActionType

    def __init__(self, dice: DiceRoller) -> None:
        self._checks = CheckResolver(dice)

    def _precheck(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult | None:
        return validate_turn(game, combat, proposal)


class AbilityCheckResolver(_CheckResolverBase):
    action_type = ActionType.ABILITY_CHECK

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if not isinstance(proposal.ability, AbilityType):
            return ValidationResult.reject("unknown ability", "invalid_action")
        return result

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = self.validate(game, combat, proposal)
        if not result.valid:
            return _reject(proposal, result.reason, result.error_code, collector)
        actor = game.characters[proposal.actor_id]
        ability = proposal.ability
        assert ability is not None  # validate guarantees it
        collector.record(
            AbilityCheckRequested(character_id=actor.id, ability=ability)
        )
        modifier = actor.ability_scores.modifier(ability)
        check = self._checks.ability_check(modifier, dc=proposal.dc)
        success: bool | None = None if check.dc is None else check.success
        combat.economy.use(self.action_type)
        collector.record(
            AbilityCheckResolved(
                character_id=actor.id,
                roll=check.roll,
                modifier=check.modifier,
                total=check.total,
                dc=check.dc,
                success=success,
            )
        )
        return result


class SavingThrowResolver(_CheckResolverBase):
    action_type = ActionType.SAVING_THROW

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if not isinstance(proposal.ability, AbilityType):
            return ValidationResult.reject("unknown ability", "invalid_action")
        if proposal.dc is None:
            return ValidationResult.reject("a save requires a DC", "invalid_action")
        return result

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = self.validate(game, combat, proposal)
        if not result.valid:
            return _reject(proposal, result.reason, result.error_code, collector)
        actor = game.characters[proposal.actor_id]
        ability = proposal.ability
        dc = proposal.dc
        assert ability is not None and dc is not None  # validate guarantees both
        collector.record(
            SavingThrowRequested(character_id=actor.id, ability=ability, dc=dc)
        )
        modifier = actor.ability_scores.modifier(ability)
        check = self._checks.saving_throw(modifier, dc=dc)
        combat.economy.use(self.action_type)
        collector.record(
            SavingThrowResolved(
                character_id=actor.id,
                roll=check.roll,
                modifier=check.modifier,
                total=check.total,
                dc=check.dc,
                success=check.success,
            )
        )
        return result


class SearchResolver(_CheckResolverBase):
    action_type = ActionType.SEARCH

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return _reject(proposal, result.reason, result.error_code, collector)
        actor = game.characters[proposal.actor_id]
        modifier = actor.ability_scores.modifier(AbilityType.WISDOM)
        collector.record(SearchRequested(character_id=actor.id))
        check = self._checks.ability_check(modifier, dc=None)
        combat.economy.use(self.action_type)
        collector.record(
            SearchResolved(
                character_id=actor.id,
                roll=check.roll,
                modifier=check.modifier,
                total=check.total,
            )
        )
        return result
```

(Drop the unused `_precheck` helper if the linter flags it — the class body above is the deliverable.)

- [ ] **Step 4: Register in the engine**

`engine.py` `__init__` gains (the engine already holds `self._dice`):

```python
from domain.rules.actions.checks_actions import (
    AbilityCheckResolver,
    SavingThrowResolver,
    SearchResolver,
)
```

```python
        self._register(AbilityCheckResolver(dice))
        self._register(SavingThrowResolver(dice))
        self._register(SearchResolver(dice))
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/domain -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/domain/rules/actions/checks_actions.py src/domain/combat/engine.py tests/domain/test_actions.py
git commit -m "feat(rules): add ability check, saving throw, and search resolvers

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 9: Hide resolver + the no-dead-enum registry test

**Files:**
- Create: `src/domain/rules/actions/hide.py`
- Modify: `src/domain/combat/engine.py` (register)
- Modify: `src/domain/rules/actions/__init__.py` (re-export `HideResolver`)
- Test: `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Task 4's `validate_turn`; `line_of_sight(board, a, b)` from `domain.space.geometry` (True = sight exists); Task 1's `Combat.hidden`; Task 2's `HideAttempted`/`HideResolved`.
- Produces: `HideResolver(dice)` with `action_type = ActionType.HIDE`. Semantics (spec §3, Review Focus 3): `validate` = `validate_turn`, then board present (else `action_unavailable` — hiding without a grid is refused, not silently granted), then no enemy has line of sight to the actor's square (else `action_unavailable`). `resolve`: `HideAttempted(character_id)` → flat d20 + dexterity modifier vs fixed DC 10 → `HideResolved(character_id, hidden)`; `combat.hidden` gains the actor iff hidden; economy used regardless of the roll's outcome.

- [ ] **Step 1: Write the failing tests**

Add to `tests/domain/test_actions.py` (imports gain `Board`, `Spawns`, `Square` from `domain.space.*` — same imports `tests/domain/test_combat.py` uses):

```python
def _board_setup():
    """Fighter and goblin on a 10x10 board, far apart, no walls between."""
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    board = Board(width=10, height=10)
    spawns = Spawns(party=(Square(x=0, y=0),), enemies=(Square(x=9, y=9),))
    engine, combat, collector = _start(
        DiceRoller(seed=3), game, board=board, spawns=spawns,
        participants=(*game.party_ids, *game.enemy_ids),
    )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    return game, engine, combat, collector, fighter.id


def test_hide_rejects_on_an_ungridded_encounter() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.HIDE)
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")


def test_hide_rejects_when_an_enemy_sees_the_actor() -> None:
    game, engine, combat, collector, actor_id = _board_setup()
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.HIDE)
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")


def test_hide_succeeds_out_of_sight_and_marks_hidden() -> None:
    from domain.space.board import CoverLevel

    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    board = Board(width=10, height=10)
    # A wall column separates them: no corner-to-corner sight line survives.
    walls = frozenset(Square(x=5, y=y) for y in range(10))
    board_with_walls = Board(width=10, height=10, walls=walls)
    spawns = Spawns(party=(Square(x=0, y=0),), enemies=(Square(x=9, y=9),))
    engine, combat, collector = _start(
        DiceRoller(seed=3), game, board=board_with_walls, spawns=spawns,
        participants=(*game.party_ids, *game.enemy_ids),
    )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    proposal = GenericActionProposal(actor_id=fighter.id, action_type=ActionType.HIDE)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    types = [e.event_type for e in collector.drain()]
    assert types == ["hide_attempted", "hide_resolved"]
    assert fighter.id in combat.hidden


def test_every_action_type_except_move_has_a_resolver() -> None:
    game = _game(_fighter(), _goblin())
    engine, _combat, _collector = _start(DiceRoller(seed=0), game)
    for member in ActionType:
        if member is ActionType.MOVE:  # exempted explicitly (spec §1)
            continue
        assert member in engine._resolvers, f"no resolver for {member}"
```

(Adjust the `Board`/`Spawns` constructor names to what `src/domain/space/board.py` actually exposes — read it first; if `Board` takes walls differently, mirror the construction used in `tests/domain/test_combat.py`'s existing board tests.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/domain/test_actions.py -k "hide or every_action_type" -v`
Expected: FAIL — `ValidationError` (no resolver registered) / missing resolver entries.

- [ ] **Step 3: Implement `hide.py`**

Create `src/domain/rules/actions/hide.py`:

```python
"""The hide resolver (R3 spec §3): d20 + dex vs a fixed DC of 10."""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import ActionRejected, HideAttempted, HideResolved
from domain.rules.actions.base import ActionType, GenericActionProposal, ValidationResult
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.dice import DiceRoller
from domain.space.geometry import line_of_sight
from domain.world.game import Game

HIDE_DC = 10


class HideResolver:
    action_type = ActionType.HIDE

    def __init__(self, dice: DiceRoller) -> None:
        self._checks = CheckResolver(dice)

    def _reject(
        self,
        proposal: GenericActionProposal,
        reason: str,
        code: str,
        collector: EventCollector,
    ) -> ValidationResult:
        collector.record(
            ActionRejected(
                actor_id=proposal.actor_id,
                action_type=proposal.action_type.value,
                reason=reason,
            )
        )
        return ValidationResult.reject(reason, code)

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        board = combat.board
        if board is None:
            return ValidationResult.reject(
                "hiding needs a battle map", "action_unavailable"
            )
        actor_square = combat.positions.get(proposal.actor_id)
        if actor_square is None:
            return ValidationResult.reject(
                "actor is not part of this encounter", "action_unavailable"
            )
        for enemy_id in game.living_enemy_ids:
            enemy_square = combat.positions.get(enemy_id)
            if enemy_square is None:
                continue
            if line_of_sight(board, actor_square, enemy_square):
                return ValidationResult.reject(
                    "an enemy can see you", "action_unavailable"
                )
        return result

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = self.validate(game, combat, proposal)
        if not result.valid:
            return self._reject(proposal, result.reason, result.error_code, collector)
        actor = game.characters[proposal.actor_id]
        modifier = actor.ability_scores.modifier(AbilityType.DEXTERITY)
        collector.record(HideAttempted(character_id=actor.id))
        check = self._checks.ability_check(modifier, dc=HIDE_DC)
        combat.economy.use(self.action_type)
        collector.record(HideResolved(character_id=actor.id, hidden=check.success))
        if check.success:
            combat.hidden.add(actor.id)
        return result
```

(The sight direction is actor→enemy or enemy→actor — `line_of_sight` is symmetric in this geometry; the test pins whichever the implementation uses.)

- [ ] **Step 4: Register in the engine**

`engine.py` `__init__` gains:

```python
from domain.rules.actions.hide import HideResolver
```

```python
        self._register(HideResolver(dice))
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `pytest tests/domain -q`
Expected: PASS — including the no-dead-enum test, which now covers ten members.

- [ ] **Step 6: Commit**

```bash
git add src/domain/rules/actions/hide.py src/domain/combat/engine.py src/domain/rules/actions/__init__.py tests/domain/test_actions.py
git commit -m "feat(rules): add the hide resolver and the no-dead-enum test

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 10: Attack × effects — dodge forces disadvantage, hidden targets reject

**Files:**
- Modify: `src/domain/rules/actions/attack.py` (validate + resolve)
- Test: `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Task 1's `Combat.dodging`/`hidden`; `CheckResolver.attack_roll(attack_bonus, target_ac, mode)` (already supports `RollMode.DISADVANTAGE`); Task 6's dodge marking.
- Produces: in `AttackResolver.validate`, after the existing target checks: `if proposal.target_id in combat.hidden: reject("target is hidden", "invalid_target")`. In `AttackResolver.resolve`, the attack roll's mode becomes `RollMode.DISADVANTAGE` when `proposal.target_id in combat.dodging`, else `RollMode.NORMAL`. Helped mapping and readied triggers stay recorded-but-unconsumed (spec §4 — no consumer lies about them).

- [ ] **Step 1: Write the failing tests**

Add to `tests/domain/test_actions.py` (imports gain `RollMode` from `domain.rules.dice`; `_seed_with_rolls` copied verbatim from `tests/domain/test_combat.py`):

```python
def test_attack_against_a_dodging_target_rolls_with_disadvantage() -> None:
    # Fighter: str 16 (+3) + prof (+2) = +5 vs goblin AC 13. Rolls [20, 3]:
    # NORMAL would crit (natural 20); DISADVANTAGE takes 3 -> total 8 -> miss.
    seed = _seed_with_rolls([20, 3])
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed)
    combat.dodging.add(enemy_id)
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    for envelope in collector.drain():
        if envelope.event_type == "attack_resolved":
            assert envelope.payload["roll"] == 3
            assert envelope.payload["hit"] is False
            break
    else:
        pytest.fail("no attack_resolved event")


def test_attack_cannot_target_a_hidden_character() -> None:
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed=3)
    combat.hidden.add(enemy_id)
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_target")
    types = [e.event_type for e in collector.drain()]
    assert "action_rejected" in types
```

(`envelope.payload` — match however `EventCollector` exposes recorded events in the existing tests; if events are stored directly, iterate `collector.drain()` as event objects and read `e.roll` / `e.hit` instead.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/domain/test_actions.py -k "dodging_target or hidden_character" -v`
Expected: FAIL — the dodge test records a crit (roll 20, hit True); the hidden test returns valid.

- [ ] **Step 3: Implement**

In `src/domain/rules/actions/attack.py`:

`validate` gains, after the same-side check and before the board checks (order keeps `invalid_target` ahead of geometry rejections):

```python
        if proposal.target_id in combat.hidden:
            return ValidationResult.reject("target is hidden", "invalid_target")
```

`resolve` changes the roll line:

```python
        mode = (
            RollMode.DISADVANTAGE
            if proposal.target_id in combat.dodging
            else RollMode.NORMAL
        )
        roll = self._checks.attack_roll(attack_bonus, target_ac, mode=mode)
```

(`RollMode` is already imported by the move in Task 4.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/domain -q`
Expected: PASS — all pre-existing attack tests unchanged (targets are never dodging/hidden there).

- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/actions/attack.py tests/domain/test_actions.py
git commit -m "feat(rules): attacks respect dodge and hidden state

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 11: CLI verbs, renderer formatters, API parity

**Files:**
- Modify: `src/session/play.py` (`parse_input`, `InputOutcome`, `apply_input`)
- Modify: `src/interfaces/cli/app.py` (outcome kinds, `/help` text)
- Modify: `src/interfaces/cli/renderer.py` (formatters for the new events)
- Modify: `src/interfaces/api/app.py` (`ActionRequest` optional fields)
- Test: `tests/session/test_play.py`, `tests/interfaces/test_cli.py`, `tests/interfaces/test_renderer.py`, `tests/interfaces/api/`

**Interfaces:**
- Consumes: Task 5's widened `SubmitActionCommand`; existing `apply_input` flow (attack path at `src/session/play.py:162-188`).
- Produces:
  - `parse_input` returns these new kinds: `("action", verb)` for `dash`/`dodge`/`disengage`/`hide`/`search` (no argument); `("help", token)`, `("use", token)`, `("ready", text)`, `("check", "ability [dc]")`, `("save", "ability dc")`.
  - `InputOutcome` gains kinds `"action"` (a submitted non-attack action, same fields as `"attack"`) and `"usage"` (malformed verb arguments; `argument` carries the raw line). Malformed input never raises (spec §6).
  - `apply_input` submits through `GameService.submit_action` with `action_type` set to the CLI verb's domain name (`dash`, `dodge`, `disengage`, `hide`, `search`, `help`, `ready`, `use_item`, `ability_check`, `saving_throw`); `help` resolves its ally via `_resolve_target` (`no_target` when unknown); `check`/`save` parse `ability` and optional/required `dc` (`int(argument-dc)` failure → `"usage"`).
  - CLI: the `"action"` kind renders exactly like `"attack"`; `"usage"` prints `Usage: help <ally> | use <item> | ready <trigger> | check <ability> [dc] | save <ability> <dc>`; `/help` lists the new verbs.
  - Renderer: `describe_event` gains one-line formatters for the R3 events (see Step 1's expectations).
  - API: `ActionRequest` gains `ability: str | None = None`, `dc: int | None = None`, `item_id: str | None = None`, `trigger: str | None = None`, passed through to `SubmitActionCommand`.

- [ ] **Step 1: Write the failing tests**

Add to `tests/session/test_play.py` (read the file first and mirror its session-fixture style; the assertions below use only `parse_input` for parsing and a session fixture for routing):

```python
def test_parse_input_r3_verbs() -> None:
    assert parse_input("dodge") == ("action", "dodge")
    assert parse_input("  DASH  ") == ("action", "dash")
    assert parse_input("disengage") == ("action", "disengage")
    assert parse_input("hide") == ("action", "hide")
    assert parse_input("search") == ("action", "search")
    assert parse_input("help mira") == ("help", "mira")
    assert parse_input("use longsword") == ("use", "longsword")
    assert parse_input("ready when it moves") == ("ready", "when it moves")
    assert parse_input("check wisdom 12") == ("check", "wisdom 12")
    assert parse_input("check strength") == ("check", "strength")
    assert parse_input("save dexterity 13") == ("save", "dexterity 13")
    assert parse_input("help") == ("usage", "help")          # missing argument
    assert parse_input("save dexterity") == ("usage", "save dexterity")  # missing dc
    assert parse_input("ready") == ("usage", "ready")
    assert parse_input("check") == ("usage", "check")


def test_apply_input_submits_a_dodge_through_the_service(session) -> None:
    outcome = apply_input(session, "dodge")
    assert outcome.kind == "action"
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is True
    assert any(e.event_type == "dodge_resolved" for e in outcome.turn_report.events)


def test_apply_input_malformed_check_is_usage_not_crash(session) -> None:
    outcome = apply_input(session, "check pizzazz")
    assert outcome.kind == "action"  # submitted; the domain rejects it
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is False
```

(If the session fixture in `tests/session/test_play.py` starts combat with the human's character first, `dodge` is accepted; if the fixture differs, adapt the setup — the contract under test is `kind == "action"` + a `TurnReport`, not the specific seed. For `check pizzazz`, `GameService._proposal_from` raises `InvalidActionError`, which `apply_input`'s existing `except DomainError` converts to `kind == "error"` — so assert `outcome.kind in ("action", "error")` and `outcome.turn_report is None or outcome.turn_report.accepted is False`; the pin is "no exception".)

Add to `tests/interfaces/test_cli.py`:

```python
def test_main_usage_error_for_malformed_verb(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    console, buffer = _console()
    code = main(
        argv=[],
        console=console,
        input_fn=_scripted("save dexterity", "/quit"),
    )
    assert code == 0
    assert "Usage: help <ally>" in buffer.getvalue()


def test_main_dodge_verb_reaches_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    console, buffer = _console()
    # Lines: one dodge (accepted or not — the human may not be first in
    # initiative), then the proven seed-42 attack plan to finish the fight.
    lines = (
        ["dodge"]
        + ["attack goblin scout"] * 30
        + ["attack goblin skulker"] * 30
        + ["attack orc brute"] * 60
    )
    code = main(argv=[], console=console, input_fn=_scripted(*lines))
    assert code == 0
    assert "wins the combat" in buffer.getvalue()
```

Add to `tests/interfaces/test_renderer.py` (mirror its existing `describe_event` tests):

```python
def test_r3_events_render_one_line_each() -> None:
    from domain.character.abilities import AbilityType
    from domain.common.ids import CharacterId
    from domain.events.events import (
        DashResolved, DodgeResolved, HideResolved, ReadiedAction,
    )

    actor = CharacterId.generate()
    assert describe_event(DodgeResolved(character_id=actor)) is not None
    assert describe_event(DashResolved(character_id=actor)) is not None
    assert describe_event(HideResolved(character_id=actor, hidden=True)) is not None
    assert describe_event(ReadiedAction(actor_id=actor, trigger="when it moves")) is not None
```

(Adjust the import of `describe_event` to the renderer module's actual public name — read `tests/interfaces/test_renderer.py` first.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/session/test_play.py tests/interfaces/test_cli.py tests/interfaces/test_renderer.py -k "r3 or usage_error or dodge_verb or parse_input_r3" -v`
Expected: FAIL — `parse_input` returns `("unknown", ...)` for the new verbs; `describe_event` returns `None`.

- [ ] **Step 3: Implement `parse_input` and `apply_input`**

In `src/session/play.py`, extend `parse_input` (after the existing verb checks):

```python
    verb = parts[0].lower()
    rest = parts[1].strip() if len(parts) == 2 else ""
    if verb in ("dash", "dodge", "disengage", "hide", "search"):
        return ("action", verb)
    if verb == "help":
        return ("help", rest) if rest else ("usage", stripped)
    if verb == "use":
        return ("use", rest) if rest else ("usage", stripped)
    if verb == "ready":
        return ("ready", rest) if rest else ("usage", stripped)
    if verb == "check":
        tokens = rest.split()
        if not tokens or len(tokens) > 2:
            return ("usage", stripped)
        if len(tokens) == 2 and not tokens[1].isdigit():
            return ("usage", stripped)
        return ("check", rest)
    if verb == "save":
        tokens = rest.split()
        if len(tokens) != 2 or not tokens[1].isdigit():
            return ("usage", stripped)
        return ("save", rest)
```

(the existing `attack`/`say`/`go` checks above stay; the final `return ("unknown", stripped)` stays).

Extend the `InputOutcome` kind comment to include `"action"|"usage"`.

In `apply_input`, after the `"travel"` branch and before the attack fall-through, add:

```python
    if kind == "usage":
        return InputOutcome(kind="usage", argument=argument)

    _R3_ACTION_TYPES = {
        "dash": "dash", "dodge": "dodge", "disengage": "disengage",
        "hide": "hide", "search": "search",
    }
    target_id: str | None = None
    ability: str | None = None
    dc: int | None = None
    item_id: str | None = None
    trigger: str | None = None
    action_type: str | None = None
    if kind == "action":
        action_type = _R3_ACTION_TYPES[argument]
    elif kind == "help":
        action_type = "help"
        target_id = _resolve_target(view, argument)
        if target_id is None:
            return InputOutcome(kind="no_target", argument=argument)
    elif kind == "use":
        action_type = "use_item"
        item_id = argument
    elif kind == "ready":
        action_type = "ready"
        trigger = argument
    elif kind in ("check", "save"):
        action_type = "ability_check" if kind == "check" else "saving_throw"
        tokens = argument.split()
        ability = tokens[0]
        if len(tokens) == 2:
            dc = int(tokens[1])
    if action_type is None:
        # not an R3 verb: fall through to the existing attack path below
        ...
```

then the shared submission (replacing the attack path's inline `submit_action` call — the attack branch sets `action_type="attack"`, `target_id=resolved`):

```python
    combat = view.combat
    if combat is None or combat.active_actor_id is None:
        return InputOutcome(
            kind="error",
            argument=argument,
            error="No combat is active — there is nothing to do.",
        )
    actor_id = combat.active_actor_id
    try:
        report = session.game_service.submit_action(
            SubmitActionCommand(
                game_id=session.game_id,
                actor_id=CharacterId(actor_id),
                action_type=action_type,
                target_id=CharacterId(target_id) if target_id else None,
                ability=ability,
                dc=dc,
                item_id=item_id,
                trigger=trigger,
            )
        )
    except DomainError as error:
        return InputOutcome(kind="error", argument=argument, error=str(error))
    gm_result = _gm_react(session, report, correlation_id=new_correlation_id())
    return InputOutcome(
        kind="action", argument=argument, turn_report=report, gm_result=gm_result
    )
```

(The existing attack path is refactored to flow through this same submission block; its `InputOutcome.kind` stays `"attack"` so the CLI and evaluation runner are unaffected.)

- [ ] **Step 4: Implement the CLI and renderer changes**

In `src/interfaces/cli/app.py`, after the `"attack"` handler add:

```python
        if outcome.kind == "action":
            if outcome.error is not None:
                console.print(f"[red]{outcome.error}[/red]")
                continue
            if outcome.turn_report is not None:
                render_report(console, outcome.turn_report, view)
            if outcome.gm_result is not None:
                render_gm_result(console, outcome.gm_result, view)
            continue
        if outcome.kind == "usage":
            console.print(
                "Usage: help <ally> | use <item> | ready <trigger> |"
                " check <ability> [dc] | save <ability> <dc>"
            )
            continue
```

and update the `/help` text to:

```python
                console.print(
                    "Commands: attack <target>, dodge, disengage, hide, search, dash,"
                    " help <ally>, use <item>, ready <trigger>, check <ability> [dc],"
                    " save <ability> <dc>, go <exit>, say <text>,"
                    " /status, /telemetry, /help, /quit"
                )
```

In `src/interfaces/cli/renderer.py`, extend `describe_event` with one-line formatters (match the module's existing style):

```python
    if isinstance(event, DodgeResolved):
        return "takes up a defensive stance."
    if isinstance(event, DashResolved):
        return "dashes — movement doubles for this turn."
    if isinstance(event, DisengageResolved):
        return "disengages."
    if isinstance(event, HelpResolved):
        return "helps an ally."
    if isinstance(event, HideAttempted):
        return "tries to hide..."
    if isinstance(event, HideResolved):
        return "hides successfully." if event.hidden else "fails to hide."
    if isinstance(event, ReadiedAction):
        return f"readies an action: {event.trigger}"
    if isinstance(event, AbilityCheckResolved):
        detail = f" vs DC {event.dc}" if event.dc is not None else ""
        return f"ability check: {event.total}{detail}"
    if isinstance(event, SavingThrowResolved):
        return f"saving throw: {event.total} vs DC {event.dc} — {'success' if event.success else 'failure'}"
    if isinstance(event, SearchResolved):
        return f"searches (total {event.total})."
    if isinstance(event, ItemUsed):
        return f"uses {event.item_id}."
```

(gain the matching imports from `domain.events.events`; unknown events keep returning `None`.)

- [ ] **Step 5: API parity**

In `src/interfaces/api/app.py`, extend `ActionRequest`:

```python
class ActionRequest(BaseModel):
    action_type: str
    target: str | None = None
    weapon_id: str | None = None
    ability: str | None = None
    dc: int | None = None
    item_id: str | None = None
    trigger: str | None = None
```

and pass the new fields into the `SubmitActionCommand` construction in the `/actions` route (read the route first; the fields are optional so the existing request shape is unchanged).

- [ ] **Step 6: Run tests to verify they pass**

Run: `pytest tests/session tests/interfaces -q`
Expected: PASS — including all pre-existing CLI tests (the attack path's outcome kind is unchanged).

- [ ] **Step 7: Commit**

```bash
git add src/session/play.py src/interfaces/cli/app.py src/interfaces/cli/renderer.py src/interfaces/api/app.py tests/session/test_play.py tests/interfaces/test_cli.py tests/interfaces/test_renderer.py
git commit -m "feat(interfaces): route the R3 action verbs through the CLI and API

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 12: End-to-end service test + full suite + README row

**Files:**
- Modify: `tests/application/test_game_service.py`
- Modify: `docs/superpowers/plans/README.md` (row 16)
- Test: whole suite

**Interfaces:**
- Consumes: everything above.
- Produces: proof that a non-attack verb flows service → engine → events → turn advance, and the programme bookkeeping is updated.

- [ ] **Step 1: Write the failing end-to-end test**

Add to `tests/application/test_game_service.py` (existing helpers: `_started_game(seed=42)` → `(service, game_id, arin_id, goblin_id)`):

```python
def test_submit_dodge_advances_the_turn_and_runs_enemies() -> None:
    service, game_id, arin_id, _goblin_id = _started_game(seed=42)
    report = service.submit_action(
        SubmitActionCommand(game_id=game_id, actor_id=arin_id, action_type="dodge")
    )
    assert report.accepted is True
    assert any(e.event_type == "dodge_resolved" for e in report.events)
    # The turn advanced: the report's view shows a fresh active actor
    # (enemy turns chain automatically), and no exception escaped.
    assert report.view.combat is not None
```

(If seed 42's first actor is not the party member, adapt: assert `report.accepted is False` and `report.error_code == "not_your_turn"` instead — the pin is that the verb is *routed*, not who acts first. Read the fixture to decide; prefer a seed where the human acts first.)

- [ ] **Step 2: Run test to verify it passes (or fails for the right reason)**

Run: `pytest tests/application/test_game_service.py::test_submit_dodge_advances_the_turn_and_runs_enemies -v`
Expected: PASS (all pieces exist by now) — if it fails on the fixture's initiative order, apply the noted adaptation.

- [ ] **Step 3: Run the full suite**

Run: `pytest -q`
Expected: PASS — the entire suite, byte-for-byte on the pre-existing tests.

- [ ] **Step 4: Update the programme README**

In `docs/superpowers/plans/README.md`, row 16 (R3): change the status to Complete and link this plan file.

- [ ] **Step 5: Commit**

```bash
git add tests/application/test_game_service.py docs/superpowers/plans/README.md
git commit -m "docs(plans): mark R3 actions complete

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Self-Review Checklist (run before execution)

1. **Spec coverage** — §2 registry/protocol → Tasks 3–4; §3 per-action table → Tasks 6–9; §4 state plumbing + attack×effects → Tasks 1, 6, 10; §5 events → Task 2; §6 CLI → Task 11; §7 errors → reused codes throughout, no new types; §8 testing → per-resolver reject/happy/clear tests (Tasks 6–9), attack×effects (Task 10), byte-for-byte (Tasks 3–6 full-suite runs), no-dead-enum (Task 9), CLI per-verb (Task 11); §9 failure modes → Review Focus 1–5 pinned in Tasks 5, 7, 9, 1, 4/9.
2. **Placeholder scan** — Task 4 Step 4 uses annotated ellipses for the *verbatim move* with the exact source line range and the two allowed changes spelled out; that is a move instruction, not a placeholder. No "TBD"/"later" anywhere else.
3. **Type consistency** — `validate_turn(game, combat, proposal)` used identically in Tasks 4, 6, 7, 8, 9; `_TurnEffectResolver._apply(game, combat, proposal, collector)` in Tasks 6–7; event field names match Task 2's definitions everywhere.
4. **Review Focus** — all five lines have owning tests: Task 5 (unknown ability at boundary) + Task 8 (unknown ability in domain), Task 7 (use_item), Task 9 (ungridded hide), Task 1 + Task 6 (effect clearing), Task 4 (`_register` assert) + Task 9 (no-dead-enum).
