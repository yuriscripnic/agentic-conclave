# tests/interfaces/test_renderer.py
from io import StringIO

from rich.console import Console

from application.gm.director import GmResult
from application.views import (
    BattleMapView,
    CharacterView,
    CombatView,
    GameView,
    InitiativeEntryView,
    PendingReactionView,
)
from domain.common.ids import EventId, GameId
from domain.events.collector import EventEnvelope
from interfaces.cli.renderer import describe_event, render_game_view, render_gm_result


def _console() -> tuple[Console, StringIO]:
    buffer = StringIO()
    return Console(file=buffer, width=100, force_terminal=False), buffer


def _view() -> GameView:
    return GameView(
        game_id="game-1",
        campaign_name="The Forgotten Ruins",
        status="running",
        party=[
            CharacterView(
                id="c1",
                name="Arin",
                character_class="fighter",
                level=1,
                hp_current=12,
                hp_max=12,
                armor_class=16,
                conditions=[],
                is_defeated=False,
            )
        ],
        enemies=[
            CharacterView(
                id="c2",
                name="Goblin",
                character_class=None,
                level=1,
                hp_current=3,
                hp_max=7,
                armor_class=13,
                conditions=[],
                is_defeated=False,
            )
        ],
        combat=CombatView(
            round_number=1,
            status="active",
            active_actor_id="c1",
            initiative_order=[
                InitiativeEntryView(character_id="c1", name="Arin", total=5),
                InitiativeEntryView(character_id="c2", name="Goblin", total=3),
            ],
        ),
    )


def test_render_game_view_shows_rosters_and_combat() -> None:
    console, buffer = _console()
    render_game_view(console, _view())
    output = buffer.getvalue()
    assert "Arin" in output
    assert "Goblin" in output
    assert "Round 1" in output
    assert "12/12" in output
    assert "3/7" in output
    assert "Arin (5)" in output


def test_render_game_view_without_combat() -> None:
    console, buffer = _console()
    view = GameView(
        game_id="game-1",
        campaign_name="Ruins",
        status="created",
        party=[],
        enemies=[],
        combat=None,
    )
    render_game_view(console, view)
    assert "Ruins" in buffer.getvalue()


def _envelope(event_type: str, payload: dict[str, object]) -> EventEnvelope:
    return EventEnvelope(
        sequence=1,
        event_id=EventId.generate(),
        game_id=GameId.generate(),
        occurred_at="2026-01-01T00:00:00+00:00",
        event_type=event_type,
        payload=payload,
    )


def test_describe_attack_resolved() -> None:
    line = describe_event(
        _envelope(
            "attack_resolved",
            {
                "attacker_id": "c1",
                "target_id": "c2",
                "roll": 15,
                "attack_bonus": 5,
                "total": 20,
                "target_ac": 13,
                "hit": True,
                "critical": False,
            },
        ),
        {"c1": "Arin", "c2": "Goblin"},
    )
    assert line == "⚔ Arin attacks Goblin: d20 15 +5 = 20 vs AC 13 — HIT"


def test_describe_damage_and_defeat() -> None:
    damage = describe_event(
        _envelope(
            "damage_applied",
            {"character_id": "c2", "amount": 4, "hp_before": 7, "hp_after": 3},
        ),
        {"c2": "Goblin"},
    )
    assert damage == "💥 Goblin takes 4 damage (7 → 3)"

    defeat = describe_event(
        _envelope("character_defeated", {"character_id": "c2"}), {"c2": "Goblin"}
    )
    assert defeat == "☠ Goblin is defeated!"


