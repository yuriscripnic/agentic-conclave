"""AttackResolver — the engine's attack logic, moved verbatim (R3 spec §2)."""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.character.character import Character, CharacterClass
from domain.character.weapon import Weapon
from domain.combat.concentration import end_invisibility_on_action
from domain.combat.damage import apply_damage_and_drop
from domain.combat.state import Combat
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    AttackRequested,
    AttackResolved,
    SneakAttackApplied,
)
from domain.rules.actions.base import (
    ActionType,
    OpportunityAttackProposal,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.checks import CheckResolver
from domain.rules.conditions import (
    ConditionType,
    combine_modes,
    effects_for,
    find,
    row_for,
)
from domain.rules.conditions_sight import fear_source_in_sight
from domain.rules.defense import effective_ac
from domain.rules.dice import DiceRoller, RollMode
from domain.rules.effects import (
    attack_roll_mode,
    modifiers_for,
    protected_from_creature_type,
    roll_effect_dice,
    target_attack_roll_mode,
)
from domain.rules.progression import proficiency_bonus
from domain.rules.spells import bless_d4_bonus
from domain.space.board import CoverLevel
from domain.space.geometry import cover_between, distance_ft, line_of_sight
from domain.space.square import Square
from domain.world.game import Game


class AttackResolver:
    action_type = ActionType.ATTACK

    def __init__(self, dice: DiceRoller, diagonal_rule: str = "5_10_5") -> None:
        self._dice = dice
        self._diagonal_rule = diagonal_rule
        self._checks = CheckResolver(dice)

    def _target_square(self, combat, proposal) -> Square | None:
        """The square geometry is checked against.

        An opportunity attack interrupts the move, so a proposal carrying the
        mover's pre-move square is measured against that square; every other
        attack uses the target's current position.
        """
        if (
            isinstance(proposal, OpportunityAttackProposal)
            and proposal.provoking_square is not None
        ):
            return proposal.provoking_square
        return combat.positions.get(proposal.target_id)

    def validate(
        self, game, combat, proposal, reaction: bool = False
    ) -> ValidationResult:
        early = validate_turn(game, combat, proposal, reaction=reaction)
        if not early.valid:
            return early
        actor = game.characters.get(proposal.actor_id)
        if actor.equipped_weapon is None:
            return ValidationResult.reject("no weapon is equipped", "invalid_action")
        weapon = actor.equipped_weapon
        if proposal.weapon_id is not None and (
            proposal.weapon_id != actor.equipped_weapon.weapon_id
        ):
            return ValidationResult.reject(
                "requested weapon is not available", "invalid_action"
            )
        target = game.characters.get(proposal.target_id)
        dying = target is not None and target.id in combat.dying
        stable = (
            target is not None
            and target.has_condition(ConditionType.UNCONSCIOUS)
        )
        if (
            target is None
            or target.id == actor.id
            or target.is_dead()
            or (target.is_defeated() and not dying and not stable)
        ):
            # A dropped (dying) combatant and a stabilized one (0 hp, still
            # unconscious, tracker gone) are unconscious, not gone: both can
            # still be attacked (R5). A 0-hp target without the unconscious
            # condition was defeated off the drop path and is out of the
            # fight, and so is a corpse (the death path empties its tracker).
            return ValidationResult.reject("invalid target", "invalid_target")
        if game.side_of(target.id) == game.side_of(actor.id):
            return ValidationResult.reject(
                "cannot attack a member of your own side", "invalid_target"
            )
        # Charmed (R4): the charmed creature cannot attack its charmer
        # (SRD 5.2). A charmed condition without a source gates nothing.
        charmed = find(actor, ConditionType.CHARMED)
        if charmed is not None and charmed.source_id == proposal.target_id:
            return ValidationResult.reject(
                "you are charmed by the target", "invalid_target"
            )
        if proposal.target_id in combat.hidden:
            return ValidationResult.reject("target is hidden", "invalid_target")
        board = combat.board
        if board is None:
            return ValidationResult.ok()
        if target.id not in combat.positions:
            return ValidationResult.reject(
                "target is not part of this encounter", "invalid_target"
            )
        actor_square = combat.positions[actor.id]
        target_square = self._target_square(combat, proposal)
        assert target_square is not None  # target is positioned (checked above)
        if (
            distance_ft(actor_square, target_square, diagonal_rule=self._diagonal_rule)
            > weapon.range_ft
        ):
            return ValidationResult.reject("target is out of range", "out_of_range")
        if not line_of_sight(board, actor_square, target_square):
            return ValidationResult.reject(
                "no line of sight to target", "no_line_of_sight"
            )
        if cover_between(board, actor_square, target_square) is CoverLevel.TOTAL:
            return ValidationResult.reject("target has total cover", "total_cover")
        return ValidationResult.ok()

    def _attacker_mode(self, game, combat, actor, weapon=None) -> RollMode:
        """The attacker's conditions and effect modifiers on their attack rolls."""
        modifiers = modifiers_for(combat, actor.id)
        mode = attack_roll_mode(modifiers)
        if (
            weapon is not None
            and weapon.ability is AbilityType.STRENGTH
            and modifiers.strength_attack_disadvantage
        ):
            mode = combine_modes(mode, RollMode.DISADVANTAGE)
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
        return mode

    def _target_mode(
        self, combat, attacker_id, target, target_square: Square | None = None
    ) -> RollMode:
        """The target's conditions' effect on attacks against them.

        Adjacent (<= 5 ft) attacks against a prone/stunned/paralyzed target
        use the adjacency ADVANTAGE instead of the prone row's 5+ ft
        DISADVANTAGE; other conditions combine per the stacking rule.
        """
        adjacent = False
        board = combat.board
        if target_square is None:
            target_square = combat.positions.get(target.id)
        if (
            board is not None
            and attacker_id in combat.positions
            and target_square is not None
        ):
            adjacent = (
                distance_ft(
                    combat.positions[attacker_id],
                    target_square,
                    diagonal_rule=self._diagonal_rule,
                )
                <= 5
            )
        mode = target_attack_roll_mode(modifiers_for(combat, target.id))
        for condition in target.conditions:
            row = row_for(condition)
            if adjacent and row.attacks_within_5ft_advantage:
                mode = combine_modes(mode, RollMode.ADVANTAGE)
            else:
                mode = combine_modes(mode, row.attacks_against_you)
        return mode

    def _attack_mode(
        self, game, combat, proposal, target_square: Square | None = None
    ) -> RollMode:
        """Dodge/hidden selection, then attacker, then target conditions."""
        mode = (
            RollMode.DISADVANTAGE
            if proposal.target_id in combat.dodging
            else RollMode.NORMAL
        )
        actor = game.characters[proposal.actor_id]
        target = game.characters[proposal.target_id]
        mode = combine_modes(
            mode,
            self._attacker_mode(
                game, combat, actor, weapon=actor.equipped_weapon
            ),
        )
        mode = combine_modes(
            mode,
            self._target_mode(
                combat, actor.id, target, target_square=target_square
            ),
        )
        # protection_from_evil: listed creature types attack the warded target
        # with disadvantage (effect-modifier-layer design §5).
        if protected_from_creature_type(combat, target.id, actor.creature_type):
            mode = combine_modes(mode, RollMode.DISADVANTAGE)
        # Guiding bolt's illumination (deviation closure C3c): a target
        # illuminated by someone other than the attacker grants this attack
        # roll advantage, and the grant is consumed — only the next attack
        # benefits. The caster's own attack neither benefits nor consumes.
        granter = combat.illuminated.get(proposal.target_id)
        if granter is not None and granter != actor.id:
            mode = combine_modes(mode, RollMode.ADVANTAGE)
            del combat.illuminated[proposal.target_id]
        return mode

    def _auto_crit(
        self, combat, actor, target, weapon, target_square: Square | None = None
    ) -> bool:
        """Paralyzed-style auto-crit: adjacent (<= 5 ft) melee weapon attack."""
        board = combat.board
        if board is None:
            return False
        if actor.id not in combat.positions:
            return False
        if target_square is None:
            target_square = combat.positions.get(target.id)
        if target_square is None:
            return False
        distance = distance_ft(
            combat.positions[actor.id],
            target_square,
            diagonal_rule=self._diagonal_rule,
        )
        return (
            effects_for(target).attacks_within_5ft_auto_crit
            and distance <= 5
            and weapon.range_ft <= 5
        )

    def resolve(
        self, game, combat, proposal, collector, reaction: bool = False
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

        actor = game.characters[proposal.actor_id]
        target = game.characters[proposal.target_id]
        weapon = actor.equipped_weapon
        if weapon is None:  # pragma: no cover - validate guarantees a weapon
            return ValidationResult.reject("no weapon is equipped", "invalid_action")

        collector.record(
            AttackRequested(
                attacker_id=actor.id, target_id=target.id, weapon_id=weapon.weapon_id
            )
        )
        attack_bonus = (
            actor.ability_scores.modifier(weapon.ability)
            + proficiency_bonus(actor.level)
            + modifiers_for(combat, actor.id).attack_bonus
        )
        # Cover bumps add to the effective AC (the armor-adjusted base).
        target_ac = effective_ac(
            target,
            modifiers=modifiers_for(combat, target.id),
        )
        target_square = self._target_square(combat, proposal)
        if combat.board is not None and target_square is not None:
            cover = cover_between(
                combat.board,
                combat.positions[actor.id],
                target_square,
            )
            if cover is CoverLevel.HALF:
                target_ac += 2
            elif cover is CoverLevel.THREE_QUARTERS:
                target_ac += 5
        mode = self._attack_mode(
            game, combat, proposal, target_square=target_square
        )
        # The mode is computed once and reused for the Extra Attack repeats:
        # the attacker's and target's conditions persist across the attacks
        # within one action, and reusing it keeps the set simple. An
        # opportunity attack is one attack (SRD 5.2): Extra Attack applies to
        # the Attack action only, never to the reaction.
        attacks = 1 if reaction else 1 + self._extra_attack_count(actor)
        for index in range(attacks):
            if index > 0 and target.is_dead():
                # A dead target is out; a dying or stabilized one (0 hp,
                # unconscious) can still be attacked (pre-ruled, R8 spec §3).
                break
            self._resolve_single_attack(
                game,
                combat,
                collector,
                actor,
                target,
                weapon,
                attack_bonus=attack_bonus,
                target_ac=target_ac,
                mode=mode,
                consume_action=index == 0,
                target_square=target_square,
                reaction=reaction,
            )
        return result

    def _extra_attack_count(self, actor: Character) -> int:
        """Fighter Extra Attack (R8): 1 repeat at 5th, a second at 17th.

        The count is the number of repeats after the first attack: 0 below
        5th, 1 at 5th-16th (attacks twice), 2 at 17th+ (attacks three times).
        The caller loops `range(count)` calling the single-attack resolver
        directly, so the repeats are never chained.
        """
        if (
            actor.character_class is not CharacterClass.FIGHTER
            or actor.level < 5
        ):
            return 0
        return 2 if actor.level >= 17 else 1

    def _sneak_attack(
        self, actor: Character, collector: EventCollector, mode: RollMode
    ) -> int:
        """Rogue sneak attack dice on an advantage-mode hit (R8 spec §3).

        The ruling pins the mode at roll time: only a hit whose roll mode was
        ADVANTAGE earns the dice, and they are not doubled on a critical (the
        crit doubling covers the weapon's dice only). The caller must add the
        returned amount into its DamageApplied.
        """
        if (
            actor.character_class is not CharacterClass.ROGUE
            or mode is not RollMode.ADVANTAGE
        ):
            return 0
        dice = -(-actor.level // 2)  # ceil(level / 2)
        amount = self._dice.roll(dice, 6).total
        collector.record(
            SneakAttackApplied(character_id=actor.id, dice=dice, amount=amount)
        )
        return amount

    def _resolve_single_attack(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor: Character,
        target: Character,
        weapon: Weapon,
        attack_bonus: int,
        target_ac: int,
        mode: RollMode,
        consume_action: bool,
        target_square: Square | None = None,
        reaction: bool = False,
    ) -> None:
        """One attack roll plus its damage and drop/death paths."""
        modifiers = modifiers_for(combat, actor.id)
        recorded_bonus = attack_bonus
        if self._auto_crit(
            combat, actor, target, weapon, target_square=target_square
        ):
            # No d20 is consumed: the auto-crit is deterministic (R4 spec).
            natural, total, hit, is_critical = 0, 0, True, True
        else:
            # Bless (R9 9b): a blessed attacker adds a seeded 1d4 to the
            # attack roll — never to the damage below. The die is consumed
            # before the d20 and rides the recorded attack bonus. An effect
            # penalty die (bane) is subtracted on the same roll.
            recorded_bonus = attack_bonus + bless_d4_bonus(game, actor.id, self._dice)
            recorded_bonus -= roll_effect_dice(
                self._dice, modifiers.attack_roll_penalty_die
            )
            roll = self._checks.attack_roll(recorded_bonus, target_ac, mode=mode)
            natural = roll.roll
            total = roll.total
            hit = roll.hit
            is_critical = roll.is_critical
        collector.record(
            AttackResolved(
                attacker_id=actor.id,
                target_id=target.id,
                roll=natural,
                attack_bonus=recorded_bonus,
                total=total,
                target_ac=target_ac,
                hit=hit,
                critical=is_critical,
            )
        )
        # invisibility ends for its target after the attack roll (design §5).
        end_invisibility_on_action(game, combat, collector, actor)
        if consume_action:
            if reaction:
                combat.spend_reaction(actor.id)
            else:
                combat.economy.use(ActionType.ATTACK)
        if not hit:
            return

        die_count = (
            weapon.damage_die_count * 2 if is_critical else weapon.damage_die_count
        )
        sneak = self._sneak_attack(actor, collector, mode)
        damage = max(
            0,
            self._dice.roll(
                die_count,
                weapon.damage_die_size,
                modifier=actor.ability_scores.modifier(weapon.ability),
            ).total
            + sneak
            + modifiers.damage_bonus
            + roll_effect_dice(self._dice, modifiers.damage_dice_bonus),
        )
        # The R5 drop/death paths live in one shared helper that spell
        # damage (R9) also uses, so both sources walk the same branches;
        # the roller rides along for the R9 concentration save.
        apply_damage_and_drop(
            game,
            combat,
            collector,
            target,
            damage,
            is_critical=is_critical,
            dice=self._dice,
            damage_type=weapon.damage_type,
        )
