"""One character agent: identity, prompts, and structured-decision mapping."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ai.memory.types import MemoryRecord
from application.agents.party_board import PartyMessage
from application.agents.perception import AgentPerception, OpponentBrief
from domain.combat.state import (
    ReactionSpellTrigger,
    ReactionTrigger,
    ReadiedActionTrigger,
)
from domain.common.ids import CharacterId
from domain.rules.actions import (
    ActionType,
    AttackProposal,
    GenericActionProposal,
    MoveProposal,
    OpportunityAttackProposal,
    ReactionSpellProposal,
    ReadiedAttackProposal,
    SpellCastProposal,
)
from domain.space.square import Square


class AgentPersona(Protocol):
    """The profile fields the prompts read; satisfied by AgentProfile and the
    EnemyAgentProfile added by the composition-root task (no stats needed)."""

    character_name: str
    character_class: str
    persona: str
    objective: str
    model_profile: str


DECISION_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "action_type": {
            "type": "string",
            "enum": [
                "attack",
                "move",
                "cast_spell",
                "dash",
                "dodge",
                "disengage",
                "opportunity_attack",
                "readied_action",
                "reaction_spell",
                "decline",
            ],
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


_REACTION_SPELL_IDS = frozenset({"shield", "counterspell", "feather_fall"})
_REACTION_TRIGGER_KINDS = frozenset(
    {"opportunity_attack", "readied_action", "reaction_spell"}
)


def _normalize_trigger_kind(trigger_kind: str, spell_id: str = "") -> str:
    if trigger_kind in _REACTION_TRIGGER_KINDS:
        return trigger_kind
    if trigger_kind in _REACTION_SPELL_IDS or spell_id in _REACTION_SPELL_IDS:
        return "reaction_spell"
    return trigger_kind


@dataclass(frozen=True)
class ReactionContext:
    """One reaction trigger's view for an agent decision (spec §6.2).

    The trigger target/source is the one legal target (``mover``); the mapper
    fixes the proposal's actor and targets from this context, never from the
    model's output."""

    actor_id: CharacterId
    perception: AgentPerception
    mover: OpponentBrief
    provoking_square: Square | None = None
    trigger: ReactionTrigger | None = None
    trigger_kind: str = "opportunity_attack"
    spell_id: str = ""
    spell_level: int = 0
    source_spell_id: str = ""
    falling_ids: tuple[str, ...] = ()


