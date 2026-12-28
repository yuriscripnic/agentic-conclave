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
    CharacterAgent,
    InvalidAgentDecisionError,
    ReactionContext,
)
from application.agents.perception import build_perception
from application.agents.profiles import AgentProfile, AgentProfileCatalog
from application.game_service import GameService
from application.telemetry import TelemetrySink, new_correlation_id, stamp_invocation
from domain.combat.state import Combat, CombatStatus, OpportunityAttackTrigger
from domain.common.ids import CharacterId
from domain.rules.actions import OpportunityAttackProposal
from domain.world.game import Game

_DEFAULT_DIAGONAL_RULE = "5_10_5"


class ReactionTurnService:
    """Decides an enemy's opportunity attack through the agent pipeline.

    The service never mutates state: it returns a proposal (or None for a
    decline / model failure) and GameService resolves it. The deterministic
    fallback for every failure is decline (reaction-economy spec §2.6)."""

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
        self._agents: dict[str, AgentProfile] = {}
        # Wiring the service makes it the game's reaction decider by default.
        game_service.set_reaction_decider(self)

    def register(self, actor_id: CharacterId, profile: AgentProfile) -> None:
        self._agents[actor_id.value] = profile

    def is_agent_controlled(self, actor_id: CharacterId) -> bool:
        return actor_id.value in self._agents

    def decide(
        self,
        game: Game,
        combat: Combat,
        trigger: OpportunityAttackTrigger,
    ) -> OpportunityAttackProposal | None:
        profile = self._agents.get(trigger.enemy_id.value)
        if profile is None or combat.status is not CombatStatus.ACTIVE:
            return None
        context = self._build_context(game, trigger)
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
                        system=agent.build_reaction_system_prompt(),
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
                if isinstance(proposal, OpportunityAttackProposal):
                    return proposal
                rejection = (
                    f"unsupported reaction proposal: {proposal.action_type.value}"
                )
            return None
        finally:
            self._flush(game, trigger.enemy_id.value, correlation_id, invocations)

    def _build_context(
        self, game: Game, trigger: OpportunityAttackTrigger
    ) -> ReactionContext | None:
        view = self._game_service.get_view(game.game_id)
        ruleset = self._game_service.ruleset
        diagonal_rule = (
            ruleset.diagonal_rule
            if ruleset is not None
            else _DEFAULT_DIAGONAL_RULE
        )
        perception = build_perception(
            view,
            trigger.enemy_id.value,
            diagonal_rule=diagonal_rule,
            require_active=False,
        )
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
            active_actor_id=trigger.enemy_id.value,
            opponents=(mover,),
        )
        return ReactionContext(
            actor_id=trigger.enemy_id,
            perception=perception,
            mover=mover,
            provoking_square=trigger.from_square,
        )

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
