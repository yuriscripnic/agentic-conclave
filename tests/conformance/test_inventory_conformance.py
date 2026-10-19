# tests/conformance/test_inventory_conformance.py
"""R7 inventory conformance: AC, armor caps, consumables, carry capacity.

Every case is a rulebook play through the public entry points (effective_ac,
CombatEngine's resolvers, GameService) with seeded dice; golden values are
transcribed from SRD 5.2 (CC-BY-4.0) — never echoed from the implementation.
"""

from __future__ import annotations

import pytest

from application.commands import AddCharacterCommand, CreateGameCommand
from application.game_service import GameService
from conformance._helpers import (
    fighter as _fighter,
)
from conformance._helpers import (
    goblin as _goblin,
)
from conformance._helpers import (
    last as _last,
)
from conformance._helpers import (
    scene as _scene,
)
from conformance._helpers import (
    seed_with_rolls as _seed_with_rolls,
)
from conformance._helpers import (
    load_srd_ruleset as _load_srd_ruleset,
)
from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.inventory import Item, ItemCategory
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.common.errors import InsufficientResourceError
from domain.common.ids import CharacterId
from domain.rules.actions import ActionType, AttackProposal, GenericActionProposal
from domain.rules.defense import effective_ac
from infrastructure.events.in_memory import InMemoryEventRepository
from infrastructure.persistence.in_memory import InMemoryGameRepository

# SRD 5.2, ch. 5 "Armor": golden base AC and Dexterity-modifier cap for every
# body armor in the table (cap None = unlimited, cap 0 = no Dexterity bonus).
# The golden numbers are transcribed from the SRD; the Item under test is
# built from the shipped ruleset data (data/rules/dnd5e-srd-5.2/armor.toml),
# so a wiring regression between the data file, the loader, and the ruleset
# port fails here even though the golden table is unchanged.
SRD_ARMOR: dict[str, tuple[int, int | None]] = {
    "padded": (11, None),
    "leather": (11, None),
    "studded_leather": (12, None),
    "hide": (12, 2),
    "chain_shirt": (13, 2),
    "scale_mail": (14, 2),
    "breastplate": (14, 2),
    "half_plate": (15, 2),
    "ring_mail": (14, 0),
    "chain_mail": (16, 0),
    "splint": (17, 0),
    "plate": (18, 0),
}

_RULESET = _load_srd_ruleset()


def _armor(item_id: str) -> Item:
    """An armor item built from the shipped ruleset data."""
    row = _RULESET.armor(item_id)
    return Item(
        item_id=row.armor_id,
        name=row.name,
        quantity=1,
        category=ItemCategory.ARMOR,
        armor_class=row.base_ac,
        dex_cap=row.dex_cap,
        armor_category=row.category,
        weight_lbs=row.weight_lbs,
    )


def _scout() -> Character:
    """A DEX 16 character authored at AC 13 (= 10 + 3, the SRD unarmored AC)."""
    return Character(
        id=CharacterId.generate(),
        name="Sage",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.ROGUE,
        level=1,
        ability_scores=AbilityScores(
            strength=10,
            dexterity=16,
            constitution=12,
            intelligence=13,
            wisdom=12,
            charisma=10,
        ),
        armor_class=13,
        speed_ft=30,
        hit_points=HitPoints(current=8, maximum=8),
        equipped_weapon=Weapon(
            weapon_id="shortsword",
            name="Shortsword",
            damage_die_count=1,
            damage_die_size=6,
            range_ft=5,
        ),
    )


# --- unarmored AC ---------------------------------------------------------------


def test_unarmored_ac_is_ten_plus_dex() -> None:
    """SRD 5.2, ch. 5 "Armor Class": without armor, AC = 10 + Dexterity
    modifier. Documented deviation: the shipped engine treats unarmored AC
    as AUTHORED state (the character's armor_class field, set at creation),
    not a computed 10 + Dex — so the case pins that a character authored at
    the SRD's 10 + Dex keeps it, and the engine never recomputes it."""
    scout = _scout()  # DEX 16 (+3), authored AC 13 = 10 + 3
    assert effective_ac(scout) == 13

    # The same rule through a real attack: the goblin's swing sees AC 13.
    goblin = _goblin()
    # init [3, 15] seats the goblin first; its attack rolls a natural 12
    # (+2 DEX = 14): hits AC 13.
    seed = _seed_with_rolls([3, 15, 12])
    game, engine, combat, collector = _scene(seed, scout, goblin, first=goblin)
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=goblin.id, target_id=scout.id),
        collector,
    ).valid
    attack = _last(collector, "attack_resolved")
    assert attack.payload["target_ac"] == 13  # the authored 10 + DEX
    assert attack.payload["hit"] is True  # 14 >= 13

    # The engine does not recompute authored AC: a scout authored at AC 16
    # (e.g. a defense-style bonus) keeps 16 even with the same DEX +3.
    sturdy = _scout()
    sturdy.armor_class = 16
    assert effective_ac(sturdy) == 16


