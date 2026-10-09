"""Shared heal-and-wake mechanics (R5 spec §3, reused by R7 use_item).

Any healing path that raises a character's hp above 0 leaves ``dying`` and
removes ``unconscious`` with reason ``"removed"``. Both the combat engine's
``apply_healing`` and the use_item consumable branch call this one helper so
the wake-up semantics cannot drift.
"""

from __future__ import annotations

from domain.character.character import Character
from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import ConditionRemoved, HealingApplied
from domain.rules.conditions import ConditionType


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
    if hp_before == 0 and hp_after > 0:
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
    return hp_before, hp_after
