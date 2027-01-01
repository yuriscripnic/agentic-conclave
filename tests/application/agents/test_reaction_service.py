"""ReactionTurnService tests: the agent decision pipeline for opportunity attacks.

No real LLM: every model response is scripted through FakeModelGateway.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from ai.agents.retry import RetryPolicy
from ai.agents.runtime import AgentRuntime
from ai.models.errors import ModelTimeoutError
from ai.models.fake import FakeModelGateway
from ai.models.profiles import ModelProfile, ModelProfileCatalog
from ai.models.types import ModelRequest, StructuredModelResponse
from application.agents.character_agent import (
    DECISION_SCHEMA,
    CharacterAgent,
    InvalidAgentDecisionError,
    ReactionContext,
)
from application.agents.perception import AgentPerception, OpponentBrief
from application.agents.profiles import AgentProfile, AgentProfileCatalog, AgentStats
from application.agents.reaction_service import ReactionTurnService
from application.commands import (
    AddCharacterCommand,
    CreateGameCommand,
    SubmitActionCommand,
    WeaponSpec,
)
from application.game_service import GameService
from application.views import CharacterView
from application.world_catalog import BattleMap
from domain.combat.state import ReactionSpellTrigger, ReadiedActionTrigger
from domain.common.ids import CharacterId, GameId
from domain.rules.actions import (
    AttackProposal,
    OpportunityAttackProposal,
    ReactionSpellProposal,
    ReadiedAttackProposal,
)
from domain.rules.dice import DiceRoller
from domain.space.board import Board, Spawns
from domain.space.square import Square
from infrastructure.events.in_memory import InMemoryEventRepository
from infrastructure.persistence.in_memory import InMemoryGameRepository
from infrastructure.rules.loader import load_ruleset

_DATA_RULES = Path("data/rules/dnd5e-srd-5.2")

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

_GOBLIN_STATS = AgentStats(
    strength=8,
    dexterity=14,
    constitution=10,
    intelligence=10,
    wisdom=8,
    charisma=8,
    armor_class=13,
    speed_ft=30,
    max_hp=7,
    weapon_id="scimitar",
    weapon=WeaponSpec(
        weapon_id="scimitar",
        name="Scimitar",
        damage_die_count=1,
        damage_die_size=6,
    ),
)

_GOBLIN_PROFILE = AgentProfile(
    name="goblin",
    character_name="Goblin",
    character_class="fighter",
    persona="A vicious ambusher.",
    objective="Strike anyone who lets their guard down.",
    model_profile="player",
    stats=_GOBLIN_STATS,
)

# Initiative rolls 15 (Arin +1), 10 (Brix +1), 5 (Goblin +2):
# order Arin, Brix, Goblin, so Brix follows Arin and the enemy chain does not run.
_SEED = 6602


class _CapturingFake(FakeModelGateway):
    """Records structured-call requests so tests can assert on prompts."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[ModelRequest] = []

    async def generate_structured(
        self, request: ModelRequest, schema: Mapping[str, Any]
    ) -> StructuredModelResponse:
        self.requests.append(request)
        return await super().generate_structured(request, schema)


def _fighter_command(name: str) -> AddCharacterCommand:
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
        weapon=WeaponSpec(
            weapon_id="longsword",
            name="Longsword",
            damage_die_count=1,
            damage_die_size=8,
        ),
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
        weapon=WeaponSpec(
            weapon_id="scimitar",
            name="Scimitar",
            damage_die_count=1,
            damage_die_size=6,
        ),
    )


