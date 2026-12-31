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
