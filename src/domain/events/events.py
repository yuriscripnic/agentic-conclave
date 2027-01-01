"""Typed MVP-0 events (Implementation Plan §9)."""

from __future__ import annotations

from dataclasses import dataclass

from domain.character.abilities import AbilityType
from domain.common.ids import CampaignId, CharacterId
from domain.events.base import BaseEvent
from domain.space.square import Square


@dataclass(frozen=True)
class GameCreated(BaseEvent):
    campaign_id: CampaignId
    seed: int


@dataclass(frozen=True)
class GameStarted(BaseEvent):
    pass


@dataclass(frozen=True)
class InitiativeRolled(BaseEvent):
    character_id: CharacterId
    total: int


@dataclass(frozen=True)
class CombatStarted(BaseEvent):
    participant_ids: tuple[CharacterId, ...]
    round_number: int


@dataclass(frozen=True)
class TurnStarted(BaseEvent):
    round_number: int
    actor_id: CharacterId


@dataclass(frozen=True)
class TurnEnded(BaseEvent):
    round_number: int
    actor_id: CharacterId


@dataclass(frozen=True)
class Moved(BaseEvent):
    """A combatant moved to a destination square (Bridge design §3)."""

    character_id: CharacterId
    to_square: Square
    feet: int


@dataclass(frozen=True)
class Teleported(BaseEvent):
    """A teleport spell moved a creature to a destination square (row 36)."""

    character_id: CharacterId
    spell_id: str
    from_square: Square
    to_square: Square


@dataclass(frozen=True)
class BlinkRolled(BaseEvent):
    """A blinking creature rolled its end-of-turn d6 (row 36)."""

    character_id: CharacterId
    roll: int
    vanished: bool


@dataclass(frozen=True)
class BlinkReturned(BaseEvent):
    """A vanished creature returned to the Material Plane (row 36)."""

    character_id: CharacterId
    to_square: Square


@dataclass(frozen=True)
class OpportunityAttackTriggered(BaseEvent):
    """A mover left an enemy's reach, opening an opportunity attack."""

    mover_id: CharacterId
    enemy_id: CharacterId
    from_square: Square
    to_square: Square


@dataclass(frozen=True)
class OpportunityAttackDeclined(BaseEvent):
    """An enemy with an opportunity attack trigger chose not to take it."""

    enemy_id: CharacterId
    mover_id: CharacterId


@dataclass(frozen=True)
class AttackRequested(BaseEvent):
    attacker_id: CharacterId
    target_id: CharacterId
    weapon_id: str


@dataclass(frozen=True)
class AttackResolved(BaseEvent):
    attacker_id: CharacterId
    target_id: CharacterId
    roll: int
    attack_bonus: int
    total: int
    target_ac: int
    hit: bool
    critical: bool


@dataclass(frozen=True)
class DamageApplied(BaseEvent):
    character_id: CharacterId
    amount: int
    hp_before: int
    hp_after: int
    damage_type: str = ""
    # Temporary hp absorbed by the hit; omitted from payloads when no
    # temporary hp was present so every existing payload stays byte-identical.
    temp_hp_before: int = 0
    temp_hp_after: int = 0

    def to_payload(self) -> dict[str, object]:
        payload = super().to_payload()
        if self.temp_hp_before == 0:
            del payload["temp_hp_before"]
            del payload["temp_hp_after"]
        return payload


@dataclass(frozen=True)
class SneakAttackApplied(BaseEvent):
    character_id: CharacterId
    dice: int
    amount: int


