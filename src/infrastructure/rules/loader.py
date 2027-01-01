"""Validating TOML loader for data/rules/<id>/ (R2 spec §2, §6).

Strict by design: every failure is a load-time RulesetError naming the file
and entry, so bad data can never reach a running game.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from domain.character.abilities import AbilityType
from domain.character.weapon import Weapon
from domain.rules.armor import ArmorCategory, ArmorData
from domain.rules.classes import ClassData
from domain.rules.conditions import ConditionType
from domain.rules.damage import DAMAGE_TYPES
from domain.rules.dice import DIE_SIZES
from domain.rules.effects import CHOICE_KINDS, EFFECT_KINDS
from domain.rules.errors import RulesetError, UnknownRuleEntry
from domain.rules.spells import (
    CASTER_TYPES,
    CASTING_TIMES,
    MAX_SPELL_LEVEL,
    PREPARATION_MODES,
    SAVE_SUCCESSES,
    SPELL_EFFECTS,
    SPELL_SAVE_ABILITIES,
    SPELL_SCALING,
    SlotTable,
    SpellData,
)
from domain.rules.statblock import Statblock

_DIAGONAL_RULES = frozenset({"5_10_5", "5_5_5"})

_AOE_PATTERN = re.compile(
    r"^(?:sphere|cube|cone|cylinder)\((\d+)\)$|^line\((\d+),(\d+)\)$"
)

_DAMAGE_EFFECTS = frozenset(
    {"spell_attack_damage", "save_damage", "auto_damage", "aoe_save_damage"}
)
# R9 9c: heal carries healing dice (the amount restored), so it belongs to
# the dice-carrying effects for the loader's dice validation — but not to
# the damage effects (no damage_bonus).
_DICE_EFFECTS = _DAMAGE_EFFECTS | {"heal"}
_SAVE_EFFECTS = frozenset(
    {
        "save_damage",
        "aoe_save_damage",
        "save_condition",
        "staged_condition",
        "save_buff",
        "aoe_save_buff",
        "telekinesis",
    }
)
_CONDITION_EFFECTS = frozenset(
    {
        "save_condition",
        "auto_condition",
        "aoe_save_damage",
        "spell_attack_damage",
        "staged_condition",
    }
)
# Spell-vocabulary-growth Task 1: multi-target rows are limited to the
# three per-target resolvers.
_MULTI_TARGET_EFFECTS = frozenset(
    {"heal", "spell_attack_damage", "save_damage", "save_buff"}
)
# Reaction-cast spells (reaction-economy design §3.2): the closed set of
# effects an active casting_time = "reaction" row may use.
_REACTION_EFFECTS = frozenset({"buff", "counter_spell", "slow_fall"})


def _condition_only_aoe(row: dict[str, Any]) -> bool:
    """A condition-carrying aoe_save_damage row with no damage dice
    (spell-vocabulary-growth Task 3: stinking cloud's no-damage rider)."""
    condition = row.get("condition", "")
    return (
        _row_effect(row) == "aoe_save_damage"
        and isinstance(condition, str)
        and bool(condition.strip())
        and row.get("damage_die_count", 0) == 0
        and row.get("damage_die_size", 0) == 0
        and not isinstance(row.get("damage_die_count", 0), bool)
        and not isinstance(row.get("damage_die_size", 0), bool)
    )


@dataclass(frozen=True)
class TomlRuleset:
    """Immutable in-memory view of one ruleset directory."""

    _id: str
    _diagonal_rule: str
    _weapons: dict[str, Weapon]
    _armor: dict[str, ArmorData]
    _statblocks: dict[str, Statblock]
    _classes: dict[str, ClassData]
    _spells: dict[str, SpellData]
    _slot_tables: dict[tuple[str, int], SlotTable]
    _starting_spells: dict[str, tuple[str, ...]]

    @property
    def ruleset_id(self) -> str:
        return self._id

    @property
    def diagonal_rule(self) -> str:
        return self._diagonal_rule

    def weapon(self, weapon_id: str) -> Weapon:
        try:
            return self._weapons[weapon_id]
        except KeyError:
            raise UnknownRuleEntry("weapon", weapon_id) from None

    def armor(self, armor_id: str) -> ArmorData:
        try:
            return self._armor[armor_id]
        except KeyError:
            raise UnknownRuleEntry("armor", armor_id) from None

    def armors(self) -> Mapping[str, ArmorData]:
        """The full armor registry, keyed by armor id. Read-only."""
        return MappingProxyType(self._armor)

    def statblock(self, statblock_id: str) -> Statblock:
        try:
            return self._statblocks[statblock_id]
        except KeyError:
            raise UnknownRuleEntry("statblock", statblock_id) from None

    def character_class(self, class_id: str) -> ClassData:
        try:
            return self._classes[class_id]
        except KeyError:
            raise UnknownRuleEntry("class", class_id) from None

    def spell(self, spell_id: str) -> SpellData:
        try:
            return self._spells[spell_id]
        except KeyError:
            raise UnknownRuleEntry("spell", spell_id) from None

    def spells(self) -> Mapping[str, SpellData]:
        """The full spell registry, active and deferred, keyed by spell id.

        Read-only: mutating the returned mapping is not possible.
        """
        return MappingProxyType(self._spells)

    def spells_for(self, class_id: str) -> tuple[SpellData, ...]:
        """Active spells the class list contains; deferred rows are excluded."""
        class_data = self.character_class(class_id)
        if class_data.caster_type == "none":
            raise RulesetError(
                f"class {class_id!r} is caster_type 'none' and has no spell list"
            )
        return tuple(
            spell
            for spell in self._spells.values()
            if not spell.is_deferred and class_id in spell.classes
        )

    def slot_table(self, caster_type: str, level: int) -> SlotTable:
        try:
            return self._slot_tables[(caster_type, level)]
        except KeyError:
            raise RulesetError(
                f"no slot table for caster_type {caster_type!r} at level {level}"
            ) from None

    def starting_spells(self, class_id: str) -> tuple[str, ...]:
        """Deterministic starter spell ids (cantrips then prepared) for a class."""
        try:
            return self._starting_spells[class_id]
        except KeyError:
            raise UnknownRuleEntry("starting spell list", class_id) from None


def _read_table(directory: Path, name: str) -> Any:
    path = directory / name
    if not path.is_file():
        raise RulesetError(f"{directory} is missing {name}")
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        raise RulesetError(f"{name} is not valid TOML: {error}") from None


def _rows(document: Any, name: str) -> list[dict[str, Any]]:
    rows = next(iter(document.values()), None) if document else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise RulesetError(f"{name} must be an array of tables")
    return rows


def _string(row: dict[str, Any], key: str, where: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RulesetError(f"{where} {key} must be a non-empty string")
    return value


def _positive(row: dict[str, Any], key: str, where: str) -> int:
    value = row.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise RulesetError(f"{where} {key} must be an int")
    if value < 1:
        raise RulesetError(f"{where} {key} must be >= 1, got {value}")
    return value


def _non_negative(row: dict[str, Any], key: str, where: str, default: int) -> int:
    value = row.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool):
        raise RulesetError(f"{where} {key} must be an int")
    if value < 0:
        raise RulesetError(f"{where} {key} must be >= 0, got {value}")
    return value


def _weapons(directory: Path) -> dict[str, Weapon]:
    weapons: dict[str, Weapon] = {}
    for row in _rows(_read_table(directory, "weapons.toml"), "weapons.toml"):
        where = f"weapons.toml weapon {row.get('weapon_id')!r}"
        weapon_id = _string(row, "weapon_id", where)
        if weapon_id in weapons:
            raise RulesetError(f"duplicate weapon id {weapon_id!r} in weapons.toml")
        die_size = _positive(row, "damage_die_size", where)
        if die_size not in DIE_SIZES:
            raise RulesetError(
                f"{where} die size must be one of {DIE_SIZES}, got d{die_size}"
            )
        ability = _string(row, "ability", where)
        damage_type = _string(row, "damage_type", where)
        reach_ft = row.get("reach_ft", 5)
        if not isinstance(reach_ft, int) or isinstance(reach_ft, bool):
            raise RulesetError(f"{where} reach_ft must be an int")
        if reach_ft < 5:
            raise RulesetError(f"{where} reach_ft must be >= 5, got {reach_ft}")
        try:
            ability_type = AbilityType(ability)
        except ValueError:
            raise RulesetError(
                f"{where} ability {ability!r} is not an AbilityType value"
            ) from None
        weapons[weapon_id] = Weapon(
            weapon_id=weapon_id,
            name=_string(row, "name", where),
            damage_die_count=_positive(row, "damage_die_count", where),
            damage_die_size=die_size,
            ability=ability_type,
            range_ft=_positive(row, "range_ft", where),
            reach_ft=reach_ft,
            damage_type=damage_type,
        )
    return weapons


def _weight(row: dict[str, Any], key: str, where: str) -> float:
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RulesetError(f"{where} {key} must be a number")
    return float(value)


def _dex_cap(row: dict[str, Any], where: str) -> int | None:
    value = row.get("dex_cap")
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise RulesetError(f"{where} dex_cap must be a non-negative int or absent")
    return value


def _armor(directory: Path) -> dict[str, ArmorData]:
    armors: dict[str, ArmorData] = {}
    for row in _rows(_read_table(directory, "armor.toml"), "armor.toml"):
        where = f"armor.toml armor {row.get('armor_id')!r}"
        armor_id = _string(row, "armor_id", where)
        if armor_id in armors:
            raise RulesetError(f"duplicate armor id {armor_id!r} in armor.toml")
        category = _optional_choice(
            row, "category", where, [member.value for member in ArmorCategory], default=""
        )
        base_ac = _positive(row, "base_ac", where)
        if ArmorCategory(category) is ArmorCategory.SHIELD and base_ac != 2:
            raise RulesetError(
                f"{where} shield base_ac must be 2 (the SRD +2 bonus), got {base_ac}"
            )
        armors[armor_id] = ArmorData(
            armor_id=armor_id,
            name=_string(row, "name", where),
            category=ArmorCategory(category),
            base_ac=base_ac,
            dex_cap=_dex_cap(row, where),
            weight_lbs=_weight(row, "weight_lbs", where),
        )
    return armors


def _statblocks(directory: Path, weapons: dict[str, Weapon]) -> dict[str, Statblock]:
    statblocks: dict[str, Statblock] = {}
    for row in _rows(_read_table(directory, "statblocks.toml"), "statblocks.toml"):
        where = f"statblocks.toml statblock {row.get('statblock_id')!r}"
        statblock_id = _string(row, "statblock_id", where)
        if statblock_id in statblocks:
            raise RulesetError(f"duplicate statblock id {statblock_id!r}")
        weapon_id = _string(row, "weapon_id", where)
        if weapon_id not in weapons:
            raise RulesetError(
                f"{where} names weapon {weapon_id!r}, which weapons.toml does not define"
            )
        if "creature_type" in row:
            creature_type = _optional_string(row, "creature_type", where)
            if not creature_type.strip():
                raise RulesetError(
                    f"{where} creature_type must be a non-empty string"
                )
        else:
            creature_type = "humanoid"
        statblocks[statblock_id] = Statblock(
            statblock_id=statblock_id,
            name=_string(row, "name", where),
            creature_type=creature_type,
            level=_positive(row, "level", where),
            strength=_positive(row, "strength", where),
            dexterity=_positive(row, "dexterity", where),
            constitution=_positive(row, "constitution", where),
            intelligence=_positive(row, "intelligence", where),
            wisdom=_positive(row, "wisdom", where),
            charisma=_positive(row, "charisma", where),
            armor_class=_positive(row, "armor_class", where),
            speed_ft=_positive(row, "speed_ft", where),
            max_hp=_positive(row, "max_hp", where),
            weapon_id=weapon_id,
            xp=_non_negative(row, "xp", where, default=0),
        )
    return statblocks


def _classes(directory: Path) -> dict[str, ClassData]:
    classes: dict[str, ClassData] = {}
    for row in _rows(_read_table(directory, "classes.toml"), "classes.toml"):
        where = f"classes.toml class {row.get('class_id')!r}"
        class_id = _string(row, "class_id", where)
        if class_id in classes:
            raise RulesetError(f"duplicate class id {class_id!r}")
        caster_type = _caster_type(row, where)
        if caster_type == "none":
            # Non-casters must leave the spellcasting fields empty; ClassData
            # enforces the pairing, the loader only reads what is there.
            classes[class_id] = ClassData(
                class_id=class_id,
                name=_string(row, "name", where),
                hit_die_size=_positive(row, "hit_die_size", where),
                caster_type=caster_type,
            )
            continue
        classes[class_id] = ClassData(
            class_id=class_id,
            name=_string(row, "name", where),
            hit_die_size=_positive(row, "hit_die_size", where),
            caster_type=caster_type,
            spellcasting_ability=_spellcasting_ability(row, where),
            preparation=_optional_choice(
                row, "preparation", where, sorted(PREPARATION_MODES), default=""
            ),
            cantrips_known=_level_array(row, "cantrips_known", where),
            prepared_count=_level_array(row, "prepared_count", where),
        )
    return classes


def _spell_rows(document: Any, name: str, key: str) -> list[dict[str, Any]]:
    """Rows of one array-of-tables inside spells.toml (which holds two kinds)."""
    rows = document.get(key)
    if rows is None:
        raise RulesetError(f"{name} must carry a [{key}] array of tables")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise RulesetError(f"{name} [{key}] must be an array of tables")
    return rows


def _string_list(row: dict[str, Any], key: str, where: str) -> tuple[str, ...]:
    value = row.get(key)
    if not isinstance(value, list) or not value:
        raise RulesetError(f"{where} {key} must be a non-empty array of strings")
    if not all(isinstance(item, str) and item.strip() for item in value):
        raise RulesetError(f"{where} {key} entries must be non-empty strings")
    if len(set(value)) != len(value):
        raise RulesetError(f"{where} {key} entries must be unique")
    return tuple(value)


def _optional_choice(
    row: dict[str, Any], key: str, where: str, choices: list[str] | tuple[str, ...], default: str
) -> str:
    value = row.get(key, default)
    if not isinstance(value, str) or value not in choices:
        raise RulesetError(
            f"{where} {key} must be one of {list(choices)}, got {value!r}"
        )
    return value


def _caster_type(row: dict[str, Any], where: str) -> str:
    return _optional_choice(row, "caster_type", where, sorted(CASTER_TYPES), default="none")


def _spellcasting_ability(row: dict[str, Any], where: str) -> str:
    value = row.get("spellcasting_ability", "")
    if not isinstance(value, str):
        raise RulesetError(f"{where} spellcasting_ability must be a string")
    if value and value not in {ability.value for ability in AbilityType}:
        raise RulesetError(
            f"{where} spellcasting_ability {value!r} is not an AbilityType value"
        )
    return value


def _level_array(row: dict[str, Any], key: str, where: str) -> tuple[int, ...]:
    value = row.get(key, ())
    if not isinstance(value, list):
        raise RulesetError(f"{where} {key} must be an array of ints")
    if any(
        not isinstance(item, int) or isinstance(item, bool) or item < 0 for item in value
    ):
        raise RulesetError(f"{where} {key} entries must be non-negative ints")
    return tuple(value)


def _validate_aoe(value: str, where: str) -> str:
    if not value:
        return value
    match = _AOE_PATTERN.match(value)
    sizes = [int(group) for group in match.groups() if group is not None] if match else []
    if match is None or not sizes or min(sizes) < 1:
        raise RulesetError(
            f"{where} aoe must be empty or one of sphere(n), cube(n), "
            f"cylinder(n), line(n,n), cone(n) with n a positive int, "
            f"got {value!r}"
        )
    return value


def _slot_tables(directory: Path) -> dict[tuple[str, int], SlotTable]:
    document = _read_table(directory, "spells.toml")
    tables: dict[tuple[str, int], SlotTable] = {}
    for row in _spell_rows(document, "spells.toml", "slot_table"):
        where = (
            f"spells.toml slot_table caster_type={row.get('caster_type')!r} "
            f"level={row.get('level')!r}"
        )
        caster_type = _optional_choice(
            row, "caster_type", where, tuple(sorted(CASTER_TYPES)), default=""
        )
        level = _positive(row, "level", where)
        if level > 20:
            raise RulesetError(f"{where} level must be between 1 and 20, got {level}")
        slots = row.get("slots")
        if (
            not isinstance(slots, list)
            or len(slots) != 9
            or any(
                not isinstance(item, int) or isinstance(item, bool) or item < 0
                for item in slots
            )
        ):
            raise RulesetError(
                f"{where} slots must be nine non-negative ints (spell levels 1..9)"
            )
        if (caster_type, level) in tables:
            raise RulesetError(
                f"duplicate slot table for caster_type {caster_type!r} level {level}"
            )
        tables[(caster_type, level)] = SlotTable(
            caster_type=caster_type, level=level, slots=tuple(slots)
        )
    return tables


def _starting_spells(
    directory: Path, classes: dict[str, ClassData], spells: dict[str, SpellData]
) -> dict[str, tuple[str, ...]]:
    starting: dict[str, tuple[str, ...]] = {}
    for row in _rows(_read_table(directory, "starting_spells.toml"), "starting_spells.toml"):
        where = f"starting_spells.toml class {row.get('class_id')!r}"
        class_id = _string(row, "class_id", where)
        if class_id in starting:
            raise RulesetError(f"duplicate starting-spells row for class {class_id!r}")
        class_data = classes.get(class_id)
        if class_data is None:
            raise RulesetError(
                f"{where} names class {class_id!r}, which classes.toml does not define"
            )
        if class_data.caster_type != "full":
            raise RulesetError(
                f"{where} names class {class_id!r}, which is not a caster"
            )
        cantrips = _spell_id_list(row, "cantrips", where)
        prepared = _spell_id_list(row, "prepared", where)
        for spell_id in cantrips:
            _validate_starting_spell(spell_id, class_id, spells, where, expect_level=0)
        for spell_id in prepared:
            _validate_starting_spell(spell_id, class_id, spells, where, expect_level=1)
        starting[class_id] = cantrips + prepared
    return starting


def _spell_id_list(row: dict[str, Any], key: str, where: str) -> tuple[str, ...]:
    value = row.get(key, ())
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item.strip() for item in value
    ):
        raise RulesetError(f"{where} {key} must be an array of spell ids")
    if len(set(value)) != len(value):
        raise RulesetError(f"{where} {key} entries must be unique")
    return tuple(value)


