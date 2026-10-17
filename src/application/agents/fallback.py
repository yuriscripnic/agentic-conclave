"""The grid-aware deterministic fallback policy (Bridge design §4).

The fallback is the decision loop's last resort (CLAUDE.md §28): after the
model's bounded attempts are spent it still proposes exactly one action —

- target: the nearest living opponent by distance, ties by id order;
- cast: a prepared damage cantrip of a caster with one in range;
- attack: when the foe is within melee reach of the shipped arsenal;
- move: one greedy step toward the foe when nothing closer is possible.

Like every agent decision it only PROPOSES: the service submits it through
`submit_action`, where the rules engine stays the sole authority for reach,
line of sight, occupancy, movement cost, slots, and action economy (§2.1).

Reach note: the GameView carries no weapon data (the perception brief stays
minimal under §20), so the "within reach" test uses the shipped melee
arsenal's 5 ft range. A longer-reaching weapon only means the fallback
closes distance a little longer than strictly necessary — legal,
deterministic, and the engine still validates the real weapon range.
"""

from __future__ import annotations

from dataclasses import dataclass

from application.agents.character_agent import AgentDecision
from application.agents.perception import (
    AgentNotInCombatError,
    _actor_view,
    _opponents_of,
    _positions_of,
)
from application.views import BattleMapView, CharacterView, GameView
from domain.common.ids import CharacterId
from domain.rules.actions import AttackProposal, MoveProposal, SpellCastProposal
from domain.rules.errors import UnknownRuleEntry
from domain.rules.ruleset import Ruleset
from domain.rules.spells import SpellData
from domain.space.geometry import distance_ft
from domain.space.square import Square

#: The fallback's melee-reach stand-in (see module docstring): every shipped
#: weapon row is a 5 ft melee weapon, so adjacency means "in reach".
_FALLBACK_REACH_FT = 5

#: Cantrip effects the fallback casts: single-target damage. Area effects
#: (origin/direction), heals, buffs, conditions, and utility never are.
_FALLBACK_CANTRIP_EFFECTS = frozenset(
    {"spell_attack_damage", "save_damage", "auto_damage"}
)

_DEFAULT_DIAGONAL_RULE = "5_10_5"


def _map_view(view: GameView) -> BattleMapView | None:
    return view.combat.map if view.combat is not None else None


def _diagonal_rule(ruleset: Ruleset | None) -> str:
    return ruleset.diagonal_rule if ruleset is not None else _DEFAULT_DIAGONAL_RULE


@dataclass(frozen=True)
class _FallbackContext:
    """The one lookup pass (spec §2.4): self view, opponents, positions, and
    the ruleset's diagonal rule, derived once and shared by the ranking and
    the proposal instead of re-derived per call."""

    self_view: CharacterView
    opponents: list[CharacterView]
    positions: dict[str, tuple[int, int]]
    self_square: Square | None
    diagonal: str


def _context(
    view: GameView, actor_id: str, ruleset: Ruleset | None
) -> _FallbackContext:
    """Derive the fallback's whole view of the actor in one pass.

    The lookups are perception's own module helpers — the fallback never
    re-implements them."""
    self_view = _actor_view(view, actor_id)
    if self_view is None:
        raise AgentNotInCombatError(f"character {actor_id} is not part of this game")
    positions = _positions_of(view)
    self_square = Square(*positions[actor_id]) if actor_id in positions else None
    return _FallbackContext(
        self_view=self_view,
        opponents=_opponents_of(view, self_view),
        positions=positions,
        self_square=self_square,
        diagonal=_diagonal_rule(ruleset),
    )


def _nearest_opponent_id(context: _FallbackContext) -> str | None:
    """The nearest living opponent by distance, ties broken by id order.

    A down-but-not-dead opponent (0 hp, dying or stabilized) is still a legal
    attack target, so only confirmed death removes one from consideration
    (R5 final review — otherwise the fallback stalls an all-down fight).
    Off-board pairs (either side unpositioned) have no distance and sort
    last; among themselves id order decides.
    """
    ranked: list[tuple[float, str]] = []
    for opponent in context.opponents:
        if opponent.is_dead:
            continue
        feet: float = float("inf")
        own = context.positions.get(opponent.id)
        if context.self_square is not None and own is not None:
            feet = distance_ft(
                context.self_square, Square(*own), diagonal_rule=context.diagonal
            )
        ranked.append((feet, opponent.id))
    if not ranked:
        return None
    return min(ranked)[1]


def nearest_target(
    view: GameView, actor_id: str, ruleset: Ruleset | None
) -> str | None:
    """The nearest living opponent by distance, ties broken by id order."""
    return _nearest_opponent_id(_context(view, actor_id, ruleset))