# --- armor base AC and Dexterity caps ---------------------------------------------


def test_armor_ac_caps_match_item_data() -> None:
    """SRD 5.2, ch. 5 "Armor": armored AC = the armor's base AC plus the
    Dexterity modifier, clamped by the armor's cap. A DEX 14 (+2) wearer
    plays the whole shipped armor table (golden rows above; items from the
    loaded ruleset)."""
    shipped_ids = set(_RULESET.armors())
    assert shipped_ids == set(SRD_ARMOR) | {"shield"}  # the shipped table
    for item_id, (base, cap) in SRD_ARMOR.items():
        wearer = _scout()
        wearer.ability_scores = wearer.ability_scores.bumped(
            AbilityType.DEXTERITY, -2
        )  # DEX 16 -> 14 (+2)
        wearer.equipped_armor = _armor(item_id)
        bonus = 2 if cap is None else min(2, cap)
        assert effective_ac(wearer) == base + bonus, item_id

    # The clamp is observable under a high Dexterity modifier: a DEX 16
    # (+3) wearer in chain shirt (cap +2) gets 13 + 2 = 15, not 16.
    wearer = _scout()  # DEX 16 (+3)
    wearer.equipped_armor = _armor("chain_shirt")
    assert effective_ac(wearer) == 15

    # Heavy armor (cap 0) adds no Dexterity: plate is 18 whatever the Dex.
    wearer.equipped_armor = _armor("plate")
    assert effective_ac(wearer) == 18

    # The same clamped AC through a real attack: the fighter (+5) rolls a
    # natural 9 (total 14): hits AC 13, misses the chain shirt's 15.
    fighter = _fighter()
    goblin = _goblin()
    goblin.equipped_armor = _armor("chain_shirt")
    seed = _seed_with_rolls([15, 3, 9])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    ).valid
    attack = _last(collector, "attack_resolved")
    assert attack.payload["target_ac"] == 15  # 13 base + 2 (DEX clamped)
    assert attack.payload["hit"] is False  # 14 < 15


# --- shield AC from item data -------------------------------------------------------


def test_shield_ac_matches_item_data() -> None:
    """SRD 5.2, ch. 5 "Armor": a shield adds +2 (the shipped shield row's
    base_ac) on top of authored unarmored AC and of armored AC, observed
    through seeded attacks; the shield item is built from the ruleset."""
    shield = _armor("shield")
    assert shield.armor_class == 2  # SRD: "Shield: +2"

    # Authored AC 13 + shield 2 = 15: the goblin's natural 12 (+2 = 14)
    # misses 15 where it would hit the bare 13.
    scout = _scout()
    scout.equipped_shield = shield
    assert effective_ac(scout) == 15
    goblin = _goblin()
    seed = _seed_with_rolls([3, 15, 12])
    game, engine, combat, collector = _scene(seed, scout, goblin, first=goblin)
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=goblin.id, target_id=scout.id),
        collector,
    ).valid
    attack = _last(collector, "attack_resolved")
    assert attack.payload["target_ac"] == 15
    assert attack.payload["hit"] is False  # 14 < 15

    # Armored: chain shirt 13 + DEX clamped at +2 + shield 2 = 17; the
    # fighter's natural 9 (+5 = 14) misses it.
    wearer = _scout()
    wearer.ability_scores = wearer.ability_scores.bumped(AbilityType.DEXTERITY, -2)
    wearer.equipped_armor = _armor("chain_shirt")
    wearer.equipped_shield = _armor("shield")
    assert effective_ac(wearer) == 17
    fighter = _fighter()
    goblin = _goblin()
    goblin.equipped_armor = _armor("chain_shirt")
    goblin.equipped_shield = _armor("shield")
    seed = _seed_with_rolls([15, 3, 9])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    ).valid
    attack = _last(collector, "attack_resolved")
    assert attack.payload["target_ac"] == 17
    assert attack.payload["hit"] is False  # 14 < 17


# --- consumables are consumed ------------------------------------------------------


