# tests/domain/test_skills.py
import pytest

from domain.character.abilities import AbilityType
from domain.rules.progression import proficiency_bonus
from domain.rules.skills import SKILL_ABILITY, SKILL_TAGS, SkillType, passive_score


def test_all_eighteen_skills_map_to_srd_abilities() -> None:
    assert SKILL_ABILITY[SkillType.ATHLETICS] is AbilityType.STRENGTH
    assert SKILL_ABILITY[SkillType.ACROBATICS] is AbilityType.DEXTERITY
    assert SKILL_ABILITY[SkillType.ARCANA] is AbilityType.INTELLIGENCE
    assert SKILL_ABILITY[SkillType.PERCEPTION] is AbilityType.WISDOM
    assert SKILL_ABILITY[SkillType.DECEPTION] is AbilityType.CHARISMA
    assert len(SKILL_ABILITY) == 18


def test_remaining_skill_mappings() -> None:
    assert SKILL_ABILITY[SkillType.ANIMAL_HANDLING] is AbilityType.WISDOM
    assert SKILL_ABILITY[SkillType.HISTORY] is AbilityType.INTELLIGENCE
    assert SKILL_ABILITY[SkillType.INSIGHT] is AbilityType.WISDOM
    assert SKILL_ABILITY[SkillType.INTIMIDATION] is AbilityType.CHARISMA
    assert SKILL_ABILITY[SkillType.INVESTIGATION] is AbilityType.INTELLIGENCE
    assert SKILL_ABILITY[SkillType.MEDICINE] is AbilityType.WISDOM
    assert SKILL_ABILITY[SkillType.NATURE] is AbilityType.INTELLIGENCE
    assert SKILL_ABILITY[SkillType.PERFORMANCE] is AbilityType.CHARISMA
    assert SKILL_ABILITY[SkillType.PERSUASION] is AbilityType.CHARISMA
    assert SKILL_ABILITY[SkillType.RELIGION] is AbilityType.INTELLIGENCE
    assert SKILL_ABILITY[SkillType.SLIGHT_OF_HAND] is AbilityType.DEXTERITY
    assert SKILL_ABILITY[SkillType.STEALTH] is AbilityType.DEXTERITY
    assert SKILL_ABILITY[SkillType.SURVIVAL] is AbilityType.WISDOM


def test_sight_and_hearing_tags() -> None:
    assert SKILL_TAGS[SkillType.PERCEPTION] == frozenset({"sight", "hearing"})
    assert SKILL_TAGS[SkillType.STEALTH] == frozenset({"sight"})
    assert SKILL_TAGS[SkillType.ATHLETICS] == frozenset()


def test_remaining_sight_tags() -> None:
    for skill in (
        SkillType.INVESTIGATION,
        SkillType.STEALTH,
        SkillType.SURVIVAL,
    ):
        assert SKILL_TAGS[skill] == frozenset({"sight"})


def test_remaining_hearing_tags() -> None:
    for skill in (
        SkillType.ANIMAL_HANDLING,
        SkillType.PERFORMANCE,
        SkillType.DECEPTION,
        SkillType.INTIMIDATION,
        SkillType.PERSUASION,
    ):
        assert SKILL_TAGS[skill] == frozenset({"hearing"})


def test_remaining_tags_empty() -> None:
    for skill in (
        SkillType.ATHLETICS,
        SkillType.ACROBATICS,
        SkillType.ARCANA,
        SkillType.HISTORY,
        SkillType.INSIGHT,
        SkillType.MEDICINE,
        SkillType.NATURE,
        SkillType.RELIGION,
        SkillType.SLIGHT_OF_HAND,
    ):
        assert SKILL_TAGS[skill] == frozenset()


class _Char:
    """Minimal stand-in satisfying the passive_score protocol."""

    level = 1

    def __init__(self, profs: frozenset[SkillType]) -> None:
        from domain.character.abilities import AbilityScores

        self.ability_scores = AbilityScores(
            strength=10, dexterity=10, constitution=10,
            intelligence=10, wisdom=14, charisma=10,
        )
        self.skill_proficiencies = profs


def test_passive_score_formula() -> None:
    plain = _Char(frozenset())
    assert passive_score(plain, SkillType.PERCEPTION) == 12  # 10 + 2 wis
    skilled = _Char(frozenset({SkillType.PERCEPTION}))
    assert passive_score(skilled, SkillType.PERCEPTION) == 14  # +2 prof
