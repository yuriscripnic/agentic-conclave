"""Effective AC — the single AC source for attacks (R7 spec §2).

Unarmored characters use their base armor_class; armored characters use
the armor item's armor_class plus the dexterity modifier, clamped by the
armor's dex cap (``dex_cap=None`` meaning unlimited dexterity).
"""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.character.character import Character


def effective_ac(character: Character, *, buff_bonus: int = 0) -> int:
    armor = character.equipped_armor
    shield = character.equipped_shield
    if armor is None:
        authored = character.armor_class
    else:
        dex_mod = character.ability_scores.modifier(AbilityType.DEXTERITY)
        if armor.dex_cap is None:
            authored = armor.armor_class + dex_mod
        else:
            authored = armor.armor_class + min(dex_mod, armor.dex_cap)
    if shield is not None:
        authored += shield.armor_class
    return authored + buff_bonus
