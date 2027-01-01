"""Mobility helpers: closed movement modes and the single speed consult (row 36)."""

from domain.character.abilities import AbilityScores
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.combat.state import ActiveEffect, Combat
from domain.common.ids import CharacterId
from domain.rules.actions.base import ActionEconomy
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.effects import (
    EFFECT_KINDS,
    EffectModifiers,
    add_effect,
    combine_modifiers,
)
from domain.rules.mobility import (
    MOVEMENT_MODES,
    effective_speed_ft,
    movement_modes,
)


def _character() -> Character:
    return Character(
        id=CharacterId.generate(),
        name="Hero",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=1,
        ability_scores=AbilityScores(
            strength=16,
            dexterity=14,
            constitution=14,
            intelligence=10,
            wisdom=10,
            charisma=9,
        ),
        armor_class=16,
        speed_ft=30,
        hit_points=HitPoints(current=20, maximum=20),
    )


def _combat() -> Combat:
    return Combat(entries=[], economy=ActionEconomy(movement_budget_ft=30))


def _add(
    combat: Combat, character: Character, spell_id: str, kind: str, value: int = 0
) -> None:
    add_effect(
        combat,
        ActiveEffect(
            spell_id=spell_id,
            caster_id=character.id,
            target_id=character.id,
            kind=kind,
            modifiers=EFFECT_KINDS[kind],
            value=value,
        ),
    )


def test_movement_modes_union_and_speed_zero() -> None:
    assert MOVEMENT_MODES == frozenset({"walk", "fly", "climb", "levitate"})
    assert EFFECT_KINDS["fly"].movement_modes == frozenset({"fly"})
    assert EFFECT_KINDS["spider_climb"].movement_modes == frozenset({"climb"})
    assert EFFECT_KINDS["levitate"].movement_modes == frozenset({"levitate"})
    assert EFFECT_KINDS["levitate"].speed_zero is True

    hero = _character()
    combat = _combat()
    assert movement_modes(combat, hero.id) == frozenset({"walk"})

    _add(combat, hero, "fly", "fly", 60)
    _add(combat, hero, "spider_climb", "spider_climb")
    assert movement_modes(combat, hero.id) == frozenset({"walk", "fly", "climb"})

    # A speed_zero effect removes the walk mode but keeps its declared modes.
    _add(combat, hero, "levitate", "levitate")
    assert movement_modes(combat, hero.id) == frozenset(
        {"fly", "climb", "levitate"}
    )

    # A condition speed-zero removes every mode when the character is known.
    restrained = _character()
    restrained.add_condition(ActiveCondition(type=ConditionType.RESTRAINED))
    assert (
        movement_modes(combat, restrained.id, character=restrained) == frozenset()
    )


def test_combine_modifiers_unions_movement_modes_and_ors_speed_zero() -> None:
    combined = combine_modifiers(
        (
            EffectModifiers(movement_modes=frozenset({"fly"})),
            EffectModifiers(
                movement_modes=frozenset({"climb", "levitate"}), speed_zero=True
            ),
        )
    )
    assert combined.movement_modes == frozenset({"fly", "climb", "levitate"})
    assert combined.speed_zero is True


def test_effective_speed_ft_applies_haste_and_bonus_to_walk_and_fly() -> None:
    hero = _character()
    combat = _combat()
    assert effective_speed_ft(combat, hero) == 30

    _add(combat, hero, "longstrider", "speed", 10)
    assert effective_speed_ft(combat, hero) == 40

    _add(combat, hero, "haste", "haste")
    assert effective_speed_ft(combat, hero) == 70  # 30 doubled, then +10

    _add(combat, hero, "fly", "fly", 60)
    assert effective_speed_ft(combat, hero) == 130  # 60 doubled, then +10


def test_effective_speed_ft_uses_max_fly_and_returns_zero_when_suspended() -> None:
    hero = _character()
    combat = _combat()
    _add(combat, hero, "fly", "fly", 60)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="fly_scroll",
            caster_id=hero.id,
            target_id=hero.id,
            kind="fly",
            modifiers=EFFECT_KINDS["fly"],
            value=90,
        ),
    )
    assert effective_speed_ft(combat, hero) == 90

    _add(combat, hero, "levitate", "levitate")
    assert effective_speed_ft(combat, hero) == 0

    other = _character()
    other_combat = _combat()
    _add(other_combat, other, "fly", "fly", 60)
    other.add_condition(ActiveCondition(type=ConditionType.GRAPPLED))
    assert effective_speed_ft(other_combat, other) == 0
