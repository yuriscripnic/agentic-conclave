"""Perception projection tests — the §20 information-asymmetry boundary."""

from dataclasses import fields, replace

import pytest

from application.agents.perception import (
    OBSERVABLE_CONDITIONS,
    AgentNotInCombatError,
    OpponentBrief,
    build_perception,
    first_living_opponent,
)
from application.views import (
    BattleMapView,
    CharacterView,
    CombatView,
    GameView,
    InitiativeEntryView,
)
from domain.space.geometry import distance_ft
from domain.space.square import Square


def _character(
    character_id: str,
    name: str,
    *,
    defeated: bool = False,
    dead: bool = False,
    conditions: list[str] | None = None,
    prepared_spells: tuple[str, ...] = (),
    spell_slots: tuple[int, ...] = (),
) -> CharacterView:
    return CharacterView(
        id=character_id,
        name=name,
        character_class=None if name == "Goblin" else "fighter",
        level=1,
        hp_current=0 if defeated else 5,
        hp_max=12,
        armor_class=16,
        conditions=conditions if conditions is not None else [],
        is_defeated=defeated,
        is_dead=dead,
        prepared_spells=prepared_spells,
        spell_slots=spell_slots,
    )


def _view(
    *,
    active: str = "brix",
    goblin_defeated: bool = False,
    goblin_dead: bool = False,
    positions: dict[str, tuple[int, int]] | None = None,
    goblin_conditions: list[str] | None = None,
    brix_prepared: tuple[str, ...] = (),
    brix_slots: tuple[int, ...] = (),
) -> GameView:
    combat = CombatView(
        round_number=2,
        status="active",
        active_actor_id=active,
        initiative_order=[
            InitiativeEntryView(character_id="brix", name="Brix", total=18),
            InitiativeEntryView(character_id="gob", name="Goblin", total=9),
        ],
        map=(
            BattleMapView(
                width=10,
                height=10,
                walls=(),
                positions=positions if positions is not None else {},
            )
            if positions is not None
            else None
        ),
    )
    return GameView(
        game_id="g1",
        campaign_name="The Forgotten Ruins",
        status="running",
        party=[
            _character(
                "arin", "Arin", prepared_spells=("magic_missile",), spell_slots=(2,)
            ),
            _character(
                "brix",
                "Brix",
                prepared_spells=brix_prepared,
                spell_slots=brix_slots,
            ),
        ],
        enemies=[
            _character(
                "gob",
                "Goblin",
                defeated=goblin_defeated,
                dead=goblin_dead,
                conditions=goblin_conditions,
            )
        ],
        combat=combat,
    )


def test_perception_projects_self_and_opponent_briefs() -> None:
    perception = build_perception(_view(), "brix")
    assert perception.round_number == 2
    assert perception.active_actor_id == "brix"
    assert perception.self_view.id == "brix"
    assert perception.self_view.hp_current == 5
    assert perception.opponents == (
        OpponentBrief(id="gob", name="Goblin", is_defeated=False),
    )
    assert perception.initiative_order == ("Brix", "Goblin")


def test_opponent_briefs_carry_no_hp_ac_or_hidden_conditions() -> None:
    perception = build_perception(
        _view(goblin_conditions=["poisoned", "invisible"]), "brix"
    )
    brief_fields = {field.name for field in fields(OpponentBrief)}
    assert brief_fields == {
        "id",
        "name",
        "is_defeated",
        "square",
        "distance_ft",
        "observable_conditions",
    }
    brief = perception.opponents[0]
    assert not hasattr(brief, "hp_current")
    assert not hasattr(brief, "hp_max")
    assert not hasattr(brief, "armor_class")
    assert not hasattr(brief, "spell_slots")
    # Off-set conditions never reach the brief (§20: hidden state stays hidden).
    assert brief.observable_conditions == ()


