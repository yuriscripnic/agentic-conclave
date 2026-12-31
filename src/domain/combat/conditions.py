"""Condition application shared by the engine API and the spell resolver.

R4's ``CombatEngine.apply_condition`` and R9 9b's ``save_condition`` spell
effect apply conditions through the same rule (active combat, living target,
``ConditionApplied`` event), so the body lives here once: the engine method
delegates to it and the spell resolver calls it directly — the resolver
cannot reach the engine object that registered it.
"""

from __future__ import annotations

from domain.combat.concentration import break_concentration
from domain.combat.death import confirm_death
from domain.combat.state import Combat, CombatStatus
from domain.common.ids import CharacterId
from domain.events.collector import EventCollector
from domain.events.events import ConditionApplied
from domain.rules.actions.base import ValidationResult
from domain.rules.conditions import (
    EFFECTS,
    EXHAUSTION_EFFECTS,
    ActiveCondition,
    ConditionType,
    effects_for,
)
from domain.rules.effects import modifiers_for, protected_from_creature_type
from domain.world.game import Game


def apply_condition(
    game: Game,
    combat: Combat,
    collector: EventCollector,
    target_id: CharacterId,
    condition: ActiveCondition,
) -> ValidationResult:
    """Attach a condition to a living combatant in active combat (R4 spec §5).

    Re-applying an existing condition type is a no-op that still succeeds:
    the character keeps the first condition (R4's duplicate rule).
    """
    if combat.status is not CombatStatus.ACTIVE:
        return ValidationResult.reject("combat is not active", "combat_not_active")
    target = game.characters.get(target_id)
    if target is None or target.is_defeated():
        return ValidationResult.reject("invalid target", "invalid_target")
    # Condition immunity (petrified's poisoned immunity, spec §4): the
    # immune creature simply ignores the application — success, no stored
    # row, no ConditionApplied event.
    if condition.type in effects_for(target).condition_immunities:
        return ValidationResult.ok()
    # Active-effect condition immunities (mind_blank's charmed,
    # freedom_of_movement's paralyzed/restrained) and protection_from_evil's
    # creature-type-gated charm/frighten immunity.
    if condition.type in modifiers_for(combat, target_id).condition_immunities:
        return ValidationResult.ok()
    if (
        condition.type in {ConditionType.CHARMED, ConditionType.FRIGHTENED}
        and condition.source_id is not None
    ):
        source = game.characters.get(condition.source_id)
        if source is not None and protected_from_creature_type(
            combat, target_id, source.creature_type
        ):
            return ValidationResult.ok()
    # Exhaustion carries its SRD 5.2 track level (1-6); anything else is not
    # a well-formed exhaustion application.
    if condition.type is ConditionType.EXHAUSTED:
        level = condition.exhaustion_level
        if level is None or not 1 <= level <= 6:
            return ValidationResult.reject(
                "exhaustion requires a level in 1..6", "invalid_action"
            )
        # Level 6 is death at the moment of application: the ONE shared
        # confirm_death path (R5) marks the character dead and pays XP, and
        # no EXHAUSTED condition is stored on the corpse.
        if level == 6:
            confirm_death(game, combat, collector, target_id)
            return ValidationResult.ok()
        blocks_actions = EXHAUSTION_EFFECTS[level].blocks_actions
    else:
        blocks_actions = EFFECTS[condition.type].blocks_actions
    existing = next(
        (c for c in target.conditions if c.type is condition.type), None
    )
    if existing is not None:
        # Exhaustion reapplication escalates (SRD 5.2 track): a strictly
        # higher level replaces the stored condition and is recorded;
        # equal or lower is the no-op duplicate rule.
        if condition.type is ConditionType.EXHAUSTED and (
            condition.exhaustion_level > existing.exhaustion_level
        ):
            target.remove_condition(condition.type)
            target.add_condition(condition)
            collector.record(
                ConditionApplied(
                    character_id=target_id,
                    condition_type=condition.type.value,
                    source_id=(
                        str(condition.source_id)
                        if condition.source_id is not None
                        else None
                    ),
                    exhaustion_level=condition.exhaustion_level,
                )
            )
            if blocks_actions:
                break_concentration(target, collector, "incapacitated", combat, game)
        return ValidationResult.ok()
    target.add_condition(condition)
    collector.record(
        ConditionApplied(
            character_id=target_id,
            condition_type=condition.type.value,
            source_id=(
                str(condition.source_id)
                if condition.source_id is not None
                else None
            ),
            exhaustion_level=(
                condition.exhaustion_level
                if condition.type is ConditionType.EXHAUSTED
                else None
            ),
        )
    )
    # An action-blocking condition (incapacitated, paralyzed, stunned,
    # unconscious) incapacitates the target: a concentrating caster
    # loses concentration (R9). Holding nothing records nothing.
    if blocks_actions:
        break_concentration(target, collector, "incapacitated", combat, game)
    return ValidationResult.ok()
