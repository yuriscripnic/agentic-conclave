"""Spell math: save DC, attack bonus, upcast scaling, slot totals (R9 spec §4-§5)."""

from pathlib import Path

import pytest

from domain.common.errors import ValidationError
from domain.rules.progression import MAX_LEVEL
from domain.rules.ruleset import Ruleset
from domain.rules.spells import (
    SlotTable,
    SpellData,
    slot_totals,
    spell_attack_bonus,
    spell_damage_dice,
    spell_save_dc,
)
from infrastructure.rules.loader import load_ruleset

_RULES_DIR = (
    Path(__file__).resolve().parents[2] / "data" / "rules" / "dnd5e-srd-5.2"
)


@pytest.fixture(scope="module")
def ruleset() -> Ruleset:
    return load_ruleset(_RULES_DIR)


def _spell(spell_id: str) -> SpellData:
    """Minimal SRD-shaped spell rows matching data/rules spells.toml values."""
    if spell_id == "fire_bolt":
        return SpellData(
            spell_id="fire_bolt",
            name="Fire Bolt",
            level=0,
            classes=("wizard",),
            casting_time="action",
            range_ft=120,
            aoe="",
            concentration=False,
            ritual=False,
            effect="spell_attack_damage",
            damage_die_count=1,
            damage_die_size=10,
            damage_type="fire",
            scaling="cantrip",
            save_ability="",
            save_success="",
            condition="",
            duration_rounds=0,
            status="active",
        )
    if spell_id == "fireball":
        return SpellData(
            spell_id="fireball",
            name="Fireball",
            level=3,
            classes=("wizard",),
            casting_time="action",
            range_ft=150,
            aoe="sphere(20)",
            concentration=False,
            ritual=False,
            effect="aoe_save_damage",
            damage_die_count=8,
            damage_die_size=6,
            damage_type="fire",
            scaling="slot_level",
            save_ability="dex",
            save_success="half",
            condition="",
            duration_rounds=0,
            status="active",
        )
    if spell_id == "magic_missile":
        return SpellData(
            spell_id="magic_missile",
            name="Magic Missile",
            level=1,
            classes=("wizard",),
            casting_time="action",
            range_ft=120,
            aoe="",
            concentration=False,
            ritual=False,
            effect="auto_damage",
            damage_die_count=3,
            damage_die_size=4,
            damage_bonus=3,
            damage_type="force",
            scaling="none",
            save_ability="",
            save_success="",
            condition="",
            duration_rounds=0,
            status="active",
        )
    raise AssertionError(f"unknown test spell {spell_id!r}")


def test_dc_and_attack_bonus():
    assert spell_save_dc(3, 2) == 13
    assert spell_attack_bonus(3, 2) == 5


def test_fireball_scales_with_slot():
    assert spell_damage_dice(_spell("fire_bolt"), 1) == (1, 10)      # cantrip at caster level 1


@pytest.mark.parametrize(
    ("character_level", "expected_dice"),
    [(1, 1), (4, 1), (5, 2), (10, 2), (11, 3), (16, 3), (17, 4), (20, 4)],
)
def test_cantrip_tiers_match_srd(character_level: int, expected_dice: int) -> None:
    """SRD 5.2 cantrip scaling: damage dice step at character levels 5, 11, 17."""
    spell = _spell("fire_bolt")  # 1d10 cantrip
    assert spell_damage_dice(spell, 1, character_level=character_level) == (
        expected_dice,
        10,
    )
    assert spell_damage_dice(_spell("fireball"), 3) == (8, 6)
    assert spell_damage_dice(_spell("fireball"), 5) == (10, 6)       # +1d6 per level above 3


def test_slot_level_below_base_level_rejected():
    with pytest.raises(ValidationError):
        spell_damage_dice(_spell("fireball"), 2)  # base level 3


def test_none_scaling_never_scales():
    missile = _spell("magic_missile")
    assert spell_damage_dice(missile, 5) == (3, 4)


def test_negative_proficiency_rejected():
    with pytest.raises(ValidationError):
        spell_save_dc(3, -1)
    with pytest.raises(ValidationError):
        spell_attack_bonus(3, -1)


# --- slot_totals --------------------------------------------------------------


class _StubRuleset:
    """Minimal Ruleset stand-in returning one fixed table."""

    def slot_table(self, caster_type: str, level: int) -> SlotTable:
        return SlotTable(
            caster_type=caster_type, level=level, slots=(2, 0, 0, 0, 0, 0, 0, 0, 0)
        )


def test_slot_totals_below_level_one_are_all_zero():
    assert slot_totals("full", 0, _StubRuleset()) == (0, 0, 0, 0, 0, 0, 0, 0, 0)


def test_slot_totals_reads_the_slot_table():
    stub = _StubRuleset()
    assert slot_totals("full", 1, stub) == (2, 0, 0, 0, 0, 0, 0, 0, 0)


def test_slot_totals_matches_shipped_srd_tables(ruleset):
    assert slot_totals("full", 1, ruleset) == (2, 0, 0, 0, 0, 0, 0, 0, 0)
    assert slot_totals("full", 5, ruleset) == (4, 3, 2, 0, 0, 0, 0, 0, 0)
    assert slot_totals("full", 20, ruleset) == (4, 3, 3, 3, 3, 2, 2, 1, 1)


def test_slot_totals_above_max_level_rejected(ruleset):
    with pytest.raises(ValidationError):
        slot_totals("full", MAX_LEVEL + 1, ruleset)


def test_utility_mobility_rows_are_active_utility_data(ruleset) -> None:
    expected = {
        # spell_id: (level, range_ft, duration_rounds, ritual)
        "floating_disk": (1, 30, 600, True),
        "knock": (2, 60, 0, False),
        "rope_trick": (2, 5, 600, False),
    }
    for spell_id, (level, range_ft, duration_rounds, ritual) in expected.items():
        spell = ruleset.spell(spell_id)
        assert not spell.is_deferred and spell.status == "active", spell_id
        assert spell.effect == "utility", spell_id
        assert (spell.level, spell.range_ft, spell.duration_rounds) == (
            level,
            range_ft,
            duration_rounds,
        ), spell_id
        assert spell.ritual is ritual, spell_id
        assert spell.casting_time == "action", spell_id
        assert spell.classes == ("wizard",), spell_id
        assert spell.scaling == "none", spell_id
        assert spell.damage_die_count == 0 and spell.damage_die_size == 0
        assert spell.save_ability == "" and spell.condition == ""
