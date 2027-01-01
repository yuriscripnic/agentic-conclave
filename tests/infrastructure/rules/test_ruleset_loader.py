"""The loader validates strictly: malformed data fails at load, not mid-game."""

from pathlib import Path

import pytest

from domain.character.abilities import AbilityType
from domain.rules.errors import RulesetError, UnknownRuleEntry
from infrastructure.rules.loader import load_ruleset

SHIPPED = Path(__file__).resolve().parents[3] / "data/rules/dnd5e-srd-5.2"


def test_loads_the_shipped_ruleset() -> None:
    ruleset = load_ruleset(SHIPPED)
    assert ruleset.ruleset_id == "dnd5e-srd-5.2"
    assert ruleset.diagonal_rule == "5_10_5"


def test_shipped_weapons_resolve_to_domain_objects() -> None:
    ruleset = load_ruleset(SHIPPED)
    longsword = ruleset.weapon("longsword")
    assert longsword.damage_die_size == 8
    assert longsword.ability is AbilityType.STRENGTH
    scimitar = ruleset.weapon("scimitar")
    assert scimitar.ability is AbilityType.DEXTERITY


def test_shipped_statblocks_and_classes_resolve() -> None:
    ruleset = load_ruleset(SHIPPED)
    orc = ruleset.statblock("orc_brute")
    assert orc.max_hp == 15
    assert orc.weapon_id == "greataxe"
    fighter = ruleset.character_class("fighter")
    assert fighter.hit_die_size == 10


def test_loader_reads_optional_reach_and_defaults_to_five(tmp_path: Path) -> None:
    ruleset = load_ruleset(_minimal_ruleset(tmp_path))
    assert ruleset.weapon("club").reach_ft == 5

    nested = tmp_path / "reach"
    nested.mkdir()
    directory = _minimal_ruleset(
        nested,
        {
            "weapons.toml": (
                '[[weapon]]\nweapon_id = "club"\nname = "Club"\n'
                "damage_die_count = 1\ndamage_die_size = 4\n"
                'ability = "strength"\ndamage_type = "bludgeoning"\n'
                "range_ft = 5\nreach_ft = 10\n"
            )
        },
    )
    assert load_ruleset(directory).weapon("club").reach_ft == 10


@pytest.mark.parametrize("value", ["4", "true", '"10"'])
def test_loader_rejects_invalid_reach_ft(tmp_path: Path, value: str) -> None:
    directory = _minimal_ruleset(
        tmp_path,
        {
            "weapons.toml": (
                '[[weapon]]\nweapon_id = "club"\nname = "Club"\n'
                "damage_die_count = 1\ndamage_die_size = 4\n"
                'ability = "strength"\ndamage_type = "bludgeoning"\n'
                f"range_ft = 5\nreach_ft = {value}\n"
            )
        },
    )
    with pytest.raises(RulesetError, match="reach_ft"):
        load_ruleset(directory)


def test_unknown_ids_raise_unknown_rule_entry() -> None:
    ruleset = load_ruleset(SHIPPED)
    with pytest.raises(UnknownRuleEntry):
        ruleset.weapon("mace2")
    with pytest.raises(UnknownRuleEntry):
        ruleset.statblock("goblin-9")


def test_missing_directory_names_the_path() -> None:
    with pytest.raises(RulesetError, match="no-such-ruleset"):
        load_ruleset(Path("/tmp/rules-data/no-such-ruleset"))


def _write(tmp_path: Path, name: str, text: str) -> None:
    directory = tmp_path / "test-ruleset"
    directory.mkdir(exist_ok=True)
    (directory / name).write_text(text, encoding="utf-8")


def _minimal_ruleset(tmp_path: Path, overrides: dict[str, str] | None = None) -> Path:
    """A tiny valid ruleset; entries in `overrides` replace whole files."""
    files = {
        "ruleset.toml": 'id = "test"\nname = "Test"\n[grid]\ndiagonal_rule = "5_10_5"\n',
        "weapons.toml": (
            '[[weapon]]\nweapon_id = "club"\nname = "Club"\n'
            "damage_die_count = 1\ndamage_die_size = 4\nability = \"strength\"\n"
            'damage_type = "bludgeoning"\nrange_ft = 5\n'
        ),
        "classes.toml": (
            '[[class]]\nclass_id = "fighter"\nname = "Fighter"\nhit_die_size = 10\n'
        ),
        "statblocks.toml": (
            '[[statblock]]\nstatblock_id = "dummy"\nname = "Dummy"\nlevel = 1\n'
            "strength = 10\ndexterity = 10\nconstitution = 10\nintelligence = 10\n"
            "wisdom = 10\ncharisma = 10\narmor_class = 10\nspeed_ft = 30\n"
            'max_hp = 4\nweapon_id = "club"\n'
        ),
        # R9: spell data and starter lists are part of every ruleset; an empty
        # array is a legal minimal set.
        "spells.toml": "spell = []\nslot_table = []\n",
        "starting_spells.toml": "starting_spells = []\n",
        "armor.toml": (
            '[[armor]]\narmor_id = "leather"\nname = "Leather Armor"\n'
            'category = "light"\nbase_ac = 11\nweight_lbs = 10.0\n'
        ),
    }
    files.update(overrides or {})
    for name, text in files.items():
        _write(tmp_path, name, text)
    return tmp_path / "test-ruleset"


def test_missing_required_file_is_a_load_error(tmp_path: Path) -> None:
    directory = tmp_path / "test-ruleset"
    directory.mkdir()
    (directory / "ruleset.toml").write_text(
        'id = "test"\n[grid]\ndiagonal_rule = "5_10_5"\n', encoding="utf-8"
    )
    # R9: spells.toml is a required file like the rest.
    with pytest.raises(RulesetError, match="spells.toml"):
        load_ruleset(directory)
    (directory / "spells.toml").write_text("spell = []\nslot_table = []\n", encoding="utf-8")
    (directory / "starting_spells.toml").write_text("starting_spells = []\n", encoding="utf-8")
    (directory / "classes.toml").write_text(
        '[[class]]\nclass_id = "fighter"\nname = "Fighter"\nhit_die_size = 10\n',
        encoding="utf-8",
    )
    with pytest.raises(RulesetError, match="weapons.toml"):
        load_ruleset(directory)


def test_unknown_die_size_is_a_load_error(tmp_path: Path) -> None:
    directory = _minimal_ruleset(
        tmp_path,
        {
            "weapons.toml": '[[weapon]]\nweapon_id = "club"\nname = "Club"\n'
            "damage_die_count = 1\ndamage_die_size = 7\n"
            'ability = "strength"\ndamage_type = "bludgeoning"\n'
            "range_ft = 5\n"
        },
    )
    with pytest.raises(RulesetError, match="die size"):
        load_ruleset(directory)


def test_unknown_ability_is_a_load_error(tmp_path: Path) -> None:
    directory = _minimal_ruleset(
        tmp_path,
        {
            "weapons.toml": '[[weapon]]\nweapon_id = "club"\nname = "Club"\n'
            "damage_die_count = 1\ndamage_die_size = 4\n"
            'ability = "charisma2"\ndamage_type = "bludgeoning"\n'
            "range_ft = 5\n"
        },
    )
    with pytest.raises(RulesetError, match="ability"):
        load_ruleset(directory)


def test_dangling_statblock_weapon_fails_at_load(tmp_path: Path) -> None:
    directory = _minimal_ruleset(
        tmp_path,
        {
            "statblocks.toml": '[[statblock]]\nstatblock_id = "dummy"\nname = "Dummy"\n'
            "level = 1\nstrength = 10\ndexterity = 10\n"
            "constitution = 10\nintelligence = 10\nwisdom = 10\n"
            "charisma = 10\narmor_class = 10\nspeed_ft = 30\n"
            'max_hp = 4\nweapon_id = "greatclub"\n'
        },
    )
    with pytest.raises(RulesetError, match="dummy"):
        load_ruleset(directory)


def test_duplicate_weapon_id_is_a_load_error(tmp_path: Path) -> None:
    directory = _minimal_ruleset(
        tmp_path,
        {
            "weapons.toml": (
                '[[weapon]]\nweapon_id = "club"\nname = "Club"\n'
                "damage_die_count = 1\ndamage_die_size = 4\nability = \"strength\"\n"
                'damage_type = "bludgeoning"\nrange_ft = 5\n'
                '[[weapon]]\nweapon_id = "club"\nname = "Club II"\n'
                "damage_die_count = 1\ndamage_die_size = 6\nability = \"strength\"\n"
                'damage_type = "bludgeoning"\nrange_ft = 5\n'
            )
        },
    )
    with pytest.raises(RulesetError, match="duplicate"):
        load_ruleset(directory)


def test_loader_parses_armor_rows() -> None:
    ruleset = load_ruleset(SHIPPED)
    plate = ruleset.armor("plate")
    assert plate.category.value == "heavy"
    assert plate.base_ac == 18
    assert plate.dex_cap == 0
    assert plate.weight_lbs == 65.0
    studded = ruleset.armor("studded_leather")
    assert studded.dex_cap is None
    assert len(ruleset.armors()) == 13


def test_loader_rejects_duplicate_armor_id(tmp_path: Path) -> None:
    directory = _minimal_ruleset(
        tmp_path,
        {
            "armor.toml": (
                '[[armor]]\narmor_id = "leather"\nname = "Leather Armor"\n'
                'category = "light"\nbase_ac = 11\nweight_lbs = 10.0\n'
                '[[armor]]\narmor_id = "leather"\nname = "Leather II"\n'
                'category = "light"\nbase_ac = 12\nweight_lbs = 11.0\n'
            )
        },
    )
    with pytest.raises(RulesetError, match="armor.toml"):
        load_ruleset(directory)


def test_loader_rejects_unknown_armor_category(tmp_path: Path) -> None:
    directory = _minimal_ruleset(
        tmp_path,
        {
            "armor.toml": (
                '[[armor]]\narmor_id = "leather"\nname = "Leather Armor"\n'
                'category = "medium-light"\nbase_ac = 11\nweight_lbs = 10.0\n'
            )
        },
    )
    with pytest.raises(RulesetError, match="armor.toml"):
        load_ruleset(directory)


def test_loader_rejects_shield_base_ac_other_than_two(tmp_path: Path) -> None:
    directory = _minimal_ruleset(
        tmp_path,
        {
            "armor.toml": (
                '[[armor]]\narmor_id = "shield"\nname = "Shield"\n'
                'category = "shield"\nbase_ac = 3\nweight_lbs = 6.0\n'
            )
        },
    )
    with pytest.raises(RulesetError, match="armor.toml"):
        load_ruleset(directory)


def test_armor_accessor_unknown_id_raises() -> None:
    ruleset = load_ruleset(SHIPPED)
    with pytest.raises(UnknownRuleEntry) as exc:
        ruleset.armor("dragon_scale")
    assert exc.value.kind == "armor"
    assert exc.value.entry_id == "dragon_scale"


def test_armors_accessor_is_read_only() -> None:
    ruleset = load_ruleset(SHIPPED)
    with pytest.raises(TypeError):
        ruleset.armors()["plate"] = ruleset.armor("splint")  # type: ignore[index]


def test_unknown_diagonal_rule_is_a_load_error(tmp_path: Path) -> None:
    directory = _minimal_ruleset(
        tmp_path, {"ruleset.toml": 'id = "test"\n[grid]\ndiagonal_rule = "3_3_3"\n'}
    )
    with pytest.raises(RulesetError, match="diagonal_rule"):
        load_ruleset(directory)


def test_wrong_value_type_is_a_load_error(tmp_path: Path) -> None:
    directory = _minimal_ruleset(
        tmp_path,
        {
            "classes.toml": '[[class]]\nclass_id = "fighter"\nname = "Fighter"\n'
            'hit_die_size = "ten"\n'
        },
    )
    with pytest.raises(RulesetError):
        load_ruleset(directory)


