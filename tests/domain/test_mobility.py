"""Mobility helpers: closed movement modes and the single speed consult (row 36)."""

from domain.character.abilities import AbilityScores
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.combat.state import ActiveEffect, Combat
from domain.common.ids import CharacterId
from domain.rules.actions.base import ActionEconomy
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.effects import (
    EFFECT_KINDS,
    EffectModifiers,
    add_effect,
    combine_modifiers,
)
from domain.rules.mobility import (
    MOVEMENT_MODES,
    blink_return_square,
    carried_landing_square,
    effective_speed_ft,
    movement_modes,
    teleport_destination_error,
)
from domain.space.board import Board
from domain.space.square import Square


def _character() -> Character:
    return Character(
        id=CharacterId.generate(),
        name="Hero",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=1,
        ability_scores=AbilityScores(
            strength=16,
            dexterity=14,
            constitution=14,
            intelligence=10,
            wisdom=10,
            charisma=9,
        ),
        armor_class=16,
        speed_ft=30,
        hit_points=HitPoints(current=20, maximum=20),
    )


def _combat() -> Combat:
    return Combat(entries=[], economy=ActionEconomy(movement_budget_ft=30))


def _add(
    combat: Combat, character: Character, spell_id: str, kind: str, value: int = 0
) -> None:
    add_effect(
        combat,
        ActiveEffect(
            spell_id=spell_id,
            caster_id=character.id,
            target_id=character.id,
            kind=kind,
            modifiers=EFFECT_KINDS[kind],
            value=value,
        ),
    )


def test_movement_modes_union_and_speed_zero() -> None:
    assert MOVEMENT_MODES == frozenset({"walk", "fly", "climb", "levitate"})
    assert EFFECT_KINDS["fly"].movement_modes == frozenset({"fly"})
    assert EFFECT_KINDS["spider_climb"].movement_modes == frozenset({"climb"})
    assert EFFECT_KINDS["levitate"].movement_modes == frozenset({"levitate"})
    assert EFFECT_KINDS["levitate"].speed_zero is True

    hero = _character()
    combat = _combat()
    assert movement_modes(combat, hero.id) == frozenset({"walk"})

    _add(combat, hero, "fly", "fly", 60)
    _add(combat, hero, "spider_climb", "spider_climb")
    assert movement_modes(combat, hero.id) == frozenset({"walk", "fly", "climb"})

    # A speed_zero effect removes the walk mode but keeps its declared modes.
    _add(combat, hero, "levitate", "levitate")
    assert movement_modes(combat, hero.id) == frozenset(
        {"fly", "climb", "levitate"}
    )

    # A condition speed-zero removes every mode when the character is known.
    restrained = _character()
    restrained.add_condition(ActiveCondition(type=ConditionType.RESTRAINED))
    assert (
        movement_modes(combat, restrained.id, character=restrained) == frozenset()
    )


def test_combine_modifiers_unions_movement_modes_and_ors_speed_zero() -> None:
    combined = combine_modifiers(
        (
            EffectModifiers(movement_modes=frozenset({"fly"})),
            EffectModifiers(
                movement_modes=frozenset({"climb", "levitate"}), speed_zero=True
            ),
        )
    )
    assert combined.movement_modes == frozenset({"fly", "climb", "levitate"})
    assert combined.speed_zero is True


def test_effective_speed_ft_applies_haste_and_bonus_to_walk_and_fly() -> None:
    hero = _character()
    combat = _combat()
    assert effective_speed_ft(combat, hero) == 30

    _add(combat, hero, "longstrider", "speed", 10)
    assert effective_speed_ft(combat, hero) == 40

    _add(combat, hero, "haste", "haste")
    assert effective_speed_ft(combat, hero) == 70  # 30 doubled, then +10

    _add(combat, hero, "fly", "fly", 60)
    assert effective_speed_ft(combat, hero) == 130  # 60 doubled, then +10