def test_perception_carries_squares_and_distances() -> None:
    # R1 5-10-5: (1,1)->(4,4) is 5+10+5 = 20 ft along the Chebyshev path
    # (alternating diagonal cost, not flat Chebyshev x 5, which would be 15).
    perception = build_perception(
        _view(
            positions={"brix": (1, 1), "arin": (2, 3), "gob": (4, 4)},
        ),
        "brix",
    )
    assert perception.self_square == Square(1, 1)
    brief = perception.opponents[0]
    assert brief.square == Square(4, 4)
    assert brief.distance_ft == distance_ft(Square(1, 1), Square(4, 4)) == 20


def test_distances_use_the_r1_rule_for_straight_lines() -> None:
    perception = build_perception(
        _view(positions={"brix": (1, 1), "gob": (4, 1)}), "brix"
    )
    assert perception.opponents[0].distance_ft == 15


def test_observable_conditions_set_is_closed() -> None:
    assert OBSERVABLE_CONDITIONS == frozenset(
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
    perception = build_perception(
        _view(
            goblin_conditions=["prone", "poisoned", "blinded", "confused"],
            positions={"brix": (1, 1), "gob": (2, 1)},
        ),
        "brix",
    )
    # Only visible-to-an-observer conditions appear, off-set ones never do.
    assert perception.opponents[0].observable_conditions == ("prone",)


def test_off_board_actors_report_none() -> None:
    # Opponent off the board: square and distance are None.
    perception = build_perception(
        _view(positions={"brix": (1, 1), "arin": (2, 2)}), "brix"
    )
    assert perception.self_square == Square(1, 1)
    brief = perception.opponents[0]
    assert brief.square is None
    assert brief.distance_ft is None
    # Actor off the board: no self square, no distances at all.
    off_board = build_perception(
        _view(positions={"gob": (3, 3)}), "brix"
    )
    assert off_board.self_square is None
    assert off_board.opponents[0].square == Square(3, 3)
    assert off_board.opponents[0].distance_ft is None
    # No battle map at all: everything positional is None.
    unmapped = build_perception(_view(), "brix")
    assert unmapped.self_square is None
    assert unmapped.opponents[0].square is None
    assert unmapped.opponents[0].distance_ft is None


def test_spell_state_is_own_only() -> None:
    perception = build_perception(
        _view(brix_prepared=("shield", "magic_missile"), brix_slots=(2, 1, 0)),
        "brix",
    )
    assert perception.prepared_spells == ("shield", "magic_missile")
    assert perception.spell_slots_remaining == (2, 1, 0)
    # Opponent briefs carry no spell state (§20: own spell readiness only).
    for brief in perception.opponents:
        assert not hasattr(brief, "prepared_spells")
        assert not hasattr(brief, "spell_slots")
        assert not hasattr(brief, "concentrating_on")
    # An enemy-side actor still sees only its own spell state.
    enemy = build_perception(
        _view(active="gob", goblin_conditions=[]), "gob"
    )
    assert enemy.prepared_spells == ()
    assert enemy.spell_slots_remaining == ()
    # Own conditions remain fully visible through self_view (unchanged rule).
    assert perception.self_view.conditions == []


def test_not_your_turn_raises() -> None:
    with pytest.raises(AgentNotInCombatError):
        build_perception(_view(active="arin"), "brix")


def test_no_active_combat_raises() -> None:
    view = _view(active="brix")
    with pytest.raises(AgentNotInCombatError):
        build_perception(replace(view, combat=None), "brix")


def test_enemy_side_actor_is_supported() -> None:
    perception = build_perception(_view(active="gob"), "gob")
    assert perception.self_view.id == "gob"
    assert {opponent.id for opponent in perception.opponents} == {"arin", "brix"}


def test_first_living_opponent_from_party_side() -> None:
    assert first_living_opponent(_view(), "brix") == "gob"


def test_first_living_opponent_targets_a_down_but_not_dead_opponent() -> None:
    # R5 final review: 0 hp without confirmed death is still a legal target.
    assert (
        first_living_opponent(_view(goblin_defeated=True), "brix") == "gob"
    )


def test_first_living_opponent_returns_none_when_all_dead() -> None:
    assert (
        first_living_opponent(_view(goblin_dead=True), "brix") is None
    )


def test_first_living_opponent_from_enemy_side() -> None:
    assert first_living_opponent(_view(active="gob"), "gob") == "arin"
