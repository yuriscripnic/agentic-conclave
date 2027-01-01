"""Application commands — statements of intent (CLAUDE.md §12: commands, not events)."""

from __future__ import annotations

from dataclasses import dataclass

from domain.character.abilities import AbilityType
from domain.common.ids import CharacterId, GameId
from domain.rules.ruleset import Ruleset


@dataclass(frozen=True)
class CreateGameCommand:
    campaign_name: str = "The Forgotten Ruins"
    seed: int | None = None


@dataclass(frozen=True)
class WeaponSpec:
    weapon_id: str
    name: str
    damage_die_count: int
    damage_die_size: int
    ability: str = "strength"
    range_ft: int = 5
    reach_ft: int = 5
    damage_type: str = ""


def weapon_spec(ruleset: Ruleset, weapon_id: str) -> WeaponSpec:
    """Resolve a ruleset weapon id into the command carry-type (R2 spec §2)."""
    weapon = ruleset.weapon(weapon_id)
    return WeaponSpec(
        weapon_id=weapon.weapon_id,
        name=weapon.name,
        damage_die_count=weapon.damage_die_count,
        damage_die_size=weapon.damage_die_size,
        ability=weapon.ability.value
        if isinstance(weapon.ability, AbilityType)
        else str(weapon.ability),
        range_ft=weapon.range_ft,
        reach_ft=weapon.reach_ft,
        damage_type=weapon.damage_type,
    )


@dataclass(frozen=True)
class AddCharacterCommand:
    name: str
    character_type: str = "player"
    character_class: str | None = None
    level: int = 1
    strength: int = 10
    dexterity: int = 10
    constitution: int = 10
    intelligence: int = 10
    wisdom: int = 10
    charisma: int = 10
    armor_class: int = 10
    speed_ft: int = 30
    max_hp: int = 1
    weapon: WeaponSpec | None = None
    # XP the character is worth when defeated (R8); statblock enemies map it
    # from their statblock, everything else defaults to 0.
    xp_value: int = 0
    # SRD 5.2 creature type (effect-modifier-layer Task 2).
    creature_type: str = "humanoid"


@dataclass(frozen=True)
class SubmitActionCommand:
    game_id: GameId
    actor_id: CharacterId
    action_type: str
    target_id: CharacterId | None = None
    weapon_id: str | None = None
    ability: str | None = None
    skill: str | None = None
    dc: int | None = None
    item_id: str | None = None
    trigger: str | None = None
    # Readied-action closed response vocabulary value (reaction-economy §4.1).
    ready_response: str | None = None
    # R9 cast_spell carry (spec §7): slot_level 0 means "the spell's base
    # level" (the boundary resolves the default); origin is a board
    # coordinate pair, parsed into a Square at the boundary.
    spell_id: str | None = None
    slot_level: int = 0
    origin: tuple[int, int] | None = None
    direction: str | None = None
    # Bridge design §3: the destination square of a move, as a board
    # coordinate pair parsed into a Square at the boundary.
    square: tuple[int, int] | None = None
    # Spell-vocabulary-growth Task 1: named targets for a multi-target cast
    # (additive; single-target casts keep using target_id).
    target_ids: tuple[CharacterId, ...] = ()
    # Effect-modifier-layer Task 2: closed per-spell choice value (additive).
    choice: str = ""
    # Restoration-life-effects Task 3: condition choice for restore_condition.
    condition_choice: str | None = None
    # Mobility row 36 Task 2: teleport destination, parsed into a Square at
    # the boundary.
    destination: tuple[int, int] | None = None


@dataclass(frozen=True)
class SubmitReactionCommand:
    """Answer the oldest pending reaction trigger (reaction-economy §2.7)."""

    game_id: GameId
    actor_id: CharacterId
    take: bool


@dataclass(frozen=True)
class TravelCommand:
    game_id: GameId
    actor_id: CharacterId
    direction: str
