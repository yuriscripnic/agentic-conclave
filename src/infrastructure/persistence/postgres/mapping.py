# src/infrastructure/persistence/postgres/mapping.py
"""Game ↔ row and EventEnvelope ↔ row mapping (spec §6).

Serialization is explicit (no blind asdict): ids become strings, enums their
values. Rebuilding goes through the domain constructors so invalid stored
state fails loudly on load instead of silently propagating. Rows read from
PostgreSQL carry uuid.UUID / datetime values; hand-built dicts carry strings —
both are accepted.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.inventory import Inventory, Item, ItemCategory
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.common.errors import ValidationError
from domain.common.ids import CampaignId, CharacterId, EventId, GameId, LocationId
from domain.events.collector import EventEnvelope
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.armor import ArmorCategory
from domain.rules.skills import SkillType
from domain.world.game import Game, GameStatus


def _require(document: Mapping[str, object], key: str) -> object:
    if key not in document:
        raise ValidationError(f"corrupt persisted state: missing key '{key}'")
    return document[key]


def _as_int(value: object, label: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValidationError(f"corrupt persisted state: {label} must be an integer")
    return value


def _as_str(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"corrupt persisted state: {label} must be a string")
    return value


def _as_id(value: object, label: str) -> str:
    if isinstance(value, uuid.UUID):
        return str(value)
    return _as_str(value, label)


def _require_dict(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValidationError(f"corrupt persisted state: {label} must be an object")
    return value


def _require_list(value: object, label: str) -> list[object]:
    if not isinstance(value, list):
        raise ValidationError(f"corrupt persisted state: {label} must be a list")
    return value


# -- serialization (domain -> row values) ------------------------------------


def _ability_scores_document(scores: AbilityScores) -> dict[str, int]:
    return {
        "strength": scores.strength,
        "dexterity": scores.dexterity,
        "constitution": scores.constitution,
        "intelligence": scores.intelligence,
        "wisdom": scores.wisdom,
        "charisma": scores.charisma,
    }


def _as_float(value: object, label: str) -> float:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValidationError(f"corrupt persisted state: {label} must be a number")
    return float(value)


def _inventory_document(inventory: Inventory) -> dict[str, object]:
    return {
        "gold": inventory.gold,
        "items": {
            item.item_id: _item_document(item)
            for item in inventory.items.values()
        },
    }


def _item_document(item: Item) -> dict[str, object]:
    """The full Item document (R7): category, stats, weight, armor fields."""
    return {
        "item_id": item.item_id,
        "name": item.name,
        "quantity": item.quantity,
        "category": item.category.value,
        "weight_lbs": item.weight_lbs,
        "healing": item.healing,
        "armor_class": item.armor_class,
        "dex_cap": item.dex_cap,
        "armor_category": (
            None if item.armor_category is None else item.armor_category.value
        ),
        "weapon": (
            None if item.weapon is None else _weapon_document(item.weapon)
        ),
    }


def _weapon_document(weapon: Weapon) -> dict[str, object]:
    return {
        "weapon_id": weapon.weapon_id,
        "name": weapon.name,
        "damage_die_count": weapon.damage_die_count,
        "damage_die_size": weapon.damage_die_size,
        "ability": weapon.ability.value,
        "range_ft": weapon.range_ft,
        "reach_ft": weapon.reach_ft,
        "damage_type": weapon.damage_type,
    }


def _character_document(character: Character) -> dict[str, object]:
    return {
        "id": str(character.id),
        "name": character.name,
        "character_type": character.character_type.value,
        "character_class": (
            character.character_class.value if character.character_class else None
        ),
        "level": character.level,
        "ability_scores": _ability_scores_document(character.ability_scores),
        "armor_class": character.armor_class,
        "speed_ft": character.speed_ft,
        "hit_points": {
            "current": character.hit_points.current,
            "maximum": character.hit_points.maximum,
            "temporary": character.hit_points.temporary,
        },
        "conditions": [_condition_document(c) for c in character.conditions],
        "skill_proficiencies": sorted(
            skill.value for skill in character.skill_proficiencies
        ),
        "dead": character.is_dead(),
        "xp": character.xp,
        "xp_value": character.xp_value,
        "hit_dice_total": character.hit_dice_total,
        "hit_dice_spent": character.hit_dice_spent,
        "pending_asi": character.pending_asi,
        "prepared_spells": sorted(character.prepared_spells),
        "spell_slots_used": list(character.spell_slots_used),
        "concentrating_on": character.concentrating_on,
        "concentration_targets": [
            str(target_id) for target_id in character.concentration_targets
        ],
        "inventory": _inventory_document(character.inventory),
        "equipped_weapon": (
            None if character.equipped_weapon is None
            else _weapon_document(character.equipped_weapon)
        ),
        "equipped_armor": (
            None if character.equipped_armor is None
            else _item_document(character.equipped_armor)
        ),
        "equipped_shield": (
            None if character.equipped_shield is None
            else _item_document(character.equipped_shield)
        ),
        "creature_type": character.creature_type,
    }


def _condition_document(condition: ActiveCondition) -> object:
    """A bare condition serializes as a plain string (legacy-compatible);
    one with any optional field set serializes as a structured document."""
    if (
        condition.source_id is None
        and condition.save_ability is None
        and condition.save_dc is None
        and condition.rounds_remaining is None
    ):
        return condition.type.value
    document: dict[str, object] = {"type": condition.type.value}
    if condition.source_id is not None:
        document["source_id"] = str(condition.source_id)
    if condition.save_ability is not None:
        document["save_ability"] = condition.save_ability.value
    if condition.save_dc is not None:
        document["save_dc"] = condition.save_dc
    if condition.rounds_remaining is not None:
        document["rounds_remaining"] = condition.rounds_remaining
    return document


def game_to_row(game: Game) -> dict[str, object]:
    """Serialize the aggregate to games-table column values (state = JSONB doc)."""
    return {
        "id": str(game.game_id),
        "campaign_id": str(game.campaign_id),
        "campaign_name": game.campaign_name,
        "seed": game.seed,
        "version": game.version,
        "status": game.status.value,
        "state": {
            "characters": [
                _character_document(character)
                for character in game.characters.values()
            ],
            "party_ids": [str(character_id) for character_id in game.party_ids],
            "enemy_ids": [str(character_id) for character_id in game.enemy_ids],
            "status": game.status.value,
            "placements": {
                str(character_id): str(location_id)
                for character_id, location_id in game.placements.items()
            },
        },
    }


# -- deserialization (row values -> domain) -----------------------------------


def _hit_points_from(document: Mapping[str, object]) -> HitPoints:
    return HitPoints(
        current=_as_int(_require(document, "current"), "hit_points.current"),
        maximum=_as_int(_require(document, "maximum"), "hit_points.maximum"),
        # Legacy documents (pre temporary hp) carry no "temporary" key.
        temporary=_as_int(
            document.get("temporary", 0), "hit_points.temporary"
        ),
    )


def _ability_scores_from(document: Mapping[str, object]) -> AbilityScores:
    return AbilityScores(
        strength=_as_int(_require(document, "strength"), "ability.strength"),
        dexterity=_as_int(_require(document, "dexterity"), "ability.dexterity"),
        constitution=_as_int(
            _require(document, "constitution"), "ability.constitution"
        ),
        intelligence=_as_int(
            _require(document, "intelligence"), "ability.intelligence"
        ),
        wisdom=_as_int(_require(document, "wisdom"), "ability.wisdom"),
        charisma=_as_int(_require(document, "charisma"), "ability.charisma"),
    )


def _inventory_from(document: Mapping[str, object]) -> Inventory:
    items_document = _require_dict(_require(document, "items"), "inventory.items")
    items: dict[str, Item] = {}
    for item_id, entry in items_document.items():
        item_document = _require_dict(entry, f"inventory.items[{item_id}]")
        # The item id is the document key; legacy entries carry only
        # name/quantity and default to a plain MISC item (R7 spec §8).
        items[item_id] = _item_from(item_document, f"inventory.items[{item_id}]",
                                   item_id=item_id)
    return Inventory(
        items=items, gold=_as_int(_require(document, "gold"), "inventory.gold")
    )


def _item_from(
    document: Mapping[str, object],
    label: str,
    item_id: str | None = None,
) -> Item:
    """Rebuild an Item; optional fields default for legacy entries."""
    resolved_id = (
        item_id if item_id is not None
        else _as_str(_require(document, "item_id"), f"{label}.item_id")
    )
    category_value = document.get("category", "misc")
    try:
        category = ItemCategory(
            _as_str(category_value, f"{label}.category")
        )
    except ValueError as error:
        raise ValidationError(
            f"corrupt persisted state: unknown item category '{category_value}'"
        ) from error
    dex_cap_value = document.get("dex_cap")
    weapon_value = document.get("weapon")
    armor_category_value = document.get("armor_category")
    # armor_category: legacy documents (pre-armor-plan) hold none.
    if armor_category_value is None:
        armor_category = None
    else:
        try:
            armor_category = ArmorCategory(
                _as_str(armor_category_value, f"{label}.armor_category")
            )
        except ValueError as error:
            raise ValidationError(
                "corrupt persisted state: unknown armor category"
                f" '{armor_category_value}'"
            ) from error
    return Item(
        item_id=resolved_id,
        name=_as_str(_require(document, "name"), f"{label}.name"),
        quantity=_as_int(_require(document, "quantity"), f"{label}.quantity"),
        category=category,
        weight_lbs=_as_float(document.get("weight_lbs", 1.0), f"{label}.weight_lbs"),
        healing=_as_int(document.get("healing", 0), f"{label}.healing"),
        armor_class=_as_int(
            document.get("armor_class", 0), f"{label}.armor_class"
        ),
        dex_cap=(
            None if dex_cap_value is None
            else _as_int(dex_cap_value, f"{label}.dex_cap")
        ),
        weapon=(
            None if weapon_value is None
            else _weapon_from(_require_dict(weapon_value, f"{label}.weapon"))
        ),
        armor_category=armor_category,
    )


def _weapon_from(document: Mapping[str, object]) -> Weapon:
    ability_value = _as_str(_require(document, "ability"), "weapon.ability")
    try:
        ability = AbilityType(ability_value)
    except ValueError as error:
        raise ValidationError(
            f"corrupt persisted state: unknown ability '{ability_value}'"
        ) from error
    return Weapon(
        weapon_id=_as_str(_require(document, "weapon_id"), "weapon.weapon_id"),
        name=_as_str(_require(document, "name"), "weapon.name"),
        damage_die_count=_as_int(
            _require(document, "damage_die_count"), "weapon.die_count"
        ),
        damage_die_size=_as_int(
            _require(document, "damage_die_size"), "weapon.die_size"
        ),
        ability=ability,
        range_ft=_as_int(_require(document, "range_ft"), "weapon.range_ft"),
        reach_ft=_as_int(document.get("reach_ft", 5), "weapon.reach_ft"),
        damage_type=_as_str(
            document.get("damage_type", ""), "weapon.damage_type"
        ),
    )


def _condition_from(value: object, label: str) -> ActiveCondition:
    """Load one condition: a type-value string or a structured document."""
    if isinstance(value, str):
        document: Mapping[str, object] = {"type": value}
    elif isinstance(value, Mapping):
        document = value
    else:
        raise ValidationError(
            f"corrupt persisted state: {label} entries must be strings or objects"
        )
    type_value = _as_str(_require(document, "type"), f"{label}.type")
    try:
        condition_type = ConditionType(type_value)
    except ValueError as error:
        raise ValidationError(
            f"corrupt persisted state: unknown condition '{type_value}'"
        ) from error
    save_ability_value = document.get("save_ability")
    try:
        save_ability = (
            None
            if save_ability_value is None
            else AbilityType(_as_str(save_ability_value, f"{label}.save_ability"))
        )
    except ValueError as error:
        raise ValidationError(
            f"corrupt persisted state: unknown save ability '{save_ability_value}'"
        ) from error
    source_id_value = document.get("source_id")
    save_dc_value = document.get("save_dc")
    rounds_value = document.get("rounds_remaining")
    return ActiveCondition(
        type=condition_type,
        source_id=(
            None
            if source_id_value is None
            else CharacterId(_as_str(source_id_value, f"{label}.source_id"))
        ),
        save_ability=save_ability,
        save_dc=(
            None if save_dc_value is None else _as_int(save_dc_value, f"{label}.save_dc")
        ),
        rounds_remaining=(
            None
            if rounds_value is None
            else _as_int(rounds_value, f"{label}.rounds_remaining")
        ),
    )


def _skill_proficiencies_from(document: Mapping[str, object]) -> frozenset[SkillType]:
    """Optional key: legacy documents (pre-R6) deserialize to an empty set."""
    raw = document.get("skill_proficiencies")
    if raw is None:
        return frozenset()
    skills: set[SkillType] = set()
    for value in _require_list(raw, "character.skill_proficiencies"):
        skill_value = _as_str(value, "character.skill_proficiencies entry")
        try:
            skills.add(SkillType(skill_value))
        except ValueError as error:
            raise ValidationError(
                "corrupt persisted state: unknown skill proficiency"
                f" '{skill_value}'"
            ) from error
    return frozenset(skills)


def _prepared_spells_from(document: Mapping[str, object]) -> frozenset[str]:
    """Optional key: legacy documents (pre-R9) deserialize to an empty set."""
    raw = document.get("prepared_spells")
    if raw is None:
        return frozenset()
    spells: set[str] = set()
    for value in _require_list(raw, "character.prepared_spells"):
        spell_id = _as_str(value, "character.prepared_spells entry")
        if not spell_id.strip():
            raise ValidationError(
                "corrupt persisted state: prepared_spells entries"
                " must be non-empty spell ids"
            )
        spells.add(spell_id)
    return frozenset(spells)


def _spell_slots_used_from(document: Mapping[str, object]) -> tuple[int, ...]:
    """Optional key: legacy documents (pre-R9) default to all-unspent."""
    raw = document.get("spell_slots_used")
    if raw is None:
        return (0, 0, 0, 0, 0, 0, 0, 0, 0)
    values = _require_list(raw, "character.spell_slots_used")
    if len(values) != 9:
        raise ValidationError(
            "corrupt persisted state: spell_slots_used must hold"
            f" 9 counters, got {len(values)}"
        )
    return tuple(
        _as_int(value, f"character.spell_slots_used[{level}]")
        for level, value in enumerate(values, start=1)
    )


def _concentrating_on_from(document: Mapping[str, object]) -> str | None:
    """Optional key: legacy documents (pre-R9) hold no concentration."""
    raw = document.get("concentrating_on")
    if raw is None:
        return None
    spell_id = _as_str(raw, "character.concentrating_on")
    if not spell_id.strip():
        raise ValidationError(
            "corrupt persisted state: concentrating_on must be a"
            " non-empty spell id or null"
        )
    return spell_id


def _concentration_targets_from(
    document: Mapping[str, object],
) -> tuple[CharacterId, ...]:
    """Optional key: legacy documents (pre-R9 9b) hold no named targets."""
    raw = document.get("concentration_targets")
    if raw is None:
        return ()
    values = _require_list(raw, "character.concentration_targets")
    return tuple(
        CharacterId(_as_id(value, "character.concentration_targets[]"))
        for value in values
    )


def _character_from(document: Mapping[str, object]) -> Character:
    class_value = _require(document, "character_class")
    try:
        character_type = CharacterType(
            _as_str(_require(document, "character_type"), "character.character_type")
        )
        character_class = (
            None
            if class_value is None
            else CharacterClass(_as_str(class_value, "character.character_class"))
        )
    except ValueError as error:
        raise ValidationError(
            f"corrupt persisted state: unknown character enum value: {error}"
        ) from error
    conditions = [
        _condition_from(condition, "character.conditions")
        for condition in _require_list(
            _require(document, "conditions"), "character.conditions"
        )
    ]
    weapon_value = _require(document, "equipped_weapon")
    armor_value = document.get("equipped_armor")
    # equipped_shield: legacy documents (pre-armor-plan) hold no shield slot.
    shield_value = document.get("equipped_shield")
    dead_value = document.get("dead", False)
    if not isinstance(dead_value, bool):
        raise ValidationError("corrupt persisted state: character.dead must be a bool")
    character = Character(
        id=CharacterId(_as_id(_require(document, "id"), "character.id")),
        name=_as_str(_require(document, "name"), "character.name"),
        character_type=character_type,
        character_class=character_class,
        level=_as_int(_require(document, "level"), "character.level"),
        ability_scores=_ability_scores_from(
            _require_dict(
                _require(document, "ability_scores"), "character.ability_scores"
            )
        ),
        armor_class=_as_int(_require(document, "armor_class"), "character.armor_class"),
        speed_ft=_as_int(_require(document, "speed_ft"), "character.speed_ft"),
        hit_points=_hit_points_from(
            _require_dict(_require(document, "hit_points"), "character.hit_points")
        ),
        conditions=tuple(conditions),
        inventory=_inventory_from(
            _require_dict(_require(document, "inventory"), "character.inventory")
        ),
        equipped_weapon=(
            None
            if weapon_value is None
            else _weapon_from(_require_dict(weapon_value, "character.equipped_weapon"))
        ),
        skill_proficiencies=_skill_proficiencies_from(document),
        xp=_as_int(document.get("xp", 0), "character.xp"),
        xp_value=_as_int(document.get("xp_value", 0), "character.xp_value"),
        hit_dice_total=_as_int(
            document.get("hit_dice_total", 0), "character.hit_dice_total"
        ),
        hit_dice_spent=_as_int(
            document.get("hit_dice_spent", 0), "character.hit_dice_spent"
        ),
        pending_asi=_as_int(document.get("pending_asi", 0), "character.pending_asi"),
        prepared_spells=_prepared_spells_from(document),
        spell_slots_used=_spell_slots_used_from(document),
        concentrating_on=_concentrating_on_from(document),
        concentration_targets=_concentration_targets_from(document),
        equipped_armor=(
            None if armor_value is None
            else _item_from(
                _require_dict(armor_value, "character.equipped_armor"),
                "character.equipped_armor",
            )
        ),
        equipped_shield=(
            None if shield_value is None
            else _item_from(
                _require_dict(shield_value, "character.equipped_shield"),
                "character.equipped_shield",
            )
        ),
        creature_type=(
            _as_str(document["creature_type"], "character.creature_type")
            if "creature_type" in document
            else "humanoid"
        ),
    )
    if dead_value:
        character.mark_dead()
    return character


def game_from_row(row: Mapping[str, object]) -> Game:
    """Rebuild the aggregate from column values; ValidationError on any corruption."""
    try:
        return _game_from_row(row)
    except ValidationError as error:
        # Domain constructors raise their own ValidationErrors (e.g. invalid HP);
        # normalize them to the same corruption marker as our structural checks.
        if str(error).startswith("corrupt persisted state"):
            raise
        raise ValidationError(f"corrupt persisted state: {error}") from error


def _game_from_row(row: Mapping[str, object]) -> Game:
    try:
        status = GameStatus(_as_str(_require(row, "status"), "game.status"))
    except ValueError as error:
        raise ValidationError(f"corrupt persisted state: {error}") from error
    state = _require_dict(_require(row, "state"), "game.state")

    characters: dict[CharacterId, Character] = {}
    for entry in _require_list(_require(state, "characters"), "game.state.characters"):
        character = _character_from(_require_dict(entry, "game.state.characters[]"))
        characters[character.id] = character

    game = Game(
        game_id=GameId(_as_id(_require(row, "id"), "game.id")),
        campaign_id=CampaignId(
            _as_id(_require(row, "campaign_id"), "game.campaign_id")
        ),
        campaign_name=_as_str(_require(row, "campaign_name"), "game.campaign_name"),
        seed=_as_int(_require(row, "seed"), "game.seed"),
        characters=characters,
        party_ids=[
            CharacterId(_as_id(value, "game.party_ids[]"))
            for value in _require_list(_require(state, "party_ids"), "game.party_ids")
        ],
        enemy_ids=[
            CharacterId(_as_id(value, "game.enemy_ids[]"))
            for value in _require_list(_require(state, "enemy_ids"), "game.enemy_ids")
        ],
        status=status,
        placements=_placements_from(state),
    )
    game.version = _as_int(_require(row, "version"), "game.version")
    return game


def _placements_from(document: Mapping[str, object]) -> dict[CharacterId, LocationId]:
    """Optional key: older rows (pre-placements) deserialize to {}."""
    raw = document.get("placements")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValidationError("corrupt persisted state: game.state.placements")
    return {
        CharacterId(
            _as_id(key, "game.state.placements key")
        ): LocationId(_as_id(value, "game.state.placements value"))
        for key, value in raw.items()
    }


def event_to_row(game_id: GameId, envelope: EventEnvelope) -> dict[str, object]:
    return {
        "game_id": str(game_id),
        "sequence": envelope.sequence,
        "event_id": str(envelope.event_id),
        "occurred_at": envelope.occurred_at,
        "event_type": envelope.event_type,
        "payload": envelope.payload,
    }


def row_to_event(row: Mapping[str, object], game_id: GameId) -> EventEnvelope:
    """Rebuild an envelope; DB rows carry datetime/UUID values, dicts carry strings."""
    occurred_at = _require(row, "occurred_at")
    return EventEnvelope(
        sequence=_as_int(_require(row, "sequence"), "event.sequence"),
        event_id=EventId(_as_id(_require(row, "event_id"), "event.event_id")),
        game_id=game_id,
        occurred_at=(
            occurred_at.isoformat()
            if isinstance(occurred_at, datetime)
            else _as_str(occurred_at, "event.occurred_at")
        ),
        event_type=_as_str(_require(row, "event_type"), "event.event_type"),
        payload=_require_dict(_require(row, "payload"), "event.payload"),
    )