class CharacterAgent:
    """Prompt construction and decision mapping for one agent-controlled character."""

    def __init__(self, profile: AgentPersona) -> None:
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

    def build_reaction_system_prompt(
        self, trigger_kind: str = "opportunity_attack"
    ) -> str:
        kind = _normalize_trigger_kind(trigger_kind)
        if kind == "readied_action":
            return (
                f"You are {self._profile.character_name}, a {self._profile.character_class} "
                "in a tabletop role-playing combat.\n"
                f"Personality: {self._profile.persona}\n"
                f"Objective: {self._profile.objective}\n"
                "\n"
                "A hostile creature triggered your readied action.\n"
                "Rules:\n"
                "- Choose exactly one action_type: readied_action to take your "
                "readied weapon attack, or decline to let the moment pass.\n"
                "- readied_action: no target_id is needed; the trigger's target is "
                "the only legal target and the response is fixed as weapon_attack.\n"
                "- decline: no parameters.\n"
                "- Taking the attack spends your reaction and consumes your "
                "readied action.\n"
                "- The rules engine validates the attack: an illegal one is rejected "
                "and you must choose again.\n"
                '- Reply ONLY with a JSON object: action_type ("readied_action" or '
                '"decline"), public_message (a short first-person battle cry or '
                "rationale; never hidden reasoning), and optionally party_message and "
                "memory_note (each one short sentence).\n"
                "- No other keys, no prose outside the JSON."
            )
        if kind == "reaction_spell":
            return (
                f"You are {self._profile.character_name}, a {self._profile.character_class} "
                "in a tabletop role-playing combat.\n"
                f"Personality: {self._profile.persona}\n"
                f"Objective: {self._profile.objective}\n"
                "\n"
                "A trigger allows you to cast a reaction spell.\n"
                "Rules:\n"
                "- Choose exactly one action_type: reaction_spell to cast the "
                "reaction spell named by the trigger, or decline to let it pass.\n"
                "- reaction_spell: no spell_id or target_id is needed; the spell, "
                "its slot level, and its targets are fixed by the trigger.\n"
                "- decline: no parameters.\n"
                "- Casting the spell spends your reaction.\n"
                "- The rules engine validates the spell: an illegal one is rejected "
                "and you must choose again.\n"
                '- Reply ONLY with a JSON object: action_type ("reaction_spell" or '
                '"decline"), public_message (a short first-person battle cry or '
                "rationale; never hidden reasoning), and optionally party_message and "
                "memory_note (each one short sentence).\n"
                "- No other keys, no prose outside the JSON."
            )
        return (
            f"You are {self._profile.character_name}, a {self._profile.character_class} "
            "in a tabletop role-playing combat.\n"
            f"Personality: {self._profile.persona}\n"
            f"Objective: {self._profile.objective}\n"
            "\n"
            "An enemy just moved out of your reach, triggering an opportunity attack.\n"
            "Rules:\n"
            "- Choose exactly one action_type: opportunity_attack to strike the "
            "mover, or decline to let them go.\n"
            "- opportunity_attack: no target_id is needed; the mover is the only "
            "legal target.\n"
            "- decline: no parameters.\n"
            "- Taking the attack spends your reaction for this round.\n"
            "- The rules engine validates the attack: an illegal one is rejected "
            "and you must choose again.\n"
            '- Reply ONLY with a JSON object: action_type ("opportunity_attack" or '
            '"decline"), public_message (a short first-person battle cry or '
            "rationale; never hidden reasoning), and optionally party_message and "
            "memory_note (each one short sentence).\n"
            "- No other keys, no prose outside the JSON."
        )

    def build_reaction_user_prompt(
        self, context: ReactionContext, *, rejection: str | None = None
    ) -> str:
        kind = _normalize_trigger_kind(context.trigger_kind, context.spell_id)
        if kind == "readied_action":
            return self._readied_reaction_user_prompt(context, rejection)
        if kind == "reaction_spell":
            return self._reaction_spell_user_prompt(context, rejection)
        return self._opportunity_attack_user_prompt(context, rejection)

    @staticmethod
    def _self_reaction_lines(context: ReactionContext) -> list[str]:
        perception = context.perception
        me = perception.self_view
        conditions = ", ".join(me.conditions) if me.conditions else "none"
        lines = [
            f"You: {me.name} (level {me.level}, {me.character_class}), "
            f"HP {me.hp_current}/{me.hp_max}, AC {me.armor_class}, "
            f"conditions: {conditions}.",
        ]
        if perception.self_square is not None:
            lines.append(f"Position: {_coords(perception.self_square)}.")
        return lines

    @staticmethod
    def _target_reaction_lines(context: ReactionContext) -> list[str]:
        mover = context.mover
        return [
            "Opponents:",
            f"- {mover.id}: {mover.name} "
            f"({'defeated' if mover.is_defeated else 'standing'})"
            + (f" at {_coords(mover.square)}" if mover.square is not None else ""),
            f"Turn order: {', '.join(context.perception.initiative_order)}",
        ]

    def _opportunity_attack_user_prompt(
        self, context: ReactionContext, rejection: str | None
    ) -> str:
        perception = context.perception
        mover = context.mover
        destination = (
            f" to {_coords(mover.square)}" if mover.square is not None else ""
        )
        origin = (
            _coords(context.provoking_square)
            if context.provoking_square is not None
            else "an unknown square"
        )
        lines = [
            f"Round {perception.round_number}. Reaction trigger: {mover.name} "
            f"({mover.id}) left your reach, moving from {origin}{destination}.",
            *self._self_reaction_lines(context),
            *self._target_reaction_lines(context),
        ]
        if rejection is not None:
            lines.append(f"Your previous decision was rejected: {rejection}. Choose again.")
        return "\n".join(lines)

    def _readied_reaction_user_prompt(
        self, context: ReactionContext, rejection: str | None
    ) -> str:
        perception = context.perception
        target = context.mover
        trigger_text = ""
        if isinstance(context.trigger, ReadiedActionTrigger):
            trigger_text = f" ({context.trigger.trigger})"
        lines = [
            f"Round {perception.round_number}. Reaction trigger: {target.name} "
            f"({target.id}) triggered your readied action{trigger_text}; your "
            "readied response is weapon_attack.",
            *self._self_reaction_lines(context),
            *self._target_reaction_lines(context),
        ]
        if rejection is not None:
            lines.append(f"Your previous decision was rejected: {rejection}. Choose again.")
        return "\n".join(lines)

    def _reaction_spell_user_prompt(
        self, context: ReactionContext, rejection: str | None
    ) -> str:
        perception = context.perception
        source = context.mover
        spell_id = context.spell_id
        if not spell_id and isinstance(context.trigger, ReactionSpellTrigger):
            spell_id = context.trigger.spell_id
        if spell_id == "shield":
            trigger_line = (
                f"Round {perception.round_number}. Reaction trigger: {source.name} "
                f"({source.id}) hit you with an attack; you may cast shield "
                "(+5 AC until the start of your next turn)."
            )
        elif spell_id == "counterspell":
            source_spell = context.source_spell_id or "a spell"
            trigger_line = (
                f"Round {perception.round_number}. Reaction trigger: {source.name} "
                f"({source.id}) is casting {source_spell} within 60 ft; you may cast "
                f"counterspell against {source.name} (the caster makes a Constitution "
                "saving throw against your spell save DC)."
            )
        elif spell_id == "feather_fall":
            falling = (
                ", ".join(context.falling_ids)
                if context.falling_ids
                else "creatures"
            )
            trigger_line = (
                f"Round {perception.round_number}. Reaction trigger: falling "
                f"creatures ({falling}) within 60 ft; you may cast feather_fall on "
                "up to five of them."
            )
        else:
            trigger_line = (
                f"Round {perception.round_number}. Reaction trigger: you may cast "
                f"{spell_id or 'a reaction spell'}."
            )
        lines = [
            trigger_line,
            *self._self_reaction_lines(context),
            *self._target_reaction_lines(context),
        ]
        if rejection is not None:
            lines.append(f"Your previous decision was rejected: {rejection}. Choose again.")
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

    def map_reaction_decision(
        self, data: Mapping[str, Any], context: ReactionContext
    ) -> AgentDecision | None:
        """Map a reaction decision from the trigger's ReactionContext.

        ``decline`` is legal and yields ``None`` (no proposal). The actor,
        spell, and targets are fixed by the context; the model never chooses
        them."""
        action_type = data.get("action_type")
        public_message = data.get("public_message")
        if not isinstance(public_message, str) or not public_message.strip():
            raise InvalidAgentDecisionError("public_message must be a non-empty string")
        if action_type == "decline":
            return None
        kind = _normalize_trigger_kind(context.trigger_kind, context.spell_id)
        if kind == "opportunity_attack":
            proposal = self._map_opportunity_attack_reaction(action_type, context)
        elif kind == "readied_action":
            proposal = self._map_readied_reaction(action_type, context)
        elif kind == "reaction_spell":
            proposal = self._map_reaction_spell(action_type, context)
        else:
            raise InvalidAgentDecisionError(
                f"unsupported reaction trigger kind: {kind!r}"
            )
        return AgentDecision(
            proposal=proposal,
            public_message=public_message.strip(),
            party_message=self._map_note(data.get("party_message")),
            memory_note=self._map_note(data.get("memory_note")),
        )

    @staticmethod
    def _map_opportunity_attack_reaction(
        action_type: object, context: ReactionContext
    ) -> OpportunityAttackProposal:
        if action_type != "opportunity_attack":
            raise InvalidAgentDecisionError(
                f"unsupported reaction action_type: {action_type!r}"
            )
        return OpportunityAttackProposal(
            actor_id=context.actor_id,
            target_id=CharacterId(context.mover.id),
            provoking_square=context.provoking_square,
        )

    @staticmethod
    def _map_readied_reaction(
        action_type: object, context: ReactionContext
    ) -> ReadiedAttackProposal:
        if action_type != "readied_action":
            raise InvalidAgentDecisionError(
                f"unsupported reaction action_type: {action_type!r}"
            )
        target_id = (
            context.trigger.target_id
            if isinstance(context.trigger, ReadiedActionTrigger)
            else CharacterId(context.mover.id)
        )
        return ReadiedAttackProposal(
            actor_id=context.actor_id,
            target_id=target_id,
        )

    @staticmethod
    def _context_spell_id(context: ReactionContext) -> str:
        if context.spell_id:
            return context.spell_id
        if isinstance(context.trigger, ReactionSpellTrigger):
            return context.trigger.spell_id
        if context.trigger_kind in _REACTION_SPELL_IDS:
            return context.trigger_kind
        return ""

    def _map_reaction_spell(
        self, action_type: object, context: ReactionContext
    ) -> ReactionSpellProposal:
        if action_type != "reaction_spell":
            raise InvalidAgentDecisionError(
                f"unsupported reaction action_type: {action_type!r}"
            )
        spell_id = self._context_spell_id(context)
        if not spell_id:
            raise InvalidAgentDecisionError("reaction spell trigger names no spell")
        target_id: CharacterId | None = None
        target_ids: tuple[CharacterId, ...] = ()
        if spell_id == "shield":
            target_id = context.actor_id
        elif spell_id == "counterspell":
            if (
                isinstance(context.trigger, ReactionSpellTrigger)
                and context.trigger.source_id is not None
            ):
                target_id = context.trigger.source_id
            else:
                target_id = CharacterId(context.mover.id)
        elif spell_id == "feather_fall":
            target_ids = tuple(
                falling_id
                if isinstance(falling_id, CharacterId)
                else CharacterId(str(falling_id))
                for falling_id in context.falling_ids[:5]
            )
            if not target_ids:
                raise InvalidAgentDecisionError(
                    "feather_fall trigger names no falling creatures"
                )
        else:
            raise InvalidAgentDecisionError(
                f"unsupported reaction spell: {spell_id!r}"
            )
        source_spell_id = context.source_spell_id
        if not source_spell_id and isinstance(context.trigger, ReactionSpellTrigger):
            source_spell_id = context.trigger.source_spell_id
        return ReactionSpellProposal(
            actor_id=context.actor_id,
            spell_id=spell_id,
            slot_level=context.spell_level,
            target_id=target_id,
            target_ids=target_ids,
            trigger_kind=spell_id,
            source_spell_id=source_spell_id,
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
