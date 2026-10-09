"""Tests for XP thresholds and progression helpers (R8 spec §2)."""

from pathlib import Path

import pytest

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.common.errors import ValidationError
from domain.common.ids import CharacterId
from domain.rules.progression import (
    ASI_LEVELS,
    CLASS_HIT_DIE,
    XP_THRESHOLDS,
    average_hit_die,
    level_from_xp,
    proficiency_bonus,
)

_RULES_DIR = (
    Path(__file__).resolve().parents[2] / "data" / "rules" / "dnd5e-srd-5.2"
)

# SRD 5.2 XP needed to reach levels 2..20 (level 1 = 0 XP).
_SRD_THRESHOLDS = [
    0,
    300,
    900,
    2700,
    6500,
    14000,
    23000,
    34000,
    48000,
    64000,
    85000,
    100000,
    120000,
    140000,
    165000,
    195000,
    225000,
    265000,
    305000,
    355000,
]


class TestXpThresholds:
    def test_twenty_values_verbatim(self) -> None:
        assert XP_THRESHOLDS == tuple(_SRD_THRESHOLDS)

    def test_thresholds_are_nondecreasing(self) -> None:
        assert list(XP_THRESHOLDS) == sorted(XP_THRESHOLDS)


class TestLevelFromXp:
    @pytest.mark.parametrize(
        ("xp", "expected"),
        [
            (0, 1),
            (299, 1),
            (300, 2),
            (900, 3),
            (355000, 20),
            (400000, 20),
        ],
    )
    def test_boundaries(self, xp: int, expected: int) -> None:
        assert level_from_xp(xp) == expected

    def test_every_boundary_from_table(self) -> None:
        # The threshold for level i+1 is the first XP that yields level i+1.
        assert level_from_xp(XP_THRESHOLDS[1]) == 2
        assert level_from_xp(XP_THRESHOLDS[1] - 1) == 1
        assert level_from_xp(XP_THRESHOLDS[-1]) == 20


class TestAverageHitDie:
    @pytest.mark.parametrize(
        ("size", "expected"),
        [(10, 6), (8, 5), (6, 4), (12, 7)],
    )
    def test_values(self, size: int, expected: int) -> None:
        assert average_hit_die(size) == expected


class TestAsiLevels:
    def test_content(self) -> None:
        assert ASI_LEVELS == frozenset({4, 8, 12, 16, 19})


class TestClassHitDieConformance:
    def test_matches_classes_toml(self) -> None:
        from infrastructure.rules.loader import load_ruleset

        ruleset = load_ruleset(_RULES_DIR)
        for class_id, hit_die in CLASS_HIT_DIE.items():
            assert hit_die == ruleset.character_class(class_id).hit_die_size

    def test_covers_the_four_playable_classes(self) -> None:
        assert set(CLASS_HIT_DIE) == {"fighter", "rogue", "wizard", "cleric"}


# SRD 5.2 proficiency bonus at levels 1..20: +2 four times per +1 step.
_PROFICIENCY_SEQUENCE = (
    2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 6, 6, 6, 6,
)


class TestLevelTwentyMarch:
    """A fighter marches 1→20 through the domain methods only (R8 spec §8).

    Deterministic: average hit die + con modifier per level, no dice.
    """

    def _fighter(self) -> Character:
        return Character(
            id=CharacterId.generate(),
            name="Arin",
            character_type=CharacterType.PLAYER_CHARACTER,
            character_class=CharacterClass.FIGHTER,
            level=1,
            ability_scores=AbilityScores(
                strength=16,
                dexterity=13,
                constitution=15,
                intelligence=10,
                wisdom=12,
                charisma=9,
            ),
            armor_class=16,
            speed_ft=30,
            hit_points=HitPoints(current=12, maximum=12),  # d10 + con mod
            hit_dice_total=1,  # creation seeds one hit die per level
        )

    def test_march_from_level_one_to_twenty(self) -> None:
        arin = self._fighter()
        con_mod = arin.ability_scores.modifier(AbilityType.CONSTITUTION)
        assert con_mod == 2
        hp_per_level = max(1, average_hit_die(CLASS_HIT_DIE["fighter"]) + con_mod)
        assert hp_per_level == 8

        asi_levels_passed = 0
        for target in range(2, 21):
            threshold = XP_THRESHOLDS[target - 1]
            arin.gain_xp(threshold - arin.xp)
            assert level_from_xp(arin.xp) == target
            arin.apply_level_up(hp_per_level)

            assert arin.level == target
            # 12 starting hp (d10 + con) plus one gain per level beyond 1st.
            expected_hp = 12 + hp_per_level * (target - 1)
            assert arin.hit_points.maximum == expected_hp
            assert arin.hit_points.current == expected_hp
            assert proficiency_bonus(arin.level) == _PROFICIENCY_SEQUENCE[
                target - 1
            ]
            assert arin.hit_dice_total == target
            if arin.level in ASI_LEVELS:
                asi_levels_passed += 1
            assert arin.pending_asi == 2 * asi_levels_passed

        assert arin.level == 20
        assert arin.xp == XP_THRESHOLDS[-1] == 355000
        assert arin.hit_points.maximum == 12 + 8 * 19 == 164
        assert arin.pending_asi == 10  # five ASI levels, 2 points each

    def test_apply_asi_pins_consumption_at_the_cap(self) -> None:
        arin = self._fighter()
        for target in range(2, 5):  # march to level 4, the first ASI level
            arin.gain_xp(XP_THRESHOLDS[target - 1] - arin.xp)
            arin.apply_level_up(8)
        assert arin.level == 4
        assert arin.pending_asi == 2

        arin.apply_asi({"strength": 2})
        assert arin.pending_asi == 0
        assert arin.ability_scores.score(AbilityType.STRENGTH) == 18
        with pytest.raises(ValidationError):
            arin.apply_asi({"strength": 1})