def _reaction_game() -> tuple[GameService, GameId, CharacterId, CharacterId, CharacterId]:
    """Arin (2,2), Brix (2,3), Goblin (3,2); Arin active, Brix next.

    Arin moving to (1,2) leaves the goblin's 5 ft reach, raising one trigger
    owned by the enemy-side goblin.
    """
    event_store = InMemoryEventRepository()
    service = GameService(
        InMemoryGameRepository(event_store),
        event_store,
        battle_map=BattleMap(
            board=Board(width=10, height=10),
            spawns=Spawns(
                party=(Square(2, 2), Square(2, 3)),
                enemies=(Square(3, 2),),
            ),
        ),
    )
    game_id = service.create_game(CreateGameCommand(seed=_SEED, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command("Arin"))
    brix_id = service.add_character(game_id, _fighter_command("Brix"))
    goblin_id = service.add_character(game_id, _goblin_command())
    service.start_combat(game_id)
    view = service.get_view(game_id)
    assert view.combat is not None
    assert [entry.name for entry in view.combat.initiative_order] == [
        "Arin",
        "Brix",
        "Goblin",
    ]
    assert view.combat.active_actor_id == str(arin_id)
    return service, game_id, arin_id, brix_id, goblin_id


def _reaction_service(
    service: GameService,
    gateway: FakeModelGateway,
    goblin_id: CharacterId,
    *,
    max_action_retries: int = 2,
    retry_attempts: int = 1,
    profile: AgentProfile = _GOBLIN_PROFILE,
) -> ReactionTurnService:
    runtime = AgentRuntime(gateway, RetryPolicy(max_attempts=retry_attempts))
    profiles = AgentProfileCatalog(
        max_action_retries=max_action_retries,
        agents={profile.name: profile},
    )
    reaction = ReactionTurnService(service, runtime, _MODEL_CATALOG, profiles)
    reaction.register(goblin_id, profile)
    return reaction


def _move_arin_out_of_reach(
    service: GameService, game_id: GameId, arin_id: CharacterId
):
    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id, actor_id=arin_id, action_type="move", square=(1, 2)
        )
    )
    assert report.accepted is True, report.reason
    return report


def _types(report) -> list[str]:
    return [event.event_type for event in report.events]


def test_agent_proposal_resolves_opportunity_attack() -> None:
    service, game_id, arin_id, _brix_id, goblin_id = _reaction_game()
    fake = FakeModelGateway()
    fake.enqueue_structured(
        {
            "action_type": "opportunity_attack",
            "public_message": "You leave yourself open!",
        }
    )
    _reaction_service(service, fake, goblin_id)

    report = _move_arin_out_of_reach(service, game_id, arin_id)

    types = _types(report)
    assert "opportunity_attack_triggered" in types
    assert "opportunity_attack_declined" not in types
    requested = [e for e in report.events if e.event_type == "attack_requested"]
    assert requested
    assert requested[-1].payload["attacker_id"] == str(goblin_id)
    assert requested[-1].payload["target_id"] == str(arin_id)
    resolved = [e for e in report.events if e.event_type == "attack_resolved"]
    assert resolved
    assert resolved[-1].payload["attacker_id"] == str(goblin_id)
    assert resolved[-1].payload["target_id"] == str(arin_id)
    combat = service._combats[game_id]
    assert combat.pending_reactions == []
    assert goblin_id in combat.reaction_used
    assert len(fake.invocations) == 1


def test_model_failure_falls_back_to_decline() -> None:
    service, game_id, arin_id, _brix_id, goblin_id = _reaction_game()
    fake = FakeModelGateway()
    fake.enqueue_error(ModelTimeoutError("timed out"))
    _reaction_service(
        service, fake, goblin_id, max_action_retries=0, retry_attempts=1
    )

    report = _move_arin_out_of_reach(service, game_id, arin_id)

    types = _types(report)
    assert "opportunity_attack_triggered" in types
    assert "opportunity_attack_declined" in types
    assert "attack_requested" not in types
    assert "attack_resolved" not in types
    declined = next(
        event
        for event in report.events
        if event.event_type == "opportunity_attack_declined"
    )
    assert declined.payload == {
        "enemy_id": str(goblin_id),
        "mover_id": str(arin_id),
    }
    combat = service._combats[game_id]
    assert combat.pending_reactions == []
    assert goblin_id not in combat.reaction_used
    assert len(fake.invocations) == 1


