# tests/integration/test_spell_scenario.py
"""R9 9d exit proof: a Wizard and a Cleric play by SRD spell rules on the grid.

No LLM anywhere: the casters follow a fixed deterministic script through the
application layer (GameService.submit_action), the enemy turns run through the
engine's melee policy, and every assertion lands on recorded events and the
final view — the SRD spell rules themselves are the domain's job.
"""

from pathlib import Path

import pytest

from application.commands import (
    AddCharacterCommand,
    CreateGameCommand,
    SubmitActionCommand,
    WeaponSpec,
)
from application.game_service import GameService
from application.views import GameView
from application.world_catalog import BattleMap
from domain.space.board import Board, Spawns
from domain.space.square import Square
from infrastructure.events.in_memory import InMemoryEventRepository
from infrastructure.persistence.in_memory import InMemoryGameRepository
from infrastructure.rules.loader import load_ruleset

DATA = Path("data/rules/dnd5e-srd-5.2")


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
        # Static encounter geometry (the MVP enemy policy does not move):
        # two goblins spawn melee-adjacent to the cleric, two stand in a far
        # cluster inside the wizard's fireball radius but outside it for
        # every ally (fireball centered on a far goblin reaches 20 ft; the
        # cleric sits 30 ft away, the near goblins 25 ft — 5 ft per square).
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


def _play(seed: int):
    service = _service()
    game_id = service.create_game(
        CreateGameCommand(seed=seed, campaign_name="The Ember Shrine")
    )
    # The cleric is added first and takes the first party spawn, the one the
    # enemy melee pair is adjacent to: the policy attacks the first living
    # opponent, so she tanks the scimitars (the wizard is never in melee
    # reach of anything).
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
    # The views carry string ids; the script keeps the domain handles so the
    # proposals carry real CharacterIds (CLAUDE.md §61).
    service.start_combat(game_id)

    for _ in range(400):
        view = service.get_view(game_id)
        assert view.combat is not None
        if view.combat.status == "ended":
            break
        active = view.combat.active_actor_id
        assert active is not None
        if active == str(wizard_id):
            _wizard_turn(service, game_id, view, wizard_id, goblin_ids)
        elif active == str(cleric_id):
            _cleric_turn(service, game_id, view, cleric_id, wizard_id, goblin_ids)
        else:
            service.run_active_enemy_turns(game_id)
    else:
        pytest.fail("combat did not end within 400 iterations")

    return service, game_id, service.get_view(game_id), wizard_id, cleric_id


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


def _far_cluster(view: GameView, goblin_ids) -> list:
    """Living goblins standing in the far cluster (x >= 8), fireball fodder."""
    positions = view.combat.map.positions
    return [
        gid
        for gid in _living_goblins(view, goblin_ids)
        if positions[str(gid)][0] >= 8
    ]


def _wizard_turn(service, game_id, view, wizard_id, goblin_ids) -> None:
    me = next(c for c in view.party if c.id == str(wizard_id))
    living = _living_goblins(view, goblin_ids)
    targetable = _targetable_goblins(view, goblin_ids)
    if not targetable:
        service.yield_turn(game_id)
        return
    # Two fireballs into the far cluster while level-3 slots last ...
    far = _far_cluster(view, goblin_ids)
    if me.spell_slots[2] > 0 and len(far) >= 2:
        report = _cast(service, game_id, wizard_id, "fireball", target_id=far[0])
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


@pytest.fixture(scope="module")
def played():
    return _play(seed=0)


def _events(service, game_id):
    return service.get_events(game_id)


def _types(service, game_id) -> list[str]:
    return [e.event_type for e in _events(service, game_id)]


def _payloads(service, game_id, event_type: str) -> list[dict]:
    return [e.payload for e in _events(service, game_id) if e.event_type == event_type]


def test_combat_ends_with_the_party_up_and_every_goblin_down(played):
    service, game_id, view, wizard_id, cleric_id = played

    assert view.status == "ended"
    assert view.combat is not None and view.combat.status == "ended"
    ended = [e for e in _events(service, game_id) if e.event_type == "combat_ended"]
    assert len(ended) == 1
    assert ended[0].payload["winner_side"] == "party"
    assert all(c.is_defeated for c in view.enemies)
    assert all(not c.is_dead for c in view.party)


def test_the_casters_play_the_srd_spells(played):
    service, game_id, view, wizard_id, cleric_id = played

    casts = _payloads(service, game_id, "spell_cast")
    spell_ids = {payload["spell_id"] for payload in casts}
    assert {"fireball", "fire_bolt", "hold_person", "cure_wounds", "sacred_flame"} <= spell_ids


def test_slots_deplete(played):
    service, game_id, view, wizard_id, cleric_id = played

    # The script casts fireball while level-3 slots remain: both are spent.
    wizard = next(c for c in view.party if c.id == str(wizard_id))
    assert wizard.spell_slots[2] == 0
    spent = _payloads(service, game_id, "slot_spent")
    assert {payload["level"] for payload in spent} >= {1, 2, 3}


def test_fireball_hits_a_cluster(played):
    service, game_id, view, wizard_id, cleric_id = played

    fireballs = [
        payload
        for payload in _payloads(service, game_id, "spell_cast")
        if payload["spell_id"] == "fireball"
    ]
    assert fireballs and all(len(payload["target_ids"]) >= 2 for payload in fireballs)


def test_hold_person_paralyzes_and_concentration_breaks_on_damage(played):
    service, game_id, view, wizard_id, cleric_id = played

    applied = _payloads(service, game_id, "condition_applied")
    assert any(payload["condition_type"] == "paralyzed" for payload in applied)
    started = _payloads(service, game_id, "concentration_started")
    assert any(payload["spell_id"] == "hold_person" for payload in started)
    broken = _payloads(service, game_id, "concentration_broken")
    assert any(payload["reason"] == "damage" for payload in broken)


def test_the_cleric_heals(played):
    service, game_id, view, wizard_id, cleric_id = played

    healing = _payloads(service, game_id, "healing_applied")
    assert healing
    assert all(payload["amount"] > 0 for payload in healing)


def test_fireball_never_threatens_an_ally(played):
    """The wizard's fireball gate is a property, not just script geometry:
    every recorded fireball target stands more than the 20 ft blast radius
    (5 ft per square, Chebyshev) from every party member's square, and the
    wizard — who is never in melee reach — takes no damage at all."""
    service, game_id, view, wizard_id, cleric_id = played

    positions = view.combat.map.positions
    party_squares = [positions[c.id] for c in view.party]
    fireballs = [
        payload
        for payload in _payloads(service, game_id, "spell_cast")
        if payload["spell_id"] == "fireball"
    ]
    assert fireballs
    for payload in fireballs:
        for target_id in payload["target_ids"]:
            target = positions[target_id]
            for ally in party_squares:
                chebyshev_ft = 5 * max(abs(target[0] - ally[0]), abs(target[1] - ally[1]))
                assert chebyshev_ft > 20, (
                    f"fireball target {target} within 20 ft of ally {ally}"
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
