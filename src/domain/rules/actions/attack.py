"""AttackResolver — the engine's attack logic, moved verbatim (R3 spec §2)."""

from __future__ import annotations

from domain.character.abilities import AbilityType
from domain.character.character import Character, CharacterClass
from domain.character.weapon import Weapon
from domain.combat.concentration import end_invisibility_on_action
from domain.combat.damage import apply_damage_and_drop
from domain.combat.state import (
    ActiveEffect,
    Combat,
    ReactionSpellTrigger,
    SuspendedAttackRoll,
    SuspendedWeaponAttack,
)
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    AttackRequested,
    AttackResolved,
    ReactionSpellTriggered,
    SneakAttackApplied,
    SpellEffectApplied,
    SpellSaveResolved,
)
from domain.rules.actions.base import (
    ActionType,
    AttackProposal,
    OpportunityAttackProposal,
    ValidationResult,
)
from domain.rules.actions.protocol import validate_turn
from domain.rules.actions.reaction_spells import reaction_spell_available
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
    FIRE_SHIELD_RETALIATION_TYPE,
    attack_roll_mode,
    effects_of_kind,
    modifiers_for,
    protected_from_creature_type,
    remove_effect_entry,
    remove_effect_holding,
    roll_effect_dice,
    save_roll_mode,
    target_attack_roll_mode,
)
from domain.rules.progression import proficiency_bonus
from domain.rules.ruleset import Ruleset
from domain.rules.spells import bless_d4_bonus
from domain.space.board import CoverLevel
from domain.space.geometry import cover_between, distance_ft, line_of_sight
from domain.space.square import Square
from domain.world.game import Game


def sanctuary_blocks_attack(
    dice: DiceRoller,
    checks: CheckResolver,
    game: Game,
    combat: Combat,
    collector: EventCollector,
    attacker: Character,
    target: Character,
) -> bool:
    """Sanctuary ward check before an attack roll (design §5).

    An attacker targeting the warded creature makes a Wisdom saving throw
    against the sanctuary caster's spell DC (stored on the active effect at
    cast time). A successful save lets the attack roll proceed; a failure
    loses the attack and records ``SpellEffectApplied(kind="sanctuary_blocked")``.
    Any saving-throw modifiers on the attacker apply, like any other save.
    """
    effects = effects_of_kind(combat, target.id, "sanctuary")
    if not effects:
        return False
    effect = effects[0]
    dc = effect.save_dc
    if dc <= 0:
        return False
    modifiers = modifiers_for(combat, attacker.id)
    mode = save_roll_mode(modifiers, AbilityType.WISDOM)
    modifier = attacker.ability_scores.modifier(AbilityType.WISDOM)
    modifier += modifiers.save_bonus
    modifier -= roll_effect_dice(dice, modifiers.save_penalty_die)
    if modifiers.save_bonus_die[0]:
        modifier += roll_effect_dice(dice, modifiers.save_bonus_die)
        remove_effect_holding(combat, attacker.id, "save_bonus_die")
    modifier += bless_d4_bonus(game, attacker.id, dice)
    check = checks.saving_throw(modifier=modifier, dc=dc, mode=mode)
    collector.record(
        SpellSaveResolved(
            character_id=attacker.id,
            spell_id=effect.spell_id,
            ability="wis",
            total=check.total,
            dc=dc,
            success=check.success,
        )
    )
    if check.success:
        return False
    collector.record(
        SpellEffectApplied(
            character_id=target.id,
            spell_id=effect.spell_id,
            kind="sanctuary_blocked",
        )
    )
    return True


