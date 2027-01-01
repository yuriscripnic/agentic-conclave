"""Spell value objects and slot tables (R9 spec §2-§3).

The dataclasses carry identity and structure; the loader (infrastructure) is
the one validating the closed vocabularies against the TOML, so a deferred
row can load with placeholder effect fields.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from domain.common.errors import ValidationError
from domain.common.ids import CharacterId
from domain.rules.dice import DiceRoller
from domain.rules.progression import MAX_LEVEL, MIN_LEVEL

if TYPE_CHECKING:
    from domain.rules.ruleset import Ruleset
    from domain.world.game import Game

#: Lowest slot level (cantrips are level 0 and spend no slot).
MIN_SLOT_LEVEL = 1

#: Highest spell level (cantrips are level 0).
MAX_SPELL_LEVEL = 9

#: Closed effect vocabulary (R9 spec §3); the engine dispatches on these.
SPELL_EFFECTS: frozenset[str] = frozenset(
    {
        "spell_attack_damage",
        "save_damage",
        "auto_damage",
        "save_condition",
        "aoe_save_damage",
        "auto_condition",
        "heal",
        "buff",
        "utility",
        "staged_condition",
        "save_buff",
        "weapon_attack",
        "restore_condition",
        "remove_curse",
        "stabilize",
        "revive",
        "temp_hp",
        "hp_bonus",
        "counter_spell",
        "slow_fall",
        "teleport",
        "aoe_save_buff",
        "telekinesis",
    }
)

#: Casting-time vocabulary (R9 spec §2).
CASTING_TIMES: frozenset[str] = frozenset(
    {"action", "bonus_action", "reaction", "ritual_note"}
)

#: Scaling vocabulary: cantrips scale with character level; slot_level adds
#: dice per level; none never scales.
SPELL_SCALING: frozenset[str] = frozenset({"cantrip", "none", "slot_level"})

#: Spell save abilities use the SRD short forms (R9 spec §2).
SPELL_SAVE_ABILITIES: frozenset[str] = frozenset(
    {"str", "dex", "con", "int", "wis", "cha"}
)

#: Save outcomes for save-backed effects.
SAVE_SUCCESSES: frozenset[str] = frozenset({"none", "half"})

#: Caster types a class may declare (R9 spec §2).
CASTER_TYPES: frozenset[str] = frozenset({"full", "none"})

#: Preparation models (R9 spec §2).
PREPARATION_MODES: frozenset[str] = frozenset({"known_list", "whole_list"})


@dataclass(frozen=True)
class SpellData:
    """One spell row: identity plus the mechanical shape the engine dispatches on."""

    spell_id: str
    name: str
    level: int
    classes: tuple[str, ...]
    casting_time: str
    range_ft: int
    aoe: str
    concentration: bool
    ritual: bool
    effect: str
    damage_die_count: int
    damage_die_size: int
    damage_type: str
    scaling: str
    save_ability: str
    save_success: str
    condition: str
    duration_rounds: int
    status: str
    deferred_reason: str = ""
    # Flat bonus added to the rolled damage dice (magic missile: 3 darts of
    # 1d4+1, shipped as 3d4 with damage_bonus 3).
    damage_bonus: int = 0
    # SRD 5.2 cover rider (sacred flame): the target gains no benefit from
    # cover for this spell's saving throw.
    cover_bypass: bool = False
    # Number of targets a multi-target cast names (spell-vocabulary-growth
    # Task 1); 1 for every single-target row.
    targets_count: int = 1
    # Duration-tracked numeric buff (spell-vocabulary-growth Task 2): the
    # closed kind and its value in the kind's unit (feet for speed, AC
    # points for ac, 0 for haste — its riders are fixed).
    buff_kind: str = ""
    buff_value: int = 0
    # Per-slot buff_value scaling (mobility row 36): added to buff_value for
    # each slot level above the spell's level (fly: +20/slot above 3).
    buff_value_per_slot: int = 0
    # Closed per-spell choice values (effect-modifier-layer design §4): empty
    # for rows without a choice; a choice-bearing buff_kind requires them.
    choices: tuple[str, ...] = ()
    # Staged-save condition progression (petrified-condition spec §6):
    # ``initial_condition`` is the intermediate condition, the two thresholds
    # bound the repeated end-of-turn saves that end or commit it.
    initial_condition: str = ""
    stage_fail_threshold: int = 0
    stage_success_threshold: int = 0
    # End-of-turn repeat save for save_buff rows (ray_of_enfeeblement):
    # ActiveEffect stores the save ability/DC and the engine rolls a fresh
    # save at each of the target's turn ends, ending the effect on success.
    repeat_save: bool = False
    # Extended heal verb (restoration-life-effects design §3): flat healing,
    # dice bonuses, to-max healing and the mass-heal pool.
    flat_heal: int = 0                 # flat HP restored; 0 = roll dice
    flat_heal_per_slot: int = 0        # +flat per slot level above base
    heal_dice_bonus: int = 0           # +N added to rolled healing dice
    heal_uses_caster_modifier: bool = True  # False = dice + bonus only
    heal_to_max: bool = False          # restore current to maximum
    heal_pool: int = 0                 # shared pool split across targets
    # Variable target count: 0 = fixed targets_count; -1 = unbounded (>= 1);
    # > 0 = at most N (>= 1).
    max_targets: int = 0
    # Conditions ended by the effect, in deterministic priority order.
    ends_conditions: tuple[str, ...] = ()
    # Revival verb (restoration-life-effects design §3): 1 for revivify;
    # 0 restores the target to its hit point maximum.
    revive_hp: int = 0
    # Temporary HP verb (false_life): dice plus flat bonus, scaled per slot.
    temp_hp_die_count: int = 0
    temp_hp_die_size: int = 0
    temp_hp_bonus: int = 0
    temp_hp_per_slot: int = 0
    # Maximum-HP bonus verb (aid): flat bonus plus per-slot scaling.
    hp_bonus: int = 0
    hp_bonus_per_slot: int = 0
    # Reaction-economy: a buff that lasts until the start of the caster's
    # next turn (shield) instead of a round count.
    until_turn_start: bool = False
    # Teleport verb (mobility row 36, design §2.2): the straight-line
    # destination range in feet, whether the caster may carry one willing
    # ally, and whether the destination must be visible.
    teleport_range_ft: int = 0
    teleport_carries_ally: bool = False
    teleport_requires_sight: bool = True

    @property
    def is_deferred(self) -> bool:
        return self.status == "deferred"

    def __post_init__(self) -> None:
        if not self.spell_id.strip():
            raise ValidationError("spell_id must be a non-empty string")
        if not self.name.strip():
            raise ValidationError("spell name must be a non-empty string")
        if not self.classes or not all(
            class_id.strip() for class_id in self.classes
        ):
            raise ValidationError(
                f"spell {self.spell_id!r} must list at least one class"
            )
        if not 0 <= self.level <= MAX_SPELL_LEVEL:
            raise ValidationError(
                f"spell {self.spell_id!r} level must be between 0 and "
                f"{MAX_SPELL_LEVEL}, got {self.level}"
            )
        if self.range_ft < 0:
            raise ValidationError(
                f"spell {self.spell_id!r} range_ft must be >= 0, got {self.range_ft}"
            )
        if self.damage_die_count < 0 or self.damage_die_size < 0:
            raise ValidationError(
                f"spell {self.spell_id!r} damage dice must be non-negative"
            )
        if self.damage_bonus < 0:
            raise ValidationError(
                f"spell {self.spell_id!r} damage_bonus must be non-negative, "
                f"got {self.damage_bonus}"
            )
        if self.duration_rounds < 0:
            raise ValidationError(
                f"spell {self.spell_id!r} duration_rounds must be non-negative"
            )
        if self.targets_count < 1:
            raise ValidationError(
                f"spell {self.spell_id!r} targets_count must be >= 1, "
                f"got {self.targets_count}"
            )
        if self.buff_value < 0:
            raise ValidationError(
                f"spell {self.spell_id!r} buff_value must be non-negative, "
                f"got {self.buff_value}"
            )
        if self.buff_value_per_slot < 0:
            raise ValidationError(
                f"spell {self.spell_id!r} buff_value_per_slot must be "
                f"non-negative, got {self.buff_value_per_slot}"
            )
        if self.teleport_range_ft < 0:
            raise ValidationError(
                f"spell {self.spell_id!r} teleport_range_ft must be "
                f"non-negative, got {self.teleport_range_ft}"
            )
        if any(
            not isinstance(choice, str) or not choice.strip()
            for choice in self.choices
        ):
            raise ValidationError(
                f"spell {self.spell_id!r} choices must be non-empty strings"
            )
        if len(set(self.choices)) != len(self.choices):
            raise ValidationError(
                f"spell {self.spell_id!r} choices must not repeat"
            )
        for field_name in (
            "flat_heal",
            "flat_heal_per_slot",
            "heal_dice_bonus",
            "heal_pool",
            "revive_hp",
            "temp_hp_die_count",
            "temp_hp_die_size",
            "temp_hp_bonus",
            "temp_hp_per_slot",
            "hp_bonus",
            "hp_bonus_per_slot",
        ):
            value = getattr(self, field_name)
            if value < 0:
                raise ValidationError(
                    f"spell {self.spell_id!r} {field_name} must be "
                    f"non-negative, got {value}"
                )
        if self.max_targets < -1:
            raise ValidationError(
                f"spell {self.spell_id!r} max_targets must be -1 or >= 1, "
                f"got {self.max_targets}"
            )
        if any(
            not isinstance(condition, str) or not condition.strip()
            for condition in self.ends_conditions
        ):
            raise ValidationError(
                f"spell {self.spell_id!r} ends_conditions must be non-empty "
                f"strings"
            )
        if len(set(self.ends_conditions)) != len(self.ends_conditions):
            raise ValidationError(
                f"spell {self.spell_id!r} ends_conditions must not repeat"
            )
        if self.status not in {"active", "deferred"}:
            raise ValidationError(
                f"spell {self.spell_id!r} status must be 'active' or 'deferred', "
                f"got {self.status!r}"
            )
        if self.is_deferred and not self.deferred_reason.strip():
            raise ValidationError(
                f"spell {self.spell_id!r} is deferred and needs deferred_reason"
            )


@dataclass(frozen=True)
class SlotTable:
    """Slots per spell level 1..9 for one caster type at one class level."""

    caster_type: str
    level: int
    slots: tuple[int, ...]

    def __post_init__(self) -> None:
        if self.caster_type not in CASTER_TYPES:
            raise ValidationError(
                f"slot table caster_type must be one of {sorted(CASTER_TYPES)}, "
                f"got {self.caster_type!r}"
            )
        if not MIN_LEVEL <= self.level <= MAX_LEVEL:
            raise ValidationError(
                f"slot table level must be between {MIN_LEVEL} and {MAX_LEVEL}, "
                f"got {self.level}"
            )
        if len(self.slots) != 9 or any(slots < 0 for slots in self.slots):
            raise ValidationError(
                f"slot table for {self.caster_type!r} level {self.level} must "
                f"carry nine non-negative slot counts (spell levels 1..9)"
            )


# -- spell math (R9 spec §4-§6) -------------------------------------------------


def active_blessed(game: Game, character_id: CharacterId) -> bool:
    """True while ``character_id`` is a named ally of a held bless (R9 9b).

    A character is blessed exactly while some caster in the game holds
    concentration on bless and named them at cast time
    (``Character.concentration_targets``). Because the named targets are
    cleared by ``Character.end_concentration``, every break path (damage,
    a new spell, incapacitation, death) expires the blessing with the
    concentration — no separate cleanup exists to forget.
    """
    return any(
        caster.concentrating_on == "bless"
        and character_id in caster.concentration_targets
        for caster in game.characters.values()
    )


def bless_d4_bonus(
    game: Game, character_id: CharacterId, dice: DiceRoller
) -> int:
    """The bless rider's 1d4 for one roll, or 0 when not blessed (R9 9b).

    The die is consumed only when the character is actually blessed, so a
    non-blessed character's dice stream is untouched. The bonus rides
    attack rolls and saving throws — callers must not add it to damage.
    """
    if not active_blessed(game, character_id):
        return 0
    return dice.roll(1, 4).total


def magic_weapon_bonus(slot_level: int) -> int:
    """SRD 5.2 magic weapon attack/damage bonus for the slot level used.

    Base (level 2) is +1; slots 3-5 give +2; slot 6 or higher gives +3.
    """
    if not MIN_SLOT_LEVEL <= slot_level <= MAX_SPELL_LEVEL:
        raise ValidationError(
            f"slot level must be between {MIN_SLOT_LEVEL} and "
            f"{MAX_SPELL_LEVEL}, got {slot_level}"
        )
    if slot_level >= 6:
        return 3
    if slot_level >= 3:
        return 2
    return 1


def spell_save_dc(ability_mod: int, proficiency: int) -> int:
    """Spell save DC: 8 + spellcasting-ability modifier + proficiency bonus.

    Pure math over caller-supplied ints (R9 spec §4); the character's
    spellcasting ability and level are the caller's concern, so this module
    stays independent of :mod:`domain.character`.
    """
    if proficiency < 0:
        raise ValidationError(
            f"proficiency bonus must be non-negative, got {proficiency}"
        )
    return 8 + ability_mod + proficiency


def spell_attack_bonus(ability_mod: int, proficiency: int) -> int:
    """Spell attack bonus: spellcasting-ability modifier + proficiency bonus."""
    if proficiency < 0:
        raise ValidationError(
            f"proficiency bonus must be non-negative, got {proficiency}"
        )
    return ability_mod + proficiency


#: SRD 5.2 cantrip scaling tiers: damage dice step at character levels 5,
#: 11 and 17. A level maps to the number of damage dice the cantrip rolls.
_CANTRIP_TIERS: tuple[tuple[int, int], ...] = (
    (17, 4),
    (11, 3),
    (5, 2),
    (1, 1),
)


def _cantrip_dice_count(character_level: int) -> int:
    """Dice count for a cantrip cast by a character of ``character_level``."""
    if not MIN_LEVEL <= character_level <= MAX_LEVEL:
        raise ValidationError(
            f"character level must be between {MIN_LEVEL} and {MAX_LEVEL}, "
            f"got {character_level}"
        )
    for threshold, dice in _CANTRIP_TIERS:
        if character_level >= threshold:
            return dice
    raise AssertionError("unreachable: tier table covers every level")


def spell_damage_dice(
    spell: SpellData, slot_level: int, *, character_level: int = 1
) -> tuple[int, int]:
    """Damage dice for casting ``spell`` in a slot of ``slot_level``.

    Scaling rule (R9 spec §5): ``"none"`` never scales; ``"slot_level"``
    adds one of the spell's own dice per slot level above its base level;
    ``"cantrip"`` scales with the caster's CHARACTER level through the SRD
    tier table (1-4 → 1, 5-10 → 2, 11-16 → 3, 17-20 → 4 dice). A
    ``slot_level`` below the spell's base level is a domain
    ``ValidationError`` — the resolver must never build such a cast.
    """
    if not 0 <= slot_level <= MAX_SPELL_LEVEL:
        raise ValidationError(
            f"slot level must be between 0 (cantrip) and {MAX_SPELL_LEVEL}, "
            f"got {slot_level}"
        )
    if slot_level < spell.level:
        raise ValidationError(
            f"spell {spell.spell_id!r} has base level {spell.level}; cannot "
            f"cast it in a lower slot level {slot_level}"
        )
    if spell.scaling == "slot_level":
        count = spell.damage_die_count + (slot_level - spell.level)
    elif spell.scaling == "cantrip":
        count = _cantrip_dice_count(character_level)
    else:
        count = spell.damage_die_count
    return (count, spell.damage_die_size)


def slot_totals(
    caster_type: str, level: int, ruleset: Ruleset
) -> tuple[int, ...]:
    """Slots of spell levels 1..9 for ``caster_type`` at class ``level``.

    Reads the ruleset's slot table (R9 spec §2); class levels below 1
    (cantrip-only NPCs, or the pre-first level edge) yield nine zeros rather
    than consulting the table. The protocol import is type-only: the caller
    passes any object satisfying the Ruleset port.
    """
    if level < MIN_SLOT_LEVEL:
        return (0, 0, 0, 0, 0, 0, 0, 0, 0)
    if not level <= MAX_LEVEL:
        raise ValidationError(
            f"level must be between {MIN_LEVEL} and {MAX_LEVEL}, got {level}"
        )
    return tuple(ruleset.slot_table(caster_type, level).slots)
