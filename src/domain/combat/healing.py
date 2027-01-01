"""Shared heal-and-wake mechanics (R5 spec §3, reused by R7 use_item).

Any healing path that raises a character's hp above 0 leaves ``dying`` and
removes ``unconscious`` with reason ``"removed"``. The combat engine's
``apply_healing``, the use_item consumable branch, and the vitality
``hp_bonus`` spells all call these helpers so the wake-up semantics cannot
drift.
"""

from __future__ import annotations

from domain.character.character import Character
from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import ConditionRemoved, HealingApplied
from domain.rules.conditions import ConditionType


def wake_on_stand_up(
    target: Character,
    combat: Combat | None,
    collector: EventCollector,
    hp_before: int,
) -> None:
    """Apply the R5 stand-up rule when hp rose from 0 to above 0.

    Clears any ``dying`` tracker (a dead character has none, but a stale one
    must never survive the stand-up) and removes ``unconscious`` with reason
    ``"removed"``. Shared by every path that raises hp, not only healing.
    """
    if hp_before == 0 and target.hit_points.current > 0:
        # Defensive: a dead character has no tracker, but a stale one must
        # never survive the stand-up (R5 re-drop test covers fresh ones).
        if combat is not None:
            combat.dying.pop(target.id, None)
        if target.has_condition(ConditionType.UNCONSCIOUS):
            target.remove_condition(ConditionType.UNCONSCIOUS)
            collector.record(
                ConditionRemoved(
                    character_id=target.id,
                    condition_type=ConditionType.UNCONSCIOUS.value,
                    reason="removed",
                )
            )


def heal_and_wake(
    target: Character,
    combat: Combat | None,
    collector: EventCollector,
    amount: int,
) -> tuple[int, int]:
    """Heal ``target`` by ``amount``; 0 hp -> above 0 stands them up (R5).

    ``combat`` is the active/ended combat whose dying tracker must be
    cleared on a stand-up; out-of-combat healing paths (short rest) pass
    ``None`` and only the condition is removed. Returns
    ``(hp_before, hp_after)`` for callers that need it.
    """
    hp_before = target.hit_points.current
    target.apply_healing(amount)
    hp_after = target.hit_points.current
    collector.record(
        HealingApplied(
            character_id=target.id,
            amount=amount,
            hp_before=hp_before,
            hp_after=hp_after,
        )
    )
    wake_on_stand_up(target, combat, collector, hp_before)
    return hp_before, hp_after
