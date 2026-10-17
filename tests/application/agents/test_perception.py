"""Perception projection tests — the §20 information-asymmetry boundary.

The Bridge Task 3 section below also pins the grid-aware deterministic
fallback (`application.agents.fallback`), including the Review Focus 3
engine-legality test that submits every fallback proposal through the
service.
"""

from dataclasses import fields, replace
from pathlib import Path

import pytest

from ai.agents.retry import RetryPolicy
from ai.agents.runtime import AgentRuntime
from ai.models.errors import ModelTimeoutError
from ai.models.fake import FakeModelGateway
from ai.models.profiles import ModelProfile, ModelProfileCatalog
from application.agents.agent_turn_service import AgentTurnService
from application.agents.fallback import deterministic_fallback, nearest_target
from application.agents.perception import (
    OBSERVABLE_CONDITIONS,
    AgentNotInCombatError,
    OpponentBrief,
    build_perception,
)
from application.agents.profiles import AgentProfile, AgentProfileCatalog, AgentStats
from application.commands import (
    AddCharacterCommand,
    CreateGameCommand,
    WeaponSpec,
)
from application.game_service import GameService
from application.views import (
    BattleMapView,
    CharacterView,
    CombatView,
    GameView,
    InitiativeEntryView,
)
from application.world_catalog import BattleMap
from domain.common.ids import CharacterId, GameId
from domain.rules.actions import AttackProposal, MoveProposal, SpellCastProposal
from domain.rules.classes import ClassData
from domain.rules.spells import SpellData
from domain.space.board import Board, Spawns
from domain.space.geometry import distance_ft
from domain.space.square import Square
from infrastructure.events.in_memory import InMemoryEventRepository
from infrastructure.persistence.in_memory import InMemoryGameRepository
from infrastructure.rules.loader import load_ruleset

_RULES_DATA = Path("data/rules/dnd5e-srd-5.2")


class _FiveFiveRuleset:
    """A Ruleset stub carrying only what the fallback path reads: the 5_5_5
    diagonal rule and a non-caster class row."""

    ruleset_id = "test-5_5_5"
    diagonal_rule = "5_5_5"

    def character_class(self, class_id: str) -> ClassData:
        return ClassData(class_id=class_id, name=class_id.title(), hit_die_size=10)

    def spell(self, spell_id: str) -> SpellData:
        raise AssertionError(f"spell {spell_id!r} not used in these tests")


_FIVE_FIVE_RULESET = _FiveFiveRuleset()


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


def test_perception_distances_honor_the_ruleset_diagonal_rule() -> None:
    """A 5_5_5 game reads distances through the ruleset's own cost model.

    The (2,2)-offset goblin is 10 ft under 5_5_5, not the 5_10_5 default's
    15 ft — the number an agent reasons from must match the engine's.
    """
    positions = {"brix": (1, 1), "gob": (3, 3)}
    perception = build_perception(
        _view(positions=positions), "brix", diagonal_rule="5_5_5"
    )
    assert perception.opponents[0].distance_ft == 10
    # The default stays 5_10_5: the shipped ruleset's numbers are unchanged.
    assert build_perception(_view(positions=positions), "brix").opponents[
        0
    ].distance_ft == 15


def test_fallback_distances_match_perception() -> None:
    """The fallback ranks and steps by the same rule the perception reports."""
    actor = _fb_character("brix", "Brix")
    goblin = _fb_character("gob", "Goblin", character_class=None)
    view = _fb_view(actor, (goblin,), {"brix": (2, 2), "gob": (4, 5)})
    # Perception reads the (2,3) offset as 15 ft under 5_5_5, 20 ft under the
    # 5_10_5 default -- and the fallback's greedy step follows the same rule:
    # under 5_5_5 the diagonal and straight steps tie at 10 ft left, broken
    # by (x, y) to (2, 3); under 5_10_5 the diagonal costs 10, so (3, 3)
    # strictly wins.
    assert (
        build_perception(view, "brix", diagonal_rule="5_5_5")
        .opponents[0]
        .distance_ft
        == 15
    )
    decision = deterministic_fallback(view, "brix", _FIVE_FIVE_RULESET)
    assert isinstance(decision.proposal, MoveProposal)
    assert decision.proposal.square == Square(2, 3)
    assert build_perception(view, "brix").opponents[0].distance_ft == 20
    default_decision = deterministic_fallback(view, "brix", None)
    assert isinstance(default_decision.proposal, MoveProposal)
    assert default_decision.proposal.square == Square(3, 3)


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


