"""Spell value objects and slot tables (R9 spec §2-§3).

The dataclasses carry identity and structure; the loader (infrastructure) is
the one validating the closed vocabularies against the TOML, so a deferred
row can load with placeholder effect fields.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.common.errors import ValidationError
from domain.rules.progression import MAX_LEVEL, MIN_LEVEL

#: Highest spell level (cantrips are level 0).
MAX_SPELL_LEVEL = 9

#: Closed effect vocabulary (R9 spec §3); the engine dispatches on these.
SPELL_EFFECTS: frozenset[str] = frozenset(
    {
        "spell_attack_damage",
        "save_damage",
        "auto_damage",
        "save_condition",
        "aoe_save_damage",
        "auto_condition",
        "heal",
        "buff",
        "utility",
    }
)

#: Casting-time vocabulary (R9 spec §2).
CASTING_TIMES: frozenset[str] = frozenset(
    {"action", "bonus_action", "reaction", "ritual_note"}
)

#: Scaling vocabulary: cantrips never scale; slot_level adds dice per level.
SPELL_SCALING: frozenset[str] = frozenset({"cantrip", "none", "slot_level"})

#: Spell save abilities use the SRD short forms (R9 spec §2).
SPELL_SAVE_ABILITIES: frozenset[str] = frozenset(
    {"str", "dex", "con", "int", "wis", "cha"}
)

#: Save outcomes for save-backed effects.
SAVE_SUCCESSES: frozenset[str] = frozenset({"none", "half"})

#: Caster types a class may declare (R9 spec §2).
CASTER_TYPES: frozenset[str] = frozenset({"full", "none"})

#: Preparation models (R9 spec §2).
PREPARATION_MODES: frozenset[str] = frozenset({"known_list", "whole_list"})


@dataclass(frozen=True)
class SpellData:
    """One spell row: identity plus the mechanical shape the engine dispatches on."""

    spell_id: str
    name: str
    level: int
    classes: tuple[str, ...]
    casting_time: str
    range_ft: int
    aoe: str
    concentration: bool
    ritual: bool
    effect: str
    damage_die_count: int
    damage_die_size: int
    damage_type: str
    scaling: str
    save_ability: str
    save_success: str
    condition: str
    duration_rounds: int
    status: str
    deferred_reason: str = ""
    # Flat bonus added to the rolled damage dice (magic missile: 3 darts of
    # 1d4+1, shipped as 3d4 with damage_bonus 3).
    damage_bonus: int = 0

    @property
    def is_deferred(self) -> bool:
        return self.status == "deferred"

    def __post_init__(self) -> None:
        if not self.spell_id.strip():
            raise ValidationError("spell_id must be a non-empty string")
        if not self.name.strip():
            raise ValidationError("spell name must be a non-empty string")
        if not self.classes or not all(
            class_id.strip() for class_id in self.classes
        ):
            raise ValidationError(
                f"spell {self.spell_id!r} must list at least one class"
            )
        if not 0 <= self.level <= MAX_SPELL_LEVEL:
            raise ValidationError(
                f"spell {self.spell_id!r} level must be between 0 and "
                f"{MAX_SPELL_LEVEL}, got {self.level}"
            )
        if self.range_ft < 0:
            raise ValidationError(
                f"spell {self.spell_id!r} range_ft must be >= 0, got {self.range_ft}"
            )
        if self.damage_die_count < 0 or self.damage_die_size < 0:
            raise ValidationError(
                f"spell {self.spell_id!r} damage dice must be non-negative"
            )
        if self.damage_bonus < 0:
            raise ValidationError(
                f"spell {self.spell_id!r} damage_bonus must be non-negative, "
                f"got {self.damage_bonus}"
            )
        if self.duration_rounds < 0:
            raise ValidationError(
                f"spell {self.spell_id!r} duration_rounds must be non-negative"
            )
        if self.status not in {"active", "deferred"}:
            raise ValidationError(
                f"spell {self.spell_id!r} status must be 'active' or 'deferred', "
                f"got {self.status!r}"
            )
        if self.is_deferred and not self.deferred_reason.strip():
            raise ValidationError(
                f"spell {self.spell_id!r} is deferred and needs deferred_reason"
            )


@dataclass(frozen=True)
class SlotTable:
    """Slots per spell level 1..9 for one caster type at one class level."""

    caster_type: str
    level: int
    slots: tuple[int, ...]

    def __post_init__(self) -> None:
        if self.caster_type not in CASTER_TYPES:
            raise ValidationError(
                f"slot table caster_type must be one of {sorted(CASTER_TYPES)}, "
                f"got {self.caster_type!r}"
            )
        if not MIN_LEVEL <= self.level <= MAX_LEVEL:
            raise ValidationError(
                f"slot table level must be between {MIN_LEVEL} and {MAX_LEVEL}, "
                f"got {self.level}"
            )
        if len(self.slots) != 9 or any(slots < 0 for slots in self.slots):
            raise ValidationError(
                f"slot table for {self.caster_type!r} level {self.level} must "
                f"carry nine non-negative slot counts (spell levels 1..9)"
            )