def _validate_starting_spell(
    spell_id: str,
    class_id: str,
    spells: dict[str, SpellData],
    where: str,
    expect_level: int,
) -> None:
    spell = spells.get(spell_id)
    if spell is None:
        raise RulesetError(
            f"{where} names spell {spell_id!r}, which spells.toml does not define"
        )
    if spell.is_deferred:
        raise RulesetError(
            f"{where} names spell {spell_id!r}, which is deferred and uncastable"
        )
    if class_id not in spell.classes:
        raise RulesetError(
            f"{where} names spell {spell_id!r}, which the {class_id!r} spell "
            f"list does not contain"
        )
    if expect_level == 0 and spell.level != 0:
        raise RulesetError(f"{where} names spell {spell_id!r}, which is not a cantrip")
    if expect_level == 1 and spell.level < 1:
        raise RulesetError(f"{where} names spell {spell_id!r}, which is a cantrip")


def _cross_validate_spell_classes(
    spells: dict[str, SpellData], classes: dict[str, ClassData]
) -> None:
    for spell in spells.values():
        for class_id in spell.classes:
            if class_id not in classes:
                raise RulesetError(
                    f"spell {spell.spell_id!r} names class {class_id!r}, which "
                    f"classes.toml does not define"
                )


def _spells(directory: Path) -> dict[str, SpellData]:
    document = _read_table(directory, "spells.toml")
    spells: dict[str, SpellData] = {}
    for row in _spell_rows(document, "spells.toml", "spell"):
        where = f"spells.toml spell {row.get('spell_id')!r}"
        spell_id = _string(row, "spell_id", where)
        if spell_id in spells:
            raise RulesetError(f"duplicate spell id {spell_id!r} in spells.toml")
        spells[spell_id] = _spell(row, where, spell_id)
    return spells


