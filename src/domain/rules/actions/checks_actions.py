"""Resolvers for the check actions: ability_check, saving_throw, search (R3 spec §3)."""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import (
    AbilityCheckRequested,
    AbilityCheckResolved,
    ActionRejected,
    SavingThrowRequested,
    SavingThrowResolved,
    SearchRequested,
    SearchResolved,
)
from domain.rules.actions.base import ActionType, GenericActionProposal, ValidationResult
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.conditions import (
    ConditionType,
    combine_modes,
    effects_for,
    row_for,
)
from domain.rules.conditions_sight import fear_source_in_sight
from domain.rules.dice import DiceRoller, RollMode
from domain.rules.effects import (
    check_roll_mode,
    modifiers_for,
    remove_effect_holding,
    roll_effect_dice,
    save_roll_mode,
)
from domain.rules.progression import proficiency_bonus
from domain.rules.skills import SKILL_ABILITY, SKILL_TAGS, SkillType
from domain.rules.spells import bless_d4_bonus
from domain.world.game import Game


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


class _CheckResolverBase:
    action_type: ActionType

    def __init__(self, dice: DiceRoller) -> None:
        self._checks = CheckResolver(dice)
        # The raw roller, for riders that consume their own die before a
        # check (R9 9b's bless d4).
        self._dice = dice

    def _check_mode(self, game: Game, combat: Combat, actor) -> RollMode:
        """The actor's conditions' effect on their ability checks.

        Frightened's check disadvantage is gated on seeing the fear source,
        like the attack path (R4 spec Review Focus 5); frightened's only
        check effect is DISADVANTAGE.
        """
        mode = RollMode.NORMAL
        for condition in actor.conditions:
            candidate = row_for(condition).your_ability_checks
            if (
                condition.type is ConditionType.FRIGHTENED
                and not fear_source_in_sight(
                    game, combat, actor.id, condition.source_id
                )
            ):
                candidate = RollMode.NORMAL
            mode = combine_modes(mode, candidate)
        return mode

    def _claim_helped(self, combat: Combat, actor) -> RollMode:
        """Help's benefit (R6 spec §3): a character someone helped rolls
        their next ability check with ADVANTAGE, claimed once — the mapping
        entry is removed here, so a second check rolls NORMAL."""
        if actor.id in combat.helped:
            del combat.helped[actor.id]
            return RollMode.ADVANTAGE
        return RollMode.NORMAL


class AbilityCheckResolver(_CheckResolverBase):
    action_type = ActionType.ABILITY_CHECK

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if proposal.skill is not None and not isinstance(
            proposal.skill, SkillType
        ):
            return ValidationResult.reject(
                f"unknown skill: {proposal.skill}", "invalid_action"
            )
        if not isinstance(proposal.ability, AbilityType) and not isinstance(
            proposal.skill, SkillType
        ):
            return ValidationResult.reject("unknown ability", "invalid_action")
        return result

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
        # A skill tag picks the default ability unless one is given
        # explicitly (R6 spec); the skill's proficiency adds its bonus.
        skill = (
            proposal.skill if isinstance(proposal.skill, SkillType) else None
        )
        ability = proposal.ability or (
            SKILL_ABILITY[skill] if skill is not None else None
        )
        assert ability is not None  # validate guarantees ability or skill
        collector.record(
            AbilityCheckRequested(
                character_id=actor.id, ability=ability,
                skill=skill.value if skill is not None else None,
            )
        )
        modifier = actor.ability_scores.modifier(ability)
        if skill is not None and skill in actor.skill_proficiencies:
            modifier += proficiency_bonus(actor.level)
        # R6: a skill's tags gate the blinded/deafened auto-fail. A
        # sight-tagged check by a blinded actor (or hearing-tagged by a
        # deafened one) still rolls, but success is forced False regardless
        # of the total — the same shape as the R4 save auto-fail. A tagless
        # check is unaffected (R4 ruling).
        effects = effects_for(actor)
        tags = SKILL_TAGS.get(skill, frozenset()) if skill is not None else frozenset()
        auto_fail = ("sight" in tags and effects.auto_fail_checks_sight) or (
            "hearing" in tags and effects.auto_fail_checks_hearing
        )
        active_modifiers = modifiers_for(combat, actor.id)
        if active_modifiers.check_bonus_die[0]:
            modifier += roll_effect_dice(
                self._dice, active_modifiers.check_bonus_die
            )
            remove_effect_holding(combat, actor.id, "check_bonus_die")
        mode = combine_modes(
            self._check_mode(game, combat, actor), self._claim_helped(combat, actor)
        )
        mode = combine_modes(
            mode, check_roll_mode(active_modifiers, ability)
        )
        check = self._checks.ability_check(modifier, dc=proposal.dc, mode=mode)
        success: bool | None = None if check.dc is None else check.success
        if auto_fail and success is not None:
            success = False
        combat.economy.use(self.action_type)
        collector.record(
            AbilityCheckResolved(
                character_id=actor.id,
                roll=check.roll,
                modifier=check.modifier,
                total=check.total,
                dc=check.dc,
                success=success,
            )
        )
        return result


