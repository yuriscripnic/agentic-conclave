"""CharacterAgent prompt and decision-mapping tests."""

from typing import Any

import pytest

from ai.memory.types import MemoryKind, MemoryRecord
from ai.models.errors import ModelInvalidResponseError
from ai.models.schema import validate_against_schema
from application.agents.character_agent import (
    DECISION_SCHEMA,
    CharacterAgent,
    InvalidAgentDecisionError,
)
from application.agents.party_board import PartyMessage
from application.agents.perception import AgentPerception, OpponentBrief
from application.agents.profiles import AgentProfile, AgentStats
from application.commands import WeaponSpec
from application.views import CharacterView
from domain.common.ids import CharacterId
from domain.rules.actions import (
    ActionType,
    AttackProposal,
    GenericActionProposal,
    MoveProposal,
    SpellCastProposal,
)
from domain.space.square import Square

_STATS = AgentStats(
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

_PROFILE = AgentProfile(
    name="brix",
    character_name="Brix",
    character_class="fighter",
    persona="A cautious sellsword who prefers finishing fights quickly and safely.",
    objective="Survive the skirmish and protect Arin; engage the nearest threat.",
    model_profile="player",
    stats=_STATS,
)


def _perception(**overrides: Any) -> AgentPerception:
    me = CharacterView(
        id="brix",
        name="Brix",
        character_class="fighter",
        level=1,
        hp_current=10,
        hp_max=12,
        armor_class=16,
        conditions=[],
        is_defeated=False,
    )
    values: dict[str, Any] = {
        "round_number": 2,
        "active_actor_id": "brix",
        "self_view": me,
        "opponents": (
            OpponentBrief(id="gob", name="Goblin", is_defeated=False),
            OpponentBrief(id="orc", name="Orc", is_defeated=True),
        ),
        "initiative_order": ("Brix", "Goblin", "Arin"),
    }
    values.update(overrides)
    return AgentPerception(**values)


def test_system_prompt_carries_persona_objective_and_rules() -> None:
    prompt = CharacterAgent(_PROFILE).build_system_prompt()
    assert "Brix" in prompt
    assert "cautious sellsword" in prompt
    assert "protect Arin" in prompt
    assert "attack" in prompt
    assert "target_id" in prompt


def test_user_prompt_lists_opponents_but_never_enemy_hp() -> None:
    prompt = CharacterAgent(_PROFILE).build_user_prompt(_perception())
    assert "- gob: Goblin (standing)" in prompt
    assert "- orc: Orc (defeated)" in prompt
    assert "HP 10/12" in prompt
    assert prompt.count("HP") == 1  # own HP line only — no enemy HP anywhere
    assert prompt.count("AC") == 1  # own AC line only — no enemy AC anywhere
    assert "Turn order: Brix, Goblin, Arin" in prompt


def test_rejection_feedback_is_appended() -> None:
    prompt = CharacterAgent(_PROFILE).build_user_prompt(
        _perception(), rejection="target 'orc' is not a living opponent"
    )
    assert "rejected: target 'orc' is not a living opponent" in prompt


def test_map_decision_builds_attack_proposal() -> None:
    decision = CharacterAgent(_PROFILE).map_decision(
        {"action_type": "attack", "target_id": "gob", "public_message": " I strike! "},
        _perception(),
    )
    assert decision.proposal.actor_id == CharacterId("brix")
    assert decision.proposal.target_id == CharacterId("gob")
    assert decision.proposal.weapon_id is None
    assert decision.public_message == "I strike!"


def test_map_decision_rejects_dead_target() -> None:
    with pytest.raises(InvalidAgentDecisionError, match="not a living opponent"):
        CharacterAgent(_PROFILE).map_decision(
            {"action_type": "attack", "target_id": "orc", "public_message": "hi"},
            _perception(),
        )


def test_map_decision_rejects_unknown_target() -> None:
    with pytest.raises(InvalidAgentDecisionError, match="not a living opponent"):
        CharacterAgent(_PROFILE).map_decision(
            {"action_type": "attack", "target_id": "nobody", "public_message": "hi"},
            _perception(),
        )


def test_map_decision_rejects_unsupported_action_type() -> None:
    with pytest.raises(InvalidAgentDecisionError, match="action_type"):
        CharacterAgent(_PROFILE).map_decision(
            {"action_type": "fly", "target_id": "gob", "public_message": "hi"},
            _perception(),
        )


def test_map_decision_rejects_empty_public_message() -> None:
    with pytest.raises(InvalidAgentDecisionError, match="public_message"):
        CharacterAgent(_PROFILE).map_decision(
            {"action_type": "attack", "target_id": "gob", "public_message": "   "},
            _perception(),
        )


def test_schema_accepts_a_valid_decision() -> None:
    validate_against_schema(
        {"action_type": "attack", "target_id": "gob", "public_message": "I attack."},
        DECISION_SCHEMA,
    )  # does not raise


def test_schema_rejects_wrong_length_square() -> None:
    """``square`` and ``origin`` are [x, y] pairs: the schema pins length 2
    so a 3-element array is invalid before any mapping runs (no gateway)."""
    properties = DECISION_SCHEMA["properties"]
    for name in ("square", "origin"):
        bounds = properties[name]
        assert bounds["minItems"] == 2
        assert bounds["maxItems"] == 2
    # Behavioral: the project's own validator enforces the bounds.
    with pytest.raises(ModelInvalidResponseError):
        validate_against_schema(
            {"action_type": "move", "square": [1, 2, 3], "public_message": "x"},
            DECISION_SCHEMA,
        )
    with pytest.raises(ModelInvalidResponseError):
        validate_against_schema(
            {
                "action_type": "cast_spell",
                "spell_id": "fireball",
                "origin": [1, 2, 3],
                "direction": "n",
                "public_message": "x",
            },
            DECISION_SCHEMA,
        )
    validate_against_schema(
        {"action_type": "move", "square": [1, 2], "public_message": "x"},
        DECISION_SCHEMA,
    )  # does not raise


def test_schema_rejects_extra_keys_and_unknown_actions() -> None:
    with pytest.raises(ModelInvalidResponseError):
        validate_against_schema(
            {"action_type": "attack", "target_id": "gob", "public_message": "x", "extra": 1},
            DECISION_SCHEMA,
        )
    with pytest.raises(ModelInvalidResponseError):
        validate_against_schema(
            {"action_type": "fly", "target_id": "gob", "public_message": "x"},
            DECISION_SCHEMA,
        )


def test_schema_allows_optional_party_message() -> None:
    validate_against_schema(
        {
            "action_type": "attack",
            "target_id": "gob",
            "public_message": "x",
            "party_message": "Focus the orc.",
        },
        DECISION_SCHEMA,
    )  # does not raise


def test_schema_rejects_non_string_party_message() -> None:
    with pytest.raises(ModelInvalidResponseError):
        validate_against_schema(
            {
                "action_type": "attack",
                "target_id": "gob",
                "public_message": "x",
                "party_message": 3,
            },
            DECISION_SCHEMA,
        )


def test_map_decision_missing_or_blank_party_message_is_silence() -> None:
    agent = CharacterAgent(_PROFILE)
    silent = agent.map_decision(
        {"action_type": "attack", "target_id": "gob", "public_message": "hi"},
        _perception(),
    )
    blank = agent.map_decision(
        {
            "action_type": "attack",
            "target_id": "gob",
            "public_message": "hi",
            "party_message": "  ",
        },
        _perception(),
    )
    assert silent.party_message is None
    assert blank.party_message is None


def test_map_decision_non_string_party_message_is_silence() -> None:
    decision = CharacterAgent(_PROFILE).map_decision(
        {"action_type": "attack", "target_id": "gob", "public_message": "hi", "party_message": 7},
        _perception(),
    )
    assert decision.party_message is None


def test_map_decision_collapses_newlines_and_strips() -> None:
    decision = CharacterAgent(_PROFILE).map_decision(
        {
            "action_type": "attack",
            "target_id": "gob",
            "public_message": "hi",
            "party_message": "  Focus\nthe orc!\n",
        },
        _perception(),
    )
    assert decision.party_message == "Focus the orc!"


def test_map_decision_truncates_to_200_chars() -> None:
    decision = CharacterAgent(_PROFILE).map_decision(
        {
            "action_type": "attack",
            "target_id": "gob",
            "public_message": "hi",
            "party_message": "x" * 500,
        },
        _perception(),
    )
    assert decision.party_message is not None
    assert len(decision.party_message) == 200


def test_user_prompt_renders_party_chatter() -> None:
    chatter = (
        PartyMessage(actor_name="Mira", text="The goblin bleeds — finish it.", round_number=1),
        PartyMessage(actor_name="Sera", text="Watch the orc.", round_number=1),
    )
    prompt = CharacterAgent(_PROFILE).build_user_prompt(_perception(), party_messages=chatter)
    assert "Party chatter:" in prompt
    assert "- Mira (round 1): The goblin bleeds — finish it." in prompt
    assert "- Sera (round 1): Watch the orc." in prompt
    assert prompt.count("HP") == 1  # chatter never leaks enemy stats


def test_user_prompt_omits_chatter_section_when_empty() -> None:
    prompt = CharacterAgent(_PROFILE).build_user_prompt(_perception(), party_messages=())
    assert "Party chatter:" not in prompt


def test_schema_allows_optional_memory_note() -> None:
    validate_against_schema(
        {
            "action_type": "attack",
            "target_id": "gob",
            "public_message": "x",
            "memory_note": "The orc hits hard.",
        },
        DECISION_SCHEMA,
    )  # does not raise


def test_schema_rejects_non_string_memory_note() -> None:
    with pytest.raises(ModelInvalidResponseError):
        validate_against_schema(
            {
                "action_type": "attack",
                "target_id": "gob",
                "public_message": "x",
                "memory_note": 7,
            },
            DECISION_SCHEMA,
        )


def test_map_decision_memory_note_normalization() -> None:
    agent = CharacterAgent(_PROFILE)
    collapsed = agent.map_decision(
        {
            "action_type": "attack",
            "target_id": "gob",
            "public_message": "hi",
            "memory_note": "  The orc\nhits hard!  ",
        },
        _perception(),
    )
    truncated = agent.map_decision(
        {
            "action_type": "attack",
            "target_id": "gob",
            "public_message": "hi",
            "memory_note": "x" * 500,
        },
        _perception(),
    )
    silent = agent.map_decision(
        {
            "action_type": "attack",
            "target_id": "gob",
            "public_message": "hi",
            "memory_note": "   ",
        },
        _perception(),
    )
    numeric = agent.map_decision(
        {
            "action_type": "attack",
            "target_id": "gob",
            "public_message": "hi",
            "memory_note": 7,
        },
        _perception(),
    )

    assert collapsed.memory_note == "The orc hits hard!"
    assert truncated.memory_note is not None
    assert len(truncated.memory_note) == 200
    assert silent.memory_note is None
    assert numeric.memory_note is None


def test_user_prompt_renders_memories_section() -> None:
    memories = (
        MemoryRecord(
            memory_id="m1",
            game_id="g",
            agent_key="brix",
            kind=MemoryKind.SEMANTIC,
            text="The orc hits hard — stay at range.",
            round_number=2,
            embedding=(1.0,),
        ),
        MemoryRecord(
            memory_id="m2",
            game_id="g",
            agent_key="brix",
            kind=MemoryKind.EPISODIC,
            text="Round 1: attacked Goblin and missed.",
            round_number=1,
            embedding=(0.5,),
        ),
    )
    prompt = CharacterAgent(_PROFILE).build_user_prompt(_perception(), memories=memories)

    assert "Memories:" in prompt
    assert "- [semantic] The orc hits hard — stay at range." in prompt
    assert "- [episodic] Round 1: attacked Goblin and missed." in prompt
    assert prompt.count("HP") == 1  # memories never leak enemy stats
    assert "Turn order" in prompt


def test_user_prompt_omits_the_memories_section_when_empty() -> None:
    prompt = CharacterAgent(_PROFILE).build_user_prompt(_perception(), memories=())

    assert "Memories:" not in prompt


# --- Bridge Task 2: the multi-action decision vocabulary ----------------------


def test_attack_maps() -> None:
    decision = CharacterAgent(_PROFILE).map_decision(
        {"action_type": "attack", "target_id": "gob", "public_message": "I strike."},
        _perception(),
    )
    assert isinstance(decision.proposal, AttackProposal)
    assert decision.proposal.actor_id == CharacterId("brix")
    assert decision.proposal.target_id == CharacterId("gob")


def test_move_maps() -> None:
    decision = CharacterAgent(_PROFILE).map_decision(
        {"action_type": "move", "square": [5, 2], "public_message": "I advance."},
        _perception(self_square=Square(2, 2)),
    )
    assert isinstance(decision.proposal, MoveProposal)
    assert decision.proposal.actor_id == CharacterId("brix")
    assert decision.proposal.square == Square(5, 2)


def test_cast_spell_maps() -> None:
    decision = CharacterAgent(_PROFILE).map_decision(
        {
            "action_type": "cast_spell",
            "spell_id": "magic_missile",
            "target_id": "gob",
            "slot_level": 2,
            "public_message": "Darts away.",
        },
        _perception(prepared_spells=("magic_missile",)),
    )
    assert isinstance(decision.proposal, SpellCastProposal)
    assert decision.proposal.actor_id == CharacterId("brix")
    assert decision.proposal.spell_id == "magic_missile"
    assert decision.proposal.slot_level == 2
    assert decision.proposal.target_id == CharacterId("gob")
    assert decision.proposal.origin is None
    assert decision.proposal.direction is None


def test_cast_spell_defaults_to_the_spell_base_level_and_no_target() -> None:
    decision = CharacterAgent(_PROFILE).map_decision(
        {"action_type": "cast_spell", "spell_id": "fire_bolt", "public_message": "Burn."},
        _perception(prepared_spells=("fire_bolt",)),
    )
    assert isinstance(decision.proposal, SpellCastProposal)
    assert decision.proposal.slot_level == 0
    assert decision.proposal.target_id is None


def test_cast_spell_maps_origin_and_direction() -> None:
    decision = CharacterAgent(_PROFILE).map_decision(
        {
            "action_type": "cast_spell",
            "spell_id": "thunderwave",
            "origin": [3, 3],
            "direction": "n",
            "public_message": "Thunder.",
        },
        _perception(prepared_spells=("thunderwave",)),
    )
    assert decision.proposal.origin == Square(3, 3)
    assert decision.proposal.direction == "n"


def test_dash_dodge_disengage_maps() -> None:
    agent = CharacterAgent(_PROFILE)
    for action_type, expected in (
        ("dash", ActionType.DASH),
        ("dodge", ActionType.DODGE),
        ("disengage", ActionType.DISENGAGE),
    ):
        decision = agent.map_decision(
            {"action_type": action_type, "public_message": "Playing it safe."},
            _perception(),
        )
        assert isinstance(decision.proposal, GenericActionProposal)
        assert decision.proposal.action_type is expected
        assert decision.proposal.actor_id == CharacterId("brix")


def test_unprepared_spell_rejects_at_agent_level() -> None:
    with pytest.raises(InvalidAgentDecisionError, match="not prepared"):
        CharacterAgent(_PROFILE).map_decision(
            {
                "action_type": "cast_spell",
                "spell_id": "fireball",
                "public_message": "Burn everything.",
            },
            _perception(prepared_spells=("magic_missile",)),
        )


def test_malformed_square_rejects_at_agent_level() -> None:
    agent = CharacterAgent(_PROFILE)
    for square in ("center", [1], [1, 2, 3], [1.5, 2], ["1", 2], [-1, 2], [2, -1]):
        with pytest.raises(InvalidAgentDecisionError, match="square"):
            agent.map_decision(
                {"action_type": "move", "square": square, "public_message": "hi"},
                _perception(),
            )


def test_unknown_target_rejects_at_agent_level() -> None:
    agent = CharacterAgent(_PROFILE)
    with pytest.raises(InvalidAgentDecisionError, match="not a living opponent"):
        agent.map_decision(
            {"action_type": "attack", "target_id": "nobody", "public_message": "hi"},
            _perception(),
        )
    with pytest.raises(InvalidAgentDecisionError, match="not a living opponent"):
        agent.map_decision(
            {
                "action_type": "cast_spell",
                "spell_id": "magic_missile",
                "target_id": "nobody",
                "public_message": "hi",
            },
            _perception(prepared_spells=("magic_missile",)),
        )


def test_every_action_type_requires_public_message() -> None:
    agent = CharacterAgent(_PROFILE)
    perception = _perception(prepared_spells=("magic_missile",))
    for decision in (
        {"action_type": "attack", "target_id": "gob", "public_message": "   "},
        {"action_type": "move", "square": [5, 2], "public_message": ""},
        {"action_type": "cast_spell", "spell_id": "magic_missile", "public_message": " "},
        {"action_type": "dash", "public_message": "  "},
    ):
        with pytest.raises(InvalidAgentDecisionError, match="public_message"):
            agent.map_decision(decision, perception)


def test_schema_accepts_every_action_type() -> None:
    for decision in (
        {"action_type": "attack", "target_id": "gob", "public_message": "x"},
        {"action_type": "move", "square": [5, 2], "public_message": "x"},
        {"action_type": "cast_spell", "spell_id": "magic_missile", "public_message": "x"},
        {"action_type": "dash", "public_message": "x"},
        {"action_type": "dodge", "public_message": "x"},
        {"action_type": "disengage", "public_message": "x"},
    ):
        validate_against_schema(decision, DECISION_SCHEMA)  # does not raise


def test_schema_rejects_bad_slot_level_and_direction() -> None:
    with pytest.raises(ModelInvalidResponseError):
        validate_against_schema(
            {
                "action_type": "cast_spell",
                "spell_id": "magic_missile",
                "slot_level": 10,
                "public_message": "x",
            },
            DECISION_SCHEMA,
        )
    with pytest.raises(ModelInvalidResponseError):
        validate_against_schema(
            {
                "action_type": "cast_spell",
                "spell_id": "magic_missile",
                "direction": "up",
                "public_message": "x",
            },
            DECISION_SCHEMA,
        )


def test_user_prompt_carries_the_grid_and_spell_facts() -> None:
    perception = _perception(
        self_square=Square(2, 2),
        prepared_spells=("magic_missile", "shield"),
        opponents=(
            OpponentBrief(
                id="gob",
                name="Goblin",
                is_defeated=False,
                square=Square(3, 2),
                distance_ft=5,
            ),
            OpponentBrief(id="orc", name="Orc", is_defeated=True),
        ),
    )
    prompt = CharacterAgent(_PROFILE).build_user_prompt(perception)
    assert "Position: (2, 2)." in prompt
    assert "Prepared spells: magic_missile, shield." in prompt
    assert "- gob: Goblin (standing) at (3, 2), 5 ft" in prompt
    assert "- orc: Orc (defeated)" in prompt
    assert prompt.count("HP") == 1  # enemy stats still never leak
    assert prompt.count("AC") == 1