def _spell(row: dict[str, Any], where: str, spell_id: str) -> SpellData:
    level = _non_negative(row, "level", where, default=0)
    if level > MAX_SPELL_LEVEL:
        raise RulesetError(
            f"{where} level must be between 0 and {MAX_SPELL_LEVEL}, got {level}"
        )
    status = _optional_choice(row, "status", where, ["active", "deferred"], default="active")
    classes = _string_list(row, "classes", where)
    if status == "deferred":
        # Deferred rows validate identity only (R9 spec §3): they load cleanly
        # but are excluded from the castable registry.
        return SpellData(
            spell_id=spell_id,
            name=_string(row, "name", where),
            level=level,
            classes=classes,
            casting_time="",
            range_ft=0,
            aoe="",
            concentration=False,
            ritual=False,
            effect="",
            damage_die_count=0,
            damage_die_size=0,
            damage_type="",
            scaling="none",
            save_ability="",
            save_success="",
            condition="",
            duration_rounds=0,
            status=status,
            deferred_reason=_string(row, "deferred_reason", where),
        )
    die_count, die_size = _damage_dice(row, where, spell_id)
    aoe = _validate_aoe(_optional_string(row, "aoe", where), where)
    effect = _effect(row, where)
    concentration = _bool(row, "concentration", where)
    duration_rounds = _non_negative(row, "duration_rounds", where, default=0)
    until_turn_start = _bool(row, "until_turn_start", where)
    scaling = _scaling(row, where, level)
    targets_count = _targets_count(row, where, effect, aoe)
    max_targets = _max_targets(row, where, effect, targets_count)
    (
        flat_heal,
        flat_heal_per_slot,
        heal_dice_bonus,
        heal_uses_caster_modifier,
        heal_to_max,
        heal_pool,
    ) = _heal_fields(row, where, effect, die_count, scaling, max_targets)
    ends_conditions = _ends_conditions(row, where, effect)
    revive_hp = _revive_fields(row, where, effect)
    range_ft = _non_negative(row, "range_ft", where, default=0)
    (
        teleport_range_ft,
        teleport_carries_ally,
        teleport_requires_sight,
    ) = _teleport_fields(row, where, effect)
    _teleport_shape(where, effect, aoe, concentration, duration_rounds)
    (
        temp_hp_die_count,
        temp_hp_die_size,
        temp_hp_bonus,
        temp_hp_per_slot,
        hp_bonus,
        hp_bonus_per_slot,
    ) = _vitality_fields(row, where, effect, range_ft, duration_rounds)
    _condition_restoration_shape(where, effect, concentration, scaling)
    _revive_shape(where, effect, concentration, scaling, duration_rounds)
    buff_kind = _buff_kind(row, where, spell_id, effect)
    buff_value = _buff_value(row, where, effect, buff_kind)
    buff_value_per_slot = _buff_value_per_slot(row, where, effect)
    choices = _choices(row, where, effect, buff_kind)
    _buff_duration(
        where, effect, concentration, duration_rounds, until_turn_start
    )
    _aoe_save_buff_shape(where, effect, aoe, concentration, duration_rounds)
    _telekinesis_shape(
        row,
        where,
        effect,
        range_ft,
        aoe,
        concentration,
        duration_rounds,
        targets_count,
    )
    _until_turn_start_shape(
        where, effect, concentration, duration_rounds, until_turn_start
    )
    casting_time = _casting_time(row, where)
    _reaction_shape(
        where,
        casting_time,
        effect,
        level,
        range_ft,
        duration_rounds,
    )
    repeat_save = _repeat_save(row, where, effect)
    (
        initial_condition,
        stage_fail_threshold,
        stage_success_threshold,
    ) = _staged_fields(row, where, effect, duration_rounds)
    return SpellData(
        spell_id=spell_id,
        name=_string(row, "name", where),
        level=level,
        classes=classes,
        casting_time=casting_time,
        range_ft=range_ft,
        aoe=aoe,
        concentration=concentration,
        ritual=_bool(row, "ritual", where),
        effect=effect,
        damage_die_count=die_count,
        damage_die_size=die_size,
        damage_bonus=_damage_bonus(row, where, spell_id),
        cover_bypass=_cover_bypass(row, where),
        damage_type=_damage_type(row, where, spell_id),
        scaling=scaling,
        save_ability=_save_ability(row, where, spell_id),
        save_success=_save_success(row, where, spell_id),
        condition=_condition(row, where, spell_id),
        duration_rounds=duration_rounds,
        targets_count=targets_count,
        flat_heal=flat_heal,
        flat_heal_per_slot=flat_heal_per_slot,
        heal_dice_bonus=heal_dice_bonus,
        heal_uses_caster_modifier=heal_uses_caster_modifier,
        heal_to_max=heal_to_max,
        heal_pool=heal_pool,
        max_targets=max_targets,
        ends_conditions=ends_conditions,
        revive_hp=revive_hp,
        temp_hp_die_count=temp_hp_die_count,
        temp_hp_die_size=temp_hp_die_size,
        temp_hp_bonus=temp_hp_bonus,
        temp_hp_per_slot=temp_hp_per_slot,
        hp_bonus=hp_bonus,
        hp_bonus_per_slot=hp_bonus_per_slot,
        buff_kind=buff_kind,
        buff_value=buff_value,
        buff_value_per_slot=buff_value_per_slot,
        choices=choices,
        initial_condition=initial_condition,
        stage_fail_threshold=stage_fail_threshold,
        stage_success_threshold=stage_success_threshold,
        repeat_save=repeat_save,
        until_turn_start=until_turn_start,
        teleport_range_ft=teleport_range_ft,
        teleport_carries_ally=teleport_carries_ally,
        teleport_requires_sight=teleport_requires_sight,
        status=status,
    )


