import pytest

from domain.character.abilities import AbilityScores
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.inventory import Inventory, Item, ItemCategory
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.common.errors import InsufficientResourceError, ValidationError
from domain.common.ids import CharacterId


def test_add_then_remove_item() -> None:
    inventory = Inventory()
    inventory.add_item("rope", "Hempen Rope", 1)
    inventory.add_item("rope", "Hempen Rope", 2)
    assert inventory.get_item("rope") is not None
    assert inventory.get_item("rope").quantity == 3

    inventory.remove_item("rope", 2)
    assert inventory.get_item("rope").quantity == 1


def test_remove_item_raises_when_missing_or_insufficient() -> None:
    inventory = Inventory()
    with pytest.raises(InsufficientResourceError):
        inventory.remove_item("rope", 1)

    inventory.add_item("rope", "Hempen Rope", 1)
    with pytest.raises(InsufficientResourceError):
        inventory.remove_item("rope", 2)


def test_add_item_rejects_invalid_quantity_or_name() -> None:
    inventory = Inventory()
    with pytest.raises(ValidationError):
        inventory.add_item("rope", "Hempen Rope", 0)
    with pytest.raises(ValidationError):
        inventory.add_item("rope", "  ", 1)


def test_gold_add_and_spend() -> None:
    inventory = Inventory(gold=10)
    inventory.add_gold(5)
    inventory.spend_gold(15)
    assert inventory.gold == 0


def test_spend_gold_raises_when_insufficient() -> None:
    inventory = Inventory(gold=1)
    with pytest.raises(InsufficientResourceError):
        inventory.spend_gold(2)


def test_negative_gold_rejected() -> None:
    with pytest.raises(ValidationError):
        Inventory(gold=-1)


def _longsword() -> Weapon:
    return Weapon(
        weapon_id="longsword", name="Longsword", damage_die_count=1, damage_die_size=8
    )


# --- Item categories and defaults (R7 spec §2) ---


def test_item_defaults_to_misc_category_with_unit_weight() -> None:
    item = Item(item_id="rope", name="Hempen Rope", quantity=1)
    assert item.category is ItemCategory.MISC
    assert item.weight_lbs == 1.0
    assert item.healing == 0
    assert item.armor_class == 0
    assert item.dex_cap is None
    assert item.weapon is None


def test_item_category_values() -> None:
    assert {c.value for c in ItemCategory} == {
        "weapon",
        "armor",
        "consumable",
        "misc",
    }


def test_consumable_with_healing_is_valid() -> None:
    item = Item(
        item_id="potion",
        name="Potion of Healing",
        quantity=2,
        category=ItemCategory.CONSUMABLE,
        weight_lbs=0.5,
        healing=7,
    )
    assert item.healing == 7
    assert item.weight_lbs == 0.5


def test_consumable_without_healing_rejected() -> None:
    with pytest.raises(ValidationError):
        Item(
            item_id="potion",
            name="Potion of Healing",
            quantity=1,
            category=ItemCategory.CONSUMABLE,
            healing=0,
        )


def test_armor_with_armor_class_and_dex_cap_is_valid() -> None:
    item = Item(
        item_id="chain-mail",
        name="Chain Mail",
        quantity=1,
        category=ItemCategory.ARMOR,
        weight_lbs=55.0,
        armor_class=16,
        dex_cap=2,
    )
    assert item.armor_class == 16
    assert item.dex_cap == 2


def test_armor_allows_none_dex_cap() -> None:
    item = Item(
        item_id="breastplate",
        name="Breastplate",
        quantity=1,
        category=ItemCategory.ARMOR,
        weight_lbs=20.0,
        armor_class=14,
        dex_cap=None,
    )
    assert item.dex_cap is None


def test_armor_without_armor_class_rejected() -> None:
    with pytest.raises(ValidationError):
        Item(
            item_id="chain-mail",
            name="Chain Mail",
            quantity=1,
            category=ItemCategory.ARMOR,
            armor_class=0,
        )


def test_armor_with_negative_dex_cap_rejected() -> None:
    with pytest.raises(ValidationError):
        Item(
            item_id="chain-mail",
            name="Chain Mail",
            quantity=1,
            category=ItemCategory.ARMOR,
            armor_class=16,
            dex_cap=-1,
        )


def test_weapon_must_carry_a_weapon() -> None:
    with pytest.raises(ValidationError):
        Item(
            item_id="longsword",
            name="Longsword",
            quantity=1,
            category=ItemCategory.WEAPON,
            weapon=None,
        )


def test_weapon_with_weapon_is_valid() -> None:
    item = Item(
        item_id="longsword",
        name="Longsword",
        quantity=1,
        category=ItemCategory.WEAPON,
        weight_lbs=3.0,
        weapon=_longsword(),
    )
    assert item.weapon is not None
    assert item.weapon.weapon_id == "longsword"


def test_misc_with_healing_rejected() -> None:
    with pytest.raises(ValidationError):
        Item(
            item_id="trinket",
            name="Trinket",
            quantity=1,
            category=ItemCategory.MISC,
            healing=5,
        )


def test_weapon_may_not_have_armor_class() -> None:
    with pytest.raises(ValidationError):
        Item(
            item_id="longsword",
            name="Longsword",
            quantity=1,
            category=ItemCategory.WEAPON,
            weapon=_longsword(),
            armor_class=3,
        )


