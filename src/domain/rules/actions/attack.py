"""AttackResolver — the engine's attack logic, moved verbatim (R3 spec §2)."""

from __future__ import annotations

from domain.character.character import Character
from domain.combat.state import Combat, DeathSaveTracker
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    AttackRequested,
    AttackResolved,
    CharacterDefeated,
    ConditionRemoved,
    DamageApplied,
    DeathSaveFailed,
    DroppedUnconscious,
)
from domain.rules.actions.base import (
    ActionType,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.conditions import (
    EFFECTS,
    ActiveCondition,
    ConditionType,
    combine_modes,
    effects_for,
)
from domain.rules.conditions_sight import fear_source_in_sight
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
        dying = target is not None and target.id in combat.dying
        stable = (
            target is not None
            and target.has_condition(ConditionType.UNCONSCIOUS)
        )
        if (
            target is None
            or target.id == actor.id
            or target.is_dead()
            or (target.is_defeated() and not dying and not stable)
        ):
            # A dropped (dying) combatant and a stabilized one (0 hp, still
            # unconscious, tracker gone) are unconscious, not gone: both can
            # still be attacked (R5). A 0-hp target without the unconscious
            # condition was defeated off the drop path and is out of the
            # fight, and so is a corpse (the death path empties its tracker).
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

    def _attacker_mode(self, game, combat, actor) -> RollMode:
        """The attacker's conditions' effect on their own attack rolls."""
        mode = RollMode.NORMAL
        for condition in actor.conditions:
            row = EFFECTS[condition.type]
            candidate = row.your_attack_rolls
            if (
                condition.type is ConditionType.FRIGHTENED
                and not fear_source_in_sight(
                    game, combat, actor.id, condition.source_id
                )
            ):
                candidate = RollMode.NORMAL
            mode = combine_modes(mode, candidate)
        return mode

    def _target_mode(self, combat, attacker_id, target) -> RollMode:
        """The target's conditions' effect on attacks against them.

        Adjacent (<= 5 ft) attacks against a prone/stunned/paralyzed target
        use the adjacency ADVANTAGE instead of the prone row's 5+ ft
        DISADVANTAGE; other conditions combine per the stacking rule.
        """
        adjacent = False
        board = combat.board
        if (
            board is not None
            and attacker_id in combat.positions
            and target.id in combat.positions
        ):
            adjacent = (
                distance_ft(
                    combat.positions[attacker_id],
                    combat.positions[target.id],
                    diagonal_rule=self._diagonal_rule,
                )
                <= 5
            )
        mode = RollMode.NORMAL
        for condition in target.conditions:
            row = EFFECTS[condition.type]
            if adjacent and row.attacks_within_5ft_advantage:
                mode = combine_modes(mode, RollMode.ADVANTAGE)
            else:
                mode = combine_modes(mode, row.attacks_against_you)
        return mode

    def _attack_mode(self, game, combat, proposal) -> RollMode:
        """Dodge/hidden selection, then attacker, then target conditions."""
        mode = (
            RollMode.DISADVANTAGE
            if proposal.target_id in combat.dodging
            else RollMode.NORMAL
        )
        actor = game.characters[proposal.actor_id]
        target = game.characters[proposal.target_id]
        mode = combine_modes(mode, self._attacker_mode(game, combat, actor))
        mode = combine_modes(mode, self._target_mode(combat, actor.id, target))
        return mode

    def _auto_crit(self, combat, actor, target, weapon) -> bool:
        """Paralyzed-style auto-crit: adjacent (<= 5 ft) melee weapon attack."""
        board = combat.board
        if board is None:
            return False
        if actor.id not in combat.positions or target.id not in combat.positions:
            return False
        distance = distance_ft(
            combat.positions[actor.id],
            combat.positions[target.id],
            diagonal_rule=self._diagonal_rule,
        )
        return (
            effects_for(target).attacks_within_5ft_auto_crit
            and distance <= 5
            and weapon.range_ft <= 5
        )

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
        mode = self._attack_mode(game, combat, proposal)
        if self._auto_crit(combat, actor, target, weapon):
            # No d20 is consumed: the auto-crit is deterministic (R4 spec).
            natural, total, hit, is_critical = 0, 0, True, True
        else:
            roll = self._checks.attack_roll(attack_bonus, target_ac, mode=mode)
            natural = roll.roll
            total = roll.total
            hit = roll.hit
            is_critical = roll.is_critical
        collector.record(
            AttackResolved(
                attacker_id=actor.id,
                target_id=target.id,
                roll=natural,
                attack_bonus=attack_bonus,
                total=total,
                target_ac=target_ac,
                hit=hit,
                critical=is_critical,
            )
        )
        combat.economy.use(ActionType.ATTACK)
        if not hit:
            return result

        die_count = (
            weapon.damage_die_count * 2 if is_critical else weapon.damage_die_count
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
        # R5 drop path (Task 3): every hit that leaves the target at 0 hp is a
        # drop. Task 4's branches come first: massive damage kills outright,
        # and damage to an already-0-hp target is automatic death-save
        # failures (two on a critical).
        if damage >= target.hit_points.maximum:
            self._confirm_death(target, combat, collector)
        elif target.hit_points.current == 0:
            if target.id in combat.dying:
                tracker = combat.dying[target.id]
                automatic = True
            elif target.has_condition(ConditionType.UNCONSCIOUS):
                # A stabilized creature damaged at 0 hp re-enters dying (R5):
                # a fresh tracker, then the automatic failure below.
                tracker = DeathSaveTracker()
                combat.dying[target.id] = tracker
                automatic = True
            else:
                target.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))
                tracker = DeathSaveTracker()
                combat.dying[target.id] = tracker
                automatic = False
                # The drop event records the condition's presence; no separate
                # ConditionApplied, and no CharacterDefeated for a mere drop.
                collector.record(DroppedUnconscious(character_id=target.id))
            if automatic:
                tracker.failures += 2 if is_critical else 1
                collector.record(
                    DeathSaveFailed(character_id=target.id, automatic=True)
                )
                if tracker.failures >= 3:
                    self._confirm_death(target, combat, collector)
        return result

    def _confirm_death(
        self,
        target: Character,
        combat: Combat,
        collector: EventCollector,
    ) -> None:
        """Instant or accumulated death: mark dead, strip unconscious, record.

        The unconscious condition is removed with reason "defeated" (the R4
        removal reason set), and the dead character leaves ``combat.dying``:
        a corpse is out of the fight, so later attacks on it are rejected as
        ``invalid_target`` instead of re-recording death-save failures.
        """
        target.mark_dead()
        combat.dying.pop(target.id, None)
        if target.has_condition(ConditionType.UNCONSCIOUS):
            target.remove_condition(ConditionType.UNCONSCIOUS)
            collector.record(
                ConditionRemoved(
                    character_id=target.id,
                    condition_type=ConditionType.UNCONSCIOUS.value,
                    reason="defeated",
                )
            )
        collector.record(CharacterDefeated(character_id=target.id))