def test_invalid_decision_retries_then_declines() -> None:
    service, game_id, arin_id, _brix_id, goblin_id = _reaction_game()
    fake = _CapturingFake()
    for _ in range(2):  # max_action_retries=1 -> two attempts, both invalid
        fake.enqueue_structured(
            {
                "action_type": "attack",
                "target_id": str(arin_id),
                "public_message": "I attack.",
            }
        )
    _reaction_service(
        service, fake, goblin_id, max_action_retries=1, retry_attempts=1
    )

    report = _move_arin_out_of_reach(service, game_id, arin_id)

    types = _types(report)
    assert "opportunity_attack_declined" in types
    assert "attack_requested" not in types
    assert "attack_resolved" not in types
    combat = service._combats[game_id]
    assert combat.pending_reactions == []
    assert goblin_id not in combat.reaction_used
    assert len(fake.requests) == 2
    # The second attempt carries the rejection feedback from the first.
    assert "rejected" in fake.requests[1].messages[-1].content


def test_agent_cannot_attack_a_non_mover_target() -> None:
    me = CharacterView(
        id="goblin",
        name="Goblin",
        character_class="fighter",
        level=1,
        hp_current=7,
        hp_max=7,
        armor_class=13,
        conditions=[],
        is_defeated=False,
    )
    mover = OpponentBrief(
        id="arin",
        name="Arin",
        is_defeated=False,
        square=Square(1, 2),
        distance_ft=10,
    )
    perception = AgentPerception(
        round_number=1,
        active_actor_id="goblin",
        self_view=me,
        opponents=(mover,),
        initiative_order=("Arin", "Brix", "Goblin"),
    )
    context = ReactionContext(
        actor_id=CharacterId("goblin"),
        perception=perception,
        mover=mover,
        provoking_square=Square(2, 2),
    )
    agent = CharacterAgent(_GOBLIN_PROFILE)

    decision = agent.map_reaction_decision(
        {
            "action_type": "opportunity_attack",
            "target_id": "brix",  # a non-mover the model tries to pick
            "public_message": "Strike!",
        },
        context,
    )

    assert decision is not None
    assert isinstance(decision.proposal, OpportunityAttackProposal)
    assert isinstance(decision.proposal, AttackProposal)
    assert decision.proposal.actor_id == CharacterId("goblin")
    assert decision.proposal.target_id == CharacterId("arin")
    assert decision.proposal.provoking_square == Square(2, 2)

    # Declining is a legal reaction decision with no proposal.
    assert (
        agent.map_reaction_decision(
            {"action_type": "decline", "public_message": "I let them go."},
            context,
        )
        is None
    )

    # The reaction prompt exposes only the mover as an opponent.
    prompt = agent.build_reaction_user_prompt(context)
    assert "- arin: Arin" in prompt
    assert "- brix:" not in prompt.lower()
    validate_against = DECISION_SCHEMA["properties"]["action_type"]
    assert "opportunity_attack" in validate_against["enum"]


def test_missing_model_profile_falls_back_to_decline() -> None:
    service, game_id, arin_id, _brix_id, goblin_id = _reaction_game()
    fake = FakeModelGateway()
    misconfigured = replace(_GOBLIN_PROFILE, model_profile="missing-profile")
    _reaction_service(
        service,
        fake,
        goblin_id,
        max_action_retries=2,
        retry_attempts=3,
        profile=misconfigured,
    )

    report = _move_arin_out_of_reach(service, game_id, arin_id)

    types = _types(report)
    assert "opportunity_attack_triggered" in types
    assert "opportunity_attack_declined" in types
    assert "attack_requested" not in types
    assert "attack_resolved" not in types
    declined = next(
        event
        for event in report.events
        if event.event_type == "opportunity_attack_declined"
    )
    assert declined.payload == {
        "enemy_id": str(goblin_id),
        "mover_id": str(arin_id),
    }
    combat = service._combats[game_id]
    assert combat.pending_reactions == []
    assert goblin_id not in combat.reaction_used
    # Misconfiguration declines immediately: no model call and no retries.
    assert fake.invocations == []


# --- Reaction economy task 5: generalised agent decisions -------------------


_WIZARD_PROFILE = AgentProfile(
    name="wex",
    character_name="Wex",
    character_class="wizard",
    persona="A wary evoker who wards herself before all else.",
    objective="Survive the skirmish.",
    model_profile="player",
    stats=_GOBLIN_STATS,
)


def _seed_with_rolls(rolls: list[int]) -> int:
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


