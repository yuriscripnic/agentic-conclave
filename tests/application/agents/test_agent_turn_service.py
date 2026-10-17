"""AgentTurnService decision-loop tests (scripted fake gateway, no real LLM)."""

import asyncio
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from ai.agents.retry import RetryPolicy
from ai.agents.runtime import AgentRuntime
from ai.memory.fake import DeterministicEmbeddingGateway
from ai.memory.ports import EmbeddingGateway
from ai.memory.types import EmbeddingRequest, EmbeddingResponse, MemoryKind, MemoryRecord
from ai.models.errors import ModelRequestError, ModelTimeoutError
from ai.models.fake import FakeModelGateway
from ai.models.profiles import ModelProfile, ModelProfileCatalog
from ai.models.types import LLMInvocation, ModelRequest, StructuredModelResponse
from application.agents.agent_turn_service import AgentNotRegisteredError, AgentTurnService
from application.agents.fake_script import ScriptedAgentGateway
from application.agents.party_board import PartyMessageBoard
from application.agents.perception import AgentPerception, OpponentBrief
from application.agents.profiles import AgentProfile, AgentProfileCatalog, AgentStats
from application.commands import (
    AddCharacterCommand,
    CreateGameCommand,
    SubmitActionCommand,
    WeaponSpec,
)
from application.game_service import GameService
from application.memory.memory_service import MemoryService
from application.telemetry import TelemetrySink
from application.world_catalog import BattleMap
from domain.common.ids import CharacterId, GameId
from domain.space.board import Board, Spawns
from domain.space.square import Square
from infrastructure.events.in_memory import InMemoryEventRepository
from infrastructure.memory.in_memory import InMemoryMemoryRepository
from infrastructure.persistence.in_memory import InMemoryGameRepository
from infrastructure.rules.loader import load_ruleset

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
_BRIX_STATS = AgentStats(
    strength=16,
    dexterity=13,
    constitution=15,
    intelligence=10,
    wisdom=12,
    charisma=9,
    armor_class=16,
    speed_ft=30,
    max_hp=12,
    weapon_id="longsword",
    weapon=WeaponSpec(
        weapon_id="longsword",
        name="Longsword",
        damage_die_count=1,
        damage_die_size=8,
    ),
)
_BRIX = AgentProfile(
    name="brix",
    character_name="Brix",
    character_class="fighter",
    persona="A cautious sellsword.",
    objective="Engage the nearest threat.",
    model_profile="player",
    stats=_BRIX_STATS,
)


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


class _RecordingTelemetrySink:
    """Telemetry double that keeps every enriched record for assertions."""

    def __init__(self) -> None:
        self.records: list[LLMInvocation] = []

    def record(self, invocation: LLMInvocation) -> None:
        self.records.append(invocation)


def _game_service() -> GameService:
    event_store = InMemoryEventRepository()
    return GameService(InMemoryGameRepository(event_store), event_store)


def _fighter(name: str) -> AddCharacterCommand:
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


