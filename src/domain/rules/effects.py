"""Active effect modifier layer (effect-modifier-layer design §2-§3).

Domain-pure: the closed ``EffectModifiers`` row, the closed ``EFFECT_KINDS``
table, and the single combined lookup every consult site uses. Sites call
``modifiers_for`` / ``combine_modifiers`` / the movement helpers below; no
site reads ``Combat.effects`` directly.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain.character.abilities import AbilityType
from domain.common.errors import ValidationError
from domain.rules.conditions import ConditionType
from domain.rules.damage import DAMAGE_TYPES
from domain.rules.dice import DiceRoller, RollMode
from domain.space.geometry import distance_ft

if TYPE_CHECKING:
    from domain.combat.state import ActiveEffect, Combat
    from domain.common.ids import CharacterId


@dataclass(frozen=True)
class EffectModifiers:
    """One closed row of mechanical modifiers carried by an active effect."""

    ac_bonus: int = 0
    ac_base: int = 0
    attacks_against_disadvantage: bool = False
    attack_roll_advantage: bool = False
    attack_roll_disadvantage: bool = False
    attack_bonus: int = 0
    damage_bonus: int = 0
    damage_dice_bonus: tuple[int, int] = (0, 0)
    check_advantage: bool = False
    check_advantage_abilities: frozenset[AbilityType] = frozenset()
    check_disadvantage_abilities: frozenset[AbilityType] = frozenset()
    save_advantage: bool = False
    save_advantage_abilities: frozenset[AbilityType] = frozenset()
    save_disadvantage_abilities: frozenset[AbilityType] = frozenset()
    save_bonus: int = 0
    save_penalty_die: tuple[int, int] = (0, 0)
    attack_roll_penalty_die: tuple[int, int] = (0, 0)
    check_bonus_die: tuple[int, int] = (0, 0)
    save_bonus_die: tuple[int, int] = (0, 0)
    damage_resistances: frozenset[str] = frozenset()
    damage_immunities: frozenset[str] = frozenset()
    condition_immunities: frozenset[ConditionType] = frozenset()
    strength_attack_disadvantage: bool = False
    death_save_advantage: bool = False
    healing_maximized: bool = False
    save_advantage_vs_damage_types: frozenset[str] = frozenset()
    save_advantage_vs_conditions: frozenset[str] = frozenset()
    ignores_difficult_terrain: bool = False
    movement_modes: frozenset[str] = frozenset()
    speed_zero: bool = False


def _combine_dice(pairs: Iterable[tuple[int, int]]) -> tuple[int, int]:
    """Combine (count, size) tuples: sum counts, keep one shared die size."""
    rows = [(count, size) for count, size in pairs if count or size]
    if not rows:
        return (0, 0)
    total_count = sum(count for count, _ in rows)
    if total_count == 0:
        return (0, 0)
    sizes = {size for count, size in rows if count and size}
    if not sizes:
        return (0, 0)
    return (total_count, next(iter(sizes)) if len(sizes) == 1 else max(sizes))


def combine_modifiers(rows: Iterable[EffectModifiers]) -> EffectModifiers:
    """Sum ints/dice, OR booleans, and union frozensets across modifier rows."""
    items = list(rows)
    if not items:
        return EffectModifiers()

    def union(name: str) -> frozenset:
        combined: set = set()
        for item in items:
            combined.update(getattr(item, name))
        return frozenset(combined)

    def any_of(name: str) -> bool:
        return any(getattr(item, name) for item in items)

    return EffectModifiers(
        ac_bonus=sum(item.ac_bonus for item in items),
        ac_base=sum(item.ac_base for item in items),
        attacks_against_disadvantage=any_of("attacks_against_disadvantage"),
        attack_roll_advantage=any_of("attack_roll_advantage"),
        attack_roll_disadvantage=any_of("attack_roll_disadvantage"),
        attack_bonus=sum(item.attack_bonus for item in items),
        damage_bonus=sum(item.damage_bonus for item in items),
        damage_dice_bonus=_combine_dice(
            item.damage_dice_bonus for item in items
        ),
        check_advantage=any_of("check_advantage"),
        check_advantage_abilities=union("check_advantage_abilities"),
        check_disadvantage_abilities=union("check_disadvantage_abilities"),
        save_advantage=any_of("save_advantage"),
        save_advantage_abilities=union("save_advantage_abilities"),
        save_disadvantage_abilities=union("save_disadvantage_abilities"),
        save_bonus=sum(item.save_bonus for item in items),
        save_penalty_die=_combine_dice(item.save_penalty_die for item in items),
        attack_roll_penalty_die=_combine_dice(
            item.attack_roll_penalty_die for item in items
        ),
        check_bonus_die=_combine_dice(item.check_bonus_die for item in items),
        save_bonus_die=_combine_dice(item.save_bonus_die for item in items),
        damage_resistances=union("damage_resistances"),
        damage_immunities=union("damage_immunities"),
        condition_immunities=union("condition_immunities"),
        strength_attack_disadvantage=any_of("strength_attack_disadvantage"),
        death_save_advantage=any_of("death_save_advantage"),
        healing_maximized=any_of("healing_maximized"),
        save_advantage_vs_damage_types=union("save_advantage_vs_damage_types"),
        save_advantage_vs_conditions=union("save_advantage_vs_conditions"),
        ignores_difficult_terrain=any_of("ignores_difficult_terrain"),
        movement_modes=union("movement_modes"),
        speed_zero=any_of("speed_zero"),
    )


#: Closed effect-kind table (design §2). The loader validates ``buff_kind``
#: against these keys; ``speed`` carries its bonus in ``ActiveEffect.value``
#: and ``haste`` doubles speed at the movement consult.
EFFECT_KINDS: dict[str, EffectModifiers] = {
    "ac": EffectModifiers(ac_bonus=2),
    "speed": EffectModifiers(),
    "haste": EffectModifiers(ac_bonus=2),
    # Effect-modifier layer Task 2: defensive buff spells.
    "mage_armor": EffectModifiers(ac_base=13),
    "blur": EffectModifiers(attacks_against_disadvantage=True),
    "foresight": EffectModifiers(
        attack_roll_advantage=True,
        check_advantage=True,
        save_advantage=True,
        attacks_against_disadvantage=True,
    ),
    "mind_blank": EffectModifiers(
        damage_immunities=frozenset({"psychic"}),
        condition_immunities=frozenset({ConditionType.CHARMED}),
    ),
    "protection_from_poison": EffectModifiers(
        save_advantage_vs_conditions=frozenset({"poisoned"}),
        save_advantage_vs_damage_types=frozenset({"poison"}),
        damage_resistances=frozenset({"poison"}),
    ),
    "protection_from_energy": EffectModifiers(),
    "stoneskin": EffectModifiers(
        damage_resistances=frozenset({"bludgeoning", "piercing", "slashing"})
    ),
    "enhance_ability": EffectModifiers(),
    "freedom_of_movement": EffectModifiers(
        condition_immunities=frozenset(
            {ConditionType.PARALYZED, ConditionType.RESTRAINED}
        ),
        ignores_difficult_terrain=True,
    ),
    "invisibility": EffectModifiers(),
    "greater_invisibility": EffectModifiers(),
    "protection_from_evil": EffectModifiers(),
    # Effect-modifier layer Task 3: roll-modifier spells.
    "guidance": EffectModifiers(check_bonus_die=(1, 4)),
    "resistance": EffectModifiers(save_bonus_die=(1, 4)),
    "bane": EffectModifiers(
        save_penalty_die=(1, 4),
        attack_roll_penalty_die=(1, 4),
    ),
    "ray_of_enfeeblement": EffectModifiers(strength_attack_disadvantage=True),
    "enlarge_reduce": EffectModifiers(),  # choice-selected via CHOICE_KINDS
    "magic_weapon": EffectModifiers(attack_bonus=1, damage_bonus=1),
    "warding_bond": EffectModifiers(
        ac_bonus=1,
        save_bonus=1,
        damage_resistances=DAMAGE_TYPES,
    ),
    "beacon_of_hope": EffectModifiers(
        save_advantage_abilities=frozenset({AbilityType.WISDOM}),
        death_save_advantage=True,
        healing_maximized=True,
    ),
    # Effect-modifier layer Task 4: reactive buff spells (their riders are
    # consulted at the attack/damage sites).
    "fire_shield": EffectModifiers(),
    "death_ward": EffectModifiers(),
    "mirror_image": EffectModifiers(),
    "sanctuary": EffectModifiers(),
    # Effect-modifier layer Task 5: granted actions and movement. Their
    # riders are read from the effect kind at the movement/action sites.
    "jump": EffectModifiers(),
    "dragons_breath": EffectModifiers(),
    # Reaction-economy: shield's +5 AC until the start of the caster's next
    # turn.
    "shield": EffectModifiers(ac_bonus=5),
    # Mobility and teleport (row 36): movement modes and speed zero.
    "fly": EffectModifiers(movement_modes=frozenset({"fly"})),
    "spider_climb": EffectModifiers(movement_modes=frozenset({"climb"})),
    "levitate": EffectModifiers(
        movement_modes=frozenset({"levitate"}), speed_zero=True
    ),
    "blink": EffectModifiers(),
    "reverse_gravity": EffectModifiers(speed_zero=True),
    "telekinesis": EffectModifiers(),
}

#: fire_shield choice (the resisted type) -> the other type the retaliation
#: deals (design §5).
FIRE_SHIELD_RETALIATION_TYPE: dict[str, str] = {
    "cold": "fire",
    "fire": "cold",
}

#: Effect kinds whose modifier row is selected by the cast's closed choice
#: (design §4). Each maps the closed choice token to its modifier row.
CHOICE_KINDS: dict[str, dict[str, EffectModifiers]] = {
    "protection_from_energy": {
        damage_type: EffectModifiers(damage_resistances=frozenset({damage_type}))
        for damage_type in ("acid", "cold", "fire", "lightning", "thunder")
    },
    "enhance_ability": {
        short: EffectModifiers(
            check_advantage_abilities=frozenset({ability})
        )
        for short, ability in (
            ("str", AbilityType.STRENGTH),
            ("dex", AbilityType.DEXTERITY),
            ("con", AbilityType.CONSTITUTION),
            ("int", AbilityType.INTELLIGENCE),
            ("wis", AbilityType.WISDOM),
            ("cha", AbilityType.CHARISMA),
        )
    },
    "enlarge_reduce": {
        "enlarge": EffectModifiers(
            check_advantage_abilities=frozenset({AbilityType.STRENGTH}),
            save_advantage_abilities=frozenset({AbilityType.STRENGTH}),
            damage_dice_bonus=(1, 4),
        ),
        "reduce": EffectModifiers(
            check_disadvantage_abilities=frozenset({AbilityType.STRENGTH}),
            save_disadvantage_abilities=frozenset({AbilityType.STRENGTH}),
            damage_dice_bonus=(-1, 4),
        ),
    },
    "fire_shield": {
        damage_type: EffectModifiers(
            damage_resistances=frozenset({damage_type})
        )
        for damage_type in ("cold", "fire")
    },
}

#: Proximity effects (design §5): kind -> range in feet from the caster.
#: ``modifiers_for`` filters them at consult time using ``combat.positions``
#: when a board is present; ``warding_bond`` is also checked at damage time.
WARDING_BOND_RANGE_FT = 60
BEACON_OF_HOPE_RANGE_FT = 30
AURA_KINDS: dict[str, int] = {
    "beacon_of_hope": BEACON_OF_HOPE_RANGE_FT,
}
RANGE_CHECKED_KINDS: dict[str, int] = {
    "warding_bond": WARDING_BOND_RANGE_FT,
    **AURA_KINDS,
}

#: Effect kinds that grant the INVISIBLE condition (stripped with the effect).
INVISIBILITY_KINDS: frozenset[str] = frozenset(
    {"invisibility", "greater_invisibility"}
)

#: Effect kinds that grant the RESTRAINED condition (stripped with the effect
#: only when the condition's source is the effect's caster).
RESTRAINED_KINDS: frozenset[str] = frozenset({"telekinesis"})

#: SRD 5.2 protection_from_evil protected creature types.
PROTECTION_FROM_EVIL_TYPES: frozenset[str] = frozenset(
    {"aberration", "celestial", "elemental", "fey", "fiend", "undead"}
)


def effect_modifiers_for(kind: str, choice: str = "") -> EffectModifiers:
    """Modifier row for ``kind``, selecting the choice variant when applicable."""
    if kind in CHOICE_KINDS:
        try:
            return CHOICE_KINDS[kind][choice]
        except KeyError as error:
            allowed = sorted(CHOICE_KINDS[kind])
            raise ValidationError(
                f"effect kind {kind!r} requires a choice in {allowed}, "
                f"got {choice!r}"
            ) from error
    return EFFECT_KINDS.get(kind, EffectModifiers())


def protection_from_evil_active(combat: Combat, target_id: CharacterId) -> bool:
    """True while ``target_id`` carries an active protection_from_evil effect."""
    return any(
        effect.kind == "protection_from_evil"
        for effect in active_effects(combat, target_id)
    )


def protected_from_creature_type(
    combat: Combat, target_id: CharacterId, creature_type: str
) -> bool:
    """True when protection_from_evil wards ``target_id`` against ``creature_type``."""
    return (
        creature_type in PROTECTION_FROM_EVIL_TYPES
        and protection_from_evil_active(combat, target_id)
    )


def active_effects(combat: Combat, character_id: CharacterId) -> list[ActiveEffect]:
    """All active effects on ``character_id``, in application order."""
    return list(combat.effects.get(character_id, ()))


def effect_within_range(combat: Combat, effect: ActiveEffect) -> bool:
    """True when a proximity effect's target is within its range of the caster.

    Without a board (no positions) range cannot be measured, so the effect
    stays active — the same deterministic fallback the geometry checks use.
    """
    limit = RANGE_CHECKED_KINDS.get(effect.kind)
    if limit is None:
        return True
    if combat.board is None:
        return True
    caster_square = combat.positions.get(effect.caster_id)
    target_square = combat.positions.get(effect.target_id)
    if caster_square is None or target_square is None:
        return True
    return distance_ft(caster_square, target_square) <= limit


def modifiers_for(combat: Combat, character_id: CharacterId) -> EffectModifiers:
    """Combined modifiers of every active effect on ``character_id``."""
    return combine_modifiers(
        effect.modifiers
        for effect in combat.effects.get(character_id, ())
        if effect_within_range(combat, effect)
    )


def effects_of_kind(
    combat: Combat, character_id: CharacterId, kind: str
) -> list[ActiveEffect]:
    """Every active effect of ``kind`` on ``character_id``."""
    return [
        effect
        for effect in combat.effects.get(character_id, ())
        if effect.kind == kind
    ]


def remove_effect_entry(
    combat: Combat, character_id: CharacterId, effect: ActiveEffect
) -> bool:
    """Remove one exact stored effect object from ``character_id``."""
    current = combat.effects.get(character_id)
    if not current:
        return False
    for index, existing in enumerate(current):
        if existing is effect:
            current.pop(index)
            if not current:
                del combat.effects[character_id]
            return True
    return False


def remove_effects_of_caster_kind(
    combat: Combat, caster_id: CharacterId, kind: str
) -> list[ActiveEffect]:
    """Drop every effect of ``kind`` cast by ``caster_id`` on any target."""
    removed: list[ActiveEffect] = []
    for target_id in list(combat.effects):
        current = combat.effects[target_id]
        kept = []
        for effect in current:
            if effect.caster_id == caster_id and effect.kind == kind:
                removed.append(effect)
            else:
                kept.append(effect)
        if kept:
            combat.effects[target_id] = kept
        else:
            del combat.effects[target_id]
    return removed


def add_effect(combat: Combat, effect: ActiveEffect) -> None:
    """Store ``effect``; a same-spell effect on the target replaces in place.

    SRD: magical effects of the same spell do not stack (the same
    ``(target_id, spell_id)`` replaces); effects of different spells coexist.
    """
    current = combat.effects.get(effect.target_id)
    if current is None:
        combat.effects[effect.target_id] = [effect]
        return
    for index, existing in enumerate(current):
        if existing.spell_id == effect.spell_id:
            current[index] = effect
            return
    current.append(effect)


def remove_effect(
    combat: Combat, character_id: CharacterId, kind: str
) -> ActiveEffect | None:
    """Remove the first active effect of ``kind`` on ``character_id``."""
    current = combat.effects.get(character_id)
    if not current:
        return None
    for index, effect in enumerate(current):
        if effect.kind == kind:
            removed = current.pop(index)
            if not current:
                del combat.effects[character_id]
            return removed
    return None


def remove_effect_holding(
    combat: Combat, character_id: CharacterId, field_name: str
) -> ActiveEffect | None:
    """Remove the first effect whose modifier field on ``field_name`` is set.

    Used by one-shot consumable modifiers (guidance/resistance bonus dice):
    the granting effect is removed when its die is consumed.
    """
    current = combat.effects.get(character_id)
    if not current:
        return None
    for index, effect in enumerate(current):
        value = getattr(effect.modifiers, field_name)
        has_value = value[0] != 0 if isinstance(value, tuple) else bool(value)
        if has_value:
            removed = current.pop(index)
            if not current:
                del combat.effects[character_id]
            return removed
    return None


def remove_effects_of_caster(
    combat: Combat, caster_id: CharacterId, spell_id: str
) -> list[ActiveEffect]:
    """Drop every effect ``caster_id`` cast via ``spell_id`` on any target."""
    removed: list[ActiveEffect] = []
    for target_id in list(combat.effects):
        current = combat.effects[target_id]
        kept = []
        for effect in current:
            if effect.caster_id == caster_id and effect.spell_id == spell_id:
                removed.append(effect)
            else:
                kept.append(effect)
        if kept:
            combat.effects[target_id] = kept
        else:
            del combat.effects[target_id]
    return removed


def speed_bonus(combat: Combat, character_id: CharacterId) -> int:
    """Flat speed bonus in feet from active ``speed`` effects."""
    return sum(
        effect.value
        for effect in active_effects(combat, character_id)
        if effect.kind == "speed"
    )


def speed_doubled(combat: Combat, character_id: CharacterId) -> bool:
    """True while ``character_id`` carries an active ``haste`` effect."""
    return any(
        effect.kind == "haste"
        for effect in active_effects(combat, character_id)
    )


def tick_duration_effects(
    combat: Combat, character_id: CharacterId
) -> list[ActiveEffect]:
    """Tick non-concentration effects at the target's turn end.

    Each non-concentration effect with a duration loses one round; effects
    reaching zero are removed and returned.
    """
    current = combat.effects.get(character_id)
    if not current:
        return []
    expired: list[ActiveEffect] = []
    kept: list[ActiveEffect] = []
    for effect in current:
        if effect.until_turn_start:
            # Turn-start effects are owned by expire_turn_start_effects;
            # they never tick down at end of turn.
            kept.append(effect)
            continue
        if not effect.concentration and effect.rounds_remaining is not None:
            effect.rounds_remaining -= 1
            if effect.rounds_remaining <= 0:
                expired.append(effect)
                continue
        kept.append(effect)
    if kept:
        combat.effects[character_id] = kept
    else:
        del combat.effects[character_id]
    return expired


def expire_turn_start_effects(
    combat: Combat, character_id: CharacterId
) -> list[ActiveEffect]:
    """Remove effects on ``character_id`` that last until its turn starts.

    Called at the start of the owner's turn (reaction-economy §3.1): shield's
    +5 AC expires exactly at the start of the caster's next turn.
    """
    current = combat.effects.get(character_id)
    if not current:
        return []
    expired: list[ActiveEffect] = []
    kept: list[ActiveEffect] = []
    for effect in current:
        if effect.until_turn_start:
            expired.append(effect)
        else:
            kept.append(effect)
    if kept:
        combat.effects[character_id] = kept
    else:
        del combat.effects[character_id]
    return expired


def _mode(advantage: bool, disadvantage: bool) -> RollMode:
    if advantage and not disadvantage:
        return RollMode.ADVANTAGE
    if disadvantage and not advantage:
        return RollMode.DISADVANTAGE
    return RollMode.NORMAL


def attack_roll_mode(modifiers: EffectModifiers) -> RollMode:
    """The attacker-side roll mode from effect modifiers."""
    return _mode(
        modifiers.attack_roll_advantage, modifiers.attack_roll_disadvantage
    )


def target_attack_roll_mode(modifiers: EffectModifiers) -> RollMode:
    """The target-side roll mode against attacks from effect modifiers."""
    return (
        RollMode.DISADVANTAGE
        if modifiers.attacks_against_disadvantage
        else RollMode.NORMAL
    )


def check_roll_mode(modifiers: EffectModifiers, ability: AbilityType) -> RollMode:
    """The ability-check roll mode from effect modifiers for one ability."""
    advantage = (
        modifiers.check_advantage
        or ability in modifiers.check_advantage_abilities
    )
    disadvantage = ability in modifiers.check_disadvantage_abilities
    return _mode(advantage, disadvantage)


def save_roll_mode(
    modifiers: EffectModifiers,
    ability: AbilityType,
    *,
    damage_type: str = "",
    condition: str = "",
) -> RollMode:
    """The saving-throw roll mode from effect modifiers for one save."""
    advantage = (
        modifiers.save_advantage
        or ability in modifiers.save_advantage_abilities
        or (
            bool(damage_type)
            and damage_type in modifiers.save_advantage_vs_damage_types
        )
        or (
            bool(condition)
            and condition in modifiers.save_advantage_vs_conditions
        )
    )
    disadvantage = ability in modifiers.save_disadvantage_abilities
    return _mode(advantage, disadvantage)


def roll_effect_dice(dice: DiceRoller, bonus: tuple[int, int]) -> int:
    """Roll a ``(count, size)`` effect-dice tuple; a negative count subtracts."""
    count, size = bonus
    if count == 0 or size == 0:
        return 0
    total = dice.roll(abs(count), size).total
    return total if count > 0 else -total
