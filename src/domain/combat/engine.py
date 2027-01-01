"""Deterministic combat engine — validates proposals, resolves attacks, emits events."""

from __future__ import annotations

from collections.abc import Sequence

from domain.character.character import Character
from domain.combat.concentration import remove_effect_conditions
from domain.combat.conditions import apply_condition
from domain.combat.death import confirm_death
from domain.combat.healing import heal_and_wake
from domain.combat.state import (
    Combat,
    CombatStatus,
    OpportunityAttackTrigger,
    ReactionSpellTrigger,
    ReactionTrigger,
    ReadiedActionTrigger,
    StagedCondition,
    SuspendedSpellCast,
    SuspendedWeaponAttack,
    roll_initiative,
)
from domain.common.errors import ValidationError
from domain.common.ids import CharacterId
from domain.events.collector import EventCollector
from domain.events.events import (
    ActionRejected,
    BlinkReturned,
    BlinkRolled,
    CombatEnded,
    CombatStarted,
    ConditionRemoved,
    DeathSaveResolved,
    InitiativeRolled,
    OpportunityAttackDeclined,
    ReactionSpellDeclined,
    ReactionSpellTriggered,
    ReadiedActionDeclined,
    RecoverySaveRequested,
    RecoverySaveResolved,
    SpellEffectApplied,
    Stabilized,
    TurnEnded,
    TurnStarted,
)
from domain.rules.actions import (
    ActionEconomy,
    ActionResolver,
    ActionType,
    AttackProposal,
    AttackResolver,
    BreathWeaponProposal,
    BreathWeaponResolver,
    DashResolver,
    DisengageResolver,
    DodgeResolver,
    GenericActionProposal,
    HelpResolver,
    HideResolver,
    MoveProposal,
    MoveResolver,
    OpportunityAttackProposal,
    ReactionSpellProposal,
    ReadiedAttackProposal,
    ReadyResolver,
    SpellCastProposal,
    SpellCastResolver,
    UnequipArmorResolver,
    UseItemResolver,
    ValidationResult,
)
from domain.rules.actions.checks_actions import (
    AbilityCheckResolver,
    SavingThrowResolver,
    SearchResolver,
)
from domain.rules.actions.contests import (
    EscapeResolver,
    GrappleResolver,
    ShoveResolver,
)
from domain.rules.actions.reaction_spells import (
    reaction_spell_available,
    within_spell_range,
)
from domain.rules.actions.stabilize import StabilizeResolver
from domain.rules.checks import CheckResolver
from domain.rules.conditions import (
    ActiveCondition,
    ConditionType,
    effects_for,
    find,
)
from domain.rules.dice import DiceRoller, RollMode
from domain.rules.effects import (
    effects_of_kind,
    expire_turn_start_effects,
    modifiers_for,
    remove_effect_entry,
    tick_duration_effects,
)
from domain.rules.mobility import blink_return_square, effective_speed_ft
from domain.rules.ruleset import Ruleset
from domain.rules.spells import bless_d4_bonus
from domain.space.board import Board, Spawns
from domain.space.square import Square
from domain.world.game import Game

#: The only reasons a condition may be removed under (R4 spec §5).
CONDITION_REMOVAL_REASONS = frozenset({"removed", "recovered", "defeated"})

#: Feather fall's SRD 5.2 range (60 feet).
_FEATHER_FALL_RANGE_FT = 60


def _positions_for(
    game: Game,
    board: Board | None,
    spawns: Spawns | None,
    participant_ids: Sequence[CharacterId],
) -> dict[CharacterId, Square]:
    """Positions for a fight: empty without a board, assigned from spawns otherwise."""
    if board is None:
        return {}
    if spawns is None:
        raise ValidationError("a board requires spawn squares")
    return _assign_positions(game, board, spawns, participant_ids)


def _assign_positions(
    game: Game,
    board: Board,
    spawns: Spawns,
    participant_ids: Sequence[CharacterId],
) -> dict[CharacterId, Square]:
    """Spawn squares are content: assign in list order, reject any gap or clash.

    Capacity is checked against the participants actually taking part in the
    fight (spec §4), not the whole game roster: a campaign may hold members who
    are absent from this encounter.
    """
    participants = set(participant_ids)
    party = [cid for cid in game.party_ids if cid in participants]
    enemies = [cid for cid in game.enemy_ids if cid in participants]
    if len(party) + len(enemies) != len(participants):
        raise ValidationError("every participant must be on the party or enemy roster")
    if len(party) > len(spawns.party) or len(enemies) > len(spawns.enemies):
        raise ValidationError("not enough spawn squares for every participant")
    positions: dict[CharacterId, Square] = {}
    for character_id, square in zip(party, spawns.party, strict=False):
        positions[character_id] = square
    for character_id, square in zip(enemies, spawns.enemies, strict=False):
        positions[character_id] = square
    if len(set(positions.values())) != len(positions):
        raise ValidationError("spawn squares must be distinct")
    for square in positions.values():
        if not board.in_bounds(square) or board.is_wall(square):
            raise ValidationError(f"spawn square {square} is not a standing square")
    return positions


