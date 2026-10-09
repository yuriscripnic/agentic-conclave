"""Character progression rules (Implementation Plan §4.3)."""

from __future__ import annotations

from domain.common.errors import ValidationError

MIN_LEVEL = 1
MAX_LEVEL = 20

# XP needed to reach each level 1..20 (SRD 5.2, Advancement table);
# XP_THRESHOLDS[i] is the XP required to reach level i + 1.
XP_THRESHOLDS: tuple[int, ...] = (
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
)

# Levels at which a character gains an Ability Score Improvement (SRD 5.2;
# a class may trade it for a feat — that choice is a later task's concern).
ASI_LEVELS = frozenset({4, 8, 12, 16, 19})

# Hit-die size per class, keyed by the string class ids used in
# data/rules/dnd5e-srd-5.2/classes.toml (the data source). String keys keep
# this module cycle-free: character.py imports this module, so it cannot be
# imported back here. tests/domain/test_progression.py asserts conformance
# with classes.toml via the R2 loader.
CLASS_HIT_DIE: dict[str, int] = {
    "fighter": 10,
    "rogue": 8,
    "wizard": 6,
    "cleric": 8,
}


def level_from_xp(xp: int) -> int:
    """Largest level whose XP threshold is <= xp (minimum 1)."""
    level = MIN_LEVEL
    for index, threshold in enumerate(XP_THRESHOLDS):
        if xp >= threshold:
            level = index + 1
    return min(level, MAX_LEVEL)


def proficiency_bonus(level: int) -> int:
    """D&D 5e proficiency bonus: 2 + floor((level - 1) / 4)."""
    if not MIN_LEVEL <= level <= MAX_LEVEL:
        raise ValidationError(
            f"level must be between {MIN_LEVEL} and {MAX_LEVEL}, got {level}"
        )
    return 2 + (level - 1) // 4


def average_hit_die(size: int) -> int:
    """Average roll of a d<size> hit die: size // 2 + 1 (SRD rounding)."""
    return size // 2 + 1