def test_effective_speed_ft_uses_max_fly_and_returns_zero_when_suspended() -> None:
    hero = _character()
    combat = _combat()
    _add(combat, hero, "fly", "fly", 60)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="fly_scroll",
            caster_id=hero.id,
            target_id=hero.id,
            kind="fly",
            modifiers=EFFECT_KINDS["fly"],
            value=90,
        ),
    )
    assert effective_speed_ft(combat, hero) == 90

    _add(combat, hero, "levitate", "levitate")
    assert effective_speed_ft(combat, hero) == 0

    other = _character()
    other_combat = _combat()
    _add(other_combat, other, "fly", "fly", 60)
    other.add_condition(ActiveCondition(type=ConditionType.GRAPPLED))
    assert effective_speed_ft(other_combat, other) == 0


# --- teleport helpers (design §2.2) ---------------------------------------------


def test_teleport_destination_error_checks_bounds_wall_occupancy_self_range_sight() -> None:
    actor_id = CharacterId.generate()
    other_id = CharacterId.generate()
    board = Board(
        width=10,
        height=4,
        walls=frozenset(
            {Square(3, 0), Square(3, 1), Square(3, 2), Square(3, 3)}
        ),
    )
    combat = Combat(
        entries=[],
        economy=ActionEconomy(movement_budget_ft=30),
        board=board,
        positions={actor_id: Square(0, 1), other_id: Square(1, 1)},
    )

    def error(destination, *, max_range_ft=30, requires_sight=True):
        return teleport_destination_error(
            combat,
            actor_id,
            destination,
            max_range_ft=max_range_ft,
            requires_sight=requires_sight,
        )

    assert error(Square(10, 0)) == (
        "destination is outside the battle map",
        "invalid_action",
    )
    assert error(Square(3, 2)) == ("destination is a wall", "invalid_action")
    assert error(Square(1, 1)) == ("destination is occupied", "invalid_target")
    assert error(Square(0, 1)) == (
        "destination is your current square",
        "invalid_action",
    )
    assert error(Square(8, 1)) == (
        "destination is out of range",
        "invalid_target",
    )
    assert error(Square(4, 1)) == (
        "no line of sight to destination",
        "invalid_target",
    )
    # Dimension Door's no-sight clause ignores the wall column.
    assert error(Square(4, 1), max_range_ft=500, requires_sight=False) is None
    assert error(Square(2, 1)) is None

    no_board = Combat(
        entries=[],
        economy=ActionEconomy(movement_budget_ft=30),
        positions={actor_id: Square(0, 0)},
    )
    assert teleport_destination_error(
        no_board,
        actor_id,
        Square(1, 0),
        max_range_ft=30,
        requires_sight=True,
    ) == ("a teleport needs a battle map", "invalid_action")


def test_carried_landing_square_picks_first_free_neighbor_and_honours_moving() -> None:
    caster_id = CharacterId.generate()
    ally_id = CharacterId.generate()
    bystander_id = CharacterId.generate()
    destination = Square(5, 5)
    board = Board(
        width=10,
        height=10,
        walls=frozenset({Square(4, 6)}),
    )
    combat = Combat(
        entries=[],
        economy=ActionEconomy(movement_budget_ft=30),
        board=board,
        positions={
            caster_id: Square(4, 4),
            ally_id: Square(1, 1),
            bystander_id: Square(4, 5),
        },
    )
    # The caster's (4,4) is vacated, so it is the first free square in
    # Square sort order; (4,5) stays occupied by the bystander and (4,6)
    # is a wall.
    assert carried_landing_square(
        combat, destination, moving=frozenset({caster_id, ally_id})
    ) == Square(4, 4)

    # The caster's square only counts when the caster is in ``moving``.
    assert carried_landing_square(
        combat, destination, moving=frozenset({ally_id})
    ) == Square(5, 4)

    # Destination on a corner only considers in-bounds squares.
    comb = Combat(
        entries=[],
        economy=ActionEconomy(movement_budget_ft=30),
        board=Board(width=3, height=3),
        positions={caster_id: Square(0, 0), ally_id: Square(1, 0)},
    )
    assert carried_landing_square(
        comb, Square(0, 0), moving=frozenset({caster_id, ally_id})
    ) == Square(0, 1)

    # No room when every neighbour is walled or occupied.
    boxed_board = Board(
        width=3,
        height=3,
        walls=frozenset(
            {
                Square(0, 0),
                Square(0, 1),
                Square(0, 2),
                Square(1, 0),
                Square(1, 2),
                Square(2, 0),
                Square(2, 1),
                Square(2, 2),
            }
        ),
    )
    boxed = Combat(
        entries=[],
        economy=ActionEconomy(movement_budget_ft=30),
        board=boxed_board,
        positions={caster_id: Square(0, 0)},
    )
    assert (
        carried_landing_square(
            boxed, Square(1, 1), moving=frozenset({caster_id})
        )
        is None
    )


