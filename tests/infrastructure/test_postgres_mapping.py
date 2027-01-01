# tests/infrastructure/test_postgres_mapping.py
"""Aggregate ↔ row mapping roundtrips through domain constructors (spec §6)."""

import uuid

import pytest

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.inventory import Inventory, Item, ItemCategory
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.rules.armor import ArmorCategory
from domain.common.errors import ValidationError
from domain.common.ids import CampaignId, CharacterId, EventId, GameId, LocationId
from domain.events.collector import EventEnvelope
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.skills import SkillType
from domain.world.game import Game, GameStatus
from infrastructure.persistence.postgres.mapping import (
    event_to_row,
    game_from_row,
    game_to_row,
    row_to_event,
)


def _weapon() -> Weapon:
    return Weapon(
        weapon_id="longsword",
        name="Longsword",
        damage_die_count=1,
        damage_die_size=8,
    )


def _character(
    name: str,
    character_type: CharacterType,
    hp: int = 12,
) -> Character:
    return Character(
        id=CharacterId.generate(),
        name=name,
        character_type=character_type,
        character_class=(
            CharacterClass.FIGHTER
            if character_type is CharacterType.PLAYER_CHARACTER
            else None
        ),
        level=1,
        ability_scores=AbilityScores(
            strength=16,
            dexterity=13,
            constitution=15,
            intelligence=10,
            wisdom=12,
            charisma=9,
        ),
        armor_class=16,
        speed_ft=30,
        hit_points=HitPoints(current=hp, maximum=hp),
        conditions=(ActiveCondition(type=ConditionType.PRONE),),
        inventory=Inventory(gold=25),
        equipped_weapon=_weapon()
        if character_type is CharacterType.PLAYER_CHARACTER
        else None,
    )


def _full_game() -> Game:
    game = Game(
        game_id=GameId.generate(),
        campaign_id=CampaignId.generate(),
        campaign_name="The Forgotten Ruins",
        seed=42,
    )
    game.add_party_member(_character("Arin", CharacterType.PLAYER_CHARACTER, hp=12))
    game.add_enemy(_character("Goblin", CharacterType.MONSTER, hp=7))
    game.get_character(game.enemy_ids[0]).apply_damage(7)  # hp clamps to 0: defeated
    game.mark_started()
    game.version = 2  # simulate an aggregate that has already been saved twice
    return game


def test_game_roundtrip_preserves_every_field() -> None:
    game = _full_game()
    row = game_to_row(game)

    assert row["id"] == str(game.game_id)
    assert row["campaign_id"] == str(game.campaign_id)
    assert row["seed"] == 42
    assert row["version"] == 2
    assert row["status"] == "running"

    rebuilt = game_from_row(row)
    assert rebuilt.game_id == game.game_id
    assert rebuilt.campaign_id == game.campaign_id
    assert rebuilt.campaign_name == game.campaign_name
    assert rebuilt.seed == game.seed
    assert rebuilt.status is GameStatus.RUNNING
    assert rebuilt.version == 2
    assert rebuilt.party_ids == game.party_ids
    assert rebuilt.enemy_ids == game.enemy_ids

    for original in game.characters.values():
        clone = rebuilt.characters[original.id]
        assert clone.name == original.name
        assert clone.character_type is original.character_type
        assert clone.character_class is original.character_class
        assert clone.ability_scores == original.ability_scores
        assert clone.hit_points == original.hit_points
        assert clone.conditions == original.conditions
        assert clone.inventory == original.inventory
        assert clone.equipped_weapon == original.equipped_weapon
        assert clone.is_defeated() == original.is_defeated()


def test_row_document_holds_characters_and_sides() -> None:
    game = _full_game()
    document = game_to_row(game)["state"]
    assert isinstance(document, dict)
    assert len(document["characters"]) == 2
    assert document["party_ids"] == [str(cid) for cid in game.party_ids]
    assert document["enemy_ids"] == [str(cid) for cid in game.enemy_ids]
    assert document["characters"][0]["equipped_weapon"]["weapon_id"] == "longsword"
    assert document["characters"][0]["inventory"]["gold"] == 25
    assert document["status"] == "running"


