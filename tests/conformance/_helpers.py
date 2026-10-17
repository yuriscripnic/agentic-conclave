# tests/conformance/_helpers.py
"""Shared conformance helpers: seeded seed-search, factories, and scenes.

Test infrastructure, not shipped code. Every conformance module builds its
rulebook plays from these helpers so the seeded dice, the character
factories, and the scene setup cannot drift between R-areas.
"""

from __future__ import annotations

from pathlib import Path

from domain.character.abilities import AbilityScores
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.engine import CombatEngine
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions import ActionEconomy
from domain.rules.dice import DiceRoller
from domain.rules.ruleset import Ruleset
from domain.space.board import Board, Spawns
from domain.space.square import Square
from domain.world.game import Game

DATA = Path("data/rules/dnd5e-srd-5.2")


def load_srd_ruleset() -> Ruleset:
    """The shipped SRD 5.2 ruleset, loaded from the data directory."""
    from infrastructure.rules.loader import load_ruleset

    return load_ruleset(DATA)


# --- seeded seed-search ---------------------------------------------------------


def seed_with_rolls(rolls: list[int], limit: int = 1_000_000) -> int:
    """Find a seed whose d20 sequence equals `rolls` (deterministic helper)."""
    for seed in range(limit):
        roller = DiceRoller(seed=seed)
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


def seed_after(prefix: int, rolls: list[int], limit: int = 1_000_000) -> int:
    """Find a seed whose d20 sequence equals `rolls` after `prefix` rolls
    (the prefix is consumed by initiative; only the tail is pinned)."""
    for seed in range(limit):
        roller = DiceRoller(seed=seed)
        for _ in range(prefix):
            roller.roll_d20()
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


# --- character factories ---------------------------------------------------------


def weapon(weapon_id: str, die_size: int, range_ft: int = 5) -> Weapon:
    """A one-die weapon from the SRD 5.2 weapons table."""
    return Weapon(
        weapon_id=weapon_id,
        name=weapon_id.replace("_", " ").title(),
        damage_die_count=1,
        damage_die_size=die_size,
        range_ft=range_ft,
    )


def longsword() -> Weapon:
    """SRD 5.2 weapons table: longsword, 1d8 slashing, strength, 5 ft."""
    return weapon("longsword", 8)


def pike() -> Weapon:
    """SRD 5.2 weapons table: pike, 1d10 piercing, strength, 10 ft reach."""
    return weapon("pike", 10, range_ft=10)


def fighter(weapon: Weapon | None = None) -> Character:
    """A level-1 fighter: STR 16, DEX 13, CON 15, AC 16, 12 hp."""
    return Character(
        id=CharacterId.generate(),
        name="Arin",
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
        equipped_weapon=weapon if weapon is not None else longsword(),
    )


def goblin(hp: int = 7, wisdom: int = 8) -> Character:
    """A level-1 goblin: STR 8, DEX 14, AC 13, 7 hp, scimitar."""
    return Character(
        id=CharacterId.generate(),
        name="Goblin",
        character_type=CharacterType.MONSTER,
        character_class=None,
        level=1,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=14,
            constitution=10,
            intelligence=10,
            wisdom=wisdom,
            charisma=8,
        ),
        armor_class=13,
        speed_ft=30,
        hit_points=HitPoints(current=hp, maximum=hp),
        equipped_weapon=weapon("scimitar", 6),
    )


# --- game and scene factories -----------------------------------------------------


def game(*members: Character) -> Game:
    game = Game(
        game_id=GameId.generate(),
        campaign_id=CampaignId.generate(),
        campaign_name="Conformance",
        seed=1,
    )
    for member in members:
        if member.character_type is CharacterType.MONSTER:
            game.add_enemy(member)
        else:
            game.add_party_member(member)
    return game


def seat_first(combat, game: Game, character_id: CharacterId) -> None:
    """Seat character_id first in the initiative order (order is content)."""
    index = next(
        i for i, entry in enumerate(combat.entries) if entry.character_id == character_id
    )
    combat.entries.insert(0, combat.entries.pop(index))
    combat.turn_index = 0
    combat.economy = ActionEconomy(
        movement_budget_ft=game.characters[character_id].speed_ft
    )


def scene(
    seed: int,
    *members: Character,
    first: Character | None = None,
    ruleset: Ruleset | None = None,
):
    """A seeded fight on an open 10x10 board; `first` is seated to act."""
    play = game(*members)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=play.game_id)
    combat = engine.start(
        play,
        (*play.party_ids, *play.enemy_ids),
        collector,
        board=Board(10, 10),
        spawns=Spawns(
            party=tuple(Square(0, i) for i in range(len(play.party_ids))),
            enemies=tuple(Square(1, i) for i in range(len(play.enemy_ids))),
        ),
    )
    if first is not None:
        seat_first(combat, play, first.id)
    collector.drain()  # discard the setup events
    return play, engine, combat, collector


# --- event collectors ---------------------------------------------------------------


def types(collector: EventCollector) -> list[str]:
    return [e.event_type for e in collector.events]


def last(collector: EventCollector, event_type: str):
    return [e for e in collector.events if e.event_type == event_type][-1]
