# tests/application/test_game_service.py
import dataclasses
from pathlib import Path

import pytest

from application.commands import (
    AddCharacterCommand,
    CreateGameCommand,
    SubmitActionCommand,
    SubmitReactionCommand,
    WeaponSpec,
)
from application.game_service import GameService
from application.views import PendingReactionView
from application.world_catalog import BattleMap
from domain.character.inventory import ItemCategory
from domain.combat.state import ReactionSpellTrigger, ReadiedActionTrigger
from domain.common.errors import (
    CombatNotActiveError,
    GameNotFoundError,
    GameNotRunningError,
    InsufficientResourceError,
    InvalidActionError,
    ValidationError,
)
from domain.common.ids import CharacterId, GameId
from domain.rules.classes import ClassData
from domain.rules.errors import UnknownRuleEntry
from domain.rules.dice import DiceRoller
from domain.space.board import Board, Spawns
from domain.space.square import Square
from infrastructure.events.in_memory import InMemoryEventRepository
from infrastructure.persistence.in_memory import InMemoryGameRepository


def _service() -> GameService:
    event_store = InMemoryEventRepository()
    return GameService(InMemoryGameRepository(event_store), event_store)


def _fighter_command(name: str = "Arin", range_ft: int = 5) -> AddCharacterCommand:
    return AddCharacterCommand(
        name=name,
        character_type="player",
        character_class="fighter",
        level=1,
        strength=16,
        dexterity=13,
        constitution=15,
        intelligence=10,
        wisdom=12,
        charisma=9,
        armor_class=16,
        speed_ft=30,
        max_hp=12,
        weapon=WeaponSpec(
            weapon_id="longsword",
            name="Longsword",
            damage_die_count=1,
            damage_die_size=8,
            range_ft=range_ft,
        ),
    )


def _goblin_command(name: str = "Goblin", range_ft: int = 5) -> AddCharacterCommand:
    return AddCharacterCommand(
        name=name,
        character_type="enemy",
        level=1,
        strength=8,
        dexterity=14,
        constitution=10,
        intelligence=10,
        wisdom=8,
        charisma=8,
        armor_class=13,
        speed_ft=30,
        max_hp=7,
        weapon=WeaponSpec(
            weapon_id="scimitar",
            name="Scimitar",
            damage_die_count=1,
            damage_die_size=6,
            range_ft=range_ft,
        ),
    )


def _started_game(
    seed: int = 42,
) -> tuple[GameService, GameId, CharacterId, CharacterId]:
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=seed, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command())
    goblin_id = service.add_character(game_id, _goblin_command())
    service.start_combat(game_id)
    return service, game_id, arin_id, goblin_id


def _seed_with_rolls(rolls: list[int]) -> int:
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


def test_create_game_emits_game_created_and_persists() -> None:
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=42, campaign_name="Ruins"))

    view = service.get_view(game_id)
    assert view.status == "created"
    assert view.campaign_name == "Ruins"
    assert view.combat is None
    assert view.party == []

    events = service.get_events(game_id)
    assert [e.event_type for e in events] == ["game_created"]
    assert events[0].payload["seed"] == 42


def test_get_view_raises_for_unknown_game() -> None:
    service = _service()
    with pytest.raises(GameNotFoundError):
        service.get_view(GameId.generate())


def test_start_combat_emits_expected_events_and_view() -> None:
    service, game_id, arin_id, goblin_id = _started_game()

    view = service.get_view(game_id)
    assert view.status == "running"
    assert [c.id for c in view.party] == [str(arin_id)]
    assert [c.id for c in view.enemies] == [str(goblin_id)]
    assert view.combat is not None
    assert view.combat.status == "active"
    assert view.combat.round_number == 1
    assert view.combat.active_actor_id in {str(arin_id), str(goblin_id)}
    assert len(view.combat.initiative_order) == 2

    types = [e.event_type for e in service.get_events(game_id)]
    assert types[0] == "game_created"
    assert "game_started" in types
    assert types.count("initiative_rolled") == 2
    assert "combat_started" in types
    assert types[-1] == "turn_started"


def test_add_character_rejected_after_combat_starts() -> None:
    service, game_id, _, _ = _started_game()
    with pytest.raises(ValidationError):
        service.add_character(game_id, _fighter_command("Late"))


def test_submit_action_rejects_wrong_turn_without_side_effects() -> None:
    service, game_id, arin_id, goblin_id = _started_game()
    view = service.get_view(game_id)
    assert view.combat is not None
    active = view.combat.active_actor_id
    assert active is not None
    actor_id = goblin_id if active == str(arin_id) else arin_id
    target_id = arin_id if actor_id is goblin_id else goblin_id

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=actor_id,
            action_type="attack",
            target_id=target_id,
        )
    )

    assert report.accepted is False
    assert report.error_code == "not_your_turn"
    assert any(e.event_type == "action_rejected" for e in report.events)
    assert report.view.combat is not None
    assert report.view.combat.active_actor_id == active  # turn did not advance


def test_submit_unknown_action_type_raises() -> None:
    service, game_id, arin_id, _ = _started_game()
    with pytest.raises(InvalidActionError):
        service.submit_action(
            SubmitActionCommand(
                game_id=game_id, actor_id=arin_id, action_type="teleport"
            )
        )


def test_submit_action_requires_a_running_game() -> None:
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1))
    arin_id = service.add_character(game_id, _fighter_command())
    goblin_id = service.add_character(game_id, _goblin_command())
    with pytest.raises(GameNotRunningError):
        service.submit_action(
            SubmitActionCommand(
                game_id=game_id,
                actor_id=arin_id,
                action_type="attack",
                target_id=goblin_id,
            )
        )


def test_run_enemy_turns_requires_active_combat() -> None:
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1))
    with pytest.raises(CombatNotActiveError):
        service.run_active_enemy_turns(game_id)


def test_submit_action_runs_enemy_chain_and_stops_at_party() -> None:
    # Rolls: initiative 10 and 10 (goblin wins the DEX tiebreak), then a hit.
    seed = _seed_with_rolls([10, 10, 15])
    service, game_id, arin_id, goblin_id = _started_game(seed=seed)
    view = service.get_view(game_id)
    assert view.combat is not None
    assert view.combat.active_actor_id == str(goblin_id)

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=goblin_id,
            action_type="attack",
            target_id=arin_id,
        )
    )

    assert report.accepted is True
    assert report.game_over is False
    types = [e.event_type for e in report.events]
    assert "attack_requested" in types
    assert "attack_resolved" in types
    assert "damage_applied" in types
    assert types.count("turn_ended") == 1
    assert types[-1] == "turn_started"
    assert report.view.combat is not None
    assert report.view.combat.active_actor_id == str(arin_id)


def test_get_view_projects_the_battle_map() -> None:
    event_store = InMemoryEventRepository()
    battle_map = BattleMap(
        board=Board(
            width=10,
            height=10,
            # This pair iterates (9, 0) then (0, 9) out of the frozenset, so the
            # sorted assertion below actually pins the projection's sort.
            walls=frozenset({Square(0, 9), Square(9, 0)}),
        ),
        spawns=Spawns(party=(Square(0, 0),), enemies=(Square(4, 0),)),
    )
    service = GameService(
        InMemoryGameRepository(event_store), event_store, battle_map=battle_map
    )
    game_id = service.create_game(CreateGameCommand(seed=1))
    arin_id = service.add_character(game_id, _fighter_command())
    goblin_id = service.add_character(game_id, _goblin_command())

    view = service.start_combat(game_id)

    assert view.combat is not None
    board_view = view.combat.map
    assert board_view is not None
    assert board_view.width == 10
    assert board_view.height == 10
    assert board_view.walls == ((0, 9), (9, 0)), "walls must be sorted"
    assert board_view.positions == {
        str(arin_id): (0, 0),
        str(goblin_id): (4, 0),
    }


def test_get_view_omits_the_map_without_a_board() -> None:
    event_store = InMemoryEventRepository()
    service = GameService(InMemoryGameRepository(event_store), event_store)
    game_id = service.create_game(CreateGameCommand(seed=1))
    service.add_character(game_id, _fighter_command())
    service.add_character(game_id, _goblin_command())

    view = service.start_combat(game_id)

    assert view.combat is not None
    assert view.combat.map is None


def _battle_map() -> BattleMap:
    return BattleMap(
        board=Board(width=10, height=10),
        spawns=Spawns(party=(Square(0, 0),), enemies=(Square(4, 0),)),
    )


def test_start_combat_places_combatants_on_the_encounter_map() -> None:
    event_store = InMemoryEventRepository()
    service = GameService(
        InMemoryGameRepository(event_store), event_store, battle_map=_battle_map()
    )
    game_id = service.create_game(CreateGameCommand(seed=1))
    service.add_character(game_id, _fighter_command())
    service.add_character(game_id, _goblin_command())

    view = service.start_combat(game_id)

    assert view.combat is not None
    assert view.combat.map is not None
    assert view.combat.map.positions, "combatants must start on spawn squares"


class _FiveFiveRuleset:
    """A Ruleset stub carrying only the diagonal rule the engine reads.

    R9 widened the view path (spell slots per character), so character_class
    answers with a non-caster row — every other spell accessor is unused here.
    """

    ruleset_id = "test-5_5_5"
    diagonal_rule = "5_5_5"

    def weapon(self, weapon_id: str) -> object:
        raise AssertionError("not used in this test")

    def statblock(self, statblock_id: str) -> object:
        raise AssertionError("not used in this test")

    def armor(self, armor_id: str) -> object:
        raise UnknownRuleEntry("armor", armor_id)

    def character_class(self, class_id: str) -> ClassData:
        return ClassData(class_id=class_id, name=class_id.title(), hit_die_size=10)

    def spell(self, spell_id: str) -> object:
        raise AssertionError("not used in this test")

    def spells_for(self, class_id: str) -> object:
        raise AssertionError("not used in this test")

    def starting_spells(self, class_id: str) -> object:
        raise AssertionError("not used in this test")

    def slot_table(self, caster_type: str, level: int) -> object:
        raise AssertionError("not used in this test")


def _diagonal_service(*, ruleset: object) -> tuple[GameService, GameId]:
    event_store = InMemoryEventRepository()
    battle_map = BattleMap(
        board=Board(width=10, height=10),
        spawns=Spawns(party=(Square(0, 0),), enemies=(Square(2, 2),)),
    )
    service = GameService(
        InMemoryGameRepository(event_store),
        event_store,
        battle_map=battle_map,
        ruleset=ruleset,  # type: ignore[arg-type]
    )
    game_id = service.create_game(CreateGameCommand(seed=1))
    service.add_character(game_id, _fighter_command(range_ft=10))
    service.add_character(game_id, _goblin_command(range_ft=10))
    return service, game_id


def test_the_default_diagonal_rule_rejects_two_diagonal_steps() -> None:
    service, game_id = _diagonal_service(ruleset=None)
    view = service.start_combat(game_id)
    assert view.combat is not None
    actor_id = CharacterId(str(view.combat.active_actor_id))
    view = service.get_view(game_id)
    side = view.party if str(actor_id) in {m.id for m in view.party} else view.enemies
    foes = view.enemies if side is view.party else view.party
    target_id = CharacterId(foes[0].id)

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=actor_id,
            action_type="attack",
            target_id=target_id,
        )
    )

    assert report.accepted is False
    assert any(e.event_type == "action_rejected" for e in report.events)


