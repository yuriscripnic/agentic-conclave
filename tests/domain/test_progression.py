"""Tests for XP thresholds and progression helpers (R8 spec §2)."""

from pathlib import Path

import pytest

from domain.rules.progression import (
    ASI_LEVELS,
    CLASS_HIT_DIE,
    XP_THRESHOLDS,
    average_hit_die,
    level_from_xp,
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