def test_weapon_document_round_trips_reach_and_defaults_legacy_five() -> None:
    game = _full_game()
    hero = game.characters[game.party_ids[0]]
    hero.equipped_weapon = Weapon(
        weapon_id="glaive",
        name="Glaive",
        damage_die_count=1,
        damage_die_size=10,
        range_ft=5,
        reach_ft=10,
    )
    row = game_to_row(game)
    document = row["state"]["characters"][0]["equipped_weapon"]
    assert document["reach_ft"] == 10
    rebuilt = game_from_row(row)
    assert rebuilt.characters[hero.id].equipped_weapon.reach_ft == 10

    legacy = game_to_row(game)
    del legacy["state"]["characters"][0]["equipped_weapon"]["reach_ft"]
    restored = game_from_row(legacy)
    assert restored.characters[hero.id].equipped_weapon.reach_ft == 5


def test_roundtrip_from_uuid_row_values() -> None:
    """psycopg returns uuid.UUID for uuid columns; the mapping must accept them."""
    game = _full_game()
    row = game_to_row(game)
    row["id"] = uuid.UUID(str(row["id"]))
    row["campaign_id"] = uuid.UUID(str(row["campaign_id"]))

    rebuilt = game_from_row(row)
    assert rebuilt.game_id == game.game_id


def test_corrupt_row_raises_validation_error() -> None:
    game = _full_game()

    tampered = game_to_row(game)
    tampered["state"]["characters"][0]["hit_points"]["maximum"] = 0  # domain-invalid
    with pytest.raises(ValidationError, match="corrupt persisted state"):
        game_from_row(tampered)

    missing = game_to_row(game)
    del missing["state"]["characters"][0]["name"]
    with pytest.raises(ValidationError, match="corrupt persisted state"):
        game_from_row(missing)


def test_conditions_load_from_type_value_strings() -> None:
    game = _full_game()
    row = game_to_row(game)
    row["state"]["characters"][0]["conditions"] = ["prone", "poisoned"]

    rebuilt = game_from_row(row)
    assert rebuilt.party_ids[0] in rebuilt.characters
    character = rebuilt.characters[rebuilt.party_ids[0]]
    assert character.conditions == (
        ActiveCondition(type=ConditionType.PRONE),
        ActiveCondition(type=ConditionType.POISONED),
    )


def test_conditions_load_from_structured_documents() -> None:
    game = _full_game()
    row = game_to_row(game)
    row["state"]["characters"][0]["conditions"] = [
        {"type": "poisoned", "save_dc": 11},
    ]

    rebuilt = game_from_row(row)
    character = rebuilt.characters[rebuilt.party_ids[0]]
    assert character.conditions == (
        ActiveCondition(type=ConditionType.POISONED, save_dc=11),
    )


def test_save_specs_and_source_ids_survive_save_load() -> None:
    game = _full_game()
    character = game.characters[game.party_ids[0]]
    poisoned = ActiveCondition(
        type=ConditionType.POISONED,
        save_ability=AbilityType.CONSTITUTION,
        save_dc=11,
    )
    frightened = ActiveCondition(
        type=ConditionType.FRIGHTENED,
        source_id=game.enemy_ids[0],
    )
    character.conditions = (poisoned, frightened)

    row = game_to_row(game)
    document = row["state"]["characters"][0]["conditions"]
    assert document == [
        {
            "type": "poisoned",
            "save_ability": "constitution",
            "save_dc": 11,
        },
        {"type": "frightened", "source_id": str(game.enemy_ids[0])},
    ]

    rebuilt = game_from_row(row)
    clone = rebuilt.characters[character.id]
    assert clone.conditions == (poisoned, frightened)


def test_bare_conditions_still_serialize_as_plain_strings() -> None:
    game = _full_game()
    row = game_to_row(game)
    document = row["state"]["characters"][0]["conditions"]
    assert document == ["prone"]