def test_the_rulesets_diagonal_rule_reaches_grid_combat() -> None:
    service, game_id = _diagonal_service(ruleset=_FiveFiveRuleset())
    view = service.start_combat(game_id)
    assert view.combat is not None
    actor_id = CharacterId(str(view.combat.active_actor_id))
    view = service.get_view(game_id)
    side = view.party if str(actor_id) in {m.id for m in view.party} else view.enemies
    foes = view.enemies if side is view.party else view.party
    target_id = CharacterId(foes[0].id)

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=actor_id,
            action_type="attack",
            target_id=target_id,
        )
    )

    assert report.accepted is True
    assert any(e.event_type == "attack_resolved" for e in report.events)


def test_submit_dodge_advances_the_turn_and_runs_enemies() -> None:
    service, game_id, arin_id, _goblin_id = _started_game(seed=42)
    report = service.submit_action(
        SubmitActionCommand(game_id=game_id, actor_id=arin_id, action_type="dodge")
    )
    assert report.accepted is True
    assert any(e.event_type == "dodge_resolved" for e in report.events)
    # The turn advanced: the report's view shows a fresh active actor
    # (enemy turns chain automatically), and no exception escaped.
    assert report.view.combat is not None


def test_deferral_is_scoped_to_one_game() -> None:
    """Deferral registered for game A must not stop game B's enemy chain,
    even when both games happen to use the same actor id."""
    service = _service()
    game_a = service.create_game(CreateGameCommand(seed=42, campaign_name="A"))
    arin_a = service.add_character(game_a, _fighter_command())
    goblin_a = service.add_character(game_a, _goblin_command())
    service.start_combat(game_a)
    service.defer_turns_to(game_a, [str(goblin_a)])

    game_b = service.create_game(CreateGameCommand(seed=42, campaign_name="B"))
    arin_b = service.add_character(game_b, _fighter_command())
    goblin_b = service.add_character(game_b, _goblin_command())
    # Give game B the same actor ids as game A while the roster is still open.
    game = service._game(game_b)
    for new_id, old_id in ((arin_a, arin_b), (goblin_a, goblin_b)):
        character = game.characters.pop(old_id)
        character.id = new_id
        game.characters[new_id] = character
    game.party_ids = [arin_a]
    game.enemy_ids = [goblin_a]
    service.start_combat(game_b)

    # Game B's goblin is NOT deferred: after the fighter dodges, the enemy
    # chain consumes the goblin's turn (its attack resolves) and the turn
    # comes back around to the fighter.
    report = service.submit_action(
        SubmitActionCommand(game_id=game_b, actor_id=arin_a, action_type="dodge")
    )
    types = [e.event_type for e in report.events]
    assert "attack_resolved" in types
    assert report.view.combat is not None
    assert report.view.combat.active_actor_id == str(arin_a)


def test_proposal_from_builds_generic_proposals() -> None:
    from domain.rules.actions import ActionType, GenericActionProposal

    service, game_id, arin_id, _goblin_id = _started_game(seed=42)
    command = SubmitActionCommand(
        game_id=game_id, actor_id=arin_id, action_type="dodge"
    )
    proposal = service._proposal_from(command)
    assert isinstance(proposal, GenericActionProposal)
    assert proposal.action_type is ActionType.DODGE


def test_proposal_from_rejects_unknown_action_type() -> None:
    from domain.common.errors import InvalidActionError

    service, game_id, arin_id, _goblin_id = _started_game(seed=42)
    command = SubmitActionCommand(
        game_id=game_id, actor_id=arin_id, action_type="cartwheel"
    )
    with pytest.raises(InvalidActionError):
        service._proposal_from(command)


def test_proposal_from_rejects_unknown_ability_string() -> None:
    from domain.common.errors import InvalidActionError

    service, game_id, arin_id, _goblin_id = _started_game(seed=42)
    command = SubmitActionCommand(
        game_id=game_id, actor_id=arin_id, action_type="ability_check",
        ability="pizzazz",
    )
    with pytest.raises(InvalidActionError):
        service._proposal_from(command)


def test_proposal_from_rejects_unknown_skill_string() -> None:
    from domain.common.errors import InvalidActionError

    service, game_id, arin_id, _goblin_id = _started_game(seed=42)
    command = SubmitActionCommand(
        game_id=game_id, actor_id=arin_id, action_type="ability_check",
        skill="flying",
    )
    with pytest.raises(InvalidActionError):
        service._proposal_from(command)


def test_proposal_from_passes_the_skill_through() -> None:
    from domain.rules.actions import ActionType, GenericActionProposal
    from domain.rules.skills import SkillType

    service, game_id, arin_id, _goblin_id = _started_game(seed=42)
    command = SubmitActionCommand(
        game_id=game_id, actor_id=arin_id, action_type="ability_check",
        skill="perception",
    )
    proposal = service._proposal_from(command)
    assert isinstance(proposal, GenericActionProposal)
    assert proposal.action_type is ActionType.ABILITY_CHECK
    assert proposal.skill is SkillType.PERCEPTION


# --- Dying turns (R5 task 5) -------------------------------------------------


def _seat_dying_actor(service, game_id, actor_id) -> None:
    """Force the actor to 0 hp/unconscious/dying and seat them as active."""
    from domain.combat.state import DeathSaveTracker
    from domain.rules.conditions import ActiveCondition, ConditionType

    game = service._game(game_id)
    combat = service._combats[game_id]
    actor = game.characters[actor_id]
    actor.apply_damage(actor.hit_points.current)
    actor.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))
    combat.dying[actor_id] = DeathSaveTracker()
    combat.turn_index = [
        i for i, e in enumerate(combat.entries) if e.character_id == actor_id
    ][0]


def test_submit_action_on_a_dying_actor_auto_passes_the_turn() -> None:
    # Review Focus 3: a dying actor submits no proposal; the turn runs (the
    # death save rolls at its end) and the enemy chain follows.
    service, game_id, arin_id, goblin_id = _started_game(seed=42)
    _seat_dying_actor(service, game_id, arin_id)

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=arin_id,
            action_type="attack",
            target_id=goblin_id,
        )
    )

    assert report.accepted is True
    types = [e.event_type for e in report.events]
    assert "death_save_resolved" in types
    # The chain attacks the dying member too (down-but-not-dead is a legal
    # target; R5 final review) — here the goblin's swing misses (seed 42).
    assert "attack_resolved" in types
    view = service.get_view(game_id)
    assert view.combat is not None
    # Two combatants: after the dying actor's auto-pass and the goblin's
    # passed turn, the wrap seats Arin again in round 2.
    assert view.combat.round_number == 2


def test_submit_action_on_a_dying_actor_gives_the_enemy_chain_their_turns() -> None:
    service, game_id, arin_id, goblin_id = _started_game(seed=42)
    _seat_dying_actor(service, game_id, arin_id)

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=arin_id,
            action_type="dodge",
            target_id=None,
        )
    )

    types = [e.event_type for e in report.events]
    assert "dodge_resolved" not in types
    # The goblin's turn ran after the dying actor's auto-pass.
    started = [
        e.payload["actor_id"] for e in report.events if e.event_type == "turn_started"
    ]
    assert str(goblin_id) in started


def test_the_enemy_chain_finishes_off_a_downed_party() -> None:
    # Final-review hang fix: with every party member down, the enemy still
    # attacks (the policy targets down-but-not-dead opponents), and the
    # third death-save failure ends the combat with the enemies winning —
    # instead of the chain passing turns forever.
    service, game_id, arin_id, goblin_id = _started_game(seed=42)
    game = service._game(game_id)
    combat = service._combats[game_id]
    from domain.combat.state import DeathSaveTracker
    from domain.rules.conditions import ActiveCondition, ConditionType

    arin = game.characters[arin_id]
    arin.apply_damage(arin.hit_points.current)
    arin.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))
    combat.dying[arin_id] = DeathSaveTracker(failures=2)
    combat.turn_index = [
        i for i, e in enumerate(combat.entries) if e.character_id == goblin_id
    ][0]

    report = service.run_active_enemy_turns(game_id)
    # The goblin's attack misses (seed 42); the party side is seated next, so
    # the dying member's own auto-passed turn rolls the third death-save
    # failure and ends the fight.
    assert report.game_over is False
    report = service.yield_turn(game_id)

    assert report.game_over is True
    assert game.characters[arin_id].is_dead()
    assert game.status.value == "ended"
    resolved = [
        e for e in report.events if e.event_type == "death_save_resolved"
    ][0]
    assert resolved.payload["success"] is False
    ended = [e for e in report.events if e.event_type == "combat_ended"][0]
    assert ended.payload["winner_side"] == "enemies"


def test_submit_action_accepts_stabilize_at_the_boundary() -> None:
    # R5 Task 6: "stabilize" joins the generic action types, so the boundary
    # routes it to the engine instead of raising InvalidActionError. The
    # seeded fight has no dying combatant, so the engine rejects it — with a
    # domain rejection, not an unsupported-action-type error.
    service, game_id, arin_id, _ = _started_game()
    view = service.get_view(game_id)
    assert view.combat is not None
    actor_id = (
        str(arin_id)
        if view.combat.active_actor_id == str(arin_id)
        else view.combat.active_actor_id
    )

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id, actor_id=actor_id, action_type="stabilize"
        )
    )

    assert report.accepted is False
    assert report.error_code in ("invalid_target", "not_your_turn")


# --- Long rest (R5 task 7) ----------------------------------------------------


def test_long_rest_heals_the_party_to_full() -> None:
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command())
    game = service._game(game_id)
    game.characters[arin_id].apply_damage(7)

    report = service.long_rest(game_id)

    assert report.accepted is True
    assert report.game_over is False
    assert game.characters[arin_id].hit_points.current == 12
    types = [e.event_type for e in report.events]
    assert "healing_applied" in types
    assert "long_rest_completed" in types
    completed = [
        e for e in report.events if e.event_type == "long_rest_completed"
    ][0]
    assert completed.payload["character_ids"] == [str(arin_id)]
    applied = [e for e in report.events if e.event_type == "healing_applied"][0]
    assert applied.payload["hp_before"] == 5
    assert applied.payload["hp_after"] == 12
    assert applied.payload["amount"] == 7


def test_long_rest_rejects_while_combat_is_active() -> None:
    service, game_id, _arin, _goblin = _started_game()

    with pytest.raises(InvalidActionError):
        service.long_rest(game_id)


def test_long_rest_with_a_fully_healed_party_lists_no_one() -> None:
    # Decision: LongRestCompleted lists the members who RECEIVED healing;
    # a fully-healed party completes the rest with an empty id list.
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    service.add_character(game_id, _fighter_command())

    report = service.long_rest(game_id)

    assert report.accepted is True
    completed = [
        e for e in report.events if e.event_type == "long_rest_completed"
    ][0]
    assert completed.payload["character_ids"] == []
    assert not [e for e in report.events if e.event_type == "healing_applied"]


def test_long_rest_without_any_combat_succeeds() -> None:
    # No combat was ever opened for this game: the party may rest.
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    service.add_character(game_id, _fighter_command())
    assert service._combats.get(game_id) is None

    report = service.long_rest(game_id)

    assert report.accepted is True


