import pytest

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.common.errors import ValidationError
from domain.common.ids import CharacterId
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.skills import SkillType


def _longsword() -> Weapon:
    return Weapon(
        weapon_id="longsword", name="Longsword", damage_die_count=1, damage_die_size=8
    )


def _scores(**overrides: int) -> AbilityScores:
    values = {
        "strength": 16,
        "dexterity": 13,
        "constitution": 15,
        "intelligence": 10,
        "wisdom": 12,
        "charisma": 9,
    }
    values.update(overrides)
    return AbilityScores(**values)


def _character(**overrides: object) -> Character:
    params: dict[str, object] = {
        "id": CharacterId.generate(),
        "name": "Arin",
        "character_type": CharacterType.PLAYER_CHARACTER,
        "character_class": CharacterClass.FIGHTER,
        "level": 1,
        "ability_scores": _scores(),
        "armor_class": 16,
        "speed_ft": 30,
        "hit_points": HitPoints(current=12, maximum=12),
    }
    params.update(overrides)
    return Character(**params)  # type: ignore[arg-type]


def test_character_holds_core_state() -> None:
    arin = _character()
    assert arin.name == "Arin"
    assert arin.character_class is CharacterClass.FIGHTER
    assert arin.is_defeated() is False
    assert arin.conditions == ()


def test_monster_does_not_require_a_class() -> None:
    goblin = _character(
        name="Goblin",
        character_type=CharacterType.MONSTER,
        character_class=None,
        ability_scores=_scores(
            strength=8, dexterity=14, constitution=10, wisdom=8, charisma=8
        ),
        armor_class=13,
        hit_points=HitPoints(current=7, maximum=7),
    )
    assert goblin.character_class is None


def test_player_character_requires_a_class() -> None:
    with pytest.raises(ValidationError):
        _character(character_class=None)


def test_character_range_validation() -> None:
    with pytest.raises(ValidationError):
        _character(level=0)
    with pytest.raises(ValidationError):
        _character(armor_class=0)
    with pytest.raises(ValidationError):
        _character(armor_class=31)
    with pytest.raises(ValidationError):
        _character(speed_ft=0)
    with pytest.raises(ValidationError):
        _character(name="   ")


def test_apply_damage_and_healing_go_through_domain_methods() -> None:
    arin = _character()
    arin.apply_damage(5)
    assert arin.hit_points.current == 7
    arin.apply_healing(2)
    assert arin.hit_points.current == 9
    arin.apply_damage(99)
    assert arin.is_defeated() is True


def test_conditions_add_and_remove() -> None:
    arin = _character()
    arin.add_condition(ActiveCondition(type=ConditionType.PRONE))
    arin.add_condition(ActiveCondition(type=ConditionType.PRONE))  # idempotent
    assert arin.conditions == (ActiveCondition(type=ConditionType.PRONE),)
    arin.remove_condition(ConditionType.PRONE)
    assert arin.conditions == ()
    with pytest.raises(ValidationError):
        arin.remove_condition(ConditionType.PRONE)


def test_has_condition_reports_presence_by_type() -> None:
    arin = _character()
    assert arin.has_condition(ConditionType.POISONED) is False
    arin.add_condition(ActiveCondition(type=ConditionType.POISONED))
    assert arin.has_condition(ConditionType.POISONED) is True


def test_reapplying_a_condition_is_idempotent() -> None:
    arin = _character()
    condition = ActiveCondition(type=ConditionType.POISONED, save_dc=11)
    arin.add_condition(condition)
    arin.add_condition(ActiveCondition(type=ConditionType.POISONED))  # no-op
    assert arin.conditions == (condition,)


def test_equipped_weapon_defaults_to_none() -> None:
    assert _character().equipped_weapon is None
    assert _character(equipped_weapon=_longsword()).equipped_weapon is not None


def test_ability_scores_are_usable_through_character() -> None:
    arin = _character()
    assert arin.ability_scores.modifier(AbilityType.STRENGTH) == 3


def test_skill_proficiencies_default_empty_and_hold_a_frozenset() -> None:
    arin = _character()
    assert arin.skill_proficiencies == frozenset()
    skilled = _character(
        skill_proficiencies=frozenset({SkillType.ATHLETICS, SkillType.STEALTH})
    )
    assert skilled.skill_proficiencies == frozenset(
        {SkillType.ATHLETICS, SkillType.STEALTH}
    )


def test_is_dead_requires_three_failures() -> None:
    arin = _character()
    assert not arin.is_dead()          # alive
    arin.apply_damage(999)             # down, not dead
    assert not arin.is_dead()


def test_mark_dead_confirms_death_only_at_zero_hp() -> None:
    arin = _character()
    arin.apply_damage(999)             # down
    assert not arin.is_dead()          # still not dead
    arin.mark_dead()                   # the engine confirms death (R5)
    assert arin.is_dead()              # hp == 0 AND marked
    assert arin.is_defeated()          # still "down" as well


# -- progression state (R8 Task 2) --------------------------------------------


