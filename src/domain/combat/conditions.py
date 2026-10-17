"""Condition application shared by the engine API and the spell resolver.

R4's ``CombatEngine.apply_condition`` and R9 9b's ``save_condition`` spell
effect apply conditions through the same rule (active combat, living target,
``ConditionApplied`` event), so the body lives here once: the engine method
delegates to it and the spell resolver calls it directly — the resolver
cannot reach the engine object that registered it.
"""

from __future__ import annotations

from domain.combat.concentration import break_concentration
from domain.combat.state import Combat, CombatStatus
from domain.common.ids import CharacterId
from domain.events.collector import EventCollector
from domain.events.events import ConditionApplied
from domain.rules.actions.base import ValidationResult
from domain.rules.conditions import EFFECTS, ActiveCondition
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
    if not target.has_condition(condition.type):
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
            )
        )
        # An action-blocking condition (incapacitated, paralyzed, stunned,
        # unconscious) incapacitates the target: a concentrating caster
        # loses concentration (R9). Holding nothing records nothing.
        if EFFECTS[condition.type].blocks_actions:
            break_concentration(target, collector, "incapacitated")
    return ValidationResult.ok()
