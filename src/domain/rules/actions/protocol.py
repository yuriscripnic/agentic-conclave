"""ActionResolver protocol and the shared turn pre-check (R3 spec §2)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from domain.combat.state import Combat, CombatStatus
from domain.events.collector import EventCollector
from domain.rules.actions.base import (
    ACTION_CATEGORY,
    ActionCategory,
    ActionType,
    GenericActionProposal,
    ValidationResult,
)
from domain.rules.conditions import effects_for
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
    game: Game,
    combat: Combat,
    proposal: GenericActionProposal,
    category: ActionCategory | None = None,
    *,
    reaction: bool = False,
    allow_self_target: bool = False,
) -> ValidationResult:
    """Shared pre-check every resolver runs first (R3 spec §2).

    ``category`` overrides the proposal's own category (R9 9c): a
    bonus-action spell cast is checked against the bonus-action pool, not
    the main action, so it stays legal after the action is spent.

    ``reaction=True`` swaps the active-actor check for the per-combatant
    reaction path (reaction-economy design §2.3): the actor need not be the
    active actor, but must be alive, able to act, have an unspent reaction,
    and target someone on the opposing side (the mover).
    """
    resolved = category if category is not None else ACTION_CATEGORY[proposal.action_type]
    if combat.status is not CombatStatus.ACTIVE:
        return ValidationResult.reject("combat is not active", "combat_not_active")
    if combat.suspended_resolution is not None and not reaction:
        return ValidationResult.reject(
            "a reaction is pending before actions can resume",
            "reaction_pending",
        )
    if not reaction and proposal.actor_id != combat.active_actor():
        return ValidationResult.reject(
            f"it is not {proposal.actor_id}'s turn", "not_your_turn"
        )
    actor = game.characters.get(proposal.actor_id)
    if actor is None or actor.is_defeated():
        return ValidationResult.reject("actor cannot act", "not_your_turn")
    if reaction:
        mover_id = getattr(proposal, "target_id", None)
        self_target = allow_self_target and mover_id == actor.id
        if mover_id is not None and mover_id == actor.id and not self_target:
            return ValidationResult.reject(
                "a combatant cannot react against itself", "invalid_target"
            )
        if effects_for(actor).blocks_actions:
            return ValidationResult.reject(
                "you are incapacitated and cannot take reactions",
                "action_unavailable",
            )
        if not combat.can_take_reaction(proposal.actor_id):
            return ValidationResult.reject(
                "the reaction is no longer available", "action_unavailable"
            )
        if (
            mover_id is not None
            and mover_id in game.characters
            and game.side_of(mover_id) == game.side_of(proposal.actor_id)
            and not self_target
        ):
            return ValidationResult.reject(
                "cannot react against a member of your own side", "invalid_target"
            )
        return ValidationResult.ok()
    if effects_for(actor).blocks_actions and resolved is not ActionCategory.FREE:
        return ValidationResult.reject(
            "you are incapacitated and cannot take actions",
            "action_unavailable",
        )
    if resolved is ActionCategory.BONUS_ACTION:
        available = combat.economy.can_take_bonus_action()
    else:
        available = combat.economy.can_take_action(proposal.action_type)
    if not available:
        return ValidationResult.reject(
            "the action is no longer available this turn", "action_unavailable"
        )
    return ValidationResult.ok()
