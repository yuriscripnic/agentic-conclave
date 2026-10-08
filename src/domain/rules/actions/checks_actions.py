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
    EFFECTS,
    ConditionType,
    combine_modes,
    effects_for,
)
from domain.rules.conditions_sight import fear_source_in_sight
from domain.rules.dice import DiceRoller, RollMode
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

    def _check_mode(self, game: Game, combat: Combat, actor) -> RollMode:
        """The actor's conditions' effect on their ability checks.

        Frightened's check disadvantage is gated on seeing the fear source,
        like the attack path (R4 spec Review Focus 5); frightened's only
        check effect is DISADVANTAGE.
        """
        mode = RollMode.NORMAL
        for condition in actor.conditions:
            candidate = EFFECTS[condition.type].your_ability_checks
            if (
                condition.type is ConditionType.FRIGHTENED
                and not fear_source_in_sight(
                    game, combat, actor.id, condition.source_id
                )
            ):
                candidate = RollMode.NORMAL
            mode = combine_modes(mode, candidate)
        return mode


class AbilityCheckResolver(_CheckResolverBase):
    action_type = ActionType.ABILITY_CHECK

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if not isinstance(proposal.ability, AbilityType):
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
        ability = proposal.ability
        assert ability is not None  # validate guarantees it
        collector.record(AbilityCheckRequested(character_id=actor.id, ability=ability))
        modifier = actor.ability_scores.modifier(ability)
        # R4 ruling: the flat ability_check carries no sight tag until R6,
        # so a blinded actor still rolls normally here; the SIGHT auto-fail
        # applies only to HIDE. The conditions' your_ability_checks mode
        # (e.g. poisoned's DISADVANTAGE) applies, with frightened gated on
        # seeing its fear source.
        mode = self._check_mode(game, combat, actor)
        check = self._checks.ability_check(modifier, dc=proposal.dc, mode=mode)
        success: bool | None = None if check.dc is None else check.success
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
        modifier = actor.ability_scores.modifier(ability)
        # Auto-fail saves (e.g. paralyzed dex/str) still roll: the event
        # keeps its int fields, but success is forced False regardless of
        # the total (R4 spec Review Focus 2).
        auto_fail = ability in effects_for(actor).auto_fail_saves
        check = self._checks.saving_throw(modifier, dc=dc)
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
        mode = self._check_mode(game, combat, actor)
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
