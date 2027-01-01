"""Effect modifier layer: combined lookup, stacking, timers, and consult sites."""

from pathlib import Path

import pytest

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.concentration import break_concentration
from domain.combat.damage import apply_damage_and_drop
from domain.combat.engine import CombatEngine
from domain.combat.state import ActiveEffect, Combat, DeathSaveTracker
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions import ActionEconomy, AttackProposal, SpellCastProposal
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.defense import effective_ac
from domain.rules.dice import DiceRoller, RollMode
from domain.rules.effects import (
    CHOICE_KINDS,
    EFFECT_KINDS,
    RESTRAINED_KINDS,
    EffectModifiers,
    active_effects,
    add_effect,
    combine_modifiers,
    effect_modifiers_for,
    expire_turn_start_effects,
    modifiers_for,
    remove_effect,
    remove_effects_of_caster,
    speed_bonus,
    speed_doubled,
    tick_duration_effects,
)
from domain.world.game import Game
from infrastructure.rules.loader import load_ruleset

DATA = Path("data/rules/dnd5e-srd-5.2")


@pytest.fixture(scope="module")
def ruleset():
    return load_ruleset(DATA)


def _payloads(collector: EventCollector, event_type: str) -> list[dict]:
    return [e.payload for e in collector.events if e.event_type == event_type]


def _combat() -> Combat:
    return Combat(entries=[], economy=ActionEconomy(movement_budget_ft=30))


def _character(
    name: str,
    *,
    character_class: CharacterClass | None = CharacterClass.FIGHTER,
    character_type: CharacterType = CharacterType.PLAYER_CHARACTER,
    armor_class: int = 12,
    hp: int = 100,
    speed_ft: int = 30,
    weapon: bool = True,
    intelligence: int = 10,
    wisdom: int = 16,
    dexterity: int = 14,
) -> Character:
    return Character(
        id=CharacterId.generate(),
        name=name,
        character_type=character_type,
        character_class=character_class,
        level=1,
        ability_scores=AbilityScores(
            strength=16,
            dexterity=dexterity,
            constitution=14,
            intelligence=intelligence,
            wisdom=wisdom,
            charisma=10,
        ),
        armor_class=armor_class,
        speed_ft=speed_ft,
        hit_points=HitPoints(current=hp, maximum=hp),
        equipped_weapon=(
            Weapon(
                weapon_id="longsword",
                name="Longsword",
                damage_die_count=1,
                damage_die_size=8,
                damage_type="slashing",
            )
            if weapon
            else None
        ),
    )


def _game_for(*characters: Character) -> Game:
    game = Game(
        game_id=GameId.generate(),
        campaign_id=CampaignId.generate(),
        campaign_name="Test",
        seed=1,
    )
    for character in characters:
        if character.character_type is CharacterType.MONSTER:
            game.add_enemy(character)
        else:
            game.add_party_member(character)
    return game


def _seat_first(combat: Combat, character: Character) -> None:
    index = next(
        i
        for i, entry in enumerate(combat.entries)
        if entry.character_id == character.id
    )
    combat.entries.insert(0, combat.entries.pop(index))
    combat.turn_index = 0
    combat.economy = ActionEconomy(movement_budget_ft=character.speed_ft)


def _scene(
    ruleset, seed: int, first: Character, *others: Character
):
    game = _game_for(first, *others)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (*game.party_ids, *game.enemy_ids), collector)
    _seat_first(combat, first)
    collector.drain()
    return game, engine, combat, collector


