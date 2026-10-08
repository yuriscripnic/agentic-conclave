"""AttackResolver — the engine's attack logic, moved verbatim (R3 spec §2)."""

from __future__ import annotations

from domain.events.events import (
    ActionRejected,
    AttackRequested,
    AttackResolved,
    CharacterDefeated,
    DamageApplied,
)
from domain.rules.actions.base import (
    ActionType,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.dice import DiceRoller, RollMode
from domain.rules.progression import proficiency_bonus
from domain.space.board import CoverLevel
from domain.space.geometry import cover_between, distance_ft, line_of_sight


class AttackResolver:
    action_type = ActionType.ATTACK

    def __init__(self, dice: DiceRoller, diagonal_rule: str = "5_10_5") -> None:
        self._dice = dice
        self._diagonal_rule = diagonal_rule
        self._checks = CheckResolver(dice)

    def validate(self, game, combat, proposal) -> ValidationResult:
        early = validate_turn(game, combat, proposal)
        if not early.valid:
            return early
        actor = game.characters.get(proposal.actor_id)
        if actor.equipped_weapon is None:
            return ValidationResult.reject("no weapon is equipped", "invalid_action")
        weapon = actor.equipped_weapon
        if proposal.weapon_id is not None and (
            proposal.weapon_id != actor.equipped_weapon.weapon_id
        ):
            return ValidationResult.reject(
                "requested weapon is not available", "invalid_action"
            )
        target = game.characters.get(proposal.target_id)
        if target is None or target.id == actor.id or target.is_defeated():
            return ValidationResult.reject("invalid target", "invalid_target")
        if game.side_of(target.id) == game.side_of(actor.id):
            return ValidationResult.reject(
                "cannot attack a member of your own side", "invalid_target"
            )
        if proposal.target_id in combat.hidden:
            return ValidationResult.reject("target is hidden", "invalid_target")
        board = combat.board
        if board is None:
            return ValidationResult.ok()
        if target.id not in combat.positions:
            return ValidationResult.reject(
                "target is not part of this encounter", "invalid_target"
            )
        actor_square = combat.positions[actor.id]
        target_square = combat.positions[target.id]
        if (
            distance_ft(actor_square, target_square, diagonal_rule=self._diagonal_rule)
            > weapon.range_ft
        ):
            return ValidationResult.reject("target is out of range", "out_of_range")
        if not line_of_sight(board, actor_square, target_square):
            return ValidationResult.reject(
                "no line of sight to target", "no_line_of_sight"
            )
        if cover_between(board, actor_square, target_square) is CoverLevel.TOTAL:
            return ValidationResult.reject("target has total cover", "total_cover")
        return ValidationResult.ok()

    def resolve(self, game, combat, proposal, collector) -> ValidationResult:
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

        actor = game.characters[proposal.actor_id]
        target = game.characters[proposal.target_id]
        weapon = actor.equipped_weapon
        if weapon is None:  # pragma: no cover - validate guarantees a weapon
            return ValidationResult.reject("no weapon is equipped", "invalid_action")

        collector.record(
            AttackRequested(
                attacker_id=actor.id, target_id=target.id, weapon_id=weapon.weapon_id
            )
        )
        attack_bonus = (
            actor.ability_scores.modifier(weapon.ability) + proficiency_bonus(actor.level)
        )
        target_ac = target.armor_class
        if combat.board is not None:
            cover = cover_between(
                combat.board,
                combat.positions[actor.id],
                combat.positions[target.id],
            )
            if cover is CoverLevel.HALF:
                target_ac += 2
            elif cover is CoverLevel.THREE_QUARTERS:
                target_ac += 5
        mode = (
            RollMode.DISADVANTAGE
            if proposal.target_id in combat.dodging
            else RollMode.NORMAL
        )
        roll = self._checks.attack_roll(attack_bonus, target_ac, mode=mode)
        collector.record(
            AttackResolved(
                attacker_id=actor.id,
                target_id=target.id,
                roll=roll.roll,
                attack_bonus=attack_bonus,
                total=roll.total,
                target_ac=roll.target_ac,
                hit=roll.hit,
                critical=roll.is_critical,
            )
        )
        combat.economy.use(ActionType.ATTACK)
        if not roll.hit:
            return result

        die_count = (
            weapon.damage_die_count * 2 if roll.is_critical else weapon.damage_die_count
        )
        damage = max(
            0,
            self._dice.roll(
                die_count,
                weapon.damage_die_size,
                modifier=actor.ability_scores.modifier(weapon.ability),
            ).total,
        )
        hp_before = target.hit_points.current
        target.apply_damage(damage)
        collector.record(
            DamageApplied(
                character_id=target.id,
                amount=damage,
                hp_before=hp_before,
                hp_after=target.hit_points.current,
            )
        )
        if target.is_defeated():
            collector.record(CharacterDefeated(character_id=target.id))
        return result
