"""The hide resolver (R3 spec §3, R6 revision): a DEX (Stealth) check
against 10 + the best observing enemy's Perception modifier (R6 spec §3).

R6 supersedes R3's hard rejection when an enemy has line of sight: an
observing enemy now raises the DC instead of blocking the attempt, so the
check itself decides whether the hider stays unnoticed."""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.character.character import Character
from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import ActionRejected, HideAttempted, HideResolved
from domain.rules.actions.base import ActionType, GenericActionProposal, ValidationResult
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.conditions import effects_for
from domain.rules.dice import DiceRoller
from domain.rules.effects import (
    check_roll_mode,
    modifiers_for,
    remove_effect_holding,
    roll_effect_dice,
)
from domain.rules.progression import proficiency_bonus
from domain.rules.skills import SKILL_ABILITY, SkillType
from domain.space.geometry import line_of_sight
from domain.world.game import Game

BASE_HIDE_DC = 10


def _perception_modifier(character: Character) -> int:
    """The character's Wisdom (Perception) check modifier."""
    modifier = character.ability_scores.modifier(
        SKILL_ABILITY[SkillType.PERCEPTION]
    )
    if SkillType.PERCEPTION in character.skill_proficiencies:
        modifier += proficiency_bonus(character.level)
    return modifier


class HideResolver:
    action_type = ActionType.HIDE

    def __init__(self, dice: DiceRoller) -> None:
        self._checks = CheckResolver(dice)
        self._dice = dice

    def _reject(
        self,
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

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        actor = game.characters[proposal.actor_id]
        # Hiding is a sight-based act: a blinded character cannot attempt it
        # (R4: the SIGHT auto-fail lands here until R6 tags skills).
        if effects_for(actor).auto_fail_checks_sight:
            return ValidationResult.reject(
                "you cannot see to hide", "action_unavailable"
            )
        board = combat.board
        if board is None:
            return ValidationResult.reject(
                "hiding needs a battle map", "action_unavailable"
            )
        actor_square = combat.positions.get(proposal.actor_id)
        if actor_square is None:
            return ValidationResult.reject(
                "actor is not part of this encounter", "action_unavailable"
            )
        return result

    def _observers(
        self, game: Game, combat: Combat, actor_square
    ) -> list[Character]:
        """Living, positioned enemies with line of sight to the hider."""
        board = combat.board
        assert board is not None  # validate guarantees a board
        observers = []
        for enemy_id in game.living_enemy_ids():
            enemy_square = combat.positions.get(enemy_id)
            if enemy_square is None:
                continue
            if line_of_sight(board, enemy_square, actor_square):
                observers.append(game.characters[enemy_id])
        return observers

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = self.validate(game, combat, proposal)
        if not result.valid:
            return self._reject(proposal, result.reason, result.error_code, collector)
        actor = game.characters[proposal.actor_id]
        actor_square = combat.positions[proposal.actor_id]
        observers = self._observers(game, combat, actor_square)
        dc = BASE_HIDE_DC + max(
            (_perception_modifier(enemy) for enemy in observers), default=0
        )
        # Hide is a DEX (Stealth) check (R6 decision): proficiency applies.
        modifier = actor.ability_scores.modifier(AbilityType.DEXTERITY)
        if SkillType.STEALTH in actor.skill_proficiencies:
            modifier += proficiency_bonus(actor.level)
        collector.record(HideAttempted(character_id=actor.id))
        active_modifiers = modifiers_for(combat, actor.id)
        if active_modifiers.check_bonus_die[0]:
            modifier += roll_effect_dice(
                self._dice, active_modifiers.check_bonus_die
            )
            remove_effect_holding(combat, actor.id, "check_bonus_die")
        mode = check_roll_mode(active_modifiers, AbilityType.DEXTERITY)
        check = self._checks.ability_check(modifier, dc=dc, mode=mode)
        combat.economy.use(self.action_type)
        collector.record(HideResolved(character_id=actor.id, hidden=check.success))
        if check.success:
            combat.hidden.add(actor.id)
        return result