@dataclass(frozen=True)
class CharacterDefeated(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class XpAwarded(BaseEvent):
    character_id: CharacterId
    amount: int
    source_id: CharacterId


@dataclass(frozen=True)
class LevelGained(BaseEvent):
    character_id: CharacterId
    level: int
    hp_gained: int


@dataclass(frozen=True)
class ActionRejected(BaseEvent):
    actor_id: CharacterId
    action_type: str
    reason: str


@dataclass(frozen=True)
class CombatEnded(BaseEvent):
    winner_side: str
    round_number: int


@dataclass(frozen=True)
class AbilityCheckRequested(BaseEvent):
    character_id: CharacterId
    ability: AbilityType
    skill: str | None = None


@dataclass(frozen=True)
class AbilityCheckResolved(BaseEvent):
    character_id: CharacterId
    roll: int
    modifier: int
    total: int
    dc: int | None
    success: bool | None


@dataclass(frozen=True)
class SavingThrowRequested(BaseEvent):
    character_id: CharacterId
    ability: AbilityType
    dc: int


@dataclass(frozen=True)
class SavingThrowResolved(BaseEvent):
    character_id: CharacterId
    roll: int
    modifier: int
    total: int
    dc: int
    success: bool


@dataclass(frozen=True)
class DashResolved(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class DodgeResolved(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class DisengageResolved(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class HelpResolved(BaseEvent):
    actor_id: CharacterId
    target_id: CharacterId


@dataclass(frozen=True)
class HideAttempted(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class HideResolved(BaseEvent):
    character_id: CharacterId
    hidden: bool


@dataclass(frozen=True)
class ReadiedAction(BaseEvent):
    actor_id: CharacterId
    trigger: str
    # Closed ReadyResponse value for a structured trigger; "" for legacy
    # free-text triggers (reaction-economy design §4.1).
    response: str = ""


@dataclass(frozen=True)
class ReadiedActionTriggered(BaseEvent):
    """A hostile's move satisfied a combatant's readied trigger."""

    actor_id: CharacterId
    trigger: str
    target_id: CharacterId


@dataclass(frozen=True)
class ReadiedActionDeclined(BaseEvent):
    """A combatant declined to take a readied-action trigger."""

    actor_id: CharacterId
    trigger: str
    target_id: CharacterId


@dataclass(frozen=True)
class ReactionSpellTriggered(BaseEvent):
    """A reaction-cast spell window opened for a caster (reaction-economy §3.7)."""

    actor_id: CharacterId
    spell_id: str
    source_id: CharacterId | None = None


@dataclass(frozen=True)
class ReactionSpellDeclined(BaseEvent):
    """A caster declined to answer a reaction-spell trigger."""

    actor_id: CharacterId
    spell_id: str
    source_id: CharacterId | None = None


@dataclass(frozen=True)
class SpellCountered(BaseEvent):
    """A counterspell made a spell dissipate with no effect (reaction-economy §3.7)."""

    caster_id: CharacterId
    spell_id: str
    counterspeller_id: CharacterId


@dataclass(frozen=True)
class SearchRequested(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class SearchResolved(BaseEvent):
    character_id: CharacterId
    roll: int
    modifier: int
    total: int


@dataclass(frozen=True)
class ItemUsed(BaseEvent):
    actor_id: CharacterId
    item_id: str
    detail: str = ""


@dataclass(frozen=True)
class ItemGained(BaseEvent):
    character_id: CharacterId
    item_id: str
    quantity: int


@dataclass(frozen=True)
class ArmorUnequipped(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class ConditionApplied(BaseEvent):
    character_id: CharacterId
    condition_type: str
    source_id: str | None
    # Exhaustion only: the SRD 5.2 track level (1-6) carried by the
    # application. None for every other condition type.
    exhaustion_level: int | None = None

    def to_payload(self) -> dict[str, object]:
        # Omit the field when unset so every existing (non-exhaustion)
        # payload stays byte-identical.
        payload = super().to_payload()
        if self.exhaustion_level is None:
            del payload["exhaustion_level"]
        return payload


@dataclass(frozen=True)
class ConditionRemoved(BaseEvent):
    character_id: CharacterId
    condition_type: str
    reason: str
    # Exhaustion only; None for every other condition type.
    exhaustion_level: int | None = None

    def to_payload(self) -> dict[str, object]:
        payload = super().to_payload()
        if self.exhaustion_level is None:
            del payload["exhaustion_level"]
        return payload


@dataclass(frozen=True)
class RecoverySaveRequested(BaseEvent):
    character_id: CharacterId
    condition_type: str
    ability: str
    dc: int


@dataclass(frozen=True)
class RecoverySaveResolved(BaseEvent):
    character_id: CharacterId
    condition_type: str
    roll: int
    modifier: int
    total: int
    dc: int
    success: bool


@dataclass(frozen=True)
class DroppedUnconscious(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class DeathSaveFailed(BaseEvent):
    character_id: CharacterId
    automatic: bool


@dataclass(frozen=True)
class DeathSaveResolved(BaseEvent):
    character_id: CharacterId
    roll: int
    success: bool | None


@dataclass(frozen=True)
class Stabilized(BaseEvent):
    character_id: CharacterId


@dataclass(frozen=True)
class StabilizeRequested(BaseEvent):
    actor_id: CharacterId
    target_id: CharacterId


@dataclass(frozen=True)
class StabilizeResolved(BaseEvent):
    actor_id: CharacterId
    target_id: CharacterId
    roll: int
    modifier: int
    total: int
    success: bool


@dataclass(frozen=True)
class HealingApplied(BaseEvent):
    character_id: CharacterId
    amount: int
    hp_before: int
    hp_after: int


@dataclass(frozen=True)
class LongRestCompleted(BaseEvent):
    character_ids: tuple[CharacterId, ...]


@dataclass(frozen=True)
class HitDiceSpent(BaseEvent):
    character_id: CharacterId
    dice: int
    healing: int


@dataclass(frozen=True)
class ShortRestCompleted(BaseEvent):
    character_ids: tuple[CharacterId, ...]


@dataclass(frozen=True)
class GrappleContested(BaseEvent):
    actor_id: CharacterId
    target_id: CharacterId


@dataclass(frozen=True)
class GrappleResolved(BaseEvent):
    actor_id: CharacterId
    target_id: CharacterId
    a_roll: int
    a_total: int
    b_roll: int
    b_total: int
    success: bool


@dataclass(frozen=True)
class ShoveContested(BaseEvent):
    actor_id: CharacterId
    target_id: CharacterId


@dataclass(frozen=True)
class ShoveResolved(BaseEvent):
    actor_id: CharacterId
    target_id: CharacterId
    a_roll: int
    a_total: int
    b_roll: int
    b_total: int
    success: bool


@dataclass(frozen=True)
class EscapeContested(BaseEvent):
    actor_id: CharacterId


@dataclass(frozen=True)
class EscapeResolved(BaseEvent):
    actor_id: CharacterId
    a_roll: int
    a_total: int
    b_roll: int
    b_total: int
    success: bool


@dataclass(frozen=True)
class BreathWeaponUsed(BaseEvent):
    """A dragon's breath effect exhaled a 15-ft cone (effect-modifier §4)."""

    character_id: CharacterId
    origin: Square
    direction: str
    dice: int


@dataclass(frozen=True)
class SpellCast(BaseEvent):
    """A spell was cast (R9 spec §6): the resolver emits this after validation."""

    character_id: CharacterId
    spell_id: str
    slot_level: int
    target_ids: tuple[str, ...]


@dataclass(frozen=True)
class SlotSpent(BaseEvent):
    character_id: CharacterId
    level: int
    remaining: int


@dataclass(frozen=True)
class SpellSaveResolved(BaseEvent):
    """A creature's saving throw against a spell's DC (R9 spec §6)."""

    character_id: CharacterId
    spell_id: str
    ability: str
    total: int
    dc: int
    success: bool


@dataclass(frozen=True)
class ConcentrationStarted(BaseEvent):
    """A caster began concentrating on a spell (R9 spec §6)."""

    character_id: CharacterId
    spell_id: str


@dataclass(frozen=True)
class ConcentrationBroken(BaseEvent):
    """A caster's concentration ended (R9 spec §6).

    ``reason`` is one of ``"damage"`` (a failed Constitution save against
    ``max(10, damage // 2)``), ``"new_spell"`` (a second concentration spell
    cast), or ``"incapacitated"`` (the caster was incapacitated or died).
    """

    character_id: CharacterId
    spell_id: str
    reason: str


@dataclass(frozen=True)
class SpellEffectApplied(BaseEvent):
    """A non-damage spell effect landed (R9 spec §6).

    ``kind`` is the effect marker: ``"condition"`` for a save-applied
    condition, ``"buff"`` for a concentration buff (bless), ``"utility"``
    for the later 9c utility effects.
    """

    character_id: CharacterId
    spell_id: str
    kind: str