def test_r3_events_render_one_line_each() -> None:
    cases: list[tuple[str, dict[str, object]]] = [
        ("dodge_resolved", {"character_id": "c1"}),
        ("dash_resolved", {"character_id": "c1"}),
        ("disengage_resolved", {"character_id": "c1"}),
        ("help_resolved", {"actor_id": "c1", "target_id": "c2"}),
        ("hide_attempted", {"character_id": "c1"}),
        ("hide_resolved", {"character_id": "c1", "hidden": True}),
        ("hide_resolved", {"character_id": "c1", "hidden": False}),
        ("readied_action", {"actor_id": "c1", "trigger": "when it moves"}),
        (
            "ability_check_resolved",
            {
                "character_id": "c1",
                "roll": 10,
                "modifier": 2,
                "total": 12,
                "dc": 12,
                "success": True,
            },
        ),
        (
            "ability_check_resolved",
            {
                "character_id": "c1",
                "roll": 10,
                "modifier": 2,
                "total": 12,
                "dc": None,
                "success": None,
            },
        ),
        (
            "saving_throw_resolved",
            {
                "character_id": "c1",
                "roll": 14,
                "modifier": 1,
                "total": 15,
                "dc": 13,
                "success": True,
            },
        ),
        ("search_resolved", {"character_id": "c1", "roll": 7, "modifier": 3, "total": 10}),
        ("item_used", {"actor_id": "c1", "item_id": "potion"}),
    ]
    names = {"c1": "Arin", "c2": "Goblin"}
    for event_type, payload in cases:
        line = describe_event(_envelope(event_type, payload), names)
        assert line is not None, f"{event_type} must render one line"


def test_r5_events_render_one_line_each() -> None:
    cases: list[tuple[str, dict[str, object]]] = [
        ("dropped_unconscious", {"character_id": "c1"}),
        ("death_save_failed", {"character_id": "c1", "automatic": False}),
        ("death_save_failed", {"character_id": "c1", "automatic": True}),
        (
            "death_save_resolved",
            {"character_id": "c1", "roll": 12, "success": True},
        ),
        (
            "death_save_resolved",
            {"character_id": "c1", "roll": 8, "success": False},
        ),
        (
            "death_save_resolved",
            {"character_id": "c1", "roll": 10, "success": None},
        ),
        ("stabilized", {"character_id": "c1"}),
        ("stabilize_requested", {"actor_id": "c1", "target_id": "c2"}),
        (
            "stabilize_resolved",
            {
                "actor_id": "c1",
                "target_id": "c2",
                "roll": 9,
                "modifier": 1,
                "total": 10,
                "success": True,
            },
        ),
        ("healing_applied", {"character_id": "c1", "amount": 4, "hp_before": 0, "hp_after": 4}),
        (
            "long_rest_completed",
            {"character_ids": ["c1", "c2"]},
        ),
    ]
    names = {"c1": "Arin", "c2": "Goblin"}
    for event_type, payload in cases:
        line = describe_event(_envelope(event_type, payload), names)
        assert line is not None, f"{event_type} must render one line"


def test_r6_events_render_one_line_each() -> None:
    cases: list[tuple[str, dict[str, object]]] = [
        ("grapple_contested", {"actor_id": "c1", "target_id": "c2"}),
        (
            "grapple_resolved",
            {
                "actor_id": "c1",
                "target_id": "c2",
                "a_roll": 14,
                "a_total": 16,
                "b_roll": 8,
                "b_total": 10,
                "success": True,
            },
        ),
        ("shove_contested", {"actor_id": "c1", "target_id": "c2"}),
        (
            "shove_resolved",
            {
                "actor_id": "c1",
                "target_id": "c2",
                "a_roll": 6,
                "a_total": 7,
                "b_roll": 11,
                "b_total": 13,
                "success": False,
            },
        ),
        ("escape_contested", {"actor_id": "c1"}),
        (
            "escape_resolved",
            {
                "actor_id": "c1",
                "a_roll": 12,
                "a_total": 14,
                "b_roll": 9,
                "b_total": 11,
                "success": True,
            },
        ),
    ]
    names = {"c1": "Arin", "c2": "Goblin"}
    for event_type, payload in cases:
        line = describe_event(_envelope(event_type, payload), names)
        assert line is not None, f"{event_type} must render one line"


