"""MoveResolver — one grid move per proposal (Bridge design §3).

Movement is not an action (R3 spec §1): the resolver spends the turn's
movement budget, never the action pool. The proposal carries only the
destination; occupancy, bounds, walls, and cost are engine authority (§2.1).
Any positioned combatant occupies their square — the mover's own square
excepted — so a fallen foe's square is blocked until positions change.

SRD deviation: the cost is the path-independent straight-line distance to
the destination with the ruleset's diagonal rule (R2) — no line-of-path
check and no path-finding. The SRD permits any path up to speed; a future
movement refinement can replace the cost model without touching callers.
"""

from __future__ import annotations

from domain.combat.state import Combat, OpportunityAttackTrigger
from domain.common.ids import CharacterId
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    Moved,
    OpportunityAttackTriggered,
)
from domain.rules.actions.base import (
    ActionType,
    MoveProposal,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.conditions import effects_for
from domain.space.geometry import distance_ft
from domain.space.square import Square
from domain.world.game import Game

#: SRD 5.2 Opportunity Attacks: "within 5 feet of you" (no reach > 5 ft yet).
OPPORTUNITY_ATTACK_REACH_FT = 5


class MoveResolver:
    action_type = ActionType.MOVE

    def __init__(self, diagonal_rule: str = "5_10_5") -> None:
        self._diagonal_rule = diagonal_rule

    def validate(
        self, game: Game, combat: Combat, proposal: MoveProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if combat.board is None:
            return ValidationResult.reject(
                "no battle map is loaded for this fight", "invalid_action"
            )
        actor_square = combat.positions.get(proposal.actor_id)
        if actor_square is None:
            return ValidationResult.reject(
                f"{proposal.actor_id} has no position on the battle map",
                "invalid_action",
            )
        if not combat.board.in_bounds(proposal.square):
            return ValidationResult.reject(
                f"square {proposal.square} is outside the battle map",
                "invalid_action",
            )
        if combat.board.is_wall(proposal.square):
            return ValidationResult.reject(
                f"square {proposal.square} is a wall", "invalid_action"
            )
        if _occupant(combat, proposal.square) not in (None, proposal.actor_id):
            return ValidationResult.reject(
                f"square {proposal.square} is occupied", "invalid_action"
            )
        feet = distance_ft(
            actor_square, proposal.square, diagonal_rule=self._diagonal_rule
        )
        if feet > combat.economy.remaining_movement_ft():
            return ValidationResult.reject(
                f"moving {feet} ft needs more movement than the "
                f"{combat.economy.remaining_movement_ft()} ft left this turn",
                "action_unavailable",
            )
        return result

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: MoveProposal,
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
        actor_square = combat.positions[proposal.actor_id]
        feet = distance_ft(
            actor_square, proposal.square, diagonal_rule=self._diagonal_rule
        )
        combat.economy.use_movement(feet)
        combat.positions[proposal.actor_id] = proposal.square
        collector.record(
            Moved(
                character_id=proposal.actor_id,
                to_square=proposal.square,
                feet=feet,
            )
        )
        self._trigger_opportunity_attacks(
            game, combat, proposal.actor_id, actor_square, proposal.square, collector
        )
        return result

    def _trigger_opportunity_attacks(
        self,
        game: Game,
        combat: Combat,
        mover_id: CharacterId,
        from_square: Square,
        to_square: Square,
        collector: EventCollector,
    ) -> None:
        """Append one trigger per hostile enemy whose reach the mover left.

        Pure position/side/condition arithmetic (reaction-economy design
        §2.4): no dice. Disengaging suppresses every trigger (and so does an
        unseen mover: SRD 5.2 "a creature that you can see"). Triggers are
        appended in ``combat.positions`` order and are never auto-resolved.
        """
        if mover_id in combat.disengaging:
            return
        if mover_id in combat.hidden:
            return
        mover_side = game.side_of(mover_id)
        for enemy_id, enemy_square in combat.positions.items():
            if enemy_id == mover_id or enemy_id not in game.characters:
                continue
            if game.side_of(enemy_id) == mover_side:
                continue
            enemy = game.characters[enemy_id]
            if enemy.is_defeated() or effects_for(enemy).blocks_actions:
                continue
            before = distance_ft(
                from_square, enemy_square, diagonal_rule=self._diagonal_rule
            )
            after = distance_ft(
                to_square, enemy_square, diagonal_rule=self._diagonal_rule
            )
            if before > OPPORTUNITY_ATTACK_REACH_FT or after <= OPPORTUNITY_ATTACK_REACH_FT:
                continue
            combat.pending_reactions.append(
                OpportunityAttackTrigger(
                    mover_id=mover_id,
                    enemy_id=enemy_id,
                    from_square=from_square,
                    to_square=to_square,
                )
            )
            collector.record(
                OpportunityAttackTriggered(
                    mover_id=mover_id,
                    enemy_id=enemy_id,
                    from_square=from_square,
                    to_square=to_square,
                )
            )


def _occupant(combat: Combat, square: Square) -> CharacterId | None:
    """The character standing on ``square``, if any."""
    for character_id, own in combat.positions.items():
        if own == square:
            return character_id
    return None