def test_nearest_target_from_party_side() -> None:
    assert nearest_target(_view(), "brix", load_ruleset(_RULES_DATA)) == "gob"


def test_nearest_target_targets_a_down_but_not_dead_opponent() -> None:
    # R5 final review: 0 hp without confirmed death is still a legal target.
    assert (
        nearest_target(
            _view(goblin_defeated=True), "brix", load_ruleset(_RULES_DATA)
        )
        == "gob"
    )


def test_nearest_target_returns_none_when_all_dead() -> None:
    assert (
        nearest_target(_view(goblin_dead=True), "brix", load_ruleset(_RULES_DATA))
        is None
    )


def test_nearest_target_from_enemy_side() -> None:
    # This pins the off-board id-order tie-break, not distance selection:
    # with the actor on the enemy side every party candidate is off the
    # board, so there are no distances and the fallback (arin before brix)
    # decides.
    assert nearest_target(_view(active="gob"), "gob", load_ruleset(_RULES_DATA)) == "arin"


# --- Bridge Task 3: the grid-aware deterministic fallback ----------------------


def _fb_character(
    character_id: str,
    name: str,
    *,
    character_class: str | None = "fighter",
    prepared_spells: tuple[str, ...] = (),
    spell_slots: tuple[int, ...] = (),
    dead: bool = False,
) -> CharacterView:
    return CharacterView(
        id=character_id,
        name=name,
        character_class=character_class,
        level=1,
        hp_current=5,
        hp_max=12,
        armor_class=16,
        conditions=[],
        is_defeated=False,
        is_dead=dead,
        prepared_spells=prepared_spells,
        spell_slots=spell_slots,
    )


def _fb_view(
    actor: CharacterView,
    opponents: tuple[CharacterView, ...],
    positions: dict[str, tuple[int, int]] | None,
) -> GameView:
    """A one-actor view: the actor on the party side, everyone else opposing."""
    combat = CombatView(
        round_number=1,
        status="active",
        active_actor_id=actor.id,
        initiative_order=(
            InitiativeEntryView(character_id=actor.id, name=actor.name, total=20),
            *(
                InitiativeEntryView(character_id=opponent.id, name=opponent.name, total=10)
                for opponent in opponents
            ),
        ),
        map=(
            BattleMapView(width=20, height=20, walls=(), positions=positions)
            if positions is not None
            else None
        ),
    )
    return GameView(
        game_id="g1",
        campaign_name="The Forgotten Ruins",
        status="running",
        party=[actor],
        enemies=list(opponents),
        combat=combat,
    )


_RULESET = load_ruleset(_RULES_DATA)


def test_fallback_targets_the_nearest_opponent() -> None:
    """Nearest by distance wins; an exact tie is broken by id order."""
    actor = _fb_character("brix", "Brix")
    near = _fb_character("zed", "Zed")  # larger id, smaller distance
    far = _fb_character("yob", "Yob")  # smaller id, larger distance

    spread = _fb_view(
        actor,
        (near, far),
        {"brix": (2, 2), "zed": (3, 2), "yob": (9, 2)},  # 5 ft vs 35 ft
    )
    assert nearest_target(spread, "brix", _RULESET) == "zed"
    decision = deterministic_fallback(spread, "brix", _RULESET)
    assert isinstance(decision.proposal, AttackProposal)
    assert decision.proposal.target_id.value == "zed"

    tied = _fb_view(
        actor,
        (near, far),
        {"brix": (2, 2), "zed": (3, 2), "yob": (2, 3)},  # both 5 ft
    )
    assert nearest_target(tied, "brix", _RULESET) == "yob"
    decision = deterministic_fallback(tied, "brix", _RULESET)
    assert decision.proposal.target_id.value == "yob"


