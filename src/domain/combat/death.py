"""Shared death confirmation (R5): one path for every death site."""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.character.character import Character
from domain.combat.concentration import break_concentration
from domain.combat.state import Combat
from domain.common.ids import CharacterId
from domain.events.collector import EventCollector
from domain.events.events import (
    CharacterDefeated,
    ConditionRemoved,
    LevelGained,
    XpAwarded,
)
from domain.rules.conditions import ConditionType
from domain.rules.progression import CLASS_HIT_DIE, average_hit_die, level_from_xp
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

    The death also pays XP (R8): each LIVING member of the opposing side
    gains the dead character's ``xp_value`` split evenly, the remainder
    units going to earlier roster order. Threshold crossings auto-level
    classed recipients; monsters (no class) accumulate XP but never level.
    """
    character = game.characters[character_id]
    character.mark_dead()
    # A dead caster cannot concentrate (R9); the break records nothing when
    # they hold no spell.
    break_concentration(character, collector, "incapacitated", combat, game)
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
    _award_xp(game, collector, character)


def _award_xp(
    game: Game, collector: EventCollector, defeated: Character
) -> None:
    """Split the defeated character's xp_value across the opposing side.

    Recipients are the opposing side's roster ids in order (Review Focus 1),
    skipping anyone already dead — a corpse earns nothing. ``amount`` 0
    records no event (CLAUDE.md §12: events record what happened).
    """
    recipients = [
        game.characters[recipient_id]
        for recipient_id in game.opponents_of(defeated.id)
        if not game.characters[recipient_id].is_marked_dead()
    ]
    if not recipients:
        return
    share = defeated.xp_value // len(recipients)
    remainder = defeated.xp_value % len(recipients)
    for index, recipient in enumerate(recipients):
        amount = share + (1 if index < remainder else 0)
        if amount <= 0:
            continue
        recipient.gain_xp(amount)
        collector.record(
            XpAwarded(
                character_id=recipient.id,
                amount=amount,
                source_id=defeated.id,
            )
        )
        _auto_level(recipient, collector)


def _auto_level(character: Character, collector: EventCollector) -> None:
    """Level up once per crossed threshold, at the class's average hit die.

    Monsters have no class, so they never auto-level (no hit die to roll);
    their xp still accumulates for future rules that consume it.
    """
    if character.character_class is None:
        return
    target = level_from_xp(character.xp)
    hit_die = CLASS_HIT_DIE[character.character_class.value]
    hp_per_level = max(
        1,
        average_hit_die(hit_die)
        + character.ability_scores.modifier(AbilityType.CONSTITUTION),
    )
    while character.level < target:
        character.apply_level_up(hp_per_level)
        collector.record(
            LevelGained(
                character_id=character.id,
                level=character.level,
                hp_gained=hp_per_level,
            )
        )
