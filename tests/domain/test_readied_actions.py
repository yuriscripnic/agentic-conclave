"""Readied actions: closed vocabularies, trigger matching, reaction resolution (Task 2)."""

from __future__ import annotations

from collections.abc import Sequence

from application.commands import SubmitActionCommand
from application.game_service import GameService
from domain.character.abilities import AbilityScores
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.engine import CombatEngine
from domain.combat.state import (
    OpportunityAttackTrigger,
    ReadiedActionState,
    ReadiedActionTrigger,
)
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.events.events import ReadiedActionDeclined
from domain.rules.actions.base import (
    ACTION_CATEGORY,
    READY_RESPONSES,
    READY_TRIGGERS,
    ActionCategory,
    ActionEconomy,
    ActionType,
    GenericActionProposal,
    MoveProposal,
    ReadiedAttackProposal,
    ReadyResponse,
    ReadyTrigger,
)
from domain.rules.actions.reaction import build_reaction_proposal
from domain.rules.dice import DiceRoller
from domain.space.board import Board, Spawns
from domain.space.square import Square
from domain.world.game import Game
from infrastructure.events.in_memory import InMemoryEventRepository
from infrastructure.persistence.in_memory import InMemoryGameRepository


def _weapon(weapon_id: str, name: str, die_size: int, range_ft: int = 5) -> Weapon:
    return Weapon(
        weapon_id=weapon_id,
        name=name,
        damage_die_count=1,
        damage_die_size=die_size,
        range_ft=range_ft,
    )


def _fighter(name: str = "Arin") -> Character:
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
        campaign_name="Readied Actions",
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
    order: Sequence[CharacterId],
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
    entries = {entry.character_id: entry for entry in combat.entries}
    combat.entries = [entries[character_id] for character_id in order]
    combat.turn_index = 0
    combat.economy = ActionEconomy(
        movement_budget_ft=game.characters[order[0]].speed_ft
    )
    collector.drain()
    return game, engine, combat, collector


def _event_types(collector: EventCollector) -> list[str]:
    return [event.event_type for event in collector.events]


def test_structured_ready_stores_trigger_and_response() -> None:
    assert READY_TRIGGERS == frozenset(
        {"hostile_enters_reach", "hostile_leaves_reach"}
    )
    assert READY_RESPONSES == frozenset({"weapon_attack"})
    assert ReadyTrigger.HOSTILE_ENTERS_REACH == "hostile_enters_reach"
    assert ReadyResponse.WEAPON_ATTACK == "weapon_attack"
    assert ACTION_CATEGORY[ActionType.READIED_ATTACK] is ActionCategory.REACTION

    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, fighter, goblin, order=[fighter.id, goblin.id]
    )
    proposal = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_enters_reach",
        ready_response="weapon_attack",
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    assert combat.readied[fighter.id] == ReadiedActionState(
        trigger="hostile_enters_reach", response="weapon_attack"
    )
    readied = [e for e in collector.events if e.event_type == "readied_action"][-1]
    assert readied.payload["trigger"] == "hostile_enters_reach"
    assert readied.payload["response"] == "weapon_attack"

    # A structured trigger with no explicit response defaults to weapon_attack.
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, fighter, goblin, order=[fighter.id, goblin.id]
    )
    defaulted = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_enters_reach",
    )
    assert engine.resolve(game, combat, defaulted, collector).valid
    assert combat.readied[fighter.id] == ReadiedActionState(
        trigger="hostile_enters_reach", response="weapon_attack"
    )


def test_legacy_free_text_trigger_is_kept_and_never_fires() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0,
        fighter,
        goblin,
        order=[fighter.id, goblin.id],
        enemy_spawns=(Square(3, 0),),
    )
    ready = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="when the goblin moves",
    )
    assert engine.resolve(game, combat, ready, collector).valid
    assert combat.readied[fighter.id] == ReadiedActionState(
        trigger="when the goblin moves", response=""
    )
    readied = [e for e in collector.events if e.event_type == "readied_action"][-1]
    assert readied.payload["response"] == ""

    engine.advance_turn(game, combat, collector)  # goblin's turn
    assert combat.active_actor() == goblin.id
    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(1, 0)),
        collector,
    )
    assert move.valid, move.reason
    # The free-text trigger holds its mark but never fires.
    assert combat.pending_reactions == []
    assert "readied_action_triggered" not in _event_types(collector)
    assert combat.readied[fighter.id] == ReadiedActionState(
        trigger="when the goblin moves", response=""
    )


