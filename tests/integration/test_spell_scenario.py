# tests/integration/test_spell_scenario.py
"""R9 9d exit proof, re-expressed at the Bridge (design §5): a Wizard and a
Cleric play by SRD spell rules on the grid, and the ENEMIES run the agent
pipeline — AgentTurnService with a scripted gateway — instead of the retired
"attacks the first living opponent, never moves" MVP policy.

No LLM anywhere: the casters follow a fixed deterministic script through
GameService.submit_action, the goblins decide through ScriptedAgentGateway
(move when out of reach, attack when adjacent) under the same engine
validation, and every assertion lands on recorded events and the final view.
"""

from pathlib import Path
from typing import Any, Callable

import pytest

from ai.agents.runtime import AgentRuntime
from ai.models.fake import FakeModelGateway
from ai.models.profiles import ModelProfile, ModelProfileCatalog
from application.agents.agent_turn_service import AgentTurnReport, AgentTurnService
from application.agents.fake_script import ScriptedAgentGateway
from application.agents.profiles import (
    AgentProfile,
    AgentProfileCatalog,
    AgentStats,
)
from application.commands import (
    AddCharacterCommand,
    CreateGameCommand,
    SubmitActionCommand,
    WeaponSpec,
)
from application.game_service import GameService
from application.views import GameView
from application.world_catalog import BattleMap
from ai.agents.retry import RetryPolicy
from domain.common.ids import CharacterId
from domain.space.board import Board, Spawns
from domain.space.square import Square
from infrastructure.events.in_memory import InMemoryEventRepository
from infrastructure.persistence.in_memory import InMemoryGameRepository
from infrastructure.rules.loader import load_ruleset

DATA = Path("data/rules/dnd5e-srd-5.2")

_MODEL_CATALOG = ModelProfileCatalog(
    default_provider="fake",
    profiles={
        "player": ModelProfile(
            name="player",
            provider="fake",
            model="test-model",
            temperature=0.1,
            max_tokens=64,
        )
    },
    pricing={},
)

_GOBLIN_PROFILE = AgentProfile(
    name="goblin",
    character_name="Goblin",
    character_class="warrior",
    persona="A snarling raider that closes for the kill.",
    objective="Reach melee and cut down a party member.",
    model_profile="player",
    stats=AgentStats(
        strength=8,
        dexterity=14,
        constitution=10,
        intelligence=10,
        wisdom=8,
        charisma=8,
        armor_class=13,
        speed_ft=30,
        max_hp=45,
        weapon_id="scimitar",
        weapon=WeaponSpec(
            weapon_id="scimitar",
            name="Scimitar",
            damage_die_count=1,
            damage_die_size=6,
        ),
    ),
)


def _chebyshev_ft(a: tuple[int, int], b: tuple[int, int]) -> int:
    """Grid distance in feet (5 ft per square, Chebyshev — the R1 rule)."""
    return 5 * max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def _caster(
    name: str, character_class: str, ability: int
) -> AddCharacterCommand:
    """A level-5 full caster (slots 4/3/2, proficiency +3, DC 8+3+3 = 14)."""
    scores = dict(
        strength=8, dexterity=13, constitution=12, intelligence=10,
        wisdom=10, charisma=10,
    )
    scores[ability] = 16
    return AddCharacterCommand(
        name=name,
        character_type="player",
        character_class=character_class,
        level=5,
        strength=scores["strength"],
        dexterity=scores["dexterity"],
        constitution=scores["constitution"],
        intelligence=scores["intelligence"],
        wisdom=scores["wisdom"],
        charisma=scores["charisma"],
        armor_class=12,
        speed_ft=30,
        max_hp=30,
        weapon=WeaponSpec(
            weapon_id="quarterstaff",
            name="Quarterstaff",
            damage_die_count=1,
            damage_die_size=6,
        ),
    )


def _goblin(name: str) -> AddCharacterCommand:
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
        max_hp=45,
        weapon=WeaponSpec(
            weapon_id="scimitar",
            name="Scimitar",
            damage_die_count=1,
            damage_die_size=6,
        ),
    )