def test_long_rest_after_a_combat_has_ended_succeeds() -> None:
    # A finished (ENDED) combat is not active: the party may rest.
    # (Staged directly, like the other combat-state tests in this file.)
    from domain.combat.state import CombatStatus

    service, game_id, _arin, _goblin = _started_game()
    service._combats[game_id].status = CombatStatus.ENDED

    report = service.long_rest(game_id)

    assert report.accepted is True


def test_long_rest_stands_a_zero_hp_member_up() -> None:
    # A member raised from 0 hp loses unconscious (spec §3: any path that
    # raises hp above 0) with a condition_removed event, reason "removed".
    from domain.rules.conditions import ActiveCondition, ConditionType

    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command())
    game = service._game(game_id)
    member = game.characters[arin_id]
    member.apply_damage(member.hit_points.current)
    member.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))

    report = service.long_rest(game_id)

    assert report.accepted is True
    assert member.hit_points.current == 12
    assert not member.has_condition(ConditionType.UNCONSCIOUS)
    removed = [
        e for e in report.events if e.event_type == "condition_removed"
    ]
    assert len(removed) == 1
    assert removed[0].payload["reason"] == "removed"
    assert removed[0].payload["condition_type"] == "unconscious"


# --- Inventory service paths (R7 task 4) --------------------------------------


def _quiet_game() -> tuple[GameService, GameId, CharacterId, CharacterId]:
    """A game with a fighter and a goblin, no combat started."""
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command())
    goblin_id = service.add_character(game_id, _goblin_command())
    return service, game_id, arin_id, goblin_id


def _kill(service: GameService, game_id: GameId, cid: CharacterId) -> None:
    """Stage a confirmed death directly (the rules engine does this in play)."""
    game = service._game(game_id)
    character = game.characters[cid]
    character.apply_damage(character.hit_points.current)
    character.mark_dead()


def _stabilize(service: GameService, game_id: GameId, cid: CharacterId) -> None:
    """Stage 0 hp + unconscious WITHOUT death (dying/stabilized, not dead)."""
    from domain.rules.conditions import ActiveCondition, ConditionType

    game = service._game(game_id)
    character = game.characters[cid]
    character.apply_damage(character.hit_points.current)
    character.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))


def test_add_item_records_item_gained_and_persists_stats() -> None:
    service, game_id, arin_id, _ = _quiet_game()

    service.add_item(
        game_id,
        arin_id,
        "potion",
        "Potion of Healing",
        category="consumable",
        healing=5,
        weight_lbs=0.5,
    )

    game = service._game(game_id)
    item = game.characters[arin_id].inventory.get_item("potion")
    assert item is not None
    assert item.quantity == 1
    assert item.category is ItemCategory.CONSUMABLE
    assert item.healing == 5
    assert item.weight_lbs == 0.5
    gained = [
        e for e in service.get_events(game_id) if e.event_type == "item_gained"
    ]
    assert len(gained) == 1
    assert gained[0].payload["character_id"] == str(arin_id)
    assert gained[0].payload["item_id"] == "potion"
    assert gained[0].payload["quantity"] == 1


def test_add_item_builds_a_weapon_item_from_a_weapon_spec() -> None:
    service, game_id, arin_id, _ = _quiet_game()

    service.add_item(
        game_id,
        arin_id,
        "javelin",
        "Javelin",
        category="weapon",
        weapon=WeaponSpec(
            weapon_id="javelin",
            name="Javelin",
            damage_die_count=1,
            damage_die_size=6,
            ability="strength",
            range_ft=30,
        ),
    )

    item = service._game(game_id).characters[arin_id].inventory.get_item("javelin")
    assert item is not None
    assert item.category is ItemCategory.WEAPON
    assert item.weapon is not None
    assert item.weapon.damage_die_size == 6
    assert item.weapon.range_ft == 30


def test_add_item_over_capacity_rejects_with_nothing_added() -> None:
    # Review Focus 3: a str-16 fighter caps at 240 lbs; a 250 lb anvil does
    # not fit and the rejection leaves the inventory untouched.
    service, game_id, arin_id, _ = _quiet_game()

    with pytest.raises(InsufficientResourceError):
        service.add_item(
            game_id, arin_id, "anvil", "Anvil", weight_lbs=250
        )

    inventory = service._game(game_id).characters[arin_id].inventory
    assert inventory.get_item("anvil") is None
    assert inventory.weight_lbs() == 0.0
    assert not [
        e for e in service.get_events(game_id) if e.event_type == "item_gained"
    ]


def test_add_item_for_an_unknown_character_rejects() -> None:
    service, game_id, _, _ = _quiet_game()
    with pytest.raises(InvalidActionError):
        service.add_item(game_id, CharacterId.generate(), "torch", "Torch")


def test_add_item_rejects_an_unknown_category() -> None:
    service, game_id, arin_id, _ = _quiet_game()
    with pytest.raises(ValidationError):
        service.add_item(
            game_id, arin_id, "torch", "Torch", category="relic"
        )


def test_add_gold_credits_the_purse_without_an_event() -> None:
    # Decision: NO event for gold — gold totals are visible state, and the
    # loot transfer is recorded on the gaining side via ItemGained("gold").
    service, game_id, arin_id, _ = _quiet_game()

    service.add_gold(game_id, arin_id, 50)

    assert service._game(game_id).characters[arin_id].inventory.gold == 50
    types = [e.event_type for e in service.get_events(game_id)]
    assert types == ["game_created"]


def test_add_gold_rejects_a_negative_amount() -> None:
    service, game_id, arin_id, _ = _quiet_game()
    with pytest.raises(ValidationError):
        service.add_gold(game_id, arin_id, -1)


def test_loot_item_moves_the_whole_stack_from_a_dead_source() -> None:
    # Decision: loot moves the WHOLE stack of that item_id.
    service, game_id, arin_id, goblin_id = _quiet_game()
    service.add_item(game_id, goblin_id, "torch", "Torch", quantity=3)
    _kill(service, game_id, goblin_id)

    service.loot(game_id, arin_id, goblin_id, item_id="torch")

    game = service._game(game_id)
    assert game.characters[arin_id].inventory.get_item("torch").quantity == 3
    assert game.characters[goblin_id].inventory.get_item("torch") is None
    gained = [
        e
        for e in service.get_events(game_id)
        if e.event_type == "item_gained"
        and e.payload["character_id"] == str(arin_id)
    ]
    assert len(gained) == 1
    assert gained[0].payload["item_id"] == "torch"
    assert gained[0].payload["quantity"] == 3


def test_loot_from_a_merely_defeated_source_rejects() -> None:
    # Review Focus 4: a stabilized (0 hp, not dead) goblin is not lootable.
    service, game_id, arin_id, goblin_id = _quiet_game()
    service.add_item(game_id, goblin_id, "torch", "Torch", quantity=3)
    _stabilize(service, game_id, goblin_id)

    with pytest.raises(InvalidActionError):
        service.loot(game_id, arin_id, goblin_id, item_id="torch")

    game = service._game(game_id)
    assert game.characters[goblin_id].inventory.get_item("torch").quantity == 3
    assert game.characters[arin_id].inventory.get_item("torch") is None


def test_loot_gold_moves_the_whole_purse() -> None:
    service, game_id, arin_id, goblin_id = _quiet_game()
    service.add_gold(game_id, goblin_id, 50)
    _kill(service, game_id, goblin_id)

    service.loot(game_id, arin_id, goblin_id, gold=True)

    game = service._game(game_id)
    assert game.characters[arin_id].inventory.gold == 50
    assert game.characters[goblin_id].inventory.gold == 0
    gained = [
        e
        for e in service.get_events(game_id)
        if e.event_type == "item_gained"
        and e.payload["character_id"] == str(arin_id)
    ]
    assert len(gained) == 1
    assert gained[0].payload["item_id"] == "gold"
    assert gained[0].payload["quantity"] == 50


def test_loot_over_capacity_rejects_with_nothing_moved() -> None:
    service, game_id, arin_id, goblin_id = _quiet_game()
    # The fighter (str 16 -> 240 lbs) is loaded to 200 lbs; the goblin
    # (str 8 -> 120 lbs) can hold a 100 lb chest. Looting it would put the
    # fighter at 300 lbs: rejected, both inventories untouched.
    service.add_item(game_id, arin_id, "anvil", "Anvil", weight_lbs=200)
    service.add_item(game_id, goblin_id, "chest", "Chest", weight_lbs=100)
    _kill(service, game_id, goblin_id)

    with pytest.raises(InsufficientResourceError):
        service.loot(game_id, arin_id, goblin_id, item_id="chest")

    game = service._game(game_id)
    assert game.characters[arin_id].inventory.get_item("chest") is None
    assert game.characters[arin_id].inventory.get_item("anvil").quantity == 1
    assert game.characters[goblin_id].inventory.get_item("chest").quantity == 1
    assert not [
        e
        for e in service.get_events(game_id)
        if e.event_type == "item_gained"
        and e.payload["character_id"] == str(arin_id)
        and e.payload["item_id"] == "chest"
    ]


def test_loot_rejects_an_unknown_looter_or_source() -> None:
    service, game_id, arin_id, goblin_id = _quiet_game()
    _kill(service, game_id, goblin_id)

    with pytest.raises(InvalidActionError):
        service.loot(game_id, CharacterId.generate(), goblin_id, item_id="torch")
    with pytest.raises(InvalidActionError):
        service.loot(game_id, arin_id, CharacterId.generate(), item_id="torch")


def test_loot_rejects_an_item_the_source_does_not_carry() -> None:
    service, game_id, arin_id, goblin_id = _quiet_game()
    _kill(service, game_id, goblin_id)

    with pytest.raises(InvalidActionError):
        service.loot(game_id, arin_id, goblin_id, item_id="sword")

    assert service._game(game_id).characters[arin_id].inventory.items == {}


def test_loot_needs_an_item_or_the_gold_flag() -> None:
    service, game_id, arin_id, goblin_id = _quiet_game()
    _kill(service, game_id, goblin_id)
    with pytest.raises(ValidationError):
        service.loot(game_id, arin_id, goblin_id)


# --- Progression service paths (R8 task 5) ------------------------------------


def _stage_xp(service: GameService, game_id: GameId, cid: CharacterId, xp: int) -> None:
    """Grant xp directly (a GM-granted award the auto-level path never saw)."""
    service._game(game_id).characters[cid].xp = xp


def test_created_characters_start_with_one_hit_die_per_level() -> None:
    # SRD: a character starts with one hit die per level; a fresh level-1
    # fighter has 1 die to spend on a short rest, a level-3 one has 3.
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command())
    veteran_id = service.add_character(
        game_id,
        AddCharacterCommand(
            name="Vera",
            character_type="player",
            character_class="fighter",
            level=3,
            strength=16,
            dexterity=13,
            constitution=15,
            intelligence=10,
            wisdom=12,
            charisma=9,
            armor_class=16,
            speed_ft=30,
            max_hp=28,
            weapon=WeaponSpec(
                weapon_id="longsword",
                name="Longsword",
                damage_die_count=1,
                damage_die_size=8,
                range_ft=5,
            ),
        ),
    )

    game = service._game(game_id)
    assert game.characters[arin_id].hit_dice_total == 1
    assert game.characters[veteran_id].hit_dice_total == 3