def consume_mirror_image_hit(
    dice: DiceRoller, combat: Combat, target: Character
) -> ActiveEffect | None:
    """Resolve a hit against a mirror_image ward (design §5).

    Rolls one d6 per remaining duplicate; if any rolls 3 or higher, one
    duplicate is destroyed and the hit is redirected (the function returns
    the effect; the caller records the event and turns the hit into a miss).
    The effect ends when the last duplicate is destroyed.
    """
    effects = effects_of_kind(combat, target.id, "mirror_image")
    if not effects:
        return None
    effect = effects[0]
    if effect.value <= 0:
        remove_effect_entry(combat, target.id, effect)
        return None
    rolls = [dice.roll(1, 6).total for _ in range(effect.value)]
    if not any(value >= 3 for value in rolls):
        return None
    effect.value -= 1
    if effect.value <= 0:
        remove_effect_entry(combat, target.id, effect)
    return effect


def _within_five_feet(
    combat: Combat,
    actor_id,
    target_id,
    *,
    diagonal_rule: str = "5_10_5",
    target_square: Square | None = None,
) -> bool:
    """True when the two combatants are within 5 ft (no board: melee range)."""
    if combat.board is None:
        return True
    actor_square = combat.positions.get(actor_id)
    other_square = (
        target_square
        if target_square is not None
        else combat.positions.get(target_id)
    )
    if actor_square is None or other_square is None:
        return False
    return (
        distance_ft(
            actor_square, other_square, diagonal_rule=diagonal_rule
        )
        <= 5
    )


def retaliate_fire_shield(
    dice: DiceRoller,
    game: Game,
    combat: Combat,
    collector: EventCollector,
    actor: Character,
    target: Character,
    weapon: Weapon,
    *,
    diagonal_rule: str = "5_10_5",
    target_square: Square | None = None,
) -> None:
    """Melee hit within 5 ft on a fire_shield bearer burns the attacker.

    Shared by the weapon-attack resolver and the True Strike weapon-attack
    spell path: only melee weapon attacks (range <= 5 ft) at 5 ft or less
    trigger the shield (design §5); a non-board fight treats a melee-range
    weapon as within reach. The retaliation is 2d8 of the other type, seeded.
    An opportunity attack measures against the mover's pre-move square via
    ``target_square``.
    """
    if weapon.range_ft > 5:
        return
    if not _within_five_feet(
        combat,
        actor.id,
        target.id,
        diagonal_rule=diagonal_rule,
        target_square=target_square,
    ):
        return
    for effect in effects_of_kind(combat, target.id, "fire_shield"):
        retaliation_type = FIRE_SHIELD_RETALIATION_TYPE.get(effect.choice)
        if retaliation_type is None:
            continue
        amount = dice.roll(2, 8).total
        collector.record(
            SpellEffectApplied(
                character_id=target.id,
                spell_id=effect.spell_id,
                kind="fire_shield_retaliated",
            )
        )
        apply_damage_and_drop(
            game,
            combat,
            collector,
            actor,
            amount,
            dice=dice,
            damage_type=retaliation_type,
        )