def test_weapon_missing_damage_type_is_a_load_error(tmp_path: Path) -> None:
    """Spec §4: damage_type is recorded now; the loader validates presence."""
    directory = _minimal_ruleset(
        tmp_path,
        {
            "weapons.toml": (
                '[[weapon]]\nweapon_id = "club"\nname = "Club"\n'
                "damage_die_count = 1\ndamage_die_size = 4\nability = \"strength\"\n"
                'range_ft = 5\n'
            ),
        },
    )
    with pytest.raises(RulesetError, match="damage_type"):
        load_ruleset(directory)


def test_unknown_spell_condition_is_a_load_error(tmp_path: Path) -> None:
    directory = _minimal_ruleset(
        tmp_path,
        {
            "spells.toml": (
                '[[spell]]\nspell_id = "bad_hold"\nname = "Bad Hold"\nlevel = 2\n'
                'classes = ["wizard"]\ncasting_time = "action"\nrange_ft = 60\n'
                'effect = "save_condition"\ndamage_die_count = 0\n'
                'damage_die_size = 0\ndamage_type = ""\nscaling = "none"\n'
                'save_ability = "wis"\nsave_success = "none"\n'
                'condition = "levitation"\nduration_rounds = 10\n'
                "slot_table = []\n"
            ),
            "starting_spells.toml": "starting_spells = []\n",
        },
    )
    with pytest.raises(RulesetError, match="condition"):
        load_ruleset(directory)


def test_cover_bypass_rejected_on_non_save_effects(tmp_path: Path) -> None:
    """Spec: cover_bypass is a rider on save-backed spells only (sacred
    flame); a row with another effect must not carry it."""
    directory = _minimal_ruleset(
        tmp_path,
        {
            "spells.toml": (
                "slot_table = []\n"
                '[[spell]]\nspell_id = "bolt"\nname = "Bolt"\nlevel = 0\n'
                'classes = ["wizard"]\ncasting_time = "action"\nrange_ft = 120\n'
                'effect = "spell_attack_damage"\ndamage_die_count = 1\n'
                'damage_die_size = 10\ndamage_type = "fire"\nscaling = "cantrip"\n'
                'save_ability = ""\nsave_success = ""\ncondition = ""\n'
                "duration_rounds = 0\ncover_bypass = true\n"
            ),
            "starting_spells.toml": "starting_spells = []\n",
        },
    )
    with pytest.raises(RulesetError, match="cover_bypass"):
        load_ruleset(directory)


def test_aoe_save_damage_rows_may_carry_a_condition(tmp_path: Path) -> None:
    """Deviation-closures C3a: an aoe_save_damage row may carry a condition
    (sunburst's blindness) with its duration; the loader accepts it and the
    spell data round-trips. A spell_attack_damage row may carry the post-hit
    save rider (ray of sickness) — condition and save_ability together,
    save_success still empty."""
    directory = _minimal_ruleset(
        tmp_path,
        {
            "spells.toml": (
                "slot_table = []\n"
                '[[spell]]\nspell_id = "flash"\nname = "Flash"\nlevel = 8\n'
                'classes = ["wizard"]\ncasting_time = "action"\nrange_ft = 150\n'
                'aoe = "sphere(60)"\nconcentration = false\nritual = false\n'
                'effect = "aoe_save_damage"\ndamage_die_count = 12\n'
                'damage_die_size = 6\ndamage_type = "radiant"\nscaling = "slot_level"\n'
                'save_ability = "con"\nsave_success = "half"\n'
                'condition = "blinded"\nduration_rounds = 10\nstatus = "active"\n'
                '[[spell]]\nspell_id = "sickray"\nname = "Sick Ray"\nlevel = 1\n'
                'classes = ["wizard"]\ncasting_time = "action"\nrange_ft = 60\n'
                'aoe = ""\nconcentration = false\nritual = false\n'
                'effect = "spell_attack_damage"\ndamage_die_count = 2\n'
                'damage_die_size = 8\ndamage_type = "poison"\nscaling = "slot_level"\n'
                'save_ability = "con"\nsave_success = ""\n'
                'condition = "poisoned"\nduration_rounds = 1\nstatus = "active"\n'
            ),
            "classes.toml": (
                '[[class]]\nclass_id = "fighter"\nname = "Fighter"\nhit_die_size = 10\n'
                '[[class]]\nclass_id = "wizard"\nname = "Wizard"\nhit_die_size = 6\n'
                'caster_type = "full"\nspellcasting_ability = "intelligence"\npreparation = "whole_list"\ncantrips_known = [3, 3, 3, 4, 4, 4, 4, 4, 4, 4, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5]\nprepared_count = [0, 2, 3, 4, 4, 4, 4, 5, 5, 5, 6, 6, 6, 6, 7, 7, 7, 8, 8, 8]\n'
            ),
            "starting_spells.toml": "starting_spells = []\n",
        },
    )
    ruleset = load_ruleset(directory)
    flash = ruleset.spell("flash")
    assert flash.condition == "blinded"
    assert flash.duration_rounds == 10
    sickray = ruleset.spell("sickray")
    assert sickray.condition == "poisoned"
    assert sickray.save_ability == "con"
    assert sickray.duration_rounds == 1


def test_spell_attack_damage_rider_needs_save_and_condition_together(
    tmp_path: Path,
) -> None:
    """Deviation-closures C3b: on a spell_attack_damage row the rider's
    condition and save_ability are set together — one without the other is
    a load error; save_success stays empty (the rider is condition-or-
    nothing, never half damage)."""
    base = (
        '[[spell]]\nspell_id = "sickray"\nname = "Sick Ray"\nlevel = 1\n'
        'classes = ["wizard"]\ncasting_time = "action"\nrange_ft = 60\n'
        'aoe = ""\nconcentration = false\nritual = false\n'
        'effect = "spell_attack_damage"\ndamage_die_count = 2\n'
        'damage_die_size = 8\ndamage_type = "poison"\nscaling = "slot_level"\n'
        'duration_rounds = 1\nstatus = "active"\n'
    )
    directory = _minimal_ruleset(
        tmp_path,
        {
            "spells.toml": "slot_table = []\n"
            + base
            + 'save_ability = "con"\ncondition = ""\nsave_success = ""\n',
            "starting_spells.toml": "starting_spells = []\n",
        },
    )
    with pytest.raises(RulesetError, match="together"):
        load_ruleset(directory)
    directory = _minimal_ruleset(
        tmp_path,
        {
            "spells.toml": "slot_table = []\n"
            + base
            + 'save_ability = ""\ncondition = "poisoned"\nsave_success = ""\n',
            "starting_spells.toml": "starting_spells = []\n",
        },
    )
    with pytest.raises(RulesetError, match="together"):
        load_ruleset(directory)
    directory = _minimal_ruleset(
        tmp_path,
        {
            "spells.toml": "slot_table = []\n"
            + base
            + 'save_ability = "con"\ncondition = "poisoned"\nsave_success = "half"\n',
            "starting_spells.toml": "starting_spells = []\n",
        },
    )
    with pytest.raises(RulesetError, match="save_success"):
        load_ruleset(directory)


def test_targets_count_rejected_on_unsupported_effects(tmp_path: Path) -> None:
    """Spell-vocabulary-growth: targets_count > 1 is valid only on heal,
    spell_attack_damage, and save_damage rows with an empty aoe."""
    unsupported = (
        "slot_table = []\n"
        '[[spell]]\nspell_id = "multi_condition"\nname = "Multi Condition"\n'
        'level = 2\nclasses = ["fighter"]\ncasting_time = "action"\n'
        'range_ft = 60\naoe = ""\nconcentration = false\nritual = false\n'
        'effect = "save_condition"\ndamage_die_count = 0\ndamage_die_size = 0\n'
        'damage_type = ""\nscaling = "none"\nsave_ability = "wis"\n'
        'save_success = "none"\ncondition = "paralyzed"\n'
        'duration_rounds = 10\ntargets_count = 2\nstatus = "active"\n'
    )
    directory = _minimal_ruleset(tmp_path, {"spells.toml": unsupported})
    with pytest.raises(RulesetError, match="targets_count"):
        load_ruleset(directory)

    nested = tmp_path / "aoe"
    nested.mkdir()
    aoe_row = (
        "slot_table = []\n"
        '[[spell]]\nspell_id = "multi_heal"\nname = "Multi Heal"\n'
        'level = 3\nclasses = ["fighter"]\ncasting_time = "action"\n'
        'range_ft = 60\naoe = "sphere(10)"\nconcentration = false\n'
        'ritual = false\neffect = "heal"\ndamage_die_count = 1\n'
        'damage_die_size = 4\ndamage_type = "healing"\nscaling = "slot_level"\n'
        'save_ability = ""\nsave_success = ""\ncondition = ""\n'
        'duration_rounds = 0\ntargets_count = 3\nstatus = "active"\n'
    )
    directory = _minimal_ruleset(nested, {"spells.toml": aoe_row})
    with pytest.raises(RulesetError, match="targets_count"):
        load_ruleset(directory)


# --- spell-vocabulary-growth Task 2: buff rows -------------------------------


def test_buff_rows_carry_a_closed_buff_kind(tmp_path: Path) -> None:
    """Buff rows name one closed kind (ac/speed/haste), a non-negative
    value (0 for haste), and a duration or concentration; non-buff rows
    never carry buff fields."""
    def row(**overrides):
        fields: dict[str, object] = {
            "spell_id": '"test_buff"',
            "name": '"Test Buff"',
            "level": 1,
            "classes": '["fighter"]',
            "casting_time": '"action"',
            "range_ft": 5,
            "aoe": '""',
            "concentration": "true",
            "ritual": "false",
            "effect": '"buff"',
            "damage_die_count": 0,
            "damage_die_size": 0,
            "damage_type": '""',
            "scaling": '"none"',
            "save_ability": '""',
            "save_success": '""',
            "condition": '""',
            "duration_rounds": 10,
            "buff_kind": '"ac"',
            "buff_value": 2,
            "status": '"active"',
        }
        for key, value in overrides.items():
            if value is None:
                fields.pop(key, None)
            else:
                fields[key] = value
        return "slot_table = []\n[[spell]]\n" + "\n".join(
            f"{key} = {value}" for key, value in fields.items()
        ) + "\n"

    valid = load_ruleset(_minimal_ruleset(tmp_path, {"spells.toml": row()}))
    spell = valid.spell("test_buff")
    assert spell.buff_kind == "ac" and spell.buff_value == 2

    haste_dir = tmp_path / "haste"
    haste_dir.mkdir()
    haste = load_ruleset(
        _minimal_ruleset(
            haste_dir,
            {"spells.toml": row(buff_kind='"haste"', buff_value=0)},
        )
    )
    assert haste.spell("test_buff").buff_kind == "haste"

    for index, overrides in enumerate(
        (
            {"buff_kind": None},
            {"buff_kind": '"speed_double"'},
            {"buff_kind": '"haste"', "buff_value": 2},
            {
                "buff_kind": '"speed"',
                "buff_value": 10,
                "duration_rounds": 0,
                "concentration": "false",
            },
        )
    ):
        directory = tmp_path / f"bad-buff-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match="buff"):
            load_ruleset(
                _minimal_ruleset(directory, {"spells.toml": row(**overrides)})
            )

    non_buff_dir = tmp_path / "non-buff"
    non_buff_dir.mkdir()
    with pytest.raises(RulesetError, match="buff"):
        load_ruleset(
            _minimal_ruleset(
                non_buff_dir,
                {
                    "spells.toml": row(
                        effect='"utility"',
                        buff_kind='"ac"',
                        buff_value=0,
                        damage_die_count=0,
                        damage_die_size=0,
                        damage_type='""',
                        save_ability='""',
                        save_success='""',
                        condition='""',
                        casting_time='"action"',
                    )
                },
            )
        )


# --- spell-vocabulary-growth Task 3: cylinder template --------------------------