def test_unknown_condition_string_raises_corrupt_state() -> None:
    game = _full_game()
    row = game_to_row(game)
    row["state"]["characters"][0]["conditions"] = ["magnetic"]

    with pytest.raises(ValidationError, match="corrupt persisted state"):
        game_from_row(row)


def test_skill_proficiencies_roundtrip_and_legacy_documents_default_empty() -> None:
    game = _full_game()
    skilled_id = game.party_ids[0]
    game.characters[skilled_id].skill_proficiencies = frozenset(
        {SkillType.ATHLETICS, SkillType.STEALTH}
    )

    row = game_to_row(game)
    document = row["state"]["characters"][0]
    assert document["skill_proficiencies"] == ["athletics", "stealth"]

    rebuilt = game_from_row(row)
    assert rebuilt.characters[skilled_id].skill_proficiencies == frozenset(
        {SkillType.ATHLETICS, SkillType.STEALTH}
    )
    # Characters without proficiencies serialize to an empty list and load empty.
    for character_document in row["state"]["characters"][1:]:
        assert character_document["skill_proficiencies"] == []

    # Legacy documents written before R6 carry no key at all: empty set.
    legacy = game_to_row(game)
    for character_document in legacy["state"]["characters"]:
        del character_document["skill_proficiencies"]
    rebuilt = game_from_row(legacy)
    assert all(
        character.skill_proficiencies == frozenset()
        for character in rebuilt.characters.values()
    )


def test_unknown_skill_proficiency_string_raises_corrupt_state() -> None:
    game = _full_game()
    row = game_to_row(game)
    row["state"]["characters"][0]["skill_proficiencies"] = ["baking"]

    with pytest.raises(ValidationError, match="corrupt persisted state"):
        game_from_row(row)


def test_event_envelope_roundtrip() -> None:
    game_id = GameId.generate()
    envelope = EventEnvelope(
        sequence=7,
        event_id=EventId.generate(),
        game_id=game_id,
        occurred_at="2026-01-01T00:00:00+00:00",
        event_type="attack_resolved",
        payload={"attacker_id": "a", "hit": True, "amount": 4},
    )
    row = event_to_row(game_id, envelope)
    assert row["game_id"] == str(game_id)
    assert row["sequence"] == 7
    assert row["event_type"] == "attack_resolved"
    assert row["payload"] == {"attacker_id": "a", "hit": True, "amount": 4}

    rebuilt = row_to_event(row, game_id)
    assert rebuilt == envelope


def test_game_state_document_carries_placements() -> None:
    game = Game(
        game_id=GameId.generate(),
        campaign_id=CampaignId.generate(),
        campaign_name="Ruins",
        seed=1,
    )
    fighter = _character("Arin", CharacterType.PLAYER_CHARACTER)
    game.add_party_member(fighter)
    location = LocationId.generate()
    game.place(fighter.id, location)

    row = game_to_row(game)
    assert row["state"]["placements"] == {str(fighter.id): str(location)}

    rebuilt = game_from_row(
        {
            "id": str(game.game_id),
            "campaign_id": str(game.campaign_id),
            "campaign_name": game.campaign_name,
            "seed": game.seed,
            "version": game.version,
            "status": game.status.value,
            "state": row["state"],
        }
    )
    assert rebuilt.placements == {fighter.id: location}


def test_game_from_row_defaults_missing_placements() -> None:
    with pytest.raises(ValidationError):
        game_from_row(
            {
                "id": str(GameId.generate()),
                "campaign_id": str(CampaignId.generate()),
                "campaign_name": "Ruins",
                "seed": 1,
                "version": 0,
                "status": "created",
                "state": {},
            }
        )