def _wizard_command(name: str = "Wex", level: int = 1) -> AddCharacterCommand:
    return AddCharacterCommand(
        name=name,
        character_type="player",
        character_class="wizard",
        level=level,
        strength=8,
        dexterity=13,
        constitution=12,
        intelligence=16,
        wisdom=10,
        charisma=10,
        armor_class=11,
        speed_ft=30,
        max_hp=8,
    )


def _rules_wizard_game(
    seed: int,
) -> tuple[GameService, GameId, CharacterId, CharacterId]:
    """Ruleset-backed Wex (wizard) vs Goblin; goblin acts first on this seed."""
    event_store = InMemoryEventRepository()
    service = GameService(
        InMemoryGameRepository(event_store),
        event_store,
        ruleset=load_ruleset(_DATA_RULES),
    )
    game_id = service.create_game(CreateGameCommand(seed=seed, campaign_name="Ruins"))
    wiz_id = service.add_character(game_id, _wizard_command())
    gob_id = service.add_character(game_id, _goblin_command())
    service.start_combat(game_id)
    view = service.get_view(game_id)
    assert view.combat is not None
    assert view.combat.active_actor_id == str(gob_id), (
        "seed must give the goblin initiative first"
    )
    return service, game_id, wiz_id, gob_id


def test_agent_readied_decision_builds_readied_attack() -> None:
    service, game_id, arin_id, _brix_id, goblin_id = _reaction_game()
    trigger = ReadiedActionTrigger(
        actor_id=goblin_id,
        trigger="hostile_enters_reach",
        target_id=arin_id,
    )
    combat = service._combats[game_id]
    combat.pending_reactions.append(trigger)
    fake = FakeModelGateway()
    fake.enqueue_structured(
        {
            "action_type": "readied_action",
            "target_id": str(arin_id),  # the mapper fixes the trigger target
            "public_message": "Strike the moment they close!",
        }
    )
    reaction = _reaction_service(service, fake, goblin_id)

    proposal = reaction.decide(service._game(game_id), combat, trigger)

    assert isinstance(proposal, ReadiedAttackProposal)
    assert proposal.actor_id == goblin_id
    assert proposal.target_id == arin_id
    assert combat.pending_reactions == [trigger]
    assert goblin_id not in combat.reaction_used


def test_agent_shield_decision_builds_reaction_spell_proposal() -> None:
    # Seed 1: either actor may be active; decide() does not require active.
    service, game_id, wiz_id, gob_id = _rules_wizard_game(seed=1)
    trigger = ReactionSpellTrigger(
        actor_id=wiz_id,
        spell_id="shield",
        source_id=gob_id,
    )
    combat = service._combats[game_id]
    combat.pending_reactions.append(trigger)
    fake = _CapturingFake()
    fake.enqueue_structured(
        {
            "action_type": "reaction_spell",
            "spell_id": "fireball",  # the model cannot choose the spell
            "target_id": str(gob_id),
            "public_message": "Shield!",
        }
    )
    reaction = _reaction_service(service, fake, wiz_id, profile=_WIZARD_PROFILE)

    proposal = reaction.decide(service._game(game_id), combat, trigger)

    assert isinstance(proposal, ReactionSpellProposal)
    assert proposal.actor_id == wiz_id
    assert proposal.spell_id == "shield"
    assert proposal.slot_level == 1
    assert proposal.target_id == wiz_id  # shield always targets the caster
    assert proposal.target_ids == ()
    assert proposal.trigger_kind == "shield"
    assert proposal.source_spell_id == ""
    assert combat.pending_reactions == [trigger]
    assert wiz_id not in combat.reaction_used
    assert service._game(game_id).characters[wiz_id].spell_slots_used == (0,) * 9
    user_prompt = fake.requests[-1].messages[-1].content
    assert "shield" in user_prompt.lower()
    schema_enum = DECISION_SCHEMA["properties"]["action_type"]["enum"]
    assert "readied_action" in schema_enum
    assert "reaction_spell" in schema_enum


