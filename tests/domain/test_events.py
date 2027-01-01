from datetime import UTC, datetime

from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.base import BaseEvent
from domain.events.collector import EventCollector
from domain.character.abilities import AbilityType
from domain.events.events import (
    AbilityCheckRequested,
    AbilityCheckResolved,
    ActionRejected,
    AttackResolved,
    BlinkReturned,
    BlinkRolled,
    CombatEnded,
    CombatStarted,
    DamageApplied,
    DashResolved,
    DeathSaveFailed,
    DeathSaveResolved,
    DisengageResolved,
    DroppedUnconscious,
    DodgeResolved,
    GameCreated,
    GameStarted,
    HelpResolved,
    HideAttempted,
    HideResolved,
    HealingApplied,
    ItemUsed,
    LongRestCompleted,
    ReadiedAction,
    SavingThrowResolved,
    SearchRequested,
    SearchResolved,
    Stabilized,
    StabilizeRequested,
    StabilizeResolved,
    Teleported,
)
from domain.space.square import Square


def test_event_type_is_derived_snake_case() -> None:
    assert GameStarted().event_type == "game_started"
    assert ActionRejected(
        actor_id=CharacterId.generate(), action_type="attack", reason="no"
    ).event_type == "action_rejected"
    assert CombatEnded(winner_side="party", round_number=3).event_type == "combat_ended"


def test_base_event_is_usable_protocol_implementation() -> None:
    assert issubclass(GameStarted, BaseEvent)


def test_payload_serializes_ids_enums_and_tuples() -> None:
    campaign_id = CampaignId.generate()
    payload = GameCreated(campaign_id=campaign_id, seed=42).to_payload()
    assert payload["campaign_id"] == str(campaign_id)
    assert isinstance(payload["campaign_id"], str)
    assert payload["seed"] == 42

    participant = CharacterId.generate()
    started = CombatStarted(
        participant_ids=(participant,), round_number=1
    ).to_payload()
    assert started["participant_ids"] == [str(participant)]


def test_attack_resolved_payload() -> None:
    attacker = CharacterId.generate()
    target = CharacterId.generate()
    payload = AttackResolved(
        attacker_id=attacker,
        target_id=target,
        roll=15,
        attack_bonus=5,
        total=20,
        target_ac=13,
        hit=True,
        critical=False,
    ).to_payload()
    assert payload == {
        "attacker_id": str(attacker),
        "target_id": str(target),
        "roll": 15,
        "attack_bonus": 5,
        "total": 20,
        "target_ac": 13,
        "hit": True,
        "critical": False,
    }


def test_collector_assigns_contiguous_sequences_and_timestamps() -> None:
    game_id = GameId.generate()
    fixed = datetime(2026, 1, 1, tzinfo=UTC)
    collector = EventCollector(game_id=game_id, clock=lambda: fixed)

    first = collector.record(GameStarted())
    second = collector.record(
        DamageApplied(
            character_id=CharacterId.generate(), amount=4, hp_before=7, hp_after=3
        )
    )

    assert first.sequence == 1
    assert second.sequence == 2
    assert first.game_id == game_id
    assert first.occurred_at == "2026-01-01T00:00:00+00:00"
    assert first.event_type == "game_started"
    assert [e.sequence for e in collector.events] == [1, 2]


def test_drain_returns_pending_only_once() -> None:
    collector = EventCollector(game_id=GameId.generate())
    collector.record(GameStarted())

    drained = collector.drain()
    assert [e.event_type for e in drained] == ["game_started"]
    assert collector.drain() == []
    # history is retained for in-process inspection
    assert len(collector.events) == 1


def test_combat_ended_event_payload() -> None:
    payload = CombatEnded(winner_side="party", round_number=2).to_payload()
    assert payload == {"winner_side": "party", "round_number": 2}


def test_r3_check_events_serialize_ids_enums_and_optional_success() -> None:
    actor = CharacterId.generate()
    requested = AbilityCheckRequested(character_id=actor, ability=AbilityType.WISDOM)
    assert requested.event_type == "ability_check_requested"
    payload = requested.to_payload()
    assert payload["character_id"] == str(actor)
    assert payload["ability"] == "wisdom"
    assert payload["skill"] is None  # default: no skill tag

    tagged = AbilityCheckRequested(
        character_id=actor, ability=AbilityType.WISDOM, skill="perception"
    )
    assert tagged.to_payload()["skill"] == "perception"

    resolved = AbilityCheckResolved(
        character_id=actor, roll=7, modifier=1, total=8, dc=None, success=None
    )
    assert resolved.to_payload()["success"] is None

    saved = SavingThrowResolved(
        character_id=actor, roll=14, modifier=2, total=16, dc=13, success=True
    )
    payload = saved.to_payload()
    assert payload["dc"] == 13 and payload["success"] is True