def test_weapon_may_not_have_healing() -> None:
    with pytest.raises(ValidationError):
        Item(
            item_id="longsword",
            name="Longsword",
            quantity=1,
            category=ItemCategory.WEAPON,
            weapon=_longsword(),
            healing=2,
        )


def test_misc_may_not_have_armor_class() -> None:
    with pytest.raises(ValidationError):
        Item(
            item_id="trinket",
            name="Trinket",
            quantity=1,
            category=ItemCategory.MISC,
            armor_class=2,
        )


def test_misc_may_not_have_weapon() -> None:
    with pytest.raises(ValidationError):
        Item(
            item_id="trinket",
            name="Trinket",
            quantity=1,
            category=ItemCategory.MISC,
            weapon=_longsword(),
        )


# --- Inventory.weight_lbs ---


def test_weight_lbs_sums_quantity_times_weight() -> None:
    inventory = Inventory()
    inventory.items["rope"] = Item(
        item_id="rope", name="Hempen Rope", quantity=3, weight_lbs=10.0
    )
    inventory.items["potion"] = Item(
        item_id="potion",
        name="Potion of Healing",
        quantity=2,
        category=ItemCategory.CONSUMABLE,
        weight_lbs=0.5,
        healing=7,
    )
    assert inventory.weight_lbs() == pytest.approx(31.0)


def test_weight_lbs_empty_inventory_is_zero() -> None:
    assert Inventory().weight_lbs() == 0.0


# --- Character.can_carry ---


def _character(strength: int = 16) -> Character:
    return Character(
        id=CharacterId.generate(),
        name="Arin",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=1,
        ability_scores=AbilityScores(
            strength=strength,
            dexterity=13,
            constitution=15,
            intelligence=10,
            wisdom=12,
            charisma=9,
        ),
        armor_class=16,
        speed_ft=30,
        hit_points=HitPoints(current=12, maximum=12),
    )


def test_can_carry_within_strength_capacity() -> None:
    arin = _character(strength=16)  # 16 * 15 = 240 lbs
    anvil = Item(item_id="anvil", name="Anvil", quantity=1, weight_lbs=200.0)
    assert arin.can_carry(anvil, 1) is True


def test_can_carry_boundary_exactly_at_capacity() -> None:
    arin = _character(strength=16)
    anvil = Item(item_id="anvil", name="Anvil", quantity=1, weight_lbs=200.0)
    anvil2 = Item(item_id="anvil2", name="Anvil 2", quantity=1, weight_lbs=40.0)
    arin.inventory.items["anvil"] = anvil
    # 200 + 40 = 240 exactly at cap -> allowed
    assert arin.can_carry(anvil2, 1) is True


def test_can_carry_over_capacity_rejected() -> None:
    arin = _character(strength=16)
    anvil = Item(item_id="anvil", name="Anvil", quantity=1, weight_lbs=200.0)
    anvil2 = Item(item_id="anvil2", name="Anvil 2", quantity=1, weight_lbs=40.1)
    arin.inventory.items["anvil"] = anvil
    assert arin.can_carry(anvil2, 1) is False


def test_can_carry_multiplies_quantity_by_weight() -> None:
    arin = _character(strength=16)
    stone = Item(item_id="stone", name="Stone", quantity=1, weight_lbs=100.0)
    assert arin.can_carry(stone, 3) is False  # 300 > 240
    assert arin.can_carry(stone, 2) is True  # 200 <= 240


def test_can_carry_counts_current_inventory() -> None:
    arin = _character(strength=16)
    arin.inventory.items["anvil"] = Item(
        item_id="anvil", name="Anvil", quantity=1, weight_lbs=240.0
    )
    feather = Item(item_id="feather", name="Feather", quantity=1, weight_lbs=0.1)
    assert arin.can_carry(feather, 1) is False


def test_item_armor_category_coherence() -> None:
    from domain.rules.armor import ArmorCategory

    # SHIELD-category item with armor_class != 2 is rejected.
    with pytest.raises(ValidationError):
        Item(
            item_id="shield", name="Shield", quantity=1,
            category=ItemCategory.ARMOR, armor_class=3,
            armor_category=ArmorCategory.SHIELD,
        )
    # Non-ARMOR item with a category is rejected.
    with pytest.raises(ValidationError):
        Item(
            item_id="sword", name="Sword", quantity=1,
            category=ItemCategory.WEAPON, armor_category=ArmorCategory.LIGHT,
            weapon=Weapon(weapon_id="sword", name="Sword", damage_die_count=1,
                          damage_die_size=8),
        )
    # None default constructs as today.
    legacy = Item(item_id="leather", name="Leather", quantity=1,
                  category=ItemCategory.ARMOR, armor_class=11, dex_cap=None)
    assert legacy.armor_category is None
    # A well-formed shield item and a body-armor item are accepted.
    shield = Item(
        item_id="shield", name="Shield", quantity=1,
        category=ItemCategory.ARMOR, armor_class=2,
        armor_category=ArmorCategory.SHIELD,
    )
    assert shield.armor_category is ArmorCategory.SHIELD
    body = Item(
        item_id="chain_shirt", name="Chain Shirt", quantity=1,
        category=ItemCategory.ARMOR, armor_class=13, dex_cap=2,
        armor_category=ArmorCategory.MEDIUM,
    )
    assert body.armor_category is ArmorCategory.MEDIUM
