"""Character aggregate — what exists in the game (CLAUDE.md §16: Character ≠ Agent)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum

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
MIN_SPELL_LEVEL = 1
MAX_SPELL_LEVEL = 9
SLOT_LEVELS = MAX_SPELL_LEVEL  # one used-counter entry per slot level 1..9


class CharacterType(StrEnum):
    PLAYER_CHARACTER = "player_character"
    MONSTER = "monster"
    NPC = "npc"


class CharacterClass(StrEnum):
    FIGHTER = "fighter"
    ROGUE = "rogue"
    WIZARD = "wizard"
    CLERIC = "cleric"


def _spell_slot_index(level: int) -> int:
    """Validate a slot level and return its 0-based counter index."""
    if not isinstance(level, int) or isinstance(level, bool) or not (
        MIN_SPELL_LEVEL <= level <= MAX_SPELL_LEVEL
    ):
        raise ValidationError(
            f"spell slot level must be between {MIN_SPELL_LEVEL} and"
            f" {MAX_SPELL_LEVEL}, got {level!r}"
        )
    return level - 1


def _validate_prepared_spells(ids: Iterable[object], label: str) -> None:
    """Spell ids must be non-empty strings (shared by field and method)."""
    for spell_id in ids:
        if not isinstance(spell_id, str):
            raise ValidationError(
                f"{label} entries must be strings, got {type(spell_id).__name__}"
            )
        if not spell_id.strip():
            raise ValidationError(f"{label} entries must be non-empty spell ids")


def _validate_spell_slots_used(used: tuple[int, ...]) -> None:
    """One non-negative counter per slot level 1..9 (guards corrupt state)."""
    if not isinstance(used, tuple) or len(used) != SLOT_LEVELS:
        raise ValidationError(
            f"spell_slots_used must be a tuple of {SLOT_LEVELS} counters,"
            f" got {used!r}"
        )
    for level, count in enumerate(used, start=1):
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise ValidationError(
                f"spell_slots_used[{level}] must be a non-negative integer,"
                f" got {count!r}"
            )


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
    prepared_spells: frozenset[str] = frozenset()
    spell_slots_used: tuple[int, ...] = (0, 0, 0, 0, 0, 0, 0, 0, 0)
    concentrating_on: str | None = None
    # The characters a held concentration spell named (R9 9b: bless's
    # allies). Cleared with the concentration itself, so an active-buff
    # check reads this only while ``concentrating_on`` is set.
    concentration_targets: tuple[CharacterId, ...] = ()
    equipped_shield: Item | None = None
    # SRD 5.2 creature type (effect-modifier-layer Task 2): drives
    # protection_from_evil_and_good. Additive; defaults to humanoid.
    creature_type: str = "humanoid"

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValidationError("character name must be a non-empty string")
        if not isinstance(self.creature_type, str) or not self.creature_type.strip():
            raise ValidationError(
                "creature_type must be a non-empty string"
            )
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
        _validate_prepared_spells(self.prepared_spells, "prepared_spells")
        _validate_spell_slots_used(self.spell_slots_used)
        if self.concentrating_on is not None and (
            not isinstance(self.concentrating_on, str)
            or not self.concentrating_on.strip()
        ):
            raise ValidationError(
                "concentrating_on must be None or a non-empty spell id"
            )
        for target_id in self.concentration_targets:
            if not isinstance(target_id, CharacterId):
                raise ValidationError(
                    "concentration_targets must hold CharacterId values"
                )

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

    # -- vitality overlays (restoration and life effects) ---------------------

    def grant_temporary_hp(self, amount: int) -> None:
        """Grant temporary hp; non-stacking keeps the larger existing pool."""
        if amount < 1:
            raise ValidationError(
                f"temporary hp grant must be at least 1, got {amount}"
            )
        self.hit_points = self.hit_points.with_temporary_hp(amount)

    def clear_temporary_hp(self) -> None:
        """Drop temporary hp (a long-rest reset)."""
        self.hit_points = replace(self.hit_points, temporary=0)

    def increase_hit_point_maximum(self, amount: int) -> None:
        """Raise current and maximum hp; temporary hp is unchanged."""
        if amount < 1:
            raise ValidationError(
                f"hit point maximum increase must be at least 1, got {amount}"
            )
        self.hit_points = self.hit_points.with_maximum_increase(amount)

    def decrease_hit_point_maximum(self, amount: int) -> None:
        """Lower maximum hp (floor 1) and clamp current; temporary is unchanged."""
        if amount < 1:
            raise ValidationError(
                f"hit point maximum decrease must be at least 1, got {amount}"
            )
        self.hit_points = self.hit_points.with_maximum_decrease(amount)

    def revive(self, hit_points: int) -> None:
        """Return a dead character to life with ``hit_points`` current hp.

        Requires a character marked dead (``_dead``) and a positive hp value;
        maximum and temporary hp are kept as they are.
        """
        if not self._dead:
            raise ValidationError("cannot revive a character that is not dead")
        if hit_points < 1:
            raise ValidationError(
                f"revive hit points must be at least 1, got {hit_points}"
            )
        self._dead = False
        self.hit_points = replace(
            self.hit_points,
            current=min(hit_points, self.hit_points.maximum),
        )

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

    def decrement_condition(self, condition_type: ConditionType) -> None:
        """Reduce a timed condition's remaining rounds by one (R9 9b).

        The condition must be present and carry a duration (``rounds_remaining``
        is not None); the engine reads the new value to decide expiry.
        """
        condition = next(
            (c for c in self.conditions if c.type is condition_type), None
        )
        if condition is None or condition.rounds_remaining is None:
            raise ValidationError(
                f"character does not have a timed condition '{condition_type}'"
            )
        self.conditions = tuple(
            replace(condition, rounds_remaining=condition.rounds_remaining - 1)
            if c.type is condition_type
            else c
            for c in self.conditions
        )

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

    # -- spellcasting (R9) --------------------------------------------------------

    def prepare_spells(
        self, cantrips: Iterable[str], prepared: Iterable[str]
    ) -> None:
        """Replace the prepared-spell list (cantrips included).

        Total slot capacity and preparation counts are rules data (R9 spec
        §4): the caller (resolver/service) validates counts and class
        membership against the ruleset; this method only enforces well-formed
        ids and rejects duplicates. Nothing is stored on failure.
        """
        cantrip_ids = tuple(cantrips)
        prepared_ids = tuple(prepared)
        _validate_prepared_spells(cantrip_ids, "cantrips")
        _validate_prepared_spells(prepared_ids, "prepared")
        seen: set[str] = set()
        for spell_id in (*cantrip_ids, *prepared_ids):
            if spell_id in seen:
                raise ValidationError(f"duplicate spell id '{spell_id}'")
            seen.add(spell_id)
        self.prepared_spells = frozenset(seen)

    def knows_spell(self, spell_id: str) -> bool:
        """True if the character has the spell (or cantrip) prepared."""
        return spell_id in self.prepared_spells

    def available_slots(self, level: int, total: int) -> int:
        """Unused slots at ``level`` given the caller-supplied slot total.

        The total comes from the ruleset slot table (Task 3's
        ``slot_totals``); the character only tracks what it has spent.
        """
        index = _spell_slot_index(level)
        if total < 0:
            raise ValidationError(
                f"slot total must be non-negative, got {total}"
            )
        return max(total - self.spell_slots_used[index], 0)

    def use_slot(self, level: int, total: int) -> None:
        """Spend one slot at ``level``; rejects when none remain."""
        if self.available_slots(level, total) <= 0:
            raise ValidationError(
                f"no {level}-level spell slots available"
                f" (used {self.spell_slots_used[level - 1]} of {total})"
            )
        index = level - 1
        used = list(self.spell_slots_used)
        used[index] += 1
        self.spell_slots_used = tuple(used)

    def restore_all_slots(self) -> None:
        """Refill every slot level (a long rest; R5's ``long_rest`` extends)."""
        self.spell_slots_used = (0, 0, 0, 0, 0, 0, 0, 0, 0)

    def start_concentration(
        self, spell_id: str, targets: Sequence[CharacterId] = ()
    ) -> None:
        """Hold concentration on a spell, naming who it affects.

        Casting a second concentration spell auto-ends the first (SRD): the
        resolver reads :attr:`concentrating_on` first, records
        ``ConcentrationBroken(reason="new_spell")``, then calls this method —
        so replacing the held id here is the documented behavior. The named
        targets (R9 9b: bless's allies) ride the same state and are cleared
        by :meth:`end_concentration`, so an active-buff check expires with
        the concentration through every break path.
        """
        if not isinstance(spell_id, str) or not spell_id.strip():
            raise ValidationError(
                "concentration spell id must be a non-empty string"
            )
        self.concentrating_on = spell_id
        self.concentration_targets = tuple(targets)

    def end_concentration(self) -> str | None:
        """Drop concentration (and its named targets), returning the spell id."""
        dropped = self.concentrating_on
        self.concentrating_on = None
        self.concentration_targets = ()
        return dropped