def _buff_kind(
    row: dict[str, Any], where: str, spell_id: str, effect: str
) -> str:
    """Closed effect kind (effect-modifier-layer design §2).

    ``buff_kind`` must name a key of ``EFFECT_KINDS`` on buff rows; every
    buff row except the legacy d4 bless row must declare one. Non-buff rows
    must leave it empty.
    """
    value = _optional_string(row, "buff_kind", where)
    if effect not in {"buff", "save_buff", "aoe_save_buff"}:
        if value:
            raise RulesetError(
                f"{where} buff_kind is only valid on buff rows, "
                f"got effect {effect!r}"
            )
        return ""
    if not value:
        if spell_id == "bless" and effect == "buff":
            # Bless keeps its dedicated 1d4 path (R9 9b), not a numeric buff.
            return ""
        raise RulesetError(f"{where} {effect} row requires a buff_kind")
    if value not in EFFECT_KINDS:
        raise RulesetError(
            f"{where} buff_kind must be one of {sorted(EFFECT_KINDS)}, "
            f"got {value!r}"
        )
    return value


def _buff_value(
    row: dict[str, Any], where: str, effect: str, buff_kind: str
) -> int:
    value = _non_negative(row, "buff_value", where, default=0)
    if effect not in {"buff", "save_buff", "aoe_save_buff"}:
        if value != 0:
            raise RulesetError(
                f"{where} buff_value is only valid on buff rows, "
                f"got effect {effect!r}"
            )
        return 0
    if buff_kind == "haste" and value != 0:
        raise RulesetError(
            f"{where} buff_value must be 0 for buff_kind 'haste', "
            f"got {value}"
        )
    if buff_kind == "mirror_image" and value < 1:
        raise RulesetError(
            f"{where} buff_value must be >= 1 for buff_kind 'mirror_image', "
            f"got {value}"
        )
    if buff_kind == "dragons_breath" and value < 1:
        raise RulesetError(
            f"{where} buff_value must be >= 1 for buff_kind 'dragons_breath' "
            f"(base scaling dice count), got {value}"
        )
    return value


def _teleport_fields(
    row: dict[str, Any], where: str, effect: str
) -> tuple[int, bool, bool]:
    """Teleport fields (mobility row 36 design §3): teleport rows only.

    ``teleport_range_ft`` must be >= 1 and every other effect rejects its
    presence; the two booleans are rejected by key presence on every other
    effect and default to no-carried-ally / sight-required on teleport rows.
    """
    if effect != "teleport":
        if "teleport_range_ft" in row:
            raise RulesetError(
                f"{where} teleport_range_ft is only valid on teleport rows, "
                f"got effect {effect!r}"
            )
        for key in ("teleport_carries_ally", "teleport_requires_sight"):
            if key in row:
                raise RulesetError(
                    f"{where} {key} is only valid on teleport rows, "
                    f"got effect {effect!r}"
                )
        return 0, False, True
    teleport_range_ft = _non_negative(row, "teleport_range_ft", where, default=0)
    if teleport_range_ft < 1:
        raise RulesetError(
            f"{where} teleport row requires teleport_range_ft >= 1, "
            f"got {teleport_range_ft}"
        )
    carries = _bool(row, "teleport_carries_ally", where)
    requires_sight = (
        _bool(row, "teleport_requires_sight", where)
        if "teleport_requires_sight" in row
        else True
    )
    return teleport_range_ft, carries, requires_sight


def _teleport_shape(
    where: str,
    effect: str,
    aoe: str,
    concentration: bool,
    duration_rounds: int,
) -> None:
    """Teleport rows are instantaneous, non-concentrated, non-area spells."""
    if effect != "teleport":
        return
    if aoe:
        raise RulesetError(
            f"{where} teleport row requires an empty aoe, got {aoe!r}"
        )
    if concentration:
        raise RulesetError(
            f"{where} teleport row requires concentration = false"
        )
    if duration_rounds != 0:
        raise RulesetError(
            f"{where} teleport row requires duration_rounds = 0, "
            f"got {duration_rounds}"
        )


def _buff_value_per_slot(row: dict[str, Any], where: str, effect: str) -> int:
    """Per-slot buff scaling (mobility row 36): non-negative, buff rows only."""
    if "buff_value_per_slot" not in row:
        return 0
    value = _non_negative(row, "buff_value_per_slot", where, default=0)
    if effect not in {"buff", "save_buff", "aoe_save_buff"}:
        raise RulesetError(
            f"{where} buff_value_per_slot is only valid on buff rows, "
            f"got effect {effect!r}"
        )
    return value


