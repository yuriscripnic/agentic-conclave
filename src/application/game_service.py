"""Coordinates game use cases; rules live in the domain (CLAUDE.md §6)."""

from __future__ import annotations

import secrets
from collections.abc import Iterable, Mapping
from typing import Protocol

from application.commands import (
    AddCharacterCommand,
    CreateGameCommand,
    SubmitActionCommand,
    SubmitReactionCommand,
    TravelCommand,
    WeaponSpec,
)
from application.ports import GameRepository
from application.views import (
    BattleMapView,
    CharacterView,
    CombatView,
    GameView,
    InitiativeEntryView,
    PendingReactionView,
    SceneView,
    TurnReport,
)
from application.world_catalog import BattleMap
from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.inventory import Inventory, Item, ItemCategory
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.engine import CombatEngine
from domain.combat.healing import heal_and_wake
from domain.combat.policy import SimpleMeleeEnemyPolicy
from domain.combat.state import (
    Combat,
    CombatStatus,
    OpportunityAttackTrigger,
    ReactionSpellTrigger,
    ReactionTrigger,
    ReadiedActionTrigger,
    SuspendedSpellCast,
    SuspendedWeaponAttack,
)
from domain.common.errors import (
    AgentDecisionFailedError,
    CombatNotActiveError,
    GameNotRunningError,
    InsufficientResourceError,
    InvalidActionError,
    ValidationError,
)
from domain.common.ids import CampaignId, CharacterId, GameId, LocationId
from domain.events.collector import EventCollector, EventEnvelope
from domain.events.events import (
    ConditionRemoved,
    GameCreated,
    GameStarted,
    HealingApplied,
    HitDiceSpent,
    ItemGained,
    LevelGained,
    LongRestCompleted,
    ShortRestCompleted,
    SpellCast,
    SpellEffectApplied,
)
from domain.events.repository import EventRepository
from domain.rules.actions import (
    ActionType,
    AttackProposal,
    BreathWeaponProposal,
    GenericActionProposal,
    MoveProposal,
    OpportunityAttackProposal,
    ReactionSpellProposal,
    ReadiedAttackProposal,
    SpellCastProposal,
    build_reaction_proposal,
)
from domain.rules.actions.reaction import ReactionProposal
from domain.rules.conditions import ConditionType
from domain.rules.dice import DiceRoller
from domain.rules.errors import RulesetError, UnknownRuleEntry
from domain.rules.progression import (
    CLASS_HIT_DIE,
    MAX_LEVEL,
    average_hit_die,
    level_from_xp,
)
from domain.rules.ruleset import Ruleset
from domain.rules.skills import SkillType
from domain.rules.spells import slot_totals
from domain.space.square import Square
from domain.world.game import Game, GameStatus
from domain.world.locations import WorldMap
from domain.world.travel import TravelProposal, TravelService

MAX_ENEMY_CHAIN_TURNS = 200

# Command-layer vocabulary -> domain enum (the boundary never leaks domain values).
_CHARACTER_TYPES: dict[str, CharacterType] = {
    "player": CharacterType.PLAYER_CHARACTER,
    "enemy": CharacterType.MONSTER,
    "npc": CharacterType.NPC,
}


def _weapon_from_spec(spec: WeaponSpec) -> Weapon:
    """Map the command carry-type onto the domain Weapon value object."""
    return Weapon(
        weapon_id=spec.weapon_id,
        name=spec.name,
        damage_die_count=spec.damage_die_count,
        damage_die_size=spec.damage_die_size,
        ability=AbilityType(spec.ability),
        range_ft=spec.range_ft,
        reach_ft=spec.reach_ft,
        damage_type=spec.damage_type,
    )


def _trigger_owner(trigger: ReactionTrigger) -> CharacterId:
    """The combatant entitled to answer a trigger (spec §2.1)."""
    if isinstance(trigger, OpportunityAttackTrigger):
        return trigger.enemy_id
    return trigger.actor_id


def _proposal_matches_trigger(
    trigger: ReactionTrigger, proposal: ReactionProposal
) -> bool:
    """Application-side guard: a decider may only answer the trigger it was given."""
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
        if not (
            isinstance(proposal, ReactionSpellProposal)
            and proposal.actor_id == trigger.actor_id
            and proposal.spell_id == trigger.spell_id
        ):
            return False
        if trigger.spell_id == "shield":
            return proposal.target_id == trigger.actor_id and not proposal.target_ids
        if trigger.spell_id == "counterspell":
            return proposal.target_id == trigger.source_id and not proposal.target_ids
        if trigger.spell_id == "feather_fall":
            return (
                proposal.target_id is None
                and proposal.target_ids == trigger.falling_ids[:5]
            )
        return False
    return False


def _suspension_triggers(suspension: object) -> tuple[ReactionTrigger, ...]:
    if isinstance(suspension, SuspendedWeaponAttack):
        return (suspension.trigger,)
    if isinstance(suspension, SuspendedSpellCast):
        return tuple(suspension.triggers)
    return ()


class ReactionDecider(Protocol):
    """Application port: decide any reaction trigger through the agent pipeline."""

    def decide(
        self, game: Game, combat: Combat, trigger: ReactionTrigger
    ) -> ReactionProposal | None: ...

    def is_agent_controlled(self, actor_id: CharacterId) -> bool: ...


