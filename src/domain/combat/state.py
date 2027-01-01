"""Combat state: initiative, rounds, turns (Implementation Plan §8)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

from domain.character.abilities import AbilityType
from domain.character.character import Character
from domain.common.errors import ActionNotAvailableError, ValidationError
from domain.common.ids import CharacterId
from domain.rules.actions.base import (
    ActionEconomy,
    AttackProposal,
    SpellCastProposal,
)
from domain.rules.conditions import ConditionType
from domain.rules.dice import DiceRoller, RollMode
from domain.rules.effects import EffectModifiers
from domain.space.board import Board
from domain.space.square import Square


class CombatStatus(StrEnum):
    ACTIVE = "active"
    ENDED = "ended"


@dataclass(frozen=True)
class InitiativeEntry:
    character_id: CharacterId
    total: int
    dexterity_modifier: int
    tiebreaker: int


def roll_initiative(
    dice: DiceRoller,
    characters: dict[CharacterId, Character],
    participant_ids: Sequence[CharacterId],
) -> list[InitiativeEntry]:
    entries: list[InitiativeEntry] = []
    for character_id in participant_ids:
        character = characters[character_id]
        dex_modifier = character.ability_scores.modifier(AbilityType.DEXTERITY)
        natural = dice.roll_d20().natural
        if natural is None:  # pragma: no cover - roll_d20 always yields a natural
            raise ValidationError("initiative requires a single d20 roll")
        entries.append(
            InitiativeEntry(
                character_id=character_id,
                total=natural + dex_modifier,
                dexterity_modifier=dex_modifier,
                tiebreaker=natural,
            )
        )
    # Ties on (total, dexterity modifier) keep participant order: the sort is
    # stable, so no random id is needed as a tiebreak (§47 reproducibility).
    entries.sort(key=lambda entry: (-entry.total, -entry.dexterity_modifier))
    return entries


@dataclass
class DeathSaveTracker:
    """Tracks a dying character's death-save successes and failures (R5).

    Three failures mean death; three successes mean stabilization. Ties on
    the same roll cancel out and count as neither.
    """

    successes: int = 0
    failures: int = 0


@dataclass(frozen=True)
class OpportunityAttackTrigger:
    """A combatant leaving an enemy's reach (reaction-economy design §2.1)."""

    mover_id: CharacterId
    enemy_id: CharacterId
    from_square: Square
    to_square: Square


@dataclass(frozen=True)
class ReadiedActionState:
    """A held readied action (reaction-economy design §4.1).

    ``trigger`` is a closed ``ReadyTrigger`` value, or legacy free text
    (kept, and never fires). ``response`` is a closed ``ReadyResponse``
    value, or ``""`` for a legacy free-text trigger.
    """

    trigger: str
    response: str = ""


@dataclass(frozen=True)
class ReadiedActionTrigger:
    """A hostile's move satisfied a readied trigger (reaction-economy §2.1)."""

    actor_id: CharacterId
    trigger: str
    target_id: CharacterId


@dataclass(frozen=True)
class ReactionSpellTrigger:
    """A caster may answer with a reaction-cast spell (reaction-economy §2.1)."""

    actor_id: CharacterId
    spell_id: str
    source_id: CharacterId | None = None
    source_spell_id: str = ""
    falling_ids: tuple[CharacterId, ...] = ()


ReactionTrigger = OpportunityAttackTrigger | ReadiedActionTrigger | ReactionSpellTrigger


@dataclass(frozen=True)
class SuspendedAttackRoll:
    """An attack-roll snapshot held across a reaction window (§2.2).

    ``roll`` is the natural d20 (0 for an auto-crit, which consumes no die);
    ``recorded_bonus`` and ``total`` are the values recorded on
    ``AttackResolved``; ``target_ac`` is the AC at roll time (cover included,
    before reactions).
    """

    roll: int
    recorded_bonus: int
    total: int
    target_ac: int
    critical: bool
    mode: RollMode


