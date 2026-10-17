# tests/conformance/test_death_conformance.py
"""R5 life-and-death conformance: the down-and-recover cycle per SRD 5.2.

Every case is a rulebook play through the public entry points (CombatEngine,
its resolvers, GameService) with seeded dice; golden values are transcribed
from SRD 5.2 (CC-BY-4.0) — never echoed from the implementation.
"""

from __future__ import annotations

from application.commands import (
    AddCharacterCommand,
    CreateGameCommand,
    WeaponSpec,
)
from application.game_service import GameService
from domain.character.abilities import AbilityScores
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.damage import apply_damage_and_drop
from domain.combat.engine import CombatEngine
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions import (
    ActionEconomy,
    GenericActionProposal,
    ActionType,
)
from domain.rules.conditions import ConditionType
from domain.rules.dice import DiceRoller
from domain.space.board import Board, Spawns
from domain.space.square import Square
from domain.world.game import Game
from infrastructure.events.in_memory import InMemoryEventRepository
from infrastructure.persistence.in_memory import InMemoryGameRepository


def _seed_with_rolls(rolls: list[int]) -> int:
    """Find a seed whose d20 sequence equals `rolls` (deterministic helper)."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


def _seed_after(prefix: int, rolls: list[int]) -> int:
    """Find a seed whose d20 sequence equals `rolls` after `prefix` rolls
    (the prefix is consumed by initiative; only the tail is pinned)."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        for _ in range(prefix):
            roller.roll_d20()
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


def _weapon(weapon_id: str, die_size: int, range_ft: int = 5) -> Weapon:
    return Weapon(
        weapon_id=weapon_id,
        name=weapon_id.replace("_", " ").title(),
        damage_die_count=1,
        damage_die_size=die_size,
        range_ft=range_ft,
    )


def _fighter() -> Character:
    return Character(
        id=CharacterId.generate(),
        name="Arin",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
        level=1,
        ability_scores=AbilityScores(
            strength=16,
            dexterity=13,
            constitution=15,
            intelligence=10,
            wisdom=12,
            charisma=9,
        ),
        armor_class=16,
        speed_ft=30,
        hit_points=HitPoints(current=12, maximum=12),
        equipped_weapon=_weapon("longsword", 8),
    )


def _goblin(hp: int = 7) -> Character:
    return Character(
        id=CharacterId.generate(),
        name="Goblin",
        character_type=CharacterType.MONSTER,
        character_class=None,
        level=1,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=14,
            constitution=10,
            intelligence=10,
            wisdom=8,
            charisma=8,
        ),
        armor_class=13,
        speed_ft=30,
        hit_points=HitPoints(current=hp, maximum=hp),
        equipped_weapon=_weapon("scimitar", 6),
    )


def _game(*members: Character) -> Game:
    game = Game(
        game_id=GameId.generate(),
        campaign_id=CampaignId.generate(),
        campaign_name="Conformance",
        seed=1,
    )
    for member in members:
        if member.character_type is CharacterType.MONSTER:
            game.add_enemy(member)
        else:
            game.add_party_member(member)
    return game


def _seat_first(combat, game: Game, character_id: CharacterId) -> None:
    """Seat character_id first in the initiative order (order is content)."""
    index = next(
        i
        for i, entry in enumerate(combat.entries)
        if entry.character_id == character_id
    )
    combat.entries.insert(0, combat.entries.pop(index))
    combat.turn_index = 0
    combat.economy = ActionEconomy(
        movement_budget_ft=game.characters[character_id].speed_ft
    )


def _scene(seed: int, *members: Character, first: Character | None = None):
    """A seeded fight on an open 10x10 board; `first` is seated to act."""
    game = _game(*members)
    engine = CombatEngine(DiceRoller(seed=seed))
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
        board=Board(10, 10),
        spawns=Spawns(
            party=tuple(Square(0, i) for i in range(len(game.party_ids))),
            enemies=tuple(Square(1, i) for i in range(len(game.enemy_ids))),
        ),
    )
    if first is not None:
        _seat_first(combat, game, first.id)
    collector.drain()  # discard the setup events
    return game, engine, combat, collector


def _drop(game, combat, collector, target: Character, damage: int = 6) -> None:
    """Setup, not assertion: drop a character through the shared R5 path.

    The target is first staged down to `damage` hp, so the final hit —
    whose wound is smaller than a full-hp character's pool — lands it at
    exactly 0 hp."""
    target.apply_damage(target.hit_points.current - damage)
    apply_damage_and_drop(game, combat, collector, target, damage, dice=DiceRoller(seed=0))
    assert target.hit_points.current == 0
    assert target.has_condition(ConditionType.UNCONSCIOUS)
    assert target.id in combat.dying
    collector.drain()


