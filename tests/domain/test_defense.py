# tests/domain/test_defense.py
"""effective_ac — equipped armor contributes to AC (R7 spec §2)."""

import pytest

from domain.character.abilities import AbilityScores
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.inventory import ArmorCategory, Item, ItemCategory
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.engine import CombatEngine
from domain.common.errors import ValidationError
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions import ActionEconomy, AttackProposal
from domain.rules.dice import DiceRoller
from domain.rules.defense import effective_ac
from domain.rules.effects import EffectModifiers
from domain.world.game import Game


def _scores(dexterity: int = 13) -> AbilityScores:
    return AbilityScores(
        strength=16,
        dexterity=dexterity,
        constitution=15,
        intelligence=10,
        wisdom=12,
        charisma=9,
    )


def _character(dexterity: int = 13, armor_class: int = 10) -> Character:
    return Character(
        id=CharacterId.generate(),
        name="Arin",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=1,
        ability_scores=_scores(dexterity),
        armor_class=armor_class,
        speed_ft=30,
        hit_points=HitPoints(current=12, maximum=12),
    )


def _armor(armor_class: int, dex_cap: int | None) -> Item:
    return Item(
        item_id="chain-shirt",
        name="Chain shirt",
        quantity=1,
        category=ItemCategory.ARMOR,
        armor_class=armor_class,
        dex_cap=dex_cap,
    )


def test_unarmored_character_uses_its_armor_class() -> None:
    assert effective_ac(_character(armor_class=16)) == 16


def test_armored_dex_under_cap_adds_full_modifier() -> None:
    # Dex 13 (+1) under a +2 cap: 13 + 1 = 14.
    character = _character(dexterity=13, armor_class=10)
    character.equipped_armor = _armor(armor_class=13, dex_cap=2)
    assert effective_ac(character) == 14


def test_armored_dex_over_cap_is_clamped() -> None:
    # Dex 16 (+3) over a +2 cap: 13 + 2 = 15.
    character = _character(dexterity=16, armor_class=10)
    character.equipped_armor = _armor(armor_class=13, dex_cap=2)
    assert effective_ac(character) == 15


def test_armor_with_none_dex_cap_adds_full_modifier() -> None:
    character = _character(dexterity=16, armor_class=10)
    character.equipped_armor = _armor(armor_class=11, dex_cap=None)
    assert effective_ac(character) == 14


def test_negative_dex_reduces_armored_ac_below_the_cap() -> None:
    # Dex 8 (-1): 13 + (-1) = 12 (a cap clamps only the bonus side).
    character = _character(dexterity=8, armor_class=10)
    character.equipped_armor = _armor(armor_class=13, dex_cap=2)
    assert effective_ac(character) == 12


# --- Task 3: shield slot + shield-aware effective_ac ---


def _shield() -> Item:
    return Item(
        item_id="shield",
        name="Shield",
        quantity=1,
        category=ItemCategory.ARMOR,
        armor_class=2,
        armor_category=ArmorCategory.SHIELD,
        weight_lbs=6.0,
    )


def test_shield_adds_two_over_authored_and_armored_ac() -> None:
    # Authored AC 13 + shield's armor_class 2 = 15.
    scout = _character(armor_class=13)
    scout.equipped_shield = _shield()
    assert effective_ac(scout) == 15

    # Chain shirt 13 + dex 14 (+2, at cap) + shield 2 = 17.
    wearer = _character(dexterity=14, armor_class=10)
    wearer.equipped_armor = _armor(armor_class=13, dex_cap=2)
    wearer.equipped_shield = _shield()
    assert effective_ac(wearer) == 17


def test_legacy_armor_item_behaves_unchanged() -> None:
    # An armor_category=None item equips into equipped_armor and effective_ac
    # is identical to the pre-shield formula (base + dex, clamped by cap).
    character = _character(dexterity=16, armor_class=10)
    legacy = _armor(armor_class=13, dex_cap=2)
    assert legacy.armor_category is None
    character.equipped_armor = legacy
    assert character.equipped_shield is None
    assert effective_ac(character) == 15


