# tests/conformance/test_grid_conformance.py
"""R1 grid conformance: the battle map plays by the SRD 5.2 grid rules.

Every case is a rulebook play through the public entry points (Board,
geometry, template_squares, CombatEngine) with seeded dice and golden values
transcribed from SRD 5.2 (CC-BY-4.0) — never echoed from the implementation.
"""

from __future__ import annotations

from conformance._helpers import (
    fighter as _fighter,
)
from conformance._helpers import (
    game as _game,
)
from conformance._helpers import (
    goblin as _goblin,
)
from conformance._helpers import (
    pike as _pike,
)
from conformance._helpers import (
    seat_first as _seat_first,
)
from conformance._helpers import (
    seed_with_rolls as _seed_with_rolls,
)
from domain.character.weapon import Weapon
from domain.combat.engine import CombatEngine
from domain.events.collector import EventCollector
from domain.rules.actions import AttackProposal
from domain.rules.dice import DiceRoller
from domain.space.board import Board, CoverLevel, Spawns
from domain.space.geometry import distance_ft, line_of_sight
from domain.space.square import Square
from domain.space.templates import template_squares


def _fight(
    seed: int,
    board: Board,
    party_square: Square,
    enemy_square: Square,
    weapon: Weapon | None = None,
):
    """A fighter and a goblin on a board, the fighter seated first."""
    fighter = _fighter(weapon)
    goblin = _goblin()
    game = _game(fighter, goblin)
    engine = CombatEngine(DiceRoller(seed=seed))
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
        board=board,
        spawns=Spawns(party=(party_square,), enemies=(enemy_square,)),
    )
    _seat_first(combat, game, fighter.id)
    return game, engine, combat, collector, fighter, goblin


# --- the diagonal rule -------------------------------------------------------


def test_diagonal_rule_is_5_10_5() -> None:
    """SRD 5.2, ch. 8 "Using a Square Grid": every second diagonal square
    costs an extra 5 feet — 5, 10, 5, 10, ... along a diagonal path."""
    origin = Square(0, 0)
    # A long pure-diagonal path: seven diagonal steps cost 5+10+5+10+5+10+5.
    assert distance_ft(origin, Square(7, 7)) == 50
    # The alternation is per-path, not per-step parity of the coordinates:
    # one diagonal then straights.
    assert distance_ft(origin, Square(3, 1)) == 15  # 5 (diagonal) + 10 (straight)
    assert distance_ft(origin, Square(4, 2)) == 25  # 15 (two diagonals) + 10
    assert distance_ft(origin, Square(20, 0)) == 100  # straight only
    # The 5-10-5 alternation counts the path's diagonals in one measurement:
    # seven diagonal steps cost 5+10+5+10+5+10+5 = 50, not 7 x 5 = 35.
    assert distance_ft(origin, Square(7, 7)) != 7 * 5


# --- cover through a real attack ---------------------------------------------


def test_cover_adds_two_and_half_adds_five_through_a_real_attack() -> None:
    """SRD 5.2 cover table: half cover +2 AC, three-quarters cover +5 AC,
    total cover cannot be targeted. One seeded attack roll, three boards."""
    # Fighter +5 vs goblin AC 13. Initiative [15, 3] seats the fighter
    # first; the attack natural 12 totals 17: hits AC 13, hits AC 15
    # (half cover), misses AC 18 (three-quarters cover).
    seed = _seed_with_rolls([15, 3, 12])
    outcomes = []
    for level in (CoverLevel.NONE, CoverLevel.HALF, CoverLevel.THREE_QUARTERS):
        covered = Board(
            width=10,
            height=10,
            cover={Square(1, 0): level} if level is not CoverLevel.NONE else {},
        )
        game, engine, combat, collector, fighter, goblin = _fight(
            seed, covered, Square(0, 0), Square(1, 0)
        )
        result = engine.resolve(
            game,
            combat,
            AttackProposal(actor_id=fighter.id, target_id=goblin.id),
            collector,
        )
        assert result.valid
        resolved = [e.payload for e in collector.events if e.event_type == "attack_resolved"][-1]
        outcomes.append((resolved["target_ac"], resolved["hit"]))
    # The same natural 12 (+5 = 17) against the SRD cover ladder.
    assert outcomes == [(13, True), (15, True), (18, False)]


# --- line of sight through a real attack --------------------------------------


def test_line_of_sight_blocks_a_seeded_attack() -> None:
    """SRD 5.2, ch. 9 "Cover": a target you can't see is not a legal target.
    A wall column between the combatants blocks every corner-to-corner
    sight line, so the attack is rejected and nothing changes."""
    walls = frozenset(Square(1, y) for y in range(10))
    board = Board(width=10, height=10, walls=walls)
    seed = _seed_with_rolls([15, 3, 12])  # any seed: validation never rolls
    # A pike (10 ft reach) so the range check passes and LOS is what blocks.
    game, engine, combat, collector, fighter, goblin = _fight(
        seed, board, Square(0, 0), Square(2, 0), weapon=_pike()
    )
    assert line_of_sight(board, Square(0, 0), Square(2, 0)) is False

    hp_before = goblin.hit_points.current
    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    )
    assert result.valid is False
    assert result.error_code == "no_line_of_sight"
    types = [e.event_type for e in collector.events]
    assert "attack_resolved" not in types
    assert "damage_applied" not in types
    assert goblin.hit_points.current == hp_before  # no state mutated
    rejected = [e for e in collector.events if e.event_type == "action_rejected"]
    assert rejected, "the rejection must be recorded"


