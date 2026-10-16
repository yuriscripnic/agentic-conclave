"""Class data row: identity, hit die, and (R9) spellcasting shape."""

from __future__ import annotations

from dataclasses import dataclass

from domain.character.abilities import AbilityType
from domain.character.character import CharacterClass
from domain.common.errors import ValidationError
from domain.rules.dice import DIE_SIZES
from domain.rules.progression import MAX_LEVEL
from domain.rules.spells import CASTER_TYPES, PREPARATION_MODES


@dataclass(frozen=True)
class ClassData:
    class_id: str
    name: str
    hit_die_size: int
    # R9 spellcasting (spec §2): empty fields for caster_type = "none".
    caster_type: str = "none"
    spellcasting_ability: str = ""
    preparation: str = ""
    cantrips_known: tuple[int, ...] = ()
    prepared_count: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if self.class_id not in {member.value for member in CharacterClass}:
            raise ValidationError(
                f"class_id {self.class_id!r} is not a CharacterClass value"
            )
        if not self.name.strip():
            raise ValidationError("class name must be a non-empty string")
        if self.hit_die_size not in DIE_SIZES:
            raise ValidationError(
                f"hit die size must be one of {DIE_SIZES}, got d{self.hit_die_size}"
            )
        self._validate_spellcasting()

    def _validate_spellcasting(self) -> None:
        if self.caster_type not in CASTER_TYPES:
            raise ValidationError(
                f"class {self.class_id!r} caster_type must be one of "
                f"{sorted(CASTER_TYPES)}, got {self.caster_type!r}"
            )
        if self.caster_type == "none":
            if self.spellcasting_ability or self.preparation:
                raise ValidationError(
                    f"class {self.class_id!r} is caster_type 'none' and must "
                    f"leave spellcasting_ability and preparation empty"
                )
            if self.cantrips_known or self.prepared_count:
                raise ValidationError(
                    f"class {self.class_id!r} is caster_type 'none' and must "
                    f"leave the spell arrays empty"
                )
            return
        if self.spellcasting_ability not in {a.value for a in AbilityType}:
            raise ValidationError(
                f"class {self.class_id!r} spellcasting_ability must be an "
                f"AbilityType value, got {self.spellcasting_ability!r}"
            )
        if self.preparation not in PREPARATION_MODES:
            raise ValidationError(
                f"class {self.class_id!r} preparation must be one of "
                f"{sorted(PREPARATION_MODES)}, got {self.preparation!r}"
            )
        for field in ("cantrips_known", "prepared_count"):
            values = getattr(self, field)
            if len(values) != MAX_LEVEL:
                raise ValidationError(
                    f"class {self.class_id!r} {field} must carry one entry per "
                    f"class level 1..{MAX_LEVEL}, got {len(values)}"
                )
            if any(
                not isinstance(value, int) or isinstance(value, bool) or value < 0
                for value in values
            ):
                raise ValidationError(
                    f"class {self.class_id!r} {field} entries must be "
                    f"non-negative ints"
                )