def test_cylinder_template_parses_one_argument(tmp_path: Path) -> None:
    """cylinder(n) joins the aoe template specs with its single radius
    argument; the two-argument line shape is rejected on it."""
    row = (
        "slot_table = []\n"
        '[[spell]]\nspell_id = "gas"\nname = "Gas"\nlevel = 3\n'
        'classes = ["fighter"]\ncasting_time = "action"\nrange_ft = 90\n'
        'aoe = "cylinder(20)"\nconcentration = true\nritual = false\n'
        'effect = "aoe_save_damage"\ndamage_die_count = 1\n'
        'damage_die_size = 6\ndamage_type = "poison"\nscaling = "none"\n'
        'save_ability = "con"\nsave_success = "none"\n'
        'condition = "poisoned"\nduration_rounds = 10\nstatus = "active"\n'
    )
    ruleset = load_ruleset(_minimal_ruleset(tmp_path, {"spells.toml": row}))
    assert ruleset.spell("gas").aoe == "cylinder(20)"

    bad_dir = tmp_path / "bad-cylinder"
    bad_dir.mkdir()
    bad = row.replace('aoe = "cylinder(20)"', 'aoe = "cylinder(20, 10)"')
    with pytest.raises(RulesetError, match="aoe"):
        load_ruleset(_minimal_ruleset(bad_dir, {"spells.toml": bad}))


def test_condition_only_cylinder_aoe_allows_zero_damage_dice(tmp_path: Path) -> None:
    """A condition-carrying aoe_save_damage row (stinking cloud) deals no
    damage: zero dice and an empty damage_type are legal."""
    row = (
        "slot_table = []\n"
        '[[spell]]\nspell_id = "gas"\nname = "Gas"\nlevel = 3\n'
        'classes = ["fighter"]\ncasting_time = "action"\nrange_ft = 90\n'
        'aoe = "cylinder(20)"\nconcentration = true\nritual = false\n'
        'effect = "aoe_save_damage"\ndamage_die_count = 0\n'
        'damage_die_size = 0\ndamage_type = ""\nscaling = "none"\n'
        'save_ability = "con"\nsave_success = "none"\n'
        'condition = "poisoned"\nduration_rounds = 10\nstatus = "active"\n'
    )
    ruleset = load_ruleset(_minimal_ruleset(tmp_path, {"spells.toml": row}))
    gas = ruleset.spell("gas")
    assert gas.damage_die_count == 0 and gas.damage_die_size == 0
    assert gas.damage_type == "" and gas.condition == "poisoned"


# --- petrified-condition Task 2: staged_condition rows ---------------------


def _spell_row(fields: dict[str, object]) -> str:
    lines = ["slot_table = []", "[[spell]]"]
    for key, value in fields.items():
        if value is None:
            continue
        lines.append(f"{key} = {value}")
    return "\n".join(lines) + "\n"


def _staged_row(**overrides: object) -> str:
    fields: dict[str, object] = {
        "spell_id": '"test_stone"',
        "name": '"Test Stone"',
        "level": 6,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 60,
        "aoe": '""',
        "concentration": "true",
        "ritual": "false",
        "effect": '"staged_condition"',
        "condition": '"petrified"',
        "initial_condition": '"restrained"',
        "stage_fail_threshold": 3,
        "stage_success_threshold": 3,
        "save_ability": '"con"',
        "save_success": '"none"',
        "duration_rounds": 10,
        "status": '"active"',
    }
    fields.update(overrides)
    return _spell_row(fields)


def test_staged_condition_requires_valid_thresholds_and_conditions(
    tmp_path: Path,
) -> None:
    valid = load_ruleset(
        _minimal_ruleset(tmp_path, {"spells.toml": _staged_row()})
    )
    spell = valid.spell("test_stone")
    assert spell.effect == "staged_condition"
    assert spell.condition == "petrified"
    assert spell.initial_condition == "restrained"
    assert spell.stage_fail_threshold == 3
    assert spell.stage_success_threshold == 3

    invalid = (
        ({"condition": None}, "condition"),
        ({"condition": '"ethereal"'}, "condition"),
        ({"initial_condition": None}, "initial_condition"),
        ({"initial_condition": '"floating"'}, "initial_condition"),
        ({"initial_condition": '"petrified"'}, "distinct"),
        ({"stage_fail_threshold": 0}, "stage_fail_threshold"),
        ({"stage_fail_threshold": None}, "stage_fail_threshold"),
        ({"stage_success_threshold": 0}, "stage_success_threshold"),
        ({"stage_success_threshold": None}, "stage_success_threshold"),
        ({"duration_rounds": 0}, "duration_rounds"),
        ({"save_ability": None}, "save_ability"),
        ({"save_ability": '""'}, "save_ability"),
        ({"damage_die_count": 1, "damage_die_size": 6}, "damage dice"),
    )
    for index, (overrides, match) in enumerate(invalid):
        directory = tmp_path / f"bad-staged-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory, {"spells.toml": _staged_row(**overrides)}
                )
            )


def test_staged_fields_rejected_on_other_effects(tmp_path: Path) -> None:
    base: dict[str, object] = {
        "spell_id": '"plain"',
        "name": '"Plain"',
        "level": 1,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 0,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"utility"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 0,
        "status": '"active"',
    }
    for index, extra in enumerate(
        (
            {"initial_condition": '"restrained"'},
            {"stage_fail_threshold": 3},
            {"stage_success_threshold": 3},
        )
    ):
        directory = tmp_path / f"staged-on-plain-{index}"
        directory.mkdir()
        fields = {**base, **extra}
        with pytest.raises(RulesetError, match="staged"):
            load_ruleset(
                _minimal_ruleset(
                    directory, {"spells.toml": _spell_row(fields)}
                )
            )


# --- effect-modifier layer Task 2: choices and creature_type --------------------


def test_choice_spells_require_non_empty_closed_choices(tmp_path: Path) -> None:
    base: dict[str, object] = {
        "spell_id": '"test_choice"',
        "name": '"Test Choice"',
        "level": 1,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 5,
        "aoe": '""',
        "concentration": "true",
        "ritual": "false",
        "effect": '"buff"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 600,
        "buff_kind": '"protection_from_energy"',
        "buff_value": 0,
        "choices": '["acid", "fire"]',
        "status": '"active"',
    }
    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()
    ruleset = load_ruleset(
        _minimal_ruleset(ok_dir, {"spells.toml": _spell_row(base)})
    )
    spell = ruleset.spell("test_choice")
    assert spell.choices == ("acid", "fire")

    cases = {
        "missing": {k: v for k, v in base.items() if k != "choices"},
        "empty": {**base, "choices": "[]"},
        "unknown": {**base, "choices": '["radiant"]'},
        "duplicate": {**base, "choices": '["acid", "acid"]'},
        "non-choice-kind": {
            **base,
            "buff_kind": '"mage_armor"',
            "choices": '["fire"]',
        },
        "non-buff": {
            **base,
            "effect": '"utility"',
            "damage_die_count": 0,
            "damage_die_size": 0,
            "damage_type": '""',
            "save_ability": '""',
            "save_success": '""',
            "condition": '""',
            "choices": '["fire"]',
        },
    }
    for name, fields in cases.items():
        directory = tmp_path / name
        directory.mkdir()
        with pytest.raises(RulesetError, match="choice"):
            load_ruleset(
                _minimal_ruleset(directory, {"spells.toml": _spell_row(fields)})
            )


def test_shipped_defensive_buff_rows_are_active() -> None:
    ruleset = load_ruleset(SHIPPED)
    expected = {
        "mage_armor": (1, 4800, False, "mage_armor", ()),
        "blur": (2, 10, True, "blur", ()),
        "foresight": (9, 4800, False, "foresight", ()),
        "mind_blank": (8, 14400, False, "mind_blank", ()),
        "protection_from_poison": (2, 600, False, "protection_from_poison", ()),
        "protection_from_energy": (
            3,
            600,
            True,
            "protection_from_energy",
            ("acid", "cold", "fire", "lightning", "thunder"),
        ),
        "stoneskin": (4, 600, True, "stoneskin", ()),
        "enhance_ability": (
            2,
            600,
            True,
            "enhance_ability",
            ("str", "dex", "con", "int", "wis", "cha"),
        ),
        "freedom_of_movement": (4, 600, False, "freedom_of_movement", ()),
        "invisibility": (2, 600, True, "invisibility", ()),
        "greater_invisibility": (4, 10, True, "greater_invisibility", ()),
        "protection_from_evil_and_good": (
            1,
            100,
            True,
            "protection_from_evil",
            (),
        ),
    }
    for spell_id, (level, duration, concentration, kind, choices) in expected.items():
        spell = ruleset.spell(spell_id)
        assert not spell.is_deferred, spell_id
        assert spell.effect == "buff"
        assert spell.level == level
        assert spell.duration_rounds == duration
        assert spell.concentration is concentration
        assert spell.buff_kind == kind
        assert spell.choices == choices


def test_statblock_creature_type_parses_and_defaults_to_humanoid(tmp_path: Path) -> None:
    ruleset = load_ruleset(SHIPPED)
    assert ruleset.statblock("goblin_scout").creature_type == "humanoid"
    assert ruleset.statblock("orc_brute").creature_type == "humanoid"

    def block(creature_type: str = "") -> str:
        extra = f'creature_type = "{creature_type}"\n' if creature_type else ""
        return (
            '[[statblock]]\nstatblock_id = "dummy"\nname = "Dummy"\nlevel = 1\n'
            "strength = 10\ndexterity = 10\nconstitution = 10\nintelligence = 10\n"
            "wisdom = 10\ncharisma = 10\narmor_class = 10\nspeed_ft = 30\n"
            f'max_hp = 4\n{extra}weapon_id = "club"\n'
        )

    default_dir = tmp_path / "default"
    default_dir.mkdir()
    assert load_ruleset(
        _minimal_ruleset(default_dir, {"statblocks.toml": block()})
    ).statblock("dummy").creature_type == "humanoid"

    fiend_dir = tmp_path / "fiend"
    fiend_dir.mkdir()
    assert load_ruleset(
        _minimal_ruleset(fiend_dir, {"statblocks.toml": block("fiend")})
    ).statblock("dummy").creature_type == "fiend"

    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    with pytest.raises(RulesetError, match="creature_type"):
        load_ruleset(_minimal_ruleset(bad_dir, {"statblocks.toml": block(" ")}))


# --- effect-modifier layer Task 3: save_buff rows and roll-modifier spells ----


def _save_buff_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_curse"',
        "name": '"Test Curse"',
        "level": 1,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 30,
        "aoe": '""',
        "concentration": "true",
        "ritual": "false",
        "effect": '"save_buff"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '"cha"',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 10,
        "targets_count": 3,
        "buff_kind": '"bane"',
        "buff_value": 0,
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def test_save_buff_rows_require_closed_kind_save_and_targets(tmp_path: Path) -> None:
    valid_dir = tmp_path / "valid"
    valid_dir.mkdir()
    ruleset = load_ruleset(
        _minimal_ruleset(valid_dir, {"spells.toml": _spell_row(_save_buff_fields())})
    )
    spell = ruleset.spell("test_curse")
    assert spell.effect == "save_buff"
    assert spell.buff_kind == "bane"
    assert spell.save_ability == "cha"
    assert spell.save_success == ""
    assert spell.targets_count == 3
    assert spell.repeat_save is False

    repeat_dir = tmp_path / "repeat"
    repeat_dir.mkdir()
    repeated = load_ruleset(
        _minimal_ruleset(
            repeat_dir,
            {
                "spells.toml": _spell_row(
                    _save_buff_fields(
                        spell_id='"test_ray"',
                        save_ability='"con"',
                        targets_count=1,
                        buff_kind='"ray_of_enfeeblement"',
                        repeat_save="true",
                    )
                )
            },
        )
    )
    assert repeated.spell("test_ray").repeat_save is True

    cases = {
        "missing-kind": {"buff_kind": None},
        "unknown-kind": {"buff_kind": '"not_a_kind"'},
        "missing-save": {"save_ability": '""'},
        "bad-save": {"save_ability": '"luck"'},
        "bad-targets": {"targets_count": 0},
        "aoe-with-targets": {"targets_count": 2, "aoe": '"sphere(10)"'},
        "save-success": {"save_success": '"half"'},
        "repeat-on-buff": {
            "effect": '"buff"',
            "targets_count": 1,
            "buff_kind": '"guidance"',
            "repeat_save": "true",
        },
        "no-duration": {"concentration": "false", "duration_rounds": 0},
    }
    for name, overrides in cases.items():
        directory = tmp_path / name
        directory.mkdir()
        with pytest.raises(RulesetError):
            load_ruleset(
                _minimal_ruleset(
                    directory,
                    {"spells.toml": _spell_row(_save_buff_fields(**overrides))},
                )
            )