def _last(collector: EventCollector, event_type: str):
    return [e for e in collector.events if e.event_type == event_type][-1]


def _dying_save(engine, game, combat, collector) -> None:
    """Advance a full cycle so the dying actor rolls one death save.

    With two participants: the fighter's turn ends, the dying goblin is
    seated, and its turn end rolls the death save.
    """
    engine.advance_turn(game, combat, collector)
    engine.advance_turn(game, combat, collector)


# --- the dying cycle: three successes stabilize, three failures kill ------------


def test_dying_cycle_three_fails_three_successes() -> None:
    """SRD 5.2, ch. 9 Death Saving Throws: roll a bare d20 at the end of
    each of the dying creature's turns; 10+ is a success, 9- a failure.
    Three successes stabilize (0 hp, still unconscious, no more rolls);
    three failures kill. A natural 1 counts as TWO failures."""
    # (a) three successes: [12, 15, 11] -> stabilized.
    fighter = _fighter()
    goblin = _goblin(hp=20)
    seed = _seed_after(2, [12, 15, 11])  # init unpinned, then three saves
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _drop(game, combat, collector, goblin)
    for _ in range(3):
        _dying_save(engine, game, combat, collector)
    assert goblin.id not in combat.dying  # the tracker is spent
    assert goblin.hit_points.current == 0  # stable but still down
    assert goblin.has_condition(ConditionType.UNCONSCIOUS)  # and unconscious
    assert goblin.is_dead() is False
    stabilized = _last(collector, "stabilized")
    assert stabilized.payload["character_id"] == str(goblin.id)
    saves = [e for e in collector.events if e.event_type == "death_save_resolved"]
    assert [(s.payload["roll"], s.payload["success"]) for s in saves] == [
        (12, True),
        (15, True),
        (11, True),
    ]

    # (b) three failures: [9, 8, 7] -> dead on the third.
    fighter = _fighter()
    goblin = _goblin(hp=20)
    seed = _seed_with_rolls([15, 3, 9, 8, 7])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _drop(game, combat, collector, goblin)
    for _ in range(3):
        _dying_save(engine, game, combat, collector)
    assert goblin.is_dead() is True
    assert goblin.id not in combat.dying
    assert not goblin.has_condition(ConditionType.UNCONSCIOUS)  # stripped "defeated"
    defeated = _last(collector, "character_defeated")
    assert defeated.payload["character_id"] == str(goblin.id)
    saves = [e for e in collector.events if e.event_type == "death_save_resolved"]
    assert [(s.payload["roll"], s.payload["success"]) for s in saves] == [
        (9, False),
        (8, False),
        (7, False),
    ]

    # (c) a natural 1 counts as two failures: [1, 8] kills in two rolls.
    fighter = _fighter()
    goblin = _goblin(hp=20)
    seed = _seed_with_rolls([15, 3, 1, 8])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _drop(game, combat, collector, goblin)
    _dying_save(engine, game, combat, collector)  # the natural 1
    assert combat.dying[goblin.id].failures == 2  # one roll, two failures
    assert goblin.is_dead() is False
    _dying_save(engine, game, combat, collector)  # the 8: failure three
    assert goblin.is_dead() is True


# --- damage at 0 hp: automatic failures ----------------------------------------


def test_damage_at_zero_adds_a_fail_crit_adds_two() -> None:
    """SRD 5.2, ch. 9 Death Saving Throws: "damage at 0 hp... results in a
    death saving throw failure; a critical hit results in two failures."
    The dropped goblin takes a critical hit at 0 hp (two failures), then a
    normal hit (the third) — which kills."""
    fighter = _fighter()
    goblin = _goblin(hp=20)
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _drop(game, combat, collector, goblin)

    # A critical hit at 0 hp: two automatic failures.
    apply_damage_and_drop(
        game, combat, collector, goblin, 2, dice=DiceRoller(seed=0), is_critical=True
    )
    assert combat.dying[goblin.id].failures == 2
    failed = [e for e in collector.events if e.event_type == "death_save_failed"]
    assert len(failed) == 1
    assert failed[0].payload["automatic"] is True

    # A normal hit at 0 hp: the third failure — death.
    apply_damage_and_drop(game, combat, collector, goblin, 2, dice=DiceRoller(seed=0))
    assert goblin.id not in combat.dying  # death empties the tracker
    assert goblin.is_dead() is True
    failed = [e for e in collector.events if e.event_type == "death_save_failed"]
    assert len(failed) == 2  # the crit's two, then the normal hit's one
    assert "character_defeated" in [e.event_type for e in collector.events]


