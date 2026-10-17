# tests/conformance/properties/_play.py
"""The seeded legal-action driver behind the property suite (R10 spec §4).

No LLM, no network, no property framework: a fixed scene, a seeded PRNG
picking candidate actions for whoever holds the turn, and the engine's own
validation deciding what gets through. Only legal actions mutate state;
rejected candidates are recorded (``ActionRejected``) and the driver tries
the next one. The event stream is the run's observable output.

Determinism contract: the scene's ids are fixed strings, the dice roller is
seeded, and the action chooser is ``random.Random(seed)`` — so the same
seed replays byte-identically and different seeds diverge.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from pathlib import Path

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.engine import CombatEngine
from domain.combat.state import Combat
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions import (
    ActionType,
    AttackProposal,
    GenericActionProposal,
    SpellCastProposal,
)
from domain.rules.dice import DiceRoller
from domain.space.board import Board, Spawns
from domain.space.square import Square
from domain.world.game import Game
from infrastructure.rules.loader import load_ruleset

_DATA = Path("data/rules/dnd5e-srd-5.2")


def _id(name: str) -> CharacterId:
    return CharacterId(f"id-{name}")


def _fighter() -> Character:
    return Character(
        id=_id("fighter"),
        name="Fighter",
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
        equipped_weapon=Weapon(
            weapon_id="longsword",
            name="Longsword",
            damage_die_count=1,
            damage_die_size=8,
            range_ft=5,
        ),
    )


def _wizard() -> Character:
    wizard = Character(
        id=_id("wizard"),
        name="Wizard",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=1,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=13,
            constitution=12,
            intelligence=16,
            wisdom=10,
            charisma=10,
        ),
        armor_class=11,
        speed_ft=30,
        hit_points=HitPoints(current=8, maximum=8),
    )
    wizard.prepare_spells(["fire_bolt"], ["magic_missile", "thunderwave"])
    return wizard


def _cleric() -> Character:
    cleric = Character(
        id=_id("cleric"),
        name="Cleric",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.CLERIC,
        level=1,
        ability_scores=AbilityScores(
            strength=10,
            dexterity=10,
            constitution=12,
            intelligence=10,
            wisdom=16,
            charisma=10,
        ),
        armor_class=12,
        speed_ft=30,
        hit_points=HitPoints(current=12, maximum=12),
    )
    cleric.prepare_spells(["sacred_flame"], ["bless", "cure_wounds"])
    return cleric


def _goblin(name: str) -> Character:
    return Character(
        id=_id(name),
        name=name.title(),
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
        equipped_weapon=Weapon(
            weapon_id="scimitar",
            name="Scimitar",
            damage_die_count=1,
            damage_die_size=6,
            range_ft=5,
        ),
    )


@dataclass
class RunResult:
    """A seeded run's event stream plus the state the invariants read."""

    events: list[dict[str, object]]
    game: Game
    combat: Combat
    initial_hp: dict[str, int] = field(default_factory=dict)


def _build_scene() -> tuple[Game, CombatEngine, EventCollector, Combat]:
    """The fixed property scene: fighter, wizard, cleric vs two goblins."""
    party = (_fighter(), _wizard(), _cleric())
    enemies = (_goblin("goblin one"), _goblin("goblin two"))
    game = Game(
        game_id=GameId("id-game"),
        campaign_id=CampaignId("id-campaign"),
        campaign_name="Property",
        seed=1,
    )
    for member in (*party, *enemies):
        if member.character_type is CharacterType.MONSTER:
            game.add_enemy(member)
        else:
            game.add_party_member(member)
    engine = CombatEngine(DiceRoller(seed=0), ruleset=load_ruleset(_DATA))
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
        board=Board(10, 10),
        spawns=Spawns(
            party=(Square(0, 0), Square(0, 1), Square(0, 2)),
            enemies=(Square(1, 0), Square(1, 1)),
        ),
    )
    collector.drain()  # the setup events are not part of the play
    return game, engine, collector, combat


def _living(game: Game, ids: tuple[CharacterId, ...]) -> CharacterId | None:
    for character_id in ids:
        if not game.characters[character_id].is_dead() and game.characters[
            character_id
        ].hit_points.current > 0:
            return character_id
    return None