def test_dead_marker_roundtrips_and_legacy_documents_default_to_alive() -> None:
    game = _full_game()
    victim_id = game.enemy_ids[0]
    game.characters[victim_id].mark_dead()  # confirmed death (R5)
    row = game_to_row(game)
    assert game_from_row(row).characters[victim_id].is_dead() is True

    # Legacy documents written before R5 carry no "dead" key: alive.
    legacy = game_to_row(game)
    for character_document in legacy["state"]["characters"]:
        del character_document["dead"]
    rebuilt = game_from_row(legacy)
    assert all(
        not character.is_dead() for character in rebuilt.characters.values()
    )


def test_character_document_round_trips_temporary_hp_and_defaults_legacy_zero() -> None:
    game = _full_game()
    fighter = game.characters[game.party_ids[0]]
    fighter.grant_temporary_hp(6)

    row = game_to_row(game)
    document = row["state"]["characters"][0]
    assert document["hit_points"]["temporary"] == 6

    rebuilt = game_from_row(row)
    clone = rebuilt.characters[fighter.id]
    assert clone.hit_points.temporary == 6
    assert clone.hit_points.current == fighter.hit_points.current
    assert clone.hit_points.maximum == fighter.hit_points.maximum

    # Legacy documents written before temporary hp carry no "temporary" key.
    legacy = game_to_row(game)
    for character_document in legacy["state"]["characters"]:
        del character_document["hit_points"]["temporary"]
    legacy_rebuilt = game_from_row(legacy)
    assert all(
        character.hit_points.temporary == 0
        for character in legacy_rebuilt.characters.values()
    )


def test_character_document_rejects_corrupt_temporary_hp() -> None:
    game = _full_game()
    row = game_to_row(game)
    row["state"]["characters"][0]["hit_points"]["temporary"] = 1.5
    with pytest.raises(ValidationError):
        game_from_row(row)

    negative = game_to_row(game)
    negative["state"]["characters"][0]["hit_points"]["temporary"] = -1
    with pytest.raises(ValidationError):
        game_from_row(negative)


def test_armor_item_and_equipped_armor_roundtrip() -> None:
    game = _full_game()
    fighter = game.characters[game.party_ids[0]]
    armor = Item(
        item_id="chain-shirt",
        name="Chain shirt",
        quantity=1,
        category=ItemCategory.ARMOR,
        weight_lbs=20.0,
        armor_class=13,
        dex_cap=2,
    )
    fighter.inventory.items[armor.item_id] = armor
    fighter.equipped_armor = armor

    row = game_to_row(game)
    document = row["state"]["characters"][0]
    assert document["equipped_armor"] == {
        "item_id": "chain-shirt",
        "name": "Chain shirt",
        "quantity": 1,
        "category": "armor",
        "weight_lbs": 20.0,
        "healing": 0,
        "armor_class": 13,
        "dex_cap": 2,
        "weapon": None,
        "armor_category": None,
    }
    assert document["inventory"]["items"]["chain-shirt"] == (
        document["equipped_armor"]
    )

    rebuilt = game_from_row(row)
    clone = rebuilt.characters[fighter.id]
    assert clone.equipped_armor == armor
    assert clone.inventory.items["chain-shirt"] == armor


def test_legacy_character_document_defaults_to_no_equipped_armor() -> None:
    game = _full_game()
    fighter = game.characters[game.party_ids[0]]
    armor = Item(
        item_id="chain-shirt",
        name="Chain shirt",
        quantity=1,
        category=ItemCategory.ARMOR,
        armor_class=13,
        dex_cap=2,
    )
    fighter.inventory.items[armor.item_id] = armor
    fighter.equipped_armor = armor

    legacy = game_to_row(game)
    document = legacy["state"]["characters"][0]
    del document["equipped_armor"]
    # Legacy inventory item entries carry only name/quantity.
    document["inventory"]["items"]["chain-shirt"] = {
        "name": "Chain shirt",
        "quantity": 1,
    }

    rebuilt = game_from_row(legacy)
    clone = rebuilt.characters[fighter.id]
    assert clone.equipped_armor is None
    assert clone.inventory.items["chain-shirt"] == Item(
        item_id="chain-shirt", name="Chain shirt", quantity=1
    )


