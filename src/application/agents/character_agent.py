"""One character agent: identity, prompts, and structured-decision mapping."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ai.memory.types import MemoryRecord
from application.agents.party_board import PartyMessage
from application.agents.perception import AgentPerception
from application.agents.profiles import AgentProfile
from domain.common.ids import CharacterId
from domain.rules.actions import (
    ActionType,
    AttackProposal,
    GenericActionProposal,
    MoveProposal,
    SpellCastProposal,
)
from domain.space.square import Square

DECISION_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "action_type": {
            "type": "string",
            "enum": ["attack", "move", "cast_spell", "dash", "dodge", "disengage"],
        },
        "target_id": {"type": "string"},
        "square": {
            "type": "array",
            "items": {"type": "integer"},
            "minItems": 2,
            "maxItems": 2,
        },
        "spell_id": {"type": "string"},
        "slot_level": {"type": "integer", "minimum": 1, "maximum": 9},
        "origin": {
            "type": "array",
            "items": {"type": "integer"},
            "minItems": 2,
            "maxItems": 2,
        },
        "direction": {"type": "string", "enum": ["n", "e", "s", "w"]},
        "public_message": {"type": "string"},
        "party_message": {"type": "string"},
        "memory_note": {"type": "string"},
    },
    "required": ["action_type", "public_message"],
    "additionalProperties": False,
}

_NOTE_MAX_CHARS = 200


def _coords(square: Square) -> str:
    """A prompt-facing coordinate pair — never the dataclass repr."""
    return f"({square.x}, {square.y})"


class InvalidAgentDecisionError(ValueError):
    """The model's decision failed agent-level mapping (unknown/dead target, bad fields)."""


@dataclass(frozen=True)
class AgentDecision:
    proposal: AttackProposal | MoveProposal | SpellCastProposal | GenericActionProposal
    public_message: str
    party_message: str | None = None
    memory_note: str | None = None