def test_shipped_roll_modifier_spell_rows_are_active() -> None:
    ruleset = load_ruleset(SHIPPED)
    expected = {
        # spell_id: (level, effect, kind, concentration, rounds, choices, save)
        "guidance": (0, "buff", "guidance", True, 10, (), ""),
        "resistance": (0, "buff", "resistance", True, 10, (), ""),
        "bane": (1, "save_buff", "bane", True, 10, (), "cha"),
        "ray_of_enfeeblement": (
            2,
            "save_buff",
            "ray_of_enfeeblement",
            True,
            10,
            (),
            "con",
        ),
        "enlarge_reduce": (
            2,
            "buff",
            "enlarge_reduce",
            True,
            10,
            ("enlarge", "reduce"),
            "",
        ),
        "magic_weapon": (2, "buff", "magic_weapon", False, 600, (), ""),
        "warding_bond": (2, "buff", "warding_bond", False, 600, (), ""),
        "beacon_of_hope": (3, "buff", "beacon_of_hope", True, 10, (), ""),
    }
    for spell_id, values in expected.items():
        spell = ruleset.spell(spell_id)
        assert not spell.is_deferred, spell_id
        assert spell.status == "active", spell_id
        assert (
            spell.level,
            spell.effect,
            spell.buff_kind,
            spell.concentration,
            spell.duration_rounds,
            spell.choices,
            spell.save_ability,
        ) == values, spell_id
        assert spell.casting_time in {"action", "bonus_action"}, spell_id
        assert spell.damage_die_count == 0 and spell.damage_die_size == 0, spell_id
        assert spell.targets_count == (3 if spell_id == "bane" else 1), spell_id
        assert spell.classes[0] in {"cleric", "wizard"}, spell_id
    assert ruleset.spell("ray_of_enfeeblement").repeat_save is True
    assert ruleset.spell("bane").repeat_save is False
    assert ruleset.spell("magic_weapon").casting_time == "bonus_action"
    assert set(ruleset.spell("enlarge_reduce").classes) == {"wizard"}
    assert set(ruleset.spell("warding_bond").classes) == {"cleric"}


# --- effect-modifier layer Task 4: reactive buff rows ---------------------------


def _reactive_buff_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_ward"',
        "name": '"Test Ward"',
        "level": 4,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 0,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"buff"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 100,
        "buff_kind": '"fire_shield"',
        "buff_value": 0,
        "choices": '["cold", "fire"]',
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def test_reactive_buff_rows_require_closed_kind_choice_and_duration(
    tmp_path: Path,
) -> None:
    valid_dir = tmp_path / "valid"
    valid_dir.mkdir()
    ruleset = load_ruleset(
        _minimal_ruleset(
            valid_dir, {"spells.toml": _spell_row(_reactive_buff_fields())}
        )
    )
    spell = ruleset.spell("test_ward")
    assert spell.buff_kind == "fire_shield"
    assert spell.choices == ("cold", "fire")
    assert spell.duration_rounds == 100

    mirror_dir = tmp_path / "mirror"
    mirror_dir.mkdir()
    mirror = load_ruleset(
        _minimal_ruleset(
            mirror_dir,
            {
                "spells.toml": _spell_row(
                    _reactive_buff_fields(
                        spell_id='"test_mirror"',
                        level=2,
                        duration_rounds=10,
                        buff_kind='"mirror_image"',
                        buff_value=3,
                        choices=None,
                    )
                )
            },
        )
    )
    assert mirror.spell("test_mirror").buff_kind == "mirror_image"
    assert mirror.spell("test_mirror").buff_value == 3

    cases = {
        "missing-choices": {"choices": None},
        "empty-choices": {"choices": "[]"},
        "unknown-choice": {"choices": '["radiant"]'},
        "choice-on-plain-kind": {
            "buff_kind": '"death_ward"',
            "choices": '["cold"]',
        },
        "unknown-kind": {"buff_kind": '"fire_shield_extra"'},
        "mirror-without-duplicates": {
            "buff_kind": '"mirror_image"',
            "buff_value": 0,
            "choices": None,
        },
        "no-duration": {"duration_rounds": 0},
    }
    for name, overrides in cases.items():
        directory = tmp_path / name
        directory.mkdir()
        with pytest.raises(RulesetError):
            load_ruleset(
                _minimal_ruleset(
                    directory,
                    {"spells.toml": _spell_row(_reactive_buff_fields(**overrides))},
                )
            )


def test_shipped_reactive_buff_spell_rows_are_active() -> None:
    ruleset = load_ruleset(SHIPPED)
    expected = {
        # spell_id: (level, kind, concentration, rounds, choices, casts)
        "fire_shield": (4, "fire_shield", False, 100, ("cold", "fire"), "action"),
        "death_ward": (4, "death_ward", False, 4800, (), "action"),
        "mirror_image": (2, "mirror_image", False, 10, (), "action"),
        "sanctuary": (1, "sanctuary", False, 10, (), "bonus_action"),
    }
    for spell_id, values in expected.items():
        spell = ruleset.spell(spell_id)
        assert not spell.is_deferred, spell_id
        assert spell.status == "active", spell_id
        assert spell.effect == "buff", spell_id
        assert (
            spell.level,
            spell.buff_kind,
            spell.concentration,
            spell.duration_rounds,
            spell.choices,
            spell.casting_time,
        ) == values, spell_id
        assert spell.damage_die_count == 0 and spell.damage_die_size == 0, spell_id
        assert spell.save_ability == "" and spell.save_success == "", spell_id
        assert spell.condition == "", spell_id
        assert spell.targets_count == 1, spell_id
        assert set(spell.classes) <= {"cleric", "wizard"}, spell_id
    assert ruleset.spell("mirror_image").buff_value == 3
    assert ruleset.spell("fire_shield").range_ft == 0
    assert ruleset.spell("death_ward").range_ft == 5
    assert ruleset.spell("sanctuary").range_ft == 30
    assert set(ruleset.spell("fire_shield").classes) == {"wizard"}
    assert set(ruleset.spell("mirror_image").classes) == {"wizard"}
    assert set(ruleset.spell("death_ward").classes) == {"cleric"}
    assert set(ruleset.spell("sanctuary").classes) == {"cleric"}


# --- effect-modifier layer Task 5: granted actions and movement ---------------


def test_shipped_granted_action_and_movement_spell_rows_are_active() -> None:
    ruleset = load_ruleset(SHIPPED)

    jump = ruleset.spell("jump")
    assert not jump.is_deferred and jump.status == "active"
    assert jump.effect == "buff"
    assert (
        jump.level,
        jump.buff_kind,
        jump.buff_value,
        jump.concentration,
        jump.casting_time,
        jump.duration_rounds,
        jump.range_ft,
    ) == (1, "jump", 0, False, "bonus_action", 10, 5)
    assert jump.choices == ()
    assert jump.damage_die_count == 0 and jump.damage_die_size == 0
    assert set(jump.classes) == {"wizard"}

    strike = ruleset.spell("true_strike")
    assert not strike.is_deferred and strike.status == "active"
    assert strike.effect == "weapon_attack"
    assert (
        strike.level,
        strike.casting_time,
        strike.range_ft,
        strike.scaling,
        strike.damage_die_count,
        strike.damage_die_size,
        strike.damage_type,
        strike.concentration,
        strike.duration_rounds,
    ) == (0, "action", 0, "cantrip", 0, 6, "radiant", False, 0)
    assert strike.buff_kind == "" and strike.choices == ()
    assert set(strike.classes) == {"wizard"}

    breath = ruleset.spell("dragons_breath")
    assert not breath.is_deferred and breath.status == "active"
    assert breath.effect == "buff"
    assert (
        breath.level,
        breath.buff_kind,
        breath.buff_value,
        breath.concentration,
        breath.casting_time,
        breath.duration_rounds,
        breath.range_ft,
    ) == (2, "dragons_breath", 2, True, "bonus_action", 10, 5)
    assert breath.choices == ()
    assert breath.damage_die_count == 0 and breath.damage_die_size == 0
    assert set(breath.classes) == {"wizard"}


def test_weapon_attack_rows_require_scaling_die_and_damage_type(
    tmp_path: Path,
) -> None:
    def fields(**overrides: object) -> str:
        base: dict[str, object] = {
            "spell_id": '"test_strike"',
            "name": '"Test Strike"',
            "level": 0,
            "classes": '["fighter"]',
            "casting_time": '"action"',
            "range_ft": 0,
            "aoe": '""',
            "concentration": "false",
            "ritual": "false",
            "effect": '"weapon_attack"',
            "damage_die_count": 0,
            "damage_die_size": 6,
            "damage_type": '"radiant"',
            "scaling": '"cantrip"',
            "save_ability": '""',
            "save_success": '""',
            "condition": '""',
            "duration_rounds": 0,
            "status": '"active"',
        }
        base.update(overrides)
        return _spell_row(base)

    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()
    ruleset = load_ruleset(_minimal_ruleset(ok_dir, {"spells.toml": fields()}))
    spell = ruleset.spell("test_strike")
    assert spell.effect == "weapon_attack"
    assert spell.damage_die_count == 0 and spell.damage_die_size == 6
    assert spell.damage_type == "radiant"
    assert spell.scaling == "cantrip"

    cases = {
        "weapon-dice": {"damage_die_count": 1},
        "bad-die": {"damage_die_size": 5},
        "missing-type": {"damage_type": '""'},
        "unknown-type": {"damage_type": '"banana"'},
    }
    for name, overrides in cases.items():
        directory = tmp_path / name
        directory.mkdir()
        with pytest.raises(RulesetError):
            load_ruleset(
                _minimal_ruleset(directory, {"spells.toml": fields(**overrides)})
            )


def test_dragons_breath_buff_requires_scaling_dice_value(tmp_path: Path) -> None:
    def fields(**overrides: object) -> str:
        base: dict[str, object] = {
            "spell_id": '"test_breath"',
            "name": '"Test Breath"',
            "level": 2,
            "classes": '["fighter"]',
            "casting_time": '"bonus_action"',
            "range_ft": 5,
            "aoe": '""',
            "concentration": "true",
            "ritual": "false",
            "effect": '"buff"',
            "damage_die_count": 0,
            "damage_die_size": 0,
            "damage_type": '""',
            "scaling": '"none"',
            "save_ability": '""',
            "save_success": '""',
            "condition": '""',
            "duration_rounds": 10,
            "buff_kind": '"dragons_breath"',
            "buff_value": 2,
            "status": '"active"',
        }
        base.update(overrides)
        return _spell_row(base)

    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()
    ruleset = load_ruleset(_minimal_ruleset(ok_dir, {"spells.toml": fields()}))
    spell = ruleset.spell("test_breath")
    assert spell.buff_kind == "dragons_breath"
    assert spell.buff_value == 2

    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    with pytest.raises(RulesetError, match="buff_value"):
        load_ruleset(
            _minimal_ruleset(
                bad_dir, {"spells.toml": fields(buff_value=0)}
            )
        )


# --- restoration-life-effects Task 2: extended heal verb -----------------------