def _choices(
    row: dict[str, Any], where: str, effect: str, buff_kind: str
) -> tuple[str, ...]:
    """Closed per-spell choice values (effect-modifier-layer design §4).

    A choice-bearing buff kind (``CHOICE_KINDS``) requires a non-empty,
    duplicate-free list of values drawn from its closed set; every other row
    leaves ``choices`` empty.
    """
    raw = row.get("choices", [])
    if not isinstance(raw, list) or not all(
        isinstance(choice, str) and choice.strip() for choice in raw
    ):
        raise RulesetError(
            f"{where} choices must be an array of non-empty strings"
        )
    if len(set(raw)) != len(raw):
        raise RulesetError(f"{where} choices must not repeat")
    choices = tuple(raw)
    if effect in {"buff", "save_buff"} and buff_kind in CHOICE_KINDS:
        if not choices:
            raise RulesetError(
                f"{where} buff_kind {buff_kind!r} requires a non-empty choices list"
            )
        allowed = set(CHOICE_KINDS[buff_kind])
        invalid = [choice for choice in choices if choice not in allowed]
        if invalid:
            raise RulesetError(
                f"{where} choices must be drawn from {sorted(allowed)} for "
                f"buff_kind {buff_kind!r}, got {invalid!r}"
            )
        return choices
    if choices:
        raise RulesetError(
            f"{where} choices are only valid on a choice-bearing buff_kind, "
            f"got effect {effect!r} buff_kind {buff_kind!r}"
        )
    return ()


def _buff_duration(
    where: str,
    effect: str,
    concentration: bool,
    duration_rounds: int,
    until_turn_start: bool,
) -> None:
    if (
        effect in {"buff", "save_buff"}
        and not concentration
        and duration_rounds == 0
        and not until_turn_start
    ):
        raise RulesetError(
            f"{where} buff row requires duration_rounds > 0, "
            f"concentration = true or until_turn_start = true"
        )


def _aoe_save_buff_shape(
    where: str,
    effect: str,
    aoe: str,
    concentration: bool,
    duration_rounds: int,
) -> None:
    """aoe_save_buff rows (mobility row 36): area, concentration, duration."""
    if effect != "aoe_save_buff":
        return
    if not aoe:
        raise RulesetError(
            f"{where} aoe_save_buff row requires a non-empty aoe"
        )
    if not concentration:
        raise RulesetError(
            f"{where} aoe_save_buff row requires concentration = true"
        )
    if duration_rounds < 1:
        raise RulesetError(
            f"{where} aoe_save_buff row requires duration_rounds >= 1, "
            f"got {duration_rounds}"
        )


def _telekinesis_shape(
    row: dict[str, Any],
    where: str,
    effect: str,
    range_ft: int,
    aoe: str,
    concentration: bool,
    duration_rounds: int,
    targets_count: int,
) -> None:
    """Telekinesis rows (mobility row 36): STR save, range, concentration."""
    if effect != "telekinesis":
        return
    if range_ft < 1:
        raise RulesetError(
            f"{where} telekinesis row requires range_ft >= 1, got {range_ft}"
        )
    if aoe:
        raise RulesetError(
            f"{where} telekinesis row requires an empty aoe, got {aoe!r}"
        )
    if not concentration:
        raise RulesetError(
            f"{where} telekinesis row requires concentration = true"
        )
    if duration_rounds < 1:
        raise RulesetError(
            f"{where} telekinesis row requires duration_rounds >= 1, "
            f"got {duration_rounds}"
        )
    save_ability = _optional_string(row, "save_ability", where)
    if save_ability != "str":
        raise RulesetError(
            f"{where} telekinesis row requires save_ability = 'str', "
            f"got {save_ability!r}"
        )
    save_success = _optional_string(row, "save_success", where)
    if save_success != "none":
        raise RulesetError(
            f"{where} telekinesis row requires save_success = 'none', "
            f"got {save_success!r}"
        )
    if targets_count != 1:
        raise RulesetError(
            f"{where} telekinesis row requires targets_count = 1, "
            f"got {targets_count}"
        )


def _until_turn_start_shape(
    where: str,
    effect: str,
    concentration: bool,
    duration_rounds: int,
    until_turn_start: bool,
) -> None:
    """until_turn_start is only legal on a non-concentration zero-round buff."""
    if not until_turn_start:
        return
    if effect != "buff":
        raise RulesetError(
            f"{where} until_turn_start is only valid on buff rows, "
            f"got effect {effect!r}"
        )
    if concentration:
        raise RulesetError(
            f"{where} until_turn_start requires concentration = false"
        )
    if duration_rounds != 0:
        raise RulesetError(
            f"{where} until_turn_start requires duration_rounds = 0, "
            f"got {duration_rounds}"
        )


def _reaction_shape(
    where: str,
    casting_time: str,
    effect: str,
    level: int,
    range_ft: int,
    duration_rounds: int,
) -> None:
    """Reaction-cast spell shapes (reaction-economy design §3.2)."""
    if casting_time == "reaction" and effect not in _REACTION_EFFECTS:
        raise RulesetError(
            f"{where} reaction casting_time requires effect in "
            f"{sorted(_REACTION_EFFECTS)}, got {effect!r}"
        )
    if effect in {"counter_spell", "slow_fall"} and casting_time != "reaction":
        raise RulesetError(
            f"{where} effect {effect!r} requires casting_time = 'reaction'"
        )
    if effect == "counter_spell":
        if level != 3:
            raise RulesetError(
                f"{where} counter_spell requires level 3, got {level}"
            )
        if range_ft != 60:
            raise RulesetError(
                f"{where} counter_spell requires range_ft 60, got {range_ft}"
            )
        if duration_rounds != 0:
            raise RulesetError(
                f"{where} counter_spell requires duration_rounds = 0, "
                f"got {duration_rounds}"
            )
    if effect == "slow_fall" and duration_rounds < 1:
        raise RulesetError(
            f"{where} slow_fall requires duration_rounds >= 1, got "
            f"{duration_rounds}"
        )


def _repeat_save(row: dict[str, Any], where: str, effect: str) -> bool:
    """End-of-turn repeat save flag (effect-modifier-layer design §4).

    Only ``save_buff`` rows may carry ``repeat_save = true`` (the engine
    stores the save ability/DC on the applied effect and rolls a fresh save
    at the target's turn end).
    """
    value = _bool(row, "repeat_save", where)
    if value and effect != "save_buff":
        raise RulesetError(
            f"{where} repeat_save is only valid on save_buff rows, "
            f"got effect {effect!r}"
        )
    return value


def _staged_fields(
    row: dict[str, Any], where: str, effect: str, duration_rounds: int
) -> tuple[str, int, int]:
    """Staged-save condition fields (petrified-condition spec §6).

    ``staged_condition`` rows require a condition and a distinct
    initial_condition (both valid ConditionType values), positive stage
    thresholds and a positive duration; every other effect rejects non-empty
    staged fields.
    """
    initial = _optional_string(row, "initial_condition", where)
    fail_threshold = _non_negative(
        row, "stage_fail_threshold", where, default=0
    )
    success_threshold = _non_negative(
        row, "stage_success_threshold", where, default=0
    )
    if effect != "staged_condition":
        if initial:
            raise RulesetError(
                f"{where} initial_condition is only valid on staged_condition "
                f"rows, got effect {effect!r}"
            )
        if fail_threshold != 0 or success_threshold != 0:
            raise RulesetError(
                f"{where} stage thresholds are only valid on staged_condition "
                f"rows, got effect {effect!r}"
            )
        return "", 0, 0
    condition = _optional_string(row, "condition", where)
    if not condition:
        raise RulesetError(f"{where} staged_condition requires a condition")
    if not initial:
        raise RulesetError(
            f"{where} staged_condition requires an initial_condition"
        )
    for key, value in (("condition", condition), ("initial_condition", initial)):
        try:
            ConditionType(value)
        except ValueError as error:
            raise RulesetError(
                f"{where} {key} must be a known condition type, got {value!r}"
            ) from error
    if condition == initial:
        raise RulesetError(
            f"{where} staged_condition condition and initial_condition must "
            f"be distinct, got {condition!r}"
        )
    if fail_threshold < 1:
        raise RulesetError(
            f"{where} stage_fail_threshold must be >= 1, got {fail_threshold}"
        )
    if success_threshold < 1:
        raise RulesetError(
            f"{where} stage_success_threshold must be >= 1, got "
            f"{success_threshold}"
        )
    if duration_rounds < 1:
        raise RulesetError(
            f"{where} staged_condition requires duration_rounds >= 1, got "
            f"{duration_rounds}"
        )
    return initial, fail_threshold, success_threshold