def test_unknown_trigger_response_is_rejected() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, fighter, goblin, order=[fighter.id, goblin.id]
    )
    unknown = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_enters_reach",
        ready_response="spell",
    )
    result = engine.resolve(game, combat, unknown, collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")
    assert combat.readied == {}
    assert combat.economy.action_taken is False

    structured_empty = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_enters_reach",
        ready_response="",
    )
    assert (
        engine.validate(game, combat, structured_empty).error_code == "invalid_action"
    )

    free_text_response = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="when the goblin moves",
        ready_response="weapon_attack",
    )
    result = engine.resolve(game, combat, free_text_response, collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")
    assert combat.readied == {}


def test_hostile_entering_reach_raises_readied_trigger() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0,
        fighter,
        goblin,
        order=[fighter.id, goblin.id],
        enemy_spawns=(Square(3, 0),),
    )
    ready = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_enters_reach",
    )
    assert engine.resolve(game, combat, ready, collector).valid
    engine.advance_turn(game, combat, collector)
    assert combat.active_actor() == goblin.id

    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(1, 0)),
        collector,
    )
    assert move.valid, move.reason
    assert combat.pending_reactions == [
        ReadiedActionTrigger(
            actor_id=fighter.id,
            trigger="hostile_enters_reach",
            target_id=goblin.id,
        )
    ]
    triggered = [
        e for e in collector.events if e.event_type == "readied_action_triggered"
    ]
    assert len(triggered) == 1
    assert triggered[0].payload == {
        "actor_id": str(fighter.id),
        "trigger": "hostile_enters_reach",
        "target_id": str(goblin.id),
    }
    # Raising the trigger does not spend the reaction or consume the mark.
    assert combat.can_take_reaction(fighter.id) is True
    assert combat.readied[fighter.id] == ReadiedActionState(
        trigger="hostile_enters_reach", response="weapon_attack"
    )


def test_hostile_leaving_reach_raises_readied_trigger() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, fighter, goblin, order=[fighter.id, goblin.id]
    )
    ready = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_leaves_reach",
    )
    assert engine.resolve(game, combat, ready, collector).valid
    engine.advance_turn(game, combat, collector)
    assert combat.active_actor() == goblin.id

    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(3, 0)),
        collector,
    )
    assert move.valid, move.reason
    # Opportunity-attack triggers are appended first, then readied triggers.
    assert combat.pending_reactions == [
        OpportunityAttackTrigger(
            mover_id=goblin.id,
            enemy_id=fighter.id,
            from_square=Square(1, 0),
            to_square=Square(3, 0),
        ),
        ReadiedActionTrigger(
            actor_id=fighter.id,
            trigger="hostile_leaves_reach",
            target_id=goblin.id,
        ),
    ]
    triggered = [
        e for e in collector.events if e.event_type == "readied_action_triggered"
    ]
    assert len(triggered) == 1
    assert triggered[0].payload["trigger"] == "hostile_leaves_reach"


def test_readied_trigger_does_not_depend_on_disengage() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, fighter, goblin, order=[fighter.id, goblin.id]
    )
    ready = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_leaves_reach",
    )
    assert engine.resolve(game, combat, ready, collector).valid
    engine.advance_turn(game, combat, collector)
    assert combat.active_actor() == goblin.id

    disengage = GenericActionProposal(
        actor_id=goblin.id, action_type=ActionType.DISENGAGE
    )
    assert engine.resolve(game, combat, disengage, collector).valid
    assert goblin.id in combat.disengaging

    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(3, 0)),
        collector,
    )
    assert move.valid, move.reason
    # Disengage suppresses the opportunity attack, never the readied trigger.
    assert combat.pending_reactions == [
        ReadiedActionTrigger(
            actor_id=fighter.id,
            trigger="hostile_leaves_reach",
            target_id=goblin.id,
        )
    ]
    assert "readied_action_triggered" in _event_types(collector)


def test_readied_trigger_requires_unspent_reaction() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0,
        fighter,
        goblin,
        order=[fighter.id, goblin.id],
        enemy_spawns=(Square(3, 0),),
    )
    ready = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_enters_reach",
    )
    assert engine.resolve(game, combat, ready, collector).valid
    combat.spend_reaction(fighter.id)
    engine.advance_turn(game, combat, collector)

    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(1, 0)),
        collector,
    )
    assert move.valid, move.reason
    assert combat.pending_reactions == []
    assert "readied_action_triggered" not in _event_types(collector)


def test_hidden_mover_raises_no_readied_trigger() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0,
        fighter,
        goblin,
        order=[fighter.id, goblin.id],
        enemy_spawns=(Square(3, 0),),
    )
    ready = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_enters_reach",
    )
    assert engine.resolve(game, combat, ready, collector).valid
    engine.advance_turn(game, combat, collector)
    combat.hidden.add(goblin.id)

    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(1, 0)),
        collector,
    )
    assert move.valid, move.reason
    assert combat.pending_reactions == []
    assert "readied_action_triggered" not in _event_types(collector)