def test_fallback_moves_toward_when_out_of_reach() -> None:
    """Out of reach, the fallback proposes one greedy step toward the foe."""
    actor = _fb_character("brix", "Brix")
    goblin = _fb_character("gob", "Goblin")
    view = _fb_view(actor, (goblin,), {"brix": (2, 2), "gob": (8, 8)})  # 45 ft

    decision = deterministic_fallback(view, "brix", _RULESET)
    assert isinstance(decision.proposal, MoveProposal)
    destination = decision.proposal.square
    # The pinned greedy step: the one neighbour that shrinks the distance most.
    assert destination == Square(3, 3)
    assert distance_ft(destination, Square(8, 8)) < distance_ft(
        Square(2, 2), Square(8, 8)
    )
    # The proposal is on-board and never the occupied target square — the
    # engine still re-validates all of it (§2.1: the fallback only proposes).
    assert 0 <= destination.x < 20 and 0 <= destination.y < 20
    assert destination != Square(8, 8)


def test_fallback_casts_a_prepared_cantrip_in_range() -> None:
    """A caster with an in-range prepared damage cantrip casts it."""
    actor = _fb_character(
        "wex", "Wex", character_class="wizard", prepared_spells=("fire_bolt",)
    )
    goblin = _fb_character("gob", "Goblin", character_class=None)
    view = _fb_view(actor, (goblin,), {"wex": (2, 2), "gob": (5, 5)})  # 20 ft

    decision = deterministic_fallback(view, "wex", _RULESET)
    assert isinstance(decision.proposal, SpellCastProposal)
    assert decision.proposal.spell_id == "fire_bolt"
    assert decision.proposal.slot_level == 0  # a cantrip takes no slot
    assert decision.proposal.target_id.value == "gob"

    # Out of cantrip range the same caster closes distance instead: the
    # 20x20 board's far corner is 125 ft, past fire_bolt's 120 ft.
    far_view = _fb_view(actor, (goblin,), {"wex": (2, 2), "gob": (19, 19)})
    decision = deterministic_fallback(far_view, "wex", _RULESET)
    assert isinstance(decision.proposal, MoveProposal)
    assert decision.proposal.square == Square(3, 3)


def test_fallback_never_casts_for_a_fighter() -> None:
    """A spell-less class never casts, even with a cantrip on its view list."""
    actor = _fb_character(
        "brix", "Brix", character_class="fighter", prepared_spells=("fire_bolt",)
    )
    goblin = _fb_character("gob", "Goblin", character_class=None)
    view = _fb_view(actor, (goblin,), {"brix": (2, 2), "gob": (3, 2)})  # 5 ft

    decision = deterministic_fallback(view, "brix", _RULESET)
    assert isinstance(decision.proposal, AttackProposal)
    assert not isinstance(decision.proposal, SpellCastProposal)
    assert decision.proposal.target_id.value == "gob"


# -- Review Focus 3: every fallback proposal goes through the engine ------------

_MODEL_CATALOG = ModelProfileCatalog(
    default_provider="fake",
    profiles={
        "player": ModelProfile(
            name="player",
            provider="fake",
            model="test-model",
            temperature=0.1,
            max_tokens=64,
        )
    },
    pricing={},
)


def _profile(name: str, character_class: str, weapon: WeaponSpec) -> AgentProfile:
    return AgentProfile(
        name=name,
        character_name=name.capitalize(),
        character_class=character_class,
        persona="A dutiful combatant.",
        objective="Engage the nearest threat.",
        model_profile="player",
        stats=AgentStats(
            strength=16,
            dexterity=13,
            constitution=15,
            intelligence=10,
            wisdom=12,
            charisma=9,
            armor_class=16,
            speed_ft=30,
            max_hp=12,
            weapon_id=weapon.weapon_id,
            weapon=weapon,
        ),
    )


