"""R9 9a: spell data, slot tables, and class spellcasting behind the Ruleset port."""

from pathlib import Path

import pytest

from domain.rules.ruleset import Ruleset
from infrastructure.rules.loader import RulesetError, load_ruleset

DATA = Path("data/rules/dnd5e-srd-5.2")


@pytest.fixture(scope="module")
def ruleset() -> Ruleset:
    return load_ruleset(DATA)


def test_loads_spell_and_slot_tables(ruleset):
    fb = ruleset.spell("fire_bolt")
    assert fb.level == 0 and fb.effect == "spell_attack_damage"
    assert fb.damage_die_size == 10 and fb.damage_type == "fire"
    full = ruleset.slot_table("full", 1)
    assert full.slots[0] == 2 and full.slots[1] == 0


def test_spells_for_class_membership(ruleset):
    ids = {s.spell_id for s in ruleset.spells_for("wizard")}
    assert "fire_bolt" in ids and "sacred_flame" not in ids


def test_deferred_spell_loads_but_is_flagged(ruleset):
    row = ruleset.spell("wish")  # ships deferred in 9a data
    assert row.is_deferred


def test_unknown_effect_rejected(tmp_path):
    (tmp_path / "ruleset.toml").write_text(
        'id = "t"\nname = "t"\n[grid]\ndiagonal_rule = "5_10_5"\n'
    )
    (tmp_path / "spells.toml").write_text(
        '[[spell]]\nspell_id = "x"\nname = "X"\nlevel = 0\nclasses = ["wizard"]\n'
        'casting_time = "action"\nrange_ft = 30\naoe = ""\nconcentration = false\n'
        "ritual = false\n"
        'effect = "banana"\nstatus = "active"\n'
    )
    with pytest.raises(RulesetError, match="effect"):
        load_ruleset(tmp_path)


# --- Controller rulings beyond the brief -------------------------------------


def test_full_caster_slot_table_matches_srd_through_level_20(ruleset):
    expected = {
        1: [2, 0, 0, 0, 0, 0, 0, 0, 0],
        2: [3, 0, 0, 0, 0, 0, 0, 0, 0],
        3: [4, 2, 0, 0, 0, 0, 0, 0, 0],
        4: [4, 3, 0, 0, 0, 0, 0, 0, 0],
        5: [4, 3, 2, 0, 0, 0, 0, 0, 0],
        6: [4, 3, 3, 0, 0, 0, 0, 0, 0],
        7: [4, 3, 3, 1, 0, 0, 0, 0, 0],
        8: [4, 3, 3, 2, 0, 0, 0, 0, 0],
        9: [4, 3, 3, 3, 1, 0, 0, 0, 0],
        10: [4, 3, 3, 3, 2, 0, 0, 0, 0],
        11: [4, 3, 3, 3, 2, 1, 0, 0, 0],
        12: [4, 3, 3, 3, 2, 1, 0, 0, 0],
        13: [4, 3, 3, 3, 2, 1, 1, 0, 0],
        14: [4, 3, 3, 3, 2, 1, 1, 0, 0],
        15: [4, 3, 3, 3, 2, 1, 1, 1, 0],
        16: [4, 3, 3, 3, 2, 1, 1, 1, 0],
        17: [4, 3, 3, 3, 2, 1, 1, 1, 1],
        18: [4, 3, 3, 3, 3, 1, 1, 1, 1],
        19: [4, 3, 3, 3, 3, 2, 1, 1, 1],
        20: [4, 3, 3, 3, 3, 2, 2, 1, 1],
    }
    for level, slots in expected.items():
        table = ruleset.slot_table("full", level)
        assert table.caster_type == "full"
        assert list(table.slots) == slots, f"level {level}"


def test_unknown_caster_type_or_level_slot_table_raises(ruleset):
    with pytest.raises(RulesetError):
        ruleset.slot_table("half", 1)
    with pytest.raises(RulesetError):
        ruleset.slot_table("full", 21)