def _seed_with_rolls(rolls: list[int], *, skip: int = 0) -> int:
    """Find a seed whose d20 sequence, after ``skip`` rolls, equals ``rolls``."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        sequence = [
            roller.roll_d20().natural for _ in range(skip + len(rolls))
        ]
        if sequence[skip:] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


# --- core store and combined lookup ------------------------------------------------


def test_combine_modifiers_sums_and_unions() -> None:
    first = EffectModifiers(
        ac_bonus=2,
        ac_base=13,
        attacks_against_disadvantage=True,
        attack_roll_advantage=True,
        attack_bonus=1,
        damage_bonus=2,
        damage_dice_bonus=(1, 4),
        check_advantage=True,
        check_advantage_abilities=frozenset({AbilityType.STRENGTH}),
        save_advantage=True,
        save_advantage_abilities=frozenset({AbilityType.WISDOM}),
        save_penalty_die=(1, 4),
        attack_roll_penalty_die=(1, 4),
        check_bonus_die=(1, 4),
        damage_resistances=frozenset({"fire"}),
        damage_immunities=frozenset({"poison"}),
        condition_immunities=frozenset({ConditionType.CHARMED}),
        save_advantage_vs_damage_types=frozenset({"fire"}),
        save_advantage_vs_conditions=frozenset({"poisoned"}),
        ignores_difficult_terrain=True,
    )
    second = EffectModifiers(
        ac_bonus=1,
        attack_roll_disadvantage=True,
        attack_bonus=2,
        damage_bonus=1,
        damage_dice_bonus=(1, 4),
        check_advantage_abilities=frozenset({AbilityType.DEXTERITY}),
        save_disadvantage_abilities=frozenset({AbilityType.CONSTITUTION}),
        save_penalty_die=(1, 4),
        attack_roll_penalty_die=(1, 4),
        save_bonus_die=(1, 4),
        damage_resistances=frozenset({"cold"}),
        condition_immunities=frozenset({ConditionType.POISONED}),
        strength_attack_disadvantage=True,
        death_save_advantage=True,
        healing_maximized=True,
    )

    combined = combine_modifiers([first, second])

    assert combined.ac_bonus == 3
    assert combined.ac_base == 13
    assert combined.attack_bonus == 3
    assert combined.damage_bonus == 3
    assert combined.damage_dice_bonus == (2, 4)
    assert combined.save_penalty_die == (2, 4)
    assert combined.attack_roll_penalty_die == (2, 4)
    assert combined.check_bonus_die == (1, 4)
    assert combined.save_bonus_die == (1, 4)
    assert combined.attacks_against_disadvantage is True
    assert combined.attack_roll_advantage is True
    assert combined.attack_roll_disadvantage is True
    assert combined.check_advantage is True
    assert combined.save_advantage is True
    assert combined.strength_attack_disadvantage is True
    assert combined.death_save_advantage is True
    assert combined.healing_maximized is True
    assert combined.ignores_difficult_terrain is True
    assert combined.check_advantage_abilities == frozenset(
        {AbilityType.STRENGTH, AbilityType.DEXTERITY}
    )
    assert combined.save_advantage_abilities == frozenset({AbilityType.WISDOM})
    assert combined.save_disadvantage_abilities == frozenset(
        {AbilityType.CONSTITUTION}
    )
    assert combined.damage_resistances == frozenset({"fire", "cold"})
    assert combined.damage_immunities == frozenset({"poison"})
    assert combined.condition_immunities == frozenset(
        {ConditionType.CHARMED, ConditionType.POISONED}
    )
    assert combined.save_advantage_vs_damage_types == frozenset({"fire"})
    assert combined.save_advantage_vs_conditions == frozenset({"poisoned"})
    assert combine_modifiers([]) == EffectModifiers()


def test_same_spell_effect_replaces_and_other_spells_coexist() -> None:
    combat = _combat()
    target = CharacterId.generate()
    caster = CharacterId.generate()
    add_effect(
        combat,
        ActiveEffect(
            spell_id="longstrider",
            caster_id=caster,
            target_id=target,
            kind="speed",
            modifiers=EFFECT_KINDS["speed"],
            value=10,
        ),
    )
    add_effect(
        combat,
        ActiveEffect(
            spell_id="shield_of_faith",
            caster_id=caster,
            target_id=target,
            kind="ac",
            modifiers=EFFECT_KINDS["ac"],
            value=2,
            concentration=True,
        ),
    )

    assert len(active_effects(combat, target)) == 2
    assert speed_bonus(combat, target) == 10
    assert modifiers_for(combat, target).ac_bonus == 2

    # A second effect of the same spell on the same target replaces the first
    # while effects of other spells stay.
    add_effect(
        combat,
        ActiveEffect(
            spell_id="longstrider",
            caster_id=caster,
            target_id=target,
            kind="speed",
            modifiers=EFFECT_KINDS["speed"],
            value=20,
            rounds_remaining=5,
        ),
    )

    assert len(active_effects(combat, target)) == 2
    assert speed_bonus(combat, target) == 20
    assert modifiers_for(combat, target).ac_bonus == 2
    assert [effect.spell_id for effect in active_effects(combat, target)] == [
        "longstrider",
        "shield_of_faith",
    ]


def test_remove_effect_removes_the_named_kind_only() -> None:
    combat = _combat()
    target = CharacterId.generate()
    caster = CharacterId.generate()
    add_effect(
        combat,
        ActiveEffect(
            spell_id="shield_of_faith",
            caster_id=caster,
            target_id=target,
            kind="ac",
            modifiers=EFFECT_KINDS["ac"],
            value=2,
        ),
    )
    add_effect(
        combat,
        ActiveEffect(
            spell_id="longstrider",
            caster_id=caster,
            target_id=target,
            kind="speed",
            modifiers=EFFECT_KINDS["speed"],
            value=10,
        ),
    )

    removed = remove_effect(combat, target, "ac")

    assert removed is not None and removed.spell_id == "shield_of_faith"
    assert [effect.kind for effect in active_effects(combat, target)] == ["speed"]
    assert remove_effect(combat, target, "ac") is None


def test_concentration_break_removes_effects_of_that_spell_only() -> None:
    combat = _combat()
    caster = _character("Caster")
    other_caster = _character("Other")
    ally_a = CharacterId.generate()
    ally_b = CharacterId.generate()
    add_effect(
        combat,
        ActiveEffect(
            spell_id="shield_of_faith",
            caster_id=caster.id,
            target_id=ally_a,
            kind="ac",
            modifiers=EFFECT_KINDS["ac"],
            value=2,
            concentration=True,
        ),
    )
    add_effect(
        combat,
        ActiveEffect(
            spell_id="shield_of_faith",
            caster_id=caster.id,
            target_id=ally_b,
            kind="ac",
            modifiers=EFFECT_KINDS["ac"],
            value=2,
            concentration=True,
        ),
    )
    # Same caster, different spell: stays.
    add_effect(
        combat,
        ActiveEffect(
            spell_id="longstrider",
            caster_id=caster.id,
            target_id=ally_a,
            kind="speed",
            modifiers=EFFECT_KINDS["speed"],
            value=10,
        ),
    )
    # Same spell, different caster: stays.
    add_effect(
        combat,
        ActiveEffect(
            spell_id="shield_of_faith",
            caster_id=other_caster.id,
            target_id=ally_b,
            kind="ac",
            modifiers=EFFECT_KINDS["ac"],
            value=2,
            concentration=True,
        ),
    )
    caster.start_concentration("shield_of_faith")
    collector = EventCollector(game_id=GameId.generate())

    broken = break_concentration(caster, collector, "incapacitated", combat)

    assert broken == "shield_of_faith"
    assert [effect.spell_id for effect in active_effects(combat, ally_a)] == [
        "longstrider"
    ]
    remaining_b = active_effects(combat, ally_b)
    assert [effect.spell_id for effect in remaining_b] == ["shield_of_faith"]
    assert remaining_b[0].caster_id == other_caster.id
    assert remove_effects_of_caster(combat, other_caster.id, "shield_of_faith") == [
        remaining_b[0]
    ]


def test_non_concentration_effect_expires_on_target_turn_end(ruleset) -> None:
    hero = _character("Hero")
    goblin = _character(
        "Goblin",
        character_class=None,
        character_type=CharacterType.MONSTER,
    )
    game, engine, combat, collector = _scene(ruleset, 1, hero, goblin)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="longstrider",
            caster_id=hero.id,
            target_id=hero.id,
            kind="speed",
            modifiers=EFFECT_KINDS["speed"],
            value=10,
            rounds_remaining=2,
        ),
    )
    add_effect(
        combat,
        ActiveEffect(
            spell_id="shield_of_faith",
            caster_id=hero.id,
            target_id=hero.id,
            kind="ac",
            modifiers=EFFECT_KINDS["ac"],
            value=2,
            concentration=True,
        ),
    )

    engine.advance_turn(game, combat, collector)  # hero's turn ends: 2 -> 1
    longstrider = [
        effect
        for effect in active_effects(combat, hero.id)
        if effect.spell_id == "longstrider"
    ]
    assert longstrider[0].rounds_remaining == 1

    engine.advance_turn(game, combat, collector)  # goblin's turn ends
    engine.advance_turn(game, combat, collector)  # hero's turn starts
    engine.advance_turn(game, combat, collector)  # hero's turn ends: 1 -> 0

    assert [effect.spell_id for effect in active_effects(combat, hero.id)] == [
        "shield_of_faith"
    ]
    assert speed_bonus(combat, hero.id) == 0


# --- consult sites ------------------------------------------------------------------


def test_effective_ac_consults_modifiers_through_the_store() -> None:
    combat = _combat()
    target = _character("Target", armor_class=13)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="shield_of_faith",
            caster_id=target.id,
            target_id=target.id,
            kind="ac",
            modifiers=EFFECT_KINDS["ac"],
            value=2,
        ),
    )

    assert effective_ac(target, modifiers=modifiers_for(combat, target.id)) == 15
    assert speed_doubled(combat, target.id) is False


def test_damage_application_unions_effect_resistances_and_immunities(ruleset) -> None:
    hero = _character("Hero", armor_class=12, hp=100)
    goblin = _character(
        "Goblin",
        character_class=None,
        character_type=CharacterType.MONSTER,
        hp=100,
    )
    game, engine, combat, collector = _scene(ruleset, 1, hero, goblin)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="stoneskin",
            caster_id=hero.id,
            target_id=hero.id,
            kind="test_resist",
            modifiers=EffectModifiers(
                damage_resistances=frozenset({"fire"}),
                damage_immunities=frozenset({"cold"}),
            ),
        ),
    )

    apply_damage_and_drop(
        game, combat, collector, hero, 10, DiceRoller(seed=1), damage_type="fire"
    )
    assert hero.hit_points.current == 95
    apply_damage_and_drop(
        game, combat, collector, hero, 10, DiceRoller(seed=1), damage_type="cold"
    )
    assert hero.hit_points.current == 95


def test_attack_roll_consults_effect_bonus_damage_and_target_ac(ruleset) -> None:
    hero = _character("Hero")
    goblin = _character(
        "Goblin",
        character_class=None,
        character_type=CharacterType.MONSTER,
        armor_class=13,
    )
    seed = _seed_with_rolls([10], skip=2)  # two initiative rolls first
    game, engine, combat, collector = _scene(ruleset, seed, hero, goblin)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="magic_weapon",
            caster_id=hero.id,
            target_id=hero.id,
            kind="test_attack_buff",
            modifiers=EffectModifiers(
                attack_bonus=2,
                damage_bonus=3,
                damage_dice_bonus=(1, 4),
            ),
        ),
    )
    add_effect(
        combat,
        ActiveEffect(
            spell_id="shield_of_faith",
            caster_id=goblin.id,
            target_id=goblin.id,
            kind="ac",
            modifiers=EFFECT_KINDS["ac"],
            value=2,
        ),
    )
    mirror = DiceRoller(seed=seed)
    mirror.roll_d20()
    mirror.roll_d20()  # initiative
    mirror.roll_d20()  # the attack roll
    weapon_damage = mirror.roll(1, 8, modifier=3).total
    bonus_damage = mirror.roll(1, 4).total
    expected_damage = weapon_damage + 3 + bonus_damage

    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=hero.id, target_id=goblin.id),
        collector,
    )

    assert result.valid
    resolved = _payloads(collector, "attack_resolved")[-1]
    assert resolved["attack_bonus"] == 7  # STR +3, proficiency +2, effect +2
    assert resolved["target_ac"] == 15  # base 13 + effect ac_bonus 2
    assert resolved["total"] == 17
    assert resolved["hit"] is True
    assert _payloads(collector, "damage_applied")[-1]["amount"] == expected_damage
    assert goblin.hit_points.current == 100 - expected_damage


def test_attack_roll_mode_consults_attacker_and_target_modifiers(ruleset) -> None:
    for side in ("attacker", "target"):
        hero = _character("Hero")
        goblin = _character(
            "Goblin",
            character_class=None,
            character_type=CharacterType.MONSTER,
            armor_class=13,
        )
        seed = _seed_with_rolls([18, 4], skip=2)
        game, engine, combat, collector = _scene(ruleset, seed, hero, goblin)
        if side == "attacker":
            add_effect(
                combat,
                ActiveEffect(
                    spell_id="bane",
                    caster_id=goblin.id,
                    target_id=hero.id,
                    kind="bane",
                    modifiers=EffectModifiers(attack_roll_disadvantage=True),
                ),
            )
        else:
            add_effect(
                combat,
                ActiveEffect(
                    spell_id="blur",
                    caster_id=goblin.id,
                    target_id=goblin.id,
                    kind="blur",
                    modifiers=EffectModifiers(attacks_against_disadvantage=True),
                ),
            )

        result = engine.resolve(
            game,
            combat,
            AttackProposal(actor_id=hero.id, target_id=goblin.id),
            collector,
        )

        assert result.valid
        resolved = _payloads(collector, "attack_resolved")[-1]
        assert resolved["roll"] == 4  # disadvantage keeps the lower d20
        assert resolved["total"] == 9
        assert resolved["hit"] is False


def _cleric() -> Character:
    cleric = _character(
        "Cleric", character_class=CharacterClass.CLERIC, weapon=False
    )
    cleric.prepare_spells(cantrips=("sacred_flame",), prepared=())
    return cleric


def _save_target() -> Character:
    return _character(
        "Goblin",
        character_class=None,
        character_type=CharacterType.MONSTER,
        armor_class=13,
        dexterity=14,
    )


def _cast_sacred_flame(engine, game, combat, collector, cleric, goblin):
    return engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id, spell_id="sacred_flame", target_id=goblin.id
        ),
        collector,
    )


def test_spell_saving_throw_consults_save_modifiers(ruleset) -> None:
    cleric, goblin = _cleric(), _save_target()
    seed = _seed_with_rolls([18, 3], skip=2)
    game, engine, combat, collector = _scene(ruleset, seed, cleric, goblin)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="bane",
            caster_id=cleric.id,
            target_id=goblin.id,
            kind="test_save_buff",
            modifiers=EffectModifiers(
                save_disadvantage_abilities=frozenset({AbilityType.DEXTERITY})
            ),
        ),
    )

    assert _cast_sacred_flame(
        engine, game, combat, collector, cleric, goblin
    ).valid
    saved = _payloads(collector, "spell_save_resolved")[-1]
    assert saved["total"] == 5  # 3 (disadvantage keeps the lower d20) + DEX 2
    assert saved["success"] is False
    assert _payloads(collector, "damage_applied")


def test_save_penalty_die_subtracts_and_bonus_die_is_consumed_once(ruleset) -> None:
    seed = 7
    # Penalty die: rolled before the d20 and not consumed.
    cleric, goblin = _cleric(), _save_target()
    game, engine, combat, collector = _scene(ruleset, seed, cleric, goblin)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="bane",
            caster_id=cleric.id,
            target_id=goblin.id,
            kind="bane",
            modifiers=EffectModifiers(save_penalty_die=(1, 4)),
        ),
    )
    mirror = DiceRoller(seed=seed)
    mirror.roll_d20()
    mirror.roll_d20()  # initiative
    penalty = mirror.roll(1, 4).total
    natural = mirror.roll_d20().natural
    assert _cast_sacred_flame(
        engine, game, combat, collector, cleric, goblin
    ).valid
    saved = _payloads(collector, "spell_save_resolved")[-1]
    assert saved["total"] == natural + 2 - penalty
    assert modifiers_for(combat, goblin.id).save_penalty_die == (1, 4)

    # Bonus die: rolled before the d20 and the granting effect is removed.
    cleric, goblin = _cleric(), _save_target()
    game, engine, combat, collector = _scene(ruleset, seed, cleric, goblin)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="resistance",
            caster_id=cleric.id,
            target_id=goblin.id,
            kind="resistance",
            modifiers=EffectModifiers(save_bonus_die=(1, 4)),
            concentration=True,
        ),
    )
    mirror = DiceRoller(seed=seed)
    mirror.roll_d20()
    mirror.roll_d20()  # initiative
    bonus = mirror.roll(1, 4).total
    natural = mirror.roll_d20().natural
    assert _cast_sacred_flame(
        engine, game, combat, collector, cleric, goblin
    ).valid
    saved = _payloads(collector, "spell_save_resolved")[-1]
    assert saved["total"] == natural + 2 + bonus
    assert active_effects(combat, goblin.id) == []


def test_healing_is_maximized_when_the_target_carries_the_modifier(ruleset) -> None:
    cleric = _character(
        "Cleric",
        character_class=CharacterClass.CLERIC,
        weapon=False,
        wisdom=16,
    )
    cleric.prepare_spells(cantrips=("sacred_flame",), prepared=("cure_wounds",))
    ally = _character("Ally", hp=100)
    ally.apply_damage(50)
    goblin = _save_target()
    game, engine, combat, collector = _scene(ruleset, 7, cleric, ally, goblin)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="beacon_of_hope",
            caster_id=cleric.id,
            target_id=ally.id,
            kind="beacon_of_hope",
            modifiers=EffectModifiers(healing_maximized=True),
        ),
    )

    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=cleric.id,
            spell_id="cure_wounds",
            target_id=ally.id,
            slot_level=1,
        ),
        collector,
    )

    assert result.valid
    assert _payloads(collector, "healing_applied")[-1]["amount"] == 8 + 3
    assert ally.hit_points.current == 61


def test_death_save_rolls_with_advantage_when_the_modifier_is_active(ruleset) -> None:
    hero = _character("Hero")
    goblin = _save_target()
    seed = _seed_with_rolls([2, 15], skip=2)
    game, engine, combat, collector = _scene(ruleset, seed, hero, goblin)
    hero.apply_damage(hero.hit_points.maximum)
    combat.dying[hero.id] = DeathSaveTracker()
    add_effect(
        combat,
        ActiveEffect(
            spell_id="beacon_of_hope",
            caster_id=hero.id,
            target_id=hero.id,
            kind="beacon_of_hope",
            modifiers=EffectModifiers(death_save_advantage=True),
        ),
    )

    engine._roll_death_save(game, combat, collector, hero.id)

    resolved = _payloads(collector, "death_save_resolved")[-1]
    assert resolved["roll"] == 15
    assert resolved["success"] is True


# -- effect-modifier layer Task 2: defensive effect kinds ------------------------


def test_effect_kinds_and_choice_kinds_cover_defensive_rows() -> None:
    assert EFFECT_KINDS["mage_armor"].ac_base == 13
    assert EFFECT_KINDS["blur"].attacks_against_disadvantage is True
    assert EFFECT_KINDS["foresight"].attack_roll_advantage is True
    assert EFFECT_KINDS["foresight"].check_advantage is True
    assert EFFECT_KINDS["foresight"].save_advantage is True
    assert EFFECT_KINDS["foresight"].attacks_against_disadvantage is True
    assert EFFECT_KINDS["mind_blank"].damage_immunities == frozenset({"psychic"})
    assert EFFECT_KINDS["mind_blank"].condition_immunities == frozenset(
        {ConditionType.CHARMED}
    )
    poison = EFFECT_KINDS["protection_from_poison"]
    assert poison.save_advantage_vs_conditions == frozenset({"poisoned"})
    assert poison.save_advantage_vs_damage_types == frozenset({"poison"})
    assert poison.damage_resistances == frozenset({"poison"})
    assert EFFECT_KINDS["stoneskin"].damage_resistances == frozenset(
        {"bludgeoning", "piercing", "slashing"}
    )
    freedom = EFFECT_KINDS["freedom_of_movement"]
    assert freedom.condition_immunities == frozenset(
        {ConditionType.PARALYZED, ConditionType.RESTRAINED}
    )
    assert freedom.ignores_difficult_terrain is True
    assert "invisibility" in EFFECT_KINDS
    assert "greater_invisibility" in EFFECT_KINDS
    assert "protection_from_evil" in EFFECT_KINDS

    assert set(CHOICE_KINDS["protection_from_energy"]) == {
        "acid",
        "cold",
        "fire",
        "lightning",
        "thunder",
    }
    assert effect_modifiers_for(
        "protection_from_energy", "fire"
    ).damage_resistances == frozenset({"fire"})
    assert set(CHOICE_KINDS["enhance_ability"]) == {
        "str",
        "dex",
        "con",
        "int",
        "wis",
        "cha",
    }
    assert effect_modifiers_for(
        "enhance_ability", "wis"
    ).check_advantage_abilities == frozenset({AbilityType.WISDOM})


def test_invisibility_condition_is_removed_when_the_effect_expires(ruleset) -> None:
    hero = _character("Hero")
    goblin = _character(
        "Goblin",
        character_class=None,
        character_type=CharacterType.MONSTER,
    )
    game, engine, combat, collector = _scene(ruleset, 1, hero, goblin)
    assert engine.apply_condition(
        game,
        combat,
        collector,
        hero.id,
        ActiveCondition(ConditionType.INVISIBLE),
    ).valid
    add_effect(
        combat,
        ActiveEffect(
            spell_id="invisibility",
            caster_id=hero.id,
            target_id=hero.id,
            kind="invisibility",
            rounds_remaining=1,
        ),
    )

    engine.advance_turn(game, combat, collector)  # hero's turn ends: expires

    assert active_effects(combat, hero.id) == []
    assert not hero.has_condition(ConditionType.INVISIBLE)


# -- effect-modifier layer Task 3: roll-modifier kinds --------------------------


def test_roll_modifier_kinds_and_enlarge_choice_rows() -> None:
    from domain.rules.damage import DAMAGE_TYPES

    assert EFFECT_KINDS["guidance"].check_bonus_die == (1, 4)
    assert EFFECT_KINDS["resistance"].save_bonus_die == (1, 4)
    bane = EFFECT_KINDS["bane"]
    assert bane.attack_roll_penalty_die == (1, 4)
    assert bane.save_penalty_die == (1, 4)
    assert EFFECT_KINDS["ray_of_enfeeblement"].strength_attack_disadvantage is True
    assert EFFECT_KINDS["magic_weapon"].attack_bonus == 1
    assert EFFECT_KINDS["magic_weapon"].damage_bonus == 1
    bond = EFFECT_KINDS["warding_bond"]
    assert bond.ac_bonus == 1
    assert bond.save_bonus == 1
    assert bond.damage_resistances == DAMAGE_TYPES
    beacon = EFFECT_KINDS["beacon_of_hope"]
    assert beacon.save_advantage_abilities == frozenset({AbilityType.WISDOM})
    assert beacon.death_save_advantage is True
    assert beacon.healing_maximized is True

    assert set(CHOICE_KINDS["enlarge_reduce"]) == {"enlarge", "reduce"}
    enlarge = effect_modifiers_for("enlarge_reduce", "enlarge")
    assert enlarge.check_advantage_abilities == frozenset({AbilityType.STRENGTH})
    assert enlarge.save_advantage_abilities == frozenset({AbilityType.STRENGTH})
    assert enlarge.damage_dice_bonus == (1, 4)
    reduce = effect_modifiers_for("enlarge_reduce", "reduce")
    assert reduce.check_disadvantage_abilities == frozenset(
        {AbilityType.STRENGTH}
    )
    assert reduce.save_disadvantage_abilities == frozenset(
        {AbilityType.STRENGTH}
    )
    assert reduce.damage_dice_bonus == (-1, 4)


def test_combine_modifiers_sums_save_bonus() -> None:
    combined = combine_modifiers(
        [EffectModifiers(save_bonus=1), EffectModifiers(save_bonus=2)]
    )
    assert combined.save_bonus == 3
    assert combine_modifiers([]).save_bonus == 0


def test_check_roll_mode_reads_ability_sets() -> None:
    from domain.rules.effects import check_roll_mode

    assert (
        check_roll_mode(
            EffectModifiers(
                check_advantage_abilities=frozenset({AbilityType.STRENGTH})
            ),
            AbilityType.STRENGTH,
        )
        is RollMode.ADVANTAGE
    )
    assert (
        check_roll_mode(
            EffectModifiers(
                check_disadvantage_abilities=frozenset({AbilityType.STRENGTH})
            ),
            AbilityType.STRENGTH,
        )
        is RollMode.DISADVANTAGE
    )
    assert (
        check_roll_mode(
            EffectModifiers(
                check_advantage_abilities=frozenset({AbilityType.STRENGTH})
            ),
            AbilityType.DEXTERITY,
        )
        is RollMode.NORMAL
    )
    assert (
        check_roll_mode(
            EffectModifiers(
                check_advantage=True,
                check_disadvantage_abilities=frozenset({AbilityType.STRENGTH}),
            ),
            AbilityType.STRENGTH,
        )
        is RollMode.NORMAL
    )


def test_modifiers_for_filters_range_checked_effects() -> None:
    from domain.space.board import Board
    from domain.space.square import Square

    combat = _combat()
    combat.board = Board(width=20, height=2)
    caster = CharacterId.generate()
    ally = CharacterId.generate()
    combat.positions = {caster: Square(0, 0), ally: Square(2, 0)}
    add_effect(
        combat,
        ActiveEffect(
            spell_id="beacon_of_hope",
            caster_id=caster,
            target_id=ally,
            kind="beacon_of_hope",
            modifiers=EFFECT_KINDS["beacon_of_hope"],
        ),
    )
    add_effect(
        combat,
        ActiveEffect(
            spell_id="warding_bond",
            caster_id=caster,
            target_id=ally,
            kind="warding_bond",
            modifiers=EFFECT_KINDS["warding_bond"],
        ),
    )

    mods = modifiers_for(combat, ally)
    assert mods.save_advantage_abilities == frozenset({AbilityType.WISDOM})
    assert mods.ac_bonus == 1

    combat.positions[ally] = Square(7, 0)  # 35 ft: beacon is out of range
    mods = modifiers_for(combat, ally)
    assert mods.save_advantage_abilities == frozenset()
    assert mods.ac_bonus == 1

    combat.positions[ally] = Square(6, 0)  # 30 ft: beacon back in range
    assert modifiers_for(combat, ally).save_advantage_abilities == frozenset(
        {AbilityType.WISDOM}
    )

    combat.positions[ally] = Square(12, 0)  # 60 ft: bond still in range
    mods = modifiers_for(combat, ally)
    assert mods.ac_bonus == 1 and mods.save_bonus == 1
    combat.positions[ally] = Square(13, 0)  # 65 ft: bond out of range
    mods = modifiers_for(combat, ally)
    assert mods.ac_bonus == 0 and mods.save_bonus == 0


def test_reactive_effect_kinds_and_fire_shield_choice_rows() -> None:
    from domain.rules.effects import (
        FIRE_SHIELD_RETALIATION_TYPE,
    )

    for kind in ("fire_shield", "death_ward", "mirror_image", "sanctuary"):
        assert kind in EFFECT_KINDS
    for kind in ("death_ward", "mirror_image", "sanctuary"):
        assert effect_modifiers_for(kind) == EffectModifiers()
    assert set(CHOICE_KINDS["fire_shield"]) == {"cold", "fire"}
    assert effect_modifiers_for("fire_shield", "cold").damage_resistances == (
        frozenset({"cold"})
    )
    assert effect_modifiers_for("fire_shield", "fire").damage_resistances == (
        frozenset({"fire"})
    )
    assert FIRE_SHIELD_RETALIATION_TYPE == {"cold": "fire", "fire": "cold"}


def test_granted_action_and_movement_effect_kinds() -> None:
    assert EFFECT_KINDS["jump"] == EffectModifiers()
    assert EFFECT_KINDS["dragons_breath"] == EffectModifiers()


def test_shield_buff_kind_lives_in_effect_kinds() -> None:
    assert EFFECT_KINDS["shield"] == EffectModifiers(ac_bonus=5)
    assert effect_modifiers_for("shield").ac_bonus == 5
    assert effect_modifiers_for("shield") == EffectModifiers(ac_bonus=5)


def test_until_turn_start_effects_expire_at_turn_start_and_skip_tick() -> None:
    combat = _combat()
    target = _character("Target")
    other = _character("Other")
    shield = ActiveEffect(
        spell_id="shield",
        caster_id=target.id,
        target_id=target.id,
        kind="shield",
        modifiers=EFFECT_KINDS["shield"],
        until_turn_start=True,
    )
    timed = ActiveEffect(
        spell_id="longstrider",
        caster_id=target.id,
        target_id=target.id,
        kind="speed",
        modifiers=EFFECT_KINDS["speed"],
        value=10,
        rounds_remaining=2,
    )
    other_shield = ActiveEffect(
        spell_id="shield",
        caster_id=other.id,
        target_id=other.id,
        kind="shield",
        modifiers=EFFECT_KINDS["shield"],
        until_turn_start=True,
    )
    add_effect(combat, shield)
    add_effect(combat, timed)
    add_effect(combat, other_shield)

    # End-of-turn tick skips until_turn_start effects entirely.
    ticked = tick_duration_effects(combat, target.id)
    assert ticked == []
    assert timed.rounds_remaining == 1
    assert shield in active_effects(combat, target.id)
    assert shield.rounds_remaining is None

    # Turn start removes only the actor's until_turn_start effects.
    expired = expire_turn_start_effects(combat, target.id)
    assert expired == [shield]
    assert active_effects(combat, target.id) == [timed]
    assert active_effects(combat, other.id) == [other_shield]

    # A tick with an explicit duration on an until_turn_start effect is a
    # no-op too (the flag owns its expiry).
    forced = ActiveEffect(
        spell_id="shield",
        caster_id=target.id,
        target_id=target.id,
        kind="shield",
        modifiers=EFFECT_KINDS["shield"],
        rounds_remaining=1,
        until_turn_start=True,
    )
    add_effect(combat, forced)
    assert tick_duration_effects(combat, target.id) == [timed]
    assert forced.rounds_remaining == 1
    assert forced in active_effects(combat, target.id)


def test_mobility_effect_kinds_and_combine_fields() -> None:
    assert EFFECT_KINDS["fly"] == EffectModifiers(
        movement_modes=frozenset({"fly"})
    )
    assert EFFECT_KINDS["spider_climb"] == EffectModifiers(
        movement_modes=frozenset({"climb"})
    )
    assert EFFECT_KINDS["levitate"] == EffectModifiers(
        movement_modes=frozenset({"levitate"}), speed_zero=True
    )
    assert EFFECT_KINDS["blink"] == EffectModifiers()
    assert EFFECT_KINDS["reverse_gravity"] == EffectModifiers(speed_zero=True)
    assert EFFECT_KINDS["telekinesis"] == EffectModifiers()
    assert RESTRAINED_KINDS == frozenset({"telekinesis"})
    combined = combine_modifiers(
        (
            EffectModifiers(movement_modes=frozenset({"fly"})),
            EffectModifiers(
                movement_modes=frozenset({"climb"}), speed_zero=True
            ),
        )
    )
    assert combined.movement_modes == frozenset({"fly", "climb"})
    assert combined.speed_zero is True
