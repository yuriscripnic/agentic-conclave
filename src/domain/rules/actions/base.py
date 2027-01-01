"""Unified action model and per-turn action economy (Implementation Plan §7)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from domain.character.abilities import AbilityType
from domain.common.errors import ActionNotAvailableError, ValidationError
from domain.common.ids import CharacterId
from domain.rules.skills import SkillType
from domain.space.square import Square

class ActionType(StrEnum):
    ATTACK = "attack"
    ABILITY_CHECK = "ability_check"
    SAVING_THROW = "saving_throw"
    DASH = "dash"
    DODGE = "dodge"
    DISENGAGE = "disengage"
    HELP = "help"
    HIDE = "hide"
    READY = "ready"
    SEARCH = "search"
    USE_ITEM = "use_item"
    MOVE = "move"
    STABILIZE = "stabilize"
    GRAPPLE = "grapple"
    SHOVE = "shove"
    ESCAPE = "escape"
    UNEQUIP_ARMOR = "unequip_armor"
    CAST_SPELL = "cast_spell"
    OPPORTUNITY_ATTACK = "opportunity_attack"
    READIED_ATTACK = "readied_attack"
    BREATH_WEAPON = "breath_weapon"


class ActionCategory(StrEnum):
    ACTION = "action"
    BONUS_ACTION = "bonus_action"
    REACTION = "reaction"
    MOVEMENT = "movement"
    FREE = "free"


ACTION_CATEGORY: dict[ActionType, ActionCategory] = {
    ActionType.ATTACK: ActionCategory.ACTION,
    ActionType.ABILITY_CHECK: ActionCategory.ACTION,
    ActionType.SAVING_THROW: ActionCategory.FREE,
    ActionType.DASH: ActionCategory.ACTION,
    ActionType.DODGE: ActionCategory.ACTION,
    ActionType.DISENGAGE: ActionCategory.ACTION,
    ActionType.HELP: ActionCategory.ACTION,
    ActionType.HIDE: ActionCategory.ACTION,
    ActionType.READY: ActionCategory.ACTION,
    ActionType.SEARCH: ActionCategory.ACTION,
    ActionType.USE_ITEM: ActionCategory.ACTION,
    ActionType.MOVE: ActionCategory.MOVEMENT,
    ActionType.STABILIZE: ActionCategory.ACTION,
    ActionType.GRAPPLE: ActionCategory.ACTION,
    ActionType.SHOVE: ActionCategory.ACTION,
    ActionType.ESCAPE: ActionCategory.ACTION,
    ActionType.UNEQUIP_ARMOR: ActionCategory.FREE,
    ActionType.CAST_SPELL: ActionCategory.ACTION,
    ActionType.OPPORTUNITY_ATTACK: ActionCategory.REACTION,
    ActionType.READIED_ATTACK: ActionCategory.REACTION,
    ActionType.BREATH_WEAPON: ActionCategory.ACTION,
}


class ReadyTrigger(StrEnum):
    """Closed vocabulary of readied-action triggers (reaction-economy §4.1)."""

    HOSTILE_ENTERS_REACH = "hostile_enters_reach"
    HOSTILE_LEAVES_REACH = "hostile_leaves_reach"


class ReadyResponse(StrEnum):
    """Closed vocabulary of readied-action responses (reaction-economy §4.1)."""

    WEAPON_ATTACK = "weapon_attack"


READY_TRIGGERS: frozenset[str] = frozenset(
    trigger.value for trigger in ReadyTrigger
)
READY_RESPONSES: frozenset[str] = frozenset(
    response.value for response in ReadyResponse
)


@dataclass(frozen=True)
class AttackProposal:
    actor_id: CharacterId
    target_id: CharacterId
    weapon_id: str | None = None

    @property
    def action_type(self) -> ActionType:
        return ActionType.ATTACK


@dataclass(frozen=True)
class OpportunityAttackProposal(AttackProposal):
    """A reaction attack against a provoking creature (reaction-economy Task 1).

    Carries the same fields as :class:`AttackProposal`; the engine resolves
    it identically, the only difference being the action type and the
    reaction it spends. ``provoking_square`` is the mover's pre-move square:
    an opportunity attack interrupts the move, so range/line of sight/cover
    are checked against that square rather than the mover's post-move one
    (reaction-economy Task 4 ruling).
    """

    provoking_square: Square | None = None

    @property
    def action_type(self) -> ActionType:
        return ActionType.OPPORTUNITY_ATTACK


@dataclass(frozen=True)
class ReadiedAttackProposal(AttackProposal):
    """A readied weapon attack taken as a reaction (reaction-economy §4.3).

    Carries the same fields as :class:`AttackProposal`; resolved through
    ``AttackResolver`` on the reaction path (one attack, spending the
    reaction pool).
    """

    @property
    def action_type(self) -> ActionType:
        return ActionType.READIED_ATTACK


@dataclass(frozen=True)
class MoveProposal:
    """Moving to one destination square (Bridge design §3).

    The proposal carries only intent — the destination square. The engine
    decides occupancy, walls, bounds, and the movement cost (§2.1); a path
    is not part of the vocabulary. SRD deviation: the cost is the
    path-independent straight-line distance to the destination under the
    ruleset's diagonal rule — no line-of-path check (the SRD permits any
    path up to speed).
    """

    actor_id: CharacterId
    square: Square

    @property
    def action_type(self) -> ActionType:
        return ActionType.MOVE


@dataclass(frozen=True)
class SpellCastProposal:
    """Casting a prepared spell (R9 spec §5).

    ``slot_level`` 0 is a cantrip cast; leveled spells require
    ``slot_level >= spell.level``. ``origin``/``direction`` exist for the
    area effects (Task 6) and are unused by single-target dispatch.
    ``target_ids`` names the targets of a multi-target row (``targets_count
    > 1``); ``target_id`` keeps its meaning for single-target rows.
    """

    actor_id: CharacterId
    spell_id: str
    slot_level: int = 0
    target_id: CharacterId | None = None
    origin: Square | None = None
    direction: str | None = None
    target_ids: tuple[CharacterId, ...] = ()
    # Closed per-spell choice value (effect-modifier-layer design §4); empty
    # when the spell row declares no choices.
    choice: str = ""
    # Closed condition choice for restore_condition rows (restoration-life-
    # effects design §4); empty selects the first present ends_conditions entry.
    condition_choice: str = ""
    # Teleport verb destination square (mobility row 36, design §2.2).
    destination: Square | None = None

    @property
    def action_type(self) -> ActionType:
        return ActionType.CAST_SPELL


@dataclass(frozen=True)
class ReactionSpellProposal(SpellCastProposal):
    """A reaction-cast spell triggered by another creature's action (§2.3).

    ``action_type`` stays ``CAST_SPELL`` so slot validation and spell lookup
    are reused; the engine routes it through the reaction casting path.
    ``trigger_kind`` is the closed trigger token (``shield`` /
    ``counterspell`` / ``feather_fall``) and ``source_spell_id`` carries the
    countered spell for counterspell triggers.
    """

    trigger_kind: str = ""
    source_spell_id: str = ""


@dataclass(frozen=True)
class BreathWeaponProposal:
    """A granted Dragon's Breath exhalation (effect-modifier design §4).

    The cone's origin is the breather's square unless ``origin`` is given;
    ``direction`` is the required 15-ft cone direction (the same closed
    n/e/s/w vocabulary as cone spells).
    """

    actor_id: CharacterId
    origin: Square | None = None
    direction: str | None = None

    @property
    def action_type(self) -> ActionType:
        return ActionType.BREATH_WEAPON


@dataclass(frozen=True)
class GenericActionProposal:
    actor_id: CharacterId
    action_type: ActionType
    ability: AbilityType | None = None
    skill: SkillType | None = None
    dc: int | None = None
    target_id: CharacterId | None = None
    item_id: str | None = None
    trigger: str | None = None
    ready_response: str | None = None


@dataclass(frozen=True)
class ValidationResult:
    valid: bool
    reason: str = ""
    error_code: str = ""

    @classmethod
    def ok(cls) -> ValidationResult:
        return cls(valid=True)

    @classmethod
    def reject(cls, reason: str, error_code: str) -> ValidationResult:
        return cls(valid=False, reason=reason, error_code=error_code)


@dataclass
class ActionEconomy:
    movement_budget_ft: int
    movement_used_ft: int = 0
    action_taken: bool = False
    bonus_action_taken: bool = False

    def __post_init__(self) -> None:
        if self.movement_budget_ft < 0:
            raise ValidationError("movement budget must be non-negative")

    def use(self, action_type: ActionType) -> None:
        category = ACTION_CATEGORY[action_type]
        if category is ActionCategory.ACTION:
            if self.action_taken:
                raise ActionNotAvailableError("action already used this turn")
            self.action_taken = True
        elif category is ActionCategory.BONUS_ACTION:
            if self.bonus_action_taken:
                raise ActionNotAvailableError("bonus action already used this turn")
            self.bonus_action_taken = True

    def use_movement(self, feet: int) -> None:
        if feet < 0:
            raise ValidationError("movement must be non-negative")
        if self.movement_used_ft + feet > self.movement_budget_ft:
            raise ActionNotAvailableError("not enough movement left this turn")
        self.movement_used_ft += feet

    def remaining_movement_ft(self) -> int:
        return self.movement_budget_ft - self.movement_used_ft

    def can_take_action(self, action_type: ActionType) -> bool:
        category = ACTION_CATEGORY[action_type]
        if category is ActionCategory.ACTION:
            return not self.action_taken
        if category is ActionCategory.BONUS_ACTION:
            return not self.bonus_action_taken
        return True

    def use_bonus_action(self) -> None:
        """Spend the turn's one bonus action (R9 9c bonus-action casting)."""
        if self.bonus_action_taken:
            raise ActionNotAvailableError("bonus action already used this turn")
        self.bonus_action_taken = True

    def can_take_bonus_action(self) -> bool:
        """True while the turn's one bonus action is still unspent."""
        return not self.bonus_action_taken

    def reset_for_new_turn(self) -> None:
        self.movement_used_ft = 0
        self.action_taken = False
        self.bonus_action_taken = False
