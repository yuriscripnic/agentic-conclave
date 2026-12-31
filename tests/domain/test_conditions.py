# tests/domain/test_conditions.py
from domain.character.abilities import AbilityType
from domain.combat.state import CombatStatus
from domain.events.collector import EventCollector
from domain.events.events import ConditionApplied, ConditionRemoved
from domain.rules.actions.base import ValidationResult
from domain.rules.conditions import (
    EFFECTS,
    ActiveCondition,
    ConditionEffects,
    ConditionType,
    EXHAUSTION_EFFECTS,
    combine,
    effects_for,
    find,
    has,
)
from domain.rules.dice import RollMode


def test_every_in_scope_condition_has_a_row() -> None:
    # EXHAUSTED is keyed by level in EXHAUSTION_EFFECTS, not by a single row.
    assert set(EFFECTS) == set(ConditionType) - {ConditionType.EXHAUSTED}
    assert set(EXHAUSTION_EFFECTS) == {1, 2, 3, 4, 5, 6}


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


def test_unconscious_row_blocks_actions_and_invites_adjacent_crits() -> None:
    row = EFFECTS[ConditionType.UNCONSCIOUS]
    assert row.blocks_actions is True
    assert row.speed_zero is True
    assert row.attacks_within_5ft_auto_crit is True
    assert row.attacks_within_5ft_advantage is True
    assert row.attacks_against_you is RollMode.NORMAL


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


def test_charmed_row_is_empty_gating_only() -> None:
    assert EFFECTS[ConditionType.CHARMED] == ConditionEffects()


def test_petrified_condition_effects_are_the_srd_row() -> None:
    from domain.rules.damage import DAMAGE_TYPES

    row = EFFECTS[ConditionType.PETRIFIED]
    assert row.auto_fail_saves == frozenset(
        {AbilityType.STRENGTH, AbilityType.DEXTERITY}
    )
    assert row.attacks_against_you is RollMode.ADVANTAGE
    assert row.speed_zero is True
    assert row.blocks_actions is True
    assert row.damage_resistances == DAMAGE_TYPES
    assert row.damage_immunities == frozenset()
    assert row.condition_immunities == frozenset({ConditionType.POISONED})


def test_exhaustion_rows_match_srd_levels() -> None:
    assert set(EXHAUSTION_EFFECTS) == {1, 2, 3, 4, 5, 6}
    # Levels 1, 4 and 6 carry the empty row: speed -10 and HP-max halving are
    # deferred, and 6 is an application-time death, not a row.
    for level in (1, 4, 6):
        assert EXHAUSTION_EFFECTS[level] == ConditionEffects()
    assert (
        EXHAUSTION_EFFECTS[2].your_ability_checks is RollMode.DISADVANTAGE
    )
    assert EXHAUSTION_EFFECTS[2].your_attack_rolls is RollMode.NORMAL
    assert EXHAUSTION_EFFECTS[3].your_ability_checks is RollMode.DISADVANTAGE
    assert EXHAUSTION_EFFECTS[3].your_attack_rolls is RollMode.DISADVANTAGE
    assert EXHAUSTION_EFFECTS[5].speed_zero is True
    assert EXHAUSTION_EFFECTS[5].your_attack_rolls is RollMode.NORMAL


