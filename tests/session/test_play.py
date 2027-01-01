# tests/session/test_play.py
"""advance/apply_input engine tests (spec §4.1): the CLI loop's semantics."""

from pathlib import Path

from session import (
    SessionConfig,
    advance,
    apply_input,
    build_session,
    open_session,
    parse_input,
)


def _drain(session) -> list:
    pendings = []
    while (pending := advance(session)) is not None:
        pendings.append(pending)
    return pendings


def test_advance_drains_until_a_human_turn() -> None:
    session = open_session(SessionConfig(seed=42))

    _drain(session)

    view = session.game_service.get_view(session.game_id)
    assert view.status == "running"
    assert view.combat is not None and view.combat.status == "active"
    actor = view.combat.active_actor_id
    assert actor is not None
    assert all(member.id != actor for member in view.enemies)


def test_advance_drives_agent_turns_and_party_chatter() -> None:
    session = open_session(SessionConfig(seed=42, agent_mode="fake", gm_mode="fake"))

    seen_agent = False
    while True:
        pending = advance(session)
        if pending is None or pending.kind == "agent":
            seen_agent = pending is not None
            break
    assert seen_agent
    assert session.party_board.recent(limit=8)


def test_apply_input_attack_resolves_target() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "attack goblin scout")

    assert outcome.kind == "attack"
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is True
    assert outcome.gm_result is None  # GM off on this session


def test_apply_input_unknown_target_submits_nothing() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)
    before = len(session.game_service.get_events(session.game_id))

    outcome = apply_input(session, "attack balrog")

    assert outcome.kind == "no_target"
    assert outcome.turn_report is None
    after = len(session.game_service.get_events(session.game_id))
    assert before == after  # no state change


def test_apply_input_say_with_gm_off_records_no_result() -> None:
    session = open_session(SessionConfig(seed=42, gm_mode="off"))
    _drain(session)

    outcome = apply_input(session, "say hold the line")

    assert outcome.kind == "say"
    assert outcome.gm_result is None


def test_apply_input_say_with_gm_fake_returns_reaction() -> None:
    session = open_session(SessionConfig(seed=42, agent_mode="fake", gm_mode="fake"))
    _drain(session)

    outcome = apply_input(session, "say hold the line")

    assert outcome.kind == "say"
    assert outcome.gm_result is not None
    assert outcome.gm_result.npc_reply == "Talk is for the weak. Say your last words!"


def test_parse_input_r3_verbs() -> None:
    assert parse_input("dodge") == ("action", "dodge")
    assert parse_input("  DASH  ") == ("action", "dash")
    assert parse_input("disengage") == ("action", "disengage")
    assert parse_input("hide") == ("action", "hide")
    assert parse_input("search") == ("action", "search")
    assert parse_input("help mira") == ("help", "mira")
    assert parse_input("use longsword") == ("use", "longsword")
    assert parse_input("ready when it moves") == ("ready", "when it moves")
    assert parse_input("check wisdom 12") == ("check", "wisdom 12")
    assert parse_input("check strength") == ("check", "strength")
    assert parse_input("save dexterity 13") == ("save", "dexterity 13")
    assert parse_input("help") == ("usage", "help")  # missing argument
    assert parse_input("save dexterity") == (
        "usage",
        "save dexterity",
    )  # missing dc
    assert parse_input("ready") == ("usage", "ready")
    assert parse_input("check") == ("usage", "check")


def test_apply_input_submits_a_dodge_through_the_service() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "dodge")

    assert outcome.kind == "action"
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is True
    assert any(
        e.event_type == "dodge_resolved" for e in outcome.turn_report.events
    )


def test_apply_input_submits_a_saving_throw_with_dc() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "save dexterity 13")

    assert outcome.kind == "action"
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is True
    assert any(
        e.event_type == "saving_throw_resolved" for e in outcome.turn_report.events
    )


def test_apply_input_check_skill_reaches_the_engine() -> None:
    # R6: `check <skill>` routes a skill-tagged check (skill=, ability=None);
    # the boundary/resolver validate the token, not the CLI.
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "check perception")

    assert outcome.kind == "action"
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is True
    check_events = [
        e for e in outcome.turn_report.events
        if e.event_type == "ability_check_requested"
    ]
    assert check_events and check_events[0].payload.get("skill") == "perception"