class CharacterAgent:
    """Prompt construction and decision mapping for one agent-controlled character."""

    def __init__(self, profile: AgentProfile) -> None:
        self._profile = profile

    def build_system_prompt(self) -> str:
        return (
            f"You are {self._profile.character_name}, a {self._profile.character_class} "
            "in a tabletop role-playing combat.\n"
            f"Personality: {self._profile.persona}\n"
            f"Objective: {self._profile.objective}\n"
            "\n"
            "Rules:\n"
            "- Choose exactly one action_type: attack, move, cast_spell, dash, "
            "dodge, or disengage.\n"
            "- attack: choose exactly one target_id from the opponents listed in "
            "the user message.\n"
            "- move: choose square [x, y], one destination square on the battle "
            "map shown in the user message.\n"
            "- cast_spell: choose spell_id from your prepared spells listed in "
            "the user message; optionally target_id, slot_level (1-9), and for "
            "area spells origin [x, y] and direction (n, e, s, or w).\n"
            "- dash, dodge, disengage: no parameters.\n"
            "- The rules engine validates every action: an illegal one is "
            "rejected and you must choose again.\n"
            "- You may include party_message: one short sentence coordinating with your "
            "allies. Omit it to stay silent.\n"
            "- You may include memory_note: one short durable fact worth remembering in "
            "later rounds (for example which foe hits hardest). Omit it if nothing is "
            "worth noting.\n"
            '- Reply ONLY with a JSON object: action_type (one of the six), the '
            "parameters your action needs, "
            "public_message (a short first-person battle cry or rationale; never hidden "
            "reasoning), and optionally party_message and memory_note (each one short "
            "sentence).\n"
            "- No other keys, no prose outside the JSON."
        )

    def build_user_prompt(
        self,
        perception: AgentPerception,
        *,
        rejection: str | None = None,
        party_messages: tuple[PartyMessage, ...] = (),
        memories: tuple[MemoryRecord, ...] = (),
    ) -> str:
        me = perception.self_view
        conditions = (
            ", ".join(me.conditions) if me.conditions else "none"
        )
        lines = [
            f"Round {perception.round_number}. It is your turn.",
            f"You: {me.name} (level {me.level}, {me.character_class}), "
            f"HP {me.hp_current}/{me.hp_max}, AC {me.armor_class}, "
            f"conditions: {conditions}.",
        ]
        if perception.self_square is not None:
            lines.append(f"Position: {_coords(perception.self_square)}.")
        if perception.prepared_spells:
            lines.append(f"Prepared spells: {', '.join(perception.prepared_spells)}.")
        lines.append("Opponents:")
        lines.extend(
            f"- {opponent.id}: {opponent.name} "
            f"({'defeated' if opponent.is_defeated else 'standing'})"
            + (
                f" at {_coords(opponent.square)}, {opponent.distance_ft} ft"
                if opponent.square is not None and opponent.distance_ft is not None
                else ""
            )
            for opponent in perception.opponents
        )
        if party_messages:
            lines.append("Party chatter:")
            lines.extend(
                f"- {message.actor_name} (round {message.round_number}): {message.text}"
                for message in party_messages
            )
        if memories:
            lines.append("Memories:")
            lines.extend(
                f"- [{memory.kind.value}] {memory.text}" for memory in memories
            )
        lines.append(f"Turn order: {', '.join(perception.initiative_order)}")
        if rejection is not None:
            lines.append(f"Your previous action was rejected: {rejection}. Choose again.")
        return "\n".join(lines)

    def map_decision(
        self, data: Mapping[str, Any], perception: AgentPerception
    ) -> AgentDecision:
        """Map one structured decision to a proposal (Bridge design §3).

        Agent-level validation covers only what the perception already
        carries (a prepared spell, a visible living opponent, a well-formed
        square pair) plus the decision's own structure. Reach, line of
        sight, slots, action economy, and everything else stay with the
        rules engine (CLAUDE.md §2.1 — the LLM proposes).
        """
        action_type = data.get("action_type")
        public_message = data.get("public_message")
        if not isinstance(public_message, str) or not public_message.strip():
            raise InvalidAgentDecisionError("public_message must be a non-empty string")
        dispatch = {
            "attack": self._map_attack,
            "move": self._map_move,
            "cast_spell": self._map_cast_spell,
            "dash": self._map_generic,
            "dodge": self._map_generic,
            "disengage": self._map_generic,
        }
        if action_type not in dispatch:
            raise InvalidAgentDecisionError(
                f"unsupported action_type: {action_type!r}"
            )
        proposal = dispatch[action_type](data, perception)
        return AgentDecision(
            proposal=proposal,
            public_message=public_message.strip(),
            party_message=self._map_note(data.get("party_message")),
            memory_note=self._map_note(data.get("memory_note")),
        )

    def _living_opponents(self, perception: AgentPerception) -> dict[str, OpponentBrief]:
        return {
            opponent.id: opponent
            for opponent in perception.opponents
            if not opponent.is_defeated
        }

    def _map_target(
        self, data: Mapping[str, Any], perception: AgentPerception
    ) -> CharacterId:
        target_id = data.get("target_id")
        if not isinstance(target_id, str) or not target_id:
            raise InvalidAgentDecisionError("target_id must be a non-empty string")
        living = self._living_opponents(perception)
        if target_id not in living:
            raise InvalidAgentDecisionError(
                f"target '{target_id}' is not a living opponent (living: {sorted(living)})"
            )
        return CharacterId(target_id)

    def _map_attack(
        self, data: Mapping[str, Any], perception: AgentPerception
    ) -> AttackProposal:
        return AttackProposal(
            actor_id=CharacterId(perception.active_actor_id),
            target_id=self._map_target(data, perception),
        )

    def _map_move(
        self, data: Mapping[str, Any], perception: AgentPerception
    ) -> MoveProposal:
        return MoveProposal(
            actor_id=CharacterId(perception.active_actor_id),
            square=self._map_square(data.get("square"), "square"),
        )

    def _map_cast_spell(
        self, data: Mapping[str, Any], perception: AgentPerception
    ) -> SpellCastProposal:
        spell_id = data.get("spell_id")
        if not isinstance(spell_id, str) or not spell_id:
            raise InvalidAgentDecisionError("spell_id must be a non-empty string")
        if spell_id not in perception.prepared_spells:
            raise InvalidAgentDecisionError(
                f"spell '{spell_id}' is not prepared (prepared: "
                f"{sorted(perception.prepared_spells)})"
            )
        target_id: CharacterId | None = None
        if data.get("target_id") is not None:
            target_id = self._map_target(data, perception)
        return SpellCastProposal(
            actor_id=CharacterId(perception.active_actor_id),
            spell_id=spell_id,
            slot_level=self._map_slot_level(data.get("slot_level")),
            target_id=target_id,
            origin=(
                self._map_square(data.get("origin"), "origin")
                if data.get("origin") is not None
                else None
            ),
            direction=self._map_direction(data.get("direction")),
        )

    def _map_generic(
        self, data: Mapping[str, Any], perception: AgentPerception
    ) -> GenericActionProposal:
        return GenericActionProposal(
            actor_id=CharacterId(perception.active_actor_id),
            action_type=ActionType(data["action_type"]),
        )

    @staticmethod
    def _map_square(raw: object, field: str) -> Square:
        """A decision square is a structural pair of non-negative integers;
        on-board placement, walls, and occupancy are the engine's authority."""
        if (
            not isinstance(raw, (list, tuple))
            or len(raw) != 2
            or not all(
                isinstance(coordinate, int) and not isinstance(coordinate, bool)
                for coordinate in raw
            )
            or raw[0] < 0
            or raw[1] < 0
        ):
            raise InvalidAgentDecisionError(
                f"{field} must be a pair of non-negative integers [x, y]"
            )
        return Square(raw[0], raw[1])

    @staticmethod
    def _map_slot_level(raw: object) -> int:
        if raw is None:
            return 0  # the spell's base level; the engine resolves the default
        if (
            not isinstance(raw, int)
            or isinstance(raw, bool)
            or not 1 <= raw <= 9
        ):
            raise InvalidAgentDecisionError("slot_level must be an integer from 1 to 9")
        return raw

    @staticmethod
    def _map_direction(raw: object) -> str | None:
        if raw is None:
            return None
        if raw not in ("n", "e", "s", "w"):
            raise InvalidAgentDecisionError("direction must be one of n, e, s, w")
        return raw

    @staticmethod
    def _map_note(raw: object) -> str | None:
        """Cosmetic fields are never a rejection — silence, collapse, truncate (spec §3.4)."""
        if not isinstance(raw, str):
            return None
        collapsed = " ".join(raw.split())
        if not collapsed:
            return None
        return collapsed[:_NOTE_MAX_CHARS]