def _targets_count(
    row: dict[str, Any], where: str, effect: str, aoe: str
) -> int:
    """Multi-target count (spell-vocabulary-growth Task 1).

    ``targets_count > 1`` is legal only on heal, spell_attack_damage, and
    save_damage rows whose ``aoe`` is empty; every other row defaults to 1.
    """
    value = row.get("targets_count", 1)
    if not isinstance(value, int) or isinstance(value, bool):
        raise RulesetError(f"{where} targets_count must be an int")
    if value < 1:
        raise RulesetError(
            f"{where} targets_count must be >= 1, got {value}"
        )
    if value > 1:
        if effect not in _MULTI_TARGET_EFFECTS:
            raise RulesetError(
                f"{where} targets_count > 1 is only valid on "
                f"{sorted(_MULTI_TARGET_EFFECTS)}, got effect {effect!r}"
            )
        if aoe:
            raise RulesetError(
                f"{where} targets_count > 1 requires an empty aoe, got {aoe!r}"
            )
    return value


def _max_targets(
    row: dict[str, Any], where: str, effect: str, targets_count: int
) -> int:
    """Variable-target count (restoration-life-effects design §3).

    Valid on heal and hp_bonus rows (-1 unbounded or >= 1 at most N) and on
    slow_fall rows (>= 1 required, reaction-economy §3.2). When set, the
    fixed ``targets_count`` must stay 1.
    """
    value = row.get("max_targets", 0)
    if not isinstance(value, int) or isinstance(value, bool):
        raise RulesetError(f"{where} max_targets must be an int")
    if value < -1:
        raise RulesetError(
            f"{where} max_targets must be -1 or >= 1, got {value}"
        )
    if effect == "slow_fall":
        if value < 1:
            raise RulesetError(
                f"{where} slow_fall requires max_targets >= 1, got {value}"
            )
        if targets_count != 1:
            raise RulesetError(
                f"{where} max_targets requires targets_count == 1, got "
                f"{targets_count}"
            )
        return value
    if value == 0:
        return 0
    if effect not in {"heal", "hp_bonus"}:
        raise RulesetError(
            f"{where} max_targets is only valid on heal and hp_bonus rows, "
            f"got effect {effect!r}"
        )
    if targets_count != 1:
        raise RulesetError(
            f"{where} max_targets requires targets_count == 1, got {targets_count}"
        )
    return value


def _heal_fields(
    row: dict[str, Any],
    where: str,
    effect: str,
    die_count: int,
    scaling: str,
    max_targets: int,
) -> tuple[int, int, int, bool, bool, int]:
    """Extended heal fields (restoration-life-effects design §3).

    A heal row declares exactly one healing source: dice, ``flat_heal > 0``,
    ``heal_pool > 0`` or ``heal_to_max = true``. Every field is rejected on
    effects that do not own it.
    """
    flat_heal = _non_negative(row, "flat_heal", where, default=0)
    flat_heal_per_slot = _non_negative(row, "flat_heal_per_slot", where, default=0)
    heal_dice_bonus = _non_negative(row, "heal_dice_bonus", where, default=0)
    heal_pool = _non_negative(row, "heal_pool", where, default=0)
    heal_to_max = _bool(row, "heal_to_max", where)
    if "heal_uses_caster_modifier" in row:
        heal_uses_caster_modifier = row["heal_uses_caster_modifier"]
        if not isinstance(heal_uses_caster_modifier, bool):
            raise RulesetError(
                f"{where} heal_uses_caster_modifier must be a boolean"
            )
    else:
        heal_uses_caster_modifier = True
    if effect != "heal":
        for key, value in (
            ("flat_heal", flat_heal),
            ("flat_heal_per_slot", flat_heal_per_slot),
            ("heal_dice_bonus", heal_dice_bonus),
            ("heal_pool", heal_pool),
            ("heal_to_max", heal_to_max),
        ):
            if value:
                raise RulesetError(
                    f"{where} {key} is only valid on heal rows, "
                    f"got effect {effect!r}"
                )
        if "heal_uses_caster_modifier" in row:
            raise RulesetError(
                f"{where} heal_uses_caster_modifier is only valid on heal "
                f"rows, got effect {effect!r}"
            )
        return 0, 0, 0, True, False, 0
    dice = die_count >= 1
    sources = sum((dice, flat_heal > 0, heal_pool > 0, heal_to_max))
    if sources != 1:
        raise RulesetError(
            f"{where} heal row must declare exactly one healing source "
            f"(dice, flat_heal, heal_pool or heal_to_max), got {sources}"
        )
    if flat_heal_per_slot and not flat_heal:
        raise RulesetError(
            f"{where} flat_heal_per_slot requires flat_heal > 0"
        )
    if heal_dice_bonus and not dice:
        raise RulesetError(f"{where} heal_dice_bonus requires healing dice")
    if heal_pool and max_targets == 0:
        raise RulesetError(f"{where} heal_pool requires max_targets != 0")
    if not dice:
        if scaling != "none":
            raise RulesetError(
                f"{where} non-dice heal rows require scaling = 'none', "
                f"got {scaling!r}"
            )
        if "heal_uses_caster_modifier" in row:
            raise RulesetError(
                f"{where} heal_uses_caster_modifier is only valid on dice "
                f"heal rows"
            )
    return (
        flat_heal,
        flat_heal_per_slot,
        heal_dice_bonus,
        heal_uses_caster_modifier,
        heal_to_max,
        heal_pool,
    )


def _ends_conditions(
    row: dict[str, Any], where: str, effect: str
) -> tuple[str, ...]:
    """Closed condition-ending list (restoration-life-effects design §3)."""
    raw = row.get("ends_conditions", [])
    if not isinstance(raw, list) or not all(
        isinstance(item, str) and item.strip() for item in raw
    ):
        raise RulesetError(
            f"{where} ends_conditions must be an array of non-empty strings"
        )
    if len(set(raw)) != len(raw):
        raise RulesetError(f"{where} ends_conditions entries must be unique")
    for item in raw:
        try:
            ConditionType(item)
        except ValueError as error:
            raise RulesetError(
                f"{where} ends_conditions must be known condition types, "
                f"got {item!r}"
            ) from error
    if raw and effect not in {"heal", "restore_condition", "revive"}:
        raise RulesetError(
            f"{where} ends_conditions is only valid on heal, restore_condition "
            f"and revive rows, got effect {effect!r}"
        )
    if effect == "restore_condition" and not raw:
        raise RulesetError(
            f"{where} restore_condition requires a non-empty ends_conditions "
            f"list"
        )
    return tuple(raw)