def test_level_up_rejects_xp_below_the_next_threshold() -> None:
    # XP_THRESHOLDS[1] = 300: a level-1 fighter with 299 xp is already at the
    # level his xp supports (level_from_xp(299) == 1) — rejected, no change.
    service, game_id, arin_id, _ = _quiet_game()
    _stage_xp(service, game_id, arin_id, 299)

    with pytest.raises(InvalidActionError):
        service.level_up(game_id, arin_id)

    member = service._game(game_id).characters[arin_id]
    assert member.level == 1
    assert member.hit_points.maximum == 12
    assert "level_gained" not in [
        e.event_type for e in service.get_events(game_id)
    ]


def test_level_up_rejects_when_already_at_level_for_xp() -> None:
    # Same condition seen from the auto-level side: xp 150 keeps the fighter
    # at level 1 (level_from_xp(150) == level) — "already at level for xp".
    service, game_id, arin_id, _ = _quiet_game()
    _stage_xp(service, game_id, arin_id, 150)

    with pytest.raises(InvalidActionError, match="already at level"):
        service.level_up(game_id, arin_id)


def test_level_up_rejects_a_max_level_character() -> None:
    service, game_id, arin_id, _ = _quiet_game()
    member = service._game(game_id).characters[arin_id]
    member.level = 20
    _stage_xp(service, game_id, arin_id, 10**9)

    with pytest.raises(InvalidActionError, match="max"):
        service.level_up(game_id, arin_id)


def test_level_up_rejects_a_character_without_a_class() -> None:
    # NPCs may be classless: no hit die exists to average, so no level.
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    npc_id = service.add_character(
        game_id,
        AddCharacterCommand(
            name="Quell",
            character_type="npc",
            character_class=None,
            level=1,
            strength=10,
            dexterity=10,
            constitution=10,
            intelligence=10,
            wisdom=10,
            charisma=10,
            armor_class=10,
            speed_ft=30,
            max_hp=4,
        ),
    )

    with pytest.raises(InvalidActionError):
        service.level_up(game_id, npc_id)


def test_level_up_applies_average_die_plus_con_and_records_level_gained() -> None:
    # Fighter (d10): average 6 + con 15 (+2) = 8 hp; xp 300 crosses the
    # level-2 threshold, so the manual path applies and records LevelGained.
    service, game_id, arin_id, _ = _quiet_game()
    member = service._game(game_id).characters[arin_id]
    dice_before = member.hit_dice_total
    _stage_xp(service, game_id, arin_id, 300)

    service.level_up(game_id, arin_id)

    member = service._game(game_id).characters[arin_id]
    assert member.level == 2  # proficiency derives from level: bonus 2
    assert member.hit_points.maximum == 20  # 12 + 8
    assert member.hit_points.current == 20
    assert member.hit_dice_total == dice_before + 1
    gained = [
        e for e in service.get_events(game_id) if e.event_type == "level_gained"
    ]
    assert len(gained) == 1
    assert gained[0].payload["character_id"] == str(arin_id)
    assert gained[0].payload["level"] == 2
    assert gained[0].payload["hp_gained"] == 8


def test_apply_asi_spends_pending_points_and_persists() -> None:
    # Decision: NO event — ability scores are visible state.
    service, game_id, arin_id, _ = _quiet_game()
    member = service._game(game_id).characters[arin_id]
    member.pending_asi = 2

    service.apply_asi(game_id, arin_id, {"strength": 1, "dexterity": 1})

    assert member.ability_scores.strength == 17
    assert member.ability_scores.dexterity == 14
    assert member.pending_asi == 0
    assert [e.event_type for e in service.get_events(game_id)] == ["game_created"]


def test_apply_asi_over_budget_rejects_with_nothing_consumed() -> None:
    service, game_id, arin_id, _ = _quiet_game()
    member = service._game(game_id).characters[arin_id]
    member.pending_asi = 1

    with pytest.raises(ValidationError):
        service.apply_asi(game_id, arin_id, {"strength": 2})

    assert member.ability_scores.strength == 16
    assert member.pending_asi == 1


def test_short_rest_rejects_during_active_combat() -> None:
    service, game_id, _, _ = _started_game()

    with pytest.raises(InvalidActionError):
        service.short_rest(game_id, 1)


def test_short_rest_rejects_a_negative_dice_count() -> None:
    service, game_id, _, _ = _quiet_game()

    with pytest.raises(InvalidActionError):
        service.short_rest(game_id, -1)


def test_short_rest_over_spend_rejects_with_nothing_changed() -> None:
    # Review Focus 5: an explicit reject, not a clamp — the fighter has only
    # 1 die available, so asking for 2 changes nothing at all.
    service, game_id, arin_id, _ = _quiet_game()
    member = service._game(game_id).characters[arin_id]
    member.hit_dice_total = 1
    member.apply_damage(6)

    with pytest.raises(InvalidActionError):
        service.short_rest(game_id, 2)

    assert member.hit_points.current == 6
    assert member.hit_dice_spent == 0
    assert [e.event_type for e in service.get_events(game_id)] == ["game_created"]


def test_short_rest_spends_dice_and_heals_the_seeded_sum() -> None:
    # Seed 1, fresh roller: the first call is roll(2, d10) — the same two
    # rolls a fresh DiceRoller(seed=1) produces here. Each die adds the con
    # modifier (+2), so healing = roll total + 4, clamped to the 12 hp max.
    service, game_id, arin_id, _ = _quiet_game()
    member = service._game(game_id).characters[arin_id]
    member.hit_dice_total = 3
    member.apply_damage(10)  # 12 -> 2 hp

    report = service.short_rest(game_id, 2)

    assert report.accepted is True
    expected = DiceRoller(seed=1).roll(2, 10).total + 4
    healed = min(expected, 12 - 2)  # clamped to the hp the member is missing
    assert member.hit_points.current == 2 + healed
    assert member.hit_dice_spent == 2
    spent = [
        e for e in report.events if e.event_type == "hit_dice_spent"
    ]
    assert len(spent) == 1
    assert spent[0].payload["character_id"] == str(arin_id)
    assert spent[0].payload["dice"] == 2
    assert spent[0].payload["healing"] == healed
    completed = [
        e for e in report.events if e.event_type == "short_rest_completed"
    ][0]
    assert completed.payload["character_ids"] == [str(arin_id)]


def test_short_rest_with_zero_dice_spent_still_completes() -> None:
    # A rest that spends nothing is legal: every living member is listed,
    # each with a zero-dice HitDiceSpent, and no rolls are consumed.
    service, game_id, arin_id, goblin_id = _quiet_game()
    game = service._game(game_id)
    game.characters[arin_id].hit_dice_total = 2
    game.characters[arin_id].apply_damage(4)

    report = service.short_rest(game_id, 0)

    assert report.accepted is True
    assert game.characters[arin_id].hit_points.current == 8
    spent = [e for e in report.events if e.event_type == "hit_dice_spent"]
    assert len(spent) == 1
    assert spent[0].payload["dice"] == 0
    assert spent[0].payload["healing"] == 0
    completed = [
        e for e in report.events if e.event_type == "short_rest_completed"
    ][0]
    assert completed.payload["character_ids"] == [str(arin_id)]


def test_short_rest_stands_a_zero_hp_member_up() -> None:
    from domain.rules.conditions import ActiveCondition, ConditionType

    service, game_id, arin_id, _ = _quiet_game()
    member = service._game(game_id).characters[arin_id]
    member.hit_dice_total = 2
    member.apply_damage(member.hit_points.current)
    member.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))

    report = service.short_rest(game_id, 1)

    assert report.accepted is True
    assert member.hit_points.current > 0
    assert not member.has_condition(ConditionType.UNCONSCIOUS)
    removed = [e for e in report.events if e.event_type == "condition_removed"]
    assert len(removed) == 1
    assert removed[0].payload["reason"] == "removed"


def test_long_rest_restores_hit_dice_to_half_the_total() -> None:
    # A long rest returns spent dice until half the total (min 1) is
    # available: total 4, spent 3 (1 available) -> 2 available (1 restored).
    service, game_id, arin_id, _ = _quiet_game()
    member = service._game(game_id).characters[arin_id]
    member.hit_dice_total = 4
    member.hit_dice_spent = 3

    service.long_rest(game_id)

    assert member.available_hit_dice() == 2


def test_long_rest_never_leaves_a_member_without_a_die() -> None:
    # Total 1, all spent: half the total floors to 0, but the minimum of one
    # available die applies.
    service, game_id, arin_id, _ = _quiet_game()
    member = service._game(game_id).characters[arin_id]
    member.hit_dice_total = 1
    member.hit_dice_spent = 1

    service.long_rest(game_id)

    assert member.available_hit_dice() == 1


def test_character_view_carries_xp_and_available_hit_dice() -> None:
    service, game_id, arin_id, _ = _quiet_game()
    member = service._game(game_id).characters[arin_id]
    member.xp = 450
    member.hit_dice_total = 2
    member.hit_dice_spent = 1

    view = service.get_view(game_id)

    hero = view.party[0]
    assert hero.xp == 450
    assert hero.hit_dice_available == 1


# --- Spellcasting service paths (R9 task 7) -----------------------------------

DATA_RULES = Path("data/rules/dnd5e-srd-5.2")


def _spell_service() -> GameService:
    """A service wired to the real SRD 5.2 ruleset (cast_spell needs it)."""
    from infrastructure.rules.loader import load_ruleset

    event_store = InMemoryEventRepository()
    return GameService(
        InMemoryGameRepository(event_store),
        event_store,
        ruleset=load_ruleset(DATA_RULES),
    )


def _wizard_command(
    name: str = "Wiz",
    level: int = 1,
    intelligence: int = 16,
    character_type: str = "player",
) -> AddCharacterCommand:
    return AddCharacterCommand(
        name=name,
        character_type=character_type,
        character_class="wizard",
        level=level,
        strength=10,
        dexterity=13,
        constitution=12,
        intelligence=intelligence,
        wisdom=10,
        charisma=10,
        armor_class=11,
        speed_ft=30,
        max_hp=8,
    )


def _spell_game(
    seed: int = 1,
) -> tuple[GameService, GameId, CharacterId, CharacterId]:
    """A started combat: wizard vs goblin, no board (fire_bolt needs none)."""
    service = _spell_service()
    game_id = service.create_game(CreateGameCommand(seed=seed, campaign_name="Ruins"))
    wiz_id = service.add_character(game_id, _wizard_command())
    gob_id = service.add_character(game_id, _goblin_command())
    service.start_combat(game_id)
    return service, game_id, wiz_id, gob_id


def _party_member(service: GameService, game_id: GameId, name: str):
    view = service.get_view(game_id)
    return next(member for member in view.party if member.name == name)


def test_wizard_creation_auto_prepares_starters() -> None:
    # starting_spells.toml seeds the caster's prepared list at creation; the
    # view exposes it with the remaining slot pool and concentration state.
    service = _spell_service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    service.add_character(game_id, _wizard_command())
    service.add_character(game_id, _fighter_command())

    wiz = _party_member(service, game_id, "Wiz")
    fighter = _party_member(service, game_id, "Arin")

    assert wiz.prepared_spells == ("fire_bolt", "magic_missile", "thunderwave")
    assert wiz.spell_slots == (2, 0, 0, 0, 0, 0, 0, 0, 0)
    assert wiz.concentrating_on is None
    # A non-caster shows an empty list and a zero pool.
    assert fighter.prepared_spells == ()
    assert fighter.spell_slots == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert fighter.concentrating_on is None