def _heal_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_heal"',
        "name": '"Test Heal"',
        "level": 1,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 5,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"heal"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 0,
        "flat_heal": 70,
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def _utility_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_util"',
        "name": '"Test Util"',
        "level": 1,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 0,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"utility"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 0,
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def test_heal_requires_exactly_one_healing_source(tmp_path: Path) -> None:
    valid_dir = tmp_path / "flat"
    valid_dir.mkdir()
    ruleset = load_ruleset(
        _minimal_ruleset(valid_dir, {"spells.toml": _spell_row(_heal_fields())})
    )
    spell = ruleset.spell("test_heal")
    assert spell.effect == "heal"
    assert spell.flat_heal == 70
    assert spell.scaling == "none"

    variants = {
        "pool": _heal_fields(
            flat_heal=None, heal_pool=700, max_targets=-1
        ),
        "to-max": _heal_fields(flat_heal=None, heal_to_max="true"),
        "dice": _heal_fields(
            flat_heal=None,
            damage_die_count=1,
            damage_die_size=8,
            damage_type='"healing"',
            scaling='"slot_level"',
        ),
    }
    for name, fields in variants.items():
        directory = tmp_path / name
        directory.mkdir()
        loaded = load_ruleset(
            _minimal_ruleset(directory, {"spells.toml": _spell_row(fields)})
        )
        assert loaded.spell("test_heal").effect == "heal"

    invalid = (
        ({"flat_heal": None}, "healing source"),
        (
            {
                "damage_die_count": 1,
                "damage_die_size": 8,
                "damage_type": '"healing"',
                "scaling": '"slot_level"',
            },
            "healing source",
        ),
        ({"heal_pool": 10, "max_targets": -1}, "healing source"),
        ({"heal_to_max": "true"}, "healing source"),
        (
            {"flat_heal": None, "heal_to_max": "true", "flat_heal_per_slot": 5},
            "flat_heal_per_slot",
        ),
        ({"heal_dice_bonus": 5}, "heal_dice_bonus"),
        ({"flat_heal": None, "heal_pool": 700}, "heal_pool"),
        ({"scaling": '"slot_level"'}, "scaling"),
        ({"damage_type": '"healing"'}, "damage_type"),
        ({"damage_die_size": 8}, "damage dice"),
        ({"heal_uses_caster_modifier": "false"}, "heal_uses_caster_modifier"),
        ({"ends_conditions": '["banana"]'}, "ends_conditions"),
        ({"ends_conditions": '["blinded", "blinded"]'}, "ends_conditions"),
    )
    for index, (overrides, match) in enumerate(invalid):
        directory = tmp_path / f"bad-heal-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory,
                    {"spells.toml": _spell_row(_heal_fields(**overrides))},
                )
            )


def test_restoration_fields_rejected_on_other_effects(tmp_path: Path) -> None:
    extras = (
        ({"flat_heal": 5}, "flat_heal"),
        ({"flat_heal_per_slot": 5}, "flat_heal_per_slot"),
        ({"heal_dice_bonus": 5}, "heal_dice_bonus"),
        ({"heal_uses_caster_modifier": "false"}, "heal_uses_caster_modifier"),
        ({"heal_to_max": "true"}, "heal_to_max"),
        ({"heal_pool": 5}, "heal_pool"),
        ({"max_targets": 2}, "max_targets"),
        ({"ends_conditions": '["blinded"]'}, "ends_conditions"),
    )
    for index, (extra, match) in enumerate(extras):
        directory = tmp_path / f"restoration-on-utility-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory,
                    {
                        "spells.toml": _spell_row(
                            _utility_fields(**extra)
                        )
                    },
                )
            )


def test_max_targets_validation(tmp_path: Path) -> None:
    valid_dir = tmp_path / "valid-heal"
    valid_dir.mkdir()
    loaded = load_ruleset(
        _minimal_ruleset(
            valid_dir,
            {"spells.toml": _spell_row(_heal_fields(max_targets=3))},
        )
    )
    assert loaded.spell("test_heal").max_targets == 3

    pool_dir = tmp_path / "valid-pool"
    pool_dir.mkdir()
    pooled = load_ruleset(
        _minimal_ruleset(
            pool_dir,
            {
                "spells.toml": _spell_row(
                    _heal_fields(
                        flat_heal=None, heal_pool=700, max_targets=-1
                    )
                )
            },
        )
    )
    assert pooled.spell("test_heal").max_targets == -1

    invalid = (
        (_heal_fields(max_targets=-2), "max_targets"),
        (_heal_fields(max_targets=2, targets_count=2), "max_targets"),
        (_heal_fields(max_targets='"two"'), "max_targets"),
        (_heal_fields(max_targets="true"), "max_targets"),
        (_utility_fields(max_targets=2), "max_targets"),
    )
    for index, (fields, match) in enumerate(invalid):
        directory = tmp_path / f"bad-max-targets-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(directory, {"spells.toml": _spell_row(fields)})
            )


# --- restoration-life-effects Task 3: condition restoration --------------------


def _restore_condition_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_restore"',
        "name": '"Test Restore"',
        "level": 1,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 5,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"restore_condition"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 0,
        "ends_conditions": '["blinded", "poisoned"]',
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def _remove_curse_fields(**overrides: object) -> dict[str, object]:
    fields = _restore_condition_fields(
        spell_id='"test_remove_curse"',
        name='"Test Remove Curse"',
        effect='"remove_curse"',
    )
    del fields["ends_conditions"]
    fields.update(overrides)
    return fields


def test_restore_condition_requires_closed_conditions(tmp_path: Path) -> None:
    ok_dir = tmp_path / "restore-ok"
    ok_dir.mkdir()
    loaded = load_ruleset(
        _minimal_ruleset(
            ok_dir, {"spells.toml": _spell_row(_restore_condition_fields())}
        )
    )
    spell = loaded.spell("test_restore")
    assert spell.effect == "restore_condition"
    assert spell.ends_conditions == ("blinded", "poisoned")

    base = _restore_condition_fields()
    invalid = (
        ({k: v for k, v in base.items() if k != "ends_conditions"}, "ends_conditions"),
        ({**base, "ends_conditions": "[]"}, "ends_conditions"),
        ({**base, "ends_conditions": '["banana"]'}, "ends_conditions"),
        ({**base, "ends_conditions": '["blinded", "blinded"]'}, "ends_conditions"),
        (
            {
                **base,
                "damage_die_count": 1,
                "damage_die_size": 8,
                "damage_type": '"healing"',
            },
            "damage dice",
        ),
        ({**base, "save_ability": '"dex"'}, "save_ability"),
        ({**base, "save_success": '"half"'}, "save_success"),
        ({**base, "condition": '"blinded"'}, "condition"),
        ({**base, "flat_heal": 5}, "flat_heal"),
        ({**base, "buff_kind": '"blazing"'}, "buff_kind"),
        ({**base, "initial_condition": '"restrained"'}, "initial_condition"),
        ({**base, "max_targets": 2}, "max_targets"),
        ({**base, "concentration": "true"}, "concentration"),
        ({**base, "scaling": '"slot_level"'}, "scaling"),
    )
    for index, (fields, match) in enumerate(invalid):
        directory = tmp_path / f"bad-restore-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(directory, {"spells.toml": _spell_row(fields)})
            )

    curse_ok = tmp_path / "curse-ok"
    curse_ok.mkdir()
    curse_loaded = load_ruleset(
        _minimal_ruleset(
            curse_ok, {"spells.toml": _spell_row(_remove_curse_fields())}
        )
    )
    curse = curse_loaded.spell("test_remove_curse")
    assert curse.effect == "remove_curse"
    assert curse.ends_conditions == ()

    invalid_curse = (
        ({"ends_conditions": '["blinded"]'}, "ends_conditions"),
        ({"flat_heal": 5}, "flat_heal"),
        (
            {
                "damage_die_count": 1,
                "damage_die_size": 8,
                "damage_type": '"fire"',
            },
            "damage dice",
        ),
        ({"save_ability": '"dex"'}, "save_ability"),
        ({"condition": '"blinded"'}, "condition"),
        ({"buff_kind": '"blazing"'}, "buff_kind"),
        ({"initial_condition": '"restrained"'}, "initial_condition"),
        ({"max_targets": 2}, "max_targets"),
        ({"concentration": "true"}, "concentration"),
        ({"scaling": '"slot_level"'}, "scaling"),
    )
    for index, (overrides, match) in enumerate(invalid_curse):
        directory = tmp_path / f"bad-curse-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory,
                    {"spells.toml": _spell_row(_remove_curse_fields(**overrides))},
                )
            )


def test_shipped_condition_restoration_rows_are_active() -> None:
    ruleset = load_ruleset(SHIPPED)

    lesser = ruleset.spell("lesser_restoration")
    assert not lesser.is_deferred
    assert lesser.level == 2 and lesser.casting_time == "bonus_action"
    assert lesser.range_ft == 5 and lesser.effect == "restore_condition"
    assert lesser.ends_conditions == ("blinded", "deafened", "paralyzed", "poisoned")
    assert lesser.classes == ("cleric",)
    assert lesser.ends_conditions != ()

    greater = ruleset.spell("greater_restoration")
    assert not greater.is_deferred
    assert greater.level == 5 and greater.casting_time == "action"
    assert greater.range_ft == 5 and greater.effect == "restore_condition"
    assert greater.ends_conditions == ("exhausted", "charmed", "petrified")
    assert greater.classes == ("cleric",)

    remove = ruleset.spell("remove_curse")
    assert not remove.is_deferred
    assert remove.level == 3 and remove.casting_time == "action"
    assert remove.range_ft == 5 and remove.effect == "remove_curse"
    assert remove.ends_conditions == ()
    assert remove.classes == ("cleric", "wizard")


# --- restoration-life-effects Task 4: stabilization and revival ---------------


def _stabilize_spell_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_spare"',
        "name": '"Test Spare"',
        "level": 0,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 15,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"stabilize"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"cantrip"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 0,
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def _revive_spell_fields(**overrides: object) -> dict[str, object]:
    fields = _stabilize_spell_fields(
        spell_id='"test_revive"',
        name='"Test Revive"',
        level=3,
        range_ft=5,
        effect='"revive"',
        scaling='"none"',
        revive_hp=1,
    )
    fields.update(overrides)
    return fields


def test_revive_and_stabilize_rows_validate(tmp_path: Path) -> None:
    stabilize_dir = tmp_path / "stabilize-ok"
    stabilize_dir.mkdir()
    stabilized = load_ruleset(
        _minimal_ruleset(
            stabilize_dir,
            {"spells.toml": _spell_row(_stabilize_spell_fields())},
        )
    )
    spare = stabilized.spell("test_spare")
    assert spare.effect == "stabilize"
    assert spare.revive_hp == 0
    assert spare.ends_conditions == ()
    assert spare.range_ft == 15

    revive_dir = tmp_path / "revive-ok"
    revive_dir.mkdir()
    revived = load_ruleset(
        _minimal_ruleset(
            revive_dir,
            {
                "spells.toml": _spell_row(
                    _revive_spell_fields(
                        ends_conditions='["poisoned"]'
                    )
                )
            },
        )
    )
    revive = revived.spell("test_revive")
    assert revive.effect == "revive"
    assert revive.revive_hp == 1
    assert revive.ends_conditions == ("poisoned",)

    full_revive_dir = tmp_path / "revive-full"
    full_revive_dir.mkdir()
    full = load_ruleset(
        _minimal_ruleset(
            full_revive_dir,
            {
                "spells.toml": _spell_row(
                    _revive_spell_fields(revive_hp=0)
                )
            },
        )
    )
    assert full.spell("test_revive").revive_hp == 0

    base_stabilize = _stabilize_spell_fields()
    invalid_stabilize = (
        ({**base_stabilize, "revive_hp": 1}, "revive_hp"),
        ({**base_stabilize, "revive_hp": 0}, "revive_hp"),
        ({**base_stabilize, "ends_conditions": '["poisoned"]'}, "ends_conditions"),
        ({**base_stabilize, "flat_heal": 5}, "flat_heal"),
        ({**base_stabilize, "heal_to_max": "true"}, "heal_to_max"),
        (
            {
                **base_stabilize,
                "damage_die_count": 1,
                "damage_die_size": 8,
                "damage_type": '"healing"',
            },
            "damage dice",
        ),
        ({**base_stabilize, "save_ability": '"wis"'}, "save_ability"),
        ({**base_stabilize, "condition": '"poisoned"'}, "condition"),
        ({**base_stabilize, "buff_kind": '"blazing"'}, "buff_kind"),
        ({**base_stabilize, "initial_condition": '"restrained"'}, "initial_condition"),
        ({**base_stabilize, "max_targets": 2}, "max_targets"),
        ({**base_stabilize, "concentration": "true"}, "concentration"),
        ({**base_stabilize, "duration_rounds": 10}, "duration_rounds"),
    )
    for index, (fields, match) in enumerate(invalid_stabilize):
        directory = tmp_path / f"bad-stabilize-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory, {"spells.toml": _spell_row(fields)}
                )
            )

    base_revive = _revive_spell_fields()
    invalid_revive = (
        ({**base_revive, "revive_hp": -1}, "revive_hp"),
        ({**base_revive, "revive_hp": '"one"'}, "revive_hp"),
        ({**base_revive, "revive_hp": "true"}, "revive_hp"),
        ({**base_revive, "ends_conditions": '["banana"]'}, "ends_conditions"),
        (
            {**base_revive, "ends_conditions": '["poisoned", "poisoned"]'},
            "ends_conditions",
        ),
        ({**base_revive, "concentration": "true"}, "concentration"),
        ({**base_revive, "duration_rounds": 10}, "duration_rounds"),
        ({**base_revive, "scaling": '"slot_level"'}, "scaling"),
        ({**base_revive, "flat_heal": 5}, "flat_heal"),
        (
            {
                **base_revive,
                "damage_die_count": 1,
                "damage_die_size": 8,
                "damage_type": '"healing"',
            },
            "damage dice",
        ),
        ({**base_revive, "save_ability": '"wis"'}, "save_ability"),
        ({**base_revive, "condition": '"poisoned"'}, "condition"),
        ({**base_revive, "buff_kind": '"blazing"'}, "buff_kind"),
        ({**base_revive, "initial_condition": '"restrained"'}, "initial_condition"),
        ({**base_revive, "max_targets": 2}, "max_targets"),
    )
    for index, (fields, match) in enumerate(invalid_revive):
        directory = tmp_path / f"bad-revive-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory, {"spells.toml": _spell_row(fields)}
                )
            )

    revive_hp_elsewhere = (
        (_utility_fields(revive_hp=1), "revive_hp"),
        (_heal_fields(revive_hp=0), "revive_hp"),
        (_restore_condition_fields(revive_hp=1), "revive_hp"),
    )
    for index, (fields, match) in enumerate(revive_hp_elsewhere):
        directory = tmp_path / f"bad-revive-field-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory, {"spells.toml": _spell_row(fields)}
                )
            )