def _revive_fields(row: dict[str, Any], where: str, effect: str) -> int:
    """Revival hit points (restoration-life-effects design §3).

    Valid only on revive rows; 0 restores the target's hit point maximum.
    """
    if effect != "revive":
        if "revive_hp" in row:
            raise RulesetError(
                f"{where} revive_hp is only valid on revive rows, "
                f"got effect {effect!r}"
            )
        return 0
    return _non_negative(row, "revive_hp", where, default=0)


def _revive_shape(
    where: str,
    effect: str,
    concentration: bool,
    scaling: str,
    duration_rounds: int,
) -> None:
    """Stabilization/revival rows are instantaneous and non-concentration."""
    if effect not in {"stabilize", "revive"}:
        return
    if concentration:
        raise RulesetError(
            f"{where} {effect} row requires concentration = false"
        )
    if duration_rounds != 0:
        raise RulesetError(
            f"{where} {effect} row requires duration_rounds = 0, "
            f"got {duration_rounds}"
        )
    if effect == "revive" and scaling != "none":
        raise RulesetError(
            f"{where} revive row requires scaling = 'none', got {scaling!r}"
        )


def _vitality_fields(
    row: dict[str, Any],
    where: str,
    effect: str,
    range_ft: int,
    duration_rounds: int,
) -> tuple[int, int, int, int, int, int]:
    """Temporary-HP and max-HP bonus fields (restoration-life-effects §3).

    ``temp_hp`` is a self-cast range-0 row with at least one positive
    source (dice, flat bonus or per-slot scaling); ``hp_bonus`` is a
    targeted, duration-scoped maximum-HP bonus. Every field is rejected on
    an effect that does not own it.
    """
    temp_hp_die_count = _non_negative(
        row, "temp_hp_die_count", where, default=0
    )
    temp_hp_die_size = _non_negative(row, "temp_hp_die_size", where, default=0)
    temp_hp_bonus = _non_negative(row, "temp_hp_bonus", where, default=0)
    temp_hp_per_slot = _non_negative(row, "temp_hp_per_slot", where, default=0)
    hp_bonus = _non_negative(row, "hp_bonus", where, default=0)
    hp_bonus_per_slot = _non_negative(row, "hp_bonus_per_slot", where, default=0)
    if effect != "temp_hp":
        for key, value in (
            ("temp_hp_die_count", temp_hp_die_count),
            ("temp_hp_die_size", temp_hp_die_size),
            ("temp_hp_bonus", temp_hp_bonus),
            ("temp_hp_per_slot", temp_hp_per_slot),
        ):
            if value:
                raise RulesetError(
                    f"{where} {key} is only valid on temp_hp rows, "
                    f"got effect {effect!r}"
                )
    if effect != "hp_bonus":
        for key, value in (
            ("hp_bonus", hp_bonus),
            ("hp_bonus_per_slot", hp_bonus_per_slot),
        ):
            if value:
                raise RulesetError(
                    f"{where} {key} is only valid on hp_bonus rows, "
                    f"got effect {effect!r}"
                )
    if effect == "temp_hp":
        if temp_hp_die_count > 0:
            if temp_hp_die_size not in DIE_SIZES:
                raise RulesetError(
                    f"{where} temp_hp_die_size must be one of {DIE_SIZES}, "
                    f"got d{temp_hp_die_size}"
                )
        elif temp_hp_die_size != 0:
            raise RulesetError(
                f"{where} temp_hp_die_size must be 0 when temp_hp_die_count "
                f"is 0, got {temp_hp_die_size}"
            )
        if not (
            temp_hp_die_count > 0 or temp_hp_bonus > 0 or temp_hp_per_slot > 0
        ):
            raise RulesetError(
                f"{where} temp_hp row needs at least one positive source "
                f"(dice, temp_hp_bonus or temp_hp_per_slot)"
            )
        if range_ft != 0:
            raise RulesetError(
                f"{where} temp_hp row requires range_ft = 0 (self-cast), "
                f"got {range_ft}"
            )
    if effect == "hp_bonus":
        if hp_bonus < 1:
            raise RulesetError(
                f"{where} hp_bonus row requires hp_bonus >= 1, got {hp_bonus}"
            )
        if duration_rounds < 1:
            raise RulesetError(
                f"{where} hp_bonus row requires duration_rounds >= 1, got "
                f"{duration_rounds}"
            )
    return (
        temp_hp_die_count,
        temp_hp_die_size,
        temp_hp_bonus,
        temp_hp_per_slot,
        hp_bonus,
        hp_bonus_per_slot,
    )


def _condition_restoration_shape(
    where: str, effect: str, concentration: bool, scaling: str
) -> None:
    """Instantaneous condition-restoration rows carry no concentration/scaling."""
    if effect not in {"restore_condition", "remove_curse"}:
        return
    if concentration:
        raise RulesetError(
            f"{where} {effect} row requires concentration = false"
        )
    if scaling != "none":
        raise RulesetError(
            f"{where} {effect} row requires scaling = 'none', got {scaling!r}"
        )


def _row_effect(row: dict[str, Any]) -> str:
    effect = row.get("effect", "")
    if not isinstance(effect, str):
        raise RulesetError(
            f"spells.toml spell {row.get('spell_id')!r} effect must be a string"
        )
    return effect


def _optional_string(row: dict[str, Any], key: str, where: str) -> str:
    value = row.get(key, "")
    if not isinstance(value, str):
        raise RulesetError(f"{where} {key} must be a string")
    return value


def _bool(row: dict[str, Any], key: str, where: str) -> bool:
    value = row.get(key, False)
    if not isinstance(value, bool):
        raise RulesetError(f"{where} {key} must be a boolean")
    return value


def _casting_time(row: dict[str, Any], where: str) -> str:
    value = _optional_string(row, "casting_time", where)
    if value not in CASTING_TIMES:
        raise RulesetError(
            f"{where} casting_time must be one of {sorted(CASTING_TIMES)}, "
            f"got {value!r}"
        )
    return value


def _effect(row: dict[str, Any], where: str) -> str:
    value = _optional_string(row, "effect", where)
    if value not in SPELL_EFFECTS:
        raise RulesetError(
            f"{where} effect must be one of {sorted(SPELL_EFFECTS)}, got {value!r}"
        )
    return value


def _scaling(row: dict[str, Any], where: str, level: int) -> str:
    value = _optional_string(row, "scaling", where)
    if not value:
        value = "cantrip" if level == 0 else "none"
    if value not in SPELL_SCALING:
        raise RulesetError(
            f"{where} scaling must be one of {sorted(SPELL_SCALING)}, got {value!r}"
        )
    if level == 0 and value != "cantrip":
        raise RulesetError(f"{where} cantrips never scale, got scaling {value!r}")
    if level > 0 and value == "cantrip":
        raise RulesetError(f"{where} scaling 'cantrip' is only legal at level 0")
    return value


def _damage_dice(row: dict[str, Any], where: str, spell_id: str) -> tuple[int, int]:
    count = _non_negative(row, "damage_die_count", where, default=0)
    size = _non_negative(row, "damage_die_size", where, default=0)
    if _row_effect(row) == "weapon_attack":
        # Effect-modifier-layer design §6: the weapon supplies the damage
        # dice; the row only carries the cantrip scaling die size.
        if count != 0:
            raise RulesetError(
                f"{where} damage_die_count must be 0 on a weapon_attack row, "
                f"got {count}"
            )
        if size not in DIE_SIZES:
            raise RulesetError(
                f"{where} damage_die_size must be one of {DIE_SIZES}, got d{size}"
            )
    elif _row_effect(row) == "heal":
        # Restoration-life-effects design §3: a heal row declares either
        # healing dice or a non-dice source (flat/pool/to-max); the source
        # check itself runs in _heal_fields.
        if count == 0 and size == 0:
            pass
        elif count >= 1 and size in DIE_SIZES:
            pass
        elif count >= 1:
            raise RulesetError(
                f"{where} damage_die_size must be one of {DIE_SIZES}, got d{size}"
            )
        else:
            raise RulesetError(
                f"{where} damage dice must be 0 for a non-dice heal row"
            )
    elif _row_effect(row) in _DICE_EFFECTS and not _condition_only_aoe(row):
        if count < 1:
            raise RulesetError(f"{where} damage_die_count must be >= 1, got {count}")
        if size not in DIE_SIZES:
            raise RulesetError(
                f"{where} damage_die_size must be one of {DIE_SIZES}, got d{size}"
            )
    elif count != 0 or size != 0:
        raise RulesetError(
            f"{where} damage dice must be 0 for a non-damage effect"
        )
    return count, size