def _fallback_cantrip(
    self_view: CharacterView, ruleset: Ruleset | None, distance_ft_value: int | None
) -> SpellData | None:
    """The first (by spell id) prepared damage cantrip that reaches the target.

    The caster gate mirrors the engine's own: a class the ruleset calls a
    full caster — a spell-less fighter never casts. Rows the ruleset does
    not know (a view list is data, not rules) are skipped, never fatal.
    """
    if (
        ruleset is None
        or distance_ft_value is None
        or self_view.character_class is None
    ):
        return None
    try:
        class_data = ruleset.character_class(self_view.character_class)
    except UnknownRuleEntry:
        return None
    if class_data.caster_type != "full":
        return None
    for spell_id in sorted(self_view.prepared_spells):
        try:
            spell = ruleset.spell(spell_id)
        except UnknownRuleEntry:
            continue
        if (
            spell.level == 0
            and not spell.is_deferred
            and spell.effect in _FALLBACK_CANTRIP_EFFECTS
            and spell.range_ft >= distance_ft_value
        ):
            return spell
    return None


def _greedy_step(
    view: GameView, actor_id: str, self_square: Square, target_square: Square, diagonal: str
) -> Square | None:
    """The neighbour square that shrinks the distance most, or None.

    Candidates are the eight adjacent squares, filtered to on-board,
    wall-free, and unoccupied (any positioned combatant blocks, the mover's
    own square excepted). Ties resolve by (x, y) — fully deterministic. The
    engine re-validates bounds, walls, occupancy, and the movement cost.
    """
    map_view = _map_view(view)
    if map_view is None:
        return None
    positions = map_view.positions
    walls = set(map_view.walls)
    current = distance_ft(self_square, target_square, diagonal_rule=diagonal)
    best: tuple[int, int, int] | None = None
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            candidate = Square(self_square.x + dx, self_square.y + dy)
            if not (
                0 <= candidate.x < map_view.width
                and 0 <= candidate.y < map_view.height
            ):
                continue
            if (candidate.x, candidate.y) in walls:
                continue
            if any(
                occupant != actor_id and square == (candidate.x, candidate.y)
                for occupant, square in positions.items()
            ):
                continue
            feet = distance_ft(candidate, target_square, diagonal_rule=diagonal)
            if feet < current and (
                best is None or (feet, candidate.x, candidate.y) < best
            ):
                best = (feet, candidate.x, candidate.y)
    if best is None:
        return None
    return Square(best[1], best[2])


def deterministic_fallback(
    view: GameView, actor_id: str, ruleset: Ruleset | None
) -> AgentDecision | None:
    """One deterministic proposal for a turn the model could not decide.

    None means no living opponent exists — the caller yields the turn
    rather than spinning on this actor (CLAUDE.md §28).
    """
    context = _context(view, actor_id, ruleset)
    target_id = _nearest_opponent_id(context)
    if target_id is None:
        return None
    brief = next(
        opponent
        for opponent in context.opponents
        if opponent.id == target_id
    )
    actor = CharacterId(actor_id)
    target = CharacterId(target_id)

    target_square = (
        Square(*context.positions[target_id])
        if target_id in context.positions
        else None
    )
    distance: int | None = None
    if context.self_square is not None and target_square is not None:
        distance = distance_ft(
            context.self_square, target_square, diagonal_rule=context.diagonal
        )

    cantrip = _fallback_cantrip(context.self_view, ruleset, distance)
    if cantrip is not None:
        return AgentDecision(
            proposal=SpellCastProposal(
                actor_id=actor,
                spell_id=cantrip.spell_id,
                slot_level=0,  # a cantrip takes no slot
                target_id=target,
            ),
            public_message=f"I cast {cantrip.name} at {brief.name}.",
        )
    if distance is not None and distance <= _FALLBACK_REACH_FT:
        return AgentDecision(
            proposal=AttackProposal(actor_id=actor, target_id=target),
            public_message=f"I strike {brief.name}.",
        )
    if context.self_square is not None and target_square is not None:
        step = _greedy_step(
            view,
            actor_id,
            context.self_square,
            target_square,
            context.diagonal,
        )
        if step is not None:
            return AgentDecision(
                proposal=MoveProposal(actor_id=actor, square=step),
                public_message=f"I move toward {brief.name}.",
            )
    # No cantrip, no reach, no closing step: the plain attack stands. The
    # engine rejects what is illegal (an unarmed caster out of reach, say)
    # and the caller yields the turn — deterministic to the end (§4).
    return AgentDecision(
        proposal=AttackProposal(actor_id=actor, target_id=target),
        public_message=f"I strike {brief.name}.",
    )
