"""Weapon reach property and reach-aware melee geometry (Task 1)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from application.commands import AddCharacterCommand, CreateGameCommand, weapon_spec
from application.encounter import _statblock_command
from application.game_service import GameService
from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.engine import CombatEngine
from domain.combat.state import OpportunityAttackTrigger
from domain.common.errors import ValidationError
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions.base import AttackProposal, MoveProposal
from domain.rules.dice import DiceRoller
from domain.rules.statblock import Statblock
from domain.space.board import Board, Spawns
from domain.space.square import Square
from domain.world.game import Game
from infrastructure.events.in_memory import InMemoryEventRepository
from infrastructure.persistence.in_memory import InMemoryGameRepository
from infrastructure.rules.loader import load_ruleset

SHIPPED = Path(__file__).resolve().parents[2] / "data/rules/dnd5e-srd-5.2"


def _weapon(
    weapon_id: str,
    name: str,
    die_size: int,
    *,
    ability: AbilityType = AbilityType.STRENGTH,
    range_ft: int = 5,
    reach_ft: int = 5,
) -> Weapon:
    return Weapon(
        weapon_id=weapon_id,
        name=name,
        damage_die_count=1,
        damage_die_size=die_size,
        ability=ability,
        range_ft=range_ft,
        reach_ft=reach_ft,
    )


def _fighter(weapon: Weapon | None = None, name: str = "Arin") -> Character:
    return Character(
        id=CharacterId.generate(),
        name=name,
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=1,
        ability_scores=AbilityScores(
            strength=16,
            dexterity=13,
            constitution=15,
            intelligence=10,
            wisdom=12,
            charisma=9,
        ),
        armor_class=16,
        speed_ft=30,
        hit_points=HitPoints(current=12, maximum=12),
        equipped_weapon=weapon
        if weapon is not None
        else _weapon("longsword", "Longsword", 8),
    )


def _goblin(weapon: Weapon | None = None, name: str = "Goblin") -> Character:
    return Character(
        id=CharacterId.generate(),
        name=name,
        character_type=CharacterType.MONSTER,
        character_class=None,
        level=1,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=14,
            constitution=10,
            intelligence=10,
            wisdom=8,
            charisma=8,
        ),
        armor_class=13,
        speed_ft=30,
        hit_points=HitPoints(current=7, maximum=7),
        equipped_weapon=weapon
        if weapon is not None
        else _weapon("scimitar", "Scimitar", 6, ability=AbilityType.DEXTERITY),
    )


def _game(*members: Character) -> Game:
    game = Game(
        game_id=GameId.generate(),
        campaign_id=CampaignId.generate(),
        campaign_name="Weapon Reach",
        seed=1,
    )
    for member in members:
        if member.character_type is CharacterType.MONSTER:
            game.add_enemy(member)
        else:
            game.add_party_member(member)
    return game


def _scene(
    seed: int,
    *members: Character,
    order: Sequence[CharacterId] | None = None,
    party_spawns: tuple[Square, ...] | None = None,
    enemy_spawns: tuple[Square, ...] | None = None,
):
    game = _game(*members)
    if party_spawns is None:
        party_spawns = tuple(Square(0, i) for i in range(len(game.party_ids)))
    if enemy_spawns is None:
        enemy_spawns = tuple(Square(1, i) for i in range(len(game.enemy_ids)))
    engine = CombatEngine(DiceRoller(seed=seed))
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
        board=Board(10, 10),
        spawns=Spawns(party=party_spawns, enemies=enemy_spawns),
    )
    if order is not None:
        entries = {entry.character_id: entry for entry in combat.entries}
        combat.entries = [entries[character_id] for character_id in order]
        combat.turn_index = 0
    collector.drain()
    return game, engine, combat, collector


def test_weapon_reach_defaults_to_five_and_rejects_below_five() -> None:
    sword = Weapon(
        weapon_id="longsword",
        name="Longsword",
        damage_die_count=1,
        damage_die_size=8,
    )
    assert sword.reach_ft == 5
    glaive = Weapon(
        weapon_id="glaive",
        name="Glaive",
        damage_die_count=1,
        damage_die_size=10,
        reach_ft=10,
    )
    assert glaive.reach_ft == 10
    with pytest.raises(ValidationError):
        Weapon(
            weapon_id="broken",
            name="Broken",
            damage_die_count=1,
            damage_die_size=8,
            reach_ft=4,
        )


def test_reach_weapon_attacks_at_ten_feet_but_not_fifteen() -> None:
    hero = _fighter(weapon=_weapon("glaive", "Glaive", 10, reach_ft=10))
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0,
        hero,
        goblin,
        order=[hero.id, goblin.id],
        party_spawns=(Square(0, 0),),
        enemy_spawns=(Square(2, 0),),
    )
    proposal = AttackProposal(actor_id=hero.id, target_id=goblin.id)
    at_ten = engine.validate(game, combat, proposal)
    assert at_ten.valid, at_ten.reason

    combat.positions[goblin.id] = Square(3, 0)
    at_fifteen = engine.validate(game, combat, proposal)
    assert (at_fifteen.valid, at_fifteen.error_code) == (False, "out_of_range")


def test_opportunity_attack_trigger_uses_weapon_reach() -> None:
    glaive = _weapon("glaive", "Glaive", 10, reach_ft=10)

    # A move from 5 ft to 10 ft stays inside a glaive's 10 ft reach.
    hero = _fighter()
    goblin = _goblin(weapon=glaive)
    game, engine, combat, collector = _scene(
        0,
        hero,
        goblin,
        order=[hero.id, goblin.id],
        party_spawns=(Square(1, 0),),
        enemy_spawns=(Square(0, 0),),
    )
    within = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=hero.id, square=Square(2, 0)),
        collector,
    )
    assert within.valid, within.reason
    assert combat.pending_reactions == []
    assert "opportunity_attack_triggered" not in [
        event.event_type for event in collector.events
    ]

    # A move from 5 ft to 15 ft leaves the glaive's reach and provokes.
    hero = _fighter()
    goblin = _goblin(weapon=glaive)
    game, engine, combat, collector = _scene(
        0,
        hero,
        goblin,
        order=[hero.id, goblin.id],
        party_spawns=(Square(1, 0),),
        enemy_spawns=(Square(0, 0),),
    )
    away = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=hero.id, square=Square(3, 0)),
        collector,
    )
    assert away.valid, away.reason
    assert combat.pending_reactions == [
        OpportunityAttackTrigger(
            mover_id=hero.id,
            enemy_id=goblin.id,
            from_square=Square(1, 0),
            to_square=Square(3, 0),
        )
    ]


def test_shipped_reach_weapons_match_srd_rows() -> None:
    ruleset = load_ruleset(SHIPPED)
    reach_rows = {
        "glaive": (10, AbilityType.STRENGTH, "slashing"),
        "halberd": (10, AbilityType.STRENGTH, "slashing"),
        "pike": (10, AbilityType.STRENGTH, "piercing"),
        "whip": (4, AbilityType.DEXTERITY, "slashing"),
    }
    for weapon_id, (die_size, ability, damage_type) in reach_rows.items():
        weapon = ruleset.weapon(weapon_id)
        assert weapon.damage_die_count == 1, weapon_id
        assert weapon.damage_die_size == die_size, weapon_id
        assert weapon.ability is ability, weapon_id
        assert weapon.damage_type == damage_type, weapon_id
        assert weapon.range_ft == 5, weapon_id
        assert weapon.reach_ft == 10, weapon_id
    for weapon_id in ("longsword", "shortsword", "mace", "scimitar", "greataxe"):
        assert ruleset.weapon(weapon_id).reach_ft == 5, weapon_id


def test_reach_carries_through_spec_character_and_encounter_commands() -> None:
    ruleset = load_ruleset(SHIPPED)
    spec = weapon_spec(ruleset, "glaive")
    assert (spec.range_ft, spec.reach_ft) == (5, 10)

    events = InMemoryEventRepository()
    games = InMemoryGameRepository(events)
    service = GameService(games, events)
    game_id = service.create_game(CreateGameCommand(seed=1))
    character_id = service.add_character(
        game_id,
        AddCharacterCommand(
            name="Glaive Fighter",
            character_type="player",
            character_class="fighter",
            weapon=spec,
        ),
    )
    equipped = games.get(game_id).characters[character_id].equipped_weapon
    assert equipped is not None
    assert equipped.reach_ft == 10

    class _ReachRuleset:
        def statblock(self, statblock_id: str) -> Statblock:
            assert statblock_id == "glaive_dummy"
            return Statblock(
                statblock_id="glaive_dummy",
                name="Glaive Dummy",
                level=1,
                strength=10,
                dexterity=10,
                constitution=10,
                intelligence=10,
                wisdom=10,
                charisma=10,
                armor_class=10,
                speed_ft=30,
                max_hp=4,
                weapon_id="glaive",
            )

        def weapon(self, weapon_id: str) -> Weapon:
            assert weapon_id == "glaive"
            return ruleset.weapon("glaive")

    command = _statblock_command(
        {"statblock": "glaive_dummy"}, 0, _ReachRuleset()  # type: ignore[arg-type]
    )
    assert command.weapon is not None
    assert command.weapon.reach_ft == 10
