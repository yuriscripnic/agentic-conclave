"""BreathWeaponResolver — the Dragon's Breath granted action (design §4).

A creature carrying a ``dragons_breath`` active effect (cast by the caster
who granted it) spends the turn's action to exhale a 15-ft cone: each other
living creature in the template makes a Dexterity saving throw against the
DC stored on the effect at cast time (the granting caster's spell save DC),
taking ``value`` d6 fire damage on a failure or half as much on a success.

Documented simplifications (spec §5): the breath consumes the action (design
pin; the SRD's bonus-action reading is recorded in the coverage register),
the damage type is fixed fire (the SRD row lets the caster choose among five
types), and the save DC is the granting caster's spell DC captured when the
spell was cast.
"""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.combat.damage import apply_damage_and_drop
from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    BreathWeaponUsed,
    SpellSaveResolved,
)
from domain.rules.actions.base import (
    ActionType,
    BreathWeaponProposal,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.dice import DiceRoller
from domain.rules.effects import (
    effects_of_kind,
    modifiers_for,
    remove_effect_holding,
    roll_effect_dice,
    save_roll_mode,
)
from domain.rules.spells import bless_d4_bonus
from domain.space.board import CoverLevel
from domain.space.geometry import cover_between
from domain.space.templates import CONE_DIRECTIONS, template_squares
from domain.world.game import Game

#: Dragon's Breath: a 15-ft cone, ``value`` d6 fire damage, Dex save halves.
BREATH_CONE_FT = 15
BREATH_DIE_SIZE = 6
BREATH_DAMAGE_TYPE = "fire"
BREATH_SAVE_ABILITY = "dex"


class BreathWeaponResolver:
    action_type = ActionType.BREATH_WEAPON

    def __init__(self, dice: DiceRoller, diagonal_rule: str = "5_10_5") -> None:
        self._dice = dice
        self._checks = CheckResolver(dice)
        self._diagonal_rule = diagonal_rule

    def _effect(self, combat: Combat, actor_id):
        """The actor's active dragons_breath effect, if any."""
        effects = effects_of_kind(combat, actor_id, "dragons_breath")
        return effects[0] if effects else None

    def validate(
        self, game: Game, combat: Combat, proposal: BreathWeaponProposal
    ) -> ValidationResult:
        result = validate_turn(game, combat, proposal)
        if not result.valid:
            return result
        effect = self._effect(combat, proposal.actor_id)
        if effect is None:
            return ValidationResult.reject(
                "no dragons_breath effect grants a breath weapon",
                "action_unavailable",
            )
        if effect.value < 1:
            return ValidationResult.reject(
                "the dragons_breath effect carries no damage dice",
                "invalid_action",
            )
        if combat.board is None:
            return ValidationResult.reject(
                "a breath weapon needs a battle map", "invalid_action"
            )
        if proposal.actor_id not in combat.positions:
            return ValidationResult.reject(
                "the breather is not part of this encounter", "invalid_target"
            )
        if proposal.direction not in CONE_DIRECTIONS:
            return ValidationResult.reject(
                "a breath weapon needs a direction in "
                f"{sorted(CONE_DIRECTIONS)}",
                "invalid_action",
            )
        origin = proposal.origin or combat.positions[proposal.actor_id]
        if not combat.board.in_bounds(origin):
            return ValidationResult.reject(
                "the breath's origin is outside the board", "invalid_target"
            )
        return ValidationResult.ok()

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: BreathWeaponProposal,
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
        effect = self._effect(combat, proposal.actor_id)
        assert effect is not None  # validate guarantees the grant
        origin = proposal.origin or combat.positions[proposal.actor_id]
        direction = proposal.direction
        assert direction is not None  # validate guarantees a valid direction
        squares = template_squares(
            combat.board,
            origin,
            f"cone({BREATH_CONE_FT})",
            origin,
            direction,
        )
        combat.economy.use(ActionType.BREATH_WEAPON)
        collector.record(
            BreathWeaponUsed(
                character_id=proposal.actor_id,
                origin=origin,
                direction=direction,
                dice=effect.value,
            )
        )
        for target_id in self._affected(
            game, combat, proposal.actor_id, squares
        ):
            target = game.characters[target_id]
            check = self._saving_throw(
                game, combat, proposal.actor_id, target, effect.save_dc
            )
            collector.record(
                SpellSaveResolved(
                    character_id=target.id,
                    spell_id=effect.spell_id,
                    ability=BREATH_SAVE_ABILITY,
                    total=check.total,
                    dc=effect.save_dc,
                    success=check.success,
                )
            )
            damage = self._dice.roll(effect.value, BREATH_DIE_SIZE).total
            if check.success:
                damage //= 2
            apply_damage_and_drop(
                game,
                combat,
                collector,
                target,
                max(0, damage),
                dice=self._dice,
                damage_type=BREATH_DAMAGE_TYPE,
            )
        return result

    def _affected(self, game: Game, combat: Combat, actor_id, squares) -> list:
        """Living creatures in the cone except the breather, roster order."""
        square_set = set(squares)
        return [
            character_id
            for character_id in (*game.party_ids, *game.enemy_ids)
            if character_id != actor_id
            and character_id in combat.positions
            and combat.positions[character_id] in square_set
            and not game.characters[character_id].is_dead()
        ]

    def _saving_throw(self, game: Game, combat: Combat, actor_id, target, dc: int):
        """One Dexterity save against the breath's stored DC (spell-save rules)."""
        ability = AbilityType.DEXTERITY
        modifier = target.ability_scores.modifier(ability)
        board = combat.board
        if (
            board is not None
            and actor_id in combat.positions
            and target.id in combat.positions
        ):
            cover = cover_between(
                board, combat.positions[actor_id], combat.positions[target.id]
            )
            if cover is CoverLevel.HALF:
                modifier += 2
            elif cover is CoverLevel.THREE_QUARTERS:
                modifier += 5
        modifiers = modifiers_for(combat, target.id)
        mode = save_roll_mode(modifiers, ability)
        modifier += modifiers.save_bonus
        modifier -= roll_effect_dice(self._dice, modifiers.save_penalty_die)
        if modifiers.save_bonus_die[0]:
            modifier += roll_effect_dice(self._dice, modifiers.save_bonus_die)
            remove_effect_holding(combat, target.id, "save_bonus_die")
        modifier += bless_d4_bonus(game, target.id, self._dice)
        return self._checks.saving_throw(modifier=modifier, dc=dc, mode=mode)