def test_consumables_are_consumed() -> None:
    """SRD 5.2, ch. 7 "Consumables": drinking a potion spends it. The
    fighter at 5 hp drinks a 6-hp healing potion twice: +6 hp each use,
    clamped at maximum hp, the stack counts down 2 -> 1 -> gone, and the
    depleted item is no longer usable."""
    fighter = _fighter()
    fighter.apply_damage(7)  # 12 -> 5 hp
    fighter.inventory.items["potion"] = Item(
        item_id="potion",
        name="Healing Potion",
        quantity=2,
        category=ItemCategory.CONSUMABLE,
        healing=6,
        weight_lbs=0.5,
    )
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3])  # initiative only; healing does not roll
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)

    def _drink() -> None:
        result = engine.resolve(
            game,
            combat,
            GenericActionProposal(
                actor_id=fighter.id,
                action_type=ActionType.USE_ITEM,
                item_id="potion",
            ),
            collector,
        )
        assert result.valid
        engine.advance_turn(game, combat, collector)  # the goblin's turn
        engine.advance_turn(game, combat, collector)  # the fighter's next turn

    _drink()
    assert fighter.hit_points.current == 11  # 5 + 6
    assert fighter.inventory.get_item("potion").quantity == 1
    used = _last(collector, "item_used")
    assert used.payload["item_id"] == "potion"
    assert used.payload["detail"] == "consumed"
    healed = _last(collector, "healing_applied")
    assert healed.payload["amount"] == 6
    assert healed.payload["hp_after"] == 11

    _drink()
    assert fighter.hit_points.current == 12  # 11 + 6 clamped at maximum
    assert fighter.inventory.get_item("potion") is None  # the stack is gone

    # The depleted consumable is no longer usable: the action is rejected.
    result = engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id,
            action_type=ActionType.USE_ITEM,
            item_id="potion",
        ),
        collector,
    )
    assert result.valid is False
    assert result.error_code == "invalid_action"


# --- don and doff action cost --------------------------------------------------------


def test_don_and_doff_action_cost() -> None:
    """SRD 5.2, ch. 5 "Donning and Doffing Armor" — documented deviation:
    the SRD's per-armor don/doff times (one action for light, minutes for
    medium and heavy) ship as a uniform cost instead — donning an armor
    item (use_item) consumes the fighter's action for the turn, while
    doffing (unequip_armor) is a FREE action, usable even after the action
    is spent (the R7 spec §3 ruling, pinned as shipped)."""
    fighter = _fighter()
    fighter.equipped_armor = _armor("chain_shirt")
    fighter.inventory.items["plate"] = _armor("plate")
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3])  # initiative only; no rolls below
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)

    # Donning the plate costs the action: the equip resolves, and a second
    # action (the attack) is no longer available this turn.
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id,
            action_type=ActionType.USE_ITEM,
            item_id="plate",
        ),
        collector,
    ).valid
    assert fighter.equipped_armor.item_id == "plate"
    equipped = _last(collector, "item_used")
    assert equipped.payload["detail"] == "equipped"
    assert combat.economy.can_take_action(ActionType.ATTACK) is False

    # Doffing is free: it resolves even though the action is spent.
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id, action_type=ActionType.UNEQUIP_ARMOR
        ),
        collector,
    ).valid
    assert fighter.equipped_armor is None
    assert _last(collector, "armor_unequipped").payload["character_id"] == str(
        fighter.id
    )


# --- carry capacity blocks overload -------------------------------------------------


def _service() -> GameService:
    event_store = InMemoryEventRepository()
    return GameService(InMemoryGameRepository(event_store), event_store)


def _strong_command() -> AddCharacterCommand:
    return AddCharacterCommand(
        name="Arin",
        character_type="player",
        character_class="fighter",
        level=1,
        strength=16,  # capacity 15 x 16 = 240 lbs
        dexterity=13,
        constitution=15,
        intelligence=10,
        wisdom=12,
        charisma=9,
        armor_class=16,
        speed_ft=30,
        max_hp=12,
    )


def test_carry_capacity_blocks_overload() -> None:
    """SRD 5.2, ch. 6 "Lifting and Carrying": carrying capacity is 15 x the
    strength score. A STR 16 fighter carries 240 lbs; an over-capacity
    add is rejected whole — nothing is added, no event is recorded."""
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _strong_command())
    character = service._game(game_id).characters[arin_id]

    service.add_item(game_id, arin_id, "anvil", "Anvil", quantity=1, weight_lbs=200)
    assert character.inventory.weight_lbs() == 200

    # Exactly at capacity fits: 200 + 40 = 240 <= 240.
    service.add_item(game_id, arin_id, "chest", "Chest", quantity=1, weight_lbs=40)
    assert character.inventory.weight_lbs() == 240

    # One more pound overloads: the whole call is rejected, nothing added.
    before = dict(character.inventory.items)
    with pytest.raises(InsufficientResourceError, match="carry capacity"):
        service.add_item(
            game_id, arin_id, "anvil", "Anvil", quantity=1, weight_lbs=1
        )
    assert character.inventory.items == before
    gained = [
        e
        for e in service._collector(service._game(game_id)).events
        if e.event_type == "item_gained"
    ]
    assert [e.payload["item_id"] for e in gained] == ["anvil", "chest"]