def _cover_bypass(row: dict[str, Any], where: str) -> bool:
    """SRD 5.2 cover rider: valid only on the save-damage effects."""
    value = _bool(row, "cover_bypass", where) if "cover_bypass" in row else False
    if value and _row_effect(row) not in {"save_damage", "aoe_save_damage"}:
        raise RulesetError(
            f"{where} cover_bypass is only valid on save_damage/aoe_save_damage"
        )
    return value


def _damage_bonus(row: dict[str, Any], where: str, spell_id: str) -> int:
    bonus = _non_negative(row, "damage_bonus", where, default=0)
    if _row_effect(row) not in _DAMAGE_EFFECTS and bonus != 0:
        raise RulesetError(f"{where} damage_bonus must be 0 for a non-damage effect")
    if _condition_only_aoe(row) and bonus != 0:
        raise RulesetError(f"{where} damage_bonus must be 0 without damage dice")
    return bonus


def _damage_type(row: dict[str, Any], where: str, spell_id: str) -> str:
    value = _optional_string(row, "damage_type", where)
    if _row_effect(row) == "weapon_attack":
        if value not in DAMAGE_TYPES:
            raise RulesetError(
                f"{where} damage_type must be one of {sorted(DAMAGE_TYPES)}, "
                f"got {value!r}"
            )
        return value
    if _row_effect(row) == "heal":
        count = _non_negative(row, "damage_die_count", where, default=0)
        if count >= 1:
            if not value:
                raise RulesetError(
                    f"{where} damage_type must be a non-empty string"
                )
        elif value:
            raise RulesetError(
                f"{where} damage_type must be empty for a non-dice heal row"
            )
        return value
    if _condition_only_aoe(row):
        if value:
            raise RulesetError(f"{where} damage_type must be empty without damage dice")
    elif _row_effect(row) in _DICE_EFFECTS and not value:
        raise RulesetError(f"{where} damage_type must be a non-empty string")
    if _row_effect(row) not in _DICE_EFFECTS and value:
        raise RulesetError(f"{where} damage_type must be empty for a non-damage effect")
    return value


def _save_ability(row: dict[str, Any], where: str, spell_id: str) -> str:
    value = _optional_string(row, "save_ability", where)
    effect = _row_effect(row)
    if effect in _SAVE_EFFECTS:
        if value not in SPELL_SAVE_ABILITIES:
            raise RulesetError(
                f"{where} save_ability must be one of "
                f"{sorted(SPELL_SAVE_ABILITIES)}, got {value!r}"
            )
    elif effect == "spell_attack_damage":
        # Deviation-closures C3b: the post-hit condition rider may name its
        # save ability; pairing with `condition` is checked in `_condition`.
        if value and value not in SPELL_SAVE_ABILITIES:
            raise RulesetError(
                f"{where} save_ability must be one of "
                f"{sorted(SPELL_SAVE_ABILITIES)}, got {value!r}"
            )
    elif value:
        raise RulesetError(f"{where} save_ability must be empty for effect {effect!r}")
    return value


def _save_success(row: dict[str, Any], where: str, spell_id: str) -> str:
    value = _optional_string(row, "save_success", where)
    effect = _row_effect(row)
    if effect == "save_buff":
        if value and value != "none":
            raise RulesetError(
                f"{where} save_success must be empty or 'none' for effect "
                f"{effect!r}"
            )
    elif effect == "aoe_save_buff":
        if value not in SAVE_SUCCESSES:
            raise RulesetError(
                f"{where} save_success must be one of {sorted(SAVE_SUCCESSES)} "
                f"for effect {effect!r}, got {value!r}"
            )
    elif effect in _SAVE_EFFECTS:
        if value and value not in SAVE_SUCCESSES:
            raise RulesetError(
                f"{where} save_success must be one of {sorted(SAVE_SUCCESSES)}, "
                f"got {value!r}"
            )
    elif value:
        raise RulesetError(f"{where} save_success must be empty for effect {effect!r}")
    return value


def _condition(row: dict[str, Any], where: str, spell_id: str) -> str:
    value = _optional_string(row, "condition", where)
    effect = _row_effect(row)
    if effect not in _CONDITION_EFFECTS and value:
        raise RulesetError(f"{where} condition must be empty for effect {effect!r}")
    if value and effect in _CONDITION_EFFECTS:
        try:
            ConditionType(value)
        except ValueError as error:
            raise RulesetError(
                f"{where} condition must be a known condition type, got {value!r}"
            ) from error
    if effect == "spell_attack_damage":
        # Deviation-closures C3b: the post-hit rider carries its save
        # ability and condition together, and never a save_success (the
        # rider is condition-or-nothing, never half damage).
        save = _optional_string(row, "save_ability", where)
        if bool(value) != bool(save):
            raise RulesetError(
                f"{where} condition and save_ability must be set together "
                f"on a spell_attack_damage row"
            )
    return value


def spell_coverage(ruleset: TomlRuleset) -> tuple[int, int]:
    """(active, deferred) spell counts for the R10 conformance report (R9 9d).

    Counts over the whole loaded registry — the SRD 5.2 wizard/cleric list is
    the only spell data shipped, so the two counts sum to the registry size.
    """
    active = sum(1 for spell in ruleset._spells.values() if not spell.is_deferred)
    return active, len(ruleset._spells) - active


def load_ruleset(directory: Path) -> TomlRuleset:
    """Load and cross-validate one ruleset directory (R2 spec §2, R9 §2)."""
    if not directory.is_dir():
        raise RulesetError(f"no ruleset directory at {directory}")
    ruleset_document = _read_table(directory, "ruleset.toml")
    ruleset_id = _string(ruleset_document, "id", "ruleset.toml")
    grid = ruleset_document.get("grid")
    if not isinstance(grid, dict):
        raise RulesetError("ruleset.toml must carry a [grid] table")
    diagonal_rule = _string(grid, "diagonal_rule", "ruleset.toml [grid]")
    if diagonal_rule not in _DIAGONAL_RULES:
        raise RulesetError(
            f"ruleset.toml [grid] diagonal_rule must be one of "
            f"{sorted(_DIAGONAL_RULES)}, got {diagonal_rule!r}"
        )
    # Spells and classes load before the combat data: R9 data errors must
    # surface first, and starting_spells cross-validates against both.
    spells = _spells(directory)
    slot_tables = _slot_tables(directory)
    classes = _classes(directory)
    _cross_validate_spell_classes(spells, classes)
    starting_spells = _starting_spells(directory, classes, spells)
    weapons = _weapons(directory)
    armor = _armor(directory)
    statblocks = _statblocks(directory, weapons)
    return TomlRuleset(
        _id=ruleset_id,
        _diagonal_rule=diagonal_rule,
        _weapons=weapons,
        _armor=armor,
        _statblocks=statblocks,
        _classes=classes,
        _spells=spells,
        _slot_tables=slot_tables,
        _starting_spells=starting_spells,
    )
