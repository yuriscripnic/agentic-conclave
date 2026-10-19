"""Armor value objects (row 28; SRD 5.2 ch. 5)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from domain.common.errors import ValidationError


class ArmorCategory(StrEnum):
    LIGHT = "light"
    MEDIUM = "medium"
    HEAVY = "heavy"
    SHIELD = "shield"


@dataclass(frozen=True)
class ArmorData:
    """A ruleset armor row; shield rows carry their +2 bonus in base_ac."""

    armor_id: str
    name: str
    category: ArmorCategory
    base_ac: int
    dex_cap: int | None  # None = unlimited Dexterity bonus
    weight_lbs: float

    def __post_init__(self) -> None:
        if not self.armor_id.strip():
            raise ValidationError("armor_id must be a non-empty string")
        if not self.name.strip():
            raise ValidationError("armor name must be a non-empty string")
        if self.base_ac < 1:
            raise ValidationError("armor base_ac must be at least 1")
        if self.dex_cap is not None and self.dex_cap < 0:
            raise ValidationError("armor dex_cap must be >= 0 or None")
        if self.weight_lbs < 0:
            raise ValidationError("armor weight must be non-negative")
        if self.category is ArmorCategory.SHIELD and self.base_ac != 2:
            raise ValidationError("a shield must have base_ac == 2 (SRD: +2)")