def test_agent_counterspell_decision_target_fixed_to_caster() -> None:
    service, game_id, wiz_id, gob_id = _rules_wizard_game(seed=1)
    trigger = ReactionSpellTrigger(
        actor_id=wiz_id,
        spell_id="counterspell",
        source_id=gob_id,
        source_spell_id="magic_missile",
    )
    combat = service._combats[game_id]
    combat.pending_reactions.append(trigger)
    fake = _CapturingFake()
    fake.enqueue_structured(
        {
            "action_type": "reaction_spell",
            "spell_id": "shield",
            "target_id": "someone-else",
            "public_message": "No.",
        }
    )
    reaction = _reaction_service(service, fake, wiz_id, profile=_WIZARD_PROFILE)

    proposal = reaction.decide(service._game(game_id), combat, trigger)

    assert isinstance(proposal, ReactionSpellProposal)
    assert proposal.spell_id == "counterspell"
    assert proposal.target_id == gob_id  # fixed to the opposing caster
    assert proposal.slot_level == 3
    assert proposal.trigger_kind == "counterspell"
    assert proposal.source_spell_id == "magic_missile"
    user_prompt = fake.requests[-1].messages[-1].content
    assert "magic_missile" in user_prompt
    assert "Goblin" in user_prompt


def test_reaction_spell_model_failure_falls_back_to_decline() -> None:
    seed = _seed_with_rolls([5, 10, 13])  # goblin first, then a hit on AC 11
    service, game_id, wiz_id, gob_id = _rules_wizard_game(seed)
    service.prepare_spells(game_id, wiz_id, ["fire_bolt", "shield"])
    fake = FakeModelGateway()
    fake.enqueue_error(ModelTimeoutError("timed out"))
    _reaction_service(
        service,
        fake,
        wiz_id,
        max_action_retries=0,
        retry_attempts=1,
        profile=_WIZARD_PROFILE,
    )

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=gob_id,
            action_type="attack",
            target_id=wiz_id,
        )
    )

    assert report.accepted is True, report.reason
    types = _types(report)
    assert "reaction_spell_triggered" in types
    assert "reaction_spell_declined" in types
    assert "spell_cast" not in types
    resolved = next(
        event for event in report.events if event.event_type == "attack_resolved"
    )
    assert resolved.payload["hit"] is True
    combat = service._combats[game_id]
    assert combat.suspended_resolution is None
    assert combat.pending_reactions == []
    assert wiz_id not in combat.reaction_used
    assert service._game(game_id).characters[wiz_id].spell_slots_used == (0,) * 9
    assert len(fake.invocations) == 1


def test_agent_cannot_choose_spell_for_trigger() -> None:
    me = CharacterView(
        id="goblin",
        name="Goblin",
        character_class="wizard",
        level=1,
        hp_current=7,
        hp_max=7,
        armor_class=13,
        conditions=[],
        is_defeated=False,
    )
    caster = OpponentBrief(
        id="arin",
        name="Arin",
        is_defeated=False,
        square=Square(3, 2),
        distance_ft=5,
    )
    perception = AgentPerception(
        round_number=1,
        active_actor_id="goblin",
        self_view=me,
        opponents=(caster,),
        initiative_order=("Goblin", "Arin"),
    )
    context = ReactionContext(
        actor_id=CharacterId("goblin"),
        perception=perception,
        mover=caster,
        provoking_square=Square(2, 2),
        trigger_kind="reaction_spell",
        spell_id="shield",
        spell_level=1,
    )
    agent = CharacterAgent(_GOBLIN_PROFILE)

    with pytest.raises(InvalidAgentDecisionError):
        agent.map_reaction_decision(
            {
                "action_type": "cast_spell",
                "spell_id": "fireball",
                "public_message": "Fireball!",
            },
            context,
        )

    decision = agent.map_reaction_decision(
        {
            "action_type": "reaction_spell",
            "spell_id": "fireball",
            "target_id": "arin",
            "public_message": "Shield up.",
        },
        context,
    )

    assert decision is not None
    assert isinstance(decision.proposal, ReactionSpellProposal)
    assert decision.proposal.spell_id == "shield"
    assert decision.proposal.target_id == CharacterId("goblin")
    assert "reaction_spell" in agent.build_reaction_system_prompt("reaction_spell")