def test_shipped_revival_rows_are_active() -> None:
    ruleset = load_ruleset(SHIPPED)

    spare = ruleset.spell("spare_the_dying")
    assert not spare.is_deferred
    assert spare.level == 0 and spare.casting_time == "action"
    assert spare.range_ft == 15 and spare.effect == "stabilize"
    assert spare.scaling == "cantrip" and spare.classes == ("cleric",)

    revivify = ruleset.spell("revivify")
    assert not revivify.is_deferred
    assert revivify.level == 3 and revivify.casting_time == "action"
    assert revivify.range_ft == 5 and revivify.effect == "revive"
    assert revivify.revive_hp == 1 and revivify.ends_conditions == ()
    assert revivify.classes == ("cleric",)

    raise_dead = ruleset.spell("raise_dead")
    assert not raise_dead.is_deferred
    assert raise_dead.level == 5 and raise_dead.casting_time == "action"
    assert raise_dead.range_ft == 5 and raise_dead.effect == "revive"
    assert raise_dead.revive_hp == 1
    assert raise_dead.ends_conditions == ("poisoned",)
    assert raise_dead.classes == ("cleric",)

    resurrection = ruleset.spell("resurrection")
    assert not resurrection.is_deferred
    assert resurrection.level == 7 and resurrection.casting_time == "action"
    assert resurrection.range_ft == 5 and resurrection.effect == "revive"
    assert resurrection.revive_hp == 0
    assert resurrection.ends_conditions == ("poisoned",)
    assert resurrection.classes == ("cleric",)

    true_res = ruleset.spell("true_resurrection")
    assert not true_res.is_deferred
    assert true_res.level == 9 and true_res.casting_time == "action"
    assert true_res.range_ft == 5 and true_res.effect == "revive"
    assert true_res.revive_hp == 0
    assert true_res.ends_conditions == ("poisoned",)
    assert true_res.classes == ("cleric",)


# --- restoration-life-effects Task 5: temp HP and max-HP bonus ----------------


def _temp_hp_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_temp"',
        "name": '"Test Temp"',
        "level": 1,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 0,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"temp_hp"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 600,
        "temp_hp_die_count": 2,
        "temp_hp_die_size": 4,
        "temp_hp_bonus": 4,
        "temp_hp_per_slot": 5,
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def _hp_bonus_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_aid"',
        "name": '"Test Aid"',
        "level": 2,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 30,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"hp_bonus"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 4800,
        "max_targets": 3,
        "hp_bonus": 5,
        "hp_bonus_per_slot": 5,
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def test_temp_hp_and_hp_bonus_rows_validate(tmp_path: Path) -> None:
    temp_dir = tmp_path / "temp-ok"
    temp_dir.mkdir()
    loaded = load_ruleset(
        _minimal_ruleset(
            temp_dir, {"spells.toml": _spell_row(_temp_hp_fields())}
        )
    )
    temp = loaded.spell("test_temp")
    assert temp.effect == "temp_hp" and temp.range_ft == 0
    assert (temp.temp_hp_die_count, temp.temp_hp_die_size) == (2, 4)
    assert (temp.temp_hp_bonus, temp.temp_hp_per_slot) == (4, 5)
    assert temp.duration_rounds == 600

    # Bonus-only temp_hp row (0 dice allowed) is valid too.
    flat_dir = tmp_path / "temp-flat"
    flat_dir.mkdir()
    flat = load_ruleset(
        _minimal_ruleset(
            flat_dir,
            {
                "spells.toml": _spell_row(
                    _temp_hp_fields(
                        temp_hp_die_count=0,
                        temp_hp_die_size=0,
                        temp_hp_bonus=5,
                        temp_hp_per_slot=0,
                    )
                )
            },
        )
    )
    assert flat.spell("test_temp").temp_hp_bonus == 5

    aid_dir = tmp_path / "aid-ok"
    aid_dir.mkdir()
    loaded = load_ruleset(
        _minimal_ruleset(
            aid_dir, {"spells.toml": _spell_row(_hp_bonus_fields())}
        )
    )
    aid = loaded.spell("test_aid")
    assert aid.effect == "hp_bonus" and aid.range_ft == 30
    assert aid.max_targets == 3 and aid.hp_bonus == 5
    assert aid.hp_bonus_per_slot == 5 and aid.duration_rounds == 4800

    invalid_temp = (
        (
            {
                "temp_hp_die_count": 0,
                "temp_hp_die_size": 0,
                "temp_hp_bonus": 0,
                "temp_hp_per_slot": 0,
            },
            "temp_hp",
        ),
        ({"temp_hp_die_size": 5}, "temp_hp_die_size"),
        ({"temp_hp_die_count": 0, "temp_hp_die_size": 4}, "temp_hp_die_size"),
        ({"range_ft": 30}, "range_ft"),
        ({"temp_hp_bonus": -1}, "temp_hp_bonus"),
        ({"temp_hp_per_slot": -1}, "temp_hp_per_slot"),
        (
            {
                "damage_die_count": 1,
                "damage_die_size": 4,
                "damage_type": '"force"',
            },
            "damage dice",
        ),
        ({"ends_conditions": '["blinded"]'}, "ends_conditions"),
    )
    for index, (overrides, match) in enumerate(invalid_temp):
        directory = tmp_path / f"bad-temp-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory,
                    {
                        "spells.toml": _spell_row(
                            _temp_hp_fields(**overrides)
                        )
                    },
                )
            )

    invalid_aid = (
        ({"hp_bonus": 0}, "hp_bonus"),
        ({"hp_bonus_per_slot": -1}, "hp_bonus_per_slot"),
        ({"duration_rounds": 0}, "duration_rounds"),
        (
            {
                "damage_die_count": 1,
                "damage_die_size": 6,
                "damage_type": '"force"',
            },
            "damage dice",
        ),
        ({"save_ability": '"wis"'}, "save_ability"),
        ({"max_targets": -2}, "max_targets"),
    )
    for index, (overrides, match) in enumerate(invalid_aid):
        directory = tmp_path / f"bad-aid-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory,
                    {
                        "spells.toml": _spell_row(
                            _hp_bonus_fields(**overrides)
                        )
                    },
                )
            )

    # Vitality fields are rejected on effects that do not own them.
    for index, (extra, match) in enumerate(
        (
            ({"temp_hp_die_count": 2}, "temp_hp_die_count"),
            ({"temp_hp_bonus": 4}, "temp_hp_bonus"),
            ({"temp_hp_per_slot": 5}, "temp_hp_per_slot"),
            ({"hp_bonus": 5}, "hp_bonus"),
            ({"hp_bonus_per_slot": 5}, "hp_bonus_per_slot"),
        )
    ):
        directory = tmp_path / f"vitality-on-utility-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory,
                    {
                        "spells.toml": _spell_row(
                            _utility_fields(**extra)
                        )
                    },
                )
            )


def test_shipped_vitality_rows_are_active() -> None:
    ruleset = load_ruleset(SHIPPED)

    false_life = ruleset.spell("false_life")
    assert not false_life.is_deferred
    assert false_life.level == 1 and false_life.casting_time == "action"
    assert false_life.range_ft == 0 and false_life.effect == "temp_hp"
    assert false_life.temp_hp_die_count == 2
    assert false_life.temp_hp_die_size == 4
    assert false_life.temp_hp_bonus == 4 and false_life.temp_hp_per_slot == 5
    assert false_life.duration_rounds == 600
    assert false_life.classes == ("wizard",)
    assert false_life.concentration is False

    aid = ruleset.spell("aid")
    assert not aid.is_deferred
    assert aid.level == 2 and aid.casting_time == "action"
    assert aid.range_ft == 30 and aid.effect == "hp_bonus"
    assert aid.max_targets == 3 and aid.hp_bonus == 5
    assert aid.hp_bonus_per_slot == 5 and aid.duration_rounds == 4800
    assert aid.classes == ("cleric",)
    assert aid.concentration is False


# --- reaction-cast spells (reaction-economy Task 3) ---------------------------


def _reaction_buff_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_shield"',
        "name": '"Test Shield"',
        "level": 1,
        "classes": '["fighter"]',
        "casting_time": '"reaction"',
        "range_ft": 0,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"buff"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 0,
        "buff_kind": '"shield"',
        "buff_value": 0,
        "until_turn_start": "true",
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def _counter_spell_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_counterspell"',
        "name": '"Test Counterspell"',
        "level": 3,
        "classes": '["fighter"]',
        "casting_time": '"reaction"',
        "range_ft": 60,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"counter_spell"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 0,
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def _slow_fall_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_feather_fall"',
        "name": '"Test Feather Fall"',
        "level": 1,
        "classes": '["fighter"]',
        "casting_time": '"reaction"',
        "range_ft": 60,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"slow_fall"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 10,
        "max_targets": 5,
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def _load_spell(tmp_path: Path, name: str, fields: dict[str, object]):
    directory = tmp_path / name
    directory.mkdir()
    return load_ruleset(
        _minimal_ruleset(directory, {"spells.toml": _spell_row(fields)})
    )


def test_reaction_casting_time_requires_reaction_effect_shape(tmp_path: Path) -> None:
    shield = _load_spell(tmp_path, "shield", _reaction_buff_fields()).spell(
        "test_shield"
    )
    assert shield.casting_time == "reaction"
    assert shield.effect == "buff" and shield.until_turn_start is True

    counterspell = _load_spell(
        tmp_path, "counterspell", _counter_spell_fields()
    ).spell("test_counterspell")
    assert counterspell.casting_time == "reaction"
    assert counterspell.effect == "counter_spell"

    feather_fall = _load_spell(
        tmp_path, "feather-fall", _slow_fall_fields()
    ).spell("test_feather_fall")
    assert feather_fall.casting_time == "reaction"
    assert feather_fall.effect == "slow_fall"

    invalid = (
        _utility_fields(casting_time='"reaction"'),
        _heal_fields(casting_time='"reaction"'),
        _counter_spell_fields(casting_time='"action"'),
        _slow_fall_fields(casting_time='"action"'),
    )
    for index, fields in enumerate(invalid):
        directory = tmp_path / f"bad-reaction-shape-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match="reaction"):
            load_ruleset(
                _minimal_ruleset(
                    directory, {"spells.toml": _spell_row(fields)}
                )
            )