def test_r6_contest_lines_name_both_sides_and_outcome() -> None:
    contested = describe_event(
        _envelope("grapple_contested", {"actor_id": "c1", "target_id": "c2"}),
        {"c1": "Arin", "c2": "Goblin"},
    )
    assert contested == "🤼 Arin tries to grapple Goblin..."

    won = describe_event(
        _envelope(
            "grapple_resolved",
            {
                "actor_id": "c1",
                "target_id": "c2",
                "a_roll": 14,
                "a_total": 16,
                "b_roll": 8,
                "b_total": 10,
                "success": True,
            },
        ),
        {"c1": "Arin", "c2": "Goblin"},
    )
    assert won == (
        "🤼 Arin grapples Goblin: 16 vs 10 — Goblin is grappled (speed 0)."
    )

    lost = describe_event(
        _envelope(
            "shove_resolved",
            {
                "actor_id": "c1",
                "target_id": "c2",
                "a_roll": 6,
                "a_total": 7,
                "b_roll": 11,
                "b_total": 13,
                "success": False,
            },
        ),
        {"c1": "Arin", "c2": "Goblin"},
    )
    assert lost == "🤼 Arin fails to shove Goblin: 7 vs 13."

    escape = describe_event(
        _envelope(
            "escape_resolved",
            {
                "actor_id": "c1",
                "a_roll": 12,
                "a_total": 14,
                "b_roll": 9,
                "b_total": 11,
                "success": True,
            },
        ),
        {"c1": "Arin"},
    )
    assert escape == "🤼 Arin breaks free of the grapple: 14 vs 11."


def test_death_save_lines_do_not_claim_a_natural_one_for_automatic_failures() -> None:
    # Final review: `automatic` means damage-at-0, not a rolled natural 1.
    automatic = describe_event(
        _envelope("death_save_failed", {"character_id": "c1", "automatic": True}),
        {"c1": "Arin"},
    )
    assert automatic == "☠ Arin fails a death saving throw (damage at 0 hp)."
    assert "natural 1" not in automatic
    rolled = describe_event(
        _envelope("death_save_failed", {"character_id": "c1", "automatic": False}),
        {"c1": "Arin"},
    )
    assert rolled == "☠ Arin fails a death saving throw."


def test_the_nat_twenty_death_save_rally_is_not_labelled_no_change() -> None:
    rally = describe_event(
        _envelope(
            "death_save_resolved",
            {"character_id": "c1", "roll": 20, "success": None},
        ),
        {"c1": "Arin"},
    )
    assert rally == "💀 Arin death saving throw: 20 — rallies!"
    assert "no change" not in rally


def test_healing_line_ends_with_a_period() -> None:
    healed = describe_event(
        _envelope(
            "healing_applied",
            {"character_id": "c1", "amount": 4, "hp_before": 0, "hp_after": 4},
        ),
        {"c1": "Arin"},
    )
    assert healed == "✨ Arin regains 4 hp (0 → 4)."


def test_describe_dodge_and_readied_action_lines() -> None:
    dodge = describe_event(
        _envelope("dodge_resolved", {"character_id": "c1"}), {"c1": "Arin"}
    )
    assert dodge == "🛡 Arin takes up a defensive stance."
    readied = describe_event(
        _envelope("readied_action", {"actor_id": "c1", "trigger": "when it moves"}),
        {"c1": "Arin"},
    )
    assert readied == "⏳ Arin readies an action: when it moves"


def test_describe_rejection_and_combat_end() -> None:
    rejected = describe_event(
        _envelope(
            "action_rejected",
            {"actor_id": "c1", "action_type": "attack", "reason": "not your turn"},
        ),
        {},
    )
    assert rejected == "✗ Action rejected: not your turn"

    ended = describe_event(
        _envelope("combat_ended", {"winner_side": "party", "round_number": 2}), {}
    )
    assert ended == "🏆 party wins the combat in round 2!"


def test_undescribed_events_return_none() -> None:
    assert (
        describe_event(
            _envelope("turn_started", {"round_number": 1, "actor_id": "c1"}), {}
        )
        is None
    )