def test_cast_spell_through_service() -> None:
    service, game_id, wiz_id, gob_id = _spell_game(seed=1)
    view = service.get_view(game_id)
    assert view.combat is not None
    # Seed 1: initiative d20s 4 and 3 -> wizard 5 vs goblin 5, goblin's +2 dex
    # wins the tie. Dodge past the goblin's turn to seat the wizard.
    if view.combat.active_actor_id != str(wiz_id):
        service.yield_turn(game_id)
        view = service.get_view(game_id)
        assert view.combat is not None
    assert view.combat.active_actor_id == str(wiz_id)

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=wiz_id,
            action_type="cast_spell",
            spell_id="fire_bolt",
            target_id=gob_id,
        )
    )

    assert report.accepted is True
    types = [e.event_type for e in report.events]
    assert "spell_cast" in types
    assert "attack_resolved" in types
    # Seed 1's fire_bolt roll misses — a legal outcome; no damage event.
    assert "damage_applied" not in types
    # A cantrip spends no slot.
    assert "slot_spent" not in types


def test_cast_spell_spends_a_slot_and_the_view_shows_it() -> None:
    service, game_id, wiz_id, gob_id = _spell_game(seed=1)
    if service.get_view(game_id).combat.active_actor_id != str(wiz_id):
        service.yield_turn(game_id)

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=wiz_id,
            action_type="cast_spell",
            spell_id="magic_missile",
            target_id=gob_id,
        )
    )

    assert report.accepted is True
    types = [e.event_type for e in report.events]
    assert "slot_spent" in types
    spent = [e for e in report.events if e.event_type == "slot_spent"][0]
    assert spent.payload["level"] == 1
    assert spent.payload["remaining"] == 1
    wiz = _party_member(service, game_id, "Wiz")
    assert wiz.spell_slots == (1, 0, 0, 0, 0, 0, 0, 0, 0)


def test_cast_spell_defaults_the_slot_level_to_the_spell_base() -> None:
    # The command carries slot_level=0 for a leveled spell: the boundary
    # resolves the default to the spell's base level (1 for magic_missile),
    # so the cast consumes a first-level slot instead of being rejected.
    service, game_id, wiz_id, gob_id = _spell_game(seed=1)
    if service.get_view(game_id).combat.active_actor_id != str(wiz_id):
        service.yield_turn(game_id)

    proposal = service._proposal_from(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=wiz_id,
            action_type="cast_spell",
            spell_id="magic_missile",
            target_id=gob_id,
        )
    )

    assert proposal.slot_level == 1


def test_cast_spell_passes_origin_and_direction_through() -> None:
    from domain.space.square import Square

    service, game_id, wiz_id, gob_id = _spell_game(seed=1)

    proposal = service._proposal_from(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=wiz_id,
            action_type="cast_spell",
            spell_id="thunderwave",
            origin=(2, 5),
            direction="e",
        )
    )

    assert proposal.origin == Square(2, 5)
    assert proposal.direction == "e"


def test_cast_spell_passes_target_ids_through() -> None:
    service, game_id, wiz_id, gob_id = _spell_game(seed=1)

    proposal = service._proposal_from(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=wiz_id,
            action_type="cast_spell",
            spell_id="scorching_ray",
            slot_level=2,
            target_ids=(gob_id, wiz_id),
        )
    )

    assert proposal.target_ids == (gob_id, wiz_id)


def test_teleport_destination_threaded_from_command_and_api(monkeypatch) -> None:
    from fastapi.testclient import TestClient

    from interfaces.api.app import ActionRequest, create_app

    service, game_id, wiz_id, _ = _spell_game(seed=1)
    proposal = service._proposal_from(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=wiz_id,
            action_type="cast_spell",
            spell_id="misty_step",
            destination=(3, 4),
        )
    )
    assert proposal.destination == Square(3, 4)
    plain = service._proposal_from(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=wiz_id,
            action_type="cast_spell",
            spell_id="misty_step",
        )
    )
    assert plain.destination is None

    request = ActionRequest(action_type="cast_spell", destination=[2, 5])
    assert request.destination == [2, 5]

    # The API route threads the destination pair into SubmitActionCommand.
    captured: dict[str, tuple[int, int] | None] = {}
    original_submit = GameService.submit_action

    def capture(self, command: SubmitActionCommand):
        if command.action_type == "cast_spell":
            captured["destination"] = command.destination
            raise InvalidActionError("captured")
        return original_submit(self, command)

    monkeypatch.setattr(GameService, "submit_action", capture)
    client = TestClient(
        create_app(agent_mode="fake", gm_mode="fake"),
        raise_server_exceptions=False,
    )
    created = client.post(
        "/api/v1/games",
        json={"seed": 7},
        headers={"Idempotency-Key": "teleport-create"},
    )
    api_game_id = created.json()["game_id"]
    client.post(
        f"/api/v1/games/{api_game_id}/actions",
        json={"action_type": "cast_spell", "destination": [2, 3]},
        headers={"Idempotency-Key": "teleport-destination"},
    )
    assert captured["destination"] == (2, 3)


def test_cast_spell_requires_a_spell_id() -> None:
    service, game_id, wiz_id, _ = _spell_game(seed=1)
    with pytest.raises(InvalidActionError):
        service.submit_action(
            SubmitActionCommand(
                game_id=game_id, actor_id=wiz_id, action_type="cast_spell"
            )
        )


def test_prepare_spells_validates_count_and_membership() -> None:
    service, game_id, wiz_id, _ = _spell_game(seed=1)

    # A cleric spell is not on the wizard list.
    with pytest.raises(InvalidActionError, match="sacred_flame"):
        service.prepare_spells(game_id, wiz_id, ["sacred_flame", "fire_bolt"])
    # An unknown id is not castable at all.
    with pytest.raises(InvalidActionError, match="unknown spell"):
        service.prepare_spells(game_id, wiz_id, ["fire_bolt", "nope"])
    # prepared_count[0] = 0 plus the ability modifier, clamped to a minimum
    # of one: a level-1 wizard with intelligence 10 (mod +0) may prepare
    # exactly ONE leveled spell, so two are still over the cap.
    fresh = _spell_service()
    fresh_id = fresh.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    dim_id = fresh.add_character(fresh_id, _wizard_command("Dim", intelligence=10))
    with pytest.raises(InvalidActionError, match="prepared"):
        fresh.prepare_spells(fresh_id, dim_id, ["magic_missile", "thunderwave"])
    # A non-caster cannot prepare anything.
    fresh.add_character(fresh_id, _fighter_command())
    fighter_id = next(
        cid
        for cid in fresh._game(fresh_id).party_ids
        if fresh._game(fresh_id).characters[cid].character_class.value == "fighter"
    )
    with pytest.raises(InvalidActionError, match="cannot prepare"):
        fresh.prepare_spells(fresh_id, fighter_id, ["fire_bolt"])

    wiz = service._game(game_id).characters[wiz_id]
    assert wiz.prepared_spells == frozenset(
        {"fire_bolt", "magic_missile", "thunderwave"}
    ), "failed preparations must not change the seeded list"


def test_prepare_spells_caps_a_low_ability_caster_at_one_minimum() -> None:
    # SRD 5.2: a prepared caster prepares at least one spell. A level-1
    # wizard with intelligence 10 (prepared_count[0] = 0, mod +0) would
    # otherwise be stranded at a cap of 0; the runtime clamps to 1.
    fresh = _spell_service()
    fresh_id = fresh.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    dim_id = fresh.add_character(fresh_id, _wizard_command("Dim", intelligence=10))

    fresh.prepare_spells(fresh_id, dim_id, ["magic_missile"])

    dim = _party_member(fresh, fresh_id, "Dim")
    assert dim.prepared_spells == ("magic_missile",)


def test_prepare_spells_replaces_the_list_within_the_caps() -> None:
    # A legal re-preparation swaps the list: a level-1 wizard may hold 3
    # cantrips and 3 prepared spells (prepared_count[0] = 0 + int 16's +3).
    # Preparing fireball would be legal here too — preparation lists spells;
    # the slot table governs what can actually be cast.
    service, game_id, wiz_id, _ = _spell_game(seed=1)

    service.prepare_spells(
        game_id, wiz_id, ["fire_bolt", "magic_missile", "thunderwave"]
    )

    wiz = service._game(game_id).characters[wiz_id]
    assert wiz.knows_spell("magic_missile")
    assert wiz.knows_spell("thunderwave")
    assert wiz.knows_spell("fire_bolt")


def test_prepare_spells_rejects_an_unknown_character() -> None:
    service, game_id, _, _ = _spell_game(seed=1)
    with pytest.raises(InvalidActionError):
        service.prepare_spells(game_id, CharacterId.generate(), ["fire_bolt"])


def test_prepare_spells_requires_a_ruleset() -> None:
    # Without ruleset data the service cannot validate membership or counts.
    service, game_id, arin_id, _ = _quiet_game()
    with pytest.raises(InvalidActionError, match="ruleset"):
        service.prepare_spells(game_id, arin_id, ["fire_bolt"])


def test_long_rest_refills_the_slot_pool_in_the_view() -> None:
    from domain.combat.state import CombatStatus

    service, game_id, wiz_id, gob_id = _spell_game(seed=1)
    if service.get_view(game_id).combat.active_actor_id != str(wiz_id):
        service.yield_turn(game_id)
    service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=wiz_id,
            action_type="cast_spell",
            spell_id="magic_missile",
            target_id=gob_id,
        )
    )
    wiz = service._game(game_id).characters[wiz_id]
    assert wiz.spell_slots_used[0] == 1

    service._combats[game_id].status = CombatStatus.ENDED
    service.long_rest(game_id)

    assert service._game(game_id).characters[wiz_id].spell_slots_used == (0,) * 9
    assert _party_member(service, game_id, "Wiz").spell_slots == (2, 0, 0, 0, 0, 0, 0, 0, 0)


def test_loot_can_move_an_item_and_the_gold_together() -> None:
    # Decision: item_id and gold are independent branches; one call may do
    # both, each recording its own ItemGained.
    service, game_id, arin_id, goblin_id = _quiet_game()
    service.add_item(game_id, goblin_id, "torch", "Torch", quantity=2)
    service.add_gold(game_id, goblin_id, 25)
    _kill(service, game_id, goblin_id)

    service.loot(game_id, arin_id, goblin_id, item_id="torch", gold=True)

    game = service._game(game_id)
    looter = game.characters[arin_id].inventory
    assert looter.get_item("torch").quantity == 2
    assert looter.gold == 25
    assert game.characters[goblin_id].inventory.items == {}
    assert game.characters[goblin_id].inventory.gold == 0
    gained = [
        e
        for e in service.get_events(game_id)
        if e.event_type == "item_gained"
        and e.payload["character_id"] == str(arin_id)
    ]
    assert len(gained) == 2
    assert {(g.payload["item_id"], g.payload["quantity"]) for g in gained} == {
        ("torch", 2),
        ("gold", 25),
    }


