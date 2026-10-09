"""SRD 5.2 skill model and passive scores — R6 Task 1."""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol

from domain.character.abilities import AbilityType
from domain.rules.progression import proficiency_bonus


class SkillType(StrEnum):
    ACROBATICS = "acrobatics"
    ANIMAL_HANDLING = "animal_handling"
    ARCANA = "arcana"
    ATHLETICS = "athletics"
    DECEPTION = "deception"
    HISTORY = "history"
    INSIGHT = "insight"
    INTIMIDATION = "intimidation"
    INVESTIGATION = "investigation"
    MEDICINE = "medicine"
    NATURE = "nature"
    PERCEPTION = "perception"
    PERFORMANCE = "performance"
    PERSUASION = "persuasion"
    RELIGION = "religion"
    SLIGHT_OF_HAND = "slight_of_hand"
    STEALTH = "stealth"
    SURVIVAL = "survival"


SKILL_ABILITY: dict[SkillType, AbilityType] = {
    SkillType.ACROBATICS: AbilityType.DEXTERITY,
    SkillType.ANIMAL_HANDLING: AbilityType.WISDOM,
    SkillType.ARCANA: AbilityType.INTELLIGENCE,
    SkillType.ATHLETICS: AbilityType.STRENGTH,
    SkillType.DECEPTION: AbilityType.CHARISMA,
    SkillType.HISTORY: AbilityType.INTELLIGENCE,
    SkillType.INSIGHT: AbilityType.WISDOM,
    SkillType.INTIMIDATION: AbilityType.CHARISMA,
    SkillType.INVESTIGATION: AbilityType.INTELLIGENCE,
    SkillType.MEDICINE: AbilityType.WISDOM,
    SkillType.NATURE: AbilityType.INTELLIGENCE,
    SkillType.PERCEPTION: AbilityType.WISDOM,
    SkillType.PERFORMANCE: AbilityType.CHARISMA,
    SkillType.PERSUASION: AbilityType.CHARISMA,
    SkillType.RELIGION: AbilityType.INTELLIGENCE,
    SkillType.SLIGHT_OF_HAND: AbilityType.DEXTERITY,
    SkillType.STEALTH: AbilityType.DEXTERITY,
    SkillType.SURVIVAL: AbilityType.WISDOM,
}

SKILL_TAGS: dict[SkillType, frozenset[str]] = {
    SkillType.ACROBATICS: frozenset(),
    SkillType.ANIMAL_HANDLING: frozenset({"hearing"}),
    SkillType.ARCANA: frozenset(),
    SkillType.ATHLETICS: frozenset(),
    SkillType.DECEPTION: frozenset({"hearing"}),
    SkillType.HISTORY: frozenset(),
    SkillType.INSIGHT: frozenset(),
    SkillType.INTIMIDATION: frozenset({"hearing"}),
    SkillType.INVESTIGATION: frozenset({"sight"}),
    SkillType.MEDICINE: frozenset(),
    SkillType.NATURE: frozenset(),
    SkillType.PERCEPTION: frozenset({"sight", "hearing"}),
    SkillType.PERFORMANCE: frozenset({"hearing"}),
    SkillType.PERSUASION: frozenset({"hearing"}),
    SkillType.RELIGION: frozenset(),
    SkillType.SLIGHT_OF_HAND: frozenset(),
    SkillType.STEALTH: frozenset({"sight"}),
    SkillType.SURVIVAL: frozenset({"sight"}),
}


class SkillCapableCharacter(Protocol):
    """Anything with ability scores, a level, and skill proficiencies."""

    ability_scores: object  # has .modifier(AbilityType) -> int
    level: int
    skill_proficiencies: frozenset[SkillType]


def passive_score(character: SkillCapableCharacter, skill: SkillType) -> int:
    """Passive score: 10 + modifier + proficiency bonus if proficient."""
    total = 10 + character.ability_scores.modifier(SKILL_ABILITY[skill])
    if skill in character.skill_proficiencies:
        total += proficiency_bonus(character.level)
    return total