# --- blink return square (design §2.1, §2.4) ------------------------------------


def test_blink_return_square_prefers_origin_then_nearest_open_square() -> None:
    vanished_id = CharacterId.generate()
    occupant_id = CharacterId.generate()
    board = Board(width=10, height=10)
    combat = Combat(
        entries=[],
        economy=ActionEconomy(movement_budget_ft=30),
        board=board,
        positions={vanished_id: Square(5, 5)},
        vanished={vanished_id: Square(5, 5)},
    )
    # A vanished creature's own ethereal position does not occupy the
    # material origin.
    assert blink_return_square(combat, Square(5, 5)) == Square(5, 5)

    # A material occupant on the origin forces the nearest open square
    # within 10 ft; ties break by Square sort order.
    combat.positions[occupant_id] = Square(5, 5)
    assert blink_return_square(combat, Square(5, 5)) == Square(4, 4)

    # Walling (4, 4) moves the tie-break to the next square in sort order.
    walled = Combat(
        entries=[],
        economy=ActionEconomy(movement_budget_ft=30),
        board=Board(width=10, height=10, walls=frozenset({Square(4, 4)})),
        positions={
            vanished_id: Square(5, 5),
            occupant_id: Square(5, 5),
        },
        vanished={vanished_id: Square(5, 5)},
    )
    assert blink_return_square(walled, Square(5, 5)) == Square(4, 5)

    # Out-of-bounds origins fall back to the nearest open square.
    edge = Combat(
        entries=[],
        economy=ActionEconomy(movement_budget_ft=30),
        board=Board(width=3, height=3),
        positions={},
    )
    assert blink_return_square(edge, Square(5, 5)) == Square(2, 2)


def test_blink_return_square_falls_back_to_nearest_anywhere_or_none() -> None:
    vanished_id = CharacterId.generate()
    occupant_id = CharacterId.generate()
    board = Board(
        width=4,
        height=1,
        walls=frozenset({Square(1, 0), Square(2, 0)}),
    )
    combat = Combat(
        entries=[],
        economy=ActionEconomy(movement_budget_ft=30),
        board=board,
        positions={
            vanished_id: Square(0, 0),
            occupant_id: Square(0, 0),
        },
        vanished={vanished_id: Square(0, 0)},
    )
    # Every open square within 10 ft is blocked: (3, 0) is 15 ft away.
    assert blink_return_square(combat, Square(0, 0)) == Square(3, 0)

    boxed = Combat(
        entries=[],
        economy=ActionEconomy(movement_budget_ft=30),
        board=Board(width=1, height=1),
        positions={
            vanished_id: Square(0, 0),
            occupant_id: Square(0, 0),
        },
        vanished={vanished_id: Square(0, 0)},
    )
    assert blink_return_square(boxed, Square(0, 0)) is None

    no_board = Combat(
        entries=[],
        economy=ActionEconomy(movement_budget_ft=30),
        positions={},
    )
    assert blink_return_square(no_board, Square(0, 0)) is None