# --- weapon reach -------------------------------------------------------------


def test_reach_boundary_five_vs_ten_feet() -> None:
    """SRD 5.2 weapons table: a longsword reaches 5 feet, a pike 10 feet.
    Two squares east is 10 ft: the longsword cannot reach, the pike can."""
    board = Board(width=10, height=10)
    # Initiative [15, 3] seats the fighter first; the pike attack natural 14
    # totals 19: a hit on AC 13 (not a critical).
    seed = _seed_with_rolls([15, 3, 14])

    game, engine, combat, collector, fighter, goblin = _fight(
        seed, board, Square(0, 0), Square(2, 0)
    )
    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    )
    assert result.valid is False
    assert result.error_code == "out_of_range"
    assert "attack_resolved" not in [e.event_type for e in collector.events]

    game, engine, combat, collector, fighter, goblin = _fight(
        seed, board, Square(0, 0), Square(2, 0), weapon=_pike()
    )
    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    )
    assert result.valid
    resolved = [e for e in collector.events if e.event_type == "attack_resolved"]
    assert resolved and resolved[-1].payload["hit"] is True


# --- template geometry (one case per template) ---------------------------------


def test_sphere_radius_inclusion() -> None:
    """SRD 5.2, fireball/bless family: a sphere of radius r affects every
    square whose center is within r feet (5-10-5 distance) of the origin."""
    origin = Square(2, 2)
    squares = set(template_squares(Board(10, 10), origin, "sphere(10)", origin, None))
    assert origin in squares  # the origin is inside its own sphere
    assert Square(2, 4) in squares  # 10 ft straight: included
    assert Square(3, 3) in squares  # the first diagonal is 5 ft: included
    assert Square(2, 5) not in squares  # 15 ft straight: excluded
    assert Square(4, 4) not in squares  # the second diagonal is 10+5: 15 ft
    # Golden set: 1 origin + 8 squares at 5 ft + 12 squares at 10 ft.
    assert len(squares) == 21


def test_cube_anchoring() -> None:
    """SRD 5.2, thunderwave/burning hands family: a cube of side s extends
    s/5 squares from the origin corner chosen toward the target."""
    board = Board(10, 10)
    # Target east: the cube grows east (and south, the other axis's default).
    squares = set(template_squares(board, Square(2, 5), "cube(15)", Square(9, 5), None))
    assert squares == {Square(x, y) for x in range(2, 5) for y in range(5, 8)}
    # Target west: the cube grows west on that axis.
    west = set(template_squares(board, Square(5, 5), "cube(15)", Square(0, 5), None))
    assert Square(3, 5) in west and Square(6, 5) not in west
    # Deviation (R9 Task 4, spec §3): the SRD lets the caster point the cube
    # in any direction; the engine anchors the origin corner toward the
    # target, so a cube with no target/origin anchors east and south by
    # default — thunderwave's shipped geometry.
    default = set(template_squares(board, Square(2, 5), "cube(15)", Square(2, 5), None))
    assert default == {Square(x, y) for x in range(2, 5) for y in range(5, 8)}


def test_line_width_is_symmetric_about_the_ray() -> None:
    """SRD 5.2, lightning bolt family: a line is len/5 squares long along
    the ray and width/5 squares wide, symmetric about the ray."""
    squares = set(template_squares(Board(10, 10), Square(2, 5), "line(30,15)", Square(9, 5), None))
    # 30 ft = 6 squares east; 15 ft = 3 squares wide, centered on y=5.
    assert squares == {Square(x, y) for x in range(2, 8) for y in (4, 5, 6)}


def test_cone_includes_45_degree_ties() -> None:
    """SRD 5.2, burning hands family: a cone affects squares within range
    whose direction from the origin is within 45 degrees of the ray; a
    square exactly 45 degrees off is a tie and is included."""
    squares = set(template_squares(Board(10, 10), Square(2, 5), "cone(15)", Square(9, 5), "e"))
    assert Square(4, 5) in squares  # dead ahead
    assert Square(4, 4) in squares  # inside the 45-degree flank
    assert Square(4, 3) in squares  # exactly 45 degrees: a tie, included
    assert Square(4, 7) in squares  # the other flank's tie, included
    assert Square(2, 3) not in squares  # perpendicular to the ray
    assert Square(5, 8) not in squares  # 20 ft: beyond the 15-ft range
    assert Square(1, 5) not in squares  # behind the origin


def test_walls_block_templates() -> None:
    """SRD 5.2: a spell's area extends around corners only if the caster
    has an unblocked line of effect to it — a wall squares' shadow is
    excluded from the template."""
    board = Board(10, 10, walls=frozenset({Square(5, 2)}))
    squares = set(template_squares(board, Square(2, 2), "sphere(15)", Square(2, 2), None))
    assert Square(4, 2) in squares  # the square before the wall
    assert Square(5, 2) not in squares  # the wall square itself
    assert Square(6, 2) not in squares  # directly behind the wall
    assert Square(6, 3) not in squares  # the wall's shadow
    assert Square(4, 4) in squares  # same 15-ft distance, clear of the wall