@dataclass(frozen=True)
class SuspendedWeaponAttack:
    """A weapon attack paused by a shield window (reaction-economy §2.2)."""

    proposal: AttackProposal
    attack_bonus: int
    roll: SuspendedAttackRoll
    target_square: Square | None
    attacks_remaining: int
    trigger: ReactionSpellTrigger


@dataclass(frozen=True)
class SuspendedSpellCast:
    """A spell cast paused by a counterspell or shield window (§2.2)."""

    proposal: SpellCastProposal
    targets: tuple[CharacterId, ...]
    squares: tuple[Square, ...] | None
    phase: str  # "counterspell" | "shield"
    triggers: tuple[ReactionSpellTrigger, ...] = ()
    attack: SuspendedAttackRoll | None = None
    attack_target: CharacterId | None = None
    target_index: int = 0


@dataclass
class StagedCondition:
    """A repeated-save condition progression (petrified-condition spec §5).

    The target starts under ``initial_condition``; at the end of each of its
    turns it rolls one fresh save against ``save_dc``. ``successes_to_end``
    successes free it (removing the initial condition); ``failures_to_commit``
    failures commit ``condition`` (removing the initial condition first). The
    caster's concentration holds the progression: breaking it frees an
    uncommitted target, while a committed ``condition`` stays.
    """

    spell_id: str
    caster_id: CharacterId
    condition: ConditionType
    initial_condition: ConditionType
    save_ability: AbilityType
    save_dc: int
    failures_to_commit: int
    successes_to_end: int
    failures: int = 0
    successes: int = 0


@dataclass
class ActiveHitPointBonus:
    """One combat-scoped maximum-HP bonus (restoration-life-effects §4).

    Stored keyed by beneficiary id in ``Combat.hp_bonuses``; the engine ticks
    ``rounds_remaining`` at the beneficiary's turn end and reverts the bonus
    (``Character.decrease_hit_point_maximum``) at zero or when combat ends.
    """

    spell_id: str
    caster_id: CharacterId
    bonus: int
    rounds_remaining: int | None


@dataclass
class ActiveEffect:
    """One active spell effect on a combatant (effect-modifier design §2).

    ``kind`` is a closed effect kind (``EFFECT_KINDS``); ``modifiers`` is the
    effect's frozen modifier row. A non-concentration effect ticks
    ``rounds_remaining`` at the end of the target's turn and expires at zero;
    concentration effects carry ``rounds_remaining=None`` and are removed by
    the concentration lifecycle.
    """

    spell_id: str
    caster_id: CharacterId
    target_id: CharacterId
    kind: str
    modifiers: EffectModifiers = field(default_factory=EffectModifiers)
    value: int = 0
    choice: str = ""
    rounds_remaining: int | None = None
    save_ability: AbilityType | None = None
    save_dc: int = 0
    concentration: bool = False
    until_turn_start: bool = False


