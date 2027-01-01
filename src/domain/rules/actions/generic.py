"""Resolvers for the state-effect actions: dash, dodge, disengage, help, ready, use_item (R3 spec §3)."""

from __future__ import annotations

from domain.character.inventory import ArmorCategory, ItemCategory
from domain.combat.healing import heal_and_wake
from domain.combat.state import Combat, ReadiedActionState
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    ArmorUnequipped,
    DashResolved,
    DisengageResolved,
    DodgeResolved,
    HelpResolved,
    ItemUsed,
    ReadiedAction,
)
from domain.rules.actions.base import (
    READY_RESPONSES,
    READY_TRIGGERS,
    ActionType,
    GenericActionProposal,
    ReadyResponse,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.conditions import effects_for
from domain.rules.effects import speed_bonus, speed_doubled
from domain.space.geometry import distance_ft
from domain.world.game import Game


class _TurnEffectResolver:
    """Base for actions whose resolve is: validate, use economy, record, mark."""

    action_type: ActionType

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
        result = self.validate(game, combat, proposal)
        if not result.valid:
            collector.record(
                ActionRejected(
                    actor_id=proposal.actor_id,
                    action_type=proposal.action_type.value,
                    reason=result.reason,
                )
            )
            return result
        combat.economy.use(self.action_type)
        self._apply(game, combat, proposal, collector)
        return result

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        raise NotImplementedError


class DashResolver(_TurnEffectResolver):
    action_type = ActionType.DASH

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if combat.economy.remaining_movement_ft() <= 0:
            return ValidationResult.reject(
                "no movement left to dash", "action_unavailable"
            )
        return result

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        actor = game.characters[proposal.actor_id]
        if effects_for(actor).speed_zero:
            dash_speed = 0
        else:
            dash_speed = actor.speed_ft
            if speed_doubled(combat, proposal.actor_id):
                dash_speed *= 2
            dash_speed += speed_bonus(combat, proposal.actor_id)
        combat.economy.movement_budget_ft += dash_speed
        collector.record(DashResolved(character_id=proposal.actor_id))


class DodgeResolver(_TurnEffectResolver):
    action_type = ActionType.DODGE

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        combat.dodging.add(proposal.actor_id)
        collector.record(DodgeResolved(character_id=proposal.actor_id))


class DisengageResolver(_TurnEffectResolver):
    action_type = ActionType.DISENGAGE

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        combat.disengaging.add(proposal.actor_id)
        collector.record(DisengageResolved(character_id=proposal.actor_id))


class HelpResolver(_TurnEffectResolver):
    action_type = ActionType.HELP

    def __init__(self, diagonal_rule: str = "5_10_5") -> None:
        self._diagonal_rule = diagonal_rule

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        if proposal.target_id is None:
            return ValidationResult.reject("help requires a target", "invalid_target")
        target = game.characters.get(proposal.target_id)
        if target is None or target.is_defeated():
            return ValidationResult.reject("invalid target", "invalid_target")
        if game.side_of(target.id) != game.side_of(proposal.actor_id):
            return ValidationResult.reject(
                "cannot help a member of the other side", "invalid_target"
            )
        board = combat.board
        if board is None:
            return result
        actor_square = combat.positions.get(proposal.actor_id)
        target_square = combat.positions.get(proposal.target_id)
        if actor_square is None or target_square is None:
            return ValidationResult.reject(
                "target is not part of this encounter", "invalid_target"
            )
        if (
            distance_ft(
                actor_square, target_square, diagonal_rule=self._diagonal_rule
            )
            > 5
        ):
            return ValidationResult.reject("ally is out of reach", "out_of_range")
        return result

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        combat.helped[proposal.target_id] = proposal.actor_id
        collector.record(
            HelpResolved(actor_id=proposal.actor_id, target_id=proposal.target_id)
        )


class ReadyResolver(_TurnEffectResolver):
    action_type = ActionType.READY

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        trigger = proposal.trigger.strip() if proposal.trigger else ""
        if not trigger:
            return ValidationResult.reject("ready requires a trigger", "invalid_action")
        if trigger in READY_TRIGGERS:
            if (
                proposal.ready_response is not None
                and proposal.ready_response not in READY_RESPONSES
            ):
                return ValidationResult.reject(
                    f"unknown readied response '{proposal.ready_response}'",
                    "invalid_action",
                )
        elif proposal.ready_response:
            return ValidationResult.reject(
                "a free-text trigger takes no readied response", "invalid_action"
            )
        return result

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        trigger = proposal.trigger.strip() if proposal.trigger else ""
        if trigger in READY_TRIGGERS:
            response = (
                proposal.ready_response
                if proposal.ready_response is not None
                else ReadyResponse.WEAPON_ATTACK.value
            )
        else:
            response = ""
        combat.readied[proposal.actor_id] = ReadiedActionState(
            trigger=trigger, response=response
        )
        collector.record(
            ReadiedAction(
                actor_id=proposal.actor_id, trigger=trigger, response=response
            )
        )


class UseItemResolver(_TurnEffectResolver):
    action_type = ActionType.USE_ITEM

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        actor = game.characters[proposal.actor_id]
        if proposal.item_id is None:
            return ValidationResult.reject("use_item requires an item", "invalid_action")
        if actor.equipped_weapon is not None and (
            proposal.item_id == actor.equipped_weapon.weapon_id
        ):
            # The equipped weapon keeps today's behavior (R3): "use" it.
            return result
        item = actor.inventory.get_item(proposal.item_id)
        if item is None or item.category is ItemCategory.MISC:
            return ValidationResult.reject(
                f"item '{proposal.item_id}' is not usable", "invalid_action"
            )
        return result

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        item_id = proposal.item_id
        assert item_id is not None  # validate guarantees it
        actor = game.characters[proposal.actor_id]
        equipped = actor.equipped_weapon
        if equipped is not None and item_id == equipped.weapon_id:
            collector.record(ItemUsed(actor_id=proposal.actor_id, item_id=item_id))
            return
        item = actor.inventory.get_item(item_id)
        assert item is not None  # validate guarantees it
        if item.category is ItemCategory.CONSUMABLE:
            # R5 wake-up semantics are shared with the engine's healing path.
            heal_and_wake(actor, combat, collector, item.healing)
            actor.inventory.remove_item(item_id, 1)
            collector.record(
                ItemUsed(actor_id=proposal.actor_id, item_id=item_id, detail="consumed")
            )
        elif item.category is ItemCategory.WEAPON:
            assert item.weapon is not None  # category coherence guarantees it
            actor.equipped_weapon = item.weapon
            collector.record(
                ItemUsed(actor_id=proposal.actor_id, item_id=item_id, detail="equipped")
            )
        else:  # ARMOR — validate admits only consumable/weapon/armor here
            if item.armor_category is ArmorCategory.SHIELD:
                actor.equipped_shield = item
            else:
                actor.equipped_armor = item
            collector.record(
                ItemUsed(actor_id=proposal.actor_id, item_id=item_id, detail="equipped")
            )


class UnequipArmorResolver(_TurnEffectResolver):
    """FREE action: doff the equipped armor (R7 spec §3).

    Free, so it is usable even when the action (and by ``validate_turn``,
    even when incapacitation) would block ordinary actions.
    """

    action_type = ActionType.UNEQUIP_ARMOR

    def validate(
        self, game: Game, combat: Combat, proposal: GenericActionProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        actor = game.characters[proposal.actor_id]
        if actor.equipped_armor is not None or actor.equipped_shield is not None:
            return result
        return ValidationResult.reject(
            "no armor is equipped", "invalid_action"
        )
        return result

    def _apply(
        self,
        game: Game,
        combat: Combat,
        proposal: GenericActionProposal,
        collector: EventCollector,
    ) -> None:
        actor = game.characters[proposal.actor_id]
        if actor.equipped_armor is not None:
            actor.equipped_armor = None
        else:
            actor.equipped_shield = None
        collector.record(ArmorUnequipped(character_id=proposal.actor_id))
