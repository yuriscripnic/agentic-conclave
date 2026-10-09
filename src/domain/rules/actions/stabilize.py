"""The stabilize resolver (R5 spec): a flat Wisdom check DC 10 saves a dying ally.

Stabilizing a dying creature is an action: reach it (5 ft on the board),
make a DC 10 Wisdom check. Success leaves ``combat.dying`` — the creature
is stable but stays unconscious at 0 hp. Failure changes nothing; the
attempt still spends the action.
"""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    StabilizeRequested,
    StabilizeResolved,
    Stabilized,
)
from domain.rules.actions.base import (
    ActionType,
    GenericActionProposal,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.dice import DiceRoller
from domain.space.geometry import distance_ft
from domain.world.game import Game

STABILIZE_DC = 10
STABILIZE_REACH_FT = 5


class StabilizeResolver:
    action_type = ActionType.STABILIZE

    def __init__(self, dice: DiceRoller, diagonal_rule: str = "5_10_5") -> None:
        self._checks = CheckResolver(dice)
        self._diagonal_rule = diagonal_rule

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
        target_id = proposal.target_id
        if target_id is None:
            return ValidationResult.reject(
                "stabilize needs a target", "invalid_target"
            )
        target = game.characters.get(target_id)
        if target is None or target.is_dead():
            return ValidationResult.reject(
                "no such living target", "invalid_target"
            )
        if target.hit_points.current > 0 or target_id not in combat.dying:
            return ValidationResult.reject(
                "the target is not dying", "invalid_action"
            )
        if (target_id in game.party_ids) != (
            proposal.actor_id in game.party_ids
        ):
            return ValidationResult.reject(
                "you cannot stabilize an enemy", "invalid_target"
            )
        board = combat.board
        if board is None:
            return result
        actor_square = combat.positions.get(proposal.actor_id)
        target_square = combat.positions.get(target_id)
        if actor_square is None or target_square is None:
            return ValidationResult.reject(
                "combatant is not part of this encounter", "action_unavailable"
            )
        if (
            distance_ft(
                actor_square, target_square, diagonal_rule=self._diagonal_rule
            )
            > STABILIZE_REACH_FT
        ):
            return ValidationResult.reject(
                "the target is out of reach", "out_of_range"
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
        target_id = proposal.target_id
        assert target_id is not None  # validate() rejected a missing target
        actor = game.characters[proposal.actor_id]
        collector.record(
            StabilizeRequested(actor_id=proposal.actor_id, target_id=target_id)
        )
        modifier = actor.ability_scores.modifier(AbilityType.WISDOM)
        check = self._checks.ability_check(modifier, dc=STABILIZE_DC)
        combat.economy.use(self.action_type)
        collector.record(
            StabilizeResolved(
                actor_id=proposal.actor_id,
                target_id=target_id,
                roll=check.roll,
                modifier=check.modifier,
                total=check.total,
                success=check.success,
            )
        )
        if check.success:
            del combat.dying[target_id]
            collector.record(Stabilized(character_id=target_id))
        return result