def test_nine_a_spell_set_values(ruleset):
    missile = ruleset.spell("magic_missile")
    assert missile.effect == "auto_damage"
    assert missile.damage_die_count == 3 and missile.damage_die_size == 4
    assert missile.damage_bonus == 3 and missile.damage_type == "force"

    wave = ruleset.spell("thunderwave")
    assert wave.effect == "aoe_save_damage"
    assert wave.aoe == "cube(15)" and wave.range_ft == 0
    assert wave.save_ability == "con" and wave.save_success == "half"
    assert wave.damage_die_count == 2 and wave.damage_die_size == 8

    ball = ruleset.spell("fireball")
    assert ball.level == 3 and ball.aoe == "sphere(20)"
    assert ball.scaling == "slot_level" and ball.save_ability == "dex"

    bolt = ruleset.spell("guiding_bolt")
    assert bolt.effect == "spell_attack_damage" and bolt.scaling == "slot_level"
    assert bolt.damage_die_count == 4 and bolt.damage_die_size == 6

    flame = ruleset.spell("sacred_flame")
    assert flame.save_ability == "dex" and flame.save_success == "none"


def test_spells_for_excludes_deferred_and_other_classes(ruleset):
    wizard_ids = {s.spell_id for s in ruleset.spells_for("wizard")}
    assert "wish" not in wizard_ids  # deferred rows are uncastable
    cleric_ids = {s.spell_id for s in ruleset.spells_for("cleric")}
    assert "sacred_flame" in cleric_ids and "guiding_bolt" in cleric_ids
    with pytest.raises(RulesetError):
        ruleset.spells_for("fighter")  # caster_type none: no spells defined
    with pytest.raises(RulesetError):
        ruleset.spells_for("bard")  # unknown class id


def test_unknown_spell_id_raises(ruleset):
    with pytest.raises(RulesetError):
        ruleset.spell("fireball2")


def test_malformed_aoe_is_a_load_error(tmp_path):
    (tmp_path / "ruleset.toml").write_text(
        'id = "t"\nname = "t"\n[grid]\ndiagonal_rule = "5_10_5"\n'
    )
    (tmp_path / "spells.toml").write_text(
        '[[spell]]\nspell_id = "x"\nname = "X"\nlevel = 0\nclasses = ["wizard"]\n'
        'casting_time = "action"\nrange_ft = 30\naoe = "sphere(abc)"\n'
        'concentration = false\nritual = false\neffect = "spell_attack_damage"\n'
        'damage_die_count = 1\ndamage_die_size = 10\ndamage_type = "fire"\n'
        'scaling = "cantrip"\nstatus = "active"\n'
    )
    with pytest.raises(RulesetError, match="aoe"):
        load_ruleset(tmp_path)


def test_starting_spells_cross_validate(tmp_path):
    (tmp_path / "ruleset.toml").write_text(
        'id = "t"\nname = "t"\n[grid]\ndiagonal_rule = "5_10_5"\n'
    )
    (tmp_path / "spells.toml").write_text(
        "slot_table = []\n"
        '[[spell]]\nspell_id = "fb"\nname = "FB"\nlevel = 0\nclasses = ["wizard"]\n'
        'casting_time = "action"\nrange_ft = 120\naoe = ""\nconcentration = false\n'
        "ritual = false\n"
        'effect = "spell_attack_damage"\ndamage_die_count = 1\n'
        'damage_die_size = 10\ndamage_type = "fire"\nscaling = "cantrip"\n'
        'status = "active"\n'
    )
    (tmp_path / "classes.toml").write_text(
        '[[class]]\nclass_id = "wizard"\nname = "Wizard"\nhit_die_size = 6\n'
        'caster_type = "full"\nspellcasting_ability = "intelligence"\n'
        "preparation = \"known_list\"\n"
        "cantrips_known = [3,3,3,4,4,4,4,4,4,4,5,5,5,5,5,5,5,5,5,5]\n"
        "prepared_count = [0,2,3,4,4,4,4,5,5,5,6,6,6,6,7,7,7,8,8,8]\n"
    )
    (tmp_path / "starting_spells.toml").write_text(
        '[[starting_spells]]\nclass_id = "wizard"\ncantrips = ["fb"]\n'
        'prepared = ["no_such_spell"]\n'
    )
    with pytest.raises(RulesetError, match="no_such_spell"):
        load_ruleset(tmp_path)


