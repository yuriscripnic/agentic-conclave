"""ActionResolver protocol and the shared turn pre-check (R3 spec §2)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from domain.combat.state import Combat, CombatStatus
from domain.events.collector import EventCollector
from domain.rules.actions.base import (
    ActionType,
    GenericActionProposal,
    ValidationResult,
)
from domain.world.game import Game


@runtime_checkable
class ActionResolver(Protocol):
    action_type: ActionType

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult: ...

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult: ...


def validate_turn(
    game: Game, combat: Combat, proposal: GenericActionProposal
) -> ValidationResult:
    """Shared pre-check every resolver runs first (R3 spec §2)."""
    if combat.status is not CombatStatus.ACTIVE:
        return ValidationResult.reject("combat is not active", "combat_not_active")
    if proposal.actor_id != combat.active_actor():
        return ValidationResult.reject(
            f"it is not {proposal.actor_id}'s turn", "not_your_turn"
        )
    actor = game.characters.get(proposal.actor_id)
    if actor is None or actor.is_defeated():
        return ValidationResult.reject("actor cannot act", "not_your_turn")
    if not combat.economy.can_take_action(proposal.action_type):
        return ValidationResult.reject(
            "the action is no longer available this turn", "action_unavailable"
        )
    return ValidationResult.ok()
