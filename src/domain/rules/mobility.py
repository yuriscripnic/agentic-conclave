"""Movement modes and the single speed consult (row 36, design §2.1).

Domain-pure helpers shared by the turn-start movement budget, Dash, and the
grid MoveResolver. The closed ``MOVEMENT_MODES`` token set names the movement
types the 2D grid understands; there is no vertical axis, and every mode
licenses the same 2D MoveResolver rules.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from domain.rules.conditions import effects_for
from domain.rules.effects import (
    active_effects,
    modifiers_for,
    speed_bonus,
    speed_doubled,
)
from domain.space.geometry import distance_ft, line_of_sight
from domain.space.square import Square

if TYPE_CHECKING:
    from domain.character.character import Character
    from domain.combat.state import Combat
    from domain.common.ids import CharacterId

#: Closed movement-mode vocabulary (design §2.1).
MOVEMENT_MODES: frozenset[str] = frozenset({"walk", "fly", "climb", "levitate"})

#: Telekinesis's push distance in feet (design §2.6).
TELEKINESIS_MOVE_FT = 30


def movement_modes(
    combat: Combat,
    character_id: CharacterId,
    *,
    character: Character | None = None,
) -> frozenset[str]:
    """Movement modes available to ``character_id``.

    A character can always walk unless a condition or an active effect sets
    ``speed_zero``; the modes declared by every active effect's modifier row
    are unioned in. When the caller has the ``Character`` at hand, passing
    it lets the condition-derived ``speed_zero`` remove the walk mode too.
    """
    modifiers = modifiers_for(combat, character_id)
    condition_speed_zero = (
        character is not None and effects_for(character).speed_zero
    )
    modes = set(modifiers.movement_modes)
    if not (modifiers.speed_zero or condition_speed_zero):
        modes.add("walk")
    return frozenset(modes)


def effective_speed_ft(combat: Combat, character: Character) -> int:
    """The single speed consult in feet (design §2.1).

    Zero on condition or effect ``speed_zero``. Otherwise walking speed is
    doubled by haste and receives the flat speed bonus; an active ``fly``
    effect contributes its ``ActiveEffect.value`` (the maximum if several),
    doubled and bonused the same way, and the faster of walk and fly wins.
    """
    modifiers = modifiers_for(combat, character.id)
    if effects_for(character).speed_zero or modifiers.speed_zero:
        return 0
    doubled = speed_doubled(combat, character.id)
    bonus = speed_bonus(combat, character.id)
    factor = 2 if doubled else 1
    walk = character.speed_ft * factor + bonus
    fly_values = [
        effect.value
        for effect in active_effects(combat, character.id)
        if effect.kind == "fly"
    ]
    if not fly_values:
        return walk
    fly = max(fly_values) * factor + bonus
    return max(walk, fly)


def blink_return_square(
    combat: Combat,
    origin: Square,
    *,
    diagonal_rule: str = "5_10_5",
) -> Square | None:
    """The square a vanished creature returns to (design §2.1, §2.4).

    The origin itself when it is in bounds, non-wall and unoccupied;
    otherwise the open square within 10 ft minimising
    ``(distance_ft(origin, square), square)``; otherwise the nearest open
    square anywhere; otherwise ``None`` (the creature stays vanished).
    Vanished (ethereal) creatures do not occupy material squares, so their
    own positions never block a return.
    """
    board = combat.board
    if board is None:
        return None
    occupied = {
        square
        for character_id, square in combat.positions.items()
        if character_id not in combat.vanished
    }
    open_squares: list[Square] = []
    for x in range(board.width):
        for y in range(board.height):
            square = Square(x, y)
            if board.is_wall(square) or square in occupied:
                continue
            open_squares.append(square)
    if not open_squares:
        return None
    if origin in open_squares:
        return origin
    distances = {
        square: distance_ft(origin, square, diagonal_rule=diagonal_rule)
        for square in open_squares
    }
    within_ten = [
        square for square in open_squares if distances[square] <= 10
    ]
    pool = within_ten or open_squares
    return min(pool, key=lambda square: (distances[square], square))


def teleport_destination_error(
    combat: Combat,
    actor_id: CharacterId,
    destination: Square,
    *,
    max_range_ft: int,
    requires_sight: bool,
    diagonal_rule: str = "5_10_5",
) -> tuple[str, str] | None:
    """Return ``(reason, error_code)`` for an invalid teleport destination.

    Rules in order (design §2.2): the map and the actor's position exist,
    the destination is in bounds, is not a wall, is unoccupied by another
    character, differs from the actor's current square, is within the
    straight-line range, and has line of sight when the spell requires it.
    """
    board = combat.board
    if board is None:
        return ("a teleport needs a battle map", "invalid_action")
    actor_square = combat.positions.get(actor_id)
    if actor_square is None:
        return ("the caster is not part of this encounter", "invalid_target")
    if not board.in_bounds(destination):
        return ("destination is outside the battle map", "invalid_action")
    if board.is_wall(destination):
        return ("destination is a wall", "invalid_action")
    if any(
        square == destination
        for character_id, square in combat.positions.items()
        if character_id != actor_id
    ):
        return ("destination is occupied", "invalid_target")
    if destination == actor_square:
        return ("destination is your current square", "invalid_action")
    if (
        distance_ft(actor_square, destination, diagonal_rule=diagonal_rule)
        > max_range_ft
    ):
        return ("destination is out of range", "invalid_target")
    if requires_sight and not line_of_sight(board, actor_square, destination):
        return ("no line of sight to destination", "invalid_target")
    return None


def carried_landing_square(
    combat: Combat,
    destination: Square,
    *,
    moving: frozenset[CharacterId],
    diagonal_rule: str = "5_10_5",
) -> Square | None:
    """First free square within 5 ft of ``destination`` in Square sort order.

    The destination itself is treated as occupied by the teleporting caster;
    every id in ``moving`` is treated as vacating its square. A square is
    free when it is in bounds, not a wall, and not occupied by anyone else.
    """
    board = combat.board
    if board is None:
        return None
    occupied = {
        square
        for character_id, square in combat.positions.items()
        if character_id not in moving
    }
    occupied.add(destination)
    candidates: list[Square] = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            x, y = destination.x + dx, destination.y + dy
            if x < 0 or y < 0:
                continue
            candidate = Square(x, y)
            if not board.in_bounds(candidate) or board.is_wall(candidate):
                continue
            if candidate in occupied:
                continue
            if (
                distance_ft(destination, candidate, diagonal_rule=diagonal_rule)
                > 5
            ):
                continue
            candidates.append(candidate)
    if not candidates:
        return None
    return min(candidates)