class GameService:
    def __init__(
        self,
        game_repository: GameRepository,
        event_repository: EventRepository,
        *,
        world: WorldMap | None = None,
        battle_map: BattleMap | None = None,
        ruleset: Ruleset | None = None,
        reaction_decider: ReactionDecider | None = None,
    ) -> None:
        self._games = game_repository
        self._events = event_repository
        self._world = world
        self._battle_map = battle_map
        self._ruleset = ruleset
        self._combats: dict[GameId, Combat] = {}
        self._collectors: dict[GameId, EventCollector] = {}
        self._dice: dict[GameId, DiceRoller] = {}
        # Bridge design §5: actors whose combat turns are driven outside the
        # enemy chain (an agent-controlled enemy through AgentTurnService).
        self._deferred_actors: dict[GameId, set[str]] = {}
        # Reaction-economy §2.6: enemy-held triggers are answered by the
        # agent pipeline; without a decider the deterministic fallback is decline.
        self._reaction_decider = reaction_decider
        # Reaction-economy completion §6.1: what to finish once any reaction
        # suspension clears ("player_action" | "enemy_chain"), per game.
        self._pending_completion: dict[GameId, str] = {}

    # -- helpers ---------------------------------------------------------

    def _game(self, game_id: GameId) -> Game:
        return self._games.get(game_id)

    def _collector(self, game: Game) -> EventCollector:
        collector = self._collectors.get(game.game_id)
        if collector is None:
            collector = EventCollector(game_id=game.game_id)
            self._collectors[game.game_id] = collector
        return collector

    def _engine(self, game: Game) -> CombatEngine:
        dice = self._dice.get(game.game_id)
        if dice is None:
            # One seeded roller per game: identical seed + roll order => identical game.
            dice = DiceRoller(seed=game.seed)
            self._dice[game.game_id] = dice
        diagonal = (
            self._ruleset.diagonal_rule if self._ruleset is not None else "5_10_5"
        )
        # R9: the loaded ruleset reaches the engine so SpellCastResolver can
        # read spell data; without one, cast_spell validates to invalid_action.
        return CombatEngine(dice, diagonal_rule=diagonal, ruleset=self._ruleset)

    @property
    def ruleset(self) -> Ruleset | None:
        """The active ruleset for application-layer consumers (the agent
        fallback's caster and cantrip lookups, Bridge design §4)."""
        return self._ruleset

    def set_reaction_decider(self, decider: ReactionDecider | None) -> None:
        """Wire the agent pipeline that answers enemy-held reaction triggers."""
        self._reaction_decider = decider

    def _persist(self, game: Game) -> list[EventEnvelope]:
        drained = self._collector(game).drain()
        self._games.save(game, drained)
        return drained

    # -- use cases ---------------------------------------------------------

    def create_game(self, command: CreateGameCommand) -> GameId:
        game_id = GameId.generate()
        campaign_id = CampaignId.generate()
        seed = command.seed if command.seed is not None else secrets.randbits(32)
        game = Game(
            game_id=game_id,
            campaign_id=campaign_id,
            campaign_name=command.campaign_name,
            seed=seed,
        )
        collector = EventCollector(game_id=game_id)
        self._collectors[game_id] = collector
        collector.record(GameCreated(campaign_id=campaign_id, seed=seed))
        self._persist(game)
        return game_id

    def add_character(
        self, game_id: GameId, command: AddCharacterCommand
    ) -> CharacterId:
        game = self._game(game_id)
        character = self._build_character(command)
        if command.character_type == "enemy":
            game.add_enemy(character)
        else:
            game.add_party_member(character)
        self._persist(game)
        return character.id

    def place_characters(
        self, game_id: GameId, placements: Mapping[CharacterId, LocationId]
    ) -> None:
        """Place characters on the world map and persist.

        Placement is game state: it must go through the service so every
        repository (not just the in-memory one) sees it (CLAUDE.md §2.2, §62).
        """
        game = self._game(game_id)
        for character_id, location_id in placements.items():
            game.place(character_id, location_id)
        self._persist(game)

    def _build_character(self, command: AddCharacterCommand) -> Character:
        character_type = _CHARACTER_TYPES.get(command.character_type)
        if character_type is None:
            raise ValidationError(
                f"unknown character type: {command.character_type}"
            )
        weapon = None if command.weapon is None else _weapon_from_spec(command.weapon)
        character = Character(
            id=CharacterId.generate(),
            name=command.name,
            character_type=character_type,
            character_class=(
                CharacterClass(command.character_class)
                if command.character_class
                else None
            ),
            level=command.level,
            ability_scores=AbilityScores(
                strength=command.strength,
                dexterity=command.dexterity,
                constitution=command.constitution,
                intelligence=command.intelligence,
                wisdom=command.wisdom,
                charisma=command.charisma,
            ),
            armor_class=command.armor_class,
            speed_ft=command.speed_ft,
            hit_points=HitPoints(current=command.max_hp, maximum=command.max_hp),
            equipped_weapon=weapon,
            xp_value=command.xp_value,
            creature_type=command.creature_type,
            # SRD: a character starts with one hit die per level (R8 ruling;
            # the domain default stays 0 for legacy/persistence documents).
            hit_dice_total=command.level,
        )
        self._seed_starting_spells(character)
        return character

    def _seed_starting_spells(self, character: Character) -> None:
        """Auto-prepare the class's starter list at creation (R9 spec §7).

        Deterministic defaults from ``starting_spells.toml``: cantrips and
        prepared spells are split on spell level, and the (already
        default-zero) slot pool is left untouched — capacity comes from the
        slot table at cast time. Without a ruleset, or for a class with no
        starter row, the caster simply starts unprepared (``prepare_spells``
        fills the list later); the loader already validated every starter id.
        """
        if self._ruleset is None or character.character_class is None:
            return
        class_data = self._ruleset.character_class(character.character_class.value)
        # Full casters only: half-casters (9c) will seed through their own
        # path when their slot table exists.
        if class_data.caster_type != "full":
            return
        try:
            starters = self._ruleset.starting_spells(class_data.class_id)
        except UnknownRuleEntry:
            return
        cantrips: list[str] = []
        prepared: list[str] = []
        for spell_id in starters:
            if self._ruleset.spell(spell_id).level == 0:
                cantrips.append(spell_id)
            else:
                prepared.append(spell_id)
        character.prepare_spells(cantrips, prepared)

    def start_combat(self, game_id: GameId) -> GameView:
        game = self._game(game_id)
        if game.status not in (GameStatus.CREATED, GameStatus.RUNNING):
            raise ValidationError(
                "combat can only be started on a created or running game"
            )
        existing = self._combats.get(game_id)
        if existing is not None and existing.status is CombatStatus.ACTIVE:
            raise ValidationError("combat is already active for this game")
        if game.status is GameStatus.CREATED:
            game.mark_started()
        if not game.party_ids or not game.enemy_ids:
            raise ValidationError(
                "combat needs at least one party member and one enemy"
            )
        self._open_combat(game)
        self._persist(game)
        return self.get_view(game_id)

    def _open_combat(self, game: Game) -> None:
        if game.status is GameStatus.CREATED:
            game.mark_started()
        collector = self._collector(game)
        collector.record(GameStarted())
        engine = self._engine(game)
        board = self._battle_map.board if self._battle_map is not None else None
        spawns = self._battle_map.spawns if self._battle_map is not None else None
        combat = engine.start(
            game,
            (*game.party_ids, *game.enemy_ids),
            collector,
            board=board,
            spawns=spawns,
        )
        self._combats[game.game_id] = combat
        self._pending_completion.pop(game.game_id, None)

    def submit_action(self, command: SubmitActionCommand) -> TurnReport:
        game = self._game(command.game_id)
        if game.status is not GameStatus.RUNNING:
            raise GameNotRunningError("the game must be running to submit actions")
        combat = self._combats.get(command.game_id)
        if combat is None:
            raise CombatNotActiveError("no active combat for this game")
        if combat.suspended_resolution is not None:
            # Reaction-economy §2.2: a reaction window owns the resolution; no
            # action may mutate state until it is answered.
            return TurnReport(
                game_id=str(command.game_id),
                accepted=False,
                error_code="reaction_pending",
                reason="a reaction is pending before actions can resume",
                events=[],
                view=self.get_view(command.game_id),
                game_over=False,
            )

        collector = self._collector(game)
        engine = self._engine(game)
        # R5: a dying (or stabilized — 0 hp, not dead) active actor proposes
        # nothing; their turn auto-passes, rolling the death save at its end.
        if self._active_actor_is_down(game, combat, command.actor_id):
            self._pending_completion[game.game_id] = "player_action"
            self._finish_resolution(game, combat, engine, collector)
            game_over = self._finalize_combat(game, combat)
            events = self._persist(game)
            return TurnReport(
                game_id=str(command.game_id),
                accepted=True,
                error_code="",
                reason="",
                events=events,
                view=self.get_view(command.game_id),
                game_over=game_over,
            )

        proposal = self._proposal_from(command)
        result = engine.resolve(game, combat, proposal, collector)
        if result.valid:
            # A rejected proposal must not mutate state (CLAUDE.md §28): no turn
            # advance and no enemy chain — the game waits for a legal action.
            self._pending_completion[game.game_id] = "player_action"
            self._finish_resolution(game, combat, engine, collector)

        game_over = self._finalize_combat(game, combat)
        events = self._persist(game)
        return TurnReport(
            game_id=str(command.game_id),
            accepted=result.valid,
            error_code=result.error_code,
            reason=result.reason,
            events=events,
            view=self.get_view(command.game_id),
            game_over=game_over,
        )

    def _clear_reaction_state(self, game_id: GameId, combat: Combat) -> None:
        combat.pending_reactions.clear()
        combat.suspended_resolution = None
        self._pending_completion.pop(game_id, None)

    def _finalize_combat(self, game: Game, combat: Combat) -> bool:
        if combat.status is not CombatStatus.ENDED:
            return False
        self._clear_reaction_state(game.game_id, combat)
        game.mark_ended()
        return True

    def _finish_resolution(
        self,
        game: Game,
        combat: Combat,
        engine: CombatEngine,
        collector: EventCollector,
    ) -> None:
        """Drain AI reactions, then finish the pending turn/chain step (§6.1).

        A suspended resolution pauses everything: the pending completion stays
        recorded until the blocking trigger is answered by ``submit_reaction``
        (or resolved by the AI drain).
        """
        game_id = game.game_id
        if combat.status is not CombatStatus.ACTIVE:
            self._clear_reaction_state(game_id, combat)
            return
        self._drain_pending_reactions(game, combat, collector)
        if combat.status is not CombatStatus.ACTIVE:
            self._clear_reaction_state(game_id, combat)
            return
        if combat.suspended_resolution is not None:
            return
        completion = self._pending_completion.pop(game_id, None)
        if completion not in ("player_action", "enemy_chain"):
            return
        # The action (or paused enemy-chain step) is finished: close its turn
        # and run any consecutive enemy turns until a party actor or a pause.
        if combat.status is CombatStatus.ACTIVE:
            engine.advance_turn(game, combat, collector)
        if combat.status is CombatStatus.ACTIVE:
            self._run_enemy_chain(game, combat, engine, collector)

    def _is_ai_owned(self, game: Game, actor_id: CharacterId) -> bool:
        """Enemy-side actors and agent-controlled party members (§6.1)."""
        if game.side_of(actor_id) == "enemies":
            return True
        if self._reaction_decider is None:
            return False
        is_agent = getattr(self._reaction_decider, "is_agent_controlled", None)
        return bool(is_agent(actor_id)) if is_agent is not None else False

    def _drain_pending_reactions(
        self,
        game: Game,
        combat: Combat,
        collector: EventCollector,
    ) -> None:
        """Answer AI-owned triggers in queue order through the engine (§6.1).

        Human party triggers stay queued for ``submit_reaction``. An AI
        trigger is answered via the wired decider (fallback decline on None,
        error, mismatch, or model failure); enemies without a decider decline
        immediately through the engine's reaction path. A human-owned trigger
        of the active suspension stops the drain so the combat stays
        suspended. If combat ends, all leftover reaction state is cleared.
        """
        if combat.status is not CombatStatus.ACTIVE:
            self._clear_reaction_state(game.game_id, combat)
            return
        engine = self._engine(game)
        while combat.status is CombatStatus.ACTIVE:
            suspension = combat.suspended_resolution
            if suspension is not None:
                stop = False
                suspension_triggers = _suspension_triggers(suspension)
                for pending in combat.pending_reactions:
                    if any(
                        pending is candidate
                        for candidate in suspension_triggers
                    ):
                        stop = not self._is_ai_owned(
                            game, _trigger_owner(pending)
                        )
                        break
                if stop:
                    return
            index = next(
                (
                    position
                    for position, pending in enumerate(combat.pending_reactions)
                    if self._is_ai_owned(game, _trigger_owner(pending))
                ),
                None,
            )
            if index is None:
                return
            trigger = combat.pending_reactions[index]
            # Detach everything ahead of this trigger so the engine's FIFO
            # answer_reaction sees it at the head; restore them afterwards.
            prefix = combat.pending_reactions[:index]
            del combat.pending_reactions[:index]
            try:
                proposal: ReactionProposal | None = None
                if self._reaction_decider is not None:
                    try:
                        candidate = self._reaction_decider.decide(
                            game, combat, trigger
                        )
                    except Exception:
                        candidate = None
                    if candidate is not None and _proposal_matches_trigger(
                        trigger, candidate
                    ):
                        proposal = candidate
                engine.answer_reaction(
                    game,
                    combat,
                    trigger,
                    collector,
                    take=proposal is not None,
                    proposal=proposal,
                )
            finally:
                for offset, earlier in enumerate(prefix):
                    combat.pending_reactions.insert(offset, earlier)
            if combat.status is not CombatStatus.ACTIVE:
                self._clear_reaction_state(game.game_id, combat)
                return

    def submit_reaction(self, command: SubmitReactionCommand) -> TurnReport:
        """Answer the oldest pending reaction trigger (reaction-economy §6.1).

        The actor must own the trigger (``InvalidActionError`` otherwise).
        Taking builds the trigger's proposal with ``build_reaction_proposal``
        and answers through ``CombatEngine.answer_reaction``; declining records
        the trigger kind's decline event. The trigger is popped either way,
        including when the engine rejects the proposal (a rejected reaction
        spends no reaction pool). A resumed suspension is finished inside the
        same response by ``_finish_resolution``.
        """
        game = self._game(command.game_id)
        if game.status is not GameStatus.RUNNING:
            raise GameNotRunningError("the game must be running to submit reactions")
        combat = self._combats.get(command.game_id)
        if combat is None or combat.status is not CombatStatus.ACTIVE:
            raise CombatNotActiveError("no active combat for this game")
        if not combat.pending_reactions:
            raise InvalidActionError("there is no pending reaction to answer")
        trigger = combat.pending_reactions[0]
        if _trigger_owner(trigger) != command.actor_id:
            raise InvalidActionError(
                f"'{command.actor_id}' does not own the oldest pending reaction"
            )
        collector = self._collector(game)
        engine = self._engine(game)
        proposal: ReactionProposal | None = None
        if command.take:
            try:
                proposal = build_reaction_proposal(trigger, self._ruleset)
            except (ValueError, RulesetError) as error:
                raise InvalidActionError(str(error)) from error
        result = engine.answer_reaction(
            game,
            combat,
            trigger,
            collector,
            take=command.take,
            proposal=proposal,
        )
        self._finish_resolution(game, combat, engine, collector)
        game_over = self._finalize_combat(game, combat)
        events = self._persist(game)
        return TurnReport(
            game_id=str(command.game_id),
            accepted=result.valid,
            error_code=result.error_code,
            reason=result.reason,
            events=events,
            view=self.get_view(command.game_id),
            game_over=game_over,
        )

    _GENERIC_ACTION_TYPES: frozenset[str] = frozenset(
        action.value
        for action in ActionType
        if action not in (ActionType.ATTACK, ActionType.MOVE)
    )

    def _proposal_from(
        self, command: SubmitActionCommand
    ) -> (
        AttackProposal
        | MoveProposal
        | SpellCastProposal
        | BreathWeaponProposal
        | GenericActionProposal
    ):
        if command.action_type == "attack":
            if command.target_id is None:
                raise InvalidActionError("an attack requires a target")
            return AttackProposal(
                actor_id=command.actor_id,
                target_id=command.target_id,
                weapon_id=command.weapon_id,
            )
        if command.action_type == "move":
            # Bridge design §3: the command carries the destination pair; the
            # engine owns bounds, walls, occupancy, and the movement cost.
            if command.square is None:
                raise InvalidActionError("a move requires a destination square")
            return MoveProposal(
                actor_id=command.actor_id,
                square=Square(command.square[0], command.square[1]),
            )
        if command.action_type == "breath_weapon":
            origin: Square | None = None
            if command.origin is not None:
                origin = Square(command.origin[0], command.origin[1])
            return BreathWeaponProposal(
                actor_id=command.actor_id,
                origin=origin,
                direction=command.direction,
            )
        if command.action_type == "cast_spell":
            # R9 spec §7: the boundary translates the command carry into the
            # domain proposal; range/geometry semantics stay with the resolver
            # (a target is required only for spells the resolver demands one
            # for). slot_level 0 resolves to the spell's base level — the
            # "default slot" reading — so a leveled spell needs no explicit
            # slot from the CLI; an explicit level upcasts.
            if command.spell_id is None:
                raise InvalidActionError("casting a spell requires a spell_id")
            slot_level = command.slot_level
            if slot_level == 0 and self._ruleset is not None:
                try:
                    slot_level = self._ruleset.spell(command.spell_id).level
                except UnknownRuleEntry:
                    pass  # the resolver rejects the unknown spell
            origin: Square | None = None
            if command.origin is not None:
                # Square validates bounds/non-negativity; a malformed pair is
                # a ValidationError the caller (CLI) renders as a domain error.
                origin = Square(command.origin[0], command.origin[1])
            destination: Square | None = None
            if command.destination is not None:
                destination = Square(*command.destination)
            return SpellCastProposal(
                actor_id=command.actor_id,
                spell_id=command.spell_id,
                slot_level=slot_level,
                target_id=command.target_id,
                origin=origin,
                direction=command.direction,
                target_ids=tuple(command.target_ids),
                choice=command.choice,
                condition_choice=command.condition_choice or "",
                destination=destination,
            )
        if command.action_type not in self._GENERIC_ACTION_TYPES:
            raise InvalidActionError(f"unsupported action type: {command.action_type}")
        ability: AbilityType | None = None
        if command.ability is not None:
            try:
                ability = AbilityType(command.ability)
            except ValueError as error:
                raise InvalidActionError(
                    f"unknown ability: {command.ability}"
                ) from error
        skill: SkillType | None = None
        if command.skill is not None:
            try:
                skill = SkillType(command.skill)
            except ValueError as error:
                raise InvalidActionError(
                    f"unknown skill: {command.skill}"
                ) from error
        return GenericActionProposal(
            actor_id=command.actor_id,
            action_type=ActionType(command.action_type),
            ability=ability,
            skill=skill,
            dc=command.dc,
            target_id=command.target_id,
            item_id=command.item_id,
            trigger=command.trigger,
            ready_response=command.ready_response,
        )

    def active_actor_is_down(self, game_id: GameId) -> bool:
        """True when the active actor is at 0 hp and not dead (R5).

        Dying (tracker in ``combat.dying``) or stabilized (unconscious, no
        tracker): neither can propose an action, so their turn auto-passes.
        """
        combat = self._combats.get(game_id)
        if combat is None:
            return False
        return self._active_actor_is_down(
            self._game(game_id), combat, combat.active_actor()
        )

    def _active_actor_is_down(
        self, game: Game, combat: Combat, actor_id: CharacterId
    ) -> bool:
        """True when the SUBMITTED actor is the active one, at 0 hp, not dead.

        Covers the dying (tracker in ``combat.dying``) and the stabilized
        (unconscious, tracker gone) — neither can propose an action.
        """
        if combat.status is not CombatStatus.ACTIVE:
            return False
        if actor_id != combat.active_actor():
            return False
        actor = game.characters[actor_id]
        return actor.hit_points.is_defeated and not actor.is_dead()

    def defer_turns_to(self, game_id: GameId, actor_ids: Iterable[str]) -> None:
        """Register actors whose combat turns are driven outside the chain.

        The chain consumes consecutive enemy turns inside ``submit_action``;
        a registered actor (Bridge design §5: an enemy running through
        AgentTurnService) stops the chain instead, and their turn is taken
        by the external driver — under the same engine validation.

        Registration is scoped to ``game_id``: two games that happen to use
        the same actor id do not defer each other.
        """
        self._deferred_actors.setdefault(game_id, set()).update(actor_ids)

    def _run_enemy_chain(
        self,
        game: Game,
        combat: Combat,
        engine: CombatEngine,
        collector: EventCollector,
    ) -> None:
        guard = 0
        while (
            combat.status is CombatStatus.ACTIVE
            and game.side_of(combat.active_actor()) == "enemies"
            and combat.active_actor().value
            not in self._deferred_actors.get(game.game_id, ())
        ):
            if combat.suspended_resolution is not None:
                return
            actor_id = combat.active_actor()
            actor = game.characters[actor_id]
            if actor.hit_points.is_defeated and not actor.is_dead():
                # A downed (dying/stabilized) enemy proposes nothing; their
                # turn auto-passes (the death save rolls at its end).
                engine.advance_turn(game, combat, collector)
            else:
                if any(
                    not game.characters[opponent].is_dead()
                    for opponent in game.opponents_of(actor_id)
                ):
                    proposal = SimpleMeleeEnemyPolicy().decide(game, actor_id)
                    engine.resolve(game, combat, proposal, collector)
                    if combat.suspended_resolution is not None:
                        # Pause before ending the enemy's turn; the resumed
                        # completion advances it once the window is answered.
                        self._pending_completion[game.game_id] = "enemy_chain"
                        self._drain_pending_reactions(game, combat, collector)
                        if combat.status is not CombatStatus.ACTIVE:
                            self._clear_reaction_state(game.game_id, combat)
                            return
                        if combat.suspended_resolution is not None:
                            return
                        self._pending_completion.pop(game.game_id, None)
                    elif combat.status is CombatStatus.ACTIVE:
                        self._drain_pending_reactions(game, combat, collector)
                        if combat.status is not CombatStatus.ACTIVE:
                            self._clear_reaction_state(game.game_id, combat)
                            return
                        if combat.suspended_resolution is not None:
                            self._pending_completion[game.game_id] = "enemy_chain"
                            return
                # else: no opponent left to attack — the turn passes instead
                # of raising, so the chain never hangs the CLI (R5).
                if combat.status is CombatStatus.ACTIVE:
                    engine.advance_turn(game, combat, collector)
            guard += 1
            if guard > MAX_ENEMY_CHAIN_TURNS:
                raise AgentDecisionFailedError("enemy turn chain did not terminate")

    def run_active_enemy_turns(self, game_id: GameId) -> TurnReport:
        game = self._game(game_id)
        combat = self._combats.get(game_id)
        if combat is None:
            raise CombatNotActiveError("no active combat for this game")
        if combat.suspended_resolution is not None:
            return TurnReport(
                game_id=str(game_id),
                accepted=False,
                error_code="reaction_pending",
                reason="a reaction is pending before actions can resume",
                events=[],
                view=self.get_view(game_id),
                game_over=False,
            )

        collector = self._collector(game)
        engine = self._engine(game)
        if (
            combat.status is CombatStatus.ACTIVE
            and game.side_of(combat.active_actor()) == "enemies"
        ):
            self._run_enemy_chain(game, combat, engine, collector)

        game_over = self._finalize_combat(game, combat)
        events = self._persist(game)
        return TurnReport(
            game_id=str(game_id),
            accepted=True,
            error_code="",
            reason="",
            events=events,
            view=self.get_view(game_id),
            game_over=game_over,
        )

    def yield_turn(self, game_id: GameId) -> TurnReport:
        """End the active actor's turn without an action.

        A rejected proposal does not advance the turn (CLAUDE.md §28 keeps the
        game waiting for a legal action from the human), so the agent fallback
        — whose every attempt the engine rejected — ends the turn itself: with
        static positions an agent left waiting on its own rejected proposals
        would deadlock the fight until R3 movement exists. R5 also routes the
        dying human actor's auto-pass through here.
        """
        game = self._game(game_id)
        combat = self._combats.get(game_id)
        if combat is None:
            raise CombatNotActiveError("no active combat for this game")
        if combat.suspended_resolution is not None:
            return TurnReport(
                game_id=str(game_id),
                accepted=False,
                error_code="reaction_pending",
                reason="a reaction is pending before actions can resume",
                events=[],
                view=self.get_view(game_id),
                game_over=False,
            )
        collector = self._collector(game)
        engine = self._engine(game)
        if combat.status is CombatStatus.ACTIVE:
            engine.advance_turn(game, combat, collector)
            self._run_enemy_chain(game, combat, engine, collector)
        game_over = self._finalize_combat(game, combat)
        events = self._persist(game)
        return TurnReport(
            game_id=str(game_id),
            accepted=True,
            error_code="",
            reason="",
            events=events,
            view=self.get_view(game_id),
            game_over=game_over,
        )

    def long_rest(self, game_id: GameId) -> TurnReport:
        """Rest out of combat: every living party member heals to full (R5).

        ``LongRestCompleted`` lists the members who RECEIVED healing; a
        fully-healed party completes the rest with an empty id list. A member
        raised from 0 hp also loses ``unconscious`` (spec §3: any path that
        raises hp above 0 stands them up). Temporary hp are cleared for every
        living party member (restoration-life-effects §4). R8: spent hit dice
        are restored until half the total (minimum one) is available.
        """
        game = self._game(game_id)
        combat = self._combats.get(game_id)
        if combat is not None and combat.status is CombatStatus.ACTIVE:
            raise InvalidActionError("cannot long rest during combat")
        collector = self._collector(game)
        healed: list[CharacterId] = []
        for character_id in game.party_ids:
            character = game.characters[character_id]
            if character.is_dead():
                continue
            # Temporary hp end on a long rest (restoration-life-effects §4),
            # even when the member is already at full hp.
            character.clear_temporary_hp()
            hp_before = character.hit_points.current
            amount = character.hit_points.maximum - hp_before
            if amount <= 0:
                continue  # already at full hp: no state change, no event
            character.apply_healing(amount)
            healed.append(character_id)
            collector.record(
                HealingApplied(
                    character_id=character_id,
                    amount=amount,
                    hp_before=hp_before,
                    hp_after=character.hit_points.current,
                )
            )
            if hp_before == 0 and character.has_condition(
                ConditionType.UNCONSCIOUS
            ):
                character.remove_condition(ConditionType.UNCONSCIOUS)
                collector.record(
                    ConditionRemoved(
                        character_id=character_id,
                        condition_type=ConditionType.UNCONSCIOUS.value,
                        reason="removed",
                    )
                )
        # R8: a long rest also returns spent hit dice until half the total
        # (minimum one) is available again. No separate event — the pool is
        # visible state and LongRestCompleted already marks the rest.
        # R9: the long rest refills every spell slot pool the same way.
        for character_id in game.party_ids:
            character = game.characters[character_id]
            if character.is_dead():
                continue
            target_available = max(1, character.hit_dice_total // 2)
            character.restore_hit_dice(
                max(0, target_available - character.available_hit_dice())
            )
            character.restore_all_slots()
        collector.record(LongRestCompleted(character_ids=tuple(healed)))
        events = self._persist(game)
        return TurnReport(
            game_id=str(game_id),
            accepted=True,
            error_code="",
            reason="",
            events=events,
            view=self.get_view(game_id),
            game_over=False,
        )

    # -- progression (R8) --------------------------------------------------

    def level_up(self, game_id: GameId, character_id: CharacterId) -> None:
        """Manually level a character whose xp has crossed the next threshold.

        The combat auto-level (R8 Task 3) keeps a character current for its
        xp as it is awarded; this service path covers xp granted outside that
        path. A classless character has no hit die to average, so it can
        never level. The hp gain is the class's average hit die plus the
        Constitution modifier (minimum 1, SRD 5.2).
        """
        game = self._game(game_id)
        character = self._require_character(game, character_id)
        if character.character_class is None:
            raise InvalidActionError(
                f"invalid target: '{character.name}' has no class to level"
            )
        if character.level >= MAX_LEVEL:
            raise InvalidActionError(
                f"'{character.name}' is already at max level {MAX_LEVEL}"
            )
        # xp < XP_THRESHOLDS[level] is exactly level_from_xp(xp) == level:
        # the character is already current for the xp it holds.
        if level_from_xp(character.xp) == character.level:
            raise InvalidActionError(
                f"'{character.name}' is already at level {character.level}"
                f" for {character.xp} xp"
            )
        hit_die = CLASS_HIT_DIE[character.character_class.value]
        hp_gained = max(
            1,
            average_hit_die(hit_die)
            + character.ability_scores.modifier(AbilityType.CONSTITUTION),
        )
        character.apply_level_up(hp_gained)
        self._collector(game).record(
            LevelGained(
                character_id=character_id,
                level=character.level,
                hp_gained=hp_gained,
            )
        )
        self._persist(game)

    def apply_asi(
        self, game_id: GameId, character_id: CharacterId, bumps: Mapping[str, int]
    ) -> None:
        """Spend a character's pending ASI points on ability increases (R8).

        The domain validates the budget, ability names and the score cap
        (nothing is consumed on failure). Decision: NO event — the resulting
        ability scores are visible state, like gold.
        """
        game = self._game(game_id)
        character = self._require_character(game, character_id)
        character.apply_asi(bumps)
        self._persist(game)

    # -- spellcasting (R9) --------------------------------------------------

    def prepare_spells(
        self, game_id: GameId, character_id: CharacterId, spell_ids: Iterable[str]
    ) -> None:
        """Replace a caster's prepared-spell list (R9 spec §4, §7).

        Service-owned validation (the domain method only checks id shape and
        duplicates): every id must be a known, active spell on the class's
        list; the cantrip count is capped by ``cantrips_known[level-1]`` and
        the prepared count by ``prepared_count[level-1]`` plus the
        spellcasting-ability modifier, clamped to a minimum of one (SRD 5.2:
        a prepared caster prepares at least one spell). Any failure rejects
        the WHOLE list and nothing changes. Decision: NO event — the prepared
        list is visible state, like gold.
        """
        game = self._game(game_id)
        character = self._require_character(game, character_id)
        if self._ruleset is None:
            raise InvalidActionError(
                "no ruleset is loaded; spells cannot be prepared"
            )
        if character.character_class is None:
            raise InvalidActionError(
                f"'{character.name}' has no class to prepare spells for"
            )
        class_data = self._ruleset.character_class(character.character_class.value)
        if class_data.caster_type == "none":
            raise InvalidActionError(
                f"'{character.name}' is a {class_data.name} and cannot prepare spells"
            )
        cantrips: list[str] = []
        prepared: list[str] = []
        class_list = {
            spell.spell_id: spell
            for spell in self._ruleset.spells_for(class_data.class_id)
        }
        for spell_id in spell_ids:
            spell = class_list.get(spell_id)
            if spell is None:
                try:
                    self._ruleset.spell(spell_id)
                except UnknownRuleEntry:
                    raise InvalidActionError(
                        f"unknown spell '{spell_id}'"
                    ) from None
                raise InvalidActionError(
                    f"'{spell_id}' is not on the {class_data.name} spell list"
                )
            (cantrips if spell.level == 0 else prepared).append(spell_id)
        # The arrays carry one entry per class level; a short list is a data
        # defect, so index access is guarded rather than trusted.
        try:
            cantrip_cap = class_data.cantrips_known[character.level - 1]
            prepared_base = class_data.prepared_count[character.level - 1]
        except IndexError:
            raise InvalidActionError(
                f"class data for the {class_data.name} does not cover "
                f"level {character.level}"
            ) from None
        if len(cantrips) > cantrip_cap:
            raise InvalidActionError(
                f"cantrips_known caps a level-{character.level} "
                f"{class_data.name} at {cantrip_cap}; {len(cantrips)} requested"
            )
        try:
            ability = AbilityType(class_data.spellcasting_ability)
        except ValueError as error:
            raise InvalidActionError(
                f"class {class_data.class_id!r} has an unusable "
                f"spellcasting_ability {class_data.spellcasting_ability!r}"
            ) from error
        prepared_cap = max(
            1,
            prepared_base + character.ability_scores.modifier(ability),
        )
        if len(prepared) > prepared_cap:
            raise InvalidActionError(
                f"prepared spells cap a level-{character.level} "
                f"{class_data.name} at {prepared_cap} "
                f"({class_data.prepared_count[character.level - 1]} + the "
                f"{ability.value} modifier, minimum one); "
                f"{len(prepared)} requested"
            )
        character.prepare_spells(cantrips, prepared)
        self._persist(game)

    def cast_ritual(
        self, game_id: GameId, character_id: CharacterId, spell_id: str
    ) -> None:
        """Cast a ritual spell out of combat, without spending a slot (R9 9c).

        SRD rituals trade a 10-minute casting time for the slot; the engine
        has no timed-wait concept, so the ritual path is out-of-combat only
        (during combat the normal action/slot rules govern). Validation:
        the caster must be alive and standing (the combat path's
        validate_turn guard does not run here), the spell must exist, be a
        ritual, and be prepared by a caster.
        Events: ``SpellCast`` (slot_level 0 — no slot was spent) plus the
        utility marker ``SpellEffectApplied(kind="utility")``.
        """
        game = self._game(game_id)
        combat = self._combats.get(game_id)
        if combat is not None and combat.status is CombatStatus.ACTIVE:
            raise InvalidActionError("cannot cast a ritual during combat")
        character = self._require_character(game, character_id)
        if character.is_dead() or character.is_defeated():
            raise InvalidActionError(
                f"'{character.name}' cannot cast a ritual while "
                f"dead or defeated"
            )
        if self._ruleset is None:
            raise InvalidActionError(
                "no ruleset is loaded; spells cannot be cast"
            )
        try:
            spell = self._ruleset.spell(spell_id)
        except UnknownRuleEntry:
            raise InvalidActionError(f"unknown spell '{spell_id}'") from None
        if not spell.ritual:
            raise InvalidActionError(f"'{spell.name}' is not a ritual")
        if character.character_class is None or not character.knows_spell(spell_id):
            raise InvalidActionError(
                f"the spell is not prepared for '{character.name}'"
            )
        collector = self._collector(game)
        collector.record(
            SpellCast(
                character_id=character.id,
                spell_id=spell.spell_id,
                slot_level=0,
                target_ids=(),
            )
        )
        collector.record(
            SpellEffectApplied(
                character_id=character.id,
                spell_id=spell.spell_id,
                kind="utility",
            )
        )
        self._persist(game)

    def short_rest(self, game_id: GameId, hit_dice_spent: int) -> TurnReport:
        """Every living party member spends hit dice and heals (R8 spec §4).

        Each member spends the SAME ``hit_dice_spent`` count (0 allowed) and
        heals the sum of that many class hit dice plus the Constitution
        modifier per die. Review Focus 5: if any living member cannot pay
        the count, the whole rest is rejected and NOTHING changes (explicit
        reject, not a clamp). ``HitDiceSpent`` is recorded per living member
        (zero-dice members included); ``ShortRestCompleted`` lists them all.
        """
        game = self._game(game_id)
        combat = self._combats.get(game_id)
        if combat is not None and combat.status is CombatStatus.ACTIVE:
            raise InvalidActionError("cannot short rest during combat")
        if hit_dice_spent < 0:
            raise InvalidActionError(
                f"hit dice spent must be non-negative, got {hit_dice_spent}"
            )
        living: list[tuple[CharacterId, Character]] = [
            (character_id, game.characters[character_id])
            for character_id in game.party_ids
            if not game.characters[character_id].is_dead()
        ]
        for _, character in living:
            if hit_dice_spent > character.available_hit_dice():
                raise InvalidActionError(
                    f"'{character.name}' has only "
                    f"{character.available_hit_dice()} hit dice available;"
                    f" the rest spends {hit_dice_spent}"
                )
        dice = self._dice.get(game.game_id)
        if dice is None:
            dice = DiceRoller(seed=game.seed)
            self._dice[game.game_id] = dice
        collector = self._collector(game)
        for character_id, character in living:
            character.spend_hit_dice(hit_dice_spent)
            die_size = (
                CLASS_HIT_DIE.get(character.character_class.value)
                if character.character_class is not None
                else None
            )
            if die_size is None or hit_dice_spent == 0:
                healing = 0
            else:
                con_mod = character.ability_scores.modifier(
                    AbilityType.CONSTITUTION
                )
                rolls = dice.roll(hit_dice_spent, die_size).total
                healing = max(0, rolls + con_mod * hit_dice_spent)
            hp_before, hp_after = heal_and_wake(character, combat, collector, healing)
            collector.record(
                HitDiceSpent(
                    character_id=character_id,
                    dice=hit_dice_spent,
                    # The event records the hp actually regained (clamped
                    # to the member's maximum), not the raw roll sum.
                    healing=hp_after - hp_before,
                )
            )
        collector.record(
            ShortRestCompleted(character_ids=tuple(cid for cid, _ in living))
        )
        events = self._persist(game)
        return TurnReport(
            game_id=str(game_id),
            accepted=True,
            error_code="",
            reason="",
            events=events,
            view=self.get_view(game_id),
            game_over=False,
        )

    # -- inventory / loot --------------------------------------------------

    def _require_character(self, game: Game, character_id: CharacterId) -> Character:
        character = game.characters.get(character_id)
        if character is None:
            raise InvalidActionError(
                f"invalid target: no character '{character_id}' in this game"
            )
        return character

    def add_item(
        self,
        game_id: GameId,
        character_id: CharacterId,
        item_id: str,
        name: str | None,
        category: str = "misc",
        quantity: int = 1,
        *,
        weapon: WeaponSpec | None = None,
        armor_id: str | None = None,
        **stats: object,
    ) -> None:
        """Give a character an item (GM/scene setup path, R7 spec §4).

        Over capacity the whole call is rejected with
        ``InsufficientResourceError`` and nothing is added (Review Focus 3).
        ``stats`` accepts the Item fields ``healing``, ``armor_class``,
        ``dex_cap`` and ``weight_lbs``; ``weapon`` is a ``WeaponSpec``; any
        other key is a ``ValidationError``.

        Armor plan task 4: with ``armor_id`` the item is built from the
        ruleset's armor data — ``category`` must be ``"armor"``, no
        ``armor_class``/``dex_cap``/``weight_lbs`` may be hand-supplied, and
        ``name`` falls back to the data row's name. An unknown id raises
        ``UnknownRuleEntry`` before any state change.
        """
        game = self._game(game_id)
        character = self._require_character(game, character_id)
        item = self._build_item(
            item_id, name, category, quantity, weapon, stats,
            armor_id=armor_id, ruleset=self._ruleset,
        )
        if not character.can_carry(item, quantity):
            raise InsufficientResourceError(
                f"'{name}' does not fit in {character.name}'s carry capacity"
            )
        self._merge_item(character.inventory, item)
        self._collector(game).record(
            ItemGained(
                character_id=character_id, item_id=item_id, quantity=quantity
            )
        )
        self._persist(game)

    @staticmethod
    def _build_item(
        item_id: str,
        name: str | None,
        category: str,
        quantity: int,
        weapon: WeaponSpec | None,
        stats: Mapping[str, object],
        armor_id: str | None = None,
        ruleset: Ruleset | None = None,
    ) -> Item:
        try:
            item_category = ItemCategory(category)
        except ValueError as error:
            raise ValidationError(f"unknown item category: {category}") from error
        unknown = set(stats) - {"healing", "armor_class", "dex_cap", "weight_lbs"}
        if unknown:
            raise ValidationError(f"unknown item stats: {sorted(unknown)}")
        if armor_id is not None:
            return GameService._armor_item(
                item_id, name, item_category, quantity, armor_id, stats, ruleset
            )
        if name is None:
            raise ValidationError("an item requires a name")
        return Item(
            item_id=item_id,
            name=name,
            quantity=quantity,
            category=item_category,
            weight_lbs=stats.get("weight_lbs", 1.0),  # type: ignore[arg-type]
            healing=stats.get("healing", 0),  # type: ignore[arg-type]
            armor_class=stats.get("armor_class", 0),  # type: ignore[arg-type]
            dex_cap=stats.get("dex_cap"),  # type: ignore[arg-type]
            weapon=None if weapon is None else _weapon_from_spec(weapon),
        )

    @staticmethod
    def _armor_item(
        item_id: str,
        name: str | None,
        category: ItemCategory,
        quantity: int,
        armor_id: str,
        stats: Mapping[str, object],
        ruleset: Ruleset | None,
    ) -> Item:
        """Build an armor Item from the ruleset row (armor plan task 4).

        The data row is authoritative: hand-supplied stats are rejected and
        the name comes from the row unless the caller passes one.
        """
        hand_supplied = {"armor_class", "dex_cap", "weight_lbs"} & set(stats)
        if hand_supplied:
            raise ValidationError(
                "armor stats come from the ruleset data;"
                f" hand-supplied: {sorted(hand_supplied)}"
            )
        if category is not ItemCategory.ARMOR:
            raise ValidationError(
                f"an armor_id item requires category 'armor', got '{category.value}'"
            )
        if ruleset is None:
            raise InvalidActionError(
                "no ruleset is loaded; armor cannot be added from data"
            )
        row = ruleset.armor(armor_id)
        return Item(
            item_id=item_id,
            name=row.name if name is None else name,
            quantity=quantity,
            category=ItemCategory.ARMOR,
            weight_lbs=row.weight_lbs,
            armor_class=row.base_ac,
            dex_cap=row.dex_cap,
            armor_category=row.category,
        )

    @staticmethod
    def _merge_item(
        inventory: Inventory, item: Item
    ) -> None:
        """Add a fully-specified item; an existing stack keeps ITS stats."""
        existing = inventory.items.get(item.item_id)
        if existing is None:
            inventory.items[item.item_id] = item
        else:
            existing.quantity += item.quantity

    def add_gold(
        self, game_id: GameId, character_id: CharacterId, amount: int
    ) -> None:
        """Credit a character's gold purse (R7 spec §4).

        Decision: NO event — gold totals are visible state; a loot transfer
        is recorded on the gaining side as ``ItemGained(item_id="gold")``.
        """
        game = self._game(game_id)
        character = self._require_character(game, character_id)
        character.inventory.add_gold(amount)
        self._persist(game)

    def loot(
        self,
        game_id: GameId,
        looter_id: CharacterId,
        source_id: CharacterId,
        item_id: str | None = None,
        gold: bool = False,
    ) -> None:
        """Move items/gold from a DEAD source to the looter (R7 spec §4).

        A merely-defeated (dying/stabilized) source is not lootable
        (Review Focus 4 -> ``InvalidActionError``). ``item_id`` moves the
        WHOLE stack; ``gold=True`` moves the source's entire purse. The two
        requests are independent branches — one call may do both, each
        recording its own ``ItemGained``. Capacity is checked on the looter
        before anything moves, so an over-capacity loot is atomic.
        """
        game = self._game(game_id)
        looter = self._require_character(game, looter_id)
        source = self._require_character(game, source_id)
        if item_id is None and not gold:
            raise ValidationError("loot needs an item_id or gold=True")
        if not source.is_dead():
            raise InvalidActionError(
                f"invalid target: '{source.name}' is not dead"
            )
        collector = self._collector(game)
        if item_id is not None:
            moved = self._loot_item(looter, source, item_id)
            collector.record(
                ItemGained(
                    character_id=looter_id, item_id=item_id, quantity=moved
                )
            )
        if gold:
            amount = source.inventory.gold
            if amount > 0:
                source.inventory.spend_gold(amount)
                looter.inventory.add_gold(amount)
                collector.record(
                    ItemGained(
                        character_id=looter_id, item_id="gold", quantity=amount
                    )
                )
        self._persist(game)

    @staticmethod
    def _loot_item(
        looter: Character, source: Character, item_id: str
    ) -> int:
        """Move the WHOLE stack of item_id; returns the moved quantity."""
        item = source.inventory.get_item(item_id)
        if item is None:
            raise InvalidActionError(
                f"invalid target: '{source.name}' carries no '{item_id}'"
            )
        if not looter.can_carry(item, item.quantity):
            raise InsufficientResourceError(
                f"'{item.name}' does not fit in {looter.name}'s carry capacity"
            )
        # The caller refuses live sources, so the source is dead here and its
        # equipped slots are moot. If live-source loot ever arrives, clear any
        # dangling equipped references (equipped_weapon/equipped_armor) here.
        del source.inventory.items[item_id]
        GameService._merge_item(looter.inventory, item)
        return item.quantity

    # -- travel / scenes ---------------------------------------------------

    def travel(self, command: TravelCommand) -> TurnReport:
        if self._world is None:
            raise InvalidActionError("this game has no world configured")
        game = self._game(command.game_id)
        if game.status is GameStatus.ENDED:
            raise GameNotRunningError("the game has ended; travel is impossible")
        combat = self._combats.get(command.game_id)
        combat_active = (
            combat is not None and combat.status is CombatStatus.ACTIVE
        )
        outcome = TravelService(self._world).resolve(
            game,
            TravelProposal(actor_id=command.actor_id, direction=command.direction),
            combat_active=combat_active,
            collector=self._collector(game),
        )
        if not outcome.accepted:
            events = self._persist(game)
            return TurnReport(
                game_id=str(command.game_id),
                accepted=False,
                error_code=outcome.reason,
                reason=outcome.reason,
                events=events,
                view=self.get_view(command.game_id),
                game_over=False,
            )
        if outcome.location is None:
            raise InvalidActionError("travel resolved with no destination")
        if self._hostiles_at(game, command.actor_id, outcome.location.id):
            # ONE transaction: arrival + combat opening leave together,
            # and the arrival stays in this report's event list.
            self._open_combat(game)
        events = self._persist(game)
        return TurnReport(
            game_id=str(command.game_id),
            accepted=True,
            error_code="",
            reason="",
            events=events,
            view=self.get_view(command.game_id),
            game_over=False,
        )

    def _hostiles_at(
        self, game: Game, actor_id: CharacterId, location_id: LocationId
    ) -> bool:
        residents = set(game.residents_of(location_id))
        opponents = set(game.opponents_of(actor_id))
        return bool(residents & opponents)

    # -- use cases ---------------------------------------------------------

    def get_view(self, game_id: GameId) -> GameView:
        game = self._game(game_id)
        combat = self._combats.get(game_id)
        combat_view: CombatView | None = None
        if combat is not None:
            active: str | None = None
            if combat.status is CombatStatus.ACTIVE:
                active = str(combat.active_actor())
            combat_view = CombatView(
                round_number=combat.round_number,
                status=combat.status.value,
                active_actor_id=active,
                initiative_order=[
                    InitiativeEntryView(
                        character_id=str(entry.character_id),
                        name=game.characters[entry.character_id].name,
                        total=entry.total,
                    )
                    for entry in combat.entries
                ],
                map=(
                    BattleMapView(
                        width=combat.board.width,
                        height=combat.board.height,
                        walls=tuple(
                            (square.x, square.y)
                            for square in sorted(combat.board.walls)
                        ),
                        positions={
                            str(character_id): (square.x, square.y)
                            for character_id, square in combat.positions.items()
                        },
                    )
                    if combat.board is not None
                    else None
                ),
            )
        return GameView(
            game_id=str(game.game_id),
            campaign_name=game.campaign_name,
            status=game.status.value,
            party=[
                self._character_view(game.characters[cid]) for cid in game.party_ids
            ],
            enemies=self._enemy_views(game, combat),
            combat=combat_view,
            scene=self._scene_view(game),
            pending_reactions=self._pending_reaction_views(game, combat),
        )

    def _pending_reaction_views(
        self, game: Game, combat: Combat | None
    ) -> list[PendingReactionView]:
        if combat is None:
            return []
        return [
            self._pending_reaction_view(game, trigger)
            for trigger in combat.pending_reactions
        ]

    @staticmethod
    def _pending_reaction_view(
        game: Game, trigger: ReactionTrigger
    ) -> PendingReactionView:
        def display_name(character_id: CharacterId) -> str:
            character = game.characters.get(character_id)
            return (
                character.name if character is not None else str(character_id)
            )

        if isinstance(trigger, OpportunityAttackTrigger):
            return PendingReactionView(
                enemy_id=str(trigger.enemy_id),
                mover_id=str(trigger.mover_id),
                message=(
                    f"{display_name(trigger.enemy_id)} may make an "
                    f"opportunity attack against {display_name(trigger.mover_id)}"
                ),
            )
        if isinstance(trigger, ReadiedActionTrigger):
            return PendingReactionView(
                enemy_id=str(trigger.actor_id),
                mover_id=str(trigger.target_id),
                message=(
                    f"{display_name(trigger.actor_id)} may take a readied "
                    f"attack against {display_name(trigger.target_id)}"
                ),
                kind="readied_action",
            )
        if isinstance(trigger, ReactionSpellTrigger):
            owner = trigger.actor_id
            source = trigger.source_id
            if source is not None:
                message = (
                    f"{display_name(owner)} may cast {trigger.spell_id} "
                    f"against {display_name(source)}"
                )
                mover_id = str(source)
            else:
                message = f"{display_name(owner)} may cast {trigger.spell_id}"
                mover_id = (
                    str(trigger.falling_ids[0])
                    if trigger.falling_ids
                    else ""
                )
            return PendingReactionView(
                enemy_id=str(owner),
                mover_id=mover_id,
                message=message,
                kind="reaction_spell",
                spell_id=trigger.spell_id,
            )
        return PendingReactionView(
            enemy_id=str(_trigger_owner(trigger)),
            mover_id="",
            message="",
        )

    def _enemy_views(self, game: Game, combat: Combat | None) -> list[CharacterView]:
        """Enemies visible to the viewer.

        Without a world (or during combat) every enemy is shown; otherwise the
        panel follows the scene, so enemies waiting in another location are not
        presented as present (they cannot be attacked there).
        """
        enemy_ids = list(game.enemy_ids)
        if self._world is not None and combat is None:
            here = self._hero_location(game)
            enemy_ids = [cid for cid in enemy_ids if game.location_of(cid) == here]
        return [self._character_view(game.characters[cid]) for cid in enemy_ids]

    def _hero_location(self, game: Game) -> LocationId | None:
        if self._world is None:
            return None
        hero = (
            game.living_party_ids()[0]
            if game.living_party_ids()
            else (game.party_ids[0] if game.party_ids else None)
        )
        if hero is None:
            return None
        return game.location_of(hero) or self._world.start_id

    def _scene_view(self, game: Game) -> SceneView | None:
        if self._world is None:
            return None
        here = self._hero_location(game)
        if here is None:
            return None
        location = self._world.get(here)
        return SceneView(
            location_id=str(location.id),
            name=location.name,
            description=location.description,
            exits=[
                (
                    exit_.direction,
                    self._world.get(exit_.destination).name,
                )
                for exit_ in location.exits
            ],
        )

    def _character_view(self, character: Character) -> CharacterView:
        return CharacterView(
            id=str(character.id),
            name=character.name,
            character_class=(
                character.character_class.value if character.character_class else None
            ),
            level=character.level,
            hp_current=character.hit_points.current,
            hp_max=character.hit_points.maximum,
            armor_class=character.armor_class,
            conditions=[c.type.value for c in character.conditions],
            is_defeated=character.is_defeated(),
            is_dead=character.is_dead(),
            xp=character.xp,
            hit_dice_available=character.available_hit_dice(),
            prepared_spells=tuple(sorted(character.prepared_spells)),
            spell_slots=self._remaining_slots(character),
            concentrating_on=character.concentrating_on,
        )

    def _remaining_slots(self, character: Character) -> tuple[int, ...]:
        """Remaining slots per spell level 1..9; zeros for non-casters.

        Capacity is ruleset data (the slot table for the character's caster
        type and class level); the character tracks only what it has spent.
        """
        zeros = (0, 0, 0, 0, 0, 0, 0, 0, 0)
        if self._ruleset is None or character.character_class is None:
            return zeros
        try:
            class_data = self._ruleset.character_class(character.character_class.value)
            if class_data.caster_type == "none":
                return zeros
            totals = slot_totals(class_data.caster_type, character.level, self._ruleset)
        except (UnknownRuleEntry, RulesetError):
            # An unknown class row means no slot data: show an empty pool.
            return zeros
        return tuple(
            max(total - used, 0)
            for total, used in zip(totals, character.spell_slots_used, strict=True)
        )

    def get_events(self, game_id: GameId) -> list[EventEnvelope]:
        self._game(game_id)
        return self._events.get_events(game_id)