class SavingThrowResolver(_CheckResolverBase):
    action_type = ActionType.SAVING_THROW

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if not isinstance(proposal.ability, AbilityType):
            return ValidationResult.reject("unknown ability", "invalid_action")
        if proposal.dc is None:
            return ValidationResult.reject("a save requires a DC", "invalid_action")
        return result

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
        ability = proposal.ability
        dc = proposal.dc
        assert ability is not None and dc is not None  # validate guarantees both
        collector.record(
            SavingThrowRequested(character_id=actor.id, ability=ability, dc=dc)
        )
        active_modifiers = modifiers_for(combat, actor.id)
        mode = save_roll_mode(active_modifiers, ability)
        modifier = actor.ability_scores.modifier(ability)
        modifier += active_modifiers.save_bonus
        modifier -= roll_effect_dice(
            self._dice, active_modifiers.save_penalty_die
        )
        if active_modifiers.save_bonus_die[0]:
            modifier += roll_effect_dice(
                self._dice, active_modifiers.save_bonus_die
            )
            remove_effect_holding(combat, actor.id, "save_bonus_die")
        # Bless (R9 9b): a blessed saver adds a seeded 1d4 to the roll.
        modifier += bless_d4_bonus(game, actor.id, self._dice)
        # Auto-fail saves (e.g. paralyzed dex/str) still roll: the event
        # keeps its int fields, but success is forced False regardless of
        # the total (R4 spec Review Focus 2).
        auto_fail = ability in effects_for(actor).auto_fail_saves
        check = self._checks.saving_throw(modifier, dc=dc, mode=mode)
        success = False if auto_fail else check.success
        combat.economy.use(self.action_type)
        collector.record(
            SavingThrowResolved(
                character_id=actor.id,
                roll=check.roll,
                modifier=check.modifier,
                total=check.total,
                dc=check.dc,
                success=success,
            )
        )
        return result


class SearchResolver(_CheckResolverBase):
    action_type = ActionType.SEARCH

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        return validate_turn(game, combat, proposal)

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return _reject(proposal, result.reason, result.error_code, collector)
        actor = game.characters[proposal.actor_id]
        modifier = actor.ability_scores.modifier(AbilityType.WISDOM)
        collector.record(SearchRequested(character_id=actor.id))
        active_modifiers = modifiers_for(combat, actor.id)
        if active_modifiers.check_bonus_die[0]:
            modifier += roll_effect_dice(
                self._dice, active_modifiers.check_bonus_die
            )
            remove_effect_holding(combat, actor.id, "check_bonus_die")
        mode = combine_modes(
            self._check_mode(game, combat, actor), self._claim_helped(combat, actor)
        )
        mode = combine_modes(
            mode, check_roll_mode(active_modifiers, AbilityType.WISDOM)
        )
        check = self._checks.ability_check(modifier, dc=None, mode=mode)
        combat.economy.use(self.action_type)
        collector.record(
            SearchResolved(
                character_id=actor.id,
                roll=check.roll,
                modifier=check.modifier,
                total=check.total,
            )
        )
        return result
