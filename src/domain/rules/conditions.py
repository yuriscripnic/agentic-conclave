"""Typed SRD 5.2 conditions and their effects table (R4 spec §2-3)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from domain.character.abilities import AbilityType
from domain.common.ids import CharacterId
from domain.rules.damage import DAMAGE_TYPES
from domain.rules.dice import RollMode


class ConditionType(StrEnum):
    BLINDED = "blinded"
    DEAFENED = "deafened"
    FRIGHTENED = "frightened"
    GRAPPLED = "grappled"
    INCAPACITATED = "incapacitated"
    INVISIBLE = "invisible"
    PARALYZED = "paralyzed"
    PETRIFIED = "petrified"
    POISONED = "poisoned"
    PRONE = "prone"
    RESTRAINED = "restrained"
    STUNNED = "stunned"
    UNCONSCIOUS = "unconscious"
    CHARMED = "charmed"
    EXHAUSTED = "exhausted"


@dataclass(frozen=True)
class ActiveCondition:
    type: ConditionType
    source_id: CharacterId | None = None   # frightened's fear source
    save_ability: AbilityType | None = None
    save_dc: int | None = None
    # Rounds left before a timed condition expires (R9 9b): None means the
    # condition has no duration cap and only its recovery save can end it.
    rounds_remaining: int | None = None
    # Exhaustion only: the SRD 5.2 exhaustion track level (1-6). None for
    # every other condition type.
    exhaustion_level: int | None = None


@dataclass(frozen=True)
class ConditionEffects:
    attacks_against_you: RollMode = RollMode.NORMAL
    your_attack_rolls: RollMode = RollMode.NORMAL
    your_ability_checks: RollMode = RollMode.NORMAL
    auto_fail_saves: frozenset[AbilityType] = field(default_factory=frozenset)
    auto_fail_checks_sight: bool = False
    auto_fail_checks_hearing: bool = False
    speed_zero: bool = False
    blocks_actions: bool = False
    attacks_within_5ft_auto_crit: bool = False
    attacks_within_5ft_advantage: bool = False
    damage_resistances: frozenset[str] = field(default_factory=frozenset)
    damage_immunities: frozenset[str] = field(default_factory=frozenset)
    condition_immunities: frozenset[ConditionType] = field(
        default_factory=frozenset
    )


_E: dict[ConditionType, ConditionEffects] = {
    ConditionType.BLINDED: ConditionEffects(
        attacks_against_you=RollMode.ADVANTAGE,
        your_attack_rolls=RollMode.DISADVANTAGE,
        auto_fail_checks_sight=True,
    ),
    ConditionType.DEAFENED: ConditionEffects(auto_fail_checks_hearing=True),
    ConditionType.FRIGHTENED: ConditionEffects(
        your_attack_rolls=RollMode.DISADVANTAGE,
        your_ability_checks=RollMode.DISADVANTAGE,
    ),
    # R6: grappled is speed zero only — it does not block actions (the
    # grappled creature still attacks and escapes; SRD 5.2).
    ConditionType.GRAPPLED: ConditionEffects(speed_zero=True),
    ConditionType.INCAPACITATED: ConditionEffects(blocks_actions=True),
    ConditionType.INVISIBLE: ConditionEffects(
        attacks_against_you=RollMode.DISADVANTAGE,
        your_attack_rolls=RollMode.ADVANTAGE,
    ),
    ConditionType.PARALYZED: ConditionEffects(
        attacks_against_you=RollMode.ADVANTAGE,
        auto_fail_saves=frozenset(
            {AbilityType.STRENGTH, AbilityType.DEXTERITY}
        ),
        speed_zero=True,
        blocks_actions=True,
        attacks_within_5ft_auto_crit=True,
        attacks_within_5ft_advantage=True,
    ),
    ConditionType.PETRIFIED: ConditionEffects(
        attacks_against_you=RollMode.ADVANTAGE,
        auto_fail_saves=frozenset(
            {AbilityType.STRENGTH, AbilityType.DEXTERITY}
        ),
        speed_zero=True,
        blocks_actions=True,
        damage_resistances=DAMAGE_TYPES,
        condition_immunities=frozenset({ConditionType.POISONED}),
    ),
    ConditionType.POISONED: ConditionEffects(
        your_attack_rolls=RollMode.DISADVANTAGE,
        your_ability_checks=RollMode.DISADVANTAGE,
    ),
    ConditionType.PRONE: ConditionEffects(
        attacks_against_you=RollMode.DISADVANTAGE,  # 5+ ft ranged case
        your_attack_rolls=RollMode.DISADVANTAGE,
        attacks_within_5ft_advantage=True,  # melee adjacency vs you
    ),
    ConditionType.RESTRAINED: ConditionEffects(
        attacks_against_you=RollMode.ADVANTAGE,
        your_attack_rolls=RollMode.DISADVANTAGE,
        auto_fail_saves=frozenset({AbilityType.DEXTERITY}),
        speed_zero=True,
    ),
    ConditionType.STUNNED: ConditionEffects(
        attacks_against_you=RollMode.ADVANTAGE,
        auto_fail_saves=frozenset(
            {AbilityType.STRENGTH, AbilityType.DEXTERITY}
        ),
        blocks_actions=True,
        attacks_within_5ft_advantage=True,
    ),
    ConditionType.UNCONSCIOUS: ConditionEffects(
        speed_zero=True,
        blocks_actions=True,
        attacks_within_5ft_auto_crit=True,
        attacks_within_5ft_advantage=True,
    ),
    # Charmed is a gating row: its mechanical effects (no attacking the
    # charmer, social advantage) are enforced by interaction rules, not by
    # roll-mode modifiers here.
    ConditionType.CHARMED: ConditionEffects(),
}
EFFECTS: dict[ConditionType, ConditionEffects] = _E

# SRD 5.2 exhaustion track, keyed by level (1-6). Levels 1 and 4 carry the
# empty row: the level-1 speed reduction (10 ft) and the level-4 HP-maximum
# halving are deferred to their own rules work. Level 6 is also empty here —
# it is an application-time death, not a row of roll modifiers.
EXHAUSTION_EFFECTS: dict[int, ConditionEffects] = {
    1: ConditionEffects(),
    2: ConditionEffects(your_ability_checks=RollMode.DISADVANTAGE),
    3: ConditionEffects(
        your_attack_rolls=RollMode.DISADVANTAGE,
        your_ability_checks=RollMode.DISADVANTAGE,
    ),
    4: ConditionEffects(),
    5: ConditionEffects(speed_zero=True),
    6: ConditionEffects(),
}


class _Conditioned(Protocol):
    """Minimal structural view of a character carrying active conditions."""

    @property
    def conditions(self) -> Sequence[ActiveCondition]: ...


def _combine_modes(a: RollMode, b: RollMode) -> RollMode:
    if a is b:
        return a
    if {a, b} == {RollMode.ADVANTAGE, RollMode.DISADVANTAGE}:
        return RollMode.NORMAL
    if a is RollMode.NORMAL:
        return b
    return a


def combine_modes(a: RollMode, b: RollMode) -> RollMode:
    """Combine two roll modes (R4 stacking rule: any ADV + any DIS -> NORMAL)."""
    return _combine_modes(a, b)


def _reduce_modes(modes: Iterable[RollMode]) -> RollMode:
    result = RollMode.NORMAL
    for mode in modes:
        result = _combine_modes(result, mode)
    return result


def combine(rows: list[ConditionEffects]) -> ConditionEffects:
    """Combine every active condition's row (R4 spec §3 stacking rule)."""
    if not rows:
        return ConditionEffects()
    return ConditionEffects(
        attacks_against_you=_reduce_modes(r.attacks_against_you for r in rows),
        your_attack_rolls=_reduce_modes(r.your_attack_rolls for r in rows),
        your_ability_checks=_reduce_modes(r.your_ability_checks for r in rows),
        auto_fail_saves=frozenset().union(
            *(r.auto_fail_saves for r in rows)
        ),
        auto_fail_checks_sight=any(r.auto_fail_checks_sight for r in rows),
        auto_fail_checks_hearing=any(r.auto_fail_checks_hearing for r in rows),
        speed_zero=any(r.speed_zero for r in rows),
        blocks_actions=any(r.blocks_actions for r in rows),
        attacks_within_5ft_auto_crit=any(
            r.attacks_within_5ft_auto_crit for r in rows
        ),
        attacks_within_5ft_advantage=any(
            r.attacks_within_5ft_advantage for r in rows
        ),
        damage_resistances=frozenset().union(
            *(r.damage_resistances for r in rows)
        ),
        damage_immunities=frozenset().union(
            *(r.damage_immunities for r in rows)
        ),
        condition_immunities=frozenset().union(
            *(r.condition_immunities for r in rows)
        ),
    )


def row_for(condition: ActiveCondition) -> ConditionEffects:
    """The condition's effects row: exhaustion is keyed by its track level."""
    if condition.type is ConditionType.EXHAUSTED:
        return EXHAUSTION_EFFECTS[condition.exhaustion_level or 1]
    return EFFECTS[condition.type]


def has(character: _Conditioned, condition_type: ConditionType) -> bool:
    """True if the character has the given condition active."""
    return any(c.type is condition_type for c in character.conditions)


def find(
    character: _Conditioned, condition_type: ConditionType
) -> ActiveCondition | None:
    """The character's active condition of the given type, if any."""
    for condition in character.conditions:
        if condition.type is condition_type:
            return condition
    return None


def effects_for(character: _Conditioned) -> ConditionEffects:
    """Combined effects of all conditions the character has."""
    rows: list[ConditionEffects] = []
    for c in character.conditions:
        rows.append(row_for(c))
    return combine(rows)
