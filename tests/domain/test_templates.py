"""AoE template tests: sphere, cube, line, cone on a hand-built board (R9 spec §5)."""

import pytest

from domain.common.errors import ValidationError
from domain.space.board import Board
from domain.space.square import Square
from domain.space.templates import template_squares

WALL = Square(5, 2)  # a wall square on the 10x10 board


def board() -> Board:
    return Board(width=10, height=10)


def board_with_wall() -> Board:
    return Board(width=10, height=10, walls=frozenset({WALL}))


def test_empty_spec_yields_no_squares() -> None:
    assert template_squares(board(), Square(5, 5), "", Square(5, 5), None) == ()


def test_unknown_spec_is_rejected() -> None:
    with pytest.raises(ValidationError):
        template_squares(board(), Square(5, 5), "oval(10)", Square(5, 5), None)


def test_malformed_spec_is_rejected() -> None:
    with pytest.raises(ValidationError):
        template_squares(board(), Square(5, 5), "sphere", Square(5, 5), None)
    with pytest.raises(ValidationError):
        template_squares(board(), Square(5, 5), "sphere()", Square(5, 5), None)
    with pytest.raises(ValidationError):
        template_squares(board(), Square(5, 5), "sphere(abc)", Square(5, 5), None)
    with pytest.raises(ValidationError):
        template_squares(board(), Square(5, 5), "sphere(-5)", Square(5, 5), None)
    with pytest.raises(ValidationError):
        template_squares(board(), Square(5, 5), "line(30)", Square(5, 5), None)


def test_sphere_radius_includes_and_excludes() -> None:
    origin = Square(5, 5)
    squares = set(template_squares(board(), origin, "sphere(10)", origin, None))
    assert Square(5, 7) in squares  # 10 ft away
    assert Square(5, 8) not in squares  # 15 ft


def test_sphere_includes_the_origin_square() -> None:
    origin = Square(5, 5)
    assert origin in set(template_squares(board(), origin, "sphere(10)", origin, None))


def test_sphere_is_clipped_to_the_board() -> None:
    origin = Square(0, 0)
    squares = set(template_squares(board(), origin, "sphere(10)", origin, None))
    assert squares <= {Square(x, y) for x in range(10) for y in range(10)}
    assert Square(1, 1) in squares  # the first diagonal costs 5, so 10 ft
    assert Square(2, 2) not in squares  # two diagonals = 15 ft


def test_walls_block_line_of_effect() -> None:
    squares = set(
        template_squares(board_with_wall(), Square(2, 2), "sphere(15)", Square(2, 2), None)
    )
    assert Square(5, 2) not in squares  # the wall square itself: no line of effect
    assert Square(4, 2) in squares  # the square before the wall is affected


def test_line_extends_toward_target() -> None:
    squares = set(template_squares(board(), Square(2, 5), "line(30,5)", Square(9, 5), None))
    assert Square(4, 5) in squares and Square(2, 4) not in squares


def test_line_width_is_symmetric_around_the_ray() -> None:
    # Ray east along y=5, width 5 ft -> one square wide: only y=5.
    squares = set(template_squares(board(), Square(2, 5), "line(30,5)", Square(9, 5), None))
    assert squares == {Square(x, 5) for x in range(2, 8)}  # 30 ft = 6 squares


def test_cube_anchors_toward_target() -> None:
    squares = set(template_squares(board(), Square(2, 5), "cube(15)", Square(9, 5), None))
    assert Square(3, 5) in squares and Square(1, 5) not in squares


def test_cube_overhanging_the_low_edge_is_clipped() -> None:
    # Anchored west/north of (1, 1), the 3x3 block would start at (-1, -1):
    # it must clip, not raise on Square's non-negative invariant.
    squares = template_squares(board(), Square(1, 1), "cube(15)", Square(0, 0), None)
    assert set(squares) == {Square(x, y) for x in range(0, 2) for y in range(0, 2)}


def test_cube_extends_east_and_south_from_the_anchor() -> None:
    # Target east of the origin: the anchor corner is the origin's own
    # top-left corner, so the 15-ft cube covers x=2..4, y=5..7.
    squares = set(template_squares(board(), Square(2, 5), "cube(15)", Square(9, 5), None))
    assert squares == {Square(x, y) for x in range(2, 5) for y in range(5, 8)}


def test_cube_includes_the_origin_square() -> None:
    origin = Square(2, 5)
    assert origin in set(template_squares(board(), origin, "cube(15)", Square(9, 5), None))


def test_cube_anchored_at_a_walled_origin_still_includes_it() -> None:
    # The anchor is the origin corner, not a path from the origin: a wall on
    # the origin square does not remove the origin square from its own cube.
    origin = WALL
    squares = set(template_squares(board_with_wall(), origin, "cube(15)", Square(9, 5), None))
    assert origin in squares


def test_cone_extends_east_within_45_degrees() -> None:
    squares = set(template_squares(board(), Square(2, 5), "cone(15)", Square(9, 5), "e"))
    assert Square(4, 5) in squares  # dead ahead
    assert Square(4, 4) in squares  # within the 45-degree flank
    assert Square(4, 3) in squares  # exactly 45 degrees: a tie, included
    assert Square(4, 6) in squares and Square(4, 7) in squares
    assert Square(2, 3) not in squares  # perpendicular to the ray
    assert Square(5, 8) not in squares  # 20 ft, beyond the 15-ft range


def test_cone_requires_a_direction() -> None:
    with pytest.raises(ValidationError):
        template_squares(board(), Square(2, 5), "cone(15)", Square(9, 5), None)
    with pytest.raises(ValidationError):
        template_squares(board(), Square(2, 5), "cone(15)", Square(9, 5), "ne")


def test_cone_excludes_squares_behind_the_origin() -> None:
    squares = set(template_squares(board(), Square(2, 5), "cone(15)", Square(9, 5), "e"))
    assert Square(1, 5) not in squares  # directly behind the origin
    assert Square(0, 4) not in squares  # behind and off the ray


def test_result_is_sorted_and_deduplicated() -> None:
    result = template_squares(board(), Square(2, 5), "cube(15)", Square(9, 5), None)
    assert result == tuple(sorted(set(result)))


def test_out_of_bounds_target_is_rejected() -> None:
    with pytest.raises(ValidationError):
        template_squares(board(), Square(2, 5), "sphere(10)", Square(99, 5), None)


def test_line_overhanging_the_low_edge_is_clipped() -> None:
    # Width 5 around a ray along the top row would extend to y=-1: clip.
    squares = set(template_squares(board(), Square(0, 0), "line(10,5)", Square(2, 0), None))
    assert squares == {Square(x, 0) for x in range(0, 2)}


def test_cylinder_template_matches_sphere_disc_squares() -> None:
    origin = Square(5, 5)
    for radius in (10, 20):
        cylinder = template_squares(
            board(), origin, f"cylinder({radius})", origin, None
        )
        sphere = template_squares(board(), origin, f"sphere({radius})", origin, None)
        assert cylinder == sphere


def test_cylinder_excludes_squares_without_line_of_effect() -> None:
    squares = set(
        template_squares(
            board_with_wall(), Square(2, 2), "cylinder(15)", Square(2, 2), None
        )
    )
    assert Square(5, 2) not in squares  # the wall square itself: no line of effect
    assert Square(4, 2) in squares  # the square before the wall is affected
