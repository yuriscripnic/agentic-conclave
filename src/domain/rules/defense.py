"""Effective AC — the single AC source for attacks (R7 spec §2).

Unarmored characters use their base armor_class; armored characters use
the armor item's armor_class plus the dexterity modifier, clamped by the
armor's dex cap (``dex_cap=None`` meaning unlimited dexterity).
"""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.character.character import Character
from domain.rules.effects import EffectModifiers


def effective_ac(
    character: Character, *, modifiers: EffectModifiers | None = None
) -> int:
    """Effective AC including active-effect modifiers.

    ``modifiers.ac_base`` (mage armor) overrides the unarmored authored AC
    with ``ac_base + DEX modifier``; equipped armor still wins over
    ``ac_base``. ``modifiers.ac_bonus`` is always added, and the shield slot
    bonus stays additive.
    """
    active = modifiers or EffectModifiers()
    armor = character.equipped_armor
    shield = character.equipped_shield
    if armor is None:
        if active.ac_base:
            dex_mod = character.ability_scores.modifier(AbilityType.DEXTERITY)
            authored = active.ac_base + dex_mod
        else:
            authored = character.armor_class
    else:
        dex_mod = character.ability_scores.modifier(AbilityType.DEXTERITY)
        if armor.dex_cap is None:
            authored = armor.armor_class + dex_mod
        else:
            authored = armor.armor_class + min(dex_mod, armor.dex_cap)
    if shield is not None:
        authored += shield.armor_class
    return authored + active.ac_bonus