# --- massive damage ------------------------------------------------------------


def test_massive_damage_kills_instantly() -> None:
    """SRD 5.2, ch. 9 Instant Death: "massive damage can kill you
    instantly... when damage reduces you to 0 hp and there is damage
    remaining, you die if the remaining damage equals or exceeds your hit
    point maximum." Both sides of the boundary:
    (a) a full-HP 20-hp goblin takes exactly 20 damage — the remaining
        damage is 0, so it DIES NOT: it drops dying at 0 hp with the
        death-save machinery engaged;
    (b) a goblin staged to 5 hp takes 30 damage — the remaining 25 exceeds
        the 20 maximum: dead outright, no dying tracker, no unconscious
        condition, no death saves."""
    fighter = _fighter()
    goblin = _goblin(hp=20)
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)

    # (a) exactly-max damage on a full-HP creature: dying, not dead.
    apply_damage_and_drop(game, combat, collector, goblin, 20, dice=DiceRoller(seed=0))
    assert goblin.hit_points.current == 0
    assert goblin.is_dead() is False
    assert goblin.has_condition(ConditionType.UNCONSCIOUS)
    assert goblin.id in combat.dying  # death saves engaged
    assert "character_defeated" not in [e.event_type for e in collector.events]
    collector.drain()

    # (b) remaining damage >= hit point maximum: instant death. A fresh
    # play: the goblin is staged to 5 hp, then takes 30 — the remaining 25
    # exceeds the 20 maximum.
    fighter = _fighter()
    goblin = _goblin(hp=20)
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    goblin.apply_damage(15)  # 20 -> 5 hp (staging, not assertion)
    collector.drain()
    apply_damage_and_drop(game, combat, collector, goblin, 30, dice=DiceRoller(seed=0))
    assert goblin.hit_points.current == 0
    assert goblin.is_dead() is True
    assert not goblin.has_condition(ConditionType.UNCONSCIOUS)
    assert goblin.id not in combat.dying
    assert "dropped_unconscious" not in [e.event_type for e in collector.events]
    assert _last(collector, "character_defeated").payload["character_id"] == str(goblin.id)


# --- Medicine stabilization ----------------------------------------------------


def _cleric() -> Character:
    # SRD 5.2 ch. 5 cleric: Wisdom is the Medicine-relevant ability here.
    return Character(
        id=CharacterId.generate(),
        name="Cara",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.CLERIC,
        level=1,
        ability_scores=AbilityScores(
            strength=10,
            dexterity=10,
            constitution=12,
            intelligence=10,
            wisdom=16,
            charisma=10,
        ),
        armor_class=12,
        speed_ft=30,
        hit_points=HitPoints(current=12, maximum=12),
        equipped_weapon=_weapon("mace", 6),
    )


def test_medicine_stabilization_dc_10() -> None:
    """SRD 5.2, ch. 9 Stabilizing a Creature: an action to reach a dying
    creature and make a DC 10 Wisdom (Medicine) check. Success stops the
    dying rolls — the creature stays unconscious at 0 hp; failure changes
    nothing but still spends the action."""
    fighter = _fighter()
    cleric = _cleric()
    goblin = _goblin()

    # Success: the check rolls a natural 10 (total 11 vs DC 10).
    seed = _seed_with_rolls([15, 3, 3, 10])  # init x3, then the check
    game, engine, combat, collector = _scene(seed, fighter, cleric, goblin, first=fighter)
    _drop(game, combat, collector, cleric)
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id, action_type=ActionType.STABILIZE, target_id=cleric.id
        ),
        collector,
    ).valid
    resolved = _last(collector, "stabilize_resolved")
    assert resolved.payload["roll"] == 10
    assert resolved.payload["modifier"] == 1  # the fighter's Wisdom 12
    assert resolved.payload["total"] == 11
    assert resolved.payload["success"] is True
    assert cleric.id not in combat.dying  # no more death saves
    assert cleric.hit_points.current == 0  # stable but still down
    assert cleric.has_condition(ConditionType.UNCONSCIOUS)
    assert _last(collector, "stabilized").payload["character_id"] == str(cleric.id)

    # Failure: a natural 3 (total 4) leaves the tracker in place.
    fighter = _fighter()
    cleric = _cleric()
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3, 3, 3])
    game, engine, combat, collector = _scene(seed, fighter, cleric, goblin, first=fighter)
    _drop(game, combat, collector, cleric)
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id, action_type=ActionType.STABILIZE, target_id=cleric.id
        ),
        collector,
    ).valid
    resolved = _last(collector, "stabilize_resolved")
    assert resolved.payload["roll"] == 3
    assert resolved.payload["success"] is False
    assert cleric.id in combat.dying  # still dying
    assert "stabilized" not in [e.event_type for e in collector.events]


