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
    ConditionRemoved,
    SavingThrowRequested,
    SavingThrowResolved,
)
from domain.rules.checks import CheckResolver
from domain.rules.conditions import ConditionType, find
from domain.rules.dice import DiceRoller, RollMode
from domain.rules.effects import (
    INVISIBILITY_KINDS,
    RESTRAINED_KINDS,
    modifiers_for,
    remove_effect,
    remove_effect_holding,
    remove_effects_of_caster,
    roll_effect_dice,
    save_roll_mode,
)
from domain.rules.spells import bless_d4_bonus
from domain.world.game import Game

if TYPE_CHECKING:
    from domain.combat.state import ActiveEffect, Combat

#: The closed reason set (R9 spec §6; effect-modifier-layer Task 2 adds
#: ``spell_ended`` for invisibility ending on the target's action).
BREAK_REASONS: frozenset[str] = frozenset(
    {"damage", "new_spell", "incapacitated", "spell_ended"}
)


def remove_effect_conditions(
    game: Game | None,
    collector: EventCollector | None,
    effects: list[ActiveEffect],
) -> None:
    """Strip conditions granted by removed effects.

    Invisibility kinds strip INVISIBLE. ``RESTRAINED_KINDS`` strip RESTRAINED
    only when its source is the effect's own caster, so another source's
    restraint survives the break.
    """
    if game is None or collector is None:
        return
    for effect in effects:
        if effect.kind in INVISIBILITY_KINDS:
            target = game.characters.get(effect.target_id)
            if target is None or not target.has_condition(ConditionType.INVISIBLE):
                continue
            target.remove_condition(ConditionType.INVISIBLE)
            collector.record(
                ConditionRemoved(
                    character_id=target.id,
                    condition_type=ConditionType.INVISIBLE.value,
                    reason="removed",
                )
            )
        elif effect.kind in RESTRAINED_KINDS:
            target = game.characters.get(effect.target_id)
            if target is None:
                continue
            condition = find(target, ConditionType.RESTRAINED)
            if condition is None or condition.source_id != effect.caster_id:
                continue
            target.remove_condition(ConditionType.RESTRAINED)
            collector.record(
                ConditionRemoved(
                    character_id=target.id,
                    condition_type=ConditionType.RESTRAINED.value,
                    reason="removed",
                )
            )


def end_invisibility_on_action(
    game: Game,
    combat: Combat,
    collector: EventCollector,
    target: Character,
) -> bool:
    """End the target's ``invisibility`` effect and its INVISIBLE condition.

    ``greater_invisibility`` is a different kind and does not end on the
    target attacking or casting (design §5).
    """
    current = combat.effects.get(target.id, ())
    effect = next(
        (item for item in current if item.kind == "invisibility"), None
    )
    if effect is None:
        return False
    caster = game.characters.get(effect.caster_id)
    if (
        effect.concentration
        and caster is not None
        and caster.concentrating_on == effect.spell_id
    ):
        break_concentration(caster, collector, "spell_ended", combat, game)
        return True
    removed = remove_effect(combat, target.id, "invisibility")
    if removed is not None:
        remove_effect_conditions(game, collector, [removed])
    return True


def _clear_effects_of(
    caster_id,
    spell_id,
    combat: Combat | None,
    collector: EventCollector | None = None,
    game: Game | None = None,
) -> None:
    """Drop effects the broken concentration held on every target."""
    if combat is None:
        return
    removed = remove_effects_of_caster(combat, caster_id, spell_id)
    remove_effect_conditions(game, collector, removed)


def _clear_staged_conditions_of(
    caster_id,
    collector: EventCollector,
    combat: Combat | None,
    game: Game | None,
) -> None:
    """Free uncommitted staged-save targets held by a broken concentration.

    A committed final condition (e.g. petrified) is no longer in
    ``staged_conditions`` — committing drops the tracker — so it survives
    every break path. An uncommitted tracker's initial condition (restrained)
    is removed with reason ``"removed"``.
    """
    if combat is None or game is None:
        return
    for target_id, tracker in list(combat.staged_conditions.items()):
        if tracker.caster_id != caster_id:
            continue
        del combat.staged_conditions[target_id]
        target = game.characters.get(target_id)
        if target is not None and target.has_condition(tracker.initial_condition):
            target.remove_condition(tracker.initial_condition)
            collector.record(
                ConditionRemoved(
                    character_id=target_id,
                    condition_type=tracker.initial_condition.value,
                    reason="removed",
                )
            )


def break_concentration(
    caster: Character,
    collector: EventCollector,
    reason: str,
    combat: Combat | None = None,
    game: Game | None = None,
) -> str | None:
    """End the caster's concentration, recording ``ConcentrationBroken``.

    Returns the dropped spell id, or None when the caster holds nothing.
    With ``combat`` supplied, effects that ride the dropped concentration
    are cleared from the combat's effect store. With ``game``
    too, uncommitted staged-save trackers of this caster are dropped and
    their initial condition removed (petrified-condition spec §5).
    """
    if reason not in BREAK_REASONS:
        raise ValidationError(
            f"concentration break reason must be one of {sorted(BREAK_REASONS)}, got {reason!r}"
        )
    spell_id = caster.concentrating_on
    if spell_id is None:
        return None
    caster.end_concentration()
    _clear_effects_of(caster.id, spell_id, combat, collector, game)
    collector.record(ConcentrationBroken(character_id=caster.id, spell_id=spell_id, reason=reason))
    _clear_staged_conditions_of(caster.id, collector, combat, game)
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
    mode = RollMode.NORMAL
    if combat is not None:
        modifiers = modifiers_for(combat, caster.id)
        mode = save_roll_mode(modifiers, AbilityType.CONSTITUTION)
        modifier += modifiers.save_bonus
        modifier -= roll_effect_dice(dice, modifiers.save_penalty_die)
        if modifiers.save_bonus_die[0]:
            modifier += roll_effect_dice(dice, modifiers.save_bonus_die)
            remove_effect_holding(combat, caster.id, "save_bonus_die")
    # Bless (R9 9b): a blessed saver adds a seeded 1d4 to the roll.
    modifier += bless_d4_bonus(game, caster.id, dice)
    collector.record(
        SavingThrowRequested(
            character_id=caster.id,
            ability=AbilityType.CONSTITUTION,
            dc=dc,
        )
    )
    check = CheckResolver(dice).saving_throw(modifier=modifier, dc=dc, mode=mode)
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
        break_concentration(caster, collector, "damage", combat, game)
