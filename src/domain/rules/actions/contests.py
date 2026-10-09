"""The contested special actions: grapple, shove, escape (R6 spec §4).

Each resolver mirrors the R3 resolver pattern: ``validate_turn`` first, then
per-action checks, then the contest. The economy is spent after validation
and before the effects, so a failed contest still consumes the action.
"""

from __future__ import annotations

from domain.character.character import Character
from domain.combat.state import Combat
from domain.common.ids import CharacterId
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    ConditionRemoved,
    EscapeContested,
    EscapeResolved,
    GrappleContested,
    GrappleResolved,
    ShoveContested,
    ShoveResolved,
)
from domain.rules.actions.base import (
    ActionType,
    GenericActionProposal,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver, ContestResult
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.dice import DiceRoller
from domain.rules.progression import proficiency_bonus
from domain.rules.skills import SKILL_ABILITY, SkillType
from domain.space.geometry import distance_ft
from domain.world.game import Game

REACH_FT = 5


def _reject(
    proposal: GenericActionProposal,
    reason: str,
    code: str,
    collector: EventCollector,
) -> ValidationResult:
    collector.record(
        ActionRejected(
            actor_id=proposal.actor_id,
            action_type=proposal.action_type.value,
            reason=reason,
        )
    )
    return ValidationResult.reject(reason, code)


def _skill_modifier(character: Character, skill: SkillType) -> int:
    """The character's skill check modifier (ability + proficiency bonus)."""
    modifier = character.ability_scores.modifier(SKILL_ABILITY[skill])
    if skill in character.skill_proficiencies:
        modifier += proficiency_bonus(character.level)
    return modifier


def _best_modifier(character: Character, skills: tuple[SkillType, ...]) -> int:
    return max(_skill_modifier(character, skill) for skill in skills)


def _has(character: Character, condition_type: ConditionType) -> bool:
    return any(c.type is condition_type for c in character.conditions)


def _find(
    character: Character, condition_type: ConditionType
) -> ActiveCondition | None:
    for condition in character.conditions:
        if condition.type is condition_type:
            return condition
    return None


class _TargetedContestResolver:
    """Shared shape of grapple and shove: a contested check on an adjacent
    enemy (R6 spec §4). Subclasses supply their own extra validation and
    their success effect."""

    action_type: ActionType

    def __init__(self, dice: DiceRoller, diagonal_rule: str = "5_10_5") -> None:
        self._checks = CheckResolver(dice)
        self._diagonal_rule = diagonal_rule

    def _validate_target(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        """The shared positional/target checks (board, target, reach)."""
        board = combat.board
        if board is None:
            return ValidationResult.reject(
                f"{self.action_type.value} needs a battle map",
                "action_unavailable",
            )
        target_id = proposal.target_id
        if target_id is None:
            return ValidationResult.reject(
                f"{self.action_type.value} needs a target", "invalid_target"
            )
        target = game.characters.get(target_id)
        if target is None or target.is_dead() or target.is_defeated():
            return ValidationResult.reject(
                "no such living target", "invalid_target"
            )
        if game.side_of(target_id) == game.side_of(proposal.actor_id):
            return ValidationResult.reject(
                "cannot target a member of your own side", "invalid_target"
            )
        actor_square = combat.positions.get(proposal.actor_id)
        target_square = combat.positions.get(target_id)
        if actor_square is None:
            return ValidationResult.reject(
                "actor is not part of this encounter", "action_unavailable"
            )
        if target_square is None:
            return ValidationResult.reject(
                "target is not part of this encounter", "invalid_target"
            )
        if (
            distance_ft(
                actor_square, target_square, diagonal_rule=self._diagonal_rule
            )
            > REACH_FT
        ):
            return ValidationResult.reject(
                "the target is out of reach", "out_of_range"
            )
        return ValidationResult.ok()

    def _contested_event(
        self, actor_id: CharacterId, target_id: CharacterId
    ) -> GrappleContested | ShoveContested:
        """The requested event for this resolver's action type."""
        if self.action_type is ActionType.GRAPPLE:
            return GrappleContested(actor_id=actor_id, target_id=target_id)
        return ShoveContested(actor_id=actor_id, target_id=target_id)

    def _resolved_event(
        self, actor_id: CharacterId, target_id: CharacterId, contest: ContestResult
    ) -> GrappleResolved | ShoveResolved:
        success = contest.winner == "a"
        if self.action_type is ActionType.GRAPPLE:
            return GrappleResolved(
                actor_id=actor_id,
                target_id=target_id,
                a_roll=contest.a_roll,
                a_total=contest.a_total,
                b_roll=contest.b_roll,
                b_total=contest.b_total,
                success=success,
            )
        return ShoveResolved(
            actor_id=actor_id,
            target_id=target_id,
            a_roll=contest.a_roll,
            a_total=contest.a_total,
            b_roll=contest.b_roll,
            b_total=contest.b_total,
            success=success,
        )

    def _resolve_contest(
        self,
        combat: Combat,
        collector: EventCollector,
        actor_id: CharacterId,
        target_id: CharacterId,
        a_mod: int,
        b_mod: int,
    ) -> ContestResult:
        collector.record(self._contested_event(actor_id, target_id))
        contest = self._checks.contest(a_mod, b_mod)
        combat.economy.use(self.action_type)
        collector.record(self._resolved_event(actor_id, target_id, contest))
        return contest


class GrappleResolver(_TargetedContestResolver):
    """Grapple: STR (Athletics) vs the target's best of Athletics/Acrobatics
    (SRD 5.2). Success gives the target `grappled` with the actor as source."""

    action_type = ActionType.GRAPPLE

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        result = self._validate_target(game, combat, proposal)
        if not result.valid:
            return result
        actor = game.characters[proposal.actor_id]
        target_id = proposal.target_id
        assert target_id is not None  # _validate_target rejected a missing one
        target = game.characters[target_id]
        if _has(actor, ConditionType.GRAPPLED):
            return ValidationResult.reject(
                "a grappled character cannot grapple", "invalid_action"
            )
        if _has(target, ConditionType.GRAPPLED):
            return ValidationResult.reject(
                "the target is already grappled", "invalid_action"
            )
        return ValidationResult.ok()

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = self.validate(game, combat, proposal)
        if not result.valid:
            return _reject(proposal, result.reason, result.error_code, collector)
        target_id = proposal.target_id
        assert target_id is not None  # validate() rejected a missing target
        actor = game.characters[proposal.actor_id]
        target = game.characters[target_id]
        a_mod = _skill_modifier(actor, SkillType.ATHLETICS)
        b_mod = _best_modifier(target, (SkillType.ATHLETICS, SkillType.ACROBATICS))
        contest = self._resolve_contest(
            combat, collector, actor.id, target_id, a_mod, b_mod
        )
        if contest.winner == "a":
            target.add_condition(
                ActiveCondition(type=ConditionType.GRAPPLED, source_id=actor.id)
            )
        return result


class ShoveResolver(_TargetedContestResolver):
    """Shove: STR (Athletics) vs the target's best of Athletics/Acrobatics
    (SRD 5.2). Success knocks the target prone."""

    action_type = ActionType.SHOVE

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        result = self._validate_target(game, combat, proposal)
        if not result.valid:
            return result
        target_id = proposal.target_id
        assert target_id is not None  # _validate_target rejected a missing one
        target = game.characters[target_id]
        if _has(target, ConditionType.PRONE):
            return ValidationResult.reject(
                "the target is already prone", "invalid_action"
            )
        return ValidationResult.ok()

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = self.validate(game, combat, proposal)
        if not result.valid:
            return _reject(proposal, result.reason, result.error_code, collector)
        target_id = proposal.target_id
        assert target_id is not None  # validate() rejected a missing target
        actor = game.characters[proposal.actor_id]
        target = game.characters[target_id]
        a_mod = _skill_modifier(actor, SkillType.ATHLETICS)
        b_mod = _best_modifier(target, (SkillType.ATHLETICS, SkillType.ACROBATICS))
        contest = self._resolve_contest(
            combat, collector, actor.id, target_id, a_mod, b_mod
        )
        if contest.winner == "a":
            target.add_condition(ActiveCondition(type=ConditionType.PRONE))
        return result


class EscapeResolver:
    """Escape: the grappled character's best of Athletics/Acrobatics vs the
    grappler's Athletics (SRD 5.2). Success removes the grapple."""

    action_type = ActionType.ESCAPE

    def __init__(self, dice: DiceRoller) -> None:
        self._checks = CheckResolver(dice)

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        actor = game.characters[proposal.actor_id]
        condition = _find(actor, ConditionType.GRAPPLED)
        if condition is None:
            return ValidationResult.reject(
                "you are not grappled", "invalid_action"
            )
        if condition.source_id is None or (
            condition.source_id not in game.characters
        ):
            return ValidationResult.reject(
                "there is no grappler to escape from", "invalid_action"
            )
        return ValidationResult.ok()

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = self.validate(game, combat, proposal)
        if not result.valid:
            return _reject(proposal, result.reason, result.error_code, collector)
        actor = game.characters[proposal.actor_id]
        condition = _find(actor, ConditionType.GRAPPLED)
        assert condition is not None  # validate() rejected a missing grapple
        grappler_id = condition.source_id
        assert grappler_id is not None  # validate() rejected a missing grappler
        grappler = game.characters[grappler_id]
        collector.record(EscapeContested(actor_id=actor.id))
        a_mod = _best_modifier(
            actor, (SkillType.ATHLETICS, SkillType.ACROBATICS)
        )
        b_mod = _skill_modifier(grappler, SkillType.ATHLETICS)
        contest = self._checks.contest(a_mod, b_mod)
        combat.economy.use(self.action_type)
        collector.record(
            EscapeResolved(
                actor_id=actor.id,
                a_roll=contest.a_roll,
                a_total=contest.a_total,
                b_roll=contest.b_roll,
                b_total=contest.b_total,
                success=contest.winner == "a",
            )
        )
        if contest.winner == "a":
            actor.remove_condition(ConditionType.GRAPPLED)
            collector.record(
                ConditionRemoved(
                    character_id=actor.id,
                    condition_type=ConditionType.GRAPPLED.value,
                    reason="removed",
                )
            )
        return result