def test_apply_input_check_unknown_token_rejects_without_raising() -> None:
    # A token that is neither an ability nor a skill still reaches the
    # boundary, which rejects it as today — no exception, no state change.
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "check flying")

    assert outcome.kind in ("action", "error")
    assert outcome.turn_report is None or outcome.turn_report.accepted is False


def test_apply_input_help_unknown_ally_reports_no_target() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "help balrog")

    assert outcome.kind == "no_target"
    assert outcome.turn_report is None


def test_apply_input_malformed_ability_rejects_without_raising() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "check pizzazz")

    # The pin is "no exception" (spec §6): the domain rejects the unknown
    # ability at submit time (InvalidActionError → kind "error") without
    # propagating, and nothing mutates.
    assert outcome.kind in ("action", "error")
    assert outcome.turn_report is None or outcome.turn_report.accepted is False


def test_apply_input_passthrough_kinds() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    quit_outcome = apply_input(session, "/quit")
    assert quit_outcome.kind == "command"
    assert quit_outcome.argument == "/quit"
    unknown = apply_input(session, "dance")
    assert unknown.kind == "unknown"
    assert unknown.argument == "dance"
    assert apply_input(session, "   ").kind == "empty"

def test_apply_input_use_consumes_a_potion_end_to_end() -> None:
    from domain.common.ids import CharacterId

    session = open_session(SessionConfig(seed=42))
    _drain(session)
    service = session.game_service
    game_id = session.game_id
    view = service.get_view(game_id)
    actor_id = CharacterId(view.combat.active_actor_id)
    actor = service._game(game_id).characters[actor_id]
    actor.apply_damage(5)
    hp_before = actor.hit_points.current
    service.add_item(
        game_id,
        actor_id,
        item_id="healing-potion",
        name="Healing Potion",
        category="consumable",
        quantity=2,
        healing=6,
        weight_lbs=0.5,
    )

    outcome = apply_input(session, "use healing-potion")

    assert outcome.kind == "action"
    assert outcome.turn_report is not None and outcome.turn_report.accepted
    # The dose healed the actor and left the inventory. (Later enemy turns
    # may appear in the same report, so the heal is pinned by its event.)
    healed = [
        e for e in outcome.turn_report.events if e.event_type == "healing_applied"
    ]
    assert healed and healed[0].payload["amount"] == 6
    assert healed[0].payload["hp_before"] == hp_before
    assert healed[0].payload["hp_after"] == min(
        hp_before + 6, actor.hit_points.maximum
    )
    assert actor.inventory.items["healing-potion"].quantity == 1
    used = [
        e for e in outcome.turn_report.events if e.event_type == "item_used"
    ]
    assert used and used[0].payload.get("detail") == "consumed"

def test_go_travels_when_world_configured() -> None:
    session = build_session(SessionConfig(seed=42, world_path=Path("world.toml")))
    outcome = apply_input(session, "go north")
    assert outcome.kind == "travel"
    assert outcome.turn_report is not None
    assert outcome.turn_report.view.scene.name == "Eastern Tower"
    # enemy waits there: combat auto-opened
    assert outcome.turn_report.view.combat is not None


def test_go_unknown_exit_refuses_travel() -> None:
    session = build_session(SessionConfig(seed=42, world_path=Path("world.toml")))
    outcome = apply_input(session, "go west")
    assert outcome.kind == "unknown_exit"
    assert outcome.turn_report.view.scene.name == "Ruined Courtyard"


def test_go_without_world_reports_error() -> None:
    session = build_session(SessionConfig(seed=42))
    outcome = apply_input(session, "go north")
    assert outcome.kind == "error"


_COLOCATED_WORLD = """
[world]
start = "courtyard"
enemies_at = "courtyard"

[[locations]]
id = "courtyard"
name = "Ruined Courtyard"
description = "Enemies wait here but no fight has started."
"""


def test_attack_outside_combat_reports_feedback(tmp_path) -> None:
    """A resolvable target with no active combat must not be a silent no-op (§28)."""
    world = tmp_path / "world.toml"
    world.write_text(_COLOCATED_WORLD)
    session = build_session(SessionConfig(seed=42, world_path=world))

    outcome = apply_input(session, "attack Goblin Scout")

    assert outcome.kind == "error"
    assert "combat" in (outcome.error or "").lower()