def _goblin(name: str = "Goblin") -> AddCharacterCommand:
    return AddCharacterCommand(
        name=name,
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


def _rogue(name: str) -> AddCharacterCommand:
    return AddCharacterCommand(
        name=name,
        character_type="player",
        character_class="rogue",
        level=1,
        strength=10,
        dexterity=16,
        constitution=12,
        intelligence=14,
        wisdom=12,
        charisma=10,
        armor_class=15,
        speed_ft=30,
        max_hp=10,
        weapon=WeaponSpec(
            weapon_id="shortsword",
            name="Shortsword",
            damage_die_count=1,
            damage_die_size=6,
        ),
    )


def _cleric(name: str) -> AddCharacterCommand:
    return AddCharacterCommand(
        name=name,
        character_type="player",
        character_class="cleric",
        level=1,
        strength=14,
        dexterity=10,
        constitution=14,
        intelligence=9,
        wisdom=16,
        charisma=12,
        armor_class=16,
        speed_ft=30,
        max_hp=11,
        weapon=WeaponSpec(
            weapon_id="mace",
            name="Mace",
            damage_die_count=1,
            damage_die_size=6,
        ),
    )


def _orc() -> AddCharacterCommand:
    return AddCharacterCommand(
        name="Orc Brute",
        character_type="enemy",
        level=1,
        strength=16,
        dexterity=12,
        constitution=14,
        intelligence=7,
        wisdom=10,
        charisma=8,
        armor_class=15,
        speed_ft=30,
        max_hp=15,
        weapon=WeaponSpec(
            weapon_id="greataxe",
            name="Greataxe",
            damage_die_count=1,
            damage_die_size=12,
        ),
    )


def _party_with_brix_first(
    game_service: GameService,
    *extra_party: AddCharacterCommand,
) -> tuple[GameId, CharacterId, CharacterId]:
    """Create Arin + Brix (+ extras) + Goblin, start combat; find a seed where Brix acts first."""
    for seed in range(1, 500):
        game_id = game_service.create_game(CreateGameCommand(seed=seed))
        game_service.add_character(game_id, _fighter("Arin"))
        brix_id = game_service.add_character(game_id, _fighter("Brix"))
        for command in extra_party:
            game_service.add_character(game_id, command)
        goblin_id = game_service.add_character(game_id, _goblin())
        game_service.start_combat(game_id)
        view = game_service.get_view(game_id)
        if view.combat is not None and view.combat.active_actor_id == brix_id.value:
            return game_id, brix_id, goblin_id
    raise AssertionError("no seed in 1..499 lets Brix act first")


def _agent_service(
    game_service: GameService,
    gateway: FakeModelGateway,
    *,
    max_action_retries: int = 2,
    board: PartyMessageBoard | None = None,
    memory: MemoryService | None = None,
    telemetry: TelemetrySink | None = None,
) -> AgentTurnService:
    runtime = AgentRuntime(gateway, RetryPolicy(max_attempts=3))
    agent_profiles = AgentProfileCatalog(
        max_action_retries=max_action_retries,
        agents={"brix": _BRIX},
    )
    return AgentTurnService(
        game_service,
        runtime,
        _MODEL_CATALOG,
        agent_profiles,
        board=board,
        memory=memory,
        telemetry=telemetry,
    )


def test_model_decision_is_accepted_on_the_first_attempt() -> None:
    game_service = _game_service()
    game_id, brix_id, goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    fake.enqueue_structured(
        {"action_type": "attack", "target_id": goblin_id.value, "public_message": "I strike."}
    )
    service = _agent_service(game_service, fake)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.accepted is True
    assert report.proposal_source == "model"
    assert report.action_attempts == 1
    assert report.public_message == "I strike."
    assert report.fallback_reason is None
    assert len(report.invocations) == 1
    assert report.turn_report.accepted is True
    assert any(event.event_type == "attack_resolved" for event in report.turn_report.events)


def test_invalid_target_is_fed_back_and_retried() -> None:
    game_service = _game_service()
    game_id, brix_id, goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    fake.enqueue_structured(
        {"action_type": "attack", "target_id": "nobody", "public_message": "Who?"}
    )
    fake.enqueue_structured(
        {"action_type": "attack", "target_id": goblin_id.value, "public_message": "There!"}
    )
    service = _agent_service(game_service, fake)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.accepted is True
    assert report.proposal_source == "model"
    assert report.action_attempts == 2
    assert len(report.rejection_reasons) == 1
    assert "not a living opponent" in report.rejection_reasons[0]
    assert len(report.invocations) == 2


def test_transport_exhaustion_falls_back_deterministically() -> None:
    game_service = _game_service()
    game_id, brix_id, _goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    for _ in range(6):  # 2 decision attempts x 3 transport attempts
        fake.enqueue_error(ModelTimeoutError("boom"))
    service = _agent_service(game_service, fake, max_action_retries=1)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.proposal_source == "fallback"
    assert report.accepted is True
    assert report.action_attempts == 2
    assert report.fallback_reason is not None
    assert len(report.invocations) == 2  # last invocation of each exhausted runtime call


def test_decision_exhaustion_falls_back_deterministically() -> None:
    game_service = _game_service()
    game_id, brix_id, _goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    for _ in range(2):  # max_action_retries=1 -> 2 decision attempts, both invalid
        fake.enqueue_structured(
            {"action_type": "attack", "target_id": "nobody", "public_message": "Who?"}
        )
    service = _agent_service(game_service, fake, max_action_retries=1)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.proposal_source == "fallback"
    assert report.accepted is True
    assert report.turn_report.accepted is True


def test_take_turn_for_unregistered_actor_raises() -> None:
    game_service = _game_service()
    game_id, brix_id, _goblin_id = _party_with_brix_first(game_service)
    service = _agent_service(game_service, FakeModelGateway())

    with pytest.raises(AgentNotRegisteredError):
        service.take_turn(game_id, brix_id)


def test_accepted_model_turn_posts_the_party_message() -> None:
    game_service = _game_service()
    game_id, brix_id, goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    fake.enqueue_structured(
        {
            "action_type": "attack",
            "target_id": goblin_id.value,
            "public_message": "I strike.",
            "party_message": "The goblin bleeds — finish it.",
        }
    )
    board = PartyMessageBoard()
    service = _agent_service(game_service, fake, board=board)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.party_message == "The goblin bleeds — finish it."
    assert report.actor_name == "Brix"
    recent = board.recent()
    assert len(recent) == 1
    assert recent[0].actor_name == "Brix"
    assert recent[0].text == "The goblin bleeds — finish it."
    assert recent[0].round_number >= 1


def test_rejected_and_fallback_turns_post_nothing() -> None:
    game_service = _game_service()
    game_id, brix_id, _goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    for _ in range(2):  # max_action_retries=1 -> 2 invalid decision attempts, both chatter
        fake.enqueue_structured(
            {
                "action_type": "attack",
                "target_id": "nobody",
                "public_message": "Who?",
                "party_message": "should never be posted",
            }
        )
    board = PartyMessageBoard()
    service = _agent_service(game_service, fake, max_action_retries=1, board=board)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.proposal_source == "fallback"
    assert board.recent() == ()


def _drive_to_actor(
    game_service: GameService,
    service: AgentTurnService,
    game_id: GameId,
    agent_ids: set[str],
    stop_actor_id: str,
    *,
    max_steps: int = 60,
) -> None:
    """Advance enemy/other-agent turns until stop_actor_id is the active actor."""
    for _ in range(max_steps):
        view = game_service.get_view(game_id)
        if view.status == "ended":
            raise AssertionError("combat ended before the target actor's turn")
        active = view.combat.active_actor_id if view.combat else None
        assert active is not None
        if active == stop_actor_id:
            return
        if active in agent_ids:
            service.take_turn(game_id, CharacterId(active))
        else:
            game_service.run_active_enemy_turns(game_id)
    raise AssertionError(f"{stop_actor_id} never became the active actor")


def test_agent_chatter_reaches_the_next_agent_prompt() -> None:
    game_service = _game_service()
    game_id, brix_id, _goblin_id = _party_with_brix_first(game_service, _rogue("Mira"))
    view = game_service.get_view(game_id)
    assert view.combat is not None
    mira_id = next(member.id for member in view.party if member.name == "Mira")
    mira_profile = AgentProfile(
        name="mira",
        character_name="Mira",
        character_class="rogue",
        persona="Opportunistic.",
        objective="Finish wounded foes.",
        model_profile="player",
        stats=_BRIX_STATS,  # stats are irrelevant to prompts; reuse to keep the test short
    )
    fake = _CapturingFake()

    def _decision() -> dict[str, str]:
        game_view = game_service.get_view(game_id)
        target = next(enemy for enemy in game_view.enemies if not enemy.is_defeated)
        return {
            "action_type": "attack",
            "target_id": target.id,
            "public_message": "I attack.",
            "party_message": "The goblin bleeds — finish it.",
        }

    service = _agent_service(
        game_service, ScriptedAgentGateway(fake, _decision), board=PartyMessageBoard()
    )
    service.register(brix_id, _BRIX)
    service.register(CharacterId(mira_id), mira_profile)

    # Brix acts first by helper contract; her message must reach Mira's prompt.
    _drive_to_actor(game_service, service, game_id, {brix_id.value, mira_id}, mira_id)
    report = service.take_turn(game_id, CharacterId(mira_id))
    assert report.accepted is True

    user_content = fake.requests[-1].messages[-1].content
    assert "Party chatter:" in user_content
    assert "Brix (round" in user_content
    assert "The goblin bleeds — finish it." in user_content


def test_full_four_agent_fight_completes() -> None:
    game_service = _game_service()
    game_id = game_service.create_game(CreateGameCommand(seed=7))
    agent_ids = {
        game_service.add_character(game_id, _fighter("Brix")).value,
        game_service.add_character(game_id, _rogue("Mira")).value,
        game_service.add_character(game_id, _cleric("Sera")).value,
    }
    game_service.add_character(game_id, _fighter("Arin"))
    game_service.add_character(game_id, _goblin("Goblin Scout"))
    game_service.add_character(game_id, _goblin("Goblin Skulker"))
    game_service.add_character(game_id, _orc())
    game_service.start_combat(game_id)

    def _decision() -> dict[str, str]:
        view = game_service.get_view(game_id)
        # A down-but-unconscious foe (dying or stabilized) is a legal target
        # under R5; fall back to the first foe when none is attackable (the
        # rejected proposal makes the agent fallback yield the turn).
        target = next(
            (
                enemy
                for enemy in view.enemies
                if enemy.hp_current > 0 or "unconscious" in enemy.conditions
            ),
            view.enemies[0],
        )
        return {
            "action_type": "attack",
            "target_id": target.id,
            "public_message": "I attack.",
            "party_message": "Focus the nearest foe.",
        }

    service = _agent_service(
        game_service, ScriptedAgentGateway(FakeModelGateway(), _decision)
    )
    for actor_id in agent_ids:
        service.register(CharacterId(actor_id), _BRIX)

    for _ in range(300):
        view = game_service.get_view(game_id)
        if view.status == "ended":
            break
        active = view.combat.active_actor_id if view.combat else None
        if active is None:
            break
        # R5 Task 5: foes die through death saves now (no tracker seeding).
        # The human actor strikes the first attackable foe; when none is
        # attackable (every foe dead but the fight somehow live) they yield.
        if active in agent_ids:
            service.take_turn(game_id, CharacterId(active))
        elif any(member.id == active for member in view.enemies):
            game_service.run_active_enemy_turns(game_id)
        else:
            target = next(
                (
                    enemy
                    for enemy in view.enemies
                    if enemy.hp_current > 0 or "unconscious" in enemy.conditions
                ),
                None,
            )
            if target is None:
                game_service.yield_turn(game_id)
                continue
            game_service.submit_action(
                SubmitActionCommand(
                    game_id=game_id,
                    actor_id=CharacterId(active),
                    action_type="attack",
                    target_id=CharacterId(target.id),
                )
            )

    assert game_service.get_view(game_id).status == "ended"


class _FailingEmbeddingGateway:
    """Embedder that always fails — memory must never gate the turn (spec §2.8)."""

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        raise ModelRequestError("embeddings are down")


def _memory_service(
    gateway: EmbeddingGateway | None = None,
    telemetry: TelemetrySink | None = None,
) -> tuple[MemoryService, InMemoryMemoryRepository]:
    repo = InMemoryMemoryRepository()
    embedder = gateway if gateway is not None else DeterministicEmbeddingGateway()
    return (
        MemoryService(embedder, repo, model="test-model", telemetry=telemetry),
        repo,
    )


def _retrieval_perception(
    game_service: GameService, game_id: GameId, actor_id: str
) -> AgentPerception:
    """A perception for retrieval assertions — the turn is over, so build it manually."""
    view = game_service.get_view(game_id)
    me = next(member for member in (*view.party, *view.enemies) if member.id == actor_id)
    opponents = tuple(
        OpponentBrief(id=enemy.id, name=enemy.name, is_defeated=enemy.is_defeated)
        for enemy in view.enemies
    )
    combat = view.combat
    return AgentPerception(
        round_number=combat.round_number if combat else 1,
        active_actor_id=actor_id,
        self_view=me,
        opponents=opponents,
        initiative_order=(
            tuple(entry.name for entry in combat.initiative_order) if combat else ()
        ),
    )


def test_accepted_model_turn_records_an_episodic_memory() -> None:
    game_service = _game_service()
    game_id, brix_id, goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    fake.enqueue_structured(
        {"action_type": "attack", "target_id": goblin_id.value, "public_message": "I strike."}
    )
    memory, _repo = _memory_service()
    service = _agent_service(game_service, fake, memory=memory)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.accepted is True
    memories = memory.retrieve(
        str(game_id), _retrieval_perception(game_service, game_id, brix_id.value)
    )
    episodic = [record for record in memories if record.kind is MemoryKind.EPISODIC]
    assert len(episodic) == 1
    assert episodic[0].text.startswith("Round 1: attacked Goblin and ")


def test_accepted_model_turn_records_the_semantic_note() -> None:
    game_service = _game_service()
    game_id, brix_id, goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    fake.enqueue_structured(
        {
            "action_type": "attack",
            "target_id": goblin_id.value,
            "public_message": "I strike.",
            "memory_note": "The goblin bleeds — finish it.",
        }
    )
    memory, _repo = _memory_service()
    service = _agent_service(game_service, fake, memory=memory)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.accepted is True
    memories = memory.retrieve(
        str(game_id), _retrieval_perception(game_service, game_id, brix_id.value)
    )
    assert any(
        record.kind is MemoryKind.SEMANTIC
        and record.text == "The goblin bleeds — finish it."
        for record in memories
    )


def test_retrieved_memories_render_into_the_prompt_and_count() -> None:
    game_service = _game_service()
    game_id, brix_id, goblin_id = _party_with_brix_first(game_service)
    text = "Brix watches the Goblin closely."
    vector = asyncio.run(
        DeterministicEmbeddingGateway().embed(
            EmbeddingRequest(texts=(text,), model="test-model")
        )
    ).vectors[0]
    memory, repo = _memory_service()
    repo.append(
        MemoryRecord(
            memory_id="seed-1",
            game_id=str(game_id),
            agent_key=brix_id.value,
            kind=MemoryKind.SEMANTIC,
            text=text,
            round_number=1,
            embedding=vector,
        )
    )
    fake = _CapturingFake()
    fake.enqueue_structured(
        {"action_type": "attack", "target_id": goblin_id.value, "public_message": "I strike."}
    )
    service = _agent_service(game_service, fake, memory=memory)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.accepted is True
    assert report.memory_retrieved == 1
    user_content = fake.requests[0].messages[-1].content
    assert "Memories:" in user_content
    assert f"- [semantic] {text}" in user_content


def test_fallback_turn_records_episodic_memory_only() -> None:
    game_service = _game_service()
    game_id, brix_id, _goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    for _ in range(6):  # 2 decision attempts x 3 transport attempts
        fake.enqueue_error(ModelTimeoutError("boom"))
    memory, _repo = _memory_service()
    service = _agent_service(game_service, fake, max_action_retries=1, memory=memory)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.proposal_source == "fallback"
    assert report.accepted is True
    memories = memory.retrieve(
        str(game_id), _retrieval_perception(game_service, game_id, brix_id.value)
    )
    assert len(memories) == 1
    assert memories[0].kind is MemoryKind.EPISODIC


def test_rejected_attempts_record_no_semantic_memory() -> None:
    game_service = _game_service()
    game_id, brix_id, _goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    for _ in range(2):  # max_action_retries=1 -> 2 invalid decision attempts
        fake.enqueue_structured(
            {
                "action_type": "attack",
                "target_id": "nobody",
                "public_message": "Who?",
                "memory_note": "should never persist",
            }
        )
    memory, _repo = _memory_service()
    service = _agent_service(game_service, fake, max_action_retries=1, memory=memory)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.proposal_source == "fallback"
    memories = memory.retrieve(
        str(game_id), _retrieval_perception(game_service, game_id, brix_id.value)
    )
    assert len(memories) == 1  # the fallback attack's episodic memory
    assert all(record.kind is MemoryKind.EPISODIC for record in memories)


def test_embedding_failure_never_fails_the_turn() -> None:
    game_service = _game_service()
    game_id, brix_id, goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    fake.enqueue_structured(
        {"action_type": "attack", "target_id": goblin_id.value, "public_message": "I strike."}
    )
    memory, _repo = _memory_service(_FailingEmbeddingGateway())
    service = _agent_service(game_service, fake, memory=memory)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.accepted is True
    assert report.memory_retrieved == 0
    assert len(report.invocations) == 1  # only the decision call; retrieval degraded


def test_turn_invocations_carry_the_enrichment_stamp() -> None:
    game_service = _game_service()
    game_id, brix_id, goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    fake.enqueue_structured(
        {"action_type": "attack", "target_id": goblin_id.value, "public_message": "I strike."}
    )
    service = _agent_service(game_service, fake)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert len(report.invocations) == 1
    invocation = report.invocations[0]
    assert invocation.game_id == str(game_id)
    assert invocation.agent_id == brix_id.value
    assert invocation.correlation_id is not None
    assert invocation.timestamp is not None
    datetime.fromisoformat(invocation.timestamp)
    assert invocation.attempt == 1


def test_transport_retry_invocations_carry_attempt_numbers() -> None:
    game_service = _game_service()
    game_id, brix_id, _goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    for _ in range(6):  # 2 decision attempts x 3 transport attempts
        fake.enqueue_error(ModelTimeoutError("boom"))
    service = _agent_service(game_service, fake, max_action_retries=1)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.proposal_source == "fallback"
    assert len(report.invocations) == 2
    assert all(invocation.attempt == 3 for invocation in report.invocations)


def test_one_correlation_id_spans_the_decision_and_memory_calls() -> None:
    game_service = _game_service()
    game_id, brix_id, goblin_id = _party_with_brix_first(game_service)
    fake = FakeModelGateway()
    fake.enqueue_structured(
        {"action_type": "attack", "target_id": goblin_id.value, "public_message": "I strike."}
    )
    telemetry = _RecordingTelemetrySink()
    memory, _repo = _memory_service(telemetry=telemetry)
    service = _agent_service(game_service, fake, memory=memory, telemetry=telemetry)
    service.register(brix_id, _BRIX)

    service.take_turn(game_id, brix_id, correlation_id="corr-42")

    embeds = [record for record in telemetry.records if record.operation == "embed"]
    decisions = [
        record for record in telemetry.records if record.operation == "generate_structured"
    ]
    assert len(decisions) == 1
    assert len(embeds) == 2  # retrieval embed + episodic/semantic record embed
    assert all(record.correlation_id == "corr-42" for record in telemetry.records)
    assert all(record.agent_id == brix_id.value for record in embeds)
    assert all(record.game_id == str(game_id) for record in telemetry.records)


def test_stranded_fallback_moves_toward_the_foe() -> None:
    """Bridge Task 3: a stranded agent closes distance instead of deadlocking.

    R1 pinned "yield when no foe is in reach" because positions were static.
    The grid-aware fallback can now propose a move, so the stranded agent
    walks toward its foe and the fight keeps moving. The yield survives only
    when the fallback has no legal proposal at all (an engine rejection that
    also yields is pinned by test_fallback_proposals_are_engine_legal).
    """
    from application.world_catalog import BattleMap
    from domain.space.board import Board, Spawns
    from domain.space.square import Square

    event_store = InMemoryEventRepository()
    game_service = GameService(
        InMemoryGameRepository(event_store),
        event_store,
        battle_map=BattleMap(
            board=Board(width=10, height=10),
            spawns=Spawns(party=(Square(1, 1), Square(5, 5)), enemies=(Square(1, 2),)),
        ),
    )
    for seed in range(1, 500):
        game_id = game_service.create_game(CreateGameCommand(seed=seed))
        game_service.add_character(game_id, _fighter("Arin"))
        brix_id = game_service.add_character(game_id, _fighter("Brix"))
        game_service.add_character(game_id, _goblin())
        game_service.start_combat(game_id)
        view = game_service.get_view(game_id)
        if view.combat is not None and view.combat.active_actor_id == brix_id.value:
            break
    else:
        raise AssertionError("no seed in 1..499 lets stranded Brix act first")
    fake = FakeModelGateway()
    for _ in range(6):  # 2 decision attempts x 3 transport attempts
        fake.enqueue_error(ModelTimeoutError("boom"))
    service = _agent_service(game_service, fake, max_action_retries=1)
    service.register(brix_id, _BRIX)

    report = service.take_turn(game_id, brix_id)

    assert report.accepted is True  # the fallback move toward the goblin
    assert report.proposal_source == "fallback"
    view = game_service.get_view(game_id)
    assert view.combat is not None
    assert view.combat.map is not None
    position = view.combat.map.positions[brix_id.value]
    assert position != (5, 5), "the stranded agent must close distance, not stall"


# --- Bridge Task 2: every action type submits through the service -------------


_RULES_DATA = Path("data/rules/dnd5e-srd-5.2")


def _wizard_command(name: str = "Wex") -> AddCharacterCommand:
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
        weapon=WeaponSpec(
            weapon_id="quarterstaff",
            name="Quarterstaff",
            damage_die_count=1,
            damage_die_size=6,
        ),
    )