def test_starting_spells_reject_spell_from_another_class(tmp_path):
    (tmp_path / "ruleset.toml").write_text(
        'id = "t"\nname = "t"\n[grid]\ndiagonal_rule = "5_10_5"\n'
    )
    (tmp_path / "spells.toml").write_text(
        "slot_table = []\n"
        '[[spell]]\nspell_id = "fb"\nname = "FB"\nlevel = 0\nclasses = ["wizard"]\n'
        'casting_time = "action"\nrange_ft = 120\naoe = ""\nconcentration = false\n'
        "ritual = false\n"
        'effect = "spell_attack_damage"\ndamage_die_count = 1\n'
        'damage_die_size = 10\ndamage_type = "fire"\nscaling = "cantrip"\n'
        'status = "active"\n'
    )
    (tmp_path / "classes.toml").write_text(
        '[[class]]\nclass_id = "wizard"\nname = "Wizard"\nhit_die_size = 6\n'
        'caster_type = "full"\nspellcasting_ability = "intelligence"\n'
        "preparation = \"known_list\"\n"
        "cantrips_known = [3,3,3,4,4,4,4,4,4,4,5,5,5,5,5,5,5,5,5,5]\n"
        "prepared_count = [0,2,3,4,4,4,4,5,5,5,6,6,6,6,7,7,7,8,8,8]\n"
    )
    (tmp_path / "starting_spells.toml").write_text(
        '[[starting_spells]]\nclass_id = "cleric"\ncantrips = ["fb"]\nprepared = []\n'
    )
    with pytest.raises(RulesetError, match="cleric"):
        load_ruleset(tmp_path)


def test_shipped_starting_spells_load_and_match_classes(ruleset):
    wizard = ruleset.character_class("wizard")
    assert wizard.caster_type == "full"
    assert wizard.spellcasting_ability == "intelligence"
    assert wizard.preparation == "known_list"
    assert wizard.cantrips_known[0] == 3 and wizard.cantrips_known[10] == 5
    assert wizard.prepared_count[0] == 0 and wizard.prepared_count[19] == 8
    cleric = ruleset.character_class("cleric")
    assert cleric.spellcasting_ability == "wisdom"
    assert cleric.preparation == "whole_list"
    assert cleric.prepared_count[0] == 1 and cleric.prepared_count[19] == 20
    fighter = ruleset.character_class("fighter")
    assert fighter.caster_type == "none" and fighter.cantrips_known == ()

