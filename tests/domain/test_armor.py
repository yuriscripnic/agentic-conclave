"""ArmorData domain model tests (row 28, Task 1)."""

import pytest

from domain.common.errors import ValidationError
from domain.rules.armor import ArmorCategory, ArmorData


def test_armor_data_holds_values() -> None:
    armor = ArmorData(
        armor_id="chain_shirt",
        name="Chain Shirt",
        category=ArmorCategory.MEDIUM,
        base_ac=13,
        dex_cap=2,
        weight_lbs=20.0,
    )
    assert armor.armor_id == "chain_shirt"
    assert armor.category is ArmorCategory.MEDIUM
    assert armor.base_ac == 13
    assert armor.dex_cap == 2


def test_armor_data_rejects_empty_id_and_name() -> None:
    with pytest.raises(ValidationError):
        ArmorData(
            armor_id="  ", name="X", category=ArmorCategory.LIGHT,
            base_ac=11, dex_cap=None, weight_lbs=8.0,
        )
    with pytest.raises(ValidationError):
        ArmorData(
            armor_id="leather", name="", category=ArmorCategory.LIGHT,
            base_ac=11, dex_cap=None, weight_lbs=10.0,
        )


def test_armor_data_validates_category_and_caps() -> None:
    with pytest.raises(ValidationError):
        ArmorData(
            armor_id="leather", name="Leather", category=ArmorCategory.LIGHT,
            base_ac=0, dex_cap=None, weight_lbs=10.0,
        )
    with pytest.raises(ValidationError):
        ArmorData(
            armor_id="hide", name="Hide", category=ArmorCategory.MEDIUM,
            base_ac=12, dex_cap=-1, weight_lbs=12.0,
        )
    with pytest.raises(ValidationError):
        ArmorData(
            armor_id="shield", name="Shield", category=ArmorCategory.SHIELD,
            base_ac=3, dex_cap=None, weight_lbs=6.0,
        )
    with pytest.raises(ValidationError):
        ArmorData(
            armor_id="leather", name="Leather", category=ArmorCategory.LIGHT,
            base_ac=11, dex_cap=None, weight_lbs=-1.0,
        )


def test_shield_fixed_at_two_and_unlimited_dex_allowed() -> None:
    shield = ArmorData(
        armor_id="shield", name="Shield", category=ArmorCategory.SHIELD,
        base_ac=2, dex_cap=None, weight_lbs=6.0,
    )
    assert shield.base_ac == 2
    assert ArmorCategory("light") is ArmorCategory.LIGHT