def test_until_turn_start_requires_nonconcentration_zero_duration_buff(
    tmp_path: Path,
) -> None:
    valid = _load_spell(tmp_path, "valid", _reaction_buff_fields())
    assert valid.spell("test_shield").until_turn_start is True

    invalid = (
        (_reaction_buff_fields(duration_rounds=10), "until_turn_start"),
        (_reaction_buff_fields(concentration="true"), "until_turn_start"),
        (_slow_fall_fields(until_turn_start="true"), "until_turn_start"),
        (_save_buff_fields(until_turn_start="true"), "until_turn_start"),
        (_reaction_buff_fields(until_turn_start='"yes"'), "until_turn_start"),
        (_reaction_buff_fields(until_turn_start="false"), "duration_rounds"),
        (_reaction_buff_fields(until_turn_start=None), "duration_rounds"),
    )
    for index, (fields, match) in enumerate(invalid):
        directory = tmp_path / f"bad-until-turn-start-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory, {"spells.toml": _spell_row(fields)}
                )
            )


def test_slow_fall_requires_duration_and_max_targets(tmp_path: Path) -> None:
    valid = _load_spell(tmp_path, "valid", _slow_fall_fields()).spell(
        "test_feather_fall"
    )
    assert valid.effect == "slow_fall"
    assert valid.duration_rounds == 10 and valid.max_targets == 5
    assert valid.targets_count == 1

    invalid = (
        (_slow_fall_fields(duration_rounds=0), "duration_rounds"),
        (_slow_fall_fields(max_targets=0), "max_targets"),
        (_slow_fall_fields(max_targets=-1), "max_targets"),
        (_slow_fall_fields(max_targets='"five"'), "max_targets"),
        (_slow_fall_fields(targets_count=2), "targets_count"),
        (
            _slow_fall_fields(
                damage_die_count=1,
                damage_die_size=6,
                damage_type='"bludgeoning"',
            ),
            "damage dice",
        ),
        (_slow_fall_fields(save_ability='"dex"'), "save_ability"),
        (_slow_fall_fields(condition='"prone"'), "condition"),
        (_slow_fall_fields(buff_kind='"shield"'), "buff_kind"),
    )
    for index, (fields, match) in enumerate(invalid):
        directory = tmp_path / f"bad-slow-fall-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory, {"spells.toml": _spell_row(fields)}
                )
            )


def test_counter_spell_rejects_extra_fields(tmp_path: Path) -> None:
    valid = _load_spell(
        tmp_path, "valid", _counter_spell_fields()
    ).spell("test_counterspell")
    assert valid.effect == "counter_spell"
    assert valid.level == 3 and valid.range_ft == 60
    assert valid.duration_rounds == 0 and valid.casting_time == "reaction"

    invalid = (
        (_counter_spell_fields(level=2), "level"),
        (_counter_spell_fields(range_ft=30), "range_ft"),
        (_counter_spell_fields(duration_rounds=10), "duration_rounds"),
        (
            _counter_spell_fields(
                damage_die_count=1,
                damage_die_size=6,
                damage_type='"force"',
            ),
            "damage dice",
        ),
        (_counter_spell_fields(save_ability='"con"'), "save_ability"),
        (_counter_spell_fields(save_success='"half"'), "save_success"),
        (_counter_spell_fields(condition='"stunned"'), "condition"),
        (_counter_spell_fields(buff_kind='"shield"'), "buff_kind"),
        (_counter_spell_fields(buff_value=2), "buff_value"),
        (_counter_spell_fields(max_targets=2), "max_targets"),
        (_counter_spell_fields(choices='["shield"]'), "choices"),
        (_counter_spell_fields(until_turn_start="true"), "until_turn_start"),
        (_counter_spell_fields(flat_heal=5), "flat_heal"),
        (_counter_spell_fields(ends_conditions='["blinded"]'), "ends_conditions"),
    )
    for index, (fields, match) in enumerate(invalid):
        directory = tmp_path / f"bad-counter-spell-{index}"
        directory.mkdir()
        with pytest.raises(RulesetError, match=match):
            load_ruleset(
                _minimal_ruleset(
                    directory, {"spells.toml": _spell_row(fields)}
                )
            )


def test_shipped_reaction_spell_rows_are_active() -> None:
    ruleset = load_ruleset(SHIPPED)
    for spell_id in ("feather_fall", "shield", "counterspell"):
        spell = ruleset.spell(spell_id)
        assert not spell.is_deferred, spell_id
        assert spell.status == "active", spell_id
        assert spell.casting_time == "reaction", spell_id
        assert set(spell.classes) == {"wizard"}, spell_id
        assert spell.ritual is False and spell.concentration is False, spell_id
    assert ruleset.spell("shield").until_turn_start is True
    assert ruleset.spell("shield").buff_kind == "shield"
    assert ruleset.spell("feather_fall").until_turn_start is False
    assert ruleset.spell("feather_fall").max_targets == 5
    assert ruleset.spell("feather_fall").duration_rounds == 10
    assert ruleset.spell("counterspell").range_ft == 60
    assert ruleset.spell("counterspell").level == 3


# --- mobility Task 1: buff_value_per_slot ------------------------------------


def test_buff_value_per_slot_validated_on_buff_rows_only(
    tmp_path: Path,
) -> None:
    buff = _load_spell(
        tmp_path,
        "buff",
        _reactive_buff_fields(
            spell_id='"test_fly"',
            name='"Test Fly"',
            level=3,
            range_ft=5,
            concentration="true",
            duration_rounds=100,
            buff_kind='"fly"',
            buff_value=60,
            buff_value_per_slot=20,
            choices=None,
        ),
    ).spell("test_fly")
    assert buff.buff_value == 60 and buff.buff_value_per_slot == 20

    saved = _load_spell(
        tmp_path,
        "save_buff",
        _save_buff_fields(
            spell_id='"test_lev"',
            name='"Test Lev"',
            save_ability='"con"',
            save_success='"none"',
            targets_count=1,
            buff_kind='"levitate"',
            buff_value_per_slot=0,
        ),
    ).spell("test_lev")
    assert saved.buff_value_per_slot == 0

    plain = _load_spell(
        tmp_path,
        "plain",
        _reactive_buff_fields(
            spell_id='"test_plain"',
            name='"Test Plain"',
            level=3,
            range_ft=5,
            concentration="true",
            duration_rounds=100,
            buff_kind='"fly"',
            buff_value=60,
            choices=None,
        ),
    ).spell("test_plain")
    assert plain.buff_value_per_slot == 0

    base_buff = dict(
        level=3,
        range_ft=5,
        concentration="true",
        duration_rounds=100,
        buff_kind='"fly"',
        buff_value=60,
        choices=None,
    )
    cases = {
        "negative": _reactive_buff_fields(
            spell_id='"bad_neg"', name='"Bad Neg"',
            buff_value_per_slot=-1, **base_buff,
        ),
        "non-int": _reactive_buff_fields(
            spell_id='"bad_str"', name='"Bad Str"',
            buff_value_per_slot='"20"', **base_buff,
        ),
        "utility": _utility_fields(buff_value_per_slot=5),
        "utility-zero": _utility_fields(buff_value_per_slot=0),
    }
    for name, fields in cases.items():
        with pytest.raises(RulesetError, match="buff_value_per_slot"):
            _load_spell(tmp_path, name, fields)


# --- mobility Task 2: teleport rows -------------------------------------------


def _teleport_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_misty"',
        "name": '"Test Misty"',
        "level": 2,
        "classes": '["fighter"]',
        "casting_time": '"bonus_action"',
        "range_ft": 0,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"teleport"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 0,
        "teleport_range_ft": 30,
        "teleport_requires_sight": "true",
        "teleport_carries_ally": "false",
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def test_teleport_fields_validated_and_rejected_elsewhere(tmp_path: Path) -> None:
    misty = _load_spell(tmp_path, "misty", _teleport_fields()).spell("test_misty")
    assert misty.effect == "teleport"
    assert misty.casting_time == "bonus_action"
    assert misty.teleport_range_ft == 30
    assert misty.teleport_requires_sight is True
    assert misty.teleport_carries_ally is False

    door = _load_spell(
        tmp_path,
        "door",
        _teleport_fields(
            spell_id='"test_door"',
            name='"Test Door"',
            level=4,
            casting_time='"action"',
            range_ft=500,
            teleport_range_ft=500,
            teleport_requires_sight="false",
            teleport_carries_ally="true",
        ),
    ).spell("test_door")
    assert door.teleport_range_ft == 500
    assert door.teleport_requires_sight is False
    assert door.teleport_carries_ally is True

    defaults = _load_spell(
        tmp_path,
        "defaults",
        _teleport_fields(
            spell_id='"test_defaults"',
            teleport_requires_sight=None,
            teleport_carries_ally=None,
        ),
    ).spell("test_defaults")
    assert defaults.teleport_requires_sight is True
    assert defaults.teleport_carries_ally is False

    invalid = {
        "missing-range": (
            _teleport_fields(teleport_range_ft=None),
            "teleport_range_ft",
        ),
        "zero-range": (
            _teleport_fields(teleport_range_ft=0),
            "teleport_range_ft",
        ),
        "negative-range": (
            _teleport_fields(teleport_range_ft=-5),
            "teleport_range_ft",
        ),
        "string-range": (
            _teleport_fields(teleport_range_ft='"30"'),
            "teleport_range_ft",
        ),
        "bad-sight": (
            _teleport_fields(teleport_requires_sight='"yes"'),
            "teleport_requires_sight",
        ),
        "bad-carry": (
            _teleport_fields(teleport_carries_ally=1),
            "teleport_carries_ally",
        ),
        "aoe": (_teleport_fields(aoe='"sphere(20)"'), "aoe"),
        "concentration": (
            _teleport_fields(concentration="true"),
            "concentration",
        ),
        "duration": (_teleport_fields(duration_rounds=10), "duration_rounds"),
        "dice": (
            _teleport_fields(damage_die_count=1, damage_die_size=6),
            "damage dice",
        ),
        "damage-type": (
            _teleport_fields(damage_type='"fire"'),
            "damage_type",
        ),
        "save-ability": (
            _teleport_fields(save_ability='"dex"'),
            "save_ability",
        ),
        "save-success": (
            _teleport_fields(save_success='"half"'),
            "save_success",
        ),
        "condition": (_teleport_fields(condition='"prone"'), "condition"),
        "buff-kind": (_teleport_fields(buff_kind='"fly"'), "buff_kind"),
        "buff-value": (_teleport_fields(buff_value=2), "buff_value"),
        "buff-slot": (
            _teleport_fields(buff_value_per_slot=1),
            "buff_value_per_slot",
        ),
        "damage-bonus": (_teleport_fields(damage_bonus=1), "damage_bonus"),
        "targets-count": (_teleport_fields(targets_count=2), "targets_count"),
    }
    for name, (fields, match) in invalid.items():
        with pytest.raises(RulesetError, match=match):
            _load_spell(tmp_path, f"bad-{name}", fields)

    rejected_elsewhere = {
        "range": _utility_fields(teleport_range_ft=30),
        "range-zero": _utility_fields(teleport_range_ft=0),
        "sight": _utility_fields(teleport_requires_sight="false"),
        "carry": _utility_fields(teleport_carries_ally="false"),
    }
    for name, fields in rejected_elsewhere.items():
        with pytest.raises(RulesetError, match="teleport"):
            _load_spell(tmp_path, f"elsewhere-{name}", fields)

    shipped = load_ruleset(SHIPPED)
    misty_row = shipped.spell("misty_step")
    assert misty_row.status == "active" and not misty_row.is_deferred
    assert misty_row.level == 2 and misty_row.casting_time == "bonus_action"
    assert misty_row.range_ft == 0 and misty_row.teleport_range_ft == 30
    assert misty_row.teleport_requires_sight is True
    assert misty_row.teleport_carries_ally is False
    assert set(misty_row.classes) == {"wizard"}
    door_row = shipped.spell("dimension_door")
    assert door_row.status == "active" and not door_row.is_deferred
    assert door_row.level == 4 and door_row.casting_time == "action"
    assert door_row.range_ft == 500 and door_row.teleport_range_ft == 500
    assert door_row.teleport_requires_sight is False
    assert door_row.teleport_carries_ally is True
    assert set(door_row.classes) == {"wizard"}