def test_armor_item_must_not_carry_a_weapon() -> None:
    with pytest.raises(ValidationError, match="armor"):
        Item(
            item_id="cursed-plate",
            name="Cursed plate",
            quantity=1,
            category=ItemCategory.ARMOR,
            armor_class=18,
            weapon=Weapon(
                weapon_id="blade",
                name="Blade",
                damage_die_count=1,
                damage_die_size=8,
            ),
        )


# --- the engine's attack path uses effective_ac (seeded, discriminating) ---


def _fighter() -> Character:
    return Character(
        id=CharacterId.generate(),
        name="Arin",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=1,
        ability_scores=_scores(),
        armor_class=16,
        speed_ft=30,
        hit_points=HitPoints(current=12, maximum=12),
        equipped_weapon=Weapon(
            weapon_id="longsword",
            name="Longsword",
            damage_die_count=1,
            damage_die_size=8,
        ),
    )


def _goblin() -> Character:
    return Character(
        id=CharacterId.generate(),
        name="Goblin",
        character_type=CharacterType.MONSTER,
        character_class=None,
        level=1,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=14,
            constitution=10,
            intelligence=10,
            wisdom=8,
            charisma=8,
        ),
        armor_class=13,
        speed_ft=30,
        hit_points=HitPoints(current=7, maximum=7),
    )


def _seed_with_rolls(rolls: list[int]) -> int:
    """Find a seed whose d20 sequence equals `rolls` (deterministic helper)."""
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


def test_attack_against_an_armored_target_uses_effective_ac() -> None:
    # Goblin: base AC 13, chain shirt (13, dex cap +2); dex 14 (+2) -> AC 15.
    # Fighter: str +3 + prof +2 = +5. Natural 9 -> total 14: hits 13, misses 15.
    fighter, goblin = _fighter(), _goblin()
    goblin.equipped_armor = _armor(armor_class=13, dex_cap=2)
    game = Game(
        game_id=GameId.generate(),
        campaign_id=CampaignId.generate(),
        campaign_name="Test",
        seed=1,
    )
    game.add_party_member(fighter)
    game.add_enemy(goblin)
    seed = _seed_with_rolls([18, 10, 9])
    engine = CombatEngine(DiceRoller(seed=seed))
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(game, (fighter.id, goblin.id), collector)
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()

    proposal = AttackProposal(actor_id=fighter.id, target_id=goblin.id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    for envelope in collector.drain():
        if envelope.event_type == "attack_resolved":
            assert envelope.payload["target_ac"] == 15
            assert envelope.payload["total"] == 14
            assert envelope.payload["hit"] is False
            break
    else:
        pytest.fail("no attack_resolved event")


# --- Task 2 / effect-modifier layer: modifiers contribute to AC --------------


def test_effective_ac_adds_the_modifier_ac_bonus() -> None:
    # shield_of_faith / haste add +2 AC on top of armor + shield (R9 buff).
    character = _character(armor_class=13)
    character.equipped_shield = _shield()
    assert effective_ac(character) == 15
    assert effective_ac(character, modifiers=EffectModifiers()) == 15
    assert effective_ac(
        character, modifiers=EffectModifiers(ac_bonus=2)
    ) == 17


def test_effective_ac_ac_base_overrides_unarmored_authored_ac() -> None:
    # mage armor: AC 13 + DEX modifier while unarmored (DEX 13 -> +1 -> 14).
    character = _character(dexterity=13, armor_class=10)
    assert effective_ac(
        character, modifiers=EffectModifiers(ac_base=13)
    ) == 14
    # An equipped shield stays additive over ac_base.
    character.equipped_shield = _shield()
    assert effective_ac(
        character, modifiers=EffectModifiers(ac_base=13, ac_bonus=1)
    ) == 17


def test_effective_ac_armor_equipped_wins_over_ac_base() -> None:
    character = _character(dexterity=13, armor_class=10)
    character.equipped_armor = _armor(armor_class=15, dex_cap=2)
    assert effective_ac(
        character, modifiers=EffectModifiers(ac_base=13, ac_bonus=2)
    ) == 18
