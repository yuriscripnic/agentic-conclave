"""Character inventory with explicit error signaling."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from domain.character.weapon import Weapon
from domain.common.errors import InsufficientResourceError, ValidationError
from domain.rules.armor import ArmorCategory


class ItemCategory(StrEnum):
    WEAPON = "weapon"
    ARMOR = "armor"
    CONSUMABLE = "consumable"
    MISC = "misc"


@dataclass
class Item:
    item_id: str
    name: str
    quantity: int
    category: ItemCategory = ItemCategory.MISC
    weight_lbs: float = 1.0
    healing: int = 0
    armor_class: int = 0
    dex_cap: int | None = None
    weapon: Weapon | None = None
    armor_category: ArmorCategory | None = None  # armor items only

    def __post_init__(self) -> None:
        if not self.item_id.strip():
            raise ValidationError("item_id must be a non-empty string")
        if not self.name.strip():
            raise ValidationError("item name must be a non-empty string")
        if self.quantity < 1:
            raise ValidationError("item quantity must be at least 1")
        if self.weight_lbs < 0:
            raise ValidationError("item weight must be non-negative")
        if self.healing < 0:
            raise ValidationError("item healing must be non-negative")
        _validate_coherence(self)


def _validate_coherence(item: Item) -> None:
    """Category/field coherence (R7 spec §2)."""
    if item.category is ItemCategory.CONSUMABLE:
        if item.healing <= 0:
            raise ValidationError("a consumable must have healing > 0")
    if item.category is ItemCategory.ARMOR:
        if item.armor_class <= 0:
            raise ValidationError("an armor item must have armor_class > 0")
        if item.dex_cap is not None and item.dex_cap < 0:
            raise ValidationError("armor dex_cap must be >= 0 or None")
        if item.weapon is not None:
            raise ValidationError("armor items must not carry a weapon")
    if item.armor_category is not None and item.category is not ItemCategory.ARMOR:
        raise ValidationError("only armor items may carry an armor_category")
    if (
        item.armor_category is ArmorCategory.SHIELD
        and item.armor_class != 2
    ):
        raise ValidationError("a shield item must have armor_class == 2")
    if item.category is ItemCategory.WEAPON and item.weapon is None:
        raise ValidationError("a weapon item must carry a weapon")
    if item.category in (ItemCategory.MISC, ItemCategory.WEAPON):
        if item.healing != 0:
            raise ValidationError(
                f"{item.category.value} items must have healing == 0"
            )
        if item.armor_class != 0:
            raise ValidationError(
                f"{item.category.value} items must have armor_class == 0"
            )
        if item.dex_cap is not None:
            raise ValidationError(
                f"{item.category.value} items must have dex_cap == None"
            )
        if item.weapon is not None and item.category is ItemCategory.MISC:
            raise ValidationError("misc items must not carry a weapon")


@dataclass
class Inventory:
    items: dict[str, Item] = field(default_factory=dict)
    gold: int = 0

    def __post_init__(self) -> None:
        if self.gold < 0:
            raise ValidationError("gold must be non-negative")

    def get_item(self, item_id: str) -> Item | None:
        return self.items.get(item_id)

    def weight_lbs(self) -> float:
        """Total carried weight: sum of quantity * item weight."""
        return sum(
            (item.quantity * item.weight_lbs for item in self.items.values()),
            start=0.0,
        )

    def add_item(self, item_id: str, name: str, quantity: int) -> None:
        if quantity < 1:
            raise ValidationError("quantity must be at least 1")
        existing = self.items.get(item_id)
        if existing is None:
            self.items[item_id] = Item(item_id=item_id, name=name, quantity=quantity)
        else:
            existing.quantity += quantity

    def remove_item(self, item_id: str, quantity: int) -> None:
        existing = self.items.get(item_id)
        if existing is None or existing.quantity < quantity:
            raise InsufficientResourceError(
                f"not enough of item '{item_id}' to remove {quantity}"
            )
        existing.quantity -= quantity
        if existing.quantity == 0:
            del self.items[item_id]

    def add_gold(self, amount: int) -> None:
        if amount < 0:
            raise ValidationError("gold amount must be non-negative")
        self.gold += amount

    def spend_gold(self, amount: int) -> None:
        if amount < 0:
            raise ValidationError("gold amount must be non-negative")
        if self.gold < amount:
            raise InsufficientResourceError(
                f"need {amount} gold, only {self.gold} available"
            )
        self.gold -= amount
