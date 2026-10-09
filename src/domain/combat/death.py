"""Shared death confirmation (R5): one path for every death site."""

from __future__ import annotations

from domain.combat.state import Combat
from domain.common.ids import CharacterId
from domain.events.collector import EventCollector
from domain.events.events import CharacterDefeated, ConditionRemoved
from domain.rules.conditions import ConditionType
from domain.world.game import Game


def confirm_death(
    game: Game,
    combat: Combat,
    collector: EventCollector,
    character_id: CharacterId,
) -> None:
    """Instant or accumulated death: mark dead, strip unconscious, record.

    The unconscious condition is removed with reason "defeated" (the R4
    removal reason set), and the dead character leaves ``combat.dying``:
    a corpse is out of the fight, so later attacks on it are rejected as
    ``invalid_target`` instead of re-recording death-save failures.
    """
    character = game.characters[character_id]
    character.mark_dead()
    combat.dying.pop(character_id, None)
    if character.has_condition(ConditionType.UNCONSCIOUS):
        character.remove_condition(ConditionType.UNCONSCIOUS)
        collector.record(
            ConditionRemoved(
                character_id=character_id,
                condition_type=ConditionType.UNCONSCIOUS.value,
                reason="defeated",
            )
        )
    collector.record(CharacterDefeated(character_id=character_id))