def _service() -> GameService:
    event_store = InMemoryEventRepository()
    battle_map = BattleMap(
        board=Board(width=20, height=20),
        # Two goblins spawn melee-adjacent to the cleric, two stand in a far
        # cluster: the far pair must WALK to the fight (the enemy script's
        # move branch), while the wizard's fireball gate keeps every blast
        # more than 20 ft from every ally.
        spawns=Spawns(
            party=(Square(2, 8), Square(2, 2)),
            enemies=(Square(3, 8), Square(3, 9), Square(8, 7), Square(8, 9)),
        ),
    )
    return GameService(
        InMemoryGameRepository(event_store),
        event_store,
        battle_map=battle_map,
        ruleset=load_ruleset(DATA),
    )


def _cast(
    service: GameService,
    game_id,
    actor_id,
    spell_id: str,
    target_id=None,
    origin=None,
    direction=None,
):
    return service.submit_action(
        SubmitActionCommand(
            game_id=game_id,
            actor_id=actor_id,
            action_type="cast_spell",
            spell_id=spell_id,
            target_id=target_id,
            origin=origin,
            direction=direction,
        )
    )


# -- the enemy side of the pipeline -------------------------------------------


def _enemy_decision(
    service: GameService, game_id, enemy_id: str
) -> Callable[[], dict[str, Any]]:
    """One goblin's scripted decision: close the gap, then cut.

    The decision reads only the projected view (the same information an agent
    perception carries) and is recomputed before every attempt, so a rejected
    proposal is re-decided against unchanged state and finally gives way to
    the deterministic fallback — which is grid-aware (Bridge Task 3).
    """

    def decide() -> dict[str, Any]:
        view = service.get_view(game_id)
        combat = view.combat
        assert combat is not None and combat.map is not None
        positions = combat.map.positions
        me = positions[enemy_id]
        living = [c for c in view.party if not c.is_defeated]
        if not living:
            return {
                "action_type": "dodge",
                "public_message": "No one left to fight — I guard.",
            }
        target = min(
            living,
            key=lambda c: _chebyshev_ft(me, positions[c.id]),
        )
        theirs = positions[target.id]
        if _chebyshev_ft(me, theirs) <= 5:
            return {
                "action_type": "attack",
                "target_id": target.id,
                "public_message": "I slash at the caster.",
            }
        occupied = {
            square for cid, square in positions.items() if cid != enemy_id
        }
        dx = (theirs[0] > me[0]) - (theirs[0] < me[0])
        dy = (theirs[1] > me[1]) - (theirs[1] < me[1])
        steps = [
            (me[0] + dx, me[1] + dy),
            (me[0] + dx, me[1]),
            (me[0], me[1] + dy),
        ]
        steps = [
            (x, y)
            for x, y in steps
            if 0 <= x < combat.map.width
            and 0 <= y < combat.map.height
            and (x, y) not in occupied
        ]
        square = steps[0] if steps else (me[0] + dx, me[1] + dy)
        return {
            "action_type": "move",
            "square": [square[0], square[1]],
            "public_message": "I close the distance.",
        }

    return decide


def _turn_service(
    service: GameService, game_id, goblin_ids
) -> AgentTurnService:
    """The enemy pipeline: every goblin registered, its turns deferred.

    One shared ScriptedAgentGateway re-enqueues the active goblin's scripted
    decision before every model call (Bridge design §5), so each enemy turn
    runs the full decision loop — prompt, structured output, engine
    validation, retry, fallback — with no real LLM.
    """

    def decide() -> dict[str, Any]:
        view = service.get_view(game_id)
        active = view.combat.active_actor_id if view.combat else None
        assert active is not None
        return _enemy_decision(service, game_id, active)()

    scripted = ScriptedAgentGateway(FakeModelGateway(), decide)
    runtime = AgentRuntime(scripted, RetryPolicy(max_attempts=3))
    catalog = AgentProfileCatalog(
        max_action_retries=1, agents={"goblin": _GOBLIN_PROFILE}
    )
    turn_service = AgentTurnService(service, runtime, _MODEL_CATALOG, catalog)
    for goblin_id in goblin_ids:
        turn_service.register(goblin_id, _GOBLIN_PROFILE)
    service.defer_turns_to(game_id, {str(g) for g in goblin_ids})
    return turn_service


# -- the party script ---------------------------------------------------------


def _living_goblins(view: GameView, goblin_ids) -> list:
    """Goblins still on their feet (R5: monsters die, they do not linger)."""
    by_id = {str(g.id): g for g in view.enemies}
    return [gid for gid in goblin_ids if not by_id[str(gid)].is_defeated]