# --- cast verb (R9 task 7 + review) --------------------------------------------


def test_cast_verb_carries_origin_and_direction_to_the_service() -> None:
    # The CLI populates the AoE carry: `at x,y` becomes the origin pair and
    # `dir e` the direction, reaching submit_action on the command. The cast
    # itself is rejected downstream (the default party member is a fighter),
    # which is fine — the pin is on what the CLI path sends.
    session = open_session(SessionConfig(seed=42))
    _drain(session)
    captured: dict[str, object] = {}
    original = session.game_service.submit_action

    def spy(command):
        captured["command"] = command
        return original(command)

    session.game_service.submit_action = spy

    outcome = apply_input(session, "cast thunderwave at 2,2 dir e")

    assert outcome.kind == "action"
    command = captured["command"]
    assert command.spell_id == "thunderwave"
    assert command.origin == (2, 2)
    assert command.direction == "e"


def test_cast_verb_rejects_a_direction_without_an_origin_cleanly() -> None:
    # `dir` is only legal inside the `at x,y [dir d]` clause: without the
    # origin the verb is a usage error, never a crash.
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "cast thunderwave dir e")

    assert outcome.kind == "usage"
    assert outcome.turn_report is None


def test_cast_verb_rejects_a_malformed_origin_pair() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "cast thunderwave at oops")

    assert outcome.kind == "usage"


def test_cast_verb_passes_a_target_and_slot_through() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)
    captured: dict[str, object] = {}
    original = session.game_service.submit_action

    def spy(command):
        captured["command"] = command
        return original(command)

    session.game_service.submit_action = spy

    outcome = apply_input(session, "cast fire_bolt arin 3")

    assert outcome.kind == "action"
    command = captured["command"]
    assert command.spell_id == "fire_bolt"
    assert command.slot_level == 3
    assert command.target_id is not None
    assert command.origin is None and command.direction is None


def test_advance_auto_passes_a_dying_human_actor() -> None:
    # R5 task 5: when the human's character is dying, advance() hands the
    # turn over itself — the death save rolls at the turn's end — instead of
    # waiting for input the unconscious human cannot give.
    from domain.combat.state import DeathSaveTracker
    from domain.common.ids import CharacterId
    from domain.rules.conditions import ActiveCondition, ConditionType

    session = open_session(SessionConfig(seed=42))
    _drain(session)
    service = session.game_service
    game_id = session.game_id
    view = service.get_view(game_id)
    combat = service._combats[game_id]
    actor_id = CharacterId(view.combat.active_actor_id)
    actor = service._game(game_id).characters[actor_id]
    actor.apply_damage(actor.hit_points.current)
    actor.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))
    combat.dying[actor_id] = DeathSaveTracker()
    combat.turn_index = [
        i for i, e in enumerate(combat.entries) if e.character_id == actor_id
    ][0]

    pending = advance(session)

    assert pending is not None
    assert pending.kind == "dying"
    assert pending.turn_report is not None
    types = [e.event_type for e in pending.turn_report.events]
    assert "death_save_resolved" in types


def test_advance_auto_passes_a_downed_agent_controlled_actor() -> None:
    # Review round 1: the R5 auto-pass must precede the agent branch — a
    # downed (dying) actor controlled by an agent is not a proposer; feeding
    # them into take_turn would run the decision loop no downed proposer was
    # designed for. kind == "dying" proves the pipeline did not run (the agent
    # branch answers kind == "agent").
    from domain.combat.state import DeathSaveTracker
    from domain.common.ids import CharacterId
    from domain.rules.conditions import ActiveCondition, ConditionType

    session = open_session(
        SessionConfig(seed=42, agent_mode="fake", gm_mode="fake")
    )
    _drain(session)
    service = session.game_service
    game_id = session.game_id
    view = service.get_view(game_id)
    combat = service._combats[game_id]
    actor_id = CharacterId(view.combat.active_actor_id)
    assert session.turn_service is not None
    # The drained active actor is the human's; pick an agent-controlled party
    # member instead and force their turn up.
    controlled = [
        member.id
        for member in view.party
        if session.turn_service.is_agent_controlled(CharacterId(member.id))
    ]
    assert controlled
    actor_id = CharacterId(controlled[0])
    actor = service._game(game_id).characters[actor_id]
    actor.apply_damage(actor.hit_points.current)
    actor.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))
    combat.dying[actor_id] = DeathSaveTracker()
    combat.turn_index = [
        i for i, e in enumerate(combat.entries) if e.character_id == actor_id
    ][0]

    pending = advance(session)

    assert pending is not None
    assert pending.kind == "dying"
    assert pending.agent_report is None
    types = [e.event_type for e in pending.turn_report.events]
    assert "death_save_resolved" in types