# --- Task 12: full SRD 5.2 wizard/cleric list + coverage (9d) --------------------
# The curated SRD 5.2 wizard+cleric spell-id list (CC-BY-4.0; the NOTICE in
# data/rules/ covers this directory), one id per row, ordered by level then id.
SRD_WIZARD_CLERIC_IDS: tuple[str, ...] = (
# level 0
    "acid_splash",
    "chill_touch",
    "dancing_lights",
    "elementalism",
    "fire_bolt",
    "guidance",
    "light",
    "mage_hand",
    "mending",
    "message",
    "minor_illusion",
    "poison_spray",
    "prestidigitation",
    "ray_of_frost",
    "resistance",
    "sacred_flame",
    "shocking_grasp",
    "spare_the_dying",
    "thaumaturgy",
    "true_strike",

# level 1
    "alarm",
    "bane",
    "bless",
    "burning_hands",
    "charm_person",
    "chromatic_orb",
    "color_spray",
    "command",
    "comprehend_languages",
    "create_or_destroy_water",
    "cure_wounds",
    "detect_evil_and_good",
    "detect_magic",
    "detect_poison_and_disease",
    "disguise_self",
    "expeditious_retreat",
    "false_life",
    "feather_fall",
    "find_familiar",
    "floating_disk",
    "fog_cloud",
    "grease",
    "guiding_bolt",
    "healing_word",
    "hideous_laughter",
    "ice_knife",
    "identify",
    "illusory_script",
    "inflict_wounds",
    "jump",
    "longstrider",
    "mage_armor",
    "magic_missile",
    "protection_from_evil_and_good",
    "purify_food_and_drink",
    "ray_of_sickness",
    "sanctuary",
    "shield",
    "shield_of_faith",
    "silent_image",
    "sleep",
    "thunderwave",
    "unseen_servant",

# level 2
    "acid_arrow",
    "aid",
    "alter_self",
    "arcane_lock",
    "arcanists_magic_aura",
    "augury",
    "blindness_deafness",
    "blur",
    "calm_emotions",
    "continual_flame",
    "darkness",
    "darkvision",
    "detect_thoughts",
    "dragons_breath",
    "enhance_ability",
    "enlarge_reduce",
    "find_traps",
    "flaming_sphere",
    "gentle_repose",
    "gust_of_wind",
    "hold_person",
    "invisibility",
    "knock",
    "lesser_restoration",
    "levitate",
    "locate_object",
    "magic_mouth",
    "magic_weapon",
    "mind_spike",
    "mirror_image",
    "misty_step",
    "phantasmal_force",
    "prayer_of_healing",
    "protection_from_poison",
    "ray_of_enfeeblement",
    "rope_trick",
    "scorching_ray",
    "see_invisibility",
    "shatter",
    "silence",
    "spider_climb",
    "spiritual_weapon",
    "suggestion",
    "warding_bond",
    "web",
    "zone_of_truth",

# level 3
    "animate_dead",
    "beacon_of_hope",
    "bestow_curse",
    "blink",
    "clairvoyance",
    "counterspell",
    "create_food_and_water",
    "daylight",
    "dispel_magic",
    "fear",
    "fireball",
    "fly",
    "gaseous_form",
    "glyph_of_warding",
    "haste",
    "hypnotic_pattern",
    "lightning_bolt",
    "magic_circle",
    "major_image",
    "mass_healing_word",
    "meld_into_stone",
    "nondetection",
    "phantom_steed",
    "protection_from_energy",
    "remove_curse",
    "revivify",
    "sending",
    "sleet_storm",
    "slow",
    "speak_with_dead",
    "spirit_guardians",
    "stinking_cloud",
    "tiny_hut",
    "tongues",
    "vampiric_touch",
    "water_breathing",
    "water_walk",

# level 4
    "arcane_eye",
    "aura_of_life",
    "banishment",
    "black_tentacles",
    "blight",
    "charm_monster",
    "confusion",
    "conjure_minor_elementals",
    "control_water",
    "death_ward",
    "dimension_door",
    "divination",
    "fabricate",
    "faithful_hound",
    "fire_shield",
    "freedom_of_movement",
    "greater_invisibility",
    "guardian_of_faith",
    "hallucinatory_terrain",
    "ice_storm",
    "locate_creature",
    "phantasmal_killer",
    "polymorph",
    "private_sanctum",
    "resilient_sphere",
    "secret_chest",
    "stone_shape",
    "stoneskin",
    "vitriolic_sphere",
    "wall_of_fire",

# level 5
    "animate_objects",
    "arcane_hand",
    "cloudkill",
    "commune",
    "cone_of_cold",
    "conjure_elemental",
    "contact_other_plane",
    "contagion",
    "creation",
    "dispel_evil_and_good",
    "dominate_person",
    "dream",
    "flame_strike",
    "geas",
    "greater_restoration",
    "hallow",
    "hold_monster",
    "insect_plague",
    "legend_lore",
    "mass_cure_wounds",
    "mislead",
    "modify_memory",
    "passwall",
    "planar_binding",
    "raise_dead",
    "scrying",
    "seeming",
    "summon_dragon",
    "telekinesis",
    "telepathic_bond",
    "teleportation_circle",
    "wall_of_force",
    "wall_of_stone",

# level 6
    "blade_barrier",
    "chain_lightning",
    "circle_of_death",
    "contingency",
    "create_undead",
    "disintegrate",
    "eyebite",
    "find_the_path",
    "flesh_to_stone",
    "forbiddance",
    "freezing_sphere",
    "globe_of_invulnerability",
    "guards_and_wards",
    "harm",
    "heal",
    "heroes_feast",
    "instant_summons",
    "irresistible_dance",
    "magic_jar",
    "mass_suggestion",
    "move_earth",
    "planar_ally",
    "programmed_illusion",
    "sunbeam",
    "true_seeing",
    "wall_of_ice",
    "word_of_recall",

# level 7
    "arcane_sword",
    "conjure_celestial",
    "delayed_blast_fireball",
    "divine_word",
    "etherealness",
    "finger_of_death",
    "fire_storm",
    "forcecage",
    "magnificent_mansion",
    "mirage_arcane",
    "plane_shift",
    "prismatic_spray",
    "project_image",
    "regenerate",
    "resurrection",
    "reverse_gravity",
    "sequester",
    "simulacrum",
    "symbol",
    "teleport",

# level 8
    "antimagic_field",
    "antipathy_sympathy",
    "befuddlement",
    "clone",
    "control_weather",
    "demiplane",
    "dominate_monster",
    "earthquake",
    "holy_aura",
    "incendiary_cloud",
    "maze",
    "mind_blank",
    "power_word_stun",
    "sunburst",

# level 9
    "astral_projection",
    "foresight",
    "gate",
    "imprisonment",
    "mass_heal",
    "meteor_swarm",
    "power_word_heal",
    "power_word_kill",
    "prismatic_wall",
    "shapechange",
    "time_stop",
    "true_polymorph",
    "true_resurrection",
    "weird",
    "wish",
)