def _grid_service() -> GameService:
    """A ruleset-backed battle-map game: fighter + wizard vs one goblin."""
    event_store = InMemoryEventRepository()
    return GameService(
        InMemoryGameRepository(event_store),
        event_store,
        battle_map=BattleMap(
            board=Board(width=20, height=20),
            spawns=Spawns(
                party=(Square(2, 8), Square(2, 2)), enemies=(Square(3, 8),)
            ),
        ),
        ruleset=load_ruleset(_RULES_DATA),
    )


_WEX_PROFILE = AgentProfile(
    name="wex",
    character_name="Wex",
    character_class="wizard",
    persona="A precise evoker who keeps her distance.",
    objective="Burn the goblin before it closes.",
    model_profile="player",
    stats=_BRIX_STATS,  # stats are irrelevant to prompts; reuse to keep the test short
)


def test_each_action_type_submits_through_the_service() -> None:
    """Review Focus 2: every DECISION_SCHEMA action type flows through
    submit_action -> engine validation — no second mutation path. Each case
    asserts the engine's own resolution event; the final case is the
    engine-side rejection path (a move onto the goblin's occupied square)."""
    cases = [
        (
            "attack",
            "attack_resolved",
            lambda goblin: {
                "action_type": "attack",
                "target_id": goblin,
                "public_message": "I strike.",
            },
        ),
        (
            "move",
            "moved",
            lambda _goblin: {
                "action_type": "move",
                "square": [2, 9],
                "public_message": "I step back.",
            },
        ),
        (
            "cast_spell",
            "spell_cast",
            lambda goblin: {
                "action_type": "cast_spell",
                "spell_id": "fire_bolt",
                "target_id": goblin,
                "public_message": "Burn.",
            },
        ),
        (
            "dash",
            "dash_resolved",
            lambda _goblin: {"action_type": "dash", "public_message": "I double pace."},
        ),
        (
            "dodge",
            "dodge_resolved",
            lambda _goblin: {"action_type": "dodge", "public_message": "I guard."},
        ),
        (
            "disengage",
            "disengage_resolved",
            lambda _goblin: {
                "action_type": "disengage",
                "public_message": "I withdraw.",
            },
        ),
    ]
    for action_type, event_type, decision_of in cases:
        game_service = _grid_service()
        actor_id = brix_id = wex_id = goblin_id = None
        game_id, brix_id, wex_id, goblin_id = _grid_game_by_name(
            game_service, "wex" if action_type == "cast_spell" else "brix"
        )
        actor_id = wex_id if action_type == "cast_spell" else brix_id
        fake = FakeModelGateway()
        fake.enqueue_structured(decision_of(goblin_id.value))
        service = _agent_service(game_service, fake)
        service.register(brix_id, _BRIX)
        service.register(wex_id, _WEX_PROFILE)

        report = service.take_turn(game_id, actor_id)

        assert report.accepted is True, (
            f"{action_type}: {report.rejection_reasons} {report.fallback_reason}"
        )
        assert report.proposal_source == "model"
        assert report.turn_report.accepted is True
        assert any(
            event.event_type == event_type for event in report.turn_report.events
        ), f"{action_type}: no {event_type} in {[e.event_type for e in report.turn_report.events]}"

    # Engine-side rejection path: a move onto the goblin's occupied square is
    # rejected by the engine (no crash, no state change), the loop feeds the
    # reason back, and the retried attack is accepted.
    game_service = _grid_service()
    game_id, brix_id, wex_id, goblin_id = _grid_game_by_name(game_service, "brix")
    attempts = {"count": 0}

    def _decision() -> dict[str, str]:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return {
                "action_type": "move",
                "square": [3, 8],
                "public_message": "Into the fray.",
            }
        return {
            "action_type": "attack",
            "target_id": goblin_id.value,
            "public_message": "Then I strike.",
        }

    service = _agent_service(
        game_service, ScriptedAgentGateway(FakeModelGateway(), _decision)
    )
    service.register(brix_id, _BRIX)
    service.register(wex_id, _WEX_PROFILE)

    report = service.take_turn(game_id, brix_id)

    assert report.accepted is True
    assert report.action_attempts == 2
    assert len(report.rejection_reasons) == 1
    assert "occupied" in report.rejection_reasons[0]
    assert any(
        event.event_type == "attack_resolved" for event in report.turn_report.events
    )


def _grid_game_by_name(
    game_service: GameService, first_name: str
) -> tuple[GameId, CharacterId, CharacterId, CharacterId]:
    for seed in range(1, 500):
        game_id = game_service.create_game(CreateGameCommand(seed=seed))
        brix_id = game_service.add_character(game_id, _fighter("Brix"))
        wex_id = game_service.add_character(game_id, _wizard_command("Wex"))
        goblin_id = game_service.add_character(game_id, _goblin())
        game_service.prepare_spells(game_id, wex_id, ("fire_bolt",))
        game_service.start_combat(game_id)
        view = game_service.get_view(game_id)
        if view.combat is None:
            continue
        active = view.combat.active_actor_id
        wanted = wex_id.value if first_name == "wex" else brix_id.value
        if active == wanted:
            return game_id, brix_id, wex_id, goblin_id
    raise AssertionError(f"no seed in 1..499 lets {first_name} act first")
