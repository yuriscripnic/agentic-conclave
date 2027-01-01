# tests/domain/test_damage.py
"""Damage-type resistance/immunity layer (petrified-condition Task 1)."""

from test_combat import _fighter, _game, _goblin, _start

from domain.combat.damage import apply_damage_and_drop
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.damage import DAMAGE_TYPES, resisted_amount
from domain.rules.dice import DiceRoller


def _damage_events(collector):
    return [e for e in collector.events if e.event_type == "damage_applied"]


def test_damage_types_are_the_thirteen_lowercase_srd_types() -> None:
    assert DAMAGE_TYPES == frozenset(
        {
            "acid",
            "bludgeoning",
            "cold",
            "fire",
            "force",
            "lightning",
            "necrotic",
            "piercing",
            "poison",
            "psychic",
            "radiant",
            "slashing",
            "thunder",
        }
    )
    assert len(DAMAGE_TYPES) == 13


def test_resisted_amount_halves_and_rounds_down() -> None:
    resist = frozenset({"fire"})
    assert resisted_amount(
        9, "fire", resistances=resist, immunities=frozenset()
    ) == 4
    assert resisted_amount(
        10, "fire", resistances=resist, immunities=frozenset()
    ) == 5
    assert resisted_amount(
        1, "fire", resistances=resist, immunities=frozenset()
    ) == 0
    assert resisted_amount(
        9, "cold", resistances=resist, immunities=frozenset()
    ) == 9


def test_resisted_amount_immunity_is_zero_even_with_resistance() -> None:
    both = frozenset({"fire"})
    assert resisted_amount(17, "fire", resistances=both, immunities=both) == 0
    assert resisted_amount(
        1, "fire", resistances=frozenset(), immunities=both
    ) == 0


def test_resisted_amount_unknown_or_missing_type_is_unchanged() -> None:
    resist = frozenset({"fire", "sonic"})
    immune = frozenset({"fire", "sonic"})
    assert resisted_amount(9, None, resistances=resist, immunities=immune) == 9
    assert resisted_amount(9, "", resistances=resist, immunities=immune) == 9
    # Unknown types are outside the closed vocabulary: never resisted.
    assert resisted_amount(9, "sonic", resistances=resist, immunities=immune) == 9


def test_petrified_halves_typed_damage() -> None:
    goblin = _goblin(hp=20)
    goblin.add_condition(ActiveCondition(ConditionType.PETRIFIED))
    game = _game(_fighter(), goblin)
    _engine, combat, collector = _start(DiceRoller(seed=1), game)
    collector.drain()

    apply_damage_and_drop(
        game,
        combat,
        collector,
        goblin,
        9,
        DiceRoller(seed=0),
        damage_type="slashing",
    )

    event = _damage_events(collector)[-1]
    assert event.payload["amount"] == 4
    assert event.payload["damage_type"] == "slashing"
    assert event.payload["hp_before"] == 20
    assert event.payload["hp_after"] == 16
    assert goblin.hit_points.current == 16


def test_untyped_damage_is_not_resisted() -> None:
    goblin = _goblin(hp=20)
    goblin.add_condition(ActiveCondition(ConditionType.PETRIFIED))
    game = _game(_fighter(), goblin)
    _engine, combat, collector = _start(DiceRoller(seed=1), game)
    collector.drain()

    apply_damage_and_drop(
        game, combat, collector, goblin, 9, DiceRoller(seed=0)
    )

    event = _damage_events(collector)[-1]
    assert event.payload["amount"] == 9
    assert event.payload["damage_type"] == ""
    assert goblin.hit_points.current == 11


def test_damage_applied_records_temporary_hp_fields() -> None:
    goblin = _goblin(hp=10)
    goblin.grant_temporary_hp(5)
    game = _game(_fighter(), goblin)
    _engine, combat, collector = _start(DiceRoller(seed=1), game)
    collector.drain()

    apply_damage_and_drop(
        game, combat, collector, goblin, 3, DiceRoller(seed=0)
    )

    event = _damage_events(collector)[-1]
    assert event.payload["amount"] == 3
    assert event.payload["hp_before"] == 10
    assert event.payload["hp_after"] == 10
    assert event.payload["temp_hp_before"] == 5
    assert event.payload["temp_hp_after"] == 2
    assert goblin.hit_points.current == 10
    assert goblin.hit_points.temporary == 2

    apply_damage_and_drop(
        game, combat, collector, goblin, 6, DiceRoller(seed=0)
    )
    event = _damage_events(collector)[-1]
    assert event.payload["hp_before"] == 10
    assert event.payload["hp_after"] == 6
    assert event.payload["temp_hp_before"] == 2
    assert event.payload["temp_hp_after"] == 0


def test_massive_damage_uses_damage_beyond_temp_and_current() -> None:
    # 5 current hp + 5 temporary hp, maximum 10. 16 damage leaves 6 beyond
    # temp + current, below the maximum, so the target only drops (dying).
    goblin = _goblin(hp=10)
    goblin.apply_damage(5)
    goblin.grant_temporary_hp(5)
    game = _game(_fighter(), goblin)
    _engine, combat, collector = _start(DiceRoller(seed=1), game)
    collector.drain()

    apply_damage_and_drop(
        game, combat, collector, goblin, 16, DiceRoller(seed=0)
    )

    assert goblin.hit_points.current == 0
    assert goblin.hit_points.temporary == 0
    assert goblin.is_marked_dead() is False
    assert goblin.id in combat.dying

    # 20 damage leaves 10 beyond temp + current, equal to the maximum:
    # massive damage kills outright.
    other = _goblin(hp=10)
    other.apply_damage(5)
    other.grant_temporary_hp(5)
    game = _game(_fighter(), other)
    _engine, combat, collector = _start(DiceRoller(seed=1), game)
    collector.drain()

    apply_damage_and_drop(
        game, combat, collector, other, 20, DiceRoller(seed=0)
    )

    assert other.hit_points.current == 0
    assert other.is_marked_dead() is True


def test_death_ward_ignores_damage_absorbed_by_temporary_hp() -> None:
    from domain.combat.state import ActiveEffect
    from domain.rules.effects import EFFECT_KINDS, active_effects, add_effect

    goblin = _goblin(hp=10)
    goblin.apply_damage(5)
    goblin.grant_temporary_hp(10)
    game = _game(_fighter(), goblin)
    _engine, combat, collector = _start(DiceRoller(seed=1), game)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="death_ward",
            caster_id=goblin.id,
            target_id=goblin.id,
            kind="death_ward",
            modifiers=EFFECT_KINDS["death_ward"],
            rounds_remaining=4800,
        ),
    )
    collector.drain()

    apply_damage_and_drop(
        game, combat, collector, goblin, 8, DiceRoller(seed=0)
    )

    # The hit was absorbed by temporary hp: the ward stays armed.
    assert goblin.hit_points.current == 5
    assert goblin.hit_points.temporary == 2
    assert len(active_effects(combat, goblin.id)) == 1

    # Damage beyond temp + current would drop the target to 0: the ward
    # fires, consuming temp hp and landing the target on 1 hp.
    apply_damage_and_drop(
        game, combat, collector, goblin, 20, DiceRoller(seed=0)
    )

    assert goblin.hit_points.current == 1
    assert goblin.hit_points.temporary == 0
    assert active_effects(combat, goblin.id) == []