_LONGSWORD = WeaponSpec(
    weapon_id="longsword", name="Longsword", damage_die_count=1, damage_die_size=8
)
_QUARTERSTAFF = WeaponSpec(
    weapon_id="quarterstaff", name="Quarterstaff", damage_die_count=1, damage_die_size=6
)
_SCIMITAR = WeaponSpec(
    weapon_id="scimitar", name="Scimitar", damage_die_count=1, damage_die_size=6
)


def _fighter_command(name: str, weapon: WeaponSpec) -> AddCharacterCommand:
    return AddCharacterCommand(
        name=name,
        character_type="player",
        character_class="fighter",
        level=1,
        strength=16,
        dexterity=13,
        constitution=15,
        intelligence=10,
        wisdom=12,
        charisma=9,
        armor_class=16,
        speed_ft=30,
        max_hp=12,
        weapon=weapon,
    )


def _wizard_command(name: str, weapon: WeaponSpec | None) -> AddCharacterCommand:
    return AddCharacterCommand(
        name=name,
        character_type="player",
        character_class="wizard",
        level=1,
        strength=8,
        dexterity=14,
        constitution=12,
        intelligence=16,
        wisdom=12,
        charisma=10,
        armor_class=12,
        speed_ft=30,
        max_hp=8,
        weapon=weapon,
    )


def _goblin_command() -> AddCharacterCommand:
    return AddCharacterCommand(
        name="Goblin",
        character_type="enemy",
        level=1,
        strength=8,
        dexterity=14,
        constitution=10,
        intelligence=10,
        wisdom=8,
        charisma=8,
        armor_class=13,
        speed_ft=30,
        max_hp=7,
        weapon=_SCIMITAR,
    )


def _grid_game(
    game_service: GameService,
    actor_command: AddCharacterCommand,
    *,
    party_spawn: tuple[int, int] | None = None,
    enemy_spawn: tuple[int, int] | None = None,
) -> tuple[GameId, CharacterId]:
    """A ruleset-backed battle-map game whose actor acts first."""
    for seed in range(1, 500):
        game_id = game_service.create_game(CreateGameCommand(seed=seed))
        actor_id = game_service.add_character(game_id, actor_command)
        game_service.add_character(game_id, _goblin_command())
        game_service.start_combat(game_id)
        view = game_service.get_view(game_id)
        if view.combat is not None and view.combat.active_actor_id == actor_id.value:
            return game_id, actor_id
    raise AssertionError("no seed in 1..499 lets the fallback actor act first")


def _fallback_service(
    game_service: GameService, actor_id: CharacterId, profile: AgentProfile
) -> AgentTurnService:
    """An agent service whose model always fails, so the fallback decides."""
    gateway = FakeModelGateway()
    for _ in range(9):  # 3 decision attempts x 3 transport attempts
        gateway.enqueue_error(ModelTimeoutError("boom"))
    runtime = AgentRuntime(gateway, RetryPolicy(max_attempts=3))
    catalog = AgentProfileCatalog(max_action_retries=2, agents={"actor": profile})
    service = AgentTurnService(game_service, runtime, _MODEL_CATALOG, catalog)
    service.register(actor_id, profile)
    return service


