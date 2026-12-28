"""Concentration tracking and its break paths (R9 9b, spec §5-§6).

One module so every break site shares the rule: a concentrating caster hit
by damage repeats a Constitution save against ``max(10, damage // 2)``
(failure breaks, ``reason="damage"``); incapacitation or death breaks
outright (``reason="incapacitated"``); casting a second concentration spell
breaks the held one (``reason="new_spell"`` — the resolver calls this just
before ``Character.start_concentration``). Every break site calls
unconditionally; only the first break records an event, because a caster
holding nothing has nothing to break.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from domain.character.abilities import AbilityType
from domain.character.character import Character
from domain.common.errors import ValidationError
from domain.events.collector import EventCollector
from domain.events.events import (
    ConcentrationBroken,
    SavingThrowRequested,
    SavingThrowResolved,
)
from domain.rules.checks import CheckResolver
from domain.rules.dice import DiceRoller
from domain.rules.spells import bless_d4_bonus
from domain.world.game import Game

if TYPE_CHECKING:
    from domain.combat.state import Combat

#: The closed reason set (R9 spec §6).
BREAK_REASONS: frozenset[str] = frozenset({"damage", "new_spell", "incapacitated"})


def _clear_buffs_of(caster_id, spell_id, combat: Combat | None) -> None:
    """Drop numeric buffs held by the broken concentration (Task 2)."""
    if combat is None:
        return
    for target_id, buff in list(combat.buffs.items()):
        if buff.caster_id == caster_id and buff.spell_id == spell_id:
            del combat.buffs[target_id]


def break_concentration(
    caster: Character,
    collector: EventCollector,
    reason: str,
    combat: Combat | None = None,
) -> str | None:
    """End the caster's concentration, recording ``ConcentrationBroken``.

    Returns the dropped spell id, or None when the caster holds nothing.
    With ``combat`` supplied, numeric buffs that ride the dropped
    concentration are cleared from the combat's buff store.
    """
    if reason not in BREAK_REASONS:
        raise ValidationError(
            f"concentration break reason must be one of {sorted(BREAK_REASONS)}, got {reason!r}"
        )
    spell_id = caster.concentrating_on
    if spell_id is None:
        return None
    caster.end_concentration()
    _clear_buffs_of(caster.id, spell_id, combat)
    collector.record(ConcentrationBroken(character_id=caster.id, spell_id=spell_id, reason=reason))
    return spell_id


def concentration_damage_save(
    game: Game,
    caster: Character,
    collector: EventCollector,
    dice: DiceRoller,
    damage: int,
    combat: Combat | None = None,
) -> None:
    """A concentrating caster's Constitution save after taking damage (SRD).

    DC is ``max(10, damage // 2)``; a failed save breaks concentration with
    reason ``"damage"``. A caster holding nothing rolls nothing. A caster
    an active bless names (R9 9b) adds a seeded 1d4 to the save.
    """
    if caster.concentrating_on is None:
        return
    dc = max(10, damage // 2)
    modifier = caster.ability_scores.modifier(AbilityType.CONSTITUTION)
    # Bless (R9 9b): a blessed saver adds a seeded 1d4 to the roll.
    modifier += bless_d4_bonus(game, caster.id, dice)
    collector.record(
        SavingThrowRequested(
            character_id=caster.id,
            ability=AbilityType.CONSTITUTION,
            dc=dc,
        )
    )
    check = CheckResolver(dice).saving_throw(modifier=modifier, dc=dc)
    collector.record(
        SavingThrowResolved(
            character_id=caster.id,
            roll=check.roll,
            modifier=check.modifier,
            total=check.total,
            dc=dc,
            success=check.success,
        )
    )
    if not check.success:
        break_concentration(caster, collector, "damage", combat)
