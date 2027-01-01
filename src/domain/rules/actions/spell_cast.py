"""SpellCastResolver — single-target spell effects (R9 9a/9b, spec §5-§6).

Dispatches the 9a damage effects (``spell_attack_damage``, ``save_damage``,
``auto_damage``), the area effect ``aoe_save_damage``, and — since 9b — the
control effect ``save_condition``: a failed save applies the spell's
condition through the shared R4 application rule (``domain.combat.conditions``
), carrying the spell's save ability and DC so the engine's end-of-turn
recovery machinery rolls the repeat saves, plus the duration cap from
``duration_rounds``. A successful save applies nothing. The 9b ``buff``
effect is also dispatched: the cast names a living ally of the caster on
the proposal (SRD bless names up to three; the MVP carries one), records
``SpellEffectApplied(kind="buff")`` on that ally and starts concentration
naming them — the mechanical rider (a seeded 1d4 on the ally's attack
rolls and saving throws while concentration holds) is applied per roll by
``domain.rules.spells.bless_d4_bonus``, consulted from attack.py and the
saving_throw call sites. The 9c effects are also dispatched: ``heal``
restores hit points through the shared R5 ``heal_and_wake`` rule (dice +
the spellcasting modifier, upcasting adds one die per slot level above the
spell's base), and ``utility`` records ``SpellEffectApplied(kind="utility")``
only. A ``casting_time`` of ``bonus_action`` spends the turn's bonus-action
pool (``ActionEconomy.use_bonus_action``) instead of the main action.

Every ``concentration = true`` cast ends a held concentration first
(``ConcentrationBroken(reason="new_spell")``) and then starts the new one
(``ConcentrationStarted``) — the SRD auto-end rule around
``Character.start_concentration``.

The resolver reads spell/class/slot data through the ``Ruleset`` port, which
``CombatEngine`` passes in (``CombatEngine(dice, ruleset=...)``): R3's
resolvers receive no ruleset because weapons ride on the character, but a
spell's shape lives in rules data, so the port is the clean route. Without a
ruleset the engine rejects ``cast_spell`` as ``invalid_action``. Task 7
wires the loaded ruleset through GameService.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from domain.character.abilities import AbilityType
from domain.combat.concentration import (
    break_concentration,
    end_invisibility_on_action,
)
from domain.combat.conditions import apply_condition
from domain.combat.damage import apply_damage_and_drop
from domain.combat.healing import heal_and_wake, wake_on_stand_up
from domain.combat.state import (
    ActiveEffect,
    ActiveHitPointBonus,
    ReactionSpellTrigger,
    StagedCondition,
    SuspendedAttackRoll,
    SuspendedSpellCast,
)
from domain.common.errors import ValidationError
from domain.common.ids import CharacterId
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    AttackRequested,
    AttackResolved,
    ConcentrationStarted,
    ConditionApplied,
    ConditionRemoved,
    HealingApplied,
    Moved,
    ReactionSpellTriggered,
    SlotSpent,
    SpellCast,
    SpellCountered,
    SpellEffectApplied,
    SpellSaveResolved,
    Stabilized,
    Teleported,
)
from domain.rules.actions.attack import (
    consume_mirror_image_hit,
    retaliate_fire_shield,
    sanctuary_blocks_attack,
)
from domain.rules.actions.base import (
    ActionCategory,
    ActionType,
    ReactionSpellProposal,
    SpellCastProposal,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.actions.reaction_spells import (
    counterspell_available,
    reaction_spell_available,
)
from domain.rules.checks import CheckResolver
from domain.rules.conditions import (
    ActiveCondition,
    ConditionType,
    combine_modes,
    find,
    row_for,
)
from domain.rules.conditions_sight import fear_source_in_sight
from domain.rules.defense import effective_ac
from domain.rules.dice import DiceRoller, RollMode
from domain.rules.effects import (
    AURA_KINDS,
    INVISIBILITY_KINDS,
    add_effect,
    attack_roll_mode,
    effect_modifiers_for,
    modifiers_for,
    protected_from_creature_type,
    remove_effect_holding,
    roll_effect_dice,
    save_roll_mode,
    target_attack_roll_mode,
)
from domain.rules.errors import UnknownRuleEntry
from domain.rules.mobility import (
    TELEKINESIS_MOVE_FT,
    carried_landing_square,
    teleport_destination_error,
)
from domain.rules.progression import proficiency_bonus
from domain.rules.spells import (
    MAX_SPELL_LEVEL,
    MIN_SLOT_LEVEL,
    SpellData,
    bless_d4_bonus,
    magic_weapon_bonus,
    slot_totals,
    spell_attack_bonus,
    spell_damage_dice,
    spell_save_dc,
)
from domain.space.board import CoverLevel
from domain.space.geometry import cover_between, distance_ft, line_of_sight
from domain.space.square import Square
from domain.space.templates import CONE_DIRECTIONS, template_squares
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

#: Deviation-closures C3d: spells whose failed saves push the creature
#: directly away from the spell's origin, in feet (SRD 5.2 thunderwave).
_PUSH_FEET: dict[str, int] = {"thunderwave": 10}


def _square_occupant(combat: Combat, square: Square) -> CharacterId | None:
    """The character standing on ``square``, if any."""
    for character_id, own in combat.positions.items():
        if own == square:
            return character_id
    return None

#: The effects this resolver dispatches that name a target on the proposal.
#: The 9b ``save_condition`` effect joined the 9a damage effects; 9c's
#: ``heal`` joins them — its target is an ally, checked by
#: ``_heal_target_check`` instead of the enemy-facing identity rule. The
#: 9b ``buff`` effect is targeted too (the blessed ally), which also keeps
#: a range-0 buff row from slipping past the self-cast early return.
_TARGETED_EFFECTS: frozenset[str] = frozenset(
    {
        "spell_attack_damage",
        "save_damage",
        "auto_damage",
        "save_condition",
        "heal",
        "buff",
        "save_buff",
        "telekinesis",
        "staged_condition",
        "weapon_attack",
        "restore_condition",
        "remove_curse",
        "stabilize",
        "revive",
        "hp_bonus",
    }
)

#: Casting times the engine can spend today (9c added the bonus action;
#: reaction-economy added the reaction cast). ``ritual_note`` is data-only.
_CASTABLE_CASTING_TIMES: frozenset[str] = frozenset(
    {"action", "bonus_action", "reaction"}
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
        self,
        game: Game,
        combat: Combat,
        proposal: SpellCastProposal,
        reaction: bool = False,
    ) -> ValidationResult:
        # The spell is loaded first so validate_turn can check the right
        # economy pool: a bonus-action cast spends the bonus-action pool
        # (R9 9c), the main action stays available for the turn.
        spell = self._spell(proposal)
        if isinstance(spell, ValidationResult):
            return spell
        is_reaction = reaction or isinstance(proposal, ReactionSpellProposal)
        if spell.casting_time == "reaction" and not is_reaction:
            return ValidationResult.reject(
                "a reaction spell needs a reaction proposal", "invalid_action"
            )
        if is_reaction and spell.casting_time != "reaction":
            return ValidationResult.reject(
                "only a reaction-time spell can be cast as a reaction",
                "invalid_action",
            )
        category = (
            ActionCategory.BONUS_ACTION
            if spell.casting_time == "bonus_action"
            else None
        )
        early = validate_turn(
            game,
            combat,
            proposal,
            category=category,
            reaction=is_reaction,
            allow_self_target=is_reaction,
        )
        if not early.valid:
            return early
        actor = game.characters[proposal.actor_id]
        if proposal.actor_id in combat.vanished and (
            spell.effect in _TARGETED_EFFECTS or bool(spell.aoe)
        ):
            # An ethereal caster can take only non-targeting actions (row 36).
            return ValidationResult.reject(
                "you are on the Ethereal Plane", "invalid_action"
            )
        caster = self._caster_check(actor)
        if caster is not None:
            return caster
        if not actor.knows_spell(proposal.spell_id):
            return ValidationResult.reject(
                "the spell is not prepared", "invalid_action"
            )
        choice = self._choice_check(spell, proposal)
        if choice is not None:
            return choice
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

    def _choice_check(
        self, spell: SpellData, proposal: SpellCastProposal
    ) -> ValidationResult | None:
        """Closed per-spell choice validation (design §4), before slot spend."""
        if spell.choices:
            if not proposal.choice:
                return ValidationResult.reject(
                    f"spell {spell.spell_id!r} requires a choice in "
                    f"{list(spell.choices)}",
                    "invalid_action",
                )
            if proposal.choice not in spell.choices:
                return ValidationResult.reject(
                    f"choice {proposal.choice!r} is not valid for spell "
                    f"{spell.spell_id!r}",
                    "invalid_action",
                )
            return None
        if proposal.choice:
            return ValidationResult.reject(
                f"spell {spell.spell_id!r} takes no choice", "invalid_action"
            )
        if proposal.condition_choice and spell.effect != "restore_condition":
            return ValidationResult.reject(
                f"spell {spell.spell_id!r} takes no condition choice",
                "invalid_action",
            )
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
        if not MIN_SLOT_LEVEL <= proposal.slot_level <= MAX_SPELL_LEVEL:
            # Bounds before indexing: slot_totals is a 9-tuple, so an
            # unbounded level would raise IndexError and slot_level 0
            # would read totals[-1] (a phantom 9th-level slot).
            return ValidationResult.reject(
                f"slot level {proposal.slot_level} is outside "
                f"{MIN_SLOT_LEVEL}-{MAX_SPELL_LEVEL}",
                "invalid_action",
            )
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
        """Action and bonus-action casts are spendable (9c); the rest wait."""
        if spell.casting_time not in _CASTABLE_CASTING_TIMES:
            return ValidationResult.reject(
                f"casting_time {spell.casting_time!r} is not castable",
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
        with or without a grid. Multi-target rows validate the count and
        then every named target independently before the slot is spent.
        """
        if spell.effect == "weapon_attack":
            # True Strike's range is the equipped weapon's reach, not the
            # spell row's range (SRD 5.2: Range Self).
            return self._weapon_attack_geometry_check(game, combat, proposal)
        if spell.effect == "teleport":
            return self._teleport_geometry_check(game, combat, spell, proposal)
        if spell.aoe:
            return self._aoe_geometry_check(game, combat, spell, proposal)
        if spell.max_targets != 0:
            return self._variable_target_geometry_check(game, combat, spell, proposal)
        if spell.targets_count > 1:
            return self._multi_target_geometry_check(game, combat, spell, proposal)
        return self._single_target_geometry_check(game, combat, spell, proposal)

    def _teleport_geometry_check(
        self,
        game: Game,
        combat: Combat,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> ValidationResult | None:
        """Teleport destination validation before the slot is spent (§2.2)."""
        if combat.board is None:
            return ValidationResult.reject(
                "a teleport needs a battle map", "invalid_action"
            )
        if proposal.actor_id not in combat.positions:
            return ValidationResult.reject(
                "the caster is not part of this encounter", "invalid_target"
            )
        if proposal.destination is None:
            return ValidationResult.reject(
                "teleport needs a destination", "invalid_action"
            )
        destination_error = teleport_destination_error(
            combat,
            proposal.actor_id,
            proposal.destination,
            max_range_ft=spell.teleport_range_ft,
            requires_sight=spell.teleport_requires_sight,
            diagonal_rule=self._diagonal_rule,
        )
        if destination_error is not None:
            return ValidationResult.reject(*destination_error)
        if not spell.teleport_carries_ally:
            if proposal.target_id is not None:
                return ValidationResult.reject(
                    "this teleport cannot carry another creature",
                    "invalid_action",
                )
            return None
        if proposal.target_id is None:
            return None
        target = game.characters.get(proposal.target_id)
        if target is None or target.id == proposal.actor_id:
            return ValidationResult.reject("invalid target", "invalid_target")
        if target.is_dead() or target.is_defeated():
            return ValidationResult.reject("invalid target", "invalid_target")
        if game.side_of(target.id) != game.side_of(proposal.actor_id):
            return ValidationResult.reject(
                "cannot carry a member of the other side", "invalid_target"
            )
        if proposal.target_id not in combat.positions:
            return ValidationResult.reject(
                "the carried creature is not part of this encounter",
                "invalid_target",
            )
        actor_square = combat.positions[proposal.actor_id]
        ally_square = combat.positions[target.id]
        if (
            distance_ft(
                actor_square, ally_square, diagonal_rule=self._diagonal_rule
            )
            > 5
        ):
            return ValidationResult.reject(
                "the carried creature is out of reach", "invalid_target"
            )
        if (
            carried_landing_square(
                combat,
                proposal.destination,
                moving=frozenset({proposal.actor_id, target.id}),
                diagonal_rule=self._diagonal_rule,
            )
            is None
        ):
            return ValidationResult.reject(
                "no room for the carried creature", "invalid_target"
            )
        return None

    def _weapon_attack_geometry_check(
        self,
        game: Game,
        combat: Combat,
        proposal: SpellCastProposal,
    ) -> ValidationResult | None:
        """A weapon attack needs an equipped weapon and its range/reach/LOS."""
        actor = game.characters[proposal.actor_id]
        if actor.equipped_weapon is None:
            return ValidationResult.reject("no weapon is equipped", "invalid_action")
        if proposal.target_id is None:
            return ValidationResult.reject("the spell needs a target", "invalid_target")
        identity = self._identity_check(game, combat, proposal)
        if identity is not None:
            return identity
        board = combat.board
        if board is None:
            return None
        target = game.characters[proposal.target_id]
        if target.id not in combat.positions:
            return ValidationResult.reject(
                "target is not part of this encounter", "invalid_target"
            )
        actor_square = combat.positions.get(proposal.actor_id)
        if actor_square is None:
            return ValidationResult.reject(
                "the attacker is not part of this encounter", "invalid_target"
            )
        target_square = combat.positions[target.id]
        if (
            distance_ft(
                actor_square, target_square, diagonal_rule=self._diagonal_rule
            )
            > actor.equipped_weapon.range_ft
        ):
            return ValidationResult.reject("target is out of range", "out_of_range")
        if not line_of_sight(board, actor_square, target_square):
            return ValidationResult.reject(
                "no line of sight to target", "no_line_of_sight"
            )
        if cover_between(board, actor_square, target_square) is CoverLevel.TOTAL:
            return ValidationResult.reject("target has total cover", "total_cover")
        return None

    def _multi_target_geometry_check(
        self,
        game: Game,
        combat: Combat,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> ValidationResult | None:
        """Count match, then each named target's identity/range/LOS/cover."""
        if len(proposal.target_ids) != spell.targets_count:
            return ValidationResult.reject(
                f"the spell needs {spell.targets_count} targets",
                "invalid_action",
            )
        for target_id in proposal.target_ids:
            per_target = replace(proposal, target_id=target_id)
            rejection = self._single_target_geometry_check(
                game, combat, spell, per_target
            )
            if rejection is not None:
                return rejection
        return None

    def _variable_target_geometry_check(
        self,
        game: Game,
        combat: Combat,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> ValidationResult | None:
        """Variable target count (restoration-life-effects design §4).

        ``max_targets == -1`` is unbounded (at least one target); a positive
        ``max_targets`` caps the count. Duplicate ids are rejected with
        ``invalid_action`` and every named target is validated through the
        single-target check before the slot is spent.
        """
        target_ids = proposal.target_ids
        if not target_ids:
            return ValidationResult.reject(
                "the spell needs at least one target", "invalid_action"
            )
        if spell.max_targets > 0 and len(target_ids) > spell.max_targets:
            return ValidationResult.reject(
                f"the spell takes at most {spell.max_targets} targets",
                "invalid_action",
            )
        if len(set(target_ids)) != len(target_ids):
            return ValidationResult.reject("duplicate target", "invalid_action")
        for target_id in target_ids:
            per_target = replace(proposal, target_id=target_id)
            rejection = self._single_target_geometry_check(
                game, combat, spell, per_target
            )
            if rejection is not None:
                return rejection
        return None

    def _single_target_geometry_check(
        self,
        game: Game,
        combat: Combat,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> ValidationResult | None:
        """One target's identity, range, line of sight, and cover."""
        if spell.effect == "utility" and proposal.target_id is None:
            # A target-less utility outcome (floating_disk, knock,
            # rope_trick) needs no target, line of sight, or board; its
            # range and duration are data-only (mobility spec §2.7).
            return None
        if spell.range_ft == 0:
            # Self-cast: no target square to reach. A targeted effect still
            # needs a target on the proposal — _targets drops it for a
            # range-0 row, so without this rejection the effect resolver
            # would crash on the missing target instead of rejecting. A
            # self-range buff names its caster as the target (expeditious
            # retreat: Range Self).
            if spell.effect in _TARGETED_EFFECTS:
                if (
                    spell.effect == "buff"
                    and proposal.target_id == proposal.actor_id
                ):
                    return None
                return ValidationResult.reject(
                    "the spell needs a target", "invalid_target"
                )
            return None
        if proposal.target_id is None:
            return ValidationResult.reject("the spell needs a target", "invalid_target")
        if spell.effect == "buff":
            # A buff names an ally of the caster (Task 10): the blessed
            # ally is validated as a same-side, living target instead of
            # the enemy-facing identity check.
            identity = self._bless_target_check(game, combat, proposal)
        elif spell.effect in {
            "heal",
            "restore_condition",
            "remove_curse",
            "hp_bonus",
        }:
            # A heal names an ally too (9c): same-side, alive — a dying
            # (0 hp) ally is a valid target because healing stands them
            # up (R5's wake rule). Condition restoration, curse removal and
            # the max-HP bonus reuse the same ally rule (restoration-life-
            # effects design §4).
            identity = self._heal_target_check(game, combat, proposal)
        elif spell.effect == "stabilize":
            # Spare the Dying: a non-dead creature at 0 hp that is still
            # tracked as dying; no side restriction (SRD names any creature).
            identity = self._stabilize_target_check(game, combat, proposal)
        elif spell.effect == "revive":
            # Revival spells require a genuinely dead target; a dying 0-hp
            # creature is not dead, and no side restriction applies.
            identity = self._revive_target_check(game, proposal)
        elif spell.effect == "slow_fall":
            identity = self._slow_fall_target_check(game, proposal)
        else:
            identity = self._identity_check(game, combat, proposal)
        if identity is not None:
            return identity
        if spell.effect == "restore_condition":
            condition = self._restore_condition_check(game, spell, proposal)
            if condition is not None:
                return condition
        if spell.condition or spell.effect == "telekinesis":
            # A condition cannot land on a creature that is down (R4's
            # apply_condition would refuse it after the slot was spent).
            # Gated on the spell carrying a condition rather than on the
            # effect name, so future targeted effects inherit the right
            # rule without copying save_condition's special case. Telekinesis
            # always applies RESTRAINED on a failed save, so it shares the
            # pre-slot rule.
            target = game.characters[proposal.target_id]
            if target.is_defeated():
                return ValidationResult.reject(
                    "invalid target", "invalid_target"
                )
        board = combat.board
        if board is None:
            return None
        target = game.characters[proposal.target_id]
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

    def _bless_target_check(
        self, game: Game, combat: Combat, proposal: SpellCastProposal
    ) -> ValidationResult | None:
        """A buff names a living ally of the caster (R9 9b Task 10).

        SRD bless targets creatures of the caster's choice — the caster's
        own side, themself included. The enemy-facing identity check is
        inverted here: the blessed ally must be on the caster's side,
        alive, and not down (a downed creature cannot benefit; the same
        pre-slot rule the ``save_condition`` path applies). Range and line
        of sight are checked by the shared board block that follows.
        """
        target = game.characters.get(proposal.target_id)
        if target is None or target.is_defeated():
            return ValidationResult.reject("invalid target", "invalid_target")
        if proposal.target_id in combat.vanished:
            return ValidationResult.reject("invalid target", "invalid_target")
        if game.side_of(target.id) != game.side_of(proposal.actor_id):
            return ValidationResult.reject(
                "cannot bless a member of the other side", "invalid_target"
            )
        return None

    def _heal_target_check(
        self, game: Game, combat: Combat, proposal: SpellCastProposal
    ) -> ValidationResult | None:
        """A heal names a living ally of the caster (R9 9c).

        Same-side rule as the buff: the healed creature is on the caster's
        side. A merely-defeated (dying, 0 hp) ally is a VALID target —
        healing is the SRD's way to stand a dying creature up (R5's
        ``heal_and_wake`` clears the tracker and ``unconscious``) — but a
        dead one is beyond any spell here.
        """
        target = game.characters.get(proposal.target_id)
        if target is None or target.is_dead():
            return ValidationResult.reject("invalid target", "invalid_target")
        if proposal.target_id in combat.vanished:
            return ValidationResult.reject("invalid target", "invalid_target")
        if game.side_of(target.id) != game.side_of(proposal.actor_id):
            return ValidationResult.reject(
                "cannot heal a member of the other side", "invalid_target"
            )
        return None

    def _stabilize_target_check(
        self, game: Game, combat: Combat, proposal: SpellCastProposal
    ) -> ValidationResult | None:
        """Spare the Dying names a non-dead, 0-hp, still-dying creature.

        No side restriction: the SRD names any creature in range. A target
        that is healthy or already stable (no tracker) is rejected before
        the cast spends anything.
        """
        target = game.characters.get(proposal.target_id)
        if target is None or target.is_dead():
            return ValidationResult.reject("invalid target", "invalid_target")
        if target.hit_points.current > 0 or target.id not in combat.dying:
            return ValidationResult.reject(
                "the target is not dying", "invalid_target"
            )
        return None

    def _revive_target_check(
        self, game: Game, proposal: SpellCastProposal
    ) -> ValidationResult | None:
        """Revival spells require a genuinely dead target (no side rule)."""
        target = game.characters.get(proposal.target_id)
        if target is None or not target.is_dead():
            return ValidationResult.reject(
                "the target is not dead", "invalid_target"
            )
        return None

    def _slow_fall_target_check(
        self, game: Game, proposal: SpellCastProposal
    ) -> ValidationResult | None:
        """Feather fall names living creatures; any side and the caster."""
        target = game.characters.get(proposal.target_id)
        if target is None or target.is_dead():
            return ValidationResult.reject("invalid target", "invalid_target")
        return None

    def _restore_condition_check(
        self, game: Game, spell: SpellData, proposal: SpellCastProposal
    ) -> ValidationResult | None:
        """Validate the closed condition choice before the slot is spent.

        A set ``condition_choice`` must be listed on the row and present on
        the target; an empty choice pins the first present type in the row's
        ``ends_conditions`` order and rejects a target with none of them
        (restoration-life-effects design §4).
        """
        target = game.characters[proposal.target_id]
        if proposal.condition_choice:
            if proposal.condition_choice not in spell.ends_conditions:
                return ValidationResult.reject(
                    "condition is not removable by this spell", "invalid_action"
                )
            condition_type = ConditionType(proposal.condition_choice)
            if not target.has_condition(condition_type):
                return ValidationResult.reject(
                    "the target does not have that condition", "invalid_target"
                )
            return None
        for condition_name in spell.ends_conditions:
            if target.has_condition(ConditionType(condition_name)):
                return None
        return ValidationResult.reject(
            "the target has no removable condition", "invalid_target"
        )

    # -- resolution -----------------------------------------------------------------

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: SpellCastProposal,
        collector: EventCollector,
        reaction: bool = False,
    ) -> ValidationResult:
        result = self.validate(game, combat, proposal, reaction=reaction)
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
        squares: tuple[Square, ...] | None = None
        if spell.effect in {"aoe_save_damage", "aoe_save_buff"}:
            squares = self._aoe_squares(game, combat, spell, proposal)
            targets = self._aoe_affected(game, combat, actor, squares)
        else:
            targets = list(self._targets(game, spell, proposal))
        collector.record(
            SpellCast(
                character_id=actor.id,
                spell_id=spell.spell_id,
                slot_level=proposal.slot_level,
                target_ids=tuple(str(target_id) for target_id in targets),
            )
        )
        # An invisible caster's invisibility ends when they cast a spell.
        end_invisibility_on_action(game, combat, collector, actor)
        # A reaction cast spends the combatant's reaction pool, never the
        # turn's action/bonus-action pool (reaction-economy §3.1). A
        # bonus-action cast spends the bonus pool (9c); everything else
        # spends the main action through the category table.
        is_reaction = reaction or isinstance(proposal, ReactionSpellProposal)
        if is_reaction:
            combat.spend_reaction(actor.id)
        elif spell.casting_time == "bonus_action":
            combat.economy.use_bonus_action()
        else:
            combat.economy.use(ActionType.CAST_SPELL)
        # Counterspell window (reaction-economy §3.5): a non-reaction cast
        # pauses before its slot is spent so a countered spell expends no
        # slot (its action/bonus action is already spent and stays wasted).
        # No nested window while another resolution is suspended.
        if not is_reaction and combat.suspended_resolution is None:
            candidates = self._counterspell_candidates(game, combat, actor)
            if candidates:
                triggers: list[ReactionSpellTrigger] = []
                for candidate_id in candidates:
                    trigger = ReactionSpellTrigger(
                        actor_id=candidate_id,
                        spell_id="counterspell",
                        source_id=actor.id,
                        source_spell_id=spell.spell_id,
                    )
                    combat.raise_reaction(trigger)
                    collector.record(
                        ReactionSpellTriggered(
                            actor_id=candidate_id,
                            spell_id="counterspell",
                            source_id=actor.id,
                        )
                    )
                    triggers.append(trigger)
                combat.suspended_resolution = SuspendedSpellCast(
                    proposal=proposal,
                    targets=tuple(targets),
                    squares=squares,
                    phase="counterspell",
                    triggers=tuple(triggers),
                )
                return result
        self._finish_cast(
            game, combat, collector, actor, spell, proposal, targets, squares
        )
        return result

    def _finish_cast(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor,
        spell: SpellData,
        proposal: SpellCastProposal,
        targets,
        squares: tuple[Square, ...] | None,
    ) -> None:
        """Spend the slot and dispatch effects (after the counterspell window)."""
        remaining = self._spend_slot(actor, spell, proposal)
        if remaining is not None:
            collector.record(
                SlotSpent(
                    character_id=actor.id,
                    level=proposal.slot_level,
                    remaining=remaining,
                )
            )
        if spell.concentration and spell.effect in {
            "staged_condition",
            "save_buff",
            "aoe_save_buff",
            "telekinesis",
        }:
            # A staged tracker, save_buff, aoe_save_buff or telekinesis
            # effect is stored during effect dispatch; break any
            # concentration held before that so the new_spell cleanup frees
            # the OLD cast's target effects, never this cast's fresh ones
            # (the same ordering concern the concentration buffs handle).
            break_concentration(actor, collector, "new_spell", combat, game)
        self._dispatch_cast(
            game, combat, collector, actor, spell, proposal, targets, squares
        )
        if combat.suspended_resolution is not None:
            return
        self._finish_concentration(
            game, combat, collector, actor, spell, proposal, targets
        )

    def _finish_concentration(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor,
        spell: SpellData,
        proposal: SpellCastProposal,
        targets,
    ) -> None:
        if not spell.concentration:
            return
        buff_target_ids = (
            self._buff_target_ids(game, combat, actor, spell, targets)
            if spell.effect == "buff"
            else []
        )
        targets_for_concentration = (
            tuple(buff_target_ids) if spell.effect == "buff" else ()
        )
        self._start_concentration(
            game,
            combat,
            actor,
            collector,
            spell.spell_id,
            targets_for_concentration,
        )
        if spell.effect == "buff":
            # Stored after the old concentration is broken so a recast
            # of the same spell never clears its own fresh buff.
            named = set(targets)
            for target_id in buff_target_ids:
                self._apply_buff(
                    game,
                    combat,
                    collector,
                    actor,
                    game.characters[target_id],
                    spell,
                    proposal,
                )
                if target_id not in named:
                    collector.record(
                        SpellEffectApplied(
                            character_id=target_id,
                            spell_id=spell.spell_id,
                            kind="buff",
                        )
                    )

    def _counterspell_candidates(
        self, game: Game, combat: Combat, actor
    ) -> list[CharacterId]:
        """Eligible opposing-side counterspellers in initiative order (§3.5)."""
        candidates: list[CharacterId] = []
        for entry in combat.entries:
            candidate_id = entry.character_id
            if candidate_id == actor.id:
                continue
            if counterspell_available(
                self._ruleset, game, combat, candidate_id, actor.id
            ):
                candidates.append(candidate_id)
        return candidates

    def _open_spell_shield_window(
        self,
        combat: Combat,
        collector: EventCollector,
        *,
        actor_id: CharacterId,
        target_id: CharacterId,
        proposal: SpellCastProposal,
        targets: tuple[CharacterId, ...],
        squares: tuple[Square, ...] | None,
        target_index: int,
        attack: SuspendedAttackRoll | None,
    ) -> bool:
        """Open the shield window; returns False when nested (deviation).

        A reaction window is never opened while another resolution is
        suspended: the nested resolution proceeds without offering its own
        window and the outer suspension resumes intact.
        """
        if combat.suspended_resolution is not None:
            return False
        trigger = ReactionSpellTrigger(
            actor_id=target_id,
            spell_id="shield",
            source_id=actor_id,
        )
        combat.raise_reaction(trigger)
        collector.record(
            ReactionSpellTriggered(
                actor_id=target_id,
                spell_id="shield",
                source_id=actor_id,
            )
        )
        combat.suspended_resolution = SuspendedSpellCast(
            proposal=proposal,
            targets=targets,
            squares=squares,
            phase="shield",
            triggers=(trigger,),
            attack=attack,
            attack_target=target_id,
            target_index=target_index,
        )
        return True

    def _dispatch_cast(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor,
        spell: SpellData,
        proposal: SpellCastProposal,
        targets,
        squares: tuple[Square, ...] | None,
        start_index: int = 0,
    ) -> None:
        """Dispatch the cast's effects in target order, stopping if suspended."""
        if spell.effect == "heal" and spell.heal_pool > 0:
            # mass_heal: one shared pool allocated across the named targets
            # in proposal order (restoration-life-effects design §4).
            self._heal_pool(game, combat, collector, targets, spell)
            return
        target_tuple = tuple(targets)
        if spell.effect in {"aoe_save_damage", "aoe_save_buff"}:
            # The aoe effect handlers loop the affected creatures themselves;
            # they are dispatched once (R9's original dispatch path).
            target = game.characters[target_tuple[0]] if target_tuple else None
            self._dispatch_effect(
                game, combat, collector, actor, target, spell, proposal, squares
            )
            return
        if not target_tuple:
            if spell.effect in _TARGETED_EFFECTS:
                # Targeted effects always name a target in validated data; a
                # row that slips through validation would otherwise crash
                # below, so this is a data-programming defect guard.
                raise ValidationError(
                    f"spell {spell.spell_id!r} effect {spell.effect!r} needs a target"
                )
            self._dispatch_effect(
                game, combat, collector, actor, None, spell, proposal, squares
            )
            return
        for index in range(start_index, len(target_tuple)):
            target = game.characters[target_tuple[index]]
            self._dispatch_effect(
                game,
                combat,
                collector,
                actor,
                target,
                spell,
                proposal,
                squares,
                target_index=index,
                targets=target_tuple,
            )
            if combat.suspended_resolution is not None:
                return

    def _dispatch_effect(
        self,
        game,
        combat,
        collector,
        actor,
        target,
        spell: SpellData,
        proposal,
        squares,
        target_index: int = 0,
        targets: tuple[CharacterId, ...] = (),
    ) -> None:
        """Resolve one target through the effect's resolver."""
        if spell.effect == "spell_attack_damage":
            self._spell_attack_damage(
                game,
                combat,
                collector,
                actor,
                target,
                spell,
                proposal,
                target_index=target_index,
                targets=targets,
                squares=squares,
            )
        elif spell.effect == "save_damage":
            self._save_damage(game, combat, collector, actor, target, spell, proposal)
        elif spell.effect == "auto_damage":
            self._auto_damage(
                game,
                combat,
                collector,
                actor,
                target,
                spell,
                proposal,
                target_index=target_index,
                targets=targets,
                squares=squares,
            )
        elif spell.effect == "counter_spell":
            self._counter_spell(
                game, combat, collector, actor, target, spell, proposal
            )
        elif spell.effect == "save_condition":
            self._save_condition(game, combat, collector, actor, target, spell)
        elif spell.effect == "staged_condition":
            self._staged_condition(game, combat, collector, actor, target, spell)
        elif spell.effect == "buff":
            self._buff(game, combat, collector, actor, target, spell, proposal)
        elif spell.effect == "save_buff":
            self._save_buff(game, combat, collector, actor, target, spell, proposal)
        elif spell.effect == "telekinesis":
            self._telekinesis(game, combat, collector, actor, target, spell)
        elif spell.effect == "heal":
            self._heal(game, combat, collector, actor, target, spell, proposal)
        elif spell.effect == "slow_fall":
            self._slow_fall(combat, collector, actor, target, spell)
        elif spell.effect == "restore_condition":
            self._restore_condition(collector, target, spell, proposal)
        elif spell.effect == "remove_curse":
            self._remove_curse(collector, target, spell)
        elif spell.effect == "stabilize":
            self._stabilize(combat, collector, target, spell)
        elif spell.effect == "revive":
            self._revive(combat, collector, target, spell)
        elif spell.effect == "temp_hp":
            self._temp_hp(collector, actor, spell, proposal)
        elif spell.effect == "hp_bonus":
            self._hp_bonus(combat, collector, actor, target, spell, proposal)
        elif spell.effect == "teleport":
            self._teleport(game, combat, collector, actor, spell, proposal)
        elif spell.effect == "utility":
            self._utility(collector, actor, spell)
        elif spell.effect == "aoe_save_damage":
            self._aoe_save_damage(
                game, combat, collector, actor, spell, proposal, squares or ()
            )
        elif spell.effect == "aoe_save_buff":
            self._aoe_save_buff(
                game, combat, collector, actor, spell, proposal, squares or ()
            )
        elif spell.effect == "weapon_attack":
            self._weapon_attack(
                game, combat, collector, actor, target, spell, proposal
            )
        else:
            # auto_condition is deferred (no SRD spell in 9a-9d needs it).
            # The closed vocabulary makes any other value unrepresentable
            # in validated data, so this is a data-programming defect guard.
            raise ValidationError(f"spell effect {spell.effect!r} has no resolver")

    def _start_concentration(
        self,
        game,
        combat,
        actor,
        collector: EventCollector,
        spell_id: str,
        targets=(),
    ) -> None:
        """Cast-time concentration (R9 spec §5): a held spell ends first.

        The SRD auto-end rule: casting a second concentration spell ends the
        first — ``break_concentration`` records
        ``ConcentrationBroken(reason="new_spell")`` when one is held and
        records nothing otherwise — then the new spell starts. A buff cast
        names its blessed allies on the held concentration (Task 10); other
        concentration spells name none (their target is a victim, not a
        beneficiary).
        """
        break_concentration(actor, collector, "new_spell", combat, game)
        actor.start_concentration(spell_id, targets)
        collector.record(
            ConcentrationStarted(character_id=actor.id, spell_id=spell_id)
        )

    def _buff(
        self,
        game,
        combat,
        collector: EventCollector,
        actor,
        target,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> None:
        """Record the buff marker and store an active effect (R9 9b).

        Bless keeps its dedicated d4 path (``spells.bless_d4_bonus``): while
        the concentration holds, its allies add a seeded 1d4. A buff with a
        ``spell.buff_kind`` is stored as one ``ActiveEffect`` on the target:
        same-spell effects replace, other spells coexist. Concentration buffs
        are stored by resolve after the old concentration is broken; a
        non-concentration buff is stored here and ticks down at end of turn.
        """
        if target is None:
            raise ValidationError(
                f"spell {spell.spell_id!r} effect 'buff' needs a target"
            )
        if not spell.concentration:
            self._apply_buff(
                game, combat, collector, actor, target, spell, proposal
            )
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="buff",
            )
        )

    def _apply_buff(
        self,
        game,
        combat,
        collector: EventCollector,
        actor,
        target,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> None:
        """Write one ActiveEffect into the combat store (bless carries none)."""
        if not spell.buff_kind:
            return  # bless keeps its dedicated d4 path (R9 9b)
        modifiers = effect_modifiers_for(spell.buff_kind, proposal.choice)
        value = spell.buff_value + spell.buff_value_per_slot * (
            proposal.slot_level - spell.level
        )
        save_dc = self._dc(actor) if spell.buff_kind == "sanctuary" else 0
        if spell.buff_kind == "magic_weapon":
            bonus = magic_weapon_bonus(proposal.slot_level)
            modifiers = replace(
                modifiers, attack_bonus=bonus, damage_bonus=bonus
            )
        if spell.buff_kind == "dragons_breath":
            # The effect stores the cast's scaling dice count: 2d6 base +1d6
            # per slot level above the spell's level (design §5). The caster's
            # spell DC rides on the effect for the granted breath's Dex save.
            value = max(1, spell.buff_value) + max(
                0, proposal.slot_level - spell.level
            )
            save_dc = self._dc(actor)
        add_effect(
            combat,
            ActiveEffect(
                spell_id=spell.spell_id,
                caster_id=actor.id,
                target_id=target.id,
                kind=spell.buff_kind,
                modifiers=modifiers,
                value=value,
                choice=proposal.choice,
                rounds_remaining=(
                    None
                    if spell.concentration or spell.until_turn_start
                    else (spell.duration_rounds or None)
                ),
                until_turn_start=spell.until_turn_start,
                # Sanctuary and dragons_breath store the caster's spell DC
                # (save_ability stays None so no end-of-turn repeat save is
                # rolled); sanctuary reads it for the attacker's WIS save,
                # dragons_breath for the granted breath's Dex save.
                save_dc=save_dc,
                concentration=spell.concentration,
            ),
        )
        if spell.buff_kind in INVISIBILITY_KINDS:
            applied = apply_condition(
                game,
                combat,
                collector,
                target.id,
                ActiveCondition(
                    type=ConditionType.INVISIBLE,
                    source_id=actor.id,
                ),
            )
            if not applied.valid:
                raise ValidationError(
                    f"condition for {spell.spell_id!r} could not be applied: "
                    f"{applied.reason}"
                )

    def _buff_target_ids(
        self, game, combat, actor, spell: SpellData, targets
    ) -> list[CharacterId]:
        """Targets that receive the buff's ActiveEffect.

        Ordinary buffs land on the named target(s); proximity auras
        (beacon_of_hope) are stored on every living ally and range-filtered
        at consult time by ``modifiers_for`` (design §5).
        """
        if spell.buff_kind not in AURA_KINDS:
            return list(targets)
        return [
            character_id
            for character_id in (*game.party_ids, *game.enemy_ids)
            if game.side_of(character_id) == game.side_of(actor.id)
            and not game.characters[character_id].is_dead()
        ]

    def _save_buff(
        self,
        game,
        combat,
        collector,
        actor,
        target,
        spell: SpellData,
        proposal,
    ) -> None:
        """Save-or-suffer a debuff effect (design §4: bane, ray of enfeeblement).

        A successful save applies nothing; a failure stores the spell's
        ``buff_kind`` ``ActiveEffect`` on the target (concentration and
        duration as the row says). A ``repeat_save`` row stores the spell's
        save ability and DC on the effect so the engine's end-of-turn
        machinery rolls the repeat save.
        """
        check = self._target_save(game, combat, collector, actor, target, spell)
        if check.success:
            return
        modifiers = effect_modifiers_for(spell.buff_kind, proposal.choice)
        dc = self._dc(actor)
        add_effect(
            combat,
            ActiveEffect(
                spell_id=spell.spell_id,
                caster_id=actor.id,
                target_id=target.id,
                kind=spell.buff_kind,
                modifiers=modifiers,
                value=spell.buff_value,
                choice=proposal.choice,
                rounds_remaining=(
                    None
                    if spell.concentration
                    else (spell.duration_rounds or None)
                ),
                save_ability=(
                    _SAVE_ABILITY[spell.save_ability]
                    if spell.repeat_save
                    else None
                ),
                save_dc=dc if spell.repeat_save else 0,
                concentration=spell.concentration,
            ),
        )
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="buff",
            )
        )

    def _telekinesis(
        self,
        game,
        combat,
        collector,
        actor,
        target,
        spell: SpellData,
    ) -> None:
        """STR save, then push up to 30 ft and restrain the failed saver (§2.6).

        A successful save lands nothing (the slot was already spent by
        ``resolve``). On a failure the target is pushed directly away from
        the caster through the shared collision-clipped ``_push`` ray, the
        concentration ``telekinesis`` effect is stored on it, and RESTRAINED
        is applied sourced to the caster so a concentration break strips only
        this caster's restraint.
        """
        check = self._target_save(game, combat, collector, actor, target, spell)
        if check.success:
            return
        actor_square = combat.positions.get(actor.id)
        if actor_square is not None:
            self._push(
                game,
                combat,
                collector,
                target.id,
                actor_square,
                self._diagonal_rule,
                max_feet=TELEKINESIS_MOVE_FT,
            )
        add_effect(
            combat,
            ActiveEffect(
                spell_id=spell.spell_id,
                caster_id=actor.id,
                target_id=target.id,
                kind="telekinesis",
                modifiers=effect_modifiers_for("telekinesis"),
                concentration=True,
            ),
        )
        applied = apply_condition(
            game,
            combat,
            collector,
            target.id,
            ActiveCondition(
                type=ConditionType.RESTRAINED,
                source_id=actor.id,
            ),
        )
        if not applied.valid:
            raise ValidationError(
                f"condition for {spell.spell_id!r} could not be applied: "
                f"{applied.reason}"
            )
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="telekinesis",
            )
        )

    def _heal(
        self, game, combat, collector, actor, target, spell: SpellData, proposal
    ) -> None:
        """Restore hit points (extended heal verb, design §4).

        One resolution per target: ``heal_to_max`` fills current to
        maximum (no event when already full); ``flat_heal`` restores a flat
        amount plus per-slot scaling; otherwise the spell's dice plus
        ``heal_dice_bonus`` and (unless disabled) the caster's
        spellcasting-ability modifier, clamped by ``heal_and_wake``.
        Healing precedes condition removal.
        """
        if spell.heal_to_max:
            amount = target.hit_points.maximum - target.hit_points.current
            if amount > 0:
                heal_and_wake(target, combat, collector, amount)
        elif spell.flat_heal > 0:
            amount = spell.flat_heal + spell.flat_heal_per_slot * (
                proposal.slot_level - spell.level
            )
            heal_and_wake(target, combat, collector, amount)
        else:
            count, size = self._damage_dice(spell, proposal.slot_level, actor)
            bonus = spell.heal_dice_bonus
            if spell.heal_uses_caster_modifier:
                bonus += actor.ability_scores.modifier(self._caster_ability(actor))
            if modifiers_for(combat, target.id).healing_maximized:
                # beacon_of_hope: dice-only healing takes count * size, no roll.
                amount = max(1, count * size + bonus)
            else:
                amount = max(1, self._dice.roll(count, size).total + bonus)
            heal_and_wake(target, combat, collector, amount)
        self._end_conditions(collector, target, spell.ends_conditions)

    def _heal_pool(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        targets,
        spell: SpellData,
    ) -> None:
        """Shared healing pool (mass_heal, design §4).

        Each named target in proposal order draws up to its missing Hit
        Points from the pool; a zero grant still ends its conditions. The
        caster-chosen division is not modeled (documented deviation).
        """
        pool = spell.heal_pool
        for target_id in targets:
            target = game.characters[target_id]
            grant = min(target.hit_points.maximum - target.hit_points.current, pool)
            pool -= grant
            if grant > 0:
                heal_and_wake(target, combat, collector, grant)
            self._end_conditions(collector, target, spell.ends_conditions)

    def _restore_condition(
        self,
        collector: EventCollector,
        target,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> None:
        """End exactly one chosen (or first-present) condition (design §4).

        Exhaustion decrements one track level: the old condition is removed
        with its level recorded, and when the old level was above 1 the
        reduced level is re-applied and recorded. Every other type is simply
        removed. A ``SpellEffectApplied(kind="restore_condition")`` marker
        follows the condition events.
        """
        if proposal.condition_choice:
            condition_type = ConditionType(proposal.condition_choice)
        else:
            condition_type = next(
                (
                    ConditionType(condition_name)
                    for condition_name in spell.ends_conditions
                    if target.has_condition(ConditionType(condition_name))
                ),
                None,
            )
            if condition_type is None:  # pragma: no cover - validate guarantees
                raise ValidationError(
                    f"spell {spell.spell_id!r} has no condition to restore"
                )
        if condition_type is ConditionType.EXHAUSTED:
            condition = find(target, ConditionType.EXHAUSTED)
            if condition is None:  # pragma: no cover - validate guarantees
                raise ValidationError("the target has no exhaustion condition")
            old_level = condition.exhaustion_level
            target.remove_condition(ConditionType.EXHAUSTED)
            collector.record(
                ConditionRemoved(
                    character_id=target.id,
                    condition_type=ConditionType.EXHAUSTED.value,
                    reason="removed",
                    exhaustion_level=old_level,
                )
            )
            if old_level is not None and old_level > 1:
                new_level = old_level - 1
                target.add_condition(
                    ActiveCondition(
                        type=ConditionType.EXHAUSTED,
                        exhaustion_level=new_level,
                    )
                )
                collector.record(
                    ConditionApplied(
                        character_id=target.id,
                        condition_type=ConditionType.EXHAUSTED.value,
                        source_id=None,
                        exhaustion_level=new_level,
                    )
                )
        else:
            target.remove_condition(condition_type)
            collector.record(
                ConditionRemoved(
                    character_id=target.id,
                    condition_type=condition_type.value,
                    reason="removed",
                )
            )
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="restore_condition",
            )
        )

    def _remove_curse(
        self, collector: EventCollector, target, spell: SpellData
    ) -> None:
        """Deterministic no-op on a valid ally (no curse state exists)."""
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="remove_curse",
            )
        )

    def _stabilize(
        self, combat: Combat, collector: EventCollector, target, spell: SpellData
    ) -> None:
        """Spare the Dying: drop the death-save tracker (restoration §4).

        Reuses the STABILIZE action's semantics and event: the creature is
        stable at 0 hp (still unconscious), with no tracker left.
        """
        del combat.dying[target.id]
        collector.record(Stabilized(character_id=target.id))
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="stabilize",
            )
        )

    def _revive(
        self, combat: Combat, collector: EventCollector, target, spell: SpellData
    ) -> None:
        """Return a dead creature to life (restoration-life-effects §4).

        ``revive_hp`` > 0 restores that many hit points; 0 restores the
        target's hit point maximum. Any stale dying tracker is dropped, the
        revival is recorded as ``HealingApplied`` plus the ``revive``
        marker, and only then are the row's listed conditions ended.
        """
        new_hp = (
            spell.revive_hp if spell.revive_hp > 0 else target.hit_points.maximum
        )
        target.revive(new_hp)
        combat.dying.pop(target.id, None)
        collector.record(
            HealingApplied(
                character_id=target.id,
                amount=new_hp,
                hp_before=0,
                hp_after=new_hp,
            )
        )
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="revive",
            )
        )
        self._end_conditions(collector, target, spell.ends_conditions)

    def _temp_hp(
        self,
        collector: EventCollector,
        actor,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> None:
        """Grant temporary HP to the caster (restoration-life-effects §4).

        Self-cast: rolls ``temp_hp_die_count`` d``temp_hp_die_size`` (0 dice
        allowed), adds the flat bonus and per-slot scaling, and grants the
        total through the non-stacking path (keeping the larger pool). A
        zero total grants nothing; the ``temp_hp`` marker is recorded either
        way.
        """
        rolled = 0
        if spell.temp_hp_die_count > 0:
            rolled = self._dice.roll(
                spell.temp_hp_die_count, spell.temp_hp_die_size
            ).total
        amount = (
            rolled
            + spell.temp_hp_bonus
            + spell.temp_hp_per_slot * (proposal.slot_level - spell.level)
        )
        if amount > 0:
            actor.grant_temporary_hp(amount)
        collector.record(
            SpellEffectApplied(
                character_id=actor.id,
                spell_id=spell.spell_id,
                kind="temp_hp",
            )
        )

    def _hp_bonus(
        self,
        combat: Combat,
        collector: EventCollector,
        actor,
        target,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> None:
        """Raise a target's maximum and current HP for a duration (§4).

        A prior bonus on the same target is reverted before the new one is
        applied (replace, never stack); the active bonus is stored keyed by
        target in ``combat.hp_bonuses`` for the engine's duration tick and
        combat-end cleanup.
        """
        bonus = spell.hp_bonus + spell.hp_bonus_per_slot * (
            proposal.slot_level - spell.level
        )
        previous = combat.hp_bonuses.pop(target.id, None)
        if previous is not None:
            target.decrease_hit_point_maximum(previous.bonus)
        hp_before = target.hit_points.current
        target.increase_hit_point_maximum(bonus)
        # Raising current hp above 0 is a stand-up regardless of the source:
        # a dying (or stabilized 0-hp) ally wakes through the shared R5 rule.
        wake_on_stand_up(target, combat, collector, hp_before)
        combat.hp_bonuses[target.id] = ActiveHitPointBonus(
            spell_id=spell.spell_id,
            caster_id=actor.id,
            bonus=bonus,
            rounds_remaining=spell.duration_rounds or None,
        )
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="hp_bonus",
            )
        )

    def _end_conditions(
        self, collector: EventCollector, target, ends_conditions
    ) -> None:
        """End each listed condition the target has, recording removal."""
        for condition_name in ends_conditions:
            try:
                condition_type = ConditionType(condition_name)
            except ValueError as error:
                raise ValidationError(
                    f"unknown condition {condition_name!r} in ends_conditions"
                ) from error
            if target.has_condition(condition_type):
                target.remove_condition(condition_type)
                collector.record(
                    ConditionRemoved(
                        character_id=target.id,
                        condition_type=condition_type.value,
                        reason="removed",
                    )
                )

    def _utility(self, collector: EventCollector, actor, spell: SpellData) -> None:
        """Record the utility marker on the caster (R9 9c, spec §5-§6).

        A utility spell has no mechanical rider the engine applies; the
        ``SpellEffectApplied(kind="utility")`` marker events the cast's
        effect (the ritual path in GameService records the same pair).
        """
        collector.record(
            SpellEffectApplied(
                character_id=actor.id,
                spell_id=spell.spell_id,
                kind="utility",
            )
        )

    def _teleport(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> None:
        """Move the caster (and optional carried ally) to the destination (§2.2).

        Teleport is not a move: ``combat.positions`` updates directly with one
        ``Teleported`` event per mover (caster first), no opportunity attacks
        trigger, and no movement is spent.
        """
        destination = proposal.destination
        if destination is None:  # pragma: no cover - validate guarantees
            raise ValidationError("teleport needs a destination")
        ally_id: CharacterId | None = None
        landing: Square | None = None
        if spell.teleport_carries_ally and proposal.target_id is not None:
            ally_id = proposal.target_id
            landing = carried_landing_square(
                combat,
                destination,
                moving=frozenset({actor.id, ally_id}),
                diagonal_rule=self._diagonal_rule,
            )
            if landing is None:  # pragma: no cover - validate guarantees
                raise ValidationError("no room for the carried creature")
        from_square = combat.positions[actor.id]
        combat.positions[actor.id] = destination
        collector.record(
            Teleported(
                character_id=actor.id,
                spell_id=spell.spell_id,
                from_square=from_square,
                to_square=destination,
            )
        )
        if ally_id is not None and landing is not None:
            ally_from = combat.positions[ally_id]
            combat.positions[ally_id] = landing
            collector.record(
                Teleported(
                    character_id=ally_id,
                    spell_id=spell.spell_id,
                    from_square=ally_from,
                    to_square=landing,
                )
            )

    def _slow_fall(
        self,
        combat: Combat,
        collector: EventCollector,
        actor,
        target,
        spell: SpellData,
    ) -> None:
        """Feather fall: store a duration marker per falling creature (§3.6).

        The marker is a pure duration effect (no modifier); it ticks down at
        the target's end of turn like any non-concentration row.
        """
        add_effect(
            combat,
            ActiveEffect(
                spell_id=spell.spell_id,
                caster_id=actor.id,
                target_id=target.id,
                kind="feather_fall",
                rounds_remaining=spell.duration_rounds or None,
            ),
        )
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="utility",
            )
        )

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
        """The cast's target ids (R9 9a: at most one).

        A buff's target is the blessed ally (Task 10): the proposal names
        one ally for the MVP (SRD bless names up to three; the resolver's
        single-target dispatch carries one today). A multi-target row
        (``targets_count > 1``) resolves ``target_ids`` in proposal order.
        """
        if spell.effect == "teleport":
            return (proposal.target_id,) if proposal.target_id is not None else ()
        if spell.max_targets != 0:
            return tuple(proposal.target_ids)
        if spell.targets_count > 1:
            return tuple(proposal.target_ids)
        if spell.effect == "weapon_attack":
            if proposal.target_id is None:
                return ()
            return (proposal.target_id,)
        if spell.range_ft == 0:
            if spell.effect == "buff" and proposal.target_id == proposal.actor_id:
                return (proposal.actor_id,)
            return ()
        if proposal.target_id is None:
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

    def _attack_bonus(self, combat, actor) -> int:
        ability = self._caster_ability(actor)
        return spell_attack_bonus(
            actor.ability_scores.modifier(ability),
            proficiency_bonus(actor.level),
        ) + modifiers_for(combat, actor.id).attack_bonus

    def _attack_mode(
        self,
        game: Game,
        combat: Combat,
        proposal: SpellCastProposal,
        target_id: CharacterId,
    ) -> RollMode:
        """Dodge selection, then attacker, then target conditions (mirror of attack.py)."""
        mode = (
            RollMode.DISADVANTAGE
            if target_id in combat.dodging
            else RollMode.NORMAL
        )
        actor = game.characters[proposal.actor_id]
        target = game.characters[target_id]
        mode = combine_modes(
            mode, attack_roll_mode(modifiers_for(combat, actor.id))
        )
        mode = combine_modes(
            mode, target_attack_roll_mode(modifiers_for(combat, target.id))
        )
        if protected_from_creature_type(combat, target.id, actor.creature_type):
            mode = combine_modes(mode, RollMode.DISADVANTAGE)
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
            row = row_for(condition)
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
            row = row_for(condition)
            if adjacent and row.attacks_within_5ft_advantage:
                mode = combine_modes(mode, RollMode.ADVANTAGE)
            else:
                mode = combine_modes(mode, row.attacks_against_you)
        # Guiding bolt's illumination (deviation closure C3c): a target
        # illuminated by someone other than the caster grants this spell
        # attack roll advantage, and the grant is consumed — the caster's
        # own attack neither benefits nor consumes.
        granter = combat.illuminated.get(target_id)
        if granter is not None and granter != proposal.actor_id:
            mode = combine_modes(mode, RollMode.ADVANTAGE)
            del combat.illuminated[target_id]
        return mode

    def _weapon_attack(
        self, game, combat, collector, actor, target, spell: SpellData, proposal
    ) -> None:
        """True Strike: one equipped-weapon attack using the spellcasting ability.

        Attack bonus and damage modifier use the caster's spellcasting ability
        instead of the weapon's Strength/Dexterity (SRD 5.2). Cantrip scaling
        adds extra radiant damage dice at character levels 5/11/17 (1d6/2d6/
        3d6); the damage type is pinned to radiant (design §4 simplification).
        Critical hits double the weapon dice and the scaling dice (the R3
        crit rule); flat modifiers are not doubled.
        """
        weapon = actor.equipped_weapon
        if weapon is None:  # pragma: no cover - validate guarantees a weapon
            return
        if sanctuary_blocks_attack(
            self._dice, self._checks, game, combat, collector, actor, target
        ):
            return
        collector.record(
            AttackRequested(
                attacker_id=actor.id,
                target_id=target.id,
                weapon_id=weapon.weapon_id,
            )
        )
        target_ac = effective_ac(
            target,
            modifiers=modifiers_for(combat, target.id),
        )
        if combat.board is not None:
            cover = cover_between(
                combat.board,
                combat.positions[actor.id],
                combat.positions[target.id],
            )
            if cover is CoverLevel.HALF:
                target_ac += 2
            elif cover is CoverLevel.THREE_QUARTERS:
                target_ac += 5
        attack_bonus = self._attack_bonus(combat, actor)
        # Bless adds a seeded 1d4 to attack rolls (the weapon-attack path).
        attack_bonus += bless_d4_bonus(game, actor.id, self._dice)
        attack_bonus -= roll_effect_dice(
            self._dice, modifiers_for(combat, actor.id).attack_roll_penalty_die
        )
        roll = self._checks.attack_roll(
            attack_bonus,
            target_ac,
            mode=self._attack_mode(game, combat, proposal, target.id),
        )
        snapshot = SuspendedAttackRoll(
            roll=roll.roll,
            recorded_bonus=roll.attack_bonus,
            total=roll.total,
            target_ac=roll.target_ac,
            critical=roll.is_critical,
            mode=roll.mode,
        )
        if (
            roll.hit
            and reaction_spell_available(
                self._ruleset, game, combat, target.id, "shield"
            )
            and self._open_spell_shield_window(
                combat,
                collector,
                actor_id=actor.id,
                target_id=target.id,
                proposal=proposal,
                targets=(target.id,),
                squares=None,
                target_index=0,
                attack=snapshot,
            )
        ):
            return
        self._finish_weapon_attack_spell(
            game,
            combat,
            collector,
            actor,
            target,
            spell,
            proposal,
            snapshot,
            final_ac=roll.target_ac,
        )

    def _finish_weapon_attack_spell(
        self,
        game,
        combat,
        collector,
        actor,
        target,
        spell: SpellData,
        proposal,
        snapshot: SuspendedAttackRoll,
        *,
        final_ac: int,
    ) -> None:
        """Finish True Strike's weapon attack from its roll snapshot."""
        weapon = actor.equipped_weapon
        if weapon is None:  # pragma: no cover - validate guarantees a weapon
            return
        hit = snapshot.critical or (
            snapshot.roll != 1 and snapshot.total >= final_ac
        )
        is_critical = snapshot.critical
        redirected_effect = None
        if hit:
            redirected_effect = consume_mirror_image_hit(
                self._dice, combat, target
            )
            if redirected_effect is not None:
                hit = False
                is_critical = False
        collector.record(
            AttackResolved(
                attacker_id=actor.id,
                target_id=target.id,
                roll=snapshot.roll,
                attack_bonus=snapshot.recorded_bonus,
                total=snapshot.total,
                target_ac=final_ac,
                hit=hit,
                critical=is_critical,
            )
        )
        if redirected_effect is not None:
            collector.record(
                SpellEffectApplied(
                    character_id=target.id,
                    spell_id=redirected_effect.spell_id,
                    kind="mirror_image_redirected",
                )
            )
        if not hit:
            return
        modifier = actor.ability_scores.modifier(self._caster_ability(actor))
        weapon_dice = (
            weapon.damage_die_count * 2
            if is_critical
            else weapon.damage_die_count
        )
        scaling_count, scaling_size = self._damage_dice(
            spell, proposal.slot_level, actor
        )
        # The row's cantrip count at tier 1 is 1; the SRD grants the extra
        # radiant die only from level 5, so the extra count is count - 1.
        extra_dice = max(0, scaling_count - 1)
        if is_critical:
            extra_dice *= 2
        damage_total = self._dice.roll(
            weapon_dice, weapon.damage_die_size, modifier=modifier
        ).total
        if extra_dice:
            damage_total += self._dice.roll(extra_dice, scaling_size).total
        attack_modifiers = modifiers_for(combat, actor.id)
        damage = max(
            0,
            damage_total
            + attack_modifiers.damage_bonus
            + roll_effect_dice(
                self._dice, attack_modifiers.damage_dice_bonus
            ),
        )
        apply_damage_and_drop(
            game,
            combat,
            collector,
            target,
            damage,
            is_critical=is_critical,
            dice=self._dice,
            damage_type=spell.damage_type,
        )
        retaliate_fire_shield(
            self._dice,
            game,
            combat,
            collector,
            actor,
            target,
            weapon,
            diagonal_rule=self._diagonal_rule,
        )

    def _spell_attack_damage(
        self,
        game,
        combat,
        collector,
        actor,
        target,
        spell: SpellData,
        proposal,
        *,
        target_index: int = 0,
        targets: tuple[CharacterId, ...] = (),
        squares: tuple[Square, ...] | None = None,
    ) -> None:
        """Attack roll vs AC with the spell attack bonus; crit doubles dice."""
        # Sanctuary (design §5): a spell attack targeting the warded creature
        # makes the WIS save before the attack roll; a failure loses the
        # attack (the cast's action and slot were already spent).
        if sanctuary_blocks_attack(
            self._dice, self._checks, game, combat, collector, actor, target
        ):
            return
        target_ac = effective_ac(
            target,
            modifiers=modifiers_for(combat, target.id),
        )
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
        attack_bonus = self._attack_bonus(combat, actor)
        # Bless adds a seeded 1d4 to attack rolls (the weapon-attack path).
        attack_bonus += bless_d4_bonus(game, actor.id, self._dice)
        attack_bonus -= roll_effect_dice(
            self._dice, modifiers_for(combat, actor.id).attack_roll_penalty_die
        )
        roll = self._checks.attack_roll(
            attack_bonus,
            target_ac,
            mode=self._attack_mode(game, combat, proposal, target.id),
        )
        snapshot = SuspendedAttackRoll(
            roll=roll.roll,
            recorded_bonus=roll.attack_bonus,
            total=roll.total,
            target_ac=roll.target_ac,
            critical=roll.is_critical,
            mode=roll.mode,
        )
        # Shield window (reaction-economy §3.4): a provisional hit against a
        # shield-eligible target pauses the spell attack before its
        # resolution; resuming re-reads the AC (shield's +5 applies).
        if (
            roll.hit
            and reaction_spell_available(
                self._ruleset, game, combat, target.id, "shield"
            )
            and self._open_spell_shield_window(
                combat,
                collector,
                actor_id=actor.id,
                target_id=target.id,
                proposal=proposal,
                targets=tuple(targets) or (target.id,),
                squares=squares,
                target_index=target_index,
                attack=snapshot,
            )
        ):
            return
        self._finish_spell_attack(
            game,
            combat,
            collector,
            actor,
            target,
            spell,
            proposal,
            snapshot,
            final_ac=roll.target_ac,
        )

    def _spell_attack_ac(self, combat, actor, target) -> int:
        """The spell attack's target AC at resume time (effective AC + cover)."""
        target_ac = effective_ac(
            target,
            modifiers=modifiers_for(combat, target.id),
        )
        if combat.board is not None:
            cover = cover_between(
                combat.board,
                combat.positions[actor.id],
                combat.positions[target.id],
            )
            if cover is CoverLevel.HALF:
                target_ac += 2
            elif cover is CoverLevel.THREE_QUARTERS:
                target_ac += 5
        return target_ac

    def _finish_spell_attack(
        self,
        game,
        combat,
        collector,
        actor,
        target,
        spell: SpellData,
        proposal,
        snapshot: SuspendedAttackRoll,
        *,
        final_ac: int,
    ) -> None:
        """Resolve a spell attack from its roll snapshot (no new d20 roll)."""
        hit = snapshot.critical or (
            snapshot.roll != 1 and snapshot.total >= final_ac
        )
        is_critical = snapshot.critical
        # Mirror image (design §5): the d6s are rolled after a hit and
        # before damage, redirecting the hit to a duplicate on a 3+.
        redirected_effect = None
        if hit:
            redirected_effect = consume_mirror_image_hit(
                self._dice, combat, target
            )
            if redirected_effect is not None:
                hit = False
                is_critical = False
        collector.record(
            AttackResolved(
                attacker_id=actor.id,
                target_id=target.id,
                roll=snapshot.roll,
                attack_bonus=snapshot.recorded_bonus,
                total=snapshot.total,
                target_ac=final_ac,
                hit=hit,
                critical=is_critical,
            )
        )
        if redirected_effect is not None:
            collector.record(
                SpellEffectApplied(
                    character_id=target.id,
                    spell_id=redirected_effect.spell_id,
                    kind="mirror_image_redirected",
                )
            )
        if not hit:
            return
        count, size = self._damage_dice(spell, proposal.slot_level, actor)
        count = count * 2 if is_critical else count
        attack_modifiers = modifiers_for(combat, actor.id)
        damage = max(
            0,
            self._dice.roll(count, size).total
            + spell.damage_bonus
            + attack_modifiers.damage_bonus
            + roll_effect_dice(
                self._dice, attack_modifiers.damage_dice_bonus
            ),
        )
        apply_damage_and_drop(
            game,
            combat,
            collector,
            target,
            damage,
            is_critical=is_critical,
            dice=self._dice,
            damage_type=spell.damage_type,
        )
        # Deviation closure C3c (guiding bolt): the hit illuminates the
        # target — the next attack roll against it by an attacker other
        # than the caster has advantage, until the caster's next turn
        # (Combat.clear_turn_effects drops the grant).
        if spell.spell_id == "guiding_bolt":
            combat.illuminated[target.id] = actor.id
            collector.record(
                SpellEffectApplied(
                    character_id=target.id,
                    spell_id=spell.spell_id,
                    kind="rider",
                )
            )
        # Deviation-closures C3b: a spell_attack_damage row may carry a
        # post-hit condition rider (ray of sickness's poison) — on a hit
        # the target saves vs the spell DC; a failed save lands the
        # condition through the shared path. The save d20 comes after the
        # damage dice in the seeded stream.
        if spell.condition:
            ability = _SAVE_ABILITY[spell.save_ability]
            dc = self._dc(actor)
            check = self._saving_throw(
                game,
                combat,
                target,
                ability,
                dc,
                target.ability_scores.modifier(ability),
                damage_type=spell.damage_type,
                condition=spell.condition,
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
            if not check.success:
                self._apply_condition_rider(
                    game, combat, collector, actor, target, spell
                )

    def _damage_dice(self, spell: SpellData, slot_level: int, actor) -> tuple[int, int]:
        """Dice for this cast; cantrips scale with the actor's level."""
        return spell_damage_dice(spell, slot_level, character_level=actor.level)

    def _save_damage(
        self, game, combat, collector, actor, target, spell: SpellData, proposal
    ) -> None:
        """Save vs the spell DC; failure is full damage, success per save_success."""
        self._resolve_save_on(game, combat, collector, actor, target, spell, proposal)

    def _resolve_save_on(
        self, game, combat, collector, actor, target, spell: SpellData, proposal
    ) -> None:
        """One creature's save against the spell and its damage branch."""
        ability = _SAVE_ABILITY[spell.save_ability]
        modifier = target.ability_scores.modifier(ability)
        # SRD 5.2 cover: a covered target adds +2 (half) or +5 (three-
        # quarters) to its Dexterity saving throw, unless the spell's
        # cover-bypass rider says otherwise (sacred flame).
        board = combat.board
        if (
            spell.save_ability == "dex"
            and not spell.cover_bypass
            and board is not None
            and actor.id in combat.positions
            and target.id in combat.positions
        ):
            cover = cover_between(
                board, combat.positions[actor.id], combat.positions[target.id]
            )
            if cover is CoverLevel.HALF:
                modifier += 2
            elif cover is CoverLevel.THREE_QUARTERS:
                modifier += 5
        check = self._saving_throw(
            game,
            combat,
            target,
            ability,
            self._dc(actor),
            modifier,
            damage_type=spell.damage_type,
            condition=spell.condition,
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
        count, size = self._damage_dice(spell, proposal.slot_level, actor)
        # Spell-vocabulary-growth Task 3: a condition-only aoe_save_damage
        # row (stinking cloud) carries no damage dice; the save still rolls
        # and a failed save lands the condition rider below.
        if count > 0:
            damage = self._dice.roll(count, size).total + spell.damage_bonus
            if check.success:
                damage = damage // 2
            apply_damage_and_drop(
                game,
                combat,
                collector,
                target,
                max(0, damage),
                dice=self._dice,
                damage_type=spell.damage_type,
            )
        # Deviation-closures C3a: an aoe_save_damage row may carry a
        # condition rider (sunburst's blindness) — a failed save lands it
        # after the damage; a made save lands nothing.
        if not check.success and spell.condition:
            self._apply_condition_rider(game, combat, collector, actor, target, spell)
        # Deviation-closures C3d: thunderwave pushes a failed saver 10 feet
        # directly away from the spell's origin — the spell's effect, not
        # the creature's move (no movement or action cost). A creature
        # dropped to 0 hp by the damage is not pushed (dying creatures do
        # not move).
        if (
            not check.success
            and spell.spell_id in _PUSH_FEET
            and not target.is_defeated()
        ):
            self._push(
                game,
                combat,
                collector,
                target.id,
                self._origin_square(game, combat, spell, proposal),
                self._diagonal_rule,
            )

    def _push(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        creature_id: CharacterId,
        origin: Square,
        diagonal_rule: str,
        max_feet: int = 10,
    ) -> None:
        """Push a failed saver directly away from the origin (C3d).

        Walk the straight squares from the creature's square directly away
        from the origin, up to ``max_feet`` under the ruleset's diagonal rule
        (thunderwave's 10 ft default; telekinesis's 30 ft), and land on the
        last open square before the first blocked one (out of bounds, wall,
        or occupied); a blocked first square means no push at all — the
        deterministic ruling for a case SRD 5.2 leaves to the table. The
        move is recorded as ``Moved`` and updates ``combat.positions``
        directly: it costs no movement and no action.
        """
        board = combat.board
        if creature_id not in combat.positions:
            return
        start = combat.positions[creature_id]
        step = Square(
            x=(start.x > origin.x) - (start.x < origin.x),
            y=(start.y > origin.y) - (start.y < origin.y),
        )
        if board is None or step == Square(x=0, y=0):
            return  # no map, or the creature stands on the origin itself
        destination = start
        feet = 0
        for count in range(1, max_feet // 5 + 1):
            candidate = Square(x=start.x + step.x * count, y=start.y + step.y * count)
            if (
                not board.in_bounds(candidate)
                or board.is_wall(candidate)
                or _square_occupant(combat, candidate) is not None
            ):
                break
            candidate_feet = distance_ft(start, candidate, diagonal_rule=diagonal_rule)
            if candidate_feet > max_feet:
                break
            destination, feet = candidate, candidate_feet
        if destination == start:
            return
        combat.positions[creature_id] = destination
        collector.record(
            Moved(character_id=creature_id, to_square=destination, feet=feet)
        )

    def _apply_condition_rider(
        self, game, combat, collector, actor, target, spell: SpellData
    ) -> None:
        """Land the spell's condition through the shared R4 rule.

        A target defeated by the damage is skipped (apply_condition refuses
        defeated targets, R4): the cast still resolves, the rider is silent.
        """
        if target.is_defeated():
            return
        try:
            condition_type = ConditionType(spell.condition)
        except ValueError as error:
            raise ValidationError(
                f"spell {spell.spell_id!r} names unknown condition "
                f"{spell.condition!r}"
            ) from error
        ability = _SAVE_ABILITY[spell.save_ability]
        applied = apply_condition(
            game,
            combat,
            collector,
            target.id,
            ActiveCondition(
                type=condition_type,
                source_id=actor.id,
                save_ability=ability,
                save_dc=self._dc(actor),
                rounds_remaining=spell.duration_rounds or None,
            ),
        )
        if not applied.valid:
            raise ValidationError(
                f"condition for {spell.spell_id!r} could not be applied: "
                f"{applied.reason}"
            )
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="condition",
            )
        )

    def _saving_throw(
        self,
        game,
        combat,
        target,
        ability: AbilityType,
        dc: int,
        modifier: int,
        *,
        damage_type: str = "",
        condition: str = "",
    ):
        """One save with effect modifiers plus bless (R9 9b) and the d20.

        Effect modifiers contribute roll mode, the rolled save penalty die,
        and a consumed save bonus die (rolled before the d20; the granting
        effect is removed). Bless's seeded 1d4 rides the same modifier.
        """
        modifiers = modifiers_for(combat, target.id)
        mode = save_roll_mode(
            modifiers,
            ability,
            damage_type=damage_type,
            condition=condition,
        )
        modifier += modifiers.save_bonus
        modifier -= roll_effect_dice(self._dice, modifiers.save_penalty_die)
        if modifiers.save_bonus_die[0]:
            modifier += roll_effect_dice(self._dice, modifiers.save_bonus_die)
            remove_effect_holding(combat, target.id, "save_bonus_die")
        # Bless (R9 9b): a blessed saver adds a seeded 1d4 to the roll.
        modifier += bless_d4_bonus(game, target.id, self._dice)
        return self._checks.saving_throw(modifier=modifier, dc=dc, mode=mode)

    def _target_save(
        self, game, combat, collector: EventCollector, actor, target, spell: SpellData
    ):
        """One target's saving throw against the spell DC; records the event.

        Shared by the condition effects: effect save modifiers apply and a
        blessed saver (R9 9b) adds a seeded 1d4 through ``bless_d4_bonus``.
        """
        ability = _SAVE_ABILITY[spell.save_ability]
        dc = self._dc(actor)
        check = self._saving_throw(
            game,
            combat,
            target,
            ability,
            dc,
            target.ability_scores.modifier(ability),
            damage_type=spell.damage_type,
            condition=spell.condition,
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
        return check

    def _save_condition(
        self, game, combat, collector, actor, target, spell: SpellData
    ) -> None:
        """A failed save lands the spell's condition (R9 9b, spec §5).

        The target saves against the spell DC (``SpellSaveResolved``); on a
        failure the condition is applied through the shared R4 rule,
        carrying the spell's save (ability + DC), so R4's end-of-turn
        recovery machinery rolls the SRD's repeat saves, plus the duration
        cap from ``duration_rounds``. A successful save applies nothing.
        """
        try:
            condition_type = ConditionType(spell.condition)
        except ValueError as error:
            raise ValidationError(
                f"spell {spell.spell_id!r} names unknown condition "
                f"{spell.condition!r}"
            ) from error
        ability = _SAVE_ABILITY[spell.save_ability]
        dc = self._dc(actor)
        check = self._target_save(game, combat, collector, actor, target, spell)
        if check.success:
            return
        applied = apply_condition(
            game,
            combat,
            collector,
            target.id,
            ActiveCondition(
                type=condition_type,
                source_id=actor.id,
                save_ability=ability,
                save_dc=dc,
                rounds_remaining=spell.duration_rounds or None,
            ),
        )
        if not applied.valid:
            # validate_turn and the target identity check rule out both
            # rejection causes before the slot is spent.
            raise ValidationError(
                f"condition for {spell.spell_id!r} could not be applied: "
                f"{applied.reason}"
            )
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="condition",
            )
        )

    def _staged_condition(
        self, game, combat, collector, actor, target, spell: SpellData
    ) -> None:
        """A failed initial save restrains and tracks (petrified-condition §6).

        The target saves against the spell DC using the shared save machinery
        (a blessed saver adds its seeded d4). On a success nothing happens;
        on a failure the spell's ``initial_condition`` is applied (with no
        save fields or duration cap — the tracker carries those) and a
        ``StagedCondition`` tracker is stored for the acting character's
        end-of-turn saves. Concentration starts as usual in ``resolve``.
        """
        try:
            condition_type = ConditionType(spell.condition)
            initial_type = ConditionType(spell.initial_condition)
        except ValueError as error:
            raise ValidationError(
                f"spell {spell.spell_id!r} names an unknown staged condition "
                f"({spell.condition!r}, {spell.initial_condition!r})"
            ) from error
        ability = _SAVE_ABILITY[spell.save_ability]
        dc = self._dc(actor)
        check = self._target_save(game, combat, collector, actor, target, spell)
        if check.success:
            return
        applied = apply_condition(
            game,
            combat,
            collector,
            target.id,
            ActiveCondition(type=initial_type, source_id=actor.id),
        )
        if not applied.valid:
            raise ValidationError(
                f"condition for {spell.spell_id!r} could not be applied: "
                f"{applied.reason}"
            )
        combat.staged_conditions[target.id] = StagedCondition(
            spell_id=spell.spell_id,
            caster_id=actor.id,
            condition=condition_type,
            initial_condition=initial_type,
            save_ability=ability,
            save_dc=dc,
            failures_to_commit=spell.stage_fail_threshold,
            successes_to_end=spell.stage_success_threshold,
        )
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=spell.spell_id,
                kind="condition",
            )
        )

    def _aoe_save_damage(
        self, game, combat, collector, actor, spell: SpellData, proposal, squares
    ) -> None:
        """One save + damage per living creature in the template squares."""
        for character_id in self._aoe_affected(game, combat, actor, squares):
            target = game.characters[character_id]
            self._resolve_save_on(
                game, combat, collector, actor, target, spell, proposal
            )

    def _aoe_save_buff(
        self, game, combat, collector, actor, spell: SpellData, proposal, squares
    ) -> None:
        """One save per living creature in the template squares (mobility §2.5).

        Each affected creature rolls the spell's save through the shared
        ``_target_save`` path; on a failure the spell's ``buff_kind`` effect
        is stored on that creature (concentration, duration as the row says)
        and ``SpellEffectApplied(kind="buff")`` is recorded. A successful
        save lands nothing.
        """
        for character_id in self._aoe_affected(game, combat, actor, squares):
            target = game.characters[character_id]
            check = self._target_save(
                game, combat, collector, actor, target, spell
            )
            if check.success:
                continue
            add_effect(
                combat,
                ActiveEffect(
                    spell_id=spell.spell_id,
                    caster_id=actor.id,
                    target_id=target.id,
                    kind=spell.buff_kind,
                    modifiers=effect_modifiers_for(spell.buff_kind),
                    concentration=True,
                ),
            )
            collector.record(
                SpellEffectApplied(
                    character_id=target.id,
                    spell_id=spell.spell_id,
                    kind="buff",
                )
            )

    def _auto_damage(
        self,
        game,
        combat,
        collector,
        actor,
        target,
        spell: SpellData,
        proposal,
        *,
        target_index: int = 0,
        targets: tuple[CharacterId, ...] = (),
        squares: tuple[Square, ...] | None = None,
    ) -> None:
        """No roll: the effect's dice hit the target deterministically."""
        # Shield window (reaction-economy §3.4): Magic Missile opens the
        # reaction before damage; taking shield negates this cast's damage
        # to the warded target.
        if (
            spell.spell_id == "magic_missile"
            and reaction_spell_available(
                self._ruleset, game, combat, target.id, "shield"
            )
            and self._open_spell_shield_window(
                combat,
                collector,
                actor_id=actor.id,
                target_id=target.id,
                proposal=proposal,
                targets=tuple(targets) or (target.id,),
                squares=squares,
                target_index=target_index,
                attack=None,
            )
        ):
            return
        self._apply_auto_damage(
            game, combat, collector, actor, target, spell, proposal
        )

    def _apply_auto_damage(
        self, game, combat, collector, actor, target, spell: SpellData, proposal
    ) -> None:
        """Roll and apply an auto-damage spell's dice (no shield window)."""
        count, size = self._damage_dice(spell, proposal.slot_level, actor)
        damage = max(
            0, self._dice.roll(count, size).total + spell.damage_bonus
        )
        apply_damage_and_drop(
            game,
            combat,
            collector,
            target,
            damage,
            dice=self._dice,
            damage_type=spell.damage_type,
        )

    def _counter_spell(
        self, game, combat, collector, actor, target, spell: SpellData, proposal
    ) -> None:
        """Counterspell's Constitution save and dissipation (reaction-economy §3.5).

        The countered caster makes a Constitution saving throw against the
        counterspeller's spell save DC. On a failure the spell dissipates
        with no effect: the suspension and its remaining counterspell
        triggers are cleared, and the countered cast's slot was never spent
        (it is spent only on resume). On a success the cast remains
        suspended for any further counterspeller, or resumes otherwise.
        """
        ability = AbilityType.CONSTITUTION
        dc = self._dc(actor)
        modifier = target.ability_scores.modifier(ability)
        check = self._saving_throw(
            game, combat, target, ability, dc, modifier
        )
        collector.record(
            SpellSaveResolved(
                character_id=target.id,
                spell_id="counterspell",
                ability="con",
                total=check.total,
                dc=check.dc,
                success=check.success,
            )
        )
        if check.success:
            return
        suspension = combat.suspended_resolution
        source_spell_id = getattr(proposal, "source_spell_id", "")
        if not source_spell_id and (
            isinstance(suspension, SuspendedSpellCast)
            and suspension.phase == "counterspell"
        ):
            source_spell_id = suspension.proposal.spell_id
        collector.record(
            SpellCountered(
                caster_id=target.id,
                spell_id=source_spell_id,
                counterspeller_id=actor.id,
            )
        )
        if (
            isinstance(suspension, SuspendedSpellCast)
            and suspension.phase == "counterspell"
        ):
            for trigger in suspension.triggers:
                combat.remove_reaction(trigger)
            combat.suspended_resolution = None

    def resume_spell_cast(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        suspension: SuspendedSpellCast,
        *,
        reaction_taken: bool,
    ) -> None:
        """Finish a spell cast paused by a counterspell or shield window."""
        spell = self._ruleset.spell(suspension.proposal.spell_id)
        actor = game.characters[suspension.proposal.actor_id]
        targets = list(suspension.targets)
        squares = suspension.squares
        if suspension.phase == "counterspell":
            self._finish_cast(
                game,
                combat,
                collector,
                actor,
                spell,
                suspension.proposal,
                targets,
                squares,
            )
            return
        if suspension.phase != "shield":
            return
        target_index = suspension.target_index
        target_id = suspension.attack_target
        if target_id is None and target_index < len(targets):
            target_id = targets[target_index]
        target = game.characters.get(target_id) if target_id is not None else None
        if suspension.attack is not None:
            if target is not None:
                final_ac = self._spell_attack_ac(combat, actor, target)
                if spell.effect == "weapon_attack":
                    self._finish_weapon_attack_spell(
                        game,
                        combat,
                        collector,
                        actor,
                        target,
                        spell,
                        suspension.proposal,
                        suspension.attack,
                        final_ac=final_ac,
                    )
                else:
                    self._finish_spell_attack(
                        game,
                        combat,
                        collector,
                        actor,
                        target,
                        spell,
                        suspension.proposal,
                        suspension.attack,
                        final_ac=final_ac,
                    )
        elif target is not None and not reaction_taken:
            # A taken shield skips Magic Missile's damage to the warded
            # target entirely; a declined/rejected one applies it normally.
            self._apply_auto_damage(
                game,
                combat,
                collector,
                actor,
                target,
                spell,
                suspension.proposal,
            )
        self._dispatch_cast(
            game,
            combat,
            collector,
            actor,
            spell,
            suspension.proposal,
            targets,
            squares,
            start_index=target_index + 1,
        )
        if combat.suspended_resolution is not None:
            return
        self._finish_concentration(
            game,
            combat,
            collector,
            actor,
            spell,
            suspension.proposal,
            targets,
        )

    def _identity_check(
        self, game: Game, combat: Combat, proposal: SpellCastProposal
    ) -> ValidationResult | None:
        """Target identity, independent of the board (attack.py's order).

        A nonexistent, self, dead, own-side, or hidden target is invalid with
        or without a grid. A dropped (dying) or stabilized combatant can
        still be targeted (R5): apply_damage_and_drop handles both.
        """
        target = game.characters.get(proposal.target_id)
        dying = target is not None and target.id in combat.dying
        stable = target is not None and target.has_condition(ConditionType.UNCONSCIOUS)
        if (
            target is None
            or target.id == proposal.actor_id
            or target.is_dead()
            or (target.is_defeated() and not dying and not stable)
        ):
            return ValidationResult.reject("invalid target", "invalid_target")
        if game.side_of(target.id) == game.side_of(proposal.actor_id):
            return ValidationResult.reject(
                "cannot target a member of your own side", "invalid_target"
            )
        # Charmed (R4): the charmed creature cannot target its charmer with
        # a harmful spell either (SRD 5.2). No source, no gate.
        charmed = find(game.characters[proposal.actor_id], ConditionType.CHARMED)
        if charmed is not None and charmed.source_id == proposal.target_id:
            return ValidationResult.reject(
                "you are charmed by the target", "invalid_target"
            )
        if proposal.target_id in combat.hidden:
            return ValidationResult.reject("target is hidden", "invalid_target")
        if proposal.target_id in combat.vanished:
            return ValidationResult.reject("invalid target", "invalid_target")
        return None

    def _aoe_geometry_check(
        self,
        game: Game,
        combat: Combat,
        spell: SpellData,
        proposal: SpellCastProposal,
    ) -> ValidationResult | None:
        """Origin and range checks for an area spell (R9 spec §5).

        The origin square is the proposal's ``origin`` when given, otherwise
        the caster's square for self-centered spells (``range_ft == 0``) and
        the target creature's square otherwise (fireball's point of aim).
        """
        board = combat.board
        if board is None:
            return ValidationResult.reject(
                "an area spell needs a battle map", "invalid_action"
            )
        if proposal.actor_id not in combat.positions:
            return ValidationResult.reject(
                "the caster is not part of this encounter", "invalid_target"
            )
        if proposal.origin is None and spell.range_ft > 0:
            if proposal.target_id is None:
                return ValidationResult.reject(
                    "the spell needs a target", "invalid_target"
                )
        if proposal.target_id is not None:
            identity = self._identity_check(game, combat, proposal)
            if identity is not None:
                return identity
            if proposal.target_id not in combat.positions:
                return ValidationResult.reject(
                    "target is not part of this encounter", "invalid_target"
                )
        origin = self._origin_square(game, combat, spell, proposal)
        if spell.aoe.startswith("cone") and proposal.direction not in CONE_DIRECTIONS:
            # Reject at validate time: template_squares would raise a
            # ValidationError inside resolve otherwise, crashing the turn
            # instead of rejecting the proposal (R9 review).
            return ValidationResult.reject(
                "a cone spell needs a direction in "
                f"{sorted(CONE_DIRECTIONS)}",
                "invalid_action",
            )
        if not board.in_bounds(origin):
            return ValidationResult.reject(
                "the spell's origin is outside the board", "invalid_target"
            )
        caster_square = combat.positions[proposal.actor_id]
        if (
            distance_ft(caster_square, origin, diagonal_rule=self._diagonal_rule)
            > spell.range_ft
        ):
            return ValidationResult.reject(
                "the spell's origin is out of range", "invalid_target"
            )
        if not line_of_sight(board, caster_square, origin):
            return ValidationResult.reject(
                "no line of effect to the spell's origin", "invalid_target"
            )
        return None

    def _origin_square(
        self, game: Game, combat: Combat, spell: SpellData, proposal: SpellCastProposal
    ) -> Square:
        """The square the AoE template radiates from (validated caller)."""
        if proposal.origin is not None:
            return proposal.origin
        if spell.range_ft == 0:
            return combat.positions[proposal.actor_id]
        target = game.characters.get(proposal.target_id)
        assert target is not None  # validate guaranteed a target here
        return combat.positions[target.id]

    def _aoe_squares(
        self, game: Game, combat: Combat, spell: SpellData, proposal: SpellCastProposal
    ) -> tuple[Square, ...]:
        """The template's affected squares (walls already excluded)."""
        origin = self._origin_square(game, combat, spell, proposal)
        anchor = origin
        if proposal.target_id is not None and proposal.target_id in combat.positions:
            anchor = combat.positions[proposal.target_id]
        return template_squares(
            combat.board, origin, spell.aoe, anchor, proposal.direction
        )

    def _aoe_affected(
        self, game: Game, combat: Combat, actor, squares: tuple[Square, ...]
    ) -> list[CharacterId]:
        """Living creatures standing in the template squares, roster order.

        The caster is excluded (SRD: creatures of the caster's choice in the
        area; the engine's deterministic reading spares the caster), as are
        the dead. Allies in the area are NOT spared: the engine's rule is
        deterministic (everyone but the caster saves); choosing targets is
        the proposing agent's concern. Dying creatures are still alive and
        take the save — apply_damage_and_drop turns their damage into
        automatic failures.
        """
        square_set = set(squares)
        return [
            character_id
            for character_id in (*game.party_ids, *game.enemy_ids)
            if character_id != actor.id
            and character_id in combat.positions
            and character_id not in combat.vanished
            and combat.positions[character_id] in square_set
            and not game.characters[character_id].is_dead()
        ]
