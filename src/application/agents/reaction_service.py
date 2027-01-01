"""The reaction decision use case: ask an enemy agent, propose or decline."""

from __future__ import annotations

from dataclasses import replace

from ai.agents.errors import AgentRuntimeError, AgentRuntimeMisconfiguredError
from ai.agents.runtime import AgentRuntime
from ai.models.errors import ModelError
from ai.models.profiles import ModelProfileCatalog
from ai.models.types import LLMInvocation
from application.agents.character_agent import (
    DECISION_SCHEMA,
    AgentPersona,
    CharacterAgent,
    InvalidAgentDecisionError,
    ReactionContext,
)
from application.agents.perception import (
    OBSERVABLE_CONDITIONS,
    AgentNotInCombatError,
    AgentPerception,
    OpponentBrief,
    build_perception,
)
from application.agents.profiles import AgentProfileCatalog
from application.game_service import GameService
from application.telemetry import TelemetrySink, new_correlation_id, stamp_invocation
from application.views import GameView
from domain.combat.state import (
    Combat,
    CombatStatus,
    OpportunityAttackTrigger,
    ReactionSpellTrigger,
    ReactionTrigger,
    ReadiedActionTrigger,
)
from domain.common.ids import CharacterId
from domain.rules.actions import (
    OpportunityAttackProposal,
    ReactionSpellProposal,
    ReadiedAttackProposal,
)
from domain.rules.actions.reaction import ReactionProposal
from domain.rules.errors import RulesetError
from domain.space.geometry import distance_ft
from domain.space.square import Square
from domain.world.game import Game

_DEFAULT_DIAGONAL_RULE = "5_10_5"


def _trigger_owner(trigger: ReactionTrigger) -> CharacterId:
    if isinstance(trigger, OpportunityAttackTrigger):
        return trigger.enemy_id
    return trigger.actor_id


def _proposal_matches_trigger(
    trigger: ReactionTrigger, proposal: ReactionProposal
) -> bool:
    if isinstance(trigger, OpportunityAttackTrigger):
        return (
            isinstance(proposal, OpportunityAttackProposal)
            and proposal.actor_id == trigger.enemy_id
            and proposal.target_id == trigger.mover_id
        )
    if isinstance(trigger, ReadiedActionTrigger):
        return (
            isinstance(proposal, ReadiedAttackProposal)
            and proposal.actor_id == trigger.actor_id
            and proposal.target_id == trigger.target_id
        )
    if isinstance(trigger, ReactionSpellTrigger):
        return (
            isinstance(proposal, ReactionSpellProposal)
            and proposal.actor_id == trigger.actor_id
            and proposal.spell_id == trigger.spell_id
        )
    return False