def test_progression_fields_default_to_zero() -> None:
    arin = _character()
    assert arin.xp == 0
    assert arin.xp_value == 0
    assert arin.hit_dice_total == 0
    assert arin.hit_dice_spent == 0
    assert arin.pending_asi == 0


def test_gain_xp_accumulates_and_rejects_negative() -> None:
    arin = _character()
    arin.gain_xp(300)
    assert arin.xp == 300
    arin.gain_xp(50)
    assert arin.xp == 350
    with pytest.raises(ValidationError):
        arin.gain_xp(-1)


def test_apply_level_up_raises_level_and_hp_and_returns_amount() -> None:
    arin = _character()
    assert arin.apply_level_up(6) == 6
    assert arin.level == 2
    assert arin.hit_points.maximum == 18
    assert arin.hit_points.current == 18


def test_apply_level_up_rejects_non_positive_hp_gained() -> None:
    arin = _character()
    with pytest.raises(ValidationError):
        arin.apply_level_up(0)
    with pytest.raises(ValidationError):
        arin.apply_level_up(-3)


def test_apply_level_up_past_max_level_raises() -> None:
    arin = _character(level=20)
    with pytest.raises(ValidationError):
        arin.apply_level_up(1)


def test_apply_level_up_queues_asi_at_asi_levels() -> None:
    arin = _character(level=3)
    arin.apply_level_up(1)             # level 4: ASI level
    assert arin.pending_asi == 2
    arin.apply_level_up(1)             # level 5: not an ASI level
    assert arin.pending_asi == 2
    arin.apply_level_up(1)
    arin.apply_level_up(1)
    arin.apply_level_up(1)             # level 8: ASI level again
    assert arin.pending_asi == 4


def test_apply_level_up_adds_one_hit_die() -> None:
    arin = _character()
    arin.apply_level_up(2)
    assert arin.hit_dice_total == 1
    assert arin.available_hit_dice() == 1


def test_hit_dice_spend_available_restore_arithmetic() -> None:
    arin = _character(level=4)
    arin.hit_dice_total = 4
    arin.spend_hit_dice(2)
    assert arin.hit_dice_spent == 2
    assert arin.available_hit_dice() == 2
    arin.restore_hit_dice(1)
    assert arin.hit_dice_spent == 1
    assert arin.available_hit_dice() == 3
    arin.restore_hit_dice(5)           # floored at 0 spent
    assert arin.hit_dice_spent == 0
    assert arin.available_hit_dice() == 4


def test_spend_hit_dice_rejects_invalid_amounts() -> None:
    arin = _character(level=2)
    arin.hit_dice_total = 2
    with pytest.raises(ValidationError):
        arin.spend_hit_dice(-1)
    with pytest.raises(ValidationError):
        arin.spend_hit_dice(3)         # more than available
    arin.spend_hit_dice(2)
    assert arin.available_hit_dice() == 0


def test_restore_hit_dice_rejects_negative() -> None:
    arin = _character()
    with pytest.raises(ValidationError):
        arin.restore_hit_dice(-1)


def test_apply_asi_bumps_scores_and_consumes_pending_points() -> None:
    arin = _character(level=4)
    arin.pending_asi = 2
    arin.apply_asi({"strength": 1, "dexterity": 1})
    assert arin.ability_scores.strength == 17
    assert arin.ability_scores.dexterity == 14
    assert arin.pending_asi == 0


def test_apply_asi_matches_ability_names_case_insensitively() -> None:
    arin = _character(level=4)
    arin.pending_asi = 1
    arin.apply_asi({"Wisdom": 1})
    assert arin.ability_scores.wisdom == 13


def test_apply_asi_rejects_spending_more_than_pending() -> None:
    arin = _character(level=4)
    arin.pending_asi = 1
    with pytest.raises(ValidationError):
        arin.apply_asi({"strength": 2})
    assert arin.pending_asi == 1       # nothing consumed on failure


def test_apply_asi_rejects_scores_past_twenty() -> None:
    arin = _character(level=4)
    arin.pending_asi = 2
    arin.apply_asi({"strength": 2})    # 16 -> 18 is fine
    assert arin.pending_asi == 0

    arin.pending_asi = 2
    arin.apply_asi({"strength": 2})    # 18 -> 20 reaches the cap exactly
    assert arin.ability_scores.strength == 20

    arin.pending_asi = 1
    with pytest.raises(ValidationError):
        arin.apply_asi({"strength": 1})  # 20 -> 21 exceeds the cap
    assert arin.pending_asi == 1       # nothing consumed on failure


def test_apply_asi_rejects_unknown_ability_names() -> None:
    arin = _character(level=4)
    arin.pending_asi = 2
    with pytest.raises(ValidationError):
        arin.apply_asi({"luck": 1})
    assert arin.pending_asi == 2


def test_apply_asi_rejects_negative_bumps() -> None:
    arin = _character(level=4)
    arin.pending_asi = 2
    with pytest.raises(ValidationError):
        arin.apply_asi({"strength": -1})


def test_apply_asi_with_no_bumps_is_a_noop() -> None:
    arin = _character(level=4)
    arin.pending_asi = 2
    arin.apply_asi({})
    assert arin.pending_asi == 2
    assert arin.ability_scores.strength == 16
