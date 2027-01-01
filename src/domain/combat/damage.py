"""Shared hp-damage application with the R5 drop/death paths (R9 spec §5).

Extracted from ``AttackResolver._resolve_single_attack`` (R3) so every damage
source — weapon attacks and spells alike — walks one drop path: massive
damage kills outright, damage to an already-0-hp target is an automatic
death-save failure, and a fresh drop stages dying + unconscious.
"""

from __future__ import annotations

from domain.character.character import Character
from domain.combat.concentration import (
    break_concentration,
    concentration_damage_save,
)
from domain.combat.death import confirm_death
from domain.combat.state import Combat, DeathSaveTracker
from domain.events.collector import EventCollector
from domain.events.events import (
    DamageApplied,
    DeathSaveFailed,
    DroppedUnconscious,
    SpellEffectApplied,
)
from domain.rules.conditions import ActiveCondition, ConditionType, effects_for
from domain.rules.damage import resisted_amount
from domain.rules.dice import DiceRoller
from domain.rules.effects import (
    WARDING_BOND_RANGE_FT,
    effect_within_range,
    effects_of_kind,
    modifiers_for,
    remove_effect_entry,
    remove_effects_of_caster_kind,
)
from domain.world.game import Game


def apply_damage_and_drop(
    game: Game,
    combat: Combat,
    collector: EventCollector,
    target: Character,
    damage: int,
    dice: DiceRoller,
    is_critical: bool = False,
    *,
    damage_type: str | None = None,
    transfer_bond: bool = True,
) -> None:
    """Apply ``damage``, record ``DamageApplied``, then run the R5 drop path.

    A concentrating target then makes the R9 concentration save against
    ``max(10, damage // 2)`` (``dice`` carries the caller's seeded roller —
    every damage source here is a resolver that owns one); a failed save
    breaks concentration with reason ``"damage"``. A target the damage
    leaves unconscious or dead breaks with reason ``"incapacitated"``
    instead — unless the save already broke it, in which case the later
    break is a no-op (one event per break).
    """
    effects = effects_for(target)
    active = modifiers_for(combat, target.id)
    applied = resisted_amount(
        damage,
        damage_type,
        resistances=effects.damage_resistances | active.damage_resistances,
        immunities=effects.damage_immunities | active.damage_immunities,
    )
    hp_before = target.hit_points.current
    temp_before = target.hit_points.temporary
    # Death ward (design §5): the first time damage would drop the target to
    # 0 hp, it instead drops to 1 hp and the spell ends. Temporary hp absorbs
    # damage first, so only damage beyond temp + current would drop the
    # target; the effective damage is clamped to what the target can lose
    # before the ward fires, and a ward on an already-0-hp target does not
    # trigger (it did not drop).
    death_ward = None
    if (
        applied > 0
        and hp_before > 0
        and applied >= temp_before + hp_before
    ):
        death_ward = next(
            iter(effects_of_kind(combat, target.id, "death_ward")), None
        )
    if death_ward is not None:
        applied = temp_before + hp_before - 1
        target.apply_damage(applied)
    else:
        target.apply_damage(applied)
    temp_after = target.hit_points.temporary
    collector.record(
        DamageApplied(
            character_id=target.id,
            amount=applied,
            hp_before=hp_before,
            hp_after=target.hit_points.current,
            damage_type=damage_type or "",
            temp_hp_before=temp_before,
            temp_hp_after=temp_after,
        )
    )
    if death_ward is not None:
        remove_effect_entry(combat, target.id, death_ward)
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=death_ward.spell_id,
                kind="death_ward_triggered",
            )
        )
    # Warding bond (design §5): a bond whose target is beyond 60 ft ends at
    # damage time; while in range the caster takes the same amount of
    # damage (untyped) that the target just took.
    if transfer_bond:
        _warding_bond_transfer(
            game, combat, collector, target, applied, dice
        )
    if applied <= 0:
        # Zero damage (immunity) never forces a concentration save or a
        # drop/death path.
        return
    if target.concentrating_on is not None:
        concentration_damage_save(game, target, collector, dice, applied, combat)
    # R5 drop path (Task 3): every hit that leaves the target at 0 hp is a
    # drop. Task 4's branches come first: massive damage (the damage that
    # REMAINS after the target is down — SRD 5.2: "damage reduces you to 0
    # hit points... the remaining damage equals or exceeds your Hit Point
    # maximum") kills outright, and damage to an already-0-hp target is
    # automatic death-save failures (two on a critical).
    remaining = applied - (temp_before - temp_after) - hp_before
    if remaining >= target.hit_points.maximum:
        confirm_death(game, combat, collector, target.id)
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
                confirm_death(game, combat, collector, target.id)
    # A caster the damage left unconscious (dropped or stabilized) is
    # incapacitated: concentration ends (R9). A caster whose failed
    # concentration save already broke holds nothing, so this is a no-op.
    if (
        target.concentrating_on is not None
        and target.has_condition(ConditionType.UNCONSCIOUS)
    ):
        break_concentration(target, collector, "incapacitated", combat, game)
    if target.hit_points.current == 0:
        # Warding bond ends if the caster drops to 0 HP (design §5): every
        # bond cast by this creature is removed from its targets.
        remove_effects_of_caster_kind(combat, target.id, "warding_bond")


def _warding_bond_transfer(
    game: Game,
    combat: Combat,
    collector: EventCollector,
    target: Character,
    applied: int,
    dice: DiceRoller,
) -> None:
    """Resolve active warding bonds on ``target`` at damage time."""
    for effect in effects_of_kind(combat, target.id, "warding_bond"):
        if not effect_within_range(combat, effect):
            # Separation is checked at damage time (design §5): the spell
            # ends rather than transferring across more than 60 feet.
            remove_effect_entry(combat, target.id, effect)
            continue
        caster = game.characters.get(effect.caster_id)
        if (
            caster is None
            or caster.is_dead()
            or caster.id == target.id
            or applied <= 0
        ):
            continue
        apply_damage_and_drop(
            game,
            combat,
            collector,
            caster,
            applied,
            dice,
            damage_type=None,
            transfer_bond=False,
        )