# --- healing wakes -------------------------------------------------------------


def test_healing_wakes_at_one() -> None:
    """SRD 5.2, ch. 9: "any healing... brings you back to consciousness"
    — hp above 0 leaves dying and removes unconscious (R5 spec §3)."""
    fighter = _fighter()
    goblin = _goblin(hp=20)
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _drop(game, combat, collector, goblin)

    assert engine.apply_healing(game, combat, collector, goblin.id, 5).valid

    assert goblin.hit_points.current == 5
    assert not goblin.has_condition(ConditionType.UNCONSCIOUS)
    assert goblin.id not in combat.dying
    healed = _last(collector, "healing_applied")
    assert healed.payload["amount"] == 5
    assert healed.payload["hp_before"] == 0
    assert healed.payload["hp_after"] == 5
    removed = _last(collector, "condition_removed")
    assert removed.payload["condition_type"] == "unconscious"
    assert removed.payload["reason"] == "removed"


# --- rests (R5 via the application service) ------------------------------------


def _service() -> GameService:
    event_store = InMemoryEventRepository()
    return GameService(InMemoryGameRepository(event_store), event_store)


def _fighter_command() -> AddCharacterCommand:
    return AddCharacterCommand(
        name="Arin",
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
            range_ft=5,
        ),
    )


def _wizard_command() -> AddCharacterCommand:
    return AddCharacterCommand(
        name="Wex",
        character_type="player",
        character_class="wizard",
        level=1,
        strength=8,
        dexterity=13,
        constitution=12,
        intelligence=16,
        wisdom=10,
        charisma=10,
        armor_class=11,
        speed_ft=30,
        max_hp=8,
    )


def test_short_rest_spends_hit_dice() -> None:
    """SRD 5.2, ch. 9 Short Rest: "spend one or more Hit Dice... for each
    die spent, roll it and add the Constitution modifier, and recover hit
    points." The fighter spends 2 of 3 d10s; the healing is the seeded roll
    plus 2 per die (Constitution 15), clamped to the hp missing."""
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command())
    member = service._game(game_id).characters[arin_id]
    member.hit_dice_total = 3
    member.apply_damage(10)  # 12 -> 2 hp

    report = service.short_rest(game_id, 2)

    assert report.accepted is True
    expected = DiceRoller(seed=1).roll(2, 10).total + 2 * 2  # 2d10 + 2 per die
    assert member.hit_points.current == 2 + min(expected, 10)  # clamped at max
    assert member.hit_dice_spent == 2  # spent, not restored (a long rest does that)
    assert member.available_hit_dice() == 1
    spent = [e for e in report.events if e.event_type == "hit_dice_spent"][0]
    assert spent.payload["dice"] == 2
    completed = [e for e in report.events if e.event_type == "short_rest_completed"][0]
    assert completed.payload["character_ids"] == [str(arin_id)]


def test_long_rest_restores_hp_hit_dice_and_slots() -> None:
    """SRD 5.2, ch. 9 Long Rest: "regain all lost hit points... regain hit
    dice... half your maximum (minimum one)" — and the R9 extension: every
    spell slot pool refills."""
    service = _service()
    game_id = service.create_game(CreateGameCommand(seed=1, campaign_name="Ruins"))
    arin_id = service.add_character(game_id, _fighter_command())
    wex_id = service.add_character(game_id, _wizard_command())
    game = service._game(game_id)
    fighter = game.characters[arin_id]
    wizard = game.characters[wex_id]
    fighter.apply_damage(7)  # 12 -> 5 hp
    fighter.hit_dice_total = 4
    fighter.hit_dice_spent = 3  # 1 of 4 dice available
    wizard.spell_slots_used = (1, 0, 0, 0, 0, 0, 0, 0, 0)  # SRD: 2 slots at level 1

    report = service.long_rest(game_id)

    assert report.accepted is True
    assert fighter.hit_points.current == 12  # all lost hp regained
    assert fighter.available_hit_dice() == 2  # half the total (of 4)
    assert wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)  # slots refilled
    healed = [e for e in report.events if e.event_type == "healing_applied"]
    assert len(healed) == 1
    assert healed[0].payload["amount"] == 7
    completed = [e for e in report.events if e.event_type == "long_rest_completed"][0]
    assert completed.payload["character_ids"] == [str(arin_id)]
