"""Opportunity attacks: action type, reaction pool, validation path (Tasks 1-2)."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from domain.character.abilities import AbilityScores
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.engine import CombatEngine
from domain.combat.state import OpportunityAttackTrigger
from domain.common.errors import ActionNotAvailableError
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.events.events import OpportunityAttackDeclined
from domain.rules.actions.base import (
    ACTION_CATEGORY,
    ActionCategory,
    ActionEconomy,
    ActionType,
    AttackProposal,
    GenericActionProposal,
    MoveProposal,
    OpportunityAttackProposal,
)
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.dice import DiceRoller
from domain.space.board import Board, Spawns
from domain.space.square import Square
from domain.world.game import Game

# --- Task 1: the opportunity attack action type and proposal -------------------


def test_opportunity_attack_is_a_reaction_category_action() -> None:
    assert ActionType.OPPORTUNITY_ATTACK == "opportunity_attack"
    assert ACTION_CATEGORY[ActionType.OPPORTUNITY_ATTACK] is ActionCategory.REACTION


def test_opportunity_attack_proposal_carries_attack_fields() -> None:
    proposal = OpportunityAttackProposal(
        actor_id=CharacterId("fighter-1"),
        target_id=CharacterId("goblin-1"),
        weapon_id="longsword",
    )
    assert isinstance(proposal, AttackProposal)
    assert proposal.action_type is ActionType.OPPORTUNITY_ATTACK
    assert proposal.weapon_id == "longsword"


# --- Task 2: reaction pool and reaction validation path ------------------------


def _weapon(weapon_id: str, name: str, die_size: int, range_ft: int = 5) -> Weapon:
    return Weapon(
        weapon_id=weapon_id,
        name=name,
        damage_die_count=1,
        damage_die_size=die_size,
        range_ft=range_ft,
    )


def _fighter(name: str = "Arin", level: int = 1) -> Character:
    return Character(
        id=CharacterId.generate(),
        name=name,
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=level,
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
        equipped_weapon=_weapon("longsword", "Longsword", 8),
    )


def _goblin(name: str = "Goblin", hp: int = 7) -> Character:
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
        hit_points=HitPoints(current=hp, maximum=hp),
        equipped_weapon=_weapon("scimitar", "Scimitar", 6),
    )


def _game(*members: Character) -> Game:
    game = Game(
        game_id=GameId.generate(),
        campaign_id=CampaignId.generate(),
        campaign_name="Opportunity Attack",
        seed=1,
    )
    for member in members:
        if member.character_type is CharacterType.MONSTER:
            game.add_enemy(member)
        else:
            game.add_party_member(member)
    return game


def _seed_with_rolls(rolls: list[int]) -> int:
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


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
        combat.economy = ActionEconomy(
            movement_budget_ft=game.characters[order[0]].speed_ft
        )
    collector.drain()
    return game, engine, combat, collector


def test_reaction_pool_spends_once_per_round() -> None:
    fighter = _fighter()
    ally = _fighter("Brix")
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        3, fighter, ally, goblin, order=[fighter.id, ally.id, goblin.id]
    )
    assert combat.active_actor() == fighter.id

    # The goblin reacts on the fighter's turn; the pool records one spend.
    assert combat.can_take_reaction(goblin.id) is True
    assert combat.can_take_reaction(fighter.id) is True  # pools are per combatant
    combat.spend_reaction(goblin.id)
    assert combat.can_take_reaction(goblin.id) is False
    assert goblin.id in combat.reaction_used
    assert combat.can_take_reaction(fighter.id) is True
    with pytest.raises(ActionNotAvailableError):
        combat.spend_reaction(goblin.id)

    # Another combatant's turn start does not restore it ...
    engine.advance_turn(game, combat, collector)  # the ally's turn
    assert combat.active_actor() == ally.id
    assert combat.can_take_reaction(goblin.id) is False

    # ... the spender's own next turn start does.
    engine.advance_turn(game, combat, collector)  # the goblin's turn
    assert combat.active_actor() == goblin.id
    assert combat.can_take_reaction(goblin.id) is True
    assert goblin.id not in combat.reaction_used


def test_reaction_available_again_after_own_turn_starts() -> None:
    hero = _fighter()
    goblin = _goblin(hp=30)
    seed = _seed_with_rolls([15, 3, 15])  # init, then a hitting attack roll
    game, engine, combat, collector = _scene(
        seed, hero, goblin, order=[goblin.id, hero.id]
    )
    assert combat.active_actor() == goblin.id
    proposal = OpportunityAttackProposal(actor_id=hero.id, target_id=goblin.id)

    first = engine.resolve(game, combat, proposal, collector)
    assert first.valid, first.reason
    assert combat.can_take_reaction(hero.id) is False
    second = engine.validate(game, combat, proposal)
    assert (second.valid, second.error_code) == (False, "action_unavailable")

    engine.advance_turn(game, combat, collector)  # the hero's own turn starts
    assert combat.active_actor() == hero.id
    assert combat.can_take_reaction(hero.id) is True
    assert engine.validate(game, combat, proposal).valid


def test_rejection_path_does_not_spend_reaction() -> None:
    hero = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([3, 15])  # init rolls only; no attack roll needed
    game, engine, combat, collector = _scene(
        seed,
        hero,
        goblin,
        order=[goblin.id, hero.id],
        enemy_spawns=(Square(5, 0),),  # 25 ft away: out of reach
    )
    assert combat.active_actor() == goblin.id
    proposal = OpportunityAttackProposal(actor_id=hero.id, target_id=goblin.id)

    result = engine.validate(game, combat, proposal)
    assert (result.valid, result.error_code) == (False, "out_of_range")
    assert combat.reaction_used == set()
    assert combat.can_take_reaction(hero.id) is True
    assert combat.economy.action_taken is False
    assert not [
        event for event in collector.events if event.event_type == "action_rejected"
    ]


def test_rejected_opportunity_attack_does_not_spend_reaction() -> None:
    hero = _fighter()
    ally = _fighter("Brix")
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, hero, ally, goblin, order=[goblin.id, hero.id, ally.id]
    )
    proposal = OpportunityAttackProposal(actor_id=hero.id, target_id=ally.id)

    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_target")
    assert combat.reaction_used == set()
    assert combat.can_take_reaction(hero.id) is True
    rejected = [
        event for event in collector.events if event.event_type == "action_rejected"
    ]
    assert rejected[-1].payload["action_type"] == "opportunity_attack"


def test_second_reaction_same_round_is_rejected() -> None:
    hero = _fighter()
    goblin = _goblin(hp=30)
    seed = _seed_with_rolls([15, 3, 15])
    game, engine, combat, collector = _scene(
        seed, hero, goblin, order=[goblin.id, hero.id]
    )
    proposal = OpportunityAttackProposal(actor_id=hero.id, target_id=goblin.id)
    assert engine.resolve(game, combat, proposal, collector).valid

    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")
    assert combat.reaction_used == {hero.id}
    rejected = [
        event for event in collector.events if event.event_type == "action_rejected"
    ]
    assert rejected[-1].payload["action_type"] == "opportunity_attack"


def test_incapacitated_combatant_cannot_take_a_reaction() -> None:
    hero = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, hero, goblin, order=[goblin.id, hero.id]
    )
    hero.add_condition(ActiveCondition(type=ConditionType.INCAPACITATED))
    proposal = OpportunityAttackProposal(actor_id=hero.id, target_id=goblin.id)

    result = engine.validate(game, combat, proposal)
    assert (result.valid, result.error_code) == (False, "action_unavailable")
    assert combat.reaction_used == set()
    assert combat.can_take_reaction(hero.id) is True


def test_opportunity_attack_resolves_through_attack_chain() -> None:
    hero = _fighter()
    goblin = _goblin(hp=20)
    seed = _seed_with_rolls([15, 3, 15])  # init, then a hitting attack roll
    game, engine, combat, collector = _scene(
        seed, hero, goblin, order=[goblin.id, hero.id]
    )
    # The goblin leaves the hero's 5 ft reach; the reaction resolves while it
    # is still within reach (the attack interrupts the move).
    assert combat.positions[hero.id] == Square(0, 0)
    assert combat.positions[goblin.id] == Square(1, 0)
    proposal = OpportunityAttackProposal(actor_id=hero.id, target_id=goblin.id)

    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    types = [event.event_type for event in collector.events]
    assert "attack_resolved" in types
    assert "damage_applied" in types
    resolved = [
        event for event in collector.events if event.event_type == "attack_resolved"
    ][-1]
    assert resolved.payload["attacker_id"] == str(hero.id)
    assert resolved.payload["target_id"] == str(goblin.id)
    assert resolved.payload["hit"] is True
    assert goblin.hit_points.current < 20
    assert combat.reaction_used == {hero.id}
    assert combat.can_take_reaction(hero.id) is False
    assert combat.economy.action_taken is False


def test_opportunity_attack_with_extra_attack_makes_one_attack() -> None:
    # SRD: an opportunity attack is one attack; Extra Attack applies to the
    # Attack action, not the reaction.
    hero = _fighter(level=5)
    goblin = _goblin(hp=30)
    seed = _seed_after_init_rolls([15])
    game, engine, combat, collector = _scene(
        seed, hero, goblin, order=[goblin.id, hero.id]
    )
    assert combat.active_actor() == goblin.id
    proposal = OpportunityAttackProposal(actor_id=hero.id, target_id=goblin.id)

    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    resolved = [
        event for event in collector.events if event.event_type == "attack_resolved"
    ]
    assert len(resolved) == 1
    assert resolved[0].payload["hit"] is True
    assert (
        len(
            [
                event
                for event in collector.events
                if event.event_type == "damage_applied"
            ]
        )
        == 1
    )


# --- Task 3: MoveResolver trigger scan + events --------------------------------


def test_leaving_reach_appends_one_trigger_per_hostile_enemy() -> None:
    fighter = _fighter()
    ally = _fighter("Brix")
    first = _goblin("Goblin One")
    second = _goblin("Goblin Two")
    game, engine, combat, collector = _scene(
        0,
        fighter,
        ally,
        first,
        second,
        order=[fighter.id, ally.id, first.id, second.id],
        party_spawns=(Square(0, 0), Square(2, 0)),
        enemy_spawns=(Square(1, 0), Square(1, 1)),
    )
    assert combat.active_actor() == fighter.id
    result = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=fighter.id, square=Square(0, 3)),
        collector,
    )
    assert result.valid, result.reason
    assert [trigger.enemy_id for trigger in combat.pending_reactions] == [
        first.id,
        second.id,
    ]
    assert all(
        trigger.mover_id == fighter.id for trigger in combat.pending_reactions
    )
    triggered = [
        event
        for event in collector.events
        if event.event_type == "opportunity_attack_triggered"
    ]
    assert [event.payload["enemy_id"] for event in triggered] == [
        str(first.id),
        str(second.id),
    ]


def test_disengaging_move_raises_no_trigger() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, fighter, goblin, order=[fighter.id, goblin.id]
    )
    disengage = engine.resolve(
        game,
        combat,
        GenericActionProposal(actor_id=fighter.id, action_type=ActionType.DISENGAGE),
        collector,
    )
    assert disengage.valid, disengage.reason
    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=fighter.id, square=Square(0, 2)),
        collector,
    )
    assert move.valid, move.reason
    assert combat.pending_reactions == []
    assert "opportunity_attack_triggered" not in [
        event.event_type for event in collector.events
    ]


def test_move_within_reach_raises_no_trigger() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, fighter, goblin, order=[fighter.id, goblin.id]
    )
    result = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=fighter.id, square=Square(0, 1)),
        collector,
    )
    assert result.valid, result.reason
    assert combat.pending_reactions == []


def test_trigger_records_from_and_to_squares() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, fighter, goblin, order=[fighter.id, goblin.id]
    )
    destination = Square(1, 3)
    result = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=fighter.id, square=destination),
        collector,
    )
    assert result.valid, result.reason
    assert combat.pending_reactions == [
        OpportunityAttackTrigger(
            mover_id=fighter.id,
            enemy_id=goblin.id,
            from_square=Square(0, 0),
            to_square=destination,
        )
    ]
    event = [
        event
        for event in collector.events
        if event.event_type == "opportunity_attack_triggered"
    ][-1]
    assert event.payload == {
        "mover_id": str(fighter.id),
        "enemy_id": str(goblin.id),
        "from_square": {"x": 0, "y": 0},
        "to_square": {"x": 1, "y": 3},
    }


def test_hidden_mover_raises_no_trigger() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, fighter, goblin, order=[fighter.id, goblin.id]
    )
    combat.hidden.add(fighter.id)
    result = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=fighter.id, square=Square(0, 2)),
        collector,
    )
    assert result.valid, result.reason
    assert combat.pending_reactions == []
    assert "opportunity_attack_triggered" not in [
        event.event_type for event in collector.events
    ]


def test_incapacitated_enemy_raises_no_trigger() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, fighter, goblin, order=[fighter.id, goblin.id]
    )
    goblin.add_condition(ActiveCondition(type=ConditionType.INCAPACITATED))
    result = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=fighter.id, square=Square(0, 2)),
        collector,
    )
    assert result.valid, result.reason
    assert combat.pending_reactions == []
    assert "opportunity_attack_triggered" not in [
        event.event_type for event in collector.events
    ]


def test_opportunity_attack_declined_event_carries_enemy_and_mover() -> None:
    enemy = CharacterId("goblin-1")
    mover = CharacterId("fighter-1")
    event = OpportunityAttackDeclined(enemy_id=enemy, mover_id=mover)
    assert event.event_type == "opportunity_attack_declined"
    assert event.to_payload() == {
        "enemy_id": "goblin-1",
        "mover_id": "fighter-1",
    }


# --- Task 4 review round 1: provoking-square condition geometry ---------------


def _seed_after_init_rolls(rolls: list[int]) -> int:
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        roller.roll_d20()
        roller.roll_d20()  # init rolls are overridden by the forced order
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested tail rolls")


def test_opportunity_attack_condition_advantage_uses_provoking_square() -> None:
    """A prone mover gets the within-5-ft advantage from the provoking square.

    The goblin was adjacent (1,0) before moving to (3,0); the post-move
    position is 15 ft away. With advantage the seeded rolls [3, 15] keep 15
    (hit); with post-move geometry prone would impose DISADVANTAGE and keep 3
    (miss).
    """
    hero = _fighter()
    goblin = _goblin(hp=30)
    seed = _seed_after_init_rolls([3, 15])
    game, engine, combat, collector = _scene(
        seed, hero, goblin, order=[goblin.id, hero.id]
    )
    goblin.add_condition(ActiveCondition(type=ConditionType.PRONE))
    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(3, 0)),
        collector,
    )
    assert move.valid, move.reason
    assert len(combat.pending_reactions) == 1
    trigger = combat.pending_reactions[0]
    proposal = OpportunityAttackProposal(
        actor_id=hero.id,
        target_id=goblin.id,
        provoking_square=trigger.from_square,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    resolved = [
        event for event in collector.events if event.event_type == "attack_resolved"
    ][-1]
    assert resolved.payload["hit"] is True


def test_opportunity_attack_auto_crit_uses_provoking_square() -> None:
    """A paralyzed mover still triggers the adjacent auto-crit path.

    Paralyzed combatants cannot move, so the post-move state is staged
    directly: before the move the goblin was adjacent at (1,0), after it is
    15 ft away. The auto-crit path consumes no d20 (roll 0, critical hit).
    """
    hero = _fighter()
    goblin = _goblin(hp=30)
    game, engine, combat, collector = _scene(
        0, hero, goblin, order=[goblin.id, hero.id]
    )
    goblin.add_condition(ActiveCondition(type=ConditionType.PARALYZED))
    combat.positions[goblin.id] = Square(3, 0)
    proposal = OpportunityAttackProposal(
        actor_id=hero.id,
        target_id=goblin.id,
        provoking_square=Square(1, 0),
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    resolved = [
        event for event in collector.events if event.event_type == "attack_resolved"
    ][-1]
    assert resolved.payload["roll"] == 0
    assert resolved.payload["hit"] is True
    assert resolved.payload["critical"] is True