def test_parse_input_stabilize_verb() -> None:
    assert parse_input("stabilize brix") == ("stabilize", "brix")
    assert parse_input("STABILIZE mira") == ("stabilize", "mira")
    assert parse_input("stabilize") == ("unknown", "stabilize")  # missing target


def test_apply_input_stabilize_reaches_the_engine() -> None:
    # The seeded fight has no dying combatant, so the engine rejects the
    # action — but the rejection comes from the rules engine, which is the
    # pin: the verb reached it.
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "stabilize goblin scout")

    assert outcome.kind == "action"
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is False
    assert outcome.turn_report.error_code == "invalid_action"  # "not dying"
    assert any(
        e.event_type == "action_rejected" for e in outcome.turn_report.events
    )


def test_parse_input_contest_verbs() -> None:
    assert parse_input("grapple goblin scout") == ("grapple", "goblin scout")
    assert parse_input("GRAPPLE mira") == ("grapple", "mira")
    assert parse_input("shove goblin scout") == ("shove", "goblin scout")
    assert parse_input("escape") == ("escape", "")
    assert parse_input("escape now") == ("usage", "escape now")  # no argument
    assert parse_input("grapple") == ("unknown", "grapple")  # missing target
    assert parse_input("shove") == ("unknown", "shove")  # missing target


def test_apply_input_grapple_reaches_the_engine() -> None:
    # The seeded fight starts the human adjacent to the Goblin Scout, so the
    # grapple is legal and resolves as a contest.
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "grapple goblin scout")

    assert outcome.kind == "action"
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is True
    types = [e.event_type for e in outcome.turn_report.events]
    assert "grapple_contested" in types and "grapple_resolved" in types


def test_apply_input_shove_reaches_the_engine() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "shove goblin scout")

    assert outcome.kind == "action"
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is True
    types = [e.event_type for e in outcome.turn_report.events]
    assert "shove_contested" in types and "shove_resolved" in types


def test_apply_input_escape_reaches_the_engine() -> None:
    # The human is not grappled: the engine rejects the escape — which is
    # the pin (the verb reached the rules engine).
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "escape")

    assert outcome.kind == "action"
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is False
    assert outcome.turn_report.error_code == "invalid_action"
    assert any(
        e.event_type == "action_rejected" for e in outcome.turn_report.events
    )


def test_parse_input_unequip_verb() -> None:
    # R7: bare `unequip` targets armor (the implied object); the explicit
    # "unequip armor" form parses to the same verb. Any other argument is a
    # usage error.
    assert parse_input("unequip") == ("unequip", "")
    assert parse_input("unequip armor") == ("unequip", "armor")
    assert parse_input("UNEQUIP armor") == ("unequip", "armor")
    assert parse_input("unequip shield") == ("usage", "unequip shield")


def test_apply_input_unequip_bad_argument_reports_usage() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "unequip shield")

    assert outcome.kind == "usage"
    assert outcome.argument == "unequip shield"
    # Nothing reached the engine: no turn report was produced.
    assert outcome.turn_report is None


def test_apply_input_unequip_reaches_the_engine() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "unequip")

    assert outcome.kind == "action"
    assert outcome.turn_report is not None
    # No armor is equipped on the stock session, so the engine (not the CLI)
    # rejects it — the pin is that the verb reached the engine at all.
    assert outcome.turn_report.accepted is False
    assert outcome.turn_report.error_code == "invalid_action"


# --- reaction-economy completion task 6: react verb and suspension pause -----