def _targetable_goblins(view: GameView, goblin_ids) -> list:
    """Goblins not yet dead — down-but-alive ones included (R5's rule that a
    dropped or stabilized combatant can still be targeted, so the party can
    finish them and the fight can end)."""
    by_id = {str(g.id): g for g in view.enemies}
    return [gid for gid in goblin_ids if not by_id[str(gid)].is_dead]


def _ally_squares(view: GameView) -> list[tuple[int, int]]:
    combat = view.combat
    assert combat is not None and combat.map is not None
    return [combat.map.positions[c.id] for c in view.party]


def _wizard_turn(
    service: GameService,
    game_id,
    view: GameView,
    wizard_id,
    goblin_ids,
    snapshots: list[dict],
) -> None:
    me = next(c for c in view.party if c.id == str(wizard_id))
    living = _living_goblins(view, goblin_ids)
    targetable = _targetable_goblins(view, goblin_ids)
    if not targetable:
        service.yield_turn(game_id)
        return
    combat = view.combat
    assert combat is not None and combat.map is not None
    positions = combat.map.positions
    allies = _ally_squares(view)

    def _nearest_ally_ft(square: tuple[int, int]) -> int:
        return min(_chebyshev_ft(square, ally) for ally in allies)

    # Two fireballs into the thickest far cluster while level-3 slots last —
    # but the cast is gated on the PROPERTY the safety test pins: no ally
    # stands within the 20 ft blast radius of the chosen center (the enemies
    # move now, so the center — not each target — is what threatens her).
    if me.spell_slots[2] > 0 and living:
        # max() is stable: ties fall to goblin_ids (roster) order — never to a
        # random uuid (ids are minted per run, so id-keyed ties would not
        # reproduce).
        center = max(
            living,
            key=lambda g: _nearest_ally_ft(positions[str(g)]),
        )
        center_square = positions[str(center)]
        blast = [
            g
            for g in living
            if _chebyshev_ft(positions[str(g)], center_square) <= 20
        ]
        if len(blast) >= 2 and _nearest_ally_ft(center_square) > 20:
            snapshots.append(
                {"positions": dict(positions), "center": center_square}
            )
            report = _cast(service, game_id, wizard_id, "fireball", target_id=center)
            assert report.accepted, f"fireball rejected: {report.reason}"
            return
    # ... then fire bolts at the first living goblin, or finish a downed one.
    target = living[0] if living else targetable[0]
    report = _cast(service, game_id, wizard_id, "fire_bolt", target_id=target)
    assert report.accepted, f"fire_bolt rejected: {report.reason}"


def _cleric_turn(service, game_id, view, cleric_id, wizard_id, goblin_ids) -> None:
    me = next(c for c in view.party if c.id == str(cleric_id))
    living = _living_goblins(view, goblin_ids)
    targetable = _targetable_goblins(view, goblin_ids)
    by_id = {str(g.id): g for g in view.enemies}
    if not targetable:
        service.yield_turn(game_id)
        return
    # A hurt cleric cures themself (touch range, own side).
    if me.hp_current < me.hp_max and me.spell_slots[0] > 0:
        report = _cast(service, game_id, cleric_id, "cure_wounds", target_id=cleric_id)
        assert report.accepted, f"cure_wounds rejected: {report.reason}"
        return
    # Hold person (concentration) until a goblin is paralyzed, then
    # sacred flame cantrips.
    paralyzed = any("paralyzed" in by_id[str(g)].conditions for g in living)
    if living and not paralyzed and me.concentrating_on is None and me.spell_slots[1] > 0:
        report = _cast(service, game_id, cleric_id, "hold_person", target_id=living[0])
        assert report.accepted, f"hold_person rejected: {report.reason}"
        return
    target = living[0] if living else targetable[0]
    report = _cast(service, game_id, cleric_id, "sacred_flame", target_id=target)
    assert report.accepted, f"sacred_flame rejected: {report.reason}"