def test_effects_for_derives_the_exhaustion_row_from_the_level() -> None:
    class Character:
        def __init__(self, *conditions):
            self.conditions = list(conditions)

    character = Character(ActiveCondition(ConditionType.EXHAUSTED, exhaustion_level=3))
    effects = effects_for(character)
    assert effects.your_attack_rolls is RollMode.DISADVANTAGE
    assert effects.your_ability_checks is RollMode.DISADVANTAGE
    assert effects.speed_zero is False

    # A missing level defaults to 1 (the empty row).
    default = effects_for(
        Character(ActiveCondition(ConditionType.EXHAUSTED))
    )
    assert default == ConditionEffects()

    # Level 5 is speed zero, and stacks with a second condition.
    exhausted = effects_for(
        Character(
            ActiveCondition(ConditionType.EXHAUSTED, exhaustion_level=5),
            ActiveCondition(ConditionType.POISONED),
        )
    )
    assert exhausted.speed_zero is True
    assert exhausted.your_attack_rolls is RollMode.DISADVANTAGE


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

    def test_resistance_and_immunity_fields_union(self) -> None:
        result = combine(
            [
                ConditionEffects(
                    damage_resistances=frozenset({"fire"}),
                    damage_immunities=frozenset({"cold"}),
                    condition_immunities=frozenset({ConditionType.POISONED}),
                ),
                ConditionEffects(
                    damage_resistances=frozenset({"cold"}),
                    condition_immunities=frozenset({ConditionType.CHARMED}),
                ),
            ]
        )
        assert result.damage_resistances == frozenset({"fire", "cold"})
        assert result.damage_immunities == frozenset({"cold"})
        assert result.condition_immunities == frozenset(
            {ConditionType.POISONED, ConditionType.CHARMED}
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


class TestEngineConditionManagement:
    """CombatEngine.apply_condition / remove_condition (R4 task 3)."""

    def _setup(self):
        from test_combat import _fighter, _game, _goblin, _start
        from domain.rules.dice import DiceRoller

        fighter = _fighter()
        goblin = _goblin()
        game = _game(fighter, goblin)
        engine, combat, collector = _start(DiceRoller(seed=1), game)
        return engine, game, combat, collector, fighter, goblin

    def _applied(self, collector):
        return [
            e
            for e in collector.events
            if e.event_type == "condition_applied"
        ]

    def _removed(self, collector):
        return [
            e
            for e in collector.events
            if e.event_type == "condition_removed"
        ]

    def test_apply_condition_records_event_and_state(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        condition = ActiveCondition(
            ConditionType.POISONED,
            source_id=fighter.id,
            save_ability=AbilityType.CONSTITUTION,
            save_dc=13,
        )
        result = engine.apply_condition(
            game, combat, collector, goblin.id, condition
        )
        assert isinstance(result, ValidationResult)
        assert result.valid is True
        assert goblin.has_condition(ConditionType.POISONED)
        applied = self._applied(collector)
        assert len(applied) == 1
        payload = applied[0].payload
        assert payload["character_id"] == str(goblin.id)
        assert payload["condition_type"] == "poisoned"
        assert payload["source_id"] == str(fighter.id)

    def test_reapplying_same_type_is_idempotent_and_records_nothing(
        self,
    ) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        first = ActiveCondition(
            ConditionType.POISONED,
            source_id=fighter.id,
            save_ability=AbilityType.CONSTITUTION,
            save_dc=13,
        )
        second = ActiveCondition(ConditionType.POISONED)
        assert engine.apply_condition(
            game, combat, collector, goblin.id, first
        ).valid
        assert engine.apply_condition(
            game, combat, collector, goblin.id, second
        ).valid
        assert len(goblin.conditions) == 1
        assert len(self._applied(collector)) == 1

    def test_exhaustion_escalation_replaces_the_level(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        assert engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.EXHAUSTED, exhaustion_level=2),
        ).valid
        assert engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.EXHAUSTED, exhaustion_level=3),
        ).valid
        stored = [
            c for c in goblin.conditions
            if c.type is ConditionType.EXHAUSTED
        ]
        assert len(stored) == 1
        assert stored[0].exhaustion_level == 3
        applied = self._applied(collector)
        assert len(applied) == 2
        assert applied[1].payload["exhaustion_level"] == 3

    def test_exhaustion_de_escalation_is_a_no_op(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        assert engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.EXHAUSTED, exhaustion_level=3),
        ).valid
        assert engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.EXHAUSTED, exhaustion_level=2),
        ).valid
        stored = [
            c for c in goblin.conditions
            if c.type is ConditionType.EXHAUSTED
        ]
        assert len(stored) == 1
        assert stored[0].exhaustion_level == 3
        assert len(self._applied(collector)) == 1

    def test_condition_applied_event_carries_exhaustion_level_only_for_exhaustion(
        self,
    ) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        assert engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.POISONED),
        ).valid
        assert engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.EXHAUSTED, exhaustion_level=1),
        ).valid
        applied = self._applied(collector)
        assert "exhaustion_level" not in applied[0].payload
        assert applied[1].payload["exhaustion_level"] == 1

    def test_apply_condition_rejects_inactive_combat(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        combat.status = CombatStatus.ENDED
        result = engine.apply_condition(
            game, combat, collector, goblin.id, ActiveCondition(
                ConditionType.POISONED
            )
        )
        assert result.valid is False
        assert result.error_code == "combat_not_active"

    def test_apply_condition_rejects_missing_target(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        from domain.common.ids import CharacterId

        result = engine.apply_condition(
            game, combat, collector, CharacterId.generate(),
            ActiveCondition(ConditionType.POISONED),
        )
        assert result.valid is False
        assert result.error_code == "invalid_target"
        assert not self._applied(collector)

    def test_apply_condition_rejects_defeated_target(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        goblin.apply_damage(999)
        result = engine.apply_condition(
            game, combat, collector, goblin.id, ActiveCondition(
                ConditionType.POISONED
            )
        )
        assert result.valid is False
        assert result.error_code == "invalid_target"
        assert not self._applied(collector)

    def test_remove_condition_records_event_with_reason(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.POISONED),
        )
        result = engine.remove_condition(
            game, combat, collector, goblin.id,
            ConditionType.POISONED, reason="recovered",
        )
        assert result.valid is True
        assert not goblin.has_condition(ConditionType.POISONED)
        removed = self._removed(collector)
        assert len(removed) == 1
        payload = removed[0].payload
        assert payload["character_id"] == str(goblin.id)
        assert payload["condition_type"] == "poisoned"
        assert payload["reason"] == "recovered"

    def test_remove_condition_defaults_to_removed_reason(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.PRONE),
        )
        assert engine.remove_condition(
            game, combat, collector, goblin.id, ConditionType.PRONE
        ).valid
        payload = self._removed(collector)[-1].payload
        assert payload["reason"] == "removed"

    def test_remove_condition_rejects_an_unknown_reason(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.POISONED),
        )
        result = engine.remove_condition(
            game, combat, collector, goblin.id,
            ConditionType.POISONED, reason="invalid_action",
        )
        assert result.valid is False
        assert result.error_code == "invalid_action"
        assert goblin.has_condition(ConditionType.POISONED)
        assert not self._removed(collector)

    def test_remove_absent_condition_rejects(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        result = engine.remove_condition(
            game, combat, collector, goblin.id, ConditionType.STUNNED
        )
        assert result.valid is False
        assert result.error_code == "invalid_action"
        assert not self._removed(collector)

    def test_remove_condition_rejects_inactive_combat(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.POISONED),
        )
        combat.status = CombatStatus.ENDED
        result = engine.remove_condition(
            game, combat, collector, goblin.id, ConditionType.POISONED
        )
        assert result.valid is False
        assert result.error_code == "combat_not_active"
        assert goblin.has_condition(ConditionType.POISONED)

    def test_remove_condition_rejects_missing_target(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        from domain.common.ids import CharacterId

        result = engine.remove_condition(
            game, combat, collector, CharacterId.generate(),
            ConditionType.POISONED,
        )
        assert result.valid is False
        assert result.error_code == "invalid_target"

    def test_immune_condition_application_is_a_noop(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        assert engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.PETRIFIED),
        ).valid
        applied_before = len(self._applied(collector))

        result = engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(
                ConditionType.POISONED,
                source_id=fighter.id,
                save_ability=AbilityType.CONSTITUTION,
                save_dc=13,
            ),
        )

        assert result.valid is True
        assert not goblin.has_condition(ConditionType.POISONED)
        assert goblin.has_condition(ConditionType.PETRIFIED)
        assert len(self._applied(collector)) == applied_before

    def test_remove_defeated_reason_allows_defeated_target(self) -> None:
        engine, game, combat, collector, fighter, goblin = self._setup()
        engine.apply_condition(
            game, combat, collector, goblin.id,
            ActiveCondition(ConditionType.POISONED),
        )
        goblin.apply_damage(999)
        result = engine.remove_condition(
            game, combat, collector, goblin.id,
            ConditionType.POISONED, reason="defeated",
        )
        assert result.valid is True
        assert not goblin.has_condition(ConditionType.POISONED)
