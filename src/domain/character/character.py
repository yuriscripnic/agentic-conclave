"""Character aggregate — what exists in the game (CLAUDE.md §16: Character ≠ Agent)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from domain.character.abilities import AbilityScores
from domain.character.inventory import Inventory, Item
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.common.errors import ValidationError
from domain.common.ids import CharacterId
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.progression import MAX_LEVEL, MIN_LEVEL
from domain.rules.skills import SkillType

MIN_AC = 1
MAX_AC = 30
MIN_SPEED_FT = 1
MAX_SPEED_FT = 120


class CharacterType(StrEnum):
    PLAYER_CHARACTER = "player_character"
    MONSTER = "monster"
    NPC = "npc"


class CharacterClass(StrEnum):
    FIGHTER = "fighter"
    ROGUE = "rogue"
    WIZARD = "wizard"
    CLERIC = "cleric"


@dataclass
class Character:
    id: CharacterId
    name: str
    character_type: CharacterType
    character_class: CharacterClass | None
    level: int
    ability_scores: AbilityScores
    armor_class: int
    speed_ft: int
    hit_points: HitPoints
    conditions: tuple[ActiveCondition, ...] = ()
    inventory: Inventory = field(default_factory=Inventory)
    equipped_weapon: Weapon | None = None
    equipped_armor: Item | None = None
    skill_proficiencies: frozenset[SkillType] = frozenset()
    _dead: bool = False

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValidationError("character name must be a non-empty string")
        if not MIN_LEVEL <= self.level <= MAX_LEVEL:
            raise ValidationError(
                f"level must be between {MIN_LEVEL} and {MAX_LEVEL}, got {self.level}"
            )
        if not MIN_AC <= self.armor_class <= MAX_AC:
            raise ValidationError(
                f"armor class must be between {MIN_AC} and {MAX_AC},"
                f" got {self.armor_class}"
            )
        if not MIN_SPEED_FT <= self.speed_ft <= MAX_SPEED_FT:
            raise ValidationError(
                f"speed must be between {MIN_SPEED_FT} and {MAX_SPEED_FT} feet,"
                f" got {self.speed_ft}"
            )
        if self.character_type is CharacterType.PLAYER_CHARACTER and (
            self.character_class is None
        ):
            raise ValidationError("player characters must have a character class")

    def is_defeated(self) -> bool:
        return self.hit_points.is_defeated

    def can_carry(self, item: Item, quantity: int) -> bool:
        """True if adding quantity*item weight stays within strength capacity.

        Capacity is the strength SCORE * 15 lbs (R7 spec §2).
        """
        capacity_lbs = self.ability_scores.strength * 15
        current_lbs = self.inventory.weight_lbs()
        added_lbs = quantity * item.weight_lbs
        return current_lbs + added_lbs <= capacity_lbs

    def is_dead(self) -> bool:
        """True only once death is confirmed (3 failed death saves, etc.).

        Being at 0 hp (defeated/down) is not death. Death is recorded by the
        rules engine through :meth:`mark_dead`, so the flag persists with the
        character document (postgres mapping key ``dead``; legacy documents
        without it default to False).
        """
        return self.hit_points.is_defeated and self._dead

    def mark_dead(self) -> None:
        """Confirm the character's death (engine-called; a domain operation)."""
        self._dead = True

    def apply_damage(self, amount: int) -> None:
        self.hit_points = self.hit_points.apply_damage(amount)

    def apply_healing(self, amount: int) -> None:
        self.hit_points = self.hit_points.apply_healing(amount)

    def add_condition(self, condition: ActiveCondition) -> None:
        if any(c.type is condition.type for c in self.conditions):
            return
        self.conditions = (*self.conditions, condition)

    def remove_condition(self, condition_type: ConditionType) -> None:
        if not any(c.type is condition_type for c in self.conditions):
            raise ValidationError(
                f"character does not have condition '{condition_type}'"
            )
        self.conditions = tuple(
            c for c in self.conditions if c.type is not condition_type
        )

    def has_condition(self, condition_type: ConditionType) -> bool:
        return any(c.type is condition_type for c in self.conditions)