def _play(seed: int):
    service = _service()
    game_id = service.create_game(
        CreateGameCommand(seed=seed, campaign_name="The Ember Shrine")
    )
    # The cleric is added first and takes the first party spawn, the one the
    # enemy melee pair is adjacent to: the goblin script closes on the NEAREST
    # caster, so she tanks the scimitars while the wizard stays out of reach.
    cleric_id = service.add_character(game_id, _caster("Cara", "cleric", "wisdom"))
    wizard_id = service.add_character(game_id, _caster("Wex", "wizard", "intelligence"))
    # Deterministic preparation (R9 spec §7): the script's spell list.
    service.prepare_spells(
        game_id, wizard_id, ("fire_bolt", "fireball", "magic_missile", "thunderwave")
    )
    service.prepare_spells(
        game_id,
        cleric_id,
        ("sacred_flame", "hold_person", "cure_wounds", "guiding_bolt"),
    )
    goblin_ids = [
        service.add_character(game_id, _goblin(f"Goblin {i}")) for i in range(4)
    ]
    # The views carry string ids; the scripts keep the domain handles so the
    # proposals carry real CharacterIds (CLAUDE.md §61).
    service.start_combat(game_id)
    turn_service = _turn_service(service, game_id, goblin_ids)
    enemy_reports: list[AgentTurnReport] = []
    fireball_snapshots: list[dict] = []

    for _ in range(400):
        view = service.get_view(game_id)
        assert view.combat is not None
        if view.combat.status == "ended":
            break
        active = view.combat.active_actor_id
        assert active is not None
        if active == str(wizard_id):
            _wizard_turn(
                service, game_id, view, wizard_id, goblin_ids, fireball_snapshots
            )
        elif active == str(cleric_id):
            _cleric_turn(service, game_id, view, cleric_id, wizard_id, goblin_ids)
        else:
            enemy_reports.append(
                turn_service.take_turn(game_id, CharacterId(active))
            )
    else:
        pytest.fail("combat did not end within 400 iterations")

    return (
        service,
        game_id,
        service.get_view(game_id),
        wizard_id,
        cleric_id,
        goblin_ids,
        enemy_reports,
        fireball_snapshots,
    )


@pytest.fixture(scope="module")
def played():
    return _play(seed=0)


def _events(service, game_id):
    return service.get_events(game_id)


def _types(service, game_id) -> list[str]:
    return [e.event_type for e in _events(service, game_id)]


def _payloads(service, game_id, event_type: str) -> list[dict]:
    return [e.payload for e in _events(service, game_id) if e.event_type == event_type]


def _goblin_str_ids(goblin_ids) -> set[str]:
    return {str(g) for g in goblin_ids}


def test_combat_ends_with_the_party_up_and_every_goblin_down(played):
    service, game_id, view, wizard_id, cleric_id, goblin_ids, _, _ = played

    assert view.status == "ended"
    assert view.combat is not None and view.combat.status == "ended"
    ended = [e for e in _events(service, game_id) if e.event_type == "combat_ended"]
    assert len(ended) == 1
    assert ended[0].payload["winner_side"] == "party"
    assert all(c.is_defeated for c in view.enemies)
    assert all(not c.is_dead for c in view.party)


def test_enemies_run_the_agent_pipeline(played):
    """Bridge design §5: the enemy side plays through AgentTurnService —
    every goblin turn leaves an AgentTurnReport record, the goblins MOVE on
    the grid (the retired MVP policy never moves), and they attack under the
    same engine validation as the party."""
    (
        service,
        game_id,
        view,
        wizard_id,
        cleric_id,
        goblin_ids,
        enemy_reports,
        _snapshots,
    ) = played
    goblin_str_ids = _goblin_str_ids(goblin_ids)

    assert enemy_reports, "no enemy turn ran through AgentTurnService"
    assert {report.actor_id for report in enemy_reports} <= goblin_str_ids
    assert all(
        report.proposal_source in ("model", "fallback")
        for report in enemy_reports
    )
    # A scripted decision was accepted as a model proposal at least once...
    assert any(report.accepted for report in enemy_reports)
    # ... and the grid saw it: an enemy moved (the MVP policy never moves)
    # and an enemy attack resolved through the engine.
    moved = [
        payload
        for payload in _payloads(service, game_id, "moved")
        if payload["character_id"] in goblin_str_ids
    ]
    assert moved, "an enemy must move — the 'never moves' policy is retired"
    attacks = [
        payload
        for payload in _payloads(service, game_id, "attack_resolved")
        if payload["attacker_id"] in goblin_str_ids
    ]
    assert attacks, "an enemy attack must resolve through the engine"


def test_the_casters_play_the_srd_spells(played):
    service, game_id, view, wizard_id, cleric_id, *_ = played

    casts = _payloads(service, game_id, "spell_cast")
    spell_ids = {payload["spell_id"] for payload in casts}
    assert {"fireball", "fire_bolt", "hold_person", "cure_wounds", "sacred_flame"} <= spell_ids