def test_every_srd_wizard_cleric_spell_is_present(ruleset):
    for spell_id in SRD_WIZARD_CLERIC_IDS:
        row = ruleset.spell(spell_id)  # raises RulesetError if missing
        assert row.name
        assert "wizard" in row.classes or "cleric" in row.classes


def test_active_rows_carry_full_effect_data(ruleset):
    from domain.rules.spells import SPELL_EFFECTS
    for spell_id in SRD_WIZARD_CLERIC_IDS:
        row = ruleset.spell(spell_id)
        if row.is_deferred:
            assert row.deferred_reason
        else:
            assert row.effect in SPELL_EFFECTS
            assert row.casting_time


def test_deferred_rows_load_and_are_uncastable(ruleset):
    assert ruleset.spell("wish").is_deferred
    for spell_id in SRD_WIZARD_CLERIC_IDS:
        row = ruleset.spell(spell_id)
        if row.is_deferred:
            assert row not in ruleset.spells_for(row.classes[0])


def test_spell_coverage_counts(ruleset):
    from infrastructure.rules.loader import spell_coverage
    active, deferred = spell_coverage(ruleset)
    assert active >= 40 and deferred >= 10
    assert active + deferred == len(SRD_WIZARD_CLERIC_IDS)


def test_restoration_heal_rows_are_active_and_carry_fields(ruleset):
    heal = ruleset.spell("heal")
    assert not heal.is_deferred
    assert heal.effect == "heal" and heal.level == 6
    assert heal.casting_time == "action" and heal.range_ft == 60
    assert heal.flat_heal == 70 and heal.flat_heal_per_slot == 10
    assert heal.damage_die_count == 0 and heal.damage_type == ""
    assert heal.scaling == "none"
    assert heal.ends_conditions == (
        "blinded",
        "charmed",
        "deafened",
        "frightened",
        "paralyzed",
        "poisoned",
    )
    assert heal.classes == ("cleric",)

    mass_heal = ruleset.spell("mass_heal")
    assert not mass_heal.is_deferred
    assert mass_heal.effect == "heal" and mass_heal.level == 9
    assert mass_heal.heal_pool == 700 and mass_heal.max_targets == -1
    assert mass_heal.scaling == "none" and mass_heal.damage_die_count == 0
    assert mass_heal.ends_conditions == heal.ends_conditions
    assert mass_heal.classes == ("cleric",)

    power_word = ruleset.spell("power_word_heal")
    assert not power_word.is_deferred
    assert power_word.effect == "heal" and power_word.level == 9
    assert power_word.heal_to_max is True
    assert power_word.ends_conditions == (
        "charmed",
        "frightened",
        "paralyzed",
        "stunned",
    )
    assert power_word.classes == ("cleric",)

    regenerate = ruleset.spell("regenerate")
    assert not regenerate.is_deferred
    assert regenerate.effect == "heal" and regenerate.level == 7
    assert regenerate.damage_die_count == 4 and regenerate.damage_die_size == 8
    assert regenerate.damage_type == "healing"
    assert regenerate.heal_dice_bonus == 15
    assert regenerate.heal_uses_caster_modifier is False
    assert regenerate.duration_rounds == 4800
    assert regenerate.scaling == "none"
    assert regenerate.classes == ("cleric",)