def test_readied_triggers_follow_positions_order() -> None:
    first = _fighter("First")
    second = _fighter("Second")
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0,
        first,
        second,
        goblin,
        order=[first.id, second.id, goblin.id],
        party_spawns=(Square(0, 0), Square(2, 0)),
        enemy_spawns=(Square(4, 0),),
    )
    for owner in (first, second):
        ready = GenericActionProposal(
            actor_id=owner.id,
            action_type=ActionType.READY,
            trigger="hostile_enters_reach",
        )
        assert engine.resolve(game, combat, ready, collector).valid
        engine.advance_turn(game, combat, collector)
    assert combat.active_actor() == goblin.id

    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(1, 0)),
        collector,
    )
    assert move.valid, move.reason
    assert combat.pending_reactions == [
        ReadiedActionTrigger(
            actor_id=first.id,
            trigger="hostile_enters_reach",
            target_id=goblin.id,
        ),
        ReadiedActionTrigger(
            actor_id=second.id,
            trigger="hostile_enters_reach",
            target_id=goblin.id,
        ),
    ]


def test_readied_attack_proposal_resolves_as_reaction_and_consumes_mark() -> None:
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3, 15])  # initiative, then a hitting attack roll
    game, engine, combat, collector = _scene(
        seed,
        fighter,
        goblin,
        order=[fighter.id, goblin.id],
        enemy_spawns=(Square(3, 0),),
    )
    ready = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_enters_reach",
    )
    assert engine.resolve(game, combat, ready, collector).valid
    engine.advance_turn(game, combat, collector)
    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(1, 0)),
        collector,
    )
    assert move.valid, move.reason
    trigger = combat.pending_reactions[0]
    assert isinstance(trigger, ReadiedActionTrigger)

    proposal = build_reaction_proposal(trigger, None)
    assert isinstance(proposal, ReadiedAttackProposal)
    assert proposal.action_type is ActionType.READIED_ATTACK
    assert (proposal.actor_id, proposal.target_id) == (fighter.id, goblin.id)

    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    assert combat.can_take_reaction(fighter.id) is False
    assert fighter.id in combat.reaction_used
    assert fighter.id not in combat.readied
    resolved = [
        e for e in collector.events if e.event_type == "attack_resolved"
    ][-1]
    assert resolved.payload["hit"] is True


def test_readied_attack_rejection_keeps_mark_and_spends_no_reaction() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0, fighter, goblin, order=[fighter.id, goblin.id]
    )
    ready = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_leaves_reach",
    )
    assert engine.resolve(game, combat, ready, collector).valid
    engine.advance_turn(game, combat, collector)
    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(3, 0)),
        collector,
    )
    assert move.valid, move.reason
    trigger = next(
        t for t in combat.pending_reactions if isinstance(t, ReadiedActionTrigger)
    )
    proposal = build_reaction_proposal(trigger, None)
    assert isinstance(proposal, ReadiedAttackProposal)

    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "out_of_range")
    assert combat.can_take_reaction(fighter.id) is True
    assert fighter.id not in combat.reaction_used
    assert combat.readied[fighter.id] == ReadiedActionState(
        trigger="hostile_leaves_reach", response="weapon_attack"
    )
    assert [e for e in collector.events if e.event_type == "attack_resolved"] == []


def test_readied_decline_keeps_mark() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        0,
        fighter,
        goblin,
        order=[fighter.id, goblin.id],
        enemy_spawns=(Square(3, 0),),
    )
    ready = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_enters_reach",
    )
    assert engine.resolve(game, combat, ready, collector).valid
    engine.advance_turn(game, combat, collector)
    assert engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(1, 0)),
        collector,
    ).valid
    trigger = combat.pending_reactions[0]
    assert isinstance(trigger, ReadiedActionTrigger)

    collector.record(
        ReadiedActionDeclined(
            actor_id=trigger.actor_id,
            trigger=trigger.trigger,
            target_id=trigger.target_id,
        )
    )
    declined = [
        e for e in collector.events if e.event_type == "readied_action_declined"
    ][-1]
    assert declined.payload == {
        "actor_id": str(fighter.id),
        "trigger": "hostile_enters_reach",
        "target_id": str(goblin.id),
    }
    assert combat.readied[fighter.id] == ReadiedActionState(
        trigger="hostile_enters_reach", response="weapon_attack"
    )
    assert combat.can_take_reaction(fighter.id) is True


def test_submit_action_command_carries_ready_response() -> None:
    events = InMemoryEventRepository()
    service = GameService(InMemoryGameRepository(events), events)
    proposal = service._proposal_from(  # noqa: SLF001 - boundary carry pin
        SubmitActionCommand(
            game_id=GameId.generate(),
            actor_id=CharacterId.generate(),
            action_type="ready",
            trigger="hostile_enters_reach",
            ready_response="weapon_attack",
        )
    )
    assert isinstance(proposal, GenericActionProposal)
    assert proposal.trigger == "hostile_enters_reach"
    assert proposal.ready_response == "weapon_attack"