def test_render_game_view_shows_pending_reactions() -> None:
    from dataclasses import replace

    console, buffer = _console()
    view = replace(
        _view(),
        pending_reactions=[
            PendingReactionView(
                enemy_id="c1",
                mover_id="c2",
                message="Arin may cast shield against Goblin",
                kind="reaction_spell",
                spell_id="shield",
            )
        ],
    )

    render_game_view(console, view)

    output = buffer.getvalue()
    assert "Pending reaction" in output
    assert "Arin may cast shield against Goblin" in output
    assert "react take" in output and "react decline" in output


def test_describe_reaction_spell_events() -> None:
    names = {"c1": "Arin", "c2": "Goblin"}
    triggered = describe_event(
        _envelope(
            "reaction_spell_triggered",
            {"actor_id": "c1", "spell_id": "shield", "source_id": "c2"},
        ),
        names,
    )
    assert triggered is not None
    assert "Arin" in triggered and "shield" in triggered and "Goblin" in triggered
    declined = describe_event(
        _envelope(
            "reaction_spell_declined",
            {"actor_id": "c1", "spell_id": "counterspell", "source_id": "c2"},
        ),
        names,
    )
    assert declined is not None and "declines" in declined
    countered = describe_event(
        _envelope(
            "spell_countered",
            {"caster_id": "c2", "spell_id": "fire_bolt", "counterspeller_id": "c1"},
        ),
        names,
    )
    assert countered is not None
    assert "fire_bolt" in countered and "Arin" in countered
    readied_triggered = describe_event(
        _envelope(
            "readied_action_triggered",
            {
                "actor_id": "c1",
                "trigger": "hostile_enters_reach",
                "target_id": "c2",
            },
        ),
        names,
    )
    assert readied_triggered is not None and "Goblin" in readied_triggered
    readied_declined = describe_event(
        _envelope(
            "readied_action_declined",
            {
                "actor_id": "c1",
                "trigger": "hostile_enters_reach",
                "target_id": "c2",
            },
        ),
        names,
    )
    assert readied_declined is not None and "declines" in readied_declined
    readied_with_response = describe_event(
        _envelope(
            "readied_action",
            {
                "actor_id": "c1",
                "trigger": "hostile_enters_reach",
                "response": "weapon_attack",
            },
        ),
        names,
    )
    assert readied_with_response is not None
    assert "weapon_attack" in readied_with_response


def test_render_gm_result_prints_reply_and_narration() -> None:
    console, buffer = _console()
    result = GmResult(
        narration="The fight begins.",
        npc_reply="Fresh meat!",
        addressed_to="Orc Brute",
    )
    render_gm_result(console, result, _view())
    output = buffer.getvalue()
    assert "Orc Brute:" in output
    assert "Fresh meat!" in output
    assert "The fight begins." in output


def test_render_gm_result_prints_nothing_for_an_empty_result() -> None:
    console, buffer = _console()
    render_gm_result(console, GmResult(), _view())
    assert buffer.getvalue().strip() == ""


def test_battle_map_renders_walls_and_occupants() -> None:
    console, buffer = _console()
    view = GameView(
        game_id="game-1",
        campaign_name="The Forgotten Ruins",
        status="running",
        party=[
            CharacterView(
                id="c1",
                name="Arin",
                character_class="fighter",
                level=1,
                hp_current=12,
                hp_max=12,
                armor_class=16,
                conditions=[],
                is_defeated=False,
            )
        ],
        enemies=[
            CharacterView(
                id="c2",
                name="Goblin",
                character_class=None,
                level=1,
                hp_current=7,
                hp_max=7,
                armor_class=13,
                conditions=[],
                is_defeated=False,
            )
        ],
        combat=CombatView(
            round_number=1,
            status="active",
            active_actor_id="c1",
            initiative_order=[],
            map=BattleMapView(
                width=3,
                height=2,
                walls=((1, 0),),
                positions={"c1": (0, 0), "c2": (2, 1)},
            ),
        ),
    )

    render_game_view(console, view)

    out = buffer.getvalue()
    assert "#" in out, "the wall must render"
    assert "@" in out, "the party member must render"
    assert "G" in out, "the enemy renders as the first letter of its name"


