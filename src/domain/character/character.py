"""Character aggregate — what exists in the game (CLAUDE.md §16: Character ≠ Agent)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Mapping

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.inventory import Inventory, Item
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.common.errors import ValidationError
from domain.common.ids import CharacterId
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.progression import ASI_LEVELS, MAX_LEVEL, MIN_LEVEL
from domain.rules.skills import SkillType

MIN_AC = 1
MAX_AC = 30
MIN_SPEED_FT = 1
MAX_SPEED_FT = 120
ASI_MAX_SCORE = 20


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
    xp: int = 0
    xp_value: int = 0
    hit_dice_total: int = 0
    hit_dice_spent: int = 0
    pending_asi: int = 0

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

    def is_marked_dead(self) -> bool:
        """True once :meth:`mark_dead` ran, regardless of current hp.

        XP-award eligibility (R8) reads this, not :meth:`is_dead`: a corpse
        marked dead earlier must not later earn XP even if hp was restored.
        """
        return self._dead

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

    # -- progression (R8) ---------------------------------------------------------

    def gain_xp(self, amount: int) -> None:
        """Accumulate XP; the engine records the event, not this method."""
        if amount < 0:
            raise ValidationError(f"xp gain must be non-negative, got {amount}")
        self.xp += amount

    def apply_level_up(self, hp_gained: int) -> int:
        """Advance one level: hp, hit-die pool, and ASI queue (R8).

        Returns ``hp_gained``. The level-up SERVICE decides how many hp the
        roll/average grants; this method only enforces ``hp_gained >= 1``
        and the level cap.
        """
        if self.level >= MAX_LEVEL:
            raise ValidationError(
                f"character is already at max level {MAX_LEVEL}"
            )
        if hp_gained < 1:
            raise ValidationError(
                f"hp gained on level up must be at least 1, got {hp_gained}"
            )
        self.level += 1
        self.hit_points = HitPoints(
            current=self.hit_points.current + hp_gained,
            maximum=self.hit_points.maximum + hp_gained,
        )
        if self.level in ASI_LEVELS:
            self.pending_asi += 2
        self.hit_dice_total += 1
        return hp_gained

    def available_hit_dice(self) -> int:
        return max(self.hit_dice_total - self.hit_dice_spent, 0)

    def spend_hit_dice(self, n: int) -> None:
        if n < 0:
            raise ValidationError(f"cannot spend a negative hit die count, got {n}")
        if n > self.available_hit_dice():
            raise ValidationError(
                f"cannot spend {n} hit dice;"
                f" only {self.available_hit_dice()} available"
            )
        self.hit_dice_spent += n

    def restore_hit_dice(self, n: int) -> None:
        """Return spent hit dice to the pool (a rest refund); floored at 0."""
        if n < 0:
            raise ValidationError(
                f"cannot restore a negative hit die count, got {n}"
            )
        self.hit_dice_spent = max(self.hit_dice_spent - n, 0)

    def apply_asi(self, bumps: Mapping[str, int]) -> None:
        """Spend pending ASI points on ability score increases (R8).

        Names are matched case-insensitively against AbilityType values;
        scores are capped at 20 (SRD 5.2). Nothing is consumed on failure.
        """
        total = sum(bumps.values())
        if total > self.pending_asi:
            raise ValidationError(
                f"asi bumps total {total} but only {self.pending_asi}"
                " pending points are available"
            )
        resolved: dict[AbilityType, int] = {}
        for name, amount in bumps.items():
            try:
                ability = AbilityType(name.lower())
            except ValueError as error:
                raise ValidationError(
                    f"unknown ability '{name}' in asi bumps"
                ) from error
            if amount < 0:
                raise ValidationError(
                    f"asi bump for '{name}' must be non-negative, got {amount}"
                )
            new_score = self.ability_scores.score(ability) + amount
            if new_score > ASI_MAX_SCORE:
                raise ValidationError(
                    f"asi would raise {ability.value} to {new_score},"
                    f" above the cap of {ASI_MAX_SCORE}"
                )
            resolved[ability] = amount
        for ability, amount in resolved.items():
            self.ability_scores = self.ability_scores.bumped(ability, amount)
        self.pending_asi -= total