class ReactionTurnService:
    """Decides any reaction trigger through the agent pipeline.

    The service never mutates state: it returns a proposal (or None for a
    decline / model failure) and GameService resolves it. The deterministic
    fallback for every failure is decline (reaction-economy spec §6.2)."""

    def __init__(
        self,
        game_service: GameService,
        runtime: AgentRuntime,
        catalog: ModelProfileCatalog,
        agent_profiles: AgentProfileCatalog,
        *,
        max_action_retries: int | None = None,
        telemetry: TelemetrySink | None = None,
    ) -> None:
        self._game_service = game_service
        self._runtime = runtime
        self._catalog = catalog
        self._max_action_retries = (
            max_action_retries
            if max_action_retries is not None
            else agent_profiles.max_action_retries
        )
        self._telemetry = telemetry
        self._agents: dict[str, AgentPersona] = {}
        # Wiring the service makes it the game's reaction decider by default.
        game_service.set_reaction_decider(self)

    def register(self, actor_id: CharacterId, profile: AgentPersona) -> None:
        """Register an agent-controlled actor; accepts AgentProfile or
        EnemyAgentProfile (the Task 6 profile without stats)."""
        self._agents[actor_id.value] = profile

    def is_agent_controlled(self, actor_id: CharacterId) -> bool:
        return actor_id.value in self._agents

    def decide(
        self,
        game: Game,
        combat: Combat,
        trigger: ReactionTrigger,
    ) -> ReactionProposal | None:
        owner_id = _trigger_owner(trigger)
        profile = self._agents.get(owner_id.value)
        if profile is None or combat.status is not CombatStatus.ACTIVE:
            return None
        try:
            context = self._build_context(game, trigger)
        except AgentNotInCombatError:
            return None
        if context is None:
            return None
        agent = CharacterAgent(profile)
        invocations: list[LLMInvocation] = []
        rejection: str | None = None
        correlation_id = new_correlation_id()
        try:
            try:
                model_profile = self._catalog.get(profile.model_profile)
            except ModelError:
                # A missing/mistyped model profile is a misconfiguration, not a
                # retryable failure: fall back to decline immediately.
                return None
            for _ in range(1, self._max_action_retries + 2):
                try:
                    response = self._runtime.decide_structured(
                        profile=model_profile,
                        system=agent.build_reaction_system_prompt(
                            context.trigger_kind
                        ),
                        user=agent.build_reaction_user_prompt(
                            context, rejection=rejection
                        ),
                        schema=DECISION_SCHEMA,
                    )
                    invocations.append(response.invocation)
                    decision = agent.map_reaction_decision(response.data, context)
                except AgentRuntimeMisconfiguredError as error:
                    if error.last_invocation is not None:
                        invocations.append(error.last_invocation)
                    return None
                except AgentRuntimeError as error:
                    if error.last_invocation is not None:
                        invocations.append(error.last_invocation)
                    rejection = f"model failure: {error}"
                    continue
                except InvalidAgentDecisionError as error:
                    rejection = str(error)
                    continue
                if decision is None:
                    return None
                proposal = decision.proposal
                if (
                    isinstance(
                        proposal,
                        (
                            OpportunityAttackProposal,
                            ReadiedAttackProposal,
                            ReactionSpellProposal,
                        ),
                    )
                    and _proposal_matches_trigger(trigger, proposal)
                ):
                    return proposal
                rejection = (
                    f"unsupported reaction proposal: {proposal.action_type.value}"
                )
            return None
        finally:
            self._flush(game, owner_id.value, correlation_id, invocations)

    def _build_context(
        self, game: Game, trigger: ReactionTrigger
    ) -> ReactionContext | None:
        view = self._game_service.get_view(game.game_id)
        ruleset = self._game_service.ruleset
        diagonal_rule = (
            ruleset.diagonal_rule
            if ruleset is not None
            else _DEFAULT_DIAGONAL_RULE
        )
        owner_id = _trigger_owner(trigger)
        perception = build_perception(
            view,
            owner_id.value,
            diagonal_rule=diagonal_rule,
            require_active=False,
        )
        if isinstance(trigger, OpportunityAttackTrigger):
            mover = next(
                (
                    brief
                    for brief in perception.opponents
                    if brief.id == trigger.mover_id.value
                ),
                None,
            )
            if mover is None:
                return None
            perception = replace(
                perception,
                active_actor_id=owner_id.value,
                opponents=(mover,),
            )
            return ReactionContext(
                actor_id=trigger.enemy_id,
                perception=perception,
                mover=mover,
                provoking_square=trigger.from_square,
                trigger=trigger,
                trigger_kind="opportunity_attack",
            )
        if isinstance(trigger, ReadiedActionTrigger):
            target = next(
                (
                    brief
                    for brief in perception.opponents
                    if brief.id == trigger.target_id.value
                ),
                None,
            )
            if target is None:
                return None
            perception = replace(
                perception,
                active_actor_id=owner_id.value,
                opponents=(target,),
            )
            return ReactionContext(
                actor_id=trigger.actor_id,
                perception=perception,
                mover=target,
                provoking_square=target.square or perception.self_square,
                trigger=trigger,
                trigger_kind="readied_action",
            )
        if isinstance(trigger, ReactionSpellTrigger):
            if trigger.spell_id in ("shield", "counterspell"):
                focus_id: str | None = (
                    str(trigger.source_id)
                    if trigger.source_id is not None
                    else None
                )
            elif trigger.spell_id == "feather_fall":
                focus_id = (
                    str(trigger.falling_ids[0])
                    if trigger.falling_ids
                    else None
                )
            else:
                focus_id = (
                    str(trigger.source_id)
                    if trigger.source_id is not None
                    else (
                        str(trigger.falling_ids[0])
                        if trigger.falling_ids
                        else None
                    )
                )
            mover = self._brief_for(
                view, focus_id, perception, diagonal_rule
            )
            if mover is None:
                return None
            perception = replace(
                perception,
                active_actor_id=owner_id.value,
                opponents=(mover,),
            )
            spell_level = 0
            if ruleset is not None:
                try:
                    spell_level = ruleset.spell(trigger.spell_id).level
                except (RulesetError, KeyError):
                    spell_level = 0
            return ReactionContext(
                actor_id=trigger.actor_id,
                perception=perception,
                mover=mover,
                provoking_square=mover.square or perception.self_square,
                trigger=trigger,
                trigger_kind="reaction_spell",
                spell_id=trigger.spell_id,
                spell_level=spell_level,
                source_spell_id=trigger.source_spell_id,
                falling_ids=tuple(
                    str(falling) for falling in trigger.falling_ids
                ),
            )
        return None

    @staticmethod
    def _brief_for(
        view: GameView,
        focus_id: str | None,
        perception: AgentPerception,
        diagonal_rule: str,
    ) -> OpponentBrief | None:
        """The trigger's target/source brief; visible data only (§20)."""
        if focus_id is None:
            return None
        for brief in perception.opponents:
            if brief.id == focus_id:
                return brief
        if focus_id == perception.self_view.id:
            me = perception.self_view
            return OpponentBrief(
                id=me.id,
                name=me.name,
                is_defeated=me.is_defeated,
                square=perception.self_square,
                distance_ft=0 if perception.self_square is not None else None,
                observable_conditions=tuple(
                    sorted(
                        condition
                        for condition in me.conditions
                        if condition in OBSERVABLE_CONDITIONS
                    )
                ),
            )
        for character in (*view.party, *view.enemies):
            if character.id != focus_id:
                continue
            square: Square | None = None
            feet: int | None = None
            if view.combat is not None and view.combat.map is not None:
                raw = view.combat.map.positions.get(focus_id)
                if raw is not None:
                    square = Square(raw[0], raw[1])
                    if perception.self_square is not None:
                        feet = distance_ft(
                            perception.self_square,
                            square,
                            diagonal_rule=diagonal_rule,
                        )
            return OpponentBrief(
                id=character.id,
                name=character.name,
                is_defeated=character.is_defeated,
                square=square,
                distance_ft=feet,
                observable_conditions=tuple(
                    sorted(
                        condition
                        for condition in character.conditions
                        if condition in OBSERVABLE_CONDITIONS
                    )
                ),
            )
        return None

    def _flush(
        self,
        game: Game,
        agent_id: str,
        correlation_id: str,
        invocations: list[LLMInvocation],
    ) -> None:
        enriched = tuple(
            stamp_invocation(
                invocation,
                game_id=str(game.game_id),
                agent_id=agent_id,
                correlation_id=correlation_id,
            )
            for invocation in invocations
        )
        if self._telemetry is not None:
            for invocation in enriched:
                self._telemetry.record(invocation)