class CombatEngine:
    def __init__(
        self,
        dice: DiceRoller,
        diagonal_rule: str = "5_10_5",
        ruleset: Ruleset | None = None,
    ) -> None:
        self._dice = dice
        self._checks = CheckResolver(dice)
        self._diagonal_rule = diagonal_rule
        self._ruleset = ruleset
        self._resolvers: dict[ActionType, ActionResolver] = {}
        self._register(
            AttackResolver(
                dice, diagonal_rule=diagonal_rule, ruleset=ruleset
            )
        )
        # Opportunity attack (reaction-economy Task 1): no new resolver class;
        # the same AttackResolver instance handles it (design spec §2.2).
        self._resolvers[ActionType.OPPORTUNITY_ATTACK] = self._resolvers[
            ActionType.ATTACK
        ]
        # Readied weapon attack (reaction-economy §4.3): same resolver and
        # reaction path as the opportunity attack.
        self._resolvers[ActionType.READIED_ATTACK] = self._resolvers[
            ActionType.ATTACK
        ]
        # Spellcasting (R9) needs rules data (spells, classes, slot tables),
        # so the engine accepts the Ruleset port; None leaves cast_spell
        # rejected as invalid_action until a caller wires a ruleset in.
        self._register(
            SpellCastResolver(dice, ruleset=ruleset, diagonal_rule=diagonal_rule)
        )
        self._register(DashResolver())
        self._register(DodgeResolver())
        self._register(DisengageResolver())
        # Grid movement (Bridge design §3): a move spends the turn's movement
        # budget, never the action pool; the resolver owns occupancy, bounds,
        # walls, and cost.
        self._register(MoveResolver(diagonal_rule=diagonal_rule))
        self._register(HelpResolver(diagonal_rule=diagonal_rule))
        self._register(HideResolver(dice))
        self._register(ReadyResolver())
        self._register(UseItemResolver())
        self._register(UnequipArmorResolver())
        self._register(AbilityCheckResolver(dice))
        self._register(SavingThrowResolver(dice))
        self._register(SearchResolver(dice))
        self._register(StabilizeResolver(dice, diagonal_rule=diagonal_rule))
        self._register(GrappleResolver(dice, diagonal_rule=diagonal_rule))
        self._register(ShoveResolver(dice, diagonal_rule=diagonal_rule))
        self._register(EscapeResolver(dice))
        # Effect-modifier layer Task 5: the dragons_breath granted action.
        self._register(BreathWeaponResolver(dice, diagonal_rule=diagonal_rule))

    def _register(self, resolver: ActionResolver) -> None:
        key = resolver.action_type
        existing = self._resolvers.get(key)
        if existing is not None and existing is not resolver:
            raise ValidationError(f"duplicate resolver for {key}")
        self._resolvers[key] = resolver

    def _resolver_for(
        self,
        proposal: AttackProposal
        | MoveProposal
        | SpellCastProposal
        | BreathWeaponProposal
        | GenericActionProposal,
    ) -> ActionResolver:
        resolver = self._resolvers.get(proposal.action_type)
        if resolver is None:
            raise ValidationError(
                f"no resolver registered for {proposal.action_type}"
            )
        return resolver

    def validate(
        self,
        game: Game,
        combat: Combat,
        proposal: AttackProposal
        | MoveProposal
        | SpellCastProposal
        | BreathWeaponProposal
        | GenericActionProposal,
    ) -> ValidationResult:
        resolver = self._resolver_for(proposal)
        if (
            proposal.action_type
            in (ActionType.OPPORTUNITY_ATTACK, ActionType.READIED_ATTACK)
            and isinstance(resolver, AttackResolver)
        ):
            return resolver.validate(game, combat, proposal, reaction=True)
        if isinstance(proposal, ReactionSpellProposal) and isinstance(
            resolver, SpellCastResolver
        ):
            return resolver.validate(game, combat, proposal, reaction=True)
        return resolver.validate(game, combat, proposal)

    def resolve(
        self,
        game: Game,
        combat: Combat,
        proposal: AttackProposal
        | MoveProposal
        | SpellCastProposal
        | BreathWeaponProposal
        | GenericActionProposal,
        collector: EventCollector,
    ) -> ValidationResult:
        resolver = self._resolver_for(proposal)
        if (
            proposal.action_type
            in (ActionType.OPPORTUNITY_ATTACK, ActionType.READIED_ATTACK)
            and isinstance(resolver, AttackResolver)
        ):
            result = resolver.resolve(
                game, combat, proposal, collector, reaction=True
            )
            if result.valid and proposal.action_type is ActionType.READIED_ATTACK:
                # Answering a readied trigger consumes the held mark on a
                # valid resolution; a rejected one leaves it held (§4.3).
                combat.readied.pop(proposal.actor_id, None)
            return result
        if isinstance(proposal, ReactionSpellProposal) and isinstance(
            resolver, SpellCastResolver
        ):
            return resolver.resolve(
                game, combat, proposal, collector, reaction=True
            )
        return resolver.resolve(game, combat, proposal, collector)

    def start(
        self,
        game: Game,
        participant_ids: Sequence[CharacterId],
        collector: EventCollector,
        board: Board | None = None,
        spawns: Spawns | None = None,
    ) -> Combat:
        entries = roll_initiative(self._dice, game.characters, participant_ids)
        for entry in entries:
            collector.record(
                InitiativeRolled(character_id=entry.character_id, total=entry.total)
            )
        first = entries[0].character_id
        combat = Combat(
            entries=entries,
            economy=ActionEconomy(movement_budget_ft=game.characters[first].speed_ft),
            board=board,
            positions=_positions_for(game, board, spawns, participant_ids),
        )
        collector.record(
            CombatStarted(
                participant_ids=tuple(participant_ids),
                round_number=combat.round_number,
            )
        )
        collector.record(TurnStarted(round_number=combat.round_number, actor_id=first))
        return combat

    def _dead_ids(self, game: Game, combat: Combat) -> set[CharacterId]:
        """CharacterIds confirmed dead in this fight (R5).

        Dead characters leave ``combat.dying`` when they die, so the set is
        both the trackers that already have 3 failures and every character the
        rules engine marked dead (e.g. killed outright by massive damage).
        """
        dead = {
            cid
            for cid, tracker in combat.dying.items()
            if tracker.failures >= 3
        }
        for cid, character in game.characters.items():
            if character.is_dead():
                dead.add(cid)
            elif (
                character.is_defeated()
                and cid not in combat.dying
                and not character.has_condition(ConditionType.UNCONSCIOUS)
            ):
                # Defeated off the drop path: out of the fight (R5 drop rule).
                dead.add(cid)
        return dead

    def _side_wiped(
        self, game: Game, combat: Combat, side_ids: Sequence[CharacterId]
    ) -> bool:
        """True when every member of the side is out of the fight (R5).

        A member is out when they are confirmed dead (or defeated off the
        drop path). A dropped-but-dying member keeps their side alive, and so
        does a stabilized member: 0 hp, still unconscious, no tracker left —
        the fight goes on until they die or stand back up.
        """
        dead = self._dead_ids(game, combat)
        for character_id in side_ids:
            if character_id in dead:
                continue
            character = game.characters[character_id]
            if not character.is_defeated():
                return False
            if character.has_condition(ConditionType.UNCONSCIOUS):
                return False  # dying or stable: still in the fight
            tracker = combat.dying.get(character_id)
            if tracker is not None and tracker.failures < 3:
                return False
        return True

    def advance_turn(
        self, game: Game, combat: Combat, collector: EventCollector
    ) -> None:
        if combat.status is not CombatStatus.ACTIVE:
            return
        if combat.suspended_resolution is not None:
            # A reaction window owns the resolution until answered (§2.2).
            return
        actor_id = combat.active_actor()
        actor = game.characters[actor_id]
        if actor_id in combat.dying and not actor.is_dead():
            # A dying actor's turn is their death save (R5): recovery saves
            # are skipped — dying characters roll death saves only.
            self._roll_death_save(game, combat, collector, actor_id)
        elif not actor.is_dead():
            # A corpse (died mid-round, popped from `dying`) rolls nothing.
            self._roll_recovery_saves(game, combat, collector, actor_id)
        collector.record(
            TurnEnded(round_number=combat.round_number, actor_id=actor_id)
        )
        # R5: a dropped (0 hp, dying) combatant keeps their side in the fight;
        # only confirmed deaths count toward a wipe.
        if self._side_wiped(game, combat, game.enemy_ids):
            self._end(game, combat, collector, winner_side="party")
            return
        if self._side_wiped(game, combat, game.party_ids):
            self._end(game, combat, collector, winner_side="enemies")
            return

        dead = self._dead_ids(game, combat)
        count = len(combat.entries)
        for step in range(1, count + 1):
            index = (combat.turn_index + step) % count
            candidate = combat.entries[index].character_id
            if candidate in dead:
                continue  # the dead are never seated again
            if index <= combat.turn_index:
                combat.round_number += 1
            combat.turn_index = index
            if candidate in combat.vanished:
                self._return_from_blink(game, combat, collector, candidate)
            self._auto_clear_grapple(game, combat, collector, candidate)
            candidate_character = game.characters[candidate]
            speed = effective_speed_ft(combat, candidate_character)
            combat.economy = ActionEconomy(movement_budget_ft=speed)
            combat.clear_turn_effects(candidate)
            # Effects lasting until the start of their owner's next turn
            # (shield) expire here, not at end-of-turn tick (§3.1).
            expire_turn_start_effects(combat, candidate)
            # A combatant's reaction returns at the start of their own turn.
            combat.reaction_used.discard(candidate)
            collector.record(
                TurnStarted(round_number=combat.round_number, actor_id=candidate)
            )
            return

    def raise_fall_trigger(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        falling_ids: Sequence[CharacterId],
    ) -> tuple[ReactionSpellTrigger, ...]:
        """Offer feather fall to every eligible viewer (reaction-economy §3.6).

        The only trigger producer for feather fall today (no rule calls it;
        vertical movement in a later row may). Viewers are scanned in
        initiative order; a viewer is offered the trigger when they can cast
        feather fall and either they are among the falling creatures or
        some falling creature is within 60 ft with line of sight (no board:
        range cannot be measured, so any falling creature is visible).
        """
        falling = tuple(falling_ids)
        triggers: list[ReactionSpellTrigger] = []
        if not falling:
            return ()
        for entry in combat.entries:
            viewer_id = entry.character_id
            if not reaction_spell_available(
                self._ruleset, game, combat, viewer_id, "feather_fall"
            ):
                continue
            if viewer_id not in falling and not any(
                within_spell_range(
                    combat, viewer_id, falling_id, _FEATHER_FALL_RANGE_FT
                )
                for falling_id in falling
            ):
                continue
            trigger = ReactionSpellTrigger(
                actor_id=viewer_id,
                spell_id="feather_fall",
                falling_ids=falling,
            )
            combat.pending_reactions.append(trigger)
            collector.record(
                ReactionSpellTriggered(
                    actor_id=viewer_id,
                    spell_id="feather_fall",
                    source_id=None,
                )
            )
            triggers.append(trigger)
        return tuple(triggers)

    @staticmethod
    def _trigger_actor(trigger: ReactionTrigger) -> CharacterId:
        if isinstance(trigger, OpportunityAttackTrigger):
            return trigger.enemy_id
        return trigger.actor_id

    @staticmethod
    def _proposal_matches_trigger(
        trigger: ReactionTrigger,
        proposal: AttackProposal | ReactionSpellProposal,
    ) -> bool:
        if isinstance(trigger, OpportunityAttackTrigger):
            return (
                isinstance(proposal, OpportunityAttackProposal)
                and proposal.actor_id == trigger.enemy_id
                and proposal.target_id == trigger.mover_id
            )
        if isinstance(trigger, ReadiedActionTrigger):
            return (
                isinstance(proposal, ReadiedAttackProposal)
                and proposal.actor_id == trigger.actor_id
                and proposal.target_id == trigger.target_id
            )
        if isinstance(trigger, ReactionSpellTrigger):
            return (
                isinstance(proposal, ReactionSpellProposal)
                and proposal.actor_id == trigger.actor_id
                and proposal.spell_id == trigger.spell_id
            )
        return False

    @staticmethod
    def _record_reaction_declined(
        trigger: ReactionTrigger, collector: EventCollector
    ) -> None:
        if isinstance(trigger, OpportunityAttackTrigger):
            collector.record(
                OpportunityAttackDeclined(
                    enemy_id=trigger.enemy_id, mover_id=trigger.mover_id
                )
            )
        elif isinstance(trigger, ReadiedActionTrigger):
            collector.record(
                ReadiedActionDeclined(
                    actor_id=trigger.actor_id,
                    trigger=trigger.trigger,
                    target_id=trigger.target_id,
                )
            )
        elif isinstance(trigger, ReactionSpellTrigger):
            collector.record(
                ReactionSpellDeclined(
                    actor_id=trigger.actor_id,
                    spell_id=trigger.spell_id,
                    source_id=trigger.source_id,
                )
            )

    def answer_reaction(
        self,
        game: Game,
        combat: Combat,
        trigger: ReactionTrigger,
        collector: EventCollector,
        *,
        take: bool,
        proposal: AttackProposal | ReactionSpellProposal | None = None,
    ) -> ValidationResult:
        """Answer the oldest pending reaction trigger (reaction-economy §6.1).

        Pops the head trigger only when identity matches; resolves ``take``
        through the normal engine path (a rejected proposal spends nothing
        and mutates nothing beyond the pop), or records the kind's decline
        event. Finishes a suspended resolution when this was its last
        relevant trigger. Never advances the turn.
        """
        if (
            not combat.pending_reactions
            or combat.pending_reactions[0] is not trigger
        ):
            return ValidationResult.reject(
                "reaction trigger is not the oldest pending trigger",
                "invalid_action",
            )
        combat.pending_reactions.pop(0)
        if take:
            if proposal is None or not self._proposal_matches_trigger(
                trigger, proposal
            ):
                reason = "the reaction proposal does not answer this trigger"
                action_type = (
                    proposal.action_type.value
                    if proposal is not None
                    else "reaction"
                )
                collector.record(
                    ActionRejected(
                        actor_id=self._trigger_actor(trigger),
                        action_type=action_type,
                        reason=reason,
                    )
                )
                result = ValidationResult.reject(reason, "invalid_action")
            else:
                result = self.resolve(game, combat, proposal, collector)
                if result.valid and isinstance(trigger, ReadiedActionTrigger):
                    combat.readied.pop(trigger.actor_id, None)
        else:
            self._record_reaction_declined(trigger, collector)
            result = ValidationResult.ok()
        taken = take and result.valid
        self._maybe_resume_after_reaction(
            game, combat, trigger, collector, taken
        )
        return result

    def resume_suspended(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        *,
        reaction_taken: bool,
    ) -> ValidationResult:
        """Clear the suspension and finish the paused resolution (§2.2)."""
        suspension = combat.suspended_resolution
        if suspension is None:
            return ValidationResult.ok()
        combat.suspended_resolution = None
        if isinstance(suspension, SuspendedWeaponAttack):
            resolver = self._resolvers.get(ActionType.ATTACK)
            if isinstance(resolver, AttackResolver):
                resolver.resume_weapon_attack(
                    game, combat, collector, suspension
                )
            return ValidationResult.ok()
        if isinstance(suspension, SuspendedSpellCast):
            resolver = self._resolvers.get(ActionType.CAST_SPELL)
            if isinstance(resolver, SpellCastResolver):
                resolver.resume_spell_cast(
                    game,
                    combat,
                    collector,
                    suspension,
                    reaction_taken=reaction_taken,
                )
            return ValidationResult.ok()
        return ValidationResult.ok()

    def _maybe_resume_after_reaction(
        self,
        game: Game,
        combat: Combat,
        trigger: ReactionTrigger,
        collector: EventCollector,
        reaction_taken: bool,
    ) -> None:
        suspension = combat.suspended_resolution
        if suspension is None:
            return
        if isinstance(suspension, SuspendedWeaponAttack):
            if suspension.trigger is trigger:
                self.resume_suspended(
                    game, combat, collector, reaction_taken=reaction_taken
                )
            return
        if not any(candidate is trigger for candidate in suspension.triggers):
            return
        if suspension.phase == "shield":
            self.resume_suspended(
                game, combat, collector, reaction_taken=reaction_taken
            )
            return
        # Counterspell phase: wait until no unanswered trigger remains.
        still_pending = any(
            candidate is pending
            for candidate in suspension.triggers
            for pending in combat.pending_reactions
        )
        if not still_pending:
            self.resume_suspended(
                game, combat, collector, reaction_taken=reaction_taken
            )

    def _auto_clear_grapple(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor_id: CharacterId,
    ) -> None:
        """A grapple whose grappler can no longer hold ends at turn start (R6).

        At the grappled character's turn start, a grappler who is dead or
        incapacitated (any ``blocks_actions`` condition) releases the hold:
        the ``grappled`` condition is removed with reason ``"removed"`` and
        the ``ConditionRemoved`` event is the record (no separate event
        type). Running before the economy rebuild lets a freed character
        move on the turn they are released.
        """
        actor = game.characters[actor_id]
        condition = find(actor, ConditionType.GRAPPLED)
        if condition is None:
            return
        grappler = (
            game.characters.get(condition.source_id)
            if condition.source_id is not None
            else None
        )
        if grappler is not None and not grappler.is_dead():
            if not effects_for(grappler).blocks_actions:
                return
        actor.remove_condition(ConditionType.GRAPPLED)
        collector.record(
            ConditionRemoved(
                character_id=actor_id,
                condition_type=ConditionType.GRAPPLED.value,
                reason="removed",
            )
        )

    def _roll_death_save(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor_id: CharacterId,
    ) -> None:
        """The dying actor's end-of-turn death saving throw (R5).

        A bare d20 unless bless grants a d4: nat 20 stands the character up
        (1 hp, out of dying, unconscious removed), nat 1 counts as two
        failures, 10+ (the total) is a success (three stabilize), 9- is a
        failure (three kill). The nat-20/nat-1 specials stay keyed on the
        NATURAL d20; the 10+ threshold applies to natural + d4. The resolved
        event's ``roll`` carries the total. ``DeathSaveFailed`` is not used
        here — that event records damage-at-0 automatic failures.
        """
        tracker = combat.dying[actor_id]
        if tracker.failures >= 3:
            # Already dead on paper (e.g. failures staged by a test): confirm
            # the death without spending a roll.
            confirm_death(game, combat, collector, actor_id)
            return
        mode = (
            RollMode.ADVANTAGE
            if modifiers_for(combat, actor_id).death_save_advantage
            else RollMode.NORMAL
        )
        natural = self._dice.roll_d20(mode=mode).natural
        assert natural is not None  # a single-die d20 always yields a natural
        # Bless (R9 9b, deviation C5): a blessed dying character adds a
        # seeded 1d4 to the save like any other saving throw.
        total = natural + bless_d4_bonus(game, actor_id, self._dice)
        if natural == 20:
            collector.record(
                DeathSaveResolved(
                    character_id=actor_id, roll=total, success=None
                )
            )
            actor = game.characters[actor_id]
            # The stand-up's 1 hp is healing (SRD: "it regains 1 hit point");
            # heal_and_wake records HealingApplied and performs the wake-up
            # (dying pop + unconscious removal), so the semantics cannot drift.
            heal_and_wake(actor, combat, collector, 1)
            return
        if total >= 10:
            tracker.successes += 1
            collector.record(
                DeathSaveResolved(
                    character_id=actor_id, roll=total, success=True
                )
            )
            if tracker.successes >= 3:
                del combat.dying[actor_id]
                collector.record(Stabilized(character_id=actor_id))
            return
        tracker.failures += 2 if natural == 1 else 1
        collector.record(
            DeathSaveResolved(character_id=actor_id, roll=total, success=False)
        )
        if tracker.failures >= 3:
            confirm_death(game, combat, collector, actor_id)

    def _roll_recovery_saves(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor_id: CharacterId,
    ) -> None:
        """End-of-turn recovery saves and duration ticks for the actor.

        Recovery rolls are FRESH rolls (R4 binding ruling): the condition's own
        auto-fail effects (e.g. paralyzed STR/DEX) do not apply to them, and no
        roll-mode modifier is carried over. Success removes the condition;
        failure leaves it in place. A condition carrying a duration (R9 9b's
        ``rounds_remaining``) ticks down after its failed save — or, when it
        has no save machinery, on its own — and expires at zero with reason
        ``"removed"``: the duration cap ends the effect where the SRD's
        "up to N rounds" wording does. Conditions with neither save machinery
        nor a duration persist silently. A non-concentration active effect
        ticks down at this same end-of-turn site and expires at zero
        (effect-modifier-layer design §3).

        A staged-save condition tracker (petrified-condition spec §5) rolls
        first, before the ordinary recovery loop: one fresh check against its
        own save; counting up to its success or failure threshold.
        """
        self._roll_staged_save(game, combat, collector, actor_id)
        actor = game.characters[actor_id]
        self._roll_effect_saves(game, combat, collector, actor_id)
        for condition in list(actor.conditions):
            has_save = condition.save_ability is not None and condition.save_dc is not None
            if has_save:
                ability = condition.save_ability
                dc = condition.save_dc
                collector.record(
                    RecoverySaveRequested(
                        character_id=actor_id,
                        condition_type=condition.type.value,
                        ability=ability.value,
                        dc=dc,
                    )
                )
                modifier = actor.ability_scores.modifier(ability)
                check = self._checks.ability_check(modifier, dc=dc)
                collector.record(
                    RecoverySaveResolved(
                        character_id=actor_id,
                        condition_type=condition.type.value,
                        roll=check.roll,
                        modifier=check.modifier,
                        total=check.total,
                        dc=dc,
                        success=check.success,
                    )
                )
                if check.success:
                    actor.remove_condition(condition.type)
                    collector.record(
                        ConditionRemoved(
                            character_id=actor_id,
                            condition_type=condition.type.value,
                            reason="recovered",
                        )
                    )
                    continue
            if condition.rounds_remaining is not None:
                actor.decrement_condition(condition.type)
                if find(actor, condition.type).rounds_remaining <= 0:
                    actor.remove_condition(condition.type)
                    collector.record(
                        ConditionRemoved(
                            character_id=actor_id,
                            condition_type=condition.type.value,
                            reason="removed",
                        )
                    )
        self._roll_blink(game, combat, collector, actor_id)
        expired = tick_duration_effects(combat, actor_id)
        if actor_id in combat.vanished and any(
            effect.kind == "blink" for effect in expired
        ):
            self._return_from_blink(game, combat, collector, actor_id)
        remove_effect_conditions(game, collector, expired)
        # Maximum-HP bonus (restoration-life-effects §4): ticks at the
        # beneficiary's turn end; at zero the bonus reverts in place.
        bonus = combat.hp_bonuses.get(actor_id)
        if bonus is not None and bonus.rounds_remaining is not None:
            bonus.rounds_remaining -= 1
            if bonus.rounds_remaining <= 0:
                del combat.hp_bonuses[actor_id]
                actor.decrease_hit_point_maximum(bonus.bonus)

    def _roll_blink(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor_id: CharacterId,
    ) -> None:
        """Blink's end-of-turn d6 (row 36, design §2.4).

        While the actor holds a ``blink`` effect and is on the Material
        Plane (not vanished), a seeded d6 of 4-6 shifts them to the
        Ethereal Plane: the square they leave is stored as the return
        origin. A board-less combat has no position to leave, so the roll
        is recorded with ``vanished=False``.
        """
        if actor_id in combat.vanished:
            return
        if not effects_of_kind(combat, actor_id, "blink"):
            return
        roll = self._dice.roll(1, 6).total
        vanished = roll >= 4 and actor_id in combat.positions
        if vanished:
            combat.vanished[actor_id] = combat.positions[actor_id]
        collector.record(
            BlinkRolled(character_id=actor_id, roll=roll, vanished=vanished)
        )

    def _return_from_blink(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        character_id: CharacterId,
    ) -> None:
        """Return a vanished creature at the start of its turn or expiry."""
        origin = combat.vanished.get(character_id)
        if origin is None:
            return
        to_square = blink_return_square(
            combat, origin, diagonal_rule=self._diagonal_rule
        )
        if to_square is None:
            return
        combat.positions[character_id] = to_square
        del combat.vanished[character_id]
        collector.record(
            BlinkReturned(character_id=character_id, to_square=to_square)
        )

    def _roll_effect_saves(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor_id: CharacterId,
    ) -> None:
        """End-of-turn repeat saves for active effects (design §3).

        An effect carrying ``save_ability``/``save_dc`` (ray_of_enfeeblement)
        rolls a fresh ability check at the target's turn end; a success
        removes that effect. Fresh-roll semantics mirror the condition
        recovery loop (no carry-over roll-mode modifiers).
        """
        actor = game.characters[actor_id]
        for effect in list(combat.effects.get(actor_id, ())):
            if effect.save_ability is None or effect.save_dc <= 0:
                continue
            collector.record(
                RecoverySaveRequested(
                    character_id=actor_id,
                    condition_type=effect.kind,
                    ability=effect.save_ability.value,
                    dc=effect.save_dc,
                )
            )
            modifier = actor.ability_scores.modifier(effect.save_ability)
            check = self._checks.ability_check(modifier, dc=effect.save_dc)
            collector.record(
                RecoverySaveResolved(
                    character_id=actor_id,
                    condition_type=effect.kind,
                    roll=check.roll,
                    modifier=check.modifier,
                    total=check.total,
                    dc=effect.save_dc,
                    success=check.success,
                )
            )
            if check.success:
                removed = remove_effect_entry(combat, actor_id, effect)
                if removed:
                    remove_effect_conditions(game, collector, [effect])

    def _roll_staged_save(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        actor_id: CharacterId,
    ) -> None:
        """One fresh end-of-turn staged save (petrified-condition spec §5).

        The acting character's ``StagedCondition`` tracker rolls a fresh
        ability check against its ``save_ability`` / ``save_dc`` (same fresh
        ruling as R4 recovery saves). At ``successes_to_end`` the initial
        condition is removed with reason ``"recovered"`` and the tracker
        dropped; at ``failures_to_commit`` the initial condition is removed
        and the final condition applied through the shared ``apply_condition``
        rule (no save fields or duration cap — it persists until removed).
        """
        tracker = combat.staged_conditions.get(actor_id)
        if tracker is None:
            return
        actor = game.characters[actor_id]
        collector.record(
            RecoverySaveRequested(
                character_id=actor_id,
                condition_type=tracker.condition.value,
                ability=tracker.save_ability.value,
                dc=tracker.save_dc,
            )
        )
        modifier = actor.ability_scores.modifier(tracker.save_ability)
        check = self._checks.ability_check(modifier, dc=tracker.save_dc)
        collector.record(
            RecoverySaveResolved(
                character_id=actor_id,
                condition_type=tracker.condition.value,
                roll=check.roll,
                modifier=check.modifier,
                total=check.total,
                dc=tracker.save_dc,
                success=check.success,
            )
        )
        if check.success:
            tracker.successes += 1
            if tracker.successes < tracker.successes_to_end:
                return
            del combat.staged_conditions[actor_id]
            self._remove_staged_initial_condition(
                collector, actor, tracker, actor_id, "recovered"
            )
            return
        tracker.failures += 1
        if tracker.failures < tracker.failures_to_commit:
            return
        del combat.staged_conditions[actor_id]
        self._remove_staged_initial_condition(
            collector, actor, tracker, actor_id, "removed"
        )
        applied = apply_condition(
            game,
            combat,
            collector,
            actor_id,
            ActiveCondition(type=tracker.condition, source_id=tracker.caster_id),
        )
        if applied.valid:
            collector.record(
                SpellEffectApplied(
                    character_id=actor_id,
                    spell_id=tracker.spell_id,
                    kind="condition",
                )
            )

    def _remove_staged_initial_condition(
        self,
        collector: EventCollector,
        actor: Character,
        tracker: StagedCondition,
        actor_id: CharacterId,
        reason: str,
    ) -> None:
        if not actor.has_condition(tracker.initial_condition):
            return
        actor.remove_condition(tracker.initial_condition)
        collector.record(
            ConditionRemoved(
                character_id=actor_id,
                condition_type=tracker.initial_condition.value,
                reason=reason,
            )
        )

    def apply_condition(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        target_id: CharacterId,
        condition: ActiveCondition,
    ) -> ValidationResult:
        return apply_condition(
            game, combat, collector, target_id, condition
        )

    def remove_condition(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        target_id: CharacterId,
        condition_type: ConditionType,
        reason: str = "removed",
    ) -> ValidationResult:
        if combat.status is not CombatStatus.ACTIVE:
            return ValidationResult.reject(
                "combat is not active", "combat_not_active"
            )
        if reason not in CONDITION_REMOVAL_REASONS:
            return ValidationResult.reject(
                "invalid removal reason", "invalid_action"
            )
        target = game.characters.get(target_id)
        if target is None:
            return ValidationResult.reject(
                "invalid target", "invalid_target"
            )
        if target.is_defeated() and reason != "defeated":
            return ValidationResult.reject(
                "invalid target", "invalid_target"
            )
        if not target.has_condition(condition_type):
            return ValidationResult.reject(
                "target does not have that condition", "invalid_action"
            )
        target.remove_condition(condition_type)
        collector.record(
            ConditionRemoved(
                character_id=target_id,
                condition_type=condition_type.value,
                reason=reason,
            )
        )
        return ValidationResult.ok()

    def apply_healing(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        target_id: CharacterId,
        amount: int,
    ) -> ValidationResult:
        """Heal a combatant: hp restored; 0 hp -> above 0 stands them up (R5).

        Any healing path that raises a character's hp above 0 leaves ``dying``
        and removes ``unconscious`` with reason ``"removed"`` (spec §3).
        """
        if combat.status is not CombatStatus.ACTIVE:
            return ValidationResult.reject(
                "combat is not active", "combat_not_active"
            )
        target = game.characters.get(target_id)
        if target is None or target.is_dead():
            return ValidationResult.reject("invalid target", "invalid_target")
        if amount <= 0:
            return ValidationResult.reject(
                "healing amount must be positive", "invalid_action"
            )
        heal_and_wake(target, combat, collector, amount)
        return ValidationResult.ok()

    def _end(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
        winner_side: str,
    ) -> None:
        # Combat-scoped maximum-HP bonuses end with the combat
        # (restoration-life-effects §4): revert every remaining entry before
        # recording CombatEnded.
        for character_id, bonus in list(combat.hp_bonuses.items()):
            character = game.characters.get(character_id)
            if character is not None:
                character.decrease_hit_point_maximum(bonus.bonus)
        combat.hp_bonuses.clear()
        combat.status = CombatStatus.ENDED
        collector.record(
            CombatEnded(winner_side=winner_side, round_number=combat.round_number)
        )
