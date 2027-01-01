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

from domain.character.character import Character
from domain.combat.state import (
    Combat,
    OpportunityAttackTrigger,
    ReadiedActionTrigger,
)
from domain.common.ids import CharacterId
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    Moved,
    OpportunityAttackTriggered,
    ReadiedActionTriggered,
)
from domain.rules.actions.base import (
    READY_RESPONSES,
    READY_TRIGGERS,
    ActionType,
    MoveProposal,
    ReadyTrigger,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.conditions import effects_for
from domain.rules.effects import effects_of_kind
from domain.rules.mobility import movement_modes
from domain.space.geometry import distance_ft, line_of_sight
from domain.space.square import Square
from domain.world.game import Game

#: SRD 5.2: unarmed/weaponless melee reach is 5 feet.
DEFAULT_REACH_FT = 5


def melee_reach_ft(character: Character) -> int:
    """Melee reach in feet: the equipped weapon's reach, else 5 ft."""
    weapon = character.equipped_weapon
    return weapon.reach_ft if weapon is not None else DEFAULT_REACH_FT


#: SRD 5.2 Jump: while the effect is active the target may spend 10 ft of
#: movement, once per turn, to make one move of up to 30 ft.
JUMP_MOVEMENT_COST_FT = 10
JUMP_DISTANCE_FT = 30


def _jump_available(game: Game, combat: Combat, actor_id: CharacterId) -> bool:
    """True while a ``jump`` effect lets the actor jump this turn.

    The turn-scoped flag lives in ``Combat.jump_used`` and is cleared at the
    actor's turn start. A speed-zero creature has no movement to spend (the
    turn's budget is zero and the condition blocks the jump explicitly), and
    the jump still costs movement, so it never bypasses speed-zero effects.
    """
    if actor_id in combat.jump_used:
        return False
    if not effects_of_kind(combat, actor_id, "jump"):
        return False
    actor = game.characters.get(actor_id)
    return actor is None or not effects_for(actor).speed_zero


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
        actor = game.characters.get(proposal.actor_id)
        if not movement_modes(
            combat, proposal.actor_id, character=actor
        ):
            return ValidationResult.reject(
                "the mover has no movement mode", "action_unavailable"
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
        remaining = combat.economy.remaining_movement_ft()
        if feet > remaining and not self._can_jump(
            game, combat, proposal.actor_id, feet, remaining
        ):
            return ValidationResult.reject(
                f"moving {feet} ft needs more movement than the "
                f"{remaining} ft left this turn",
                "action_unavailable",
            )
        return result

    def _can_jump(
        self,
        game: Game,
        combat: Combat,
        actor_id: CharacterId,
        feet: int,
        remaining: int,
    ) -> bool:
        """Whether this move is a legal Jump-spell move (10 ft for up to 30)."""
        return (
            _jump_available(game, combat, actor_id)
            and feet <= JUMP_DISTANCE_FT
            and remaining >= JUMP_MOVEMENT_COST_FT
        )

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
        remaining = combat.economy.remaining_movement_ft()
        jump = feet > remaining and self._can_jump(
            game, combat, proposal.actor_id, feet, remaining
        )
        combat.economy.use_movement(JUMP_MOVEMENT_COST_FT if jump else feet)
        if jump:
            combat.jump_used.add(proposal.actor_id)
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
        self._trigger_readied_actions(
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
        if mover_id in combat.vanished:
            return
        mover_side = game.side_of(mover_id)
        for enemy_id, enemy_square in combat.positions.items():
            if enemy_id == mover_id or enemy_id not in game.characters:
                continue
            if enemy_id in combat.vanished:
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
            reach = melee_reach_ft(enemy)
            if not (before <= reach and after > reach):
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

    def _trigger_readied_actions(
        self,
        game: Game,
        combat: Combat,
        mover_id: CharacterId,
        from_square: Square,
        to_square: Square,
        collector: EventCollector,
    ) -> None:
        """Append one trigger per matching readied owner (design §4.2).

        Runs after the opportunity-attack scan, in ``combat.positions``
        order. A structured mark fires when the hostile mover crosses the
        owner's melee reach in the trigger's direction; the owner must be
        able to see the mover (not hidden, and on a board in line of sight)
        and have an unspent reaction. Disengage is irrelevant: it only
        stops opportunity attacks. Legacy free-text marks never fire.
        """
        if mover_id in combat.hidden:
            return
        mover_side = game.side_of(mover_id)
        board = combat.board
        for owner_id, owner_square in combat.positions.items():
            state = combat.readied.get(owner_id)
            if state is None:
                continue
            if (
                state.trigger not in READY_TRIGGERS
                or state.response not in READY_RESPONSES
            ):
                continue  # legacy free-text mark: stored, never fires
            if owner_id == mover_id or owner_id not in game.characters:
                continue
            if game.side_of(owner_id) == mover_side:
                continue
            owner = game.characters[owner_id]
            if owner.is_defeated() or effects_for(owner).blocks_actions:
                continue
            if not combat.can_take_reaction(owner_id):
                continue
            if board is not None and not line_of_sight(
                board, owner_square, to_square
            ):
                continue
            reach = melee_reach_ft(owner)
            before = distance_ft(
                from_square, owner_square, diagonal_rule=self._diagonal_rule
            )
            after = distance_ft(
                to_square, owner_square, diagonal_rule=self._diagonal_rule
            )
            if state.trigger == ReadyTrigger.HOSTILE_ENTERS_REACH.value:
                matches = before > reach and after <= reach
            elif state.trigger == ReadyTrigger.HOSTILE_LEAVES_REACH.value:
                matches = before <= reach and after > reach
            else:  # pragma: no cover - READY_TRIGGERS is closed
                matches = False
            if not matches:
                continue
            combat.pending_reactions.append(
                ReadiedActionTrigger(
                    actor_id=owner_id,
                    trigger=state.trigger,
                    target_id=mover_id,
                )
            )
            collector.record(
                ReadiedActionTriggered(
                    actor_id=owner_id,
                    trigger=state.trigger,
                    target_id=mover_id,
                )
            )


def _occupant(combat: Combat, square: Square) -> CharacterId | None:
    """The character standing on ``square``, if any."""
    for character_id, own in combat.positions.items():
        if own == square:
            return character_id
    return None