# -- ritual casting (R9 9c) ------------------------------------------------


def _ritual_game() -> tuple[GameService, GameId, CharacterId]:
    """A created game with a wizard who has detect_magic prepared, no combat."""
    service = _spell_service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    wiz_id = service.add_character(game_id, _wizard_command())
    service.prepare_spells(
        game_id, wiz_id, ["fire_bolt", "magic_missile", "thunderwave", "detect_magic"]
    )
    return service, game_id, wiz_id


def test_ritual_cast_rejects_in_combat() -> None:
    service, game_id, wiz_id, gob_id = _spell_game(seed=1)
    service.prepare_spells(
        game_id, wiz_id, ["fire_bolt", "magic_missile", "thunderwave", "detect_magic"]
    )

    with pytest.raises(InvalidActionError):
        service.cast_ritual(game_id, wiz_id, "detect_magic")


def test_ritual_cast_spends_no_slot() -> None:
    service, game_id, wiz_id = _ritual_game()

    service.cast_ritual(game_id, wiz_id, "detect_magic")

    wiz = _party_member(service, game_id, "Wiz")
    assert wiz.spell_slots == (2, 0, 0, 0, 0, 0, 0, 0, 0)
    events = [
        e
        for e in service.get_events(game_id)
        if e.payload.get("spell_id") == "detect_magic"
    ]
    types = [e.event_type for e in events]
    assert "spell_cast" in types
    assert "spell_effect_applied" in types
    marker = next(e for e in events if e.event_type == "spell_effect_applied")
    assert marker.payload["kind"] == "utility"
    cast = next(e for e in events if e.event_type == "spell_cast")
    assert cast.payload["slot_level"] == 0


def test_ritual_cast_rejects_a_dead_or_defeated_caster() -> None:
    # The combat path rejects a defeated actor through validate_turn; the
    # ritual path bypasses it, so it needs its own guard (R9 review).
    service, game_id, wiz_id = _ritual_game()
    _kill(service, game_id, wiz_id)

    with pytest.raises(InvalidActionError):
        service.cast_ritual(game_id, wiz_id, "detect_magic")


def test_ritual_cast_rejects_a_dying_caster() -> None:
    # A merely-defeated (0 hp, dying) caster cannot ritually cast either —
    # the same is_defeated semantics the combat-path guard applies.
    service, game_id, wiz_id = _ritual_game()
    _stabilize(service, game_id, wiz_id)

    with pytest.raises(InvalidActionError):
        service.cast_ritual(game_id, wiz_id, "detect_magic")


def test_ritual_cast_rejects_a_non_ritual_spell() -> None:
    service, game_id, wiz_id = _ritual_game()

    with pytest.raises(InvalidActionError):
        service.cast_ritual(game_id, wiz_id, "magic_missile")


def test_ritual_cast_rejects_an_unknown_spell() -> None:
    service, game_id, wiz_id = _ritual_game()

    with pytest.raises(InvalidActionError):
        service.cast_ritual(game_id, wiz_id, "unknown_ritual")


# --- Bridge Task 2: the move action through the submit boundary ---------------


def _board_service(
    seed: int = 42,
) -> tuple[GameService, GameId, CharacterId, CharacterId]:
    """Fighter at (2,2), goblin at (3,2) on a 10x10 battle map."""
    event_store = InMemoryEventRepository()
    service = GameService(
        InMemoryGameRepository(event_store),
        event_store,
        battle_map=BattleMap(
            board=Board(width=10, height=10),
            spawns=Spawns(party=(Square(2, 2),), enemies=(Square(3, 2),)),
        ),
    )
    game_id = service.create_game(CreateGameCommand(seed=seed, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command())
    goblin_id = service.add_character(game_id, _goblin_command())
    service.start_combat(game_id)
    view = service.get_view(game_id)
    if view.combat is not None and view.combat.active_actor_id != str(arin_id):
        # Re-roll the seed until the fighter acts first (initiative is seeded).
        for next_seed in range(seed + 1, seed + 200):
            return _board_service(seed=next_seed)
    return service, game_id, arin_id, goblin_id


def test_submit_move_resolves_on_the_grid() -> None:
    service, game_id, arin_id, _goblin_id = _board_service()
    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id, actor_id=arin_id, action_type="move", square=(5, 2)
        )
    )
    assert report.accepted is True, report.reason
    assert any(e.event_type == "moved" for e in report.events)
    assert report.view.combat is not None
    assert report.view.combat.map is not None
    assert report.view.combat.map.positions[str(arin_id)] == (5, 2)


def test_submit_move_onto_an_occupied_square_is_rejected() -> None:
    service, game_id, arin_id, goblin_id = _board_service()
    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id, actor_id=arin_id, action_type="move", square=(3, 2)
        )
    )
    assert report.accepted is False
    assert "occupied" in report.reason
    assert report.view.combat is not None
    assert report.view.combat.map is not None
    assert report.view.combat.map.positions[str(arin_id)] == (2, 2)
    assert report.view.combat.map.positions[str(goblin_id)] == (3, 2)


def test_proposal_from_builds_a_move_proposal() -> None:
    from domain.rules.actions import ActionType, MoveProposal

    service, game_id, arin_id, _goblin_id = _board_service()
    command = SubmitActionCommand(
        game_id=game_id, actor_id=arin_id, action_type="move", square=(4, 2)
    )
    proposal = service._proposal_from(command)
    assert isinstance(proposal, MoveProposal)
    assert proposal.action_type is ActionType.MOVE
    assert proposal.square == Square(4, 2)


def test_proposal_from_requires_a_square_for_a_move() -> None:
    service, game_id, arin_id, _goblin_id = _board_service()
    command = SubmitActionCommand(game_id=game_id, actor_id=arin_id, action_type="move")
    with pytest.raises(InvalidActionError):
        service._proposal_from(command)


# --- Data-driven armor don via add_item (armor plan task 4) -------------------


def _armor_service() -> GameService:
    """A service wired to the real SRD 5.2 ruleset (armor_id needs it)."""
    from infrastructure.rules.loader import load_ruleset

    event_store = InMemoryEventRepository()
    return GameService(
        InMemoryGameRepository(event_store),
        event_store,
        ruleset=load_ruleset(DATA_RULES),
    )


def _dex16_fighter_command() -> AddCharacterCommand:
    import dataclasses

    return dataclasses.replace(_fighter_command(), dexterity=16)


def test_add_item_armor_path_builds_from_ruleset_data() -> None:
    service = _armor_service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _dex16_fighter_command())

    service.add_item(
        game_id, arin_id, "chain_shirt", None,
        category="armor", armor_id="chain_shirt",
    )

    item = service._game(game_id).characters[arin_id].inventory.get_item(
        "chain_shirt"
    )
    assert item is not None
    assert item.name == "Chain Shirt"
    assert item.category is ItemCategory.ARMOR
    assert item.armor_class == 13
    assert item.dex_cap == 2
    assert item.weight_lbs == 20.0
    assert item.armor_category.value == "medium"
    gained = [
        e for e in service.get_events(game_id) if e.event_type == "item_gained"
    ]
    assert len(gained) == 1


def test_add_item_armor_path_dons_and_sets_ac() -> None:
    # SRD 5.2: chain shirt 13 + DEX, capped at +2 — DEX 16 (+3) gives AC 15.
    service = _armor_service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _dex16_fighter_command())
    service.add_character(game_id, _goblin_command())
    service.add_item(
        game_id, arin_id, "chain_shirt", None,
        category="armor", armor_id="chain_shirt",
    )
    service.start_combat(game_id)

    # Wait out the goblin's initiative: dodge until the fighter is active.
    combat = service._combats[game_id]
    while combat.active_actor() != arin_id:
        service.submit_action(
            SubmitActionCommand(
                game_id=game_id, actor_id=combat.active_actor(),
                action_type="dodge",
            )
        )

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id, actor_id=arin_id, action_type="use_item",
            item_id="chain_shirt",
        )
    )
    assert report.accepted

    character = service._game(game_id).characters[arin_id]
    assert character.equipped_armor is not None
    assert character.equipped_armor.item_id == "chain_shirt"
    from domain.rules.defense import effective_ac

    assert effective_ac(character) == 15


def test_add_item_armor_path_rejects_hand_supplied_stats() -> None:
    service = _armor_service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _dex16_fighter_command())

    with pytest.raises(ValidationError):
        service.add_item(
            game_id, arin_id, "chain_shirt", None,
            armor_id="chain_shirt", armor_class=15,
        )

    inventory = service._game(game_id).characters[arin_id].inventory
    assert inventory.get_item("chain_shirt") is None
    assert not [
        e for e in service.get_events(game_id) if e.event_type == "item_gained"
    ]


def test_add_item_armor_path_rejects_wrong_category() -> None:
    service = _armor_service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _dex16_fighter_command())

    with pytest.raises(ValidationError):
        service.add_item(
            game_id, arin_id, "chain_shirt", None,
            category="misc", armor_id="chain_shirt",
        )


def test_add_item_armor_path_unknown_id_raises() -> None:
    service = _armor_service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _dex16_fighter_command())

    with pytest.raises(UnknownRuleEntry):
        service.add_item(
            game_id, arin_id, "mithril", None,
            category="armor", armor_id="mithril",
        )


def test_add_item_requires_a_name_off_the_armor_path() -> None:
    service, game_id, arin_id, _ = _quiet_game()
    with pytest.raises(ValidationError):
        service.add_item(game_id, arin_id, "torch", None)


# --- Reaction economy task 4: pending reaction wiring -------------------------


def _reaction_game(
    seed: int,
    *,
    fighter_range_ft: int = 5,
    goblin_hp: int = 7,
) -> tuple[GameService, GameId, CharacterId, CharacterId]:
    """Fighter at (2,2), goblin at (3,2), goblin active first.

    The seed is chosen so the goblin wins initiative, then moves out of the
    fighter's 5 ft reach, leaving a pending reaction owned by the party.
    """
    event_store = InMemoryEventRepository()
    service = GameService(
        InMemoryGameRepository(event_store),
        event_store,
        battle_map=BattleMap(
            board=Board(width=10, height=10),
            spawns=Spawns(party=(Square(2, 2),), enemies=(Square(3, 2),)),
        ),
    )
    game_id = service.create_game(CreateGameCommand(seed=seed, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command(range_ft=fighter_range_ft))
    goblin = dataclasses.replace(_goblin_command(), max_hp=goblin_hp)
    goblin_id = service.add_character(game_id, goblin)
    service.start_combat(game_id)
    view = service.get_view(game_id)
    assert view.combat is not None
    assert view.combat.active_actor_id == str(goblin_id), (
        "seed must give the goblin initiative first"
    )
    return service, game_id, arin_id, goblin_id


# Arin rolls 5 (total 6), goblin rolls 10 (total 12): goblin acts first.
_GOBLIN_FIRST_SEED = _seed_with_rolls([5, 10])


def _goblin_moves_out_of_reach(
    service: GameService,
    game_id: GameId,
    arin_id: CharacterId,
    goblin_id: CharacterId,
) -> None:
    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id, actor_id=goblin_id, action_type="move", square=(4, 2)
        )
    )
    assert report.accepted is True, report.reason
    combat = service._combats[game_id]
    assert [trigger.enemy_id for trigger in combat.pending_reactions] == [arin_id]


