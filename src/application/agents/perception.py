"""The information-asymmetry boundary (CLAUDE.md §20): perception by field selection."""

from __future__ import annotations

from dataclasses import dataclass

from application.views import CharacterView, GameView
from domain.space.geometry import distance_ft
from domain.space.square import Square

# The closed set of conditions a reasonable observer can see on another
# combatant (Bridge design §2). Hidden-state conditions (poisoned, blinded,
# frightened, ...) and any future condition added to the domain NEVER appear
# in an opponent brief; own conditions stay fully visible via self_view.
OBSERVABLE_CONDITIONS: frozenset[str] = frozenset(
    {
        "paralyzed",
        "prone",
        "restrained",
        "unconscious",
        "stunned",
        "grappled",
        "petrified",
    }
)


class AgentNotInCombatError(RuntimeError):
    """Raised when the actor is not the active combatant in a running combat."""


@dataclass(frozen=True)
class OpponentBrief:
    """What an agent may know about an opponent: identity, standing, position,
    and what an observer can see — never HP/AC, spell state, or hidden
    conditions."""

    id: str
    name: str
    is_defeated: bool
    square: Square | None = None
    distance_ft: int | None = None
    observable_conditions: tuple[str, ...] = ()


@dataclass(frozen=True)
class AgentPerception:
    round_number: int
    active_actor_id: str
    self_view: CharacterView
    opponents: tuple[OpponentBrief, ...]
    initiative_order: tuple[str, ...]
    location: str | None = None
    # Own spell readiness only (§20): opponents' slots and prepared lists
    # are never projected into a brief.
    prepared_spells: tuple[str, ...] = ()
    spell_slots_remaining: tuple[int, ...] = ()
    self_square: Square | None = None


def _find(characters: list[CharacterView], actor_id: str) -> CharacterView | None:
    for character in characters:
        if character.id == actor_id:
            return character
    return None


def _actor_view(view: GameView, actor_id: str) -> CharacterView | None:
    """The actor's own view, party side or enemy side alike."""
    return _find(view.party, actor_id) or _find(view.enemies, actor_id)


def _opponents_of(view: GameView, self_view: CharacterView) -> list[CharacterView]:
    is_party = any(character.id == self_view.id for character in view.party)
    return view.enemies if is_party else view.party


def _positions_of(view: GameView) -> dict[str, tuple[int, int]]:
    combat = view.combat
    if combat is None or combat.map is None:
        return {}
    return combat.map.positions


def _observable(conditions: list[str]) -> tuple[str, ...]:
    """Visible conditions only, in a deterministic (sorted) order."""
    return tuple(
        sorted(
            condition
            for condition in conditions
            if condition in OBSERVABLE_CONDITIONS
        )
    )


def _brief(
    character: CharacterView,
    positions: dict[str, tuple[int, int]],
    self_square: Square | None,
    diagonal_rule: str,
) -> OpponentBrief:
    square: Square | None = None
    feet: int | None = None
    own = positions.get(character.id)
    if own is not None:
        square = Square(*own)
        if self_square is not None:
            feet = distance_ft(
                self_square, square, diagonal_rule=diagonal_rule
            )
    return OpponentBrief(
        id=character.id,
        name=character.name,
        is_defeated=character.is_defeated,
        square=square,
        distance_ft=feet,
        observable_conditions=_observable(character.conditions),
    )


def build_perception(
    view: GameView,
    actor_id: str,
    *,
    diagonal_rule: str = "5_10_5",
    require_active: bool = True,
) -> AgentPerception:
    """Project the actor's slice of the GameView: identity, position, own spell
    readiness, and observable opponent state — nothing hidden (§20).

    ``diagonal_rule`` is the active ruleset's grid cost model (R2): opponent
    distances must match the engine's movement/reach arithmetic, so the caller
    threads the rule it configured the engine with (spec §2.1).

    ``require_active=False`` builds the slice for a reacting combatant who is
    not the active actor (an opportunity attack happens on someone else's
    turn; reaction-economy §2.6)."""
    if view.combat is None or view.combat.active_actor_id is None:
        raise AgentNotInCombatError(f"character {actor_id} has no active combat turn")
    if require_active and view.combat.active_actor_id != actor_id:
        raise AgentNotInCombatError(
            f"character {actor_id} is not the active combatant "
            f"(active: {view.combat.active_actor_id})"
        )
    self_view = _actor_view(view, actor_id)
    if self_view is None:
        raise AgentNotInCombatError(f"character {actor_id} is not part of this game")

    positions = _positions_of(view)
    self_square: Square | None = None
    own = positions.get(actor_id)
    if own is not None:
        self_square = Square(*own)
    opponents = tuple(
        _brief(character, positions, self_square, diagonal_rule)
        for character in _opponents_of(view, self_view)
    )
    initiative_order = tuple(entry.name for entry in view.combat.initiative_order)
    return AgentPerception(
        round_number=view.combat.round_number,
        active_actor_id=view.combat.active_actor_id,
        self_view=self_view,
        opponents=opponents,
        initiative_order=initiative_order,
        prepared_spells=self_view.prepared_spells,
        spell_slots_remaining=self_view.spell_slots,
        self_square=self_square,
    )
