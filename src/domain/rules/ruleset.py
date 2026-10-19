"""The Ruleset port (CLAUDE.md §13): rules data behind an interface."""

from __future__ import annotations

from typing import Protocol

from domain.character.weapon import Weapon
from domain.rules.armor import ArmorData
from domain.rules.classes import ClassData
from domain.rules.spells import SlotTable, SpellData
from domain.rules.statblock import Statblock


class Ruleset(Protocol):
    """Queries the rules engine makes against the active ruleset's data."""

    @property
    def ruleset_id(self) -> str: ...

    @property
    def diagonal_rule(self) -> str: ...

    def weapon(self, weapon_id: str) -> Weapon: ...

    def statblock(self, statblock_id: str) -> Statblock: ...

    def character_class(self, class_id: str) -> ClassData: ...

    def spell(self, spell_id: str) -> SpellData: ...

    def armor(self, armor_id: str) -> ArmorData: ...

    def spells_for(self, class_id: str) -> tuple[SpellData, ...]: ...

    def starting_spells(self, class_id: str) -> tuple[str, ...]:
        """Deterministic starter spell ids (cantrips then prepared) for a class."""
        ...

    def slot_table(self, caster_type: str, level: int) -> SlotTable: ...
