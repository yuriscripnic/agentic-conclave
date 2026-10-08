"""The hide resolver (R3 spec §3): d20 + dex vs a fixed DC of 10."""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import ActionRejected, HideAttempted, HideResolved
from domain.rules.actions.base import ActionType, GenericActionProposal, ValidationResult
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.conditions import effects_for
from domain.rules.dice import DiceRoller
from domain.space.geometry import line_of_sight
from domain.world.game import Game

HIDE_DC = 10


class HideResolver:
    action_type = ActionType.HIDE

    def __init__(self, dice: DiceRoller) -> None:
        self._checks = CheckResolver(dice)

    def _reject(
        self,
        proposal: GenericActionProposal,
        reason: str,
        code: str,
        collector: EventCollector,
    ) -> ValidationResult:
        collector.record(
            ActionRejected(
                actor_id=proposal.actor_id,
                action_type=proposal.action_type.value,
                reason=reason,
            )
        )
        return ValidationResult.reject(reason, code)

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        actor = game.characters[proposal.actor_id]
        # Hiding is a sight-based act: a blinded character cannot attempt it
        # (R4: the SIGHT auto-fail lands here until R6 tags skills).
        if effects_for(actor).auto_fail_checks_sight:
            return ValidationResult.reject(
                "you cannot see to hide", "action_unavailable"
            )
        board = combat.board
        if board is None:
            return ValidationResult.reject(
                "hiding needs a battle map", "action_unavailable"
            )
        actor_square = combat.positions.get(proposal.actor_id)
        if actor_square is None:
            return ValidationResult.reject(
                "actor is not part of this encounter", "action_unavailable"
            )
        for enemy_id in game.living_enemy_ids():
            enemy_square = combat.positions.get(enemy_id)
            if enemy_square is None:
                continue
            if line_of_sight(board, actor_square, enemy_square):
                return ValidationResult.reject(
                    "an enemy can see you", "action_unavailable"
                )
        return result

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = self.validate(game, combat, proposal)
        if not result.valid:
            return self._reject(proposal, result.reason, result.error_code, collector)
        actor = game.characters[proposal.actor_id]
        modifier = actor.ability_scores.modifier(AbilityType.DEXTERITY)
        collector.record(HideAttempted(character_id=actor.id))
        check = self._checks.ability_check(modifier, dc=HIDE_DC)
        combat.economy.use(self.action_type)
        collector.record(HideResolved(character_id=actor.id, hidden=check.success))
        if check.success:
            combat.hidden.add(actor.id)
        return result