def test_agent_turn_service_threads_the_ruleset_diagonal_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spec §2.1: the service passes its game's ruleset diagonal rule into
    build_perception, so every agent-facing distance matches the engine."""
    import application.agents.agent_turn_service as ats

    captured: dict[str, object] = {}
    real = ats.build_perception

    def spy(view: GameView, actor_id: str, **kwargs: object) -> object:
        captured.update(kwargs)
        return real(view, actor_id, **kwargs)

    monkeypatch.setattr(ats, "build_perception", spy)
    game_service = GameService(
        InMemoryGameRepository(InMemoryEventRepository()),
        InMemoryEventRepository(),
        ruleset=_FiveFiveRuleset(),
    )
    game_id, actor_id = _grid_game(game_service, _fighter_command("Brix", _LONGSWORD))
    service = _fallback_service(
        game_service, actor_id, _profile("brix", "fighter", _LONGSWORD)
    )
    service.take_turn(game_id, actor_id)
    assert captured == {"diagonal_rule": "5_5_5"}


def test_fallback_proposals_are_engine_legal() -> None:
    """Review Focus 3: each fallback proposal is submitted through the service
    and is accepted or rejected by the engine — never crashed on."""
    # Adjacent fighter: the fallback attack is accepted and resolved.
    game_service = GameService(
        InMemoryGameRepository(InMemoryEventRepository()),
        InMemoryEventRepository(),
        battle_map=BattleMap(
            board=Board(width=20, height=20),
            spawns=Spawns(party=(Square(2, 8),), enemies=(Square(3, 8),)),
        ),
        ruleset=load_ruleset(_RULES_DATA),
    )
    game_id, actor_id = _grid_game(
        game_service,
        _fighter_command("Brix", _LONGSWORD),
        party_spawn=(2, 8),
        enemy_spawn=(3, 8),
    )
    report = _fallback_service(
        game_service, actor_id, _profile("brix", "fighter", _LONGSWORD)
    ).take_turn(game_id, actor_id)
    assert report.accepted is True
    assert report.proposal_source == "fallback"
    assert any(
        event.event_type == "attack_resolved" for event in report.turn_report.events
    )

    # Distant fighter: the fallback move is accepted and resolves on the grid.
    game_service = GameService(
        InMemoryGameRepository(InMemoryEventRepository()),
        InMemoryEventRepository(),
        battle_map=BattleMap(
            board=Board(width=20, height=20),
            spawns=Spawns(party=(Square(2, 2),), enemies=(Square(10, 10),)),
        ),
        ruleset=load_ruleset(_RULES_DATA),
    )
    game_id, actor_id = _grid_game(
        game_service,
        _fighter_command("Brix", _LONGSWORD),
        party_spawn=(2, 2),
        enemy_spawn=(10, 10),
    )
    report = _fallback_service(
        game_service, actor_id, _profile("brix", "fighter", _LONGSWORD)
    ).take_turn(game_id, actor_id)
    assert report.accepted is True
    assert report.proposal_source == "fallback"
    assert any(
        event.event_type == "moved" for event in report.turn_report.events
    )
    combat = report.turn_report.view.combat
    assert combat is not None and combat.map is not None
    assert combat.map.positions[actor_id.value] != (2, 2)

    # Wizard with the ruleset-seeded fire_bolt: the fallback cast is accepted.
    game_service = GameService(
        InMemoryGameRepository(InMemoryEventRepository()),
        InMemoryEventRepository(),
        battle_map=BattleMap(
            board=Board(width=20, height=20),
            spawns=Spawns(party=(Square(2, 2),), enemies=(Square(5, 5),)),
        ),
        ruleset=load_ruleset(_RULES_DATA),
    )
    game_id, actor_id = _grid_game(
        game_service,
        _wizard_command("Wex", _QUARTERSTAFF),
        party_spawn=(2, 2),
        enemy_spawn=(5, 5),
    )
    report = _fallback_service(
        game_service, actor_id, _profile("wex", "wizard", _QUARTERSTAFF)
    ).take_turn(game_id, actor_id)
    assert report.accepted is True
    assert report.proposal_source == "fallback"
    assert any(
        event.event_type == "spell_cast" for event in report.turn_report.events
    )

    # A weaponless caster off the grid: the fallback attack is rejected by the
    # engine and the turn is yielded — a rejection, never a crash.
    game_service = GameService(
        InMemoryGameRepository(InMemoryEventRepository()), InMemoryEventRepository()
    )
    game_id, actor_id = _grid_game(game_service, _wizard_command("Wex", None))
    report = _fallback_service(
        game_service, actor_id, _profile("wex", "wizard", _QUARTERSTAFF)
    ).take_turn(game_id, actor_id)
    assert report.accepted is False
    assert report.proposal_source == "fallback"
    # The engine rejected the unarmed attack and the fallback yielded the
    # turn (a TurnEnded event) — a rejection, never a crash. The engine's
    # own enemy chain may cycle back to the wizard by the time the yield's
    # view is taken, so the pin is the rejection plus the ended turn.
    assert report.turn_report.accepted is False
    assert any(
        event.event_type == "turn_ended" for event in report.turn_report.events
    )