def _inject_oa_trigger(session) -> tuple[str, str]:
    """Append a human-owned opportunity-attack trigger to the live combat."""
    from domain.combat.state import OpportunityAttackTrigger
    from domain.common.ids import CharacterId
    from domain.space.geometry import distance_ft

    service = session.game_service
    view = service.get_view(session.game_id)
    arin = next(member for member in view.party if member.name == "Arin")
    combat = service._combats[session.game_id]
    arin_square = combat.positions[CharacterId(arin.id)]
    target = next(
        enemy
        for enemy in view.enemies
        if not enemy.is_defeated
        and distance_ft(
            arin_square, combat.positions[CharacterId(enemy.id)]
        )
        <= 5
    )
    combat.pending_reactions.append(
        OpportunityAttackTrigger(
            mover_id=CharacterId(target.id),
            enemy_id=CharacterId(arin.id),
            from_square=arin_square,
            to_square=combat.positions[CharacterId(target.id)],
        )
    )
    return arin.id, target.id


def test_parse_input_react_verb() -> None:
    assert parse_input("react take") == ("react", "take")
    assert parse_input("react decline") == ("react", "decline")
    assert parse_input("  REACT TAKE  ") == ("react", "take")
    assert parse_input("react") == ("usage", "react")
    assert parse_input("react maybe") == ("usage", "react maybe")


def test_apply_input_react_decline_answers_pending_trigger() -> None:
    from domain.common.ids import CharacterId

    session = open_session(SessionConfig(seed=42))
    _drain(session)
    arin_id, _target_id = _inject_oa_trigger(session)

    outcome = apply_input(session, "react decline")

    assert outcome.kind == "reaction"
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is True
    types = [event.event_type for event in outcome.turn_report.events]
    assert "opportunity_attack_declined" in types
    combat = session.game_service._combats[session.game_id]
    assert combat.pending_reactions == []
    assert CharacterId(arin_id) not in combat.reaction_used


def test_apply_input_react_take_answers_pending_trigger() -> None:
    from domain.common.ids import CharacterId

    session = open_session(SessionConfig(seed=42))
    _drain(session)
    arin_id, _target_id = _inject_oa_trigger(session)

    outcome = apply_input(session, "react take")

    assert outcome.kind == "reaction"
    assert outcome.turn_report is not None
    assert outcome.turn_report.accepted is True
    types = [event.event_type for event in outcome.turn_report.events]
    assert "attack_requested" in types
    assert "attack_resolved" in types
    combat = session.game_service._combats[session.game_id]
    assert CharacterId(arin_id) in combat.reaction_used


def test_apply_input_react_without_pending_reports_error() -> None:
    session = open_session(SessionConfig(seed=42))
    _drain(session)

    outcome = apply_input(session, "react take")

    assert outcome.kind == "error"
    assert outcome.error is not None
    assert outcome.turn_report is None


def test_advance_stops_for_human_reaction_when_suspended() -> None:
    from domain.combat.state import (
        ReactionSpellTrigger,
        SuspendedAttackRoll,
        SuspendedWeaponAttack,
    )
    from domain.common.ids import CharacterId
    from domain.rules.actions import AttackProposal
    from domain.rules.dice import RollMode
    from domain.space.square import Square

    session = open_session(SessionConfig(seed=42))
    _drain(session)
    service = session.game_service
    view = service.get_view(session.game_id)
    combat = service._combats[session.game_id]
    arin = next(member for member in view.party if member.name == "Arin")
    enemy = view.enemies[0]
    enemy_id = CharacterId(enemy.id)
    # Force the enemy active: without the pause, advance would try to run the
    # enemy chain and return a rejected TurnReport instead of stopping.
    combat.turn_index = next(
        index
        for index, entry in enumerate(combat.entries)
        if entry.character_id == enemy_id
    )
    trigger = ReactionSpellTrigger(
        actor_id=CharacterId(arin.id), spell_id="shield", source_id=enemy_id
    )
    combat.pending_reactions.append(trigger)
    combat.suspended_resolution = SuspendedWeaponAttack(
        proposal=AttackProposal(
            actor_id=enemy_id, target_id=CharacterId(arin.id)
        ),
        attack_bonus=3,
        roll=SuspendedAttackRoll(
            roll=15,
            recorded_bonus=3,
            total=18,
            target_ac=16,
            critical=False,
            mode=RollMode.NORMAL,
        ),
        target_square=Square(1, 1),
        attacks_remaining=0,
        trigger=trigger,
    )

    assert advance(session) is None
    # The suspension was neither resolved nor advanced by advance().
    assert combat.suspended_resolution is not None
    assert combat.pending_reactions == [trigger]
    assert combat.active_actor() == enemy_id
