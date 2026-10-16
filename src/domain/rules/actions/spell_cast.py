"""SpellCastResolver — single-target spell effects (R9 9a, spec §5-§6).

Dispatches the 9a damage effects (``spell_attack_damage``, ``save_damage``,
``auto_damage``) after the §5 validation order. ``aoe_save_damage`` is Task 6
and the condition/heal/buff/utility effects are 9b/9c: until then a spell
carrying one of those effects reaching this resolver is a data-programming
defect and raises the domain ``ValidationError`` guard.

The resolver reads spell/class/slot data through the ``Ruleset`` port, which
``CombatEngine`` passes in (``CombatEngine(dice, ruleset=...)``): R3's
resolvers receive no ruleset because weapons ride on the character, but a
spell's shape lives in rules data, so the port is the clean route. Without a
ruleset the engine rejects ``cast_spell`` as ``invalid_action``. Task 7
wires the loaded ruleset through GameService.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from domain.character.abilities import AbilityType
from domain.combat.damage import apply_damage_and_drop
from domain.common.errors import ValidationError
from domain.common.ids import CharacterId
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    AttackResolved,
    SlotSpent,
    SpellCast,
    SpellSaveResolved,
)
from domain.rules.actions.base import (
    ActionType,
    SpellCastProposal,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.conditions import (
    EFFECTS,
    ConditionType,
    combine_modes,
)
from domain.rules.conditions_sight import fear_source_in_sight
from domain.rules.defense import effective_ac
from domain.rules.dice import DiceRoller, RollMode
from domain.rules.errors import UnknownRuleEntry
from domain.rules.progression import proficiency_bonus
from domain.rules.spells import (
    SpellData,
    slot_totals,
    spell_attack_bonus,
    spell_damage_dice,
    spell_save_dc,
)
from domain.space.board import CoverLevel
from domain.space.geometry import cover_between, distance_ft, line_of_sight
from domain.world.game import Game

if TYPE_CHECKING:
    from domain.combat.state import Combat
    from domain.rules.ruleset import Ruleset

#: SRD short forms (R9 spec §2 vocabulary) to the domain's AbilityType values.
_SAVE_ABILITY: dict[str, AbilityType] = {
    "str": AbilityType.STRENGTH,
    "dex": AbilityType.DEXTERITY,
    "con": AbilityType.CONSTITUTION,
    "int": AbilityType.INTELLIGENCE,
    "wis": AbilityType.WISDOM,
    "cha": AbilityType.CHARISMA,
}

#: The 9a effects this resolver dispatches; all need a named target.
_TARGETED_EFFECTS: frozenset[str] = frozenset(
    {"spell_attack_damage", "save_damage", "auto_damage"}
)


class SpellCastResolver:
    action_type = ActionType.CAST_SPELL

    def __init__(
        self,
        dice: DiceRoller,
        ruleset: Ruleset | None = None,
        diagonal_rule: str = "5_10_5",
    ) -> None:
        self._dice = dice
        self._ruleset = ruleset
        self._diagonal_rule = diagonal_rule
        self._checks = CheckResolver(dice)

    # -- validation (spec §5 order) ------------------------------------------------

    def validate(
        self, game: Game, combat: Combat, proposal: SpellCastProposal
    ) -> ValidationResult:
        early = validate_turn(game, combat, proposal)
        if not early.valid:
            return early
        spell = self._spell(proposal)
        if isinstance(spell, ValidationResult):
            return spell
        actor = game.characters[proposal.actor_id]
        caster = self._caster_check(actor)
        if caster is not None:
            return caster
        if not actor.knows_spell(proposal.spell_id):
            return ValidationResult.reject(
                "the spell is not prepared", "invalid_action"
            )
        slots = self._slot_check(actor, spell, proposal)
        if slots is not None:
            return slots
        economy = self._casting_time_check(spell)
        if economy is not None:
            return economy
        geometry = self._geometry_check(game, combat, spell, proposal)
        if geometry is not None:
            return geometry
        return ValidationResult.ok()

    def _spell(self, proposal: SpellCastProposal) -> SpellData | ValidationResult:
        """Spell identity: known, active rows only (deferred are uncastable)."""
        if self._ruleset is None:
            return ValidationResult.reject(
                "no ruleset is loaded for spellcasting", "invalid_action"
            )
        try:
            spell = self._ruleset.spell(proposal.spell_id)
        except (UnknownRuleEntry, KeyError):
            return ValidationResult.reject("unknown spell", "invalid_action")
        if spell.is_deferred:
            return ValidationResult.reject(
                "the spell is deferred and uncastable", "invalid_action"
            )
        return spell

    def _caster_check(self, actor) -> ValidationResult | None:
        """The actor must be a full caster with a spellcasting ability."""
        if actor.character_class is None:
            return ValidationResult.reject("the actor is not a caster", "invalid_action")
        class_data = self._ruleset.character_class(actor.character_class.value)
        if class_data.caster_type != "full" or not class_data.spellcasting_ability:
            return ValidationResult.reject("the actor is not a caster", "invalid_action")
        return None

    def _slot_check(
        self, actor, spell: SpellData, proposal: SpellCastProposal
    ) -> ValidationResult | None:
        """Slot capacity (spec §5 order); cantrips take no slot."""
        if spell.level == 0:
            if proposal.slot_level != 0:
                return ValidationResult.reject(
                    "a cantrip takes no spell slot", "invalid_action"
                )
            return None
        if proposal.slot_level < spell.level:
            return ValidationResult.reject(
                "the slot level is below the spell's level", "invalid_action"
            )
        class_data = self._ruleset.character_class(actor.character_class.value)
        totals = slot_totals(class_data.caster_type, actor.level, self._ruleset)
        total = totals[proposal.slot_level - 1]
        if actor.available_slots(proposal.slot_level, total) <= 0:
            return ValidationResult.reject(
                "no spell slot of that level is available", "invalid_action"
            )
        return None

    def _casting_time_check(self, spell: SpellData) -> ValidationResult | None:
        """Only action-cast spells are castable this task (9c adds bonus actions)."""
        if spell.casting_time != "action":
            return ValidationResult.reject(
                f"casting_time {spell.casting_time!r} is not castable as an action",
                "invalid_action",
            )
        return None

    def _geometry_check(
        self,
        game: Game,
        combat: Combat,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> ValidationResult | None:
        """Range and line of sight to the target's square (spec §8 codes).

        Target identity is checked before the board exists (attack.py's
        order): a nonexistent, dead, own-side, or hidden target is invalid
        with or without a grid.
        """
        if spell.range_ft == 0:
            return None  # self-cast: no target square to reach
        if proposal.target_id is None:
            return ValidationResult.reject("the spell needs a target", "invalid_target")
        target = game.characters.get(proposal.target_id)
        dying = target is not None and target.id in combat.dying
        stable = target is not None and target.has_condition(ConditionType.UNCONSCIOUS)
        if (
            target is None
            or target.id == proposal.actor_id
            or target.is_dead()
            # A dropped (dying) or stabilized combatant can still be targeted
            # (R5): apply_damage_and_drop handles both, exactly as attacks do.
            or (target.is_defeated() and not dying and not stable)
        ):
            return ValidationResult.reject("invalid target", "invalid_target")
        if game.side_of(target.id) == game.side_of(proposal.actor_id):
            return ValidationResult.reject(
                "cannot target a member of your own side", "invalid_target"
            )
        if proposal.target_id in combat.hidden:
            return ValidationResult.reject("target is hidden", "invalid_target")
        board = combat.board
        if board is None:
            return None
        if target.id not in combat.positions:
            return ValidationResult.reject(
                "target is not part of this encounter", "invalid_target"
            )
        actor_square = combat.positions[proposal.actor_id]
        target_square = combat.positions[target.id]
        if (
            distance_ft(actor_square, target_square, diagonal_rule=self._diagonal_rule)
            > spell.range_ft
        ):
            return ValidationResult.reject("target is out of range", "invalid_target")
        if not line_of_sight(board, actor_square, target_square):
            return ValidationResult.reject(
                "no line of sight to target", "invalid_target"
            )
        if (
            spell.effect == "spell_attack_damage"
            and cover_between(board, actor_square, target_square)
            is CoverLevel.TOTAL
        ):
            return ValidationResult.reject("target has total cover", "invalid_target")
        return None

    # -- resolution -----------------------------------------------------------------

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: SpellCastProposal,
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

        spell = self._ruleset.spell(proposal.spell_id)
        actor = game.characters[proposal.actor_id]
        targets = self._targets(game, spell, proposal)
        collector.record(
            SpellCast(
                character_id=actor.id,
                spell_id=spell.spell_id,
                slot_level=proposal.slot_level,
                target_ids=tuple(str(target_id) for target_id in targets),
            )
        )
        combat.economy.use(ActionType.CAST_SPELL)
        remaining = self._spend_slot(actor, spell, proposal)
        if remaining is not None:
            collector.record(
                SlotSpent(
                    character_id=actor.id,
                    level=proposal.slot_level,
                    remaining=remaining,
                )
            )

        target = game.characters[targets[0]] if targets else None
        if target is None and spell.effect in _TARGETED_EFFECTS:
            # Damage effects always name a target in validated data; a
            # range-0 row that slips through would otherwise crash below.
            raise ValidationError(
                f"spell {spell.spell_id!r} effect {spell.effect!r} needs a target"
            )
        if spell.effect == "spell_attack_damage":
            self._spell_attack_damage(game, combat, collector, actor, target, spell, proposal)
        elif spell.effect == "save_damage":
            self._save_damage(game, combat, collector, actor, target, spell, proposal)
        elif spell.effect == "auto_damage":
            self._auto_damage(game, combat, collector, target, spell, proposal)
        else:
            # aoe_save_damage is Task 6; heal/buff/utility are 9b/9c. The
            # closed vocabulary makes any other value unrepresentable in
            # validated data, so this is a data-programming defect guard.
            raise ValidationError(f"spell effect {spell.effect!r} has no resolver")
        return result

    def _spend_slot(self, actor, spell: SpellData, proposal: SpellCastProposal) -> int | None:
        """Spend the slot after validation; returns the remaining count."""
        if spell.level == 0:
            return None
        class_data = self._ruleset.character_class(actor.character_class.value)
        totals = slot_totals(class_data.caster_type, actor.level, self._ruleset)
        total = totals[proposal.slot_level - 1]
        actor.use_slot(proposal.slot_level, total)
        return actor.available_slots(proposal.slot_level, total)

    def _targets(
        self, game: Game, spell: SpellData, proposal: SpellCastProposal
    ) -> tuple[CharacterId, ...]:
        """The cast's target ids (R9 9a: at most one)."""
        if spell.range_ft == 0 or proposal.target_id is None:
            return ()
        return (proposal.target_id,)

    def _caster_ability(self, actor) -> AbilityType:
        class_data = self._ruleset.character_class(actor.character_class.value)
        return AbilityType(class_data.spellcasting_ability)

    def _dc(self, actor) -> int:
        ability = self._caster_ability(actor)
        return spell_save_dc(
            actor.ability_scores.modifier(ability),
            proficiency_bonus(actor.level),
        )

    def _attack_bonus(self, actor) -> int:
        ability = self._caster_ability(actor)
        return spell_attack_bonus(
            actor.ability_scores.modifier(ability),
            proficiency_bonus(actor.level),
        )

    def _attack_mode(self, game: Game, combat: Combat, proposal: SpellCastProposal) -> RollMode:
        """Dodge selection, then attacker, then target conditions (mirror of attack.py)."""
        mode = (
            RollMode.DISADVANTAGE
            if proposal.target_id in combat.dodging
            else RollMode.NORMAL
        )
        actor = game.characters[proposal.actor_id]
        target = game.characters[proposal.target_id]
        adjacent = False
        board = combat.board
        if (
            board is not None
            and actor.id in combat.positions
            and target.id in combat.positions
        ):
            adjacent = (
                distance_ft(
                    combat.positions[actor.id],
                    combat.positions[target.id],
                    diagonal_rule=self._diagonal_rule,
                )
                <= 5
            )
        for condition in actor.conditions:
            row = EFFECTS[condition.type]
            candidate = row.your_attack_rolls
            if (
                condition.type is ConditionType.FRIGHTENED
                and not fear_source_in_sight(
                    game, combat, actor.id, condition.source_id
                )
            ):
                candidate = RollMode.NORMAL
            mode = combine_modes(mode, candidate)
        for condition in target.conditions:
            row = EFFECTS[condition.type]
            if adjacent and row.attacks_within_5ft_advantage:
                mode = combine_modes(mode, RollMode.ADVANTAGE)
            else:
                mode = combine_modes(mode, row.attacks_against_you)
        return mode

    def _spell_attack_damage(
        self, game, combat, collector, actor, target, spell: SpellData, proposal
    ) -> None:
        """Attack roll vs AC with the spell attack bonus; crit doubles dice."""
        target_ac = effective_ac(target)
        if combat.board is not None:
            # Cover bumps add to the effective AC (attack.py's rule).
            cover = cover_between(
                combat.board,
                combat.positions[actor.id],
                combat.positions[target.id],
            )
            if cover is CoverLevel.HALF:
                target_ac += 2
            elif cover is CoverLevel.THREE_QUARTERS:
                target_ac += 5
        roll = self._checks.attack_roll(
            self._attack_bonus(actor),
            target_ac,
            mode=self._attack_mode(game, combat, proposal),
        )
        collector.record(
            AttackResolved(
                attacker_id=actor.id,
                target_id=target.id,
                roll=roll.roll,
                attack_bonus=roll.attack_bonus,
                total=roll.total,
                target_ac=roll.target_ac,
                hit=roll.hit,
                critical=roll.is_critical,
            )
        )
        if not roll.hit:
            return
        count, size = self._damage_dice(spell, proposal.slot_level)
        count = count * 2 if roll.is_critical else count
        damage = max(
            0, self._dice.roll(count, size).total + spell.damage_bonus
        )
        apply_damage_and_drop(
            game, combat, collector, target, damage, is_critical=roll.is_critical
        )

    def _damage_dice(self, spell: SpellData, slot_level: int) -> tuple[int, int]:
        """Dice for this cast; cantrips bypass slot math (slot 0 is legal)."""
        if spell.scaling == "cantrip":
            return (spell.damage_die_count, spell.damage_die_size)
        return spell_damage_dice(spell, slot_level)

    def _save_damage(
        self, game, combat, collector, actor, target, spell: SpellData, proposal
    ) -> None:
        """Save vs the spell DC; failure is full damage, success per save_success."""
        ability = _SAVE_ABILITY[spell.save_ability]
        check = self._checks.saving_throw(
            modifier=target.ability_scores.modifier(ability),
            dc=self._dc(actor),
        )
        collector.record(
            SpellSaveResolved(
                character_id=target.id,
                spell_id=spell.spell_id,
                ability=spell.save_ability,
                total=check.total,
                dc=check.dc,
                success=check.success,
            )
        )
        if check.success and spell.save_success == "none":
            return
        count, size = self._damage_dice(spell, proposal.slot_level)
        damage = self._dice.roll(count, size).total + spell.damage_bonus
        if check.success:
            damage = damage // 2
        apply_damage_and_drop(game, combat, collector, target, max(0, damage))

    def _auto_damage(
        self, game, combat, collector, target, spell: SpellData, proposal
    ) -> None:
        """No roll: the effect's dice hit the target deterministically."""
        count, size = self._damage_dice(spell, proposal.slot_level)
        damage = max(
            0, self._dice.roll(count, size).total + spell.damage_bonus
        )
        apply_damage_and_drop(game, combat, collector, target, damage)
