"""AoE template squares: deterministic spell area geometry (R9 spec section 5).

Templates are computed from square **centers**, never corners: a template
square is affected when its center satisfies the shape rule and the
center-to-origin segment crosses no wall (line of effect).  The wall test
is ``_cell_blocks``' center-line rule: a wall blocks when the segment
overlaps the wall cell with positive length, and only a single contact at
one of the cell's four corner points is exempt (R1's corner-touch rule) --
so a wall between the centers blocks the spell unless the segment merely
grazes a wall corner.

Shapes:
- ``sphere(radius_ft)``: every square whose center distance from the origin
  is <= radius, in line of effect.
- ``cylinder(radius_ft)``: every square within radius of the origin's column,
  in line of effect.  The grid is 2D, so this is sphere's disc with no
  vertical extension (SRD cylinder height is a documented deviation).
- ``cube(side_ft)``: the side/5 x side/5 block anchored at the origin corner
  chosen toward the target (each axis independently).  The anchor is the
  origin corner, not a path from the origin, so the origin square belongs to
  its own cube even when a wall sits on it.
- ``line(len_ft, width_ft)``: len/5 squares along the ray's primary axis
  toward the target; width/5 squares perpendicular, symmetric around the ray
  (odd widths centered; even widths biased one square toward negative).
- ``cone(range_ft)``: squares within range whose center lies within +-45
  degrees of the direction ray (``direction`` in n/e/s/w); ties (exactly 45
  degrees) are included.

Distances use the 5_10_5 diagonal rule, R1's default (``Board`` carries no
diagonal-rule parameter of its own).
"""

from __future__ import annotations

import re

from domain.common.errors import ValidationError
from domain.space.board import Board
from domain.space.geometry import _cell_blocks, distance_ft
from domain.space.square import Square

DEFAULT_DIAGONAL_RULE = "5_10_5"

_SPEC_PATTERN = re.compile(r"^(sphere|cube|cylinder|line|cone)\((\d+)(?:,\s*(\d+))?\)$")

_ARGUMENT_COUNTS = {"sphere": 1, "cylinder": 1, "cube": 1, "cone": 1, "line": 2}

_DIRECTIONS: dict[str, tuple[int, int]] = {
    "n": (0, -1),
    "e": (1, 0),
    "s": (0, 1),
    "w": (-1, 0),
}

#: The direction tokens a cone template accepts (public for resolver checks).
CONE_DIRECTIONS = frozenset(_DIRECTIONS)


def _parse(spec: str) -> tuple[str, tuple[int, ...]]:
    """Split an ``aoe`` string into a shape name and its numeric parameters."""
    if spec == "":
        return "", ()
    match = _SPEC_PATTERN.match(spec)
    if match is None:
        raise ValidationError(f"unknown AoE template {spec!r}")
    shape = match.group(1)
    numbers = tuple(int(group) for group in match.groups()[1:] if group is not None)
    expected = _ARGUMENT_COUNTS[shape]
    if len(numbers) != expected:
        raise ValidationError(f"AoE template {spec!r} takes {expected} argument(s)")
    if any(number <= 0 for number in numbers):
        raise ValidationError(f"AoE template {spec!r} needs positive arguments")
    return shape, numbers


def _in_bounds_squares(board: Board) -> tuple[Square, ...]:
    """Every in-bounds square, in ``Square`` sort order."""
    return tuple(Square(x, y) for y in range(board.height) for x in range(board.width))


def _point_inside(cell: Square, point: tuple[float, float]) -> bool:
    """Whether a point lies strictly inside a wall cell (not on its border)."""
    px, py = point
    return cell.x < px < cell.x + 1 and cell.y < py < cell.y + 1


def _has_line_of_effect(board: Board, origin: Square, square: Square) -> bool:
    """Line of effect from the origin to a template square (walls exclude)."""
    p1 = (origin.x + 0.5, origin.y + 0.5)
    p2 = (square.x + 0.5, square.y + 0.5)
    if origin == square:
        # A degenerate path is blocked only by a wall on the square itself.
        return not any(_point_inside(wall, p1) for wall in board.walls)
    return not any(_cell_blocks(wall, p1, p2) for wall in board.walls)


def _sphere(board: Board, origin: Square, radius_ft: int, diagonal_rule: str) -> list[Square]:
    return [
        square
        for square in _in_bounds_squares(board)
        if distance_ft(origin, square, diagonal_rule=diagonal_rule) <= radius_ft
        and _has_line_of_effect(board, origin, square)
    ]