def test_r3_state_and_item_events_serialize() -> None:
    actor = CharacterId.generate()
    ally = CharacterId.generate()
    events = [
        DashResolved(character_id=actor),
        DodgeResolved(character_id=actor),
        DisengageResolved(character_id=actor),
        HelpResolved(actor_id=actor, target_id=ally),
        HideAttempted(character_id=actor),
        HideResolved(character_id=actor, hidden=False),
        ReadiedAction(actor_id=actor, trigger="when it moves"),
        SearchRequested(character_id=actor),
        SearchResolved(character_id=actor, roll=11, modifier=1, total=12),
        ItemUsed(actor_id=actor, item_id="longsword"),
    ]
    assert [e.event_type for e in events] == [
        "dash_resolved",
        "dodge_resolved",
        "disengage_resolved",
        "help_resolved",
        "hide_attempted",
        "hide_resolved",
        "readied_action",
        "search_requested",
        "search_resolved",
        "item_used",
    ]
    assert HelpResolved(actor_id=actor, target_id=ally).to_payload() == {
        "actor_id": str(actor),
        "target_id": str(ally),
    }


def test_r5_life_and_death_events_serialize() -> None:
    character = CharacterId.generate()
    ally = CharacterId.generate()
    events = [
        DroppedUnconscious(character_id=character),
        DeathSaveFailed(character_id=character, automatic=True),
        DeathSaveResolved(character_id=character, roll=9, success=None),
        Stabilized(character_id=character),
        StabilizeRequested(actor_id=ally, target_id=character),
        StabilizeResolved(
            actor_id=ally,
            target_id=character,
            roll=12,
            modifier=2,
            total=14,
            success=True,
        ),
        HealingApplied(
            character_id=character, amount=6, hp_before=-3, hp_after=3
        ),
        LongRestCompleted(character_ids=(character, ally)),
    ]
    assert [e.event_type for e in events] == [
        "dropped_unconscious",
        "death_save_failed",
        "death_save_resolved",
        "stabilized",
        "stabilize_requested",
        "stabilize_resolved",
        "healing_applied",
        "long_rest_completed",
    ]
    assert DroppedUnconscious(character_id=character).to_payload() == {
        "character_id": str(character)
    }
    assert Stabilized(character_id=character).to_payload() == {
        "character_id": str(character)
    }
    assert DeathSaveFailed(character_id=character, automatic=False).to_payload() == {
        "character_id": str(character),
        "automatic": False,
    }
    assert DeathSaveResolved(
        character_id=character, roll=9, success=None
    ).to_payload() == {"character_id": str(character), "roll": 9, "success": None}
    assert StabilizeRequested(actor_id=ally, target_id=character).to_payload() == {
        "actor_id": str(ally),
        "target_id": str(character),
    }
    assert StabilizeResolved(
        actor_id=ally,
        target_id=character,
        roll=12,
        modifier=2,
        total=14,
        success=True,
    ).to_payload() == {
        "actor_id": str(ally),
        "target_id": str(character),
        "roll": 12,
        "modifier": 2,
        "total": 14,
        "success": True,
    }
    assert HealingApplied(
        character_id=character, amount=6, hp_before=-3, hp_after=3
    ).to_payload() == {
        "character_id": str(character),
        "amount": 6,
        "hp_before": -3,
        "hp_after": 3,
    }
    rest = LongRestCompleted(character_ids=(character, ally))
    assert rest.to_payload() == {
        "character_ids": [str(character), str(ally)]
    }


def test_damage_applied_payload_omits_zero_temp_fields() -> None:
    character = CharacterId.generate()
    payload = DamageApplied(
        character_id=character, amount=4, hp_before=7, hp_after=3
    ).to_payload()
    assert payload == {
        "character_id": str(character),
        "amount": 4,
        "hp_before": 7,
        "hp_after": 3,
        "damage_type": "",
    }
    assert "temp_hp_before" not in payload
    assert "temp_hp_after" not in payload

    # When temporary hp took part in the hit both fields are recorded.
    with_temp = DamageApplied(
        character_id=character,
        amount=4,
        hp_before=7,
        hp_after=3,
        damage_type="fire",
        temp_hp_before=5,
        temp_hp_after=1,
    ).to_payload()
    assert with_temp == {
        "character_id": str(character),
        "amount": 4,
        "hp_before": 7,
        "hp_after": 3,
        "damage_type": "fire",
        "temp_hp_before": 5,
        "temp_hp_after": 1,
    }


def test_teleported_event_payload_is_past_tense_square_pair() -> None:
    character = CharacterId.generate()
    event = Teleported(
        character_id=character,
        spell_id="misty_step",
        from_square=Square(0, 1),
        to_square=Square(6, 1),
    )
    assert event.event_type == "teleported"
    assert event.to_payload() == {
        "character_id": str(character),
        "spell_id": "misty_step",
        "from_square": {"x": 0, "y": 1},
        "to_square": {"x": 6, "y": 1},
    }


def test_blink_events_payloads_are_past_tense() -> None:
    character = CharacterId.generate()
    rolled = BlinkRolled(character_id=character, roll=5, vanished=True)
    assert rolled.event_type == "blink_rolled"
    assert rolled.to_payload() == {
        "character_id": str(character),
        "roll": 5,
        "vanished": True,
    }
    returned = BlinkReturned(character_id=character, to_square=Square(2, 3))
    assert returned.event_type == "blink_returned"
    assert returned.to_payload() == {
        "character_id": str(character),
        "to_square": {"x": 2, "y": 3},
    }