def test_progression_fields_roundtrip() -> None:
    game = _full_game()
    fighter = game.characters[game.party_ids[0]]
    fighter.xp = 2700
    fighter.xp_value = 50
    fighter.hit_dice_total = 3
    fighter.hit_dice_spent = 1
    fighter.pending_asi = 2

    row = game_to_row(game)
    document = row["state"]["characters"][0]
    assert document["xp"] == 2700
    assert document["xp_value"] == 50
    assert document["hit_dice_total"] == 3
    assert document["hit_dice_spent"] == 1
    assert document["pending_asi"] == 2

    rebuilt = game_from_row(row)
    clone = rebuilt.characters[fighter.id]
    assert clone.xp == 2700
    assert clone.xp_value == 50
    assert clone.hit_dice_total == 3
    assert clone.hit_dice_spent == 1
    assert clone.pending_asi == 2
    assert clone.available_hit_dice() == 2


def test_legacy_character_document_defaults_progression_fields_to_zero() -> None:
    game = _full_game()
    fighter = game.characters[game.party_ids[0]]
    fighter.xp = 900
    fighter.pending_asi = 2

    legacy = game_to_row(game)
    for character_document in legacy["state"]["characters"]:
        for key in (
            "xp",
            "xp_value",
            "hit_dice_total",
            "hit_dice_spent",
            "pending_asi",
        ):
            del character_document[key]
            assert key not in character_document

    rebuilt = game_from_row(legacy)
    clone = rebuilt.characters[fighter.id]
    assert clone.xp == 0
    assert clone.xp_value == 0
    assert clone.hit_dice_total == 0
    assert clone.hit_dice_spent == 0
    assert clone.pending_asi == 0


def test_spellcasting_fields_roundtrip() -> None:
    game = _full_game()
    wizard = game.characters[game.party_ids[0]]
    wizard.prepared_spells = frozenset({"fire_bolt", "magic_missile", "shield"})
    wizard.spell_slots_used = (1, 0, 0, 0, 0, 0, 0, 0, 0)
    ally_id = game.party_ids[-1]
    wizard.start_concentration("hold_person", targets=(ally_id,))

    row = game_to_row(game)
    document = row["state"]["characters"][0]
    assert document["prepared_spells"] == ["fire_bolt", "magic_missile", "shield"]
    assert document["spell_slots_used"] == [1, 0, 0, 0, 0, 0, 0, 0, 0]
    assert document["concentrating_on"] == "hold_person"
    assert document["concentration_targets"] == [str(ally_id)]

    rebuilt = game_from_row(row)
    clone = rebuilt.characters[wizard.id]
    assert clone.prepared_spells == frozenset(
        {"fire_bolt", "magic_missile", "shield"}
    )
    assert clone.spell_slots_used == (1, 0, 0, 0, 0, 0, 0, 0, 0)
    assert clone.concentrating_on == "hold_person"
    assert clone.concentration_targets == (ally_id,)
    assert clone.end_concentration() == "hold_person"
    assert clone.concentration_targets == ()


def test_spellcasting_fields_default_for_casters_without_spells() -> None:
    game = _full_game()
    row = game_to_row(game)
    for character_document in row["state"]["characters"]:
        assert character_document["prepared_spells"] == []
        assert character_document["spell_slots_used"] == [0] * 9
        assert character_document["concentrating_on"] is None

    rebuilt = game_from_row(row)
    assert all(
        character.prepared_spells == frozenset()
        and character.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
        and character.concentrating_on is None
        for character in rebuilt.characters.values()
    )


def test_legacy_character_document_defaults_spellcasting_fields() -> None:
    game = _full_game()
    wizard = game.characters[game.party_ids[0]]
    wizard.prepare_spells(cantrips=("fire_bolt",), prepared=("shield",))
    wizard.use_slot(1, total=2)
    wizard.start_concentration("bless")

    legacy = game_to_row(game)
    for character_document in legacy["state"]["characters"]:
        for key in ("prepared_spells", "spell_slots_used", "concentrating_on"):
            del character_document[key]
            assert key not in character_document

    rebuilt = game_from_row(legacy)
    clone = rebuilt.characters[wizard.id]
    assert clone.prepared_spells == frozenset()
    assert clone.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert clone.concentrating_on is None