@dataclass
class Combat:
    entries: list[InitiativeEntry]
    economy: ActionEconomy
    round_number: int = 1
    turn_index: int = 0
    status: CombatStatus = CombatStatus.ACTIVE
    board: Board | None = None
    positions: dict[CharacterId, Square] = field(default_factory=dict)
    # Turn-scoped action effects (R3 spec §4): dodge/disengage/help last until
    # the actor's next turn; clear_turn_effects wipes them at that turn's start.
    dodging: set[CharacterId] = field(default_factory=set)
    disengaging: set[CharacterId] = field(default_factory=set)
    hidden: set[CharacterId] = field(default_factory=set)
    helped: dict[CharacterId, CharacterId] = field(default_factory=dict)
    readied: dict[CharacterId, ReadiedActionState] = field(default_factory=dict)
    # Guiding bolt's illumination (deviation closure C3c): target id ->
    # granting caster id. Turn-scoped like dodge/disengage — the grant
    # expires at the caster's next turn; the next attack roll against the
    # target by an attacker other than the caster consumes it.
    illuminated: dict[CharacterId, CharacterId] = field(default_factory=dict)
    # Dying 0-hp combatants (R5): one tracker per character making death saves.
    # Dead characters leave this map (Task 5); until then, dead ids are derived.
    dying: dict[CharacterId, DeathSaveTracker] = field(default_factory=dict)
    # Per-combatant reaction pool (reaction-economy design §2.1): one reaction
    # per combatant, restored at the start of that combatant's own turn.
    reaction_used: set[CharacterId] = field(default_factory=set)
    pending_reactions: list[ReactionTrigger] = field(default_factory=list)
    # A resolution paused on a shield/counterspell reaction window (§2.2).
    suspended_resolution: (
        SuspendedWeaponAttack | SuspendedSpellCast | None
    ) = None
    # Active effects keyed by target (effect-modifier design §2): multiple
    # effects coexist; the same (target, spell) replaces the old one.
    effects: dict[CharacterId, list[ActiveEffect]] = field(default_factory=dict)
    # Blink's Ethereal state (mobility row 36, design §2.4): vanished id ->
    # the material origin square the creature returns to.
    vanished: dict[CharacterId, Square] = field(default_factory=dict)
    # Jump's once-per-turn use (effect-modifier design §3): the actor id is
    # recorded when a jump move spends its 10 ft; clear_turn_effects wipes
    # it at that actor's next turn start.
    jump_used: set[CharacterId] = field(default_factory=set)
    # Staged-save conditions (petrified-condition spec §5): one tracker per
    # affected character, keyed by target id.
    staged_conditions: dict[CharacterId, StagedCondition] = field(
        default_factory=dict
    )
    # Combat-scoped maximum-HP bonuses (restoration-life-effects §4): at most
    # one per beneficiary (same-spell replace), keyed by beneficiary id.
    hp_bonuses: dict[CharacterId, ActiveHitPointBonus] = field(
        default_factory=dict
    )

    def active_actor(self) -> CharacterId:
        return self.entries[self.turn_index].character_id

    def can_take_reaction(self, character_id: CharacterId) -> bool:
        """True while this combatant's reaction is unspent."""
        return character_id not in self.reaction_used

    def spend_reaction(self, character_id: CharacterId) -> None:
        """Spend one combatant's reaction; a second spend raises."""
        if not self.can_take_reaction(character_id):
            raise ActionNotAvailableError("reaction already spent")
        self.reaction_used.add(character_id)

    def raise_reaction(self, trigger: ReactionTrigger) -> ReactionTrigger:
        """Append a pending reaction trigger and return the stored object."""
        self.pending_reactions.append(trigger)
        return trigger

    def remove_reaction(self, trigger: ReactionTrigger) -> None:
        """Remove a pending trigger by object identity (§2.1)."""
        for index, existing in enumerate(self.pending_reactions):
            if existing is trigger:
                del self.pending_reactions[index]
                return

    def clear_turn_effects(self, actor_id: CharacterId) -> None:
        """Drop every turn-scoped effect created by or for ``actor_id``.

        The one exception is help the actor RECEIVED: the benefit is the
        actor's to claim on their own turn (R6 spec §3 — "their next
        ability check", claimed once), so clearing it at the start of that
        very turn would make it unclaimable whenever the helper acts later
        in the initiative order. It expires when the HELPER's next turn
        starts (R3's anti-leak rule — nothing survives a full round) or
        when it is claimed.
        """
        self.dodging.discard(actor_id)
        self.disengaging.discard(actor_id)
        self.hidden.discard(actor_id)
        for ally in [a for a, helper in self.helped.items() if helper == actor_id]:
            del self.helped[ally]                # actor was the helper
        self.readied.pop(actor_id, None)
        self.jump_used.discard(actor_id)
        for target in [t for t, caster in self.illuminated.items() if caster == actor_id]:
            del self.illuminated[target]         # actor was the granting caster