class AttackResolver:
    action_type = ActionType.ATTACK

    def __init__(
        self,
        dice: DiceRoller,
        diagonal_rule: str = "5_10_5",
        ruleset: Ruleset | None = None,
    ) -> None:
        self._dice = dice
        self._diagonal_rule = diagonal_rule
        self._ruleset = ruleset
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
        if proposal.actor_id in combat.vanished or proposal.target_id in combat.vanished:
            # Ethereal creatures neither attack nor can be attacked (row 36).
            return ValidationResult.reject("invalid target", "invalid_target")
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
            > max(weapon.range_ft, weapon.reach_ft)
        ):
            return ValidationResult.reject("target is out of range", "out_of_range")
        if not line_of_sight(board, actor_square, target_square):
            return ValidationResult.reject(
                "no line of sight to target", "no_line_of_sight"
            )
        if cover_between(board, actor_square, target_square) is CoverLevel.TOTAL:
            return ValidationResult.reject("target has total cover", "total_cover")
        return ValidationResult.ok()

    def _attacker_mode(self, game, combat, actor, weapon) -> RollMode:
        """The attacker's conditions and effect modifiers on their attack rolls."""
        modifiers = modifiers_for(combat, actor.id)
        mode = attack_roll_mode(modifiers)
        if (
            weapon.ability is AbilityType.STRENGTH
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
            if index > 0 and (target.is_dead() or actor.is_defeated()):
                # A dead target is out; a dying or stabilized one (0 hp,
                # unconscious) can still be attacked (pre-ruled, R8 spec §3).
                # An attacker downed mid-action (e.g. fire_shield retaliation)
                # does not swing again.
                break
            # Sanctuary (design §5): a failed Wisdom save loses the attack
            # before its roll; the action (or reaction) is still consumed.
            if sanctuary_blocks_attack(
                self._dice, self._checks, game, combat, collector, actor, target
            ):
                if index == 0:
                    if reaction:
                        combat.spend_reaction(actor.id)
                    else:
                        combat.economy.use(ActionType.ATTACK)
                break
            self._resolve_single_attack(
                game,
                combat,
                collector,
                actor,
                target,
                weapon,
                proposal=proposal,
                attack_bonus=attack_bonus,
                target_ac=target_ac,
                mode=mode,
                consume_action=index == 0,
                target_square=target_square,
                reaction=reaction,
                attacks_remaining=attacks - index - 1,
            )
            if combat.suspended_resolution is not None:
                break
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

    def _shield_window_eligible(
        self, game: Game, combat: Combat, target: Character
    ) -> bool:
        """True when the target can answer a hit with shield (§3.4)."""
        return reaction_spell_available(
            self._ruleset, game, combat, target.id, "shield"
        )

    def _final_target_ac(
        self,
        combat: Combat,
        actor: Character,
        target: Character,
        target_square: Square | None,
    ) -> int:
        """AC read at resume time: the target's current AC plus cover."""
        target_ac = effective_ac(
            target, modifiers=modifiers_for(combat, target.id)
        )
        if combat.board is not None and target_square is not None:
            cover = cover_between(
                combat.board, combat.positions[actor.id], target_square
            )
            if cover is CoverLevel.HALF:
                target_ac += 2
            elif cover is CoverLevel.THREE_QUARTERS:
                target_ac += 5
        return target_ac

    def _resolve_single_attack(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor: Character,
        target: Character,
        weapon: Weapon,
        *,
        proposal: AttackProposal,
        attack_bonus: int,
        target_ac: int,
        mode: RollMode,
        consume_action: bool,
        target_square: Square | None = None,
        reaction: bool = False,
        attacks_remaining: int = 0,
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
        snapshot = SuspendedAttackRoll(
            roll=natural,
            recorded_bonus=recorded_bonus,
            total=total,
            target_ac=target_ac,
            critical=is_critical,
            mode=mode,
        )
        # Shield (reaction-economy §3.4): a provisional hit against a
        # shield-eligible target opens the reaction window before mirror
        # image, AttackResolved, and damage. The action/reaction is already
        # spent; Extra Attack repeats are recorded on the suspension. No
        # nested window is opened while another resolution is suspended: the
        # nested attack proceeds without offering its own window and the
        # outer suspension stays intact.
        if (
            combat.suspended_resolution is None
            and hit
            and self._shield_window_eligible(game, combat, target)
        ):
            if consume_action:
                if reaction:
                    combat.spend_reaction(actor.id)
                else:
                    combat.economy.use(ActionType.ATTACK)
            trigger = ReactionSpellTrigger(
                actor_id=target.id,
                spell_id="shield",
                source_id=actor.id,
            )
            combat.raise_reaction(trigger)
            collector.record(
                ReactionSpellTriggered(
                    actor_id=target.id,
                    spell_id="shield",
                    source_id=actor.id,
                )
            )
            combat.suspended_resolution = SuspendedWeaponAttack(
                proposal=proposal,
                attack_bonus=attack_bonus,
                roll=snapshot,
                target_square=target_square,
                attacks_remaining=attacks_remaining,
                trigger=trigger,
            )
            return
        self._finish_attack_from_snapshot(
            game,
            combat,
            collector,
            actor,
            target,
            weapon,
            snapshot,
            final_ac=target_ac,
            target_square=target_square,
            consume_action=consume_action,
            reaction=reaction,
        )

    def _finish_attack_from_snapshot(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor: Character,
        target: Character,
        weapon: Weapon,
        snapshot: SuspendedAttackRoll,
        *,
        final_ac: int,
        target_square: Square | None,
        consume_action: bool,
        reaction: bool,
    ) -> None:
        """Record AttackResolved and apply damage/drop paths from a snapshot.

        ``final_ac`` is the AC the hit is judged against: the snapshot AC on
        a normal path, or the re-read ``effective_ac`` + cover after a
        reaction window. No d20 is rolled here.
        """
        hit = snapshot.critical or (
            snapshot.roll != 1 and snapshot.total >= final_ac
        )
        is_critical = snapshot.critical
        # Mirror image (design §5): a hit against the warded target rolls a
        # d6 per remaining duplicate after the attack roll and before any
        # damage dice; a 3+ redirects the hit to a duplicate (a miss), even
        # on a critical or auto-crit hit.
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
        # invisibility ends for its target after the attack roll (design §5).
        end_invisibility_on_action(game, combat, collector, actor)
        if consume_action:
            if reaction:
                combat.spend_reaction(actor.id)
            else:
                combat.economy.use(ActionType.ATTACK)
        if not hit:
            return
        self._apply_weapon_damage(
            game,
            combat,
            collector,
            actor,
            target,
            weapon,
            is_critical=is_critical,
            mode=snapshot.mode,
            target_square=target_square,
        )

    def _apply_weapon_damage(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor: Character,
        target: Character,
        weapon: Weapon,
        *,
        is_critical: bool,
        mode: RollMode,
        target_square: Square | None,
    ) -> None:
        """Roll weapon damage, apply the drop path, and fire shield."""
        modifiers = modifiers_for(combat, actor.id)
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
        retaliate_fire_shield(
            self._dice,
            game,
            combat,
            collector,
            actor,
            target,
            weapon,
            diagonal_rule=self._diagonal_rule,
            target_square=target_square,
        )

    def resume_weapon_attack(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        suspension: SuspendedWeaponAttack,
    ) -> None:
        """Finish a weapon attack paused by a shield window (§2.2).

        The AC is re-read from ``effective_ac`` + cover (shield's +5 applies
        to the triggering attack); the snapshot's d20 is reused with no new
        roll. A natural 20/critical always hits and a natural 1 always
        misses. Any Extra Attack repeats then continue normally.
        """
        proposal = suspension.proposal
        actor = game.characters.get(proposal.actor_id)
        target = game.characters.get(proposal.target_id)
        if actor is None or target is None:
            return
        weapon = actor.equipped_weapon
        if weapon is None:
            return
        final_ac = self._final_target_ac(
            combat, actor, target, suspension.target_square
        )
        self._finish_attack_from_snapshot(
            game,
            combat,
            collector,
            actor,
            target,
            weapon,
            suspension.roll,
            final_ac=final_ac,
            target_square=suspension.target_square,
            consume_action=False,
            reaction=False,
        )
        remaining = suspension.attacks_remaining
        if remaining <= 0:
            return
        reaction = proposal.action_type in (
            ActionType.OPPORTUNITY_ATTACK,
            ActionType.READIED_ATTACK,
        )
        for offset in range(remaining):
            if combat.suspended_resolution is not None:
                break
            if target.is_dead() or actor.is_defeated():
                break
            target_ac = self._final_target_ac(
                combat, actor, target, suspension.target_square
            )
            self._resolve_single_attack(
                game,
                combat,
                collector,
                actor,
                target,
                weapon,
                proposal=proposal,
                attack_bonus=suspension.attack_bonus,
                target_ac=target_ac,
                mode=suspension.roll.mode,
                consume_action=False,
                target_square=suspension.target_square,
                reaction=reaction,
                attacks_remaining=remaining - offset - 1,
            )