def _candidates(
    rng: random.Random, game: Game, combat: Combat, actor: Character
) -> list[object]:
    """Candidate proposals for the actor, in a PRNG-shuffled order."""
    side = game.side_of(actor.id)
    foes = game.enemy_ids if side == "party" else game.party_ids
    own = game.party_ids if side == "party" else game.enemy_ids
    enemies = tuple(
        enemy_id
        for enemy_id in foes
        if not game.characters[enemy_id].is_dead()
        and game.characters[enemy_id].hit_points.current > 0
    )
    allies = tuple(
        ally_id
        for ally_id in own
        if not game.characters[ally_id].is_dead()
    )
    proposals: list[object] = []
    if actor.character_class is CharacterClass.WIZARD:
        target = enemies[0] if enemies else None
        proposals += [
            SpellCastProposal(actor_id=actor.id, spell_id="fire_bolt", target_id=target),
            SpellCastProposal(
                actor_id=actor.id,
                spell_id="magic_missile",
                slot_level=1,
                target_id=target,
            ),
            SpellCastProposal(actor_id=actor.id, spell_id="thunderwave", slot_level=1),
            GenericActionProposal(actor_id=actor.id, action_type=ActionType.DODGE),
            GenericActionProposal(actor_id=actor.id, action_type=ActionType.DISENGAGE),
        ]
    elif actor.character_class is CharacterClass.CLERIC:
        target = enemies[0] if enemies else None
        proposals += [
            SpellCastProposal(
                actor_id=actor.id, spell_id="sacred_flame", target_id=target
            ),
            SpellCastProposal(
                actor_id=actor.id,
                spell_id="bless",
                slot_level=1,
                target_id=allies[0] if allies else None,
            ),
            SpellCastProposal(
                actor_id=actor.id, spell_id="cure_wounds", slot_level=1, target_id=actor.id
            ),
            GenericActionProposal(actor_id=actor.id, action_type=ActionType.DODGE),
            GenericActionProposal(
                actor_id=actor.id,
                action_type=ActionType.HELP,
                target_id=next((a for a in allies if a != actor.id), None),
            ),
        ]
    else:
        target = enemies[0] if enemies else None
        proposals += [
            AttackProposal(actor_id=actor.id, target_id=target),
            GenericActionProposal(actor_id=actor.id, action_type=ActionType.DODGE),
            GenericActionProposal(actor_id=actor.id, action_type=ActionType.DASH),
            GenericActionProposal(actor_id=actor.id, action_type=ActionType.DISENGAGE),
            GenericActionProposal(
                actor_id=actor.id,
                action_type=ActionType.HELP,
                target_id=next((a for a in allies if a != actor.id), None),
            ),
            GenericActionProposal(
                actor_id=actor.id, action_type=ActionType.GRAPPLE, target_id=target
            ),
            GenericActionProposal(
                actor_id=actor.id, action_type=ActionType.SHOVE, target_id=target
            ),
            GenericActionProposal(actor_id=actor.id, action_type=ActionType.SEARCH),
            GenericActionProposal(
                actor_id=actor.id,
                action_type=ActionType.ABILITY_CHECK,
                ability=AbilityType.WISDOM,
                dc=10,
            ),
        ]
    rng.shuffle(proposals)
    return proposals


def _run_full(seed: int, turns: int) -> RunResult:
    """The seeded play: `turns` turns of PRNG-chosen legal actions."""
    game, engine, collector, combat = _build_scene()
    rng = random.Random(seed)
    initial_hp = {
        str(character_id): character.hit_points.current
        for character_id, character in game.characters.items()
    }
    for _ in range(turns):
        if combat.status is not combat.status.ACTIVE:
            break
        actor_id = combat.active_actor()
        actor = game.characters[actor_id]
        if not actor.is_dead() and not actor.is_defeated():
            # A dying actor's turn is their death save (R5): no proposals.
            for proposal in _candidates(rng, game, combat, actor):
                engine.resolve(game, combat, proposal, collector)
                if combat.economy.action_taken or combat.economy.bonus_action_taken:
                    break  # the turn's action is spent; keep the turn
        engine.advance_turn(game, combat, collector)
    return RunResult(
        events=[
            {"event_type": envelope.event_type, **envelope.payload}
            for envelope in collector.events
        ],
        game=game,
        combat=combat,
        initial_hp=initial_hp,
    )


def run_seeded_combat(seed: int, turns: int) -> list[dict]:
    """The seeded run's event stream as payload dicts (the public interface).

    Each dict is the event's payload plus its ``event_type`` key, so the
    stream is self-describing and JSON-serializable in a fixed key order.
    """
    return _run_full(seed, turns).events