# --- mobility Task 3: blink row -----------------------------------------------


def test_blink_row_loads_as_self_buff(tmp_path: Path) -> None:
    blink = _load_spell(
        tmp_path,
        "blink",
        _reactive_buff_fields(
            spell_id='"test_blink"',
            name='"Test Blink"',
            level=3,
            casting_time='"action"',
            range_ft=0,
            concentration="false",
            duration_rounds=10,
            buff_kind='"blink"',
            buff_value=0,
            choices=None,
        ),
    ).spell("test_blink")
    assert blink.effect == "buff" and blink.buff_kind == "blink"
    assert blink.range_ft == 0 and blink.concentration is False
    assert blink.duration_rounds == 10 and blink.buff_value == 0

    shipped = load_ruleset(SHIPPED).spell("blink")
    assert shipped.status == "active" and not shipped.is_deferred
    assert shipped.level == 3 and shipped.casting_time == "action"
    assert shipped.range_ft == 0 and shipped.aoe == ""
    assert shipped.concentration is False and shipped.duration_rounds == 10
    assert shipped.effect == "buff" and shipped.buff_kind == "blink"
    assert shipped.buff_value == 0
    assert shipped.damage_die_count == 0 and shipped.damage_die_size == 0
    assert shipped.scaling == "none"
    assert set(shipped.classes) == {"wizard"}


# --- mobility Task 4: aoe_save_buff rows --------------------------------------


def _aoe_save_buff_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_gravity"',
        "name": '"Test Gravity"',
        "level": 7,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 100,
        "aoe": '"cylinder(50)"',
        "concentration": "true",
        "ritual": "false",
        "effect": '"aoe_save_buff"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '"dex"',
        "save_success": '"none"',
        "condition": '""',
        "duration_rounds": 10,
        "buff_kind": '"reverse_gravity"',
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def test_aoe_save_buff_requires_cylinder_conc_and_save_fields(
    tmp_path: Path,
) -> None:
    gravity = _load_spell(
        tmp_path, "gravity", _aoe_save_buff_fields()
    ).spell("test_gravity")
    assert gravity.effect == "aoe_save_buff"
    assert gravity.aoe == "cylinder(50)"
    assert gravity.concentration is True and gravity.duration_rounds == 10
    assert gravity.save_ability == "dex" and gravity.save_success == "none"
    assert gravity.buff_kind == "reverse_gravity"
    assert gravity.damage_die_count == 0 and gravity.damage_die_size == 0
    assert gravity.damage_type == ""

    half = _load_spell(
        tmp_path,
        "half",
        _aoe_save_buff_fields(
            spell_id='"test_half_gravity"',
            save_success='"half"',
        ),
    ).spell("test_half_gravity")
    assert half.save_success == "half"

    cases = {
        "empty-aoe": ({"aoe": '""'}, "aoe"),
        "non-concentration": ({"concentration": "false"}, "concentration"),
        "zero-duration": ({"duration_rounds": 0}, "duration_rounds"),
        "missing-save": ({"save_ability": '""'}, "save_ability"),
        "bad-save": ({"save_ability": '"luck"'}, "save_ability"),
        "missing-success": ({"save_success": '""'}, "save_success"),
        "bad-success": ({"save_success": '"quarter"'}, "save_success"),
        "missing-kind": ({"buff_kind": None}, "buff_kind"),
        "unknown-kind": ({"buff_kind": '"not_a_kind"'}, "buff_kind"),
        "dice": (
            {"damage_die_count": 1, "damage_die_size": 6},
            "damage dice",
        ),
        "dice-size": ({"damage_die_size": 6}, "damage dice"),
        "damage-type": ({"damage_type": '"fire"'}, "damage_type"),
        "damage-bonus": ({"damage_bonus": 1}, "damage_bonus"),
        "condition": ({"condition": '"prone"'}, "condition"),
        "repeat-save": ({"repeat_save": "true"}, "repeat_save"),
        "targets-count": ({"targets_count": 2}, "targets_count"),
        "until-turn-start": ({"until_turn_start": "true"}, "until_turn_start"),
    }
    for name, (overrides, match) in cases.items():
        with pytest.raises(RulesetError, match=match):
            _load_spell(
                tmp_path,
                f"bad-{name}",
                _aoe_save_buff_fields(**overrides),
            )

    shipped = load_ruleset(SHIPPED).spell("reverse_gravity")
    assert shipped.status == "active" and not shipped.is_deferred
    assert shipped.level == 7 and shipped.casting_time == "action"
    assert shipped.range_ft == 100 and shipped.aoe == "cylinder(50)"
    assert shipped.concentration is True and shipped.duration_rounds == 10
    assert shipped.effect == "aoe_save_buff"
    assert shipped.save_ability == "dex" and shipped.save_success == "none"
    assert shipped.buff_kind == "reverse_gravity"
    assert shipped.damage_die_count == 0 and shipped.damage_die_size == 0
    assert shipped.damage_type == "" and shipped.scaling == "none"
    assert set(shipped.classes) == {"wizard"}


def test_aoe_save_buff_rejected_on_other_effects(tmp_path: Path) -> None:
    rejected = {
        "utility": _utility_fields(buff_kind='"reverse_gravity"'),
        "utility-known-kind": _utility_fields(buff_kind='"fly"'),
        "save-damage": _utility_fields(
            effect='"aoe_save_damage"',
            damage_die_count=1,
            damage_die_size=6,
            damage_type='"fire"',
            save_ability='"dex"',
            save_success='"none"',
            buff_kind='"reverse_gravity"',
        ),
        "heal": _core_heal_row_with_kind(),
    }
    for name, fields in rejected.items():
        with pytest.raises(RulesetError, match="buff_kind"):
            _load_spell(tmp_path, f"reject-{name}", fields)


def _core_heal_row_with_kind() -> dict[str, object]:
    """A valid flat-heal row that illegally carries a buff_kind."""
    return {
        "spell_id": '"test_heal_kind"',
        "name": '"Test Heal Kind"',
        "level": 1,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 5,
        "aoe": '""',
        "concentration": "false",
        "ritual": "false",
        "effect": '"heal"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '""',
        "save_success": '""',
        "condition": '""',
        "duration_rounds": 0,
        "flat_heal": 5,
        "buff_kind": '"reverse_gravity"',
        "status": '"active"',
    }


# --- mobility Task 5: telekinesis rows ----------------------------------------


def _telekinesis_fields(**overrides: object) -> dict[str, object]:
    fields: dict[str, object] = {
        "spell_id": '"test_telekinesis"',
        "name": '"Test Telekinesis"',
        "level": 5,
        "classes": '["fighter"]',
        "casting_time": '"action"',
        "range_ft": 60,
        "aoe": '""',
        "concentration": "true",
        "ritual": "false",
        "effect": '"telekinesis"',
        "damage_die_count": 0,
        "damage_die_size": 0,
        "damage_type": '""',
        "scaling": '"none"',
        "save_ability": '"str"',
        "save_success": '"none"',
        "condition": '""',
        "duration_rounds": 100,
        "status": '"active"',
    }
    fields.update(overrides)
    return fields


def test_telekinesis_requires_str_save_conc_and_range(tmp_path: Path) -> None:
    spell = _load_spell(
        tmp_path, "telekinesis", _telekinesis_fields()
    ).spell("test_telekinesis")
    assert spell.effect == "telekinesis"
    assert spell.range_ft == 60 and spell.aoe == ""
    assert spell.concentration is True and spell.duration_rounds == 100
    assert spell.save_ability == "str" and spell.save_success == "none"
    assert spell.targets_count == 1
    assert spell.damage_die_count == 0 and spell.damage_die_size == 0
    assert spell.damage_type == "" and spell.scaling == "none"
    assert spell.condition == ""

    cases = {
        "zero-range": ({"range_ft": 0}, "range_ft"),
        "missing-range": ({"range_ft": None}, "range_ft"),
        "area": ({"aoe": '"sphere(20)"'}, "aoe"),
        "non-concentration": ({"concentration": "false"}, "concentration"),
        "zero-duration": ({"duration_rounds": 0}, "duration_rounds"),
        "missing-ability": ({"save_ability": '""'}, "save_ability"),
        "bad-ability": ({"save_ability": '"dex"'}, "save_ability"),
        "unknown-ability": ({"save_ability": '"luck"'}, "save_ability"),
        "missing-success": ({"save_success": '""'}, "save_success"),
        "half-success": ({"save_success": '"half"'}, "save_success"),
        "targets-count": ({"targets_count": 2}, "targets_count"),
        "zero-targets": ({"targets_count": 0}, "targets_count"),
        "condition": ({"condition": '"prone"'}, "condition"),
        "dice": (
            {"damage_die_count": 1, "damage_die_size": 6},
            "damage dice",
        ),
        "dice-size": ({"damage_die_size": 6}, "damage dice"),
        "damage-type": ({"damage_type": '"force"'}, "damage_type"),
        "damage-bonus": ({"damage_bonus": 1}, "damage_bonus"),
        "buff-kind": ({"buff_kind": '"fly"'}, "buff_kind"),
        "buff-value": ({"buff_value": 1}, "buff_value"),
        "repeat-save": ({"repeat_save": "true"}, "repeat_save"),
        "max-targets": ({"max_targets": 2}, "max_targets"),
        "teleport-range": ({"teleport_range_ft": 30}, "teleport_range_ft"),
        "teleport-sight": (
            {"teleport_requires_sight": "true"},
            "teleport_requires_sight",
        ),
        "until-turn-start": ({"until_turn_start": "true"}, "until_turn_start"),
    }
    for name, (overrides, match) in cases.items():
        with pytest.raises(RulesetError, match=match):
            _load_spell(
                tmp_path,
                f"bad-{name}",
                _telekinesis_fields(**overrides),
            )

    shipped = load_ruleset(SHIPPED).spell("telekinesis")
    assert shipped.status == "active" and not shipped.is_deferred
    assert shipped.name == "Telekinesis"
    assert shipped.level == 5 and shipped.casting_time == "action"
    assert shipped.range_ft == 60 and shipped.aoe == ""
    assert shipped.concentration is True and shipped.ritual is False
    assert shipped.duration_rounds == 100
    assert shipped.effect == "telekinesis"
    assert shipped.save_ability == "str" and shipped.save_success == "none"
    assert shipped.condition == ""
    assert shipped.damage_die_count == 0 and shipped.damage_die_size == 0
    assert shipped.damage_type == "" and shipped.scaling == "none"
    assert shipped.targets_count == 1
    assert set(shipped.classes) == {"wizard"}


# --- mobility Task 6: utility mobility rows -----------------------------------


def test_utility_mobility_rows_match_srd() -> None:
    shipped = load_ruleset(SHIPPED)
    expected = {
        # spell_id: (level, range_ft, duration_rounds, ritual)
        "floating_disk": (1, 30, 600, True),
        "knock": (2, 60, 0, False),
        "rope_trick": (2, 5, 600, False),
    }
    for spell_id, (level, range_ft, duration_rounds, ritual) in expected.items():
        row = shipped.spell(spell_id)
        assert row.status == "active" and not row.is_deferred, spell_id
        assert row.level == level, spell_id
        assert row.casting_time == "action", spell_id
        assert row.range_ft == range_ft, spell_id
        assert row.duration_rounds == duration_rounds, spell_id
        assert row.ritual is ritual, spell_id
        assert row.effect == "utility", spell_id
        assert row.concentration is False, spell_id
        assert row.aoe == "", spell_id
        assert row.scaling == "none", spell_id
        assert row.save_ability == "", spell_id
        assert row.save_success == "", spell_id
        assert row.condition == "", spell_id
        assert row.damage_die_count == 0 and row.damage_die_size == 0, spell_id
        assert row.damage_type == "", spell_id
        assert set(row.classes) == {"wizard"}, spell_id
