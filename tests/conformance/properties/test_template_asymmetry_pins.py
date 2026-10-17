# tests/conformance/properties/test_template_asymmetry_pins.py
"""The R9 Task 4 unpinned template corners, now pinned (R10 spec §4).

Two shipped geometries were left ambiguous by R9 and are pinned here as
documented behavior rather than hidden in a docstring:
- even line widths bias one square toward negative (odd widths center);
- a wall on the origin square excludes it from its own sphere but not from
  its own cube (the cube's anchor is the origin corner, not a path).
"""

from __future__ import annotations

from domain.space.board import Board
from domain.space.square import Square
from domain.space.templates import template_squares

# --- even line widths -------------------------------------------------------------


def test_even_line_widths_square_counts() -> None:
    """A line is width/5 squares wide; an odd width centers on the ray, an
    even width biases one square toward negative (the shipped rule, R9
    Task 4). The count is length x width either way."""
    board = Board(10, 10)
    origin = Square(2, 5)
    target = Square(9, 5)  # ray east along y=5; 30 ft = 6 squares long

    # Width 10 ft = 2 squares: y in {4, 5} — biased low, not {5, 6}.
    two_wide = set(template_squares(board, origin, "line(30,10)", target, None))
    assert two_wide == {Square(x, y) for x in range(2, 8) for y in (4, 5)}
    assert len(two_wide) == 12  # 6 long x 2 wide

    # Width 20 ft = 4 squares: y in {3, 4, 5, 6} — still biased low.
    four_wide = set(template_squares(board, origin, "line(30,20)", target, None))
    assert four_wide == {Square(x, y) for x in range(2, 8) for y in (3, 4, 5, 6)}
    assert len(four_wide) == 24  # 6 long x 4 wide

    # The odd width (already pinned in the grid module) centers: 3 wide.
    odd = set(template_squares(board, origin, "line(30,15)", target, None))
    assert odd == {Square(x, y) for x in range(2, 8) for y in (4, 5, 6)}
    assert len(odd) == 18  # 6 long x 3 wide


# --- origin-walled sphere vs cube ---------------------------------------------------


def test_origin_walled_sphere_vs_cube_exclusion_sets() -> None:
    """A wall ON the origin square: the sphere excludes the origin (no line
    of effect to its own square) while the cube includes it (the anchor is
    the origin corner, not a path from the origin) — the shipped
    asymmetry, R9 Task 4."""
    wall = Square(5, 5)
    board = Board(10, 10, walls=frozenset({wall}))
    origin = wall  # the caster stands in a wall square (the pinned corner)

    # Sphere: every candidate square's center-line from the origin's center
    # crosses the walled origin cell, so the whole template empties — the
    # origin included (no line of effect to its own square).
    sphere = set(template_squares(board, origin, "sphere(10)", origin, None))
    assert sphere == set()

    # Cube: the same wall blocks every center-line, but the anchor rule
    # appends the origin square AFTER the line-of-effect filter — so the
    # shipped cube is the origin square alone.
    cube = set(template_squares(board, origin, "cube(15)", Square(9, 5), None))
    assert cube == {wall}