def test_r7_events_render_one_line_each() -> None:
    names = {"c1": "Arin", "c2": "Goblin"}
    gained = describe_event(
        _envelope(
            "item_gained", {"character_id": "c1", "item_id": "potion", "quantity": 2}
        ),
        names,
    )
    assert gained == "🎒 Arin gains potion ×2."
    consumed = describe_event(
        _envelope(
            "item_used",
            {"actor_id": "c1", "item_id": "potion", "detail": "consumed"},
        ),
        names,
    )
    assert consumed == "🎒 Arin consumes potion."
    equipped = describe_event(
        _envelope(
            "item_used",
            {"actor_id": "c1", "item_id": "longsword", "detail": "equipped"},
        ),
        names,
    )
    assert equipped == "🎒 Arin equips longsword."
    bare = describe_event(
        _envelope("item_used", {"actor_id": "c1", "item_id": "longsword"}),
        names,
    )
    assert bare == "🎒 Arin uses longsword."
    doffed = describe_event(
        _envelope("armor_unequipped", {"character_id": "c1"}), names
    )
    assert doffed == "🧥 Arin doffs their armor."


def test_r7_events_render_one_line_each_non_none() -> None:
    cases: list[tuple[str, dict[str, object]]] = [
        ("item_gained", {"character_id": "c1", "item_id": "potion", "quantity": 1}),
        ("item_used", {"actor_id": "c1", "item_id": "potion", "detail": "consumed"}),
        ("item_used", {"actor_id": "c1", "item_id": "longsword"}),
        ("armor_unequipped", {"character_id": "c1"}),
    ]
    names = {"c1": "Arin", "c2": "Goblin"}
    for event_type, payload in cases:
        line = describe_event(_envelope(event_type, payload), names)
        assert line is not None, f"{event_type} must render one line"


def test_r8_events_render_one_line_each() -> None:
    cases: list[tuple[str, dict[str, object]]] = [
        ("xp_awarded", {"character_id": "c1", "amount": 200, "source_id": "c2"}),
        ("level_gained", {"character_id": "c1", "level": 5, "hp_gained": 8}),
        ("sneak_attack_applied", {"character_id": "c1", "dice": 2, "amount": 7}),
        ("hit_dice_spent", {"character_id": "c1", "dice": 1, "healing": 7}),
        ("hit_dice_spent", {"character_id": "c1", "dice": 3, "healing": 19}),
        ("short_rest_completed", {"character_ids": ["c1", "c2"]}),
    ]
    names = {"c1": "Arin", "c2": "Goblin"}
    for event_type, payload in cases:
        line = describe_event(_envelope(event_type, payload), names)
        assert line is not None, f"{event_type} must render one line"


def test_r8_event_lines_exact_text() -> None:
    names = {"c1": "Arin", "c2": "Goblin"}
    xp = describe_event(
        _envelope("xp_awarded", {"character_id": "c1", "amount": 200, "source_id": "c2"}),
        names,
    )
    assert xp == "⭐ Arin gains 200 xp (from Goblin)."
    level = describe_event(
        _envelope("level_gained", {"character_id": "c1", "level": 5, "hp_gained": 8}),
        names,
    )
    assert level == "🌟 Arin reaches level 5 (+8 hp)."
    sneak = describe_event(
        _envelope("sneak_attack_applied", {"character_id": "c1", "dice": 2, "amount": 7}),
        names,
    )
    assert sneak == "🗡 Arin sneak attack: +7 damage (2d6)."
    one_die = describe_event(
        _envelope("hit_dice_spent", {"character_id": "c1", "dice": 1, "healing": 7}),
        names,
    )
    assert one_die == "🩸 Arin spends 1 hit die, regaining 7 hp."
    many_dice = describe_event(
        _envelope("hit_dice_spent", {"character_id": "c1", "dice": 3, "healing": 19}),
        names,
    )
    assert many_dice == "🩸 Arin spends 3 hit dice, regaining 19 hp."
    rest = describe_event(
        _envelope("short_rest_completed", {"character_ids": ["c1", "c2"]}),
        names,
    )
    assert rest == "☕ Short rest completed — recovered: Arin, Goblin."
