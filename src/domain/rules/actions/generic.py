"""Resolvers for the state-effect actions: dash, dodge, disengage (R3 spec §3)."""

from __future__ import annotations

from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    DashResolved,
    DisengageResolved,
    DodgeResolved,
)
from domain.rules.actions.base import (
    ActionType,
    GenericActionProposal,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.world.game import Game


class _TurnEffectResolver:
    """Base for actions whose resolve is: validate, use economy, record, mark."""

    action_type: ActionType

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        return validate_turn(game, combat, proposal)

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = self.validate(game, combat, proposal)
        if not result.valid:
            collector.record(
                ActionRejected(
                    actor_id=proposal.actor_id,
                    action_type=proposal.action_type.value,
                    reason=result.reason,
                )
            )
            return result
        combat.economy.use(self.action_type)
        self._apply(game, combat, proposal, collector)
        return result

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        raise NotImplementedError


class DashResolver(_TurnEffectResolver):
    action_type = ActionType.DASH

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if combat.economy.remaining_movement_ft() <= 0:
            return ValidationResult.reject(
                "no movement left to dash", "action_unavailable"
            )
        return result

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        actor = game.characters[proposal.actor_id]
        combat.economy.movement_budget_ft += actor.speed_ft
        collector.record(DashResolved(character_id=proposal.actor_id))


class DodgeResolver(_TurnEffectResolver):
    action_type = ActionType.DODGE

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        combat.dodging.add(proposal.actor_id)
        collector.record(DodgeResolved(character_id=proposal.actor_id))


class DisengageResolver(_TurnEffectResolver):
    action_type = ActionType.DISENGAGE

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        combat.disengaging.add(proposal.actor_id)
        collector.record(DisengageResolved(character_id=proposal.actor_id))