def test_corrupt_spellcasting_values_raise_corrupt_state() -> None:
    game = _full_game()

    bad_prepared = game_to_row(game)
    bad_prepared["state"]["characters"][0]["prepared_spells"] = [
        42
    ]  # non-string entry
    with pytest.raises(ValidationError, match="corrupt persisted state"):
        game_from_row(bad_prepared)

    bad_slots = game_to_row(game)
    bad_slots["state"]["characters"][0]["spell_slots_used"] = [0] * 8  # wrong length
    with pytest.raises(ValidationError, match="corrupt persisted state"):
        game_from_row(bad_slots)

    negative_slots = game_to_row(game)
    negative_slots["state"]["characters"][0]["spell_slots_used"] = [-1] + [0] * 8
    with pytest.raises(ValidationError, match="corrupt persisted state"):
        game_from_row(negative_slots)

    bad_concentration = game_to_row(game)
    bad_concentration["state"]["characters"][0]["concentrating_on"] = 7
    with pytest.raises(ValidationError, match="corrupt persisted state"):
        game_from_row(bad_concentration)

    bad_targets = game_to_row(game)
    bad_targets["state"]["characters"][0]["concentration_targets"] = [7]
    with pytest.raises(ValidationError, match="corrupt persisted state"):
        game_from_row(bad_targets)


# --- armor round-trip (armor plan task 4) -------------------------------------


def test_shield_and_armor_category_round_trip() -> None:
    game = _full_game()
    hero = game.characters[game.party_ids[0]]
    shield = Item(
        item_id="shield",
        name="Shield",
        quantity=1,
        category=ItemCategory.ARMOR,
        armor_class=2,
        armor_category=ArmorCategory.SHIELD,
    )
    hero.inventory.items["shield"] = shield
    hero.equipped_shield = shield
    armor = Item(
        item_id="chain_shirt",
        name="Chain Shirt",
        quantity=1,
        category=ItemCategory.ARMOR,
        weight_lbs=20.0,
        armor_class=13,
        dex_cap=2,
        armor_category=ArmorCategory.MEDIUM,
    )
    hero.inventory.items["chain_shirt"] = armor

    rebuilt = game_from_row(game_to_row(game))
    clone = rebuilt.characters[hero.id]

    assert clone.equipped_shield == shield
    assert clone.inventory.items["shield"] == shield
    assert clone.inventory.items["chain_shirt"] == armor


def test_legacy_documents_load_without_armor_fields() -> None:
    game = _full_game()
    row = game_to_row(game)
    characters = row["state"]["characters"]
    assert isinstance(characters, list)
    for entry in characters:
        assert isinstance(entry, dict)
        entry.pop("equipped_shield")
        inventory = entry["inventory"]
        assert isinstance(inventory, dict)
        for item in inventory["items"].values():
            assert isinstance(item, dict)
            item.pop("armor_category")

    rebuilt = game_from_row(row)
    for character in rebuilt.characters.values():
        assert character.equipped_shield is None
        assert all(
            item.armor_category is None
            for item in character.inventory.items.values()
        )


def test_character_creature_type_roundtrips_and_legacy_defaults_to_humanoid() -> None:
    game = _full_game()
    fiend_id = game.enemy_ids[0]
    game.get_character(fiend_id).creature_type = "fiend"
    clone = game_from_row(game_to_row(game))
    assert clone.get_character(fiend_id).creature_type == "fiend"
    assert clone.get_character(game.party_ids[0]).creature_type == "humanoid"

    row = game_to_row(game)
    for character_document in row["state"]["characters"]:
        character_document.pop("creature_type", None)
    legacy = game_from_row(row)
    assert all(
        character.creature_type == "humanoid"
        for character in legacy.characters.values()
    )