def _cube(board: Board, origin: Square, side_ft: int, target: Square) -> list[Square]:
    side = max(1, side_ft // 5)
    # Anchor corner toward the target, each axis independently.  Coordinates
    # are clipped numerically before Square() so edge overhang drops off
    # instead of tripping Square's non-negative invariant.
    ax = origin.x if target.x >= origin.x else origin.x - side + 1
    ay = origin.y if target.y >= origin.y else origin.y - side + 1
    xs = [v for v in range(ax, ax + side) if 0 <= v < board.width]
    ys = [v for v in range(ay, ay + side) if 0 <= v < board.height]
    return [Square(x, y) for y in ys for x in xs]


def _line(
    board: Board, origin: Square, length_ft: int, width_ft: int, target: Square
) -> list[Square]:
    length = max(1, length_ft // 5)
    width = max(1, width_ft // 5)
    dx = target.x - origin.x
    dy = target.y - origin.y
    # The ray's primary axis carries the length; the perpendicular axis is
    # symmetric around the ray (odd widths centered, even biased low).
    if abs(dx) >= abs(dy):
        along_sign = 1 if dx >= 0 else -1
        along_axis, perp_axis = 0, 1
    else:
        along_sign = 1 if dy >= 0 else -1
        along_axis, perp_axis = 1, 0
    # Offsets start at -(width // 2) and run exactly width squares: odd
    # widths center on the ray, even widths bias one square toward negative.
    low = -(width // 2)
    squares: list[Square] = []
    for index in range(length):
        along = along_sign * index
        for perp in range(low, low + width):
            coords = [origin.x, origin.y]
            coords[along_axis] += along
            coords[perp_axis] += perp
            # Clip numerically: Square rejects negative coordinates, and a
            # template overhanging the board's low edge must drop off.
            if not 0 <= coords[0] < board.width or not 0 <= coords[1] < board.height:
                continue
            squares.append(Square(coords[0], coords[1]))
    return squares


def _cone(
    board: Board,
    origin: Square,
    range_ft: int,
    direction: str | None,
    diagonal_rule: str,
) -> list[Square]:
    if direction not in _DIRECTIONS:
        raise ValidationError(
            f"cone template needs a direction in {sorted(_DIRECTIONS)}, got {direction!r}"
        )
    vx, vy = _DIRECTIONS[direction]
    squares: list[Square] = []
    for square in _in_bounds_squares(board):
        if distance_ft(origin, square, diagonal_rule=diagonal_rule) > range_ft:
            continue
        ox = square.x - origin.x
        oy = square.y - origin.y
        # Within +-45 degrees of the ray: the projection on the ray axis must
        # be non-negative and dominate the perpendicular one.  Ties included.
        along = ox * vx + oy * vy
        across = abs(ox * vy - oy * vx)
        if along < 0 or across > along:
            continue
        squares.append(square)
    return squares


def template_squares(
    board: Board,
    origin: Square,
    spec: str,
    target: Square,
    direction: str | None,
) -> tuple[Square, ...]:
    """The deterministic square set of an ``aoe`` template (R9 spec section 5).

    Parses ``""`` (empty), ``sphere(radius_ft)``, ``cylinder(radius_ft)``,
    ``cube(side_ft)``, ``line(len_ft, width_ft)`` and ``cone(range_ft)``.
    Returns every in-bounds square satisfying the shape rule that has line
    of effect from ``origin``, sorted and de-duplicated.  Unknown or malformed
    specs and a missing/unknown cone direction raise ``ValidationError``.
    """
    if not board.in_bounds(origin):
        raise ValidationError(f"origin square {origin} is outside the board")
    if not board.in_bounds(target):
        raise ValidationError(f"target square {target} is outside the board")
    shape, numbers = _parse(spec)
    if shape == "":
        return ()
    diagonal_rule = DEFAULT_DIAGONAL_RULE
    if shape == "sphere":
        squares = _sphere(board, origin, numbers[0], diagonal_rule)
    elif shape == "cylinder":
        # A 2D grid represents a cylinder as its horizontal disc: the same
        # squares as a sphere of the same radius (no vertical extension).
        squares = _sphere(board, origin, numbers[0], diagonal_rule)
    elif shape == "cube":
        squares = _cube(board, origin, numbers[0], target)
    elif shape == "line":
        squares = _line(board, origin, numbers[0], numbers[1], target)
    else:
        squares = _cone(board, origin, numbers[0], direction, diagonal_rule)
    squares = [s for s in squares if _has_line_of_effect(board, origin, s)]
    if shape == "cube":
        # The anchor is the origin corner, not a path from the origin: the
        # origin square is part of its own cube even when a wall sits on it.
        squares.append(origin)
    return tuple(sorted(set(squares)))