def test_slots_deplete(played):
    service, game_id, view, wizard_id, cleric_id, _g, _r, fireball_snapshots = played

    # The gate casts fireball while the far cluster is intact; once the
    # goblins converge the gate rightly closes, so AT LEAST one level-3 slot
    # is spent on the recorded fireball(s) — and slots of every level 1-3
    # were spent somewhere in the fight.
    wizard = next(c for c in view.party if c.id == str(wizard_id))
    fireballs = [
        payload
        for payload in _payloads(service, game_id, "spell_cast")
        if payload["spell_id"] == "fireball"
    ]
    assert fireballs
    assert wizard.spell_slots[2] + len(fireballs) == 2
    # The gate-close reasoning is pinned, not just the accounting: every cast
    # fireball had >= 2 living goblins inside its 20 ft blast AND no ally
    # within it (the safety test judges the same snapshots), so a level-3
    # slot was spent while a legal cluster stood; the remaining slot stayed
    # spent-or-unspent exactly as the gate allowed.
    for payload, snapshot in zip(fireballs, fireball_snapshots):
        assert len(payload["target_ids"]) >= 2
        assert "center" in snapshot
    spent = _payloads(service, game_id, "slot_spent")
    assert {payload["level"] for payload in spent} >= {1, 2, 3}


def test_fireball_hits_a_cluster(played):
    service, game_id, view, wizard_id, cleric_id, *_ = played

    fireballs = [
        payload
        for payload in _payloads(service, game_id, "spell_cast")
        if payload["spell_id"] == "fireball"
    ]
    assert fireballs and all(len(payload["target_ids"]) >= 2 for payload in fireballs)


def test_hold_person_paralyzes_and_concentration_breaks_on_damage(played):
    service, game_id, view, wizard_id, cleric_id, *_ = played

    applied = _payloads(service, game_id, "condition_applied")
    assert any(payload["condition_type"] == "paralyzed" for payload in applied)
    started = _payloads(service, game_id, "concentration_started")
    assert any(payload["spell_id"] == "hold_person" for payload in started)
    broken = _payloads(service, game_id, "concentration_broken")
    assert any(payload["reason"] == "damage" for payload in broken)


def test_the_cleric_heals(played):
    service, game_id, view, wizard_id, cleric_id, *_ = played

    healing = _payloads(service, game_id, "healing_applied")
    assert healing
    assert all(payload["amount"] > 0 for payload in healing)


def test_fireball_never_threatens_an_ally(played):
    """The wizard's fireball gate is a property, not just script geometry:
    every recorded fireball, judged against the positions AT ITS CAST (the
    enemies move now, so final positions would lie), has its 20 ft blast
    radius (5 ft per square, Chebyshev) reach no party member's square, and
    the wizard — never in goblin reach — takes no damage at all."""
    (
        service,
        game_id,
        view,
        wizard_id,
        cleric_id,
        goblin_ids,
        _reports,
        fireball_snapshots,
    ) = played

    fireballs = [
        payload
        for payload in _payloads(service, game_id, "spell_cast")
        if payload["spell_id"] == "fireball"
    ]
    assert fireballs
    assert len(fireball_snapshots) == len(fireballs)
    party_str_ids = {str(c.id) for c in view.party}
    for payload, snapshot in zip(fireballs, fireball_snapshots):
        positions = snapshot["positions"]
        center = snapshot["center"]
        for cid, square in positions.items():
            if cid in party_str_ids:
                assert _chebyshev_ft(square, center) > 20, (
                    f"ally {cid} at {square} within 20 ft of blast center {center}"
                )
    wounded = {
        payload["character_id"]
        for payload in _payloads(service, game_id, "damage_applied")
    }
    assert str(wizard_id) not in wounded


def test_event_sequences_are_contiguous(played):
    service, game_id, *_ = played

    sequences = [e.sequence for e in _events(service, game_id)]
    assert sequences == list(range(1, len(sequences) + 1))


def test_the_scenario_is_reproducible_for_the_same_seed():
    first = _play(seed=11)
    second = _play(seed=11)

    first_types = [e.event_type for e in _events(first[0], first[1])]
    second_types = [e.event_type for e in _events(second[0], second[1])]
    assert first_types == second_types
    assert [
        (c.name, c.hp_current, c.conditions) for c in first[2].party + first[2].enemies
    ] == [
        (c.name, c.hp_current, c.conditions) for c in second[2].party + second[2].enemies
    ]
