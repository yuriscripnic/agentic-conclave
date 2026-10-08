# tests/domain/test_conditions.py
from domain.character.abilities import AbilityType
from domain.rules.conditions import (
    EFFECTS,
    ActiveCondition,
    ConditionEffects,
    ConditionType,
    combine,
    effects_for,
    find,
    has,
)
from domain.rules.dice import RollMode


def test_every_in_scope_condition_has_a_row() -> None:
    assert set(EFFECTS) == set(ConditionType)


def test_blinded_row_matches_srd() -> None:
    row = EFFECTS[ConditionType.BLINDED]
    assert row.attacks_against_you is RollMode.ADVANTAGE
    assert row.your_attack_rolls is RollMode.DISADVANTAGE
    assert row.auto_fail_checks_sight is True


def test_poisoned_and_restrained_rows_match_srd() -> None:
    poisoned = EFFECTS[ConditionType.POISONED]
    assert poisoned.your_attack_rolls is RollMode.DISADVANTAGE
    assert poisoned.your_ability_checks is RollMode.DISADVANTAGE
    restrained = EFFECTS[ConditionType.RESTRAINED]
    assert restrained.attacks_against_you is RollMode.ADVANTAGE
    assert restrained.your_attack_rolls is RollMode.DISADVANTAGE
    assert restrained.auto_fail_saves == frozenset({AbilityType.DEXTERITY})
    assert restrained.speed_zero is True


def test_paralyzed_row_has_auto_crit_and_save_failures() -> None:
    row = EFFECTS[ConditionType.PARALYZED]
    assert row.attacks_within_5ft_auto_crit is True
    assert row.attacks_within_5ft_advantage is True
    assert row.auto_fail_saves == frozenset(
        {AbilityType.STRENGTH, AbilityType.DEXTERITY}
    )
    assert row.speed_zero is True
    assert row.blocks_actions is True


def test_deafened_row_is_hearing_auto_fail_only() -> None:
    row = EFFECTS[ConditionType.DEAFENED]
    assert row.auto_fail_checks_hearing is True
    assert row == ConditionEffects(auto_fail_checks_hearing=True)


def test_frightened_row_is_disadvantage_on_attacks_and_checks() -> None:
    row = EFFECTS[ConditionType.FRIGHTENED]
    assert row.your_attack_rolls is RollMode.DISADVANTAGE
    assert row.your_ability_checks is RollMode.DISADVANTAGE
    assert row.attacks_against_you is RollMode.NORMAL


def test_incapacitated_row_blocks_actions_only() -> None:
    row = EFFECTS[ConditionType.INCAPACITATED]
    assert row == ConditionEffects(blocks_actions=True)


def test_invisible_row_matches_srd() -> None:
    row = EFFECTS[ConditionType.INVISIBLE]
    assert row.attacks_against_you is RollMode.DISADVANTAGE
    assert row.your_attack_rolls is RollMode.ADVANTAGE


def test_prone_row_matches_srd() -> None:
    row = EFFECTS[ConditionType.PRONE]
    assert row.attacks_against_you is RollMode.DISADVANTAGE
    assert row.your_attack_rolls is RollMode.DISADVANTAGE
    assert row.attacks_within_5ft_advantage is True


def test_stunned_row_matches_srd() -> None:
    row = EFFECTS[ConditionType.STUNNED]
    assert row.attacks_against_you is RollMode.ADVANTAGE
    assert row.auto_fail_saves == frozenset(
        {AbilityType.STRENGTH, AbilityType.DEXTERITY}
    )
    assert row.blocks_actions is True
    assert row.attacks_within_5ft_advantage is True


class TestCombine:
    def test_empty_rows_give_no_effect(self) -> None:
        assert combine([]) == ConditionEffects()

    def test_advantage_and_disadvantage_cancel(self) -> None:
        result = combine(
            [
                ConditionEffects(attacks_against_you=RollMode.ADVANTAGE),
                ConditionEffects(attacks_against_you=RollMode.DISADVANTAGE),
            ]
        )
        assert result.attacks_against_you is RollMode.NORMAL

    def test_single_mode_wins_when_other_is_normal(self) -> None:
        result = combine(
            [
                ConditionEffects(your_attack_rolls=RollMode.DISADVANTAGE),
                ConditionEffects(),
            ]
        )
        assert result.your_attack_rolls is RollMode.DISADVANTAGE

    def test_booleans_or_and_saves_union(self) -> None:
        result = combine(
            [
                ConditionEffects(speed_zero=True),
                ConditionEffects(blocks_actions=True),
                ConditionEffects(auto_fail_saves=frozenset({AbilityType.DEXTERITY})),
                ConditionEffects(
                    auto_fail_saves=frozenset({AbilityType.STRENGTH}),
                    auto_fail_checks_sight=True,
                ),
            ]
        )
        assert result.speed_zero is True
        assert result.blocks_actions is True
        assert result.auto_fail_checks_sight is True
        assert result.auto_fail_saves == frozenset(
            {AbilityType.DEXTERITY, AbilityType.STRENGTH}
        )


class TestHelpers:
    def make_character(self, *conditions: ActiveCondition):
        class Character:
            def __init__(self, conditions):
                self.conditions = list(conditions)

        return Character(list(conditions))

    def test_has_and_find(self) -> None:
        blinded = ActiveCondition(ConditionType.BLINDED)
        character = self.make_character(blinded)
        assert has(character, ConditionType.BLINDED) is True
        assert has(character, ConditionType.POISONED) is False
        assert find(character, ConditionType.BLINDED) is blinded
        assert find(character, ConditionType.POISONED) is None

    def test_effects_for_combines_all_conditions(self) -> None:
        character = self.make_character(
            ActiveCondition(ConditionType.RESTRAINED),
            ActiveCondition(ConditionType.POISONED),
        )
        effects = effects_for(character)
        assert effects.attacks_against_you is RollMode.ADVANTAGE
        assert effects.your_attack_rolls is RollMode.DISADVANTAGE
        assert effects.your_ability_checks is RollMode.DISADVANTAGE
        assert effects.speed_zero is True

    def test_effects_for_no_conditions(self) -> None:
        assert effects_for(self.make_character()) == ConditionEffects()