def test_move_out_of_reach_surfaces_pending_reaction() -> None:
    service, game_id, arin_id, goblin_id = _reaction_game(_GOBLIN_FIRST_SEED)

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id, actor_id=goblin_id, action_type="move", square=(4, 2)
        )
    )

    assert report.accepted is True, report.reason
    types = [event.event_type for event in report.events]
    assert "opportunity_attack_triggered" in types
    assert "opportunity_attack_declined" not in types
    assert report.view.pending_reactions == [
        PendingReactionView(
            enemy_id=str(arin_id),
            mover_id=str(goblin_id),
            message="Arin may make an opportunity attack against Goblin",
        )
    ]
    trigger_event = next(
        event for event in report.events
        if event.event_type == "opportunity_attack_triggered"
    )
    assert trigger_event.payload["enemy_id"] == str(arin_id)
    assert trigger_event.payload["mover_id"] == str(goblin_id)


def test_enemy_owned_reaction_is_drained_as_decline() -> None:
    """A party mover's trigger belongs to an AI enemy: no agent pipeline is
    wired yet (task 4), so the deterministic fallback declines it."""
    service, game_id, arin_id, goblin_id = _board_service()

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id, actor_id=arin_id, action_type="move", square=(5, 2)
        )
    )

    assert report.accepted is True, report.reason
    types = [event.event_type for event in report.events]
    assert "opportunity_attack_triggered" in types
    assert "opportunity_attack_declined" in types
    declined = next(
        event for event in report.events
        if event.event_type == "opportunity_attack_declined"
    )
    assert declined.payload == {
        "enemy_id": str(goblin_id),
        "mover_id": str(arin_id),
    }
    assert report.view.pending_reactions == []
    combat = service._combats[game_id]
    assert combat.pending_reactions == []
    assert goblin_id not in combat.reaction_used


def test_submit_reaction_take_resolves_attack() -> None:
    service, game_id, arin_id, goblin_id = _reaction_game(_GOBLIN_FIRST_SEED)
    _goblin_moves_out_of_reach(service, game_id, arin_id, goblin_id)

    report = service.submit_reaction(
        SubmitReactionCommand(game_id=game_id, actor_id=arin_id, take=True)
    )

    assert report.accepted is True, report.reason
    types = [event.event_type for event in report.events]
    assert "attack_requested" in types
    assert "attack_resolved" in types
    combat = service._combats[game_id]
    assert combat.pending_reactions == []
    assert report.view.pending_reactions == []
    assert arin_id in combat.reaction_used
    assert goblin_id not in combat.reaction_used


def test_submit_reaction_decline_records_declined_event() -> None:
    service, game_id, arin_id, goblin_id = _reaction_game(_GOBLIN_FIRST_SEED)
    _goblin_moves_out_of_reach(service, game_id, arin_id, goblin_id)

    report = service.submit_reaction(
        SubmitReactionCommand(game_id=game_id, actor_id=arin_id, take=False)
    )

    assert report.accepted is True
    types = [event.event_type for event in report.events]
    assert "opportunity_attack_declined" in types
    assert "attack_requested" not in types
    assert "attack_resolved" not in types
    declined = next(
        event for event in report.events
        if event.event_type == "opportunity_attack_declined"
    )
    assert declined.payload == {
        "enemy_id": str(arin_id),
        "mover_id": str(goblin_id),
    }
    combat = service._combats[game_id]
    assert combat.pending_reactions == []
    assert report.view.pending_reactions == []
    assert arin_id not in combat.reaction_used


def test_pending_reactions_cleared_when_combat_ends() -> None:
    # Rolls: initiative 5 (Arin) / 10 (goblin), then Arin's attack roll 15 —
    # a hit that kills the 1 hp goblin. Long range lets Arin reach the mover.
    seed = _seed_with_rolls([5, 10, 15])
    service, game_id, arin_id, goblin_id = _reaction_game(
        seed, fighter_range_ft=60, goblin_hp=1
    )
    _goblin_moves_out_of_reach(service, game_id, arin_id, goblin_id)

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=arin_id,
            action_type="attack",
            target_id=goblin_id,
        )
    )

    assert report.accepted is True, report.reason
    assert report.game_over is True
    assert "combat_ended" in [event.event_type for event in report.events]
    combat = service._combats[game_id]
    assert combat.pending_reactions == []
    assert report.view.pending_reactions == []


def test_submit_reaction_wrong_actor_is_rejected() -> None:
    service, game_id, arin_id, goblin_id = _reaction_game(_GOBLIN_FIRST_SEED)
    _goblin_moves_out_of_reach(service, game_id, arin_id, goblin_id)
    combat = service._combats[game_id]
    pending_before = list(combat.pending_reactions)
    events_before = len(service.get_events(game_id))

    with pytest.raises(InvalidActionError):
        service.submit_reaction(
            SubmitReactionCommand(game_id=game_id, actor_id=goblin_id, take=True)
        )

    assert combat.pending_reactions == pending_before
    assert arin_id not in combat.reaction_used
    assert goblin_id not in combat.reaction_used
    assert len(service.get_events(game_id)) == events_before

    # Answering with no pending trigger also raises and mutates nothing.
    service.submit_reaction(
        SubmitReactionCommand(game_id=game_id, actor_id=arin_id, take=False)
    )
    assert combat.pending_reactions == []
    events_after_decline = len(service.get_events(game_id))
    with pytest.raises(InvalidActionError):
        service.submit_reaction(
            SubmitReactionCommand(game_id=game_id, actor_id=arin_id, take=False)
        )
    assert combat.pending_reactions == []
    assert len(service.get_events(game_id)) == events_after_decline


def test_drain_handles_enemy_trigger_behind_party_head() -> None:
    """An enemy-owned trigger appended behind a still-pending party trigger
    is drained/declined; the party trigger stays queued in order."""
    service, game_id, arin_id, goblin_id = _reaction_game(_GOBLIN_FIRST_SEED)
    # Goblin's first turn: moves out of Arin's reach -> party trigger pending.
    _goblin_moves_out_of_reach(service, game_id, arin_id, goblin_id)

    # Arin's turn: steps adjacent to the goblin without leaving reach.
    step = service.submit_action(
        SubmitActionCommand(
            game_id=game_id, actor_id=arin_id, action_type="move", square=(3, 2)
        )
    )
    assert step.accepted is True, step.reason
    combat = service._combats[game_id]
    assert [trigger.enemy_id for trigger in combat.pending_reactions] == [arin_id]
    assert combat.active_actor() == arin_id  # the enemy chain ran and returned

    # Arin's next turn: leaves the goblin's reach. The goblin-owned trigger is
    # appended behind the still-pending party trigger.
    out = service.submit_action(
        SubmitActionCommand(
            game_id=game_id, actor_id=arin_id, action_type="move", square=(6, 2)
        )
    )
    assert out.accepted is True, out.reason
    declined = [
        event for event in out.events
        if event.event_type == "opportunity_attack_declined"
    ]
    assert declined, "the goblin-owned trigger must be drained/declined"
    assert declined[0].payload == {
        "enemy_id": str(goblin_id),
        "mover_id": str(arin_id),
    }
    assert [trigger.enemy_id for trigger in combat.pending_reactions] == [arin_id]
    assert [view.enemy_id for view in out.view.pending_reactions] == [str(arin_id)]
    assert goblin_id not in combat.reaction_used


def test_command_threads_condition_choice() -> None:
    service, game_id, wiz_id, _gob_id = _spell_game(seed=1)

    proposal = service._proposal_from(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=wiz_id,
            action_type="cast_spell",
            spell_id="lesser_restoration",
            target_id=wiz_id,
            condition_choice="poisoned",
        )
    )
    assert proposal.condition_choice == "poisoned"

    default = service._proposal_from(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=wiz_id,
            action_type="cast_spell",
            spell_id="lesser_restoration",
            target_id=wiz_id,
        )
    )
    assert default.condition_choice == ""


def test_long_rest_clears_temporary_hp() -> None:
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command())
    borin_id = service.add_character(game_id, _fighter_command(name="Borin"))
    game = service._game(game_id)
    arin = game.characters[arin_id]
    borin = game.characters[borin_id]
    arin.apply_damage(7)
    arin.grant_temporary_hp(9)
    borin.grant_temporary_hp(4)  # already at full hp: temp still clears

    report = service.long_rest(game_id)

    assert report.accepted is True
    assert arin.hit_points.current == 12
    assert arin.hit_points.temporary == 0
    assert borin.hit_points.current == 12
    assert borin.hit_points.temporary == 0


# --- Reaction economy task 5: generalised drain, answer, and continuations ---


def _rules_board_service(
    *,
    party_spawns: tuple[Square, ...] = (Square(2, 2),),
    enemy_spawns: tuple[Square, ...] = (Square(3, 2),),
) -> GameService:
    """A GameService wired with the real SRD ruleset and a battle map."""
    from infrastructure.rules.loader import load_ruleset

    event_store = InMemoryEventRepository()
    return GameService(
        InMemoryGameRepository(event_store),
        event_store,
        battle_map=BattleMap(
            board=Board(width=10, height=10),
            spawns=Spawns(party=party_spawns, enemies=enemy_spawns),
        ),
        ruleset=load_ruleset(DATA_RULES),
    )


def _shield_window_game(
    seed: int,
) -> tuple[GameService, GameId, CharacterId, CharacterId]:
    """Wizard at (2,2) with shield prepared vs goblin at (3,2), goblin active."""
    service = _rules_board_service()
    game_id = service.create_game(CreateGameCommand(seed=seed, campaign_name="Ruins"))
    wiz_id = service.add_character(game_id, _wizard_command(name="Wiz"))
    gob_id = service.add_character(game_id, _goblin_command())
    service.prepare_spells(game_id, wiz_id, ["fire_bolt", "shield"])
    service.start_combat(game_id)
    view = service.get_view(game_id)
    assert view.combat is not None
    assert view.combat.active_actor_id == str(gob_id), (
        "seed must give the goblin initiative first"
    )
    return service, game_id, wiz_id, gob_id


def test_shield_window_surfaces_pending_reaction() -> None:
    seed = _seed_with_rolls([5, 10, 13])  # initiative goblin first, then a hit
    service, game_id, wiz_id, gob_id = _shield_window_game(seed)

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=gob_id,
            action_type="attack",
            target_id=wiz_id,
        )
    )

    assert report.accepted is True, report.reason
    types = [event.event_type for event in report.events]
    assert "reaction_spell_triggered" in types
    assert "attack_resolved" not in types
    combat = service._combats[game_id]
    assert combat.suspended_resolution is not None
    assert combat.active_actor() == gob_id
    assert len(combat.pending_reactions) == 1
    trigger = combat.pending_reactions[0]
    assert isinstance(trigger, ReactionSpellTrigger)
    assert (trigger.actor_id, trigger.spell_id, trigger.source_id) == (
        wiz_id,
        "shield",
        gob_id,
    )
    assert report.view.pending_reactions == [
        PendingReactionView(
            enemy_id=str(wiz_id),
            mover_id=str(gob_id),
            message="Wiz may cast shield against Goblin",
            kind="reaction_spell",
            spell_id="shield",
        )
    ]
    assert service._pending_completion[game_id] == "player_action"


def test_submit_reaction_shield_resumes_attack() -> None:
    seed = _seed_with_rolls([5, 10, 13])
    service, game_id, wiz_id, gob_id = _shield_window_game(seed)
    service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=gob_id,
            action_type="attack",
            target_id=wiz_id,
        )
    )

    report = service.submit_reaction(
        SubmitReactionCommand(game_id=game_id, actor_id=wiz_id, take=True)
    )

    assert report.accepted is True, report.reason
    types = [event.event_type for event in report.events]
    assert "spell_cast" in types
    assert "slot_spent" in types
    resolved = next(
        event for event in report.events if event.event_type == "attack_resolved"
    )
    assert resolved.payload["hit"] is False
    assert resolved.payload["target_ac"] == 16  # base 11 + shield 5
    assert "damage_applied" not in types
    combat = service._combats[game_id]
    assert combat.suspended_resolution is None
    assert combat.pending_reactions == []
    assert combat.active_actor() == wiz_id  # the goblin's turn ended on resume
    assert game_id not in service._pending_completion
    assert report.view.pending_reactions == []
    wiz = next(member for member in report.view.party if member.id == str(wiz_id))
    assert wiz.spell_slots[0] == 1  # 2 first-level slots minus shield


def test_submit_reaction_decline_resumes_attack_unchanged() -> None:
    seed = _seed_with_rolls([5, 10, 13])
    service, game_id, wiz_id, gob_id = _shield_window_game(seed)
    service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=gob_id,
            action_type="attack",
            target_id=wiz_id,
        )
    )

    report = service.submit_reaction(
        SubmitReactionCommand(game_id=game_id, actor_id=wiz_id, take=False)
    )

    assert report.accepted is True, report.reason
    types = [event.event_type for event in report.events]
    assert "reaction_spell_declined" in types
    assert "spell_cast" not in types
    declined = next(
        event for event in report.events if event.event_type == "reaction_spell_declined"
    )
    assert declined.payload == {
        "actor_id": str(wiz_id),
        "spell_id": "shield",
        "source_id": str(gob_id),
    }
    resolved = next(
        event for event in report.events if event.event_type == "attack_resolved"
    )
    assert resolved.payload["hit"] is True
    assert resolved.payload["target_ac"] == 11
    assert "damage_applied" in types
    combat = service._combats[game_id]
    assert combat.suspended_resolution is None
    assert combat.pending_reactions == []
    assert wiz_id not in combat.reaction_used
    assert combat.active_actor() == wiz_id
    wiz = next(member for member in report.view.party if member.id == str(wiz_id))
    assert wiz.spell_slots[0] == 2  # no slot spent


def test_counterspell_window_ai_declines_by_default() -> None:
    seed = _seed_with_rolls([15, 5])  # party wizard acts first
    service = _rules_board_service()
    game_id = service.create_game(CreateGameCommand(seed=seed, campaign_name="Ruins"))
    wiz_id = service.add_character(game_id, _wizard_command(name="Wiz", level=5))
    counter_id = service.add_character(
        game_id,
        _wizard_command(name="Counter", level=5, character_type="enemy"),
    )
    service.prepare_spells(game_id, wiz_id, ["fire_bolt", "magic_missile"])
    service.prepare_spells(game_id, counter_id, ["fire_bolt", "counterspell"])
    service.start_combat(game_id)
    view = service.get_view(game_id)
    assert view.combat is not None
    assert view.combat.active_actor_id == str(wiz_id)

    report = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=wiz_id,
            action_type="cast_spell",
            spell_id="magic_missile",
            target_id=counter_id,
        )
    )

    assert report.accepted is True, report.reason
    types = [event.event_type for event in report.events]
    assert "reaction_spell_triggered" in types
    assert "reaction_spell_declined" in types
    assert "spell_countered" not in types
    assert "damage_applied" in types
    triggered = next(
        event for event in report.events if event.event_type == "reaction_spell_triggered"
    )
    assert triggered.payload == {
        "actor_id": str(counter_id),
        "spell_id": "counterspell",
        "source_id": str(wiz_id),
    }
    declined = next(
        event for event in report.events if event.event_type == "reaction_spell_declined"
    )
    assert declined.payload == {
        "actor_id": str(counter_id),
        "spell_id": "counterspell",
        "source_id": str(wiz_id),
    }
    combat = service._combats[game_id]
    assert combat.suspended_resolution is None
    assert combat.pending_reactions == []
    assert counter_id not in combat.reaction_used
    counter = next(member for member in report.view.enemies if member.id == str(counter_id))
    assert counter.spell_slots[2] == 2  # level-3 slots untouched
    wiz = next(member for member in report.view.party if member.id == str(wiz_id))
    assert wiz.spell_slots[0] == 3  # magic_missile's first-level slot spent


def test_readied_action_trigger_surfaces_and_takes() -> None:
    # Initiative d20s: Arin 15 (+1 = 16), Brix 8 (+1 = 9), Goblin 10 (+2 = 12);
    # the fourth d20 is the readied attack roll (15, a hit).
    seed = _seed_with_rolls([15, 8, 10, 15])
    service = _rules_board_service(
        party_spawns=(Square(2, 2), Square(2, 0)),
        enemy_spawns=(Square(4, 2),),
    )
    game_id = service.create_game(CreateGameCommand(seed=seed, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command("Arin"))
    brix_id = service.add_character(game_id, _fighter_command("Brix"))
    gob_id = service.add_character(game_id, _goblin_command())
    service.defer_turns_to(game_id, [str(gob_id)])
    service.start_combat(game_id)
    view = service.get_view(game_id)
    assert view.combat is not None
    assert view.combat.active_actor_id == str(arin_id)

    ready = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=arin_id,
            action_type="ready",
            trigger="hostile_enters_reach",
            ready_response="weapon_attack",
        )
    )
    assert ready.accepted is True, ready.reason
    combat = service._combats[game_id]
    assert combat.active_actor() == gob_id  # deferred enemy chain stops on goblin

    move = service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=gob_id,
            action_type="move",
            square=(3, 2),
        )
    )
    assert move.accepted is True, move.reason
    types = [event.event_type for event in move.events]
    assert "readied_action_triggered" in types
    triggered = next(
        event for event in move.events if event.event_type == "readied_action_triggered"
    )
    assert triggered.payload == {
        "actor_id": str(arin_id),
        "trigger": "hostile_enters_reach",
        "target_id": str(gob_id),
    }
    assert [type(t) for t in combat.pending_reactions] == [ReadiedActionTrigger]
    assert combat.active_actor() == brix_id  # goblin's move ended his turn
    assert arin_id in combat.readied  # mark survives until Arin's next turn start
    assert move.view.pending_reactions == [
        PendingReactionView(
            enemy_id=str(arin_id),
            mover_id=str(gob_id),
            message="Arin may take a readied attack against Goblin",
            kind="readied_action",
            spell_id="",
        )
    ]

    report = service.submit_reaction(
        SubmitReactionCommand(game_id=game_id, actor_id=arin_id, take=True)
    )

    assert report.accepted is True, report.reason
    types = [event.event_type for event in report.events]
    assert "attack_requested" in types
    assert "attack_resolved" in types
    resolved = next(
        event for event in report.events if event.event_type == "attack_resolved"
    )
    assert resolved.payload["attacker_id"] == str(arin_id)
    assert resolved.payload["target_id"] == str(gob_id)
    assert resolved.payload["hit"] is True
    assert combat.pending_reactions == []
    assert report.view.pending_reactions == []
    assert arin_id not in combat.readied
    assert arin_id in combat.reaction_used


def test_suspended_combat_rejects_submit_action_with_reaction_pending() -> None:
    seed = _seed_with_rolls([5, 10, 13])
    service, game_id, wiz_id, gob_id = _shield_window_game(seed)
    service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=gob_id,
            action_type="attack",
            target_id=wiz_id,
        )
    )
    combat = service._combats[game_id]
    pending_before = list(combat.pending_reactions)
    suspended_before = combat.suspended_resolution
    events_before = len(service.get_events(game_id))

    report = service.submit_action(
        SubmitActionCommand(game_id=game_id, actor_id=gob_id, action_type="dodge")
    )

    assert report.accepted is False
    assert report.error_code == "reaction_pending"
    assert report.events == []
    assert combat.pending_reactions == pending_before
    assert combat.suspended_resolution is suspended_before
    assert combat.active_actor() == gob_id
    assert len(service.get_events(game_id)) == events_before
    assert len(report.view.pending_reactions) == 1
    assert report.view.pending_reactions[0].kind == "reaction_spell"
    assert report.view.pending_reactions[0].spell_id == "shield"


def test_enemy_chain_stops_while_suspended_and_resumes() -> None:
    # Initiative d20s: Wex 15 (+1 = 16), Goblin A 10 (+2 = 12), Goblin B 8
    # (+2 = 10); the fourth d20 is Goblin A's attack roll (15, a hit on AC 11).
    seed = _seed_with_rolls([15, 10, 8, 15])
    service = _rules_board_service(
        party_spawns=(Square(2, 2),),
        enemy_spawns=(Square(3, 2), Square(2, 3)),
    )
    game_id = service.create_game(CreateGameCommand(seed=seed, campaign_name="Ruins"))
    wiz_id = service.add_character(game_id, _wizard_command(name="Wex"))
    gob_a = service.add_character(game_id, _goblin_command("Goblin A"))
    gob_b = service.add_character(game_id, _goblin_command("Goblin B"))
    service.prepare_spells(game_id, wiz_id, ["fire_bolt", "shield"])
    service.start_combat(game_id)
    view = service.get_view(game_id)
    assert view.combat is not None
    assert [entry.name for entry in view.combat.initiative_order] == [
        "Wex",
        "Goblin A",
        "Goblin B",
    ]

    report = service.submit_action(
        SubmitActionCommand(game_id=game_id, actor_id=wiz_id, action_type="dodge")
    )

    assert report.accepted is True, report.reason
    types = [event.event_type for event in report.events]
    assert "reaction_spell_triggered" in types
    assert "attack_resolved" not in types
    attack_requests = [
        event for event in report.events if event.event_type == "attack_requested"
    ]
    assert [event.payload["attacker_id"] for event in attack_requests] == [str(gob_a)]
    combat = service._combats[game_id]
    assert combat.suspended_resolution is not None
    assert combat.active_actor() == gob_a
    assert service._pending_completion[game_id] == "enemy_chain"
    assert [trigger.actor_id for trigger in combat.pending_reactions] == [wiz_id]

    resumed = service.submit_reaction(
        SubmitReactionCommand(game_id=game_id, actor_id=wiz_id, take=True)
    )

    assert resumed.accepted is True, resumed.reason
    resumed_types = [event.event_type for event in resumed.events]
    assert "attack_resolved" in resumed_types
    attacks = [
        event for event in resumed.events if event.event_type == "attack_requested"
    ]
    assert [event.payload["attacker_id"] for event in attacks] == [str(gob_b)]
    combat = service._combats[game_id]
    assert combat.suspended_resolution is None
    assert combat.pending_reactions == []
    assert combat.active_actor() == wiz_id  # the chain ran through Goblin B and stopped
    assert game_id not in service._pending_completion
    assert resumed.view.pending_reactions == []
