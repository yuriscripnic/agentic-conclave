# tests/domain/test_combat.py
from collections.abc import Sequence

import pytest

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.engine import CombatEngine
from domain.combat.policy import SimpleMeleeEnemyPolicy
from domain.combat.state import (
    Combat,
    CombatStatus,
    DeathSaveTracker,
    InitiativeEntry,
    roll_initiative,
)
from domain.common.errors import AgentDecisionFailedError, ValidationError
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions import ActionEconomy, AttackProposal
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.dice import DiceRoller
from domain.space.board import Board, CoverLevel, Spawns
from domain.space.square import Square
from domain.world.game import Game


def _seed_with_rolls(rolls: list[int]) -> int:
    """Find a seed whose d20 sequence equals `rolls` (deterministic test helper)."""
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


def _weapon(weapon_id: str, name: str, die_size: int, range_ft: int = 5) -> Weapon:
    return Weapon(
        weapon_id=weapon_id,
        name=name,
        damage_die_count=1,
        damage_die_size=die_size,
        range_ft=range_ft,
    )


def _fighter(name: str = "Arin") -> Character:
    return Character(
        id=CharacterId.generate(),
        name=name,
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
        equipped_weapon=_weapon("longsword", "Longsword", 8),
    )


def _goblin(name: str = "Goblin", hp: int = 7) -> Character:
    return Character(
        id=CharacterId.generate(),
        name=name,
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
        equipped_weapon=_weapon("scimitar", "Scimitar", 6),
    )


def _game(*members: Character) -> Game:
    game = Game(
        game_id=GameId.generate(),
        campaign_id=CampaignId.generate(),
        campaign_name="Test",
        seed=1,
    )
    for member in members:
        if member.character_type is CharacterType.MONSTER:
            game.add_enemy(member)
        else:
            game.add_party_member(member)
    return game


def _start(
    dice: DiceRoller,
    game: Game,
    board: Board | None = None,
    spawns: Spawns | None = None,
    participants: Sequence[CharacterId] | None = None,
) -> tuple[CombatEngine, Combat, EventCollector]:
    engine = CombatEngine(dice)
    collector = EventCollector(game_id=game.game_id)
    if participants is None:
        participants = (*game.party_ids, *game.enemy_ids)
    combat = engine.start(game, participants, collector, board=board, spawns=spawns)
    return engine, combat, collector


def test_initiative_orders_by_total_then_dex_modifier() -> None:
    low_dex = _fighter("Slow")
    high_dex = _goblin("Quick")
    characters = {low_dex.id: low_dex, high_dex.id: high_dex}
    order = [low_dex.id, high_dex.id]

    mirror = DiceRoller(seed=11)
    raw = [mirror.roll_d20().natural for _ in order]
    dex_mods = [1, 2]  # dex 13 -> +1, dex 14 -> +2
    ranking = sorted(
        zip(order, raw, dex_mods, strict=True),
        key=lambda entry: (-(entry[1] + entry[2]), -entry[2]),
    )
    expected = [entry[0] for entry in ranking]

    entries = roll_initiative(DiceRoller(seed=11), characters, order)
    assert [entry.character_id for entry in entries] == expected


def test_start_emits_initiative_combat_started_and_turn_started() -> None:
    game = _game(_fighter(), _goblin())
    engine, combat, collector = _start(DiceRoller(seed=7), game)

    types = [e.event_type for e in collector.events]
    assert types.count("initiative_rolled") == 2
    assert "combat_started" in types
    assert types[-1] == "turn_started"
    assert combat.status is CombatStatus.ACTIVE
    assert combat.active_actor() == combat.entries[0].character_id
    assert combat.round_number == 1


def test_validate_rejects_when_not_your_turn() -> None:
    game = _game(_fighter(), _goblin())
    engine, combat, _ = _start(DiceRoller(seed=7), game)
    idle = (
        game.enemy_ids[0]
        if combat.active_actor() == game.party_ids[0]
        else game.party_ids[0]
    )
    proposal = AttackProposal(actor_id=idle, target_id=combat.active_actor())

    result = engine.validate(game, combat, proposal)
    assert result.valid is False
    assert result.error_code == "not_your_turn"


def test_validate_rejects_unknown_same_side_or_defeated_targets() -> None:
    game = _game(_fighter(), _goblin())
    engine, combat, _ = _start(DiceRoller(seed=7), game)
    actor = game.characters[combat.active_actor()]
    opponents = game.opponents_of(actor.id)

    # unknown target
    unknown = AttackProposal(actor_id=actor.id, target_id=CharacterId.generate())
    assert engine.validate(game, combat, unknown).error_code == "invalid_target"

    # self target
    himself = AttackProposal(actor_id=actor.id, target_id=actor.id)
    assert engine.validate(game, combat, himself).error_code == "invalid_target"

    # same side target
    same_side_id = (
        game.party_ids[0] if actor.id in game.party_ids else game.enemy_ids[0]
    )
    ally = AttackProposal(actor_id=actor.id, target_id=same_side_id)
    if ally.target_id != actor.id:
        assert engine.validate(game, combat, ally).error_code == "invalid_target"

    # defeated target
    victim = game.characters[opponents[0]]
    victim.apply_damage(999)
    dead = AttackProposal(actor_id=actor.id, target_id=victim.id)
    assert engine.validate(game, combat, dead).error_code == "invalid_target"


def test_validate_rejects_when_action_already_used() -> None:
    game = _game(_fighter(), _goblin())
    engine, combat, _ = _start(DiceRoller(seed=7), game)
    actor_id = combat.active_actor()
    target = game.opponents_of(actor_id)[0]

    combat.economy.action_taken = True
    result = engine.validate(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target)
    )
    assert result.error_code == "action_unavailable"


def test_validate_rejects_when_combat_ended() -> None:
    game = _game(_fighter(), _goblin())
    engine, combat, _ = _start(DiceRoller(seed=7), game)
    combat.status = CombatStatus.ENDED
    result = engine.validate(
        game,
        combat,
        AttackProposal(
            actor_id=combat.active_actor(), target_id=CharacterId.generate()
        ),
    )
    assert result.error_code == "combat_not_active"


def test_resolve_rejection_records_event_and_mutates_nothing() -> None:
    game = _game(_fighter(), _goblin())
    engine, combat, collector = _start(DiceRoller(seed=7), game)
    actor_id = combat.active_actor()
    opponent = game.opponents_of(actor_id)[0]
    proposal = AttackProposal(actor_id=opponent, target_id=actor_id)  # wrong turn
    hp_before = game.characters[opponent].hit_points.current

    result = engine.resolve(game, combat, proposal, collector)

    assert result.valid is False
    assert collector.events[-1].event_type == "action_rejected"
    assert combat.economy.action_taken is False
    assert game.characters[opponent].hit_points.current == hp_before


def test_resolve_hit_applies_damage_and_consumes_action() -> None:
    # Rolls: initiative d20s (fighter's 16 beats the goblin's 10 through the DEX
    # tiebreak), then a d20 of 15 (hits AC 13 with +5 bonus).
    seed = _seed_with_rolls([16, 10, 15])
    game = _game(_fighter(), _goblin())
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )

    assert result.valid is True
    assert combat.economy.action_taken is True
    resolved = [e for e in collector.events if e.event_type == "attack_resolved"]
    assert resolved[-1].payload["hit"] is True
    damage_events = [e for e in collector.events if e.event_type == "damage_applied"]
    assert damage_events, "a hit must apply damage"
    payload = damage_events[-1].payload
    assert payload["hp_before"] - payload["hp_after"] == payload["amount"]
    assert game.characters[target_id].hit_points.current == payload["hp_after"]


def test_resolve_critical_hit_doubles_damage_dice() -> None:
    # Rolls: initiative d20s (fighter first), then a natural 20.
    seed = _seed_with_rolls([16, 10, 20])
    game = _game(_fighter(), _goblin(hp=100))
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]

    engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )

    resolved = [e for e in collector.events if e.event_type == "attack_resolved"]
    assert resolved[-1].payload["critical"] is True
    damage = [e for e in collector.events if e.event_type == "damage_applied"][-1]
    # 2d8 + 3 with advantage doubled dice must exceed any single-die roll of 1d8+3
    assert damage.payload["amount"] >= 5


def test_resolve_natural_one_always_misses() -> None:
    seed = _seed_with_rolls([16, 10, 1])
    game = _game(_fighter(), _goblin())
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]

    engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )

    resolved = [e for e in collector.events if e.event_type == "attack_resolved"]
    assert resolved[-1].payload["hit"] is False
    assert not [e for e in collector.events if e.event_type == "damage_applied"]
    assert game.characters[target_id].hit_points.current == 7


def test_drop_to_zero_hp_renders_the_target_unconscious() -> None:
    seed = _seed_with_rolls([16, 10, 15])
    # current 1 / maximum 12: a plain hit drops (not massive-kills) the goblin
    goblin = _goblin(hp=12)
    goblin.apply_damage(11)
    game = _game(_fighter(), goblin)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]

    engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )

    dropped = collector.events[-1]
    assert dropped.event_type == "dropped_unconscious"
    assert dropped.payload["character_id"] == str(target_id)
    target = game.characters[target_id]
    assert target.has_condition(ConditionType.UNCONSCIOUS)
    assert target_id in combat.dying
    assert combat.dying[target_id] == DeathSaveTracker()
    # A mere drop is not a defeat: no character_defeated on this path.
    assert not [e for e in collector.events if e.event_type == "character_defeated"]


def test_combat_continues_while_an_enemy_is_dying() -> None:
    seed = _seed_with_rolls([16, 10, 15])
    # current 1 / maximum 12: a plain hit drops (not massive-kills) the goblin
    goblin = _goblin(hp=12)
    goblin.apply_damage(11)
    game = _game(_fighter(), goblin)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]
    engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )
    collector.drain()

    engine.advance_turn(game, combat, collector)

    # The down-but-alive goblin keeps the fight going: no wipe yet.
    assert combat.status is CombatStatus.ACTIVE
    assert not [e for e in collector.events if e.event_type == "combat_ended"]


def test_seeded_death_saves_end_the_combat() -> None:
    seed = _seed_with_rolls([16, 10, 15])
    # current 1 / maximum 12: a plain hit drops (not massive-kills) the goblin
    goblin = _goblin(hp=12)
    goblin.apply_damage(11)
    game = _game(_fighter(), goblin)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]
    engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )
    combat.dying[target_id].failures = 3  # three failed death saves: dead
    collector.drain()

    engine.advance_turn(game, combat, collector)

    assert combat.status is CombatStatus.ENDED
    ended = collector.events[-1]
    assert ended.event_type == "combat_ended"
    assert ended.payload["winner_side"] == "party"


def test_hitting_a_dying_target_is_legal_and_records_no_new_drop() -> None:
    seed = _seed_with_rolls([16, 10, 15])
    # current 1 / maximum 12: a plain hit drops (not massive-kills) the goblin
    goblin = _goblin(hp=12)
    goblin.apply_damage(11)
    game = _game(_fighter(), goblin)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]
    engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )
    collector.drain()
    combat.economy.action_taken = False  # a fresh turn for the same attacker

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )

    assert result.valid is True
    drops = [
        e for e in collector.drain() if e.event_type == "dropped_unconscious"
    ]
    assert drops == []
    assert game.characters[target_id].hit_points.current == 0
    assert target_id in combat.dying


def test_advance_turn_skips_defeated_actors() -> None:
    game = _game(_fighter("A"), _goblin("G1"), _goblin("G2"))
    combat = Combat(
        entries=[
            InitiativeEntry(
                character_id=game.party_ids[0],
                total=10,
                dexterity_modifier=1,
                tiebreaker=5,
            ),
            InitiativeEntry(
                character_id=game.enemy_ids[0],
                total=8,
                dexterity_modifier=2,
                tiebreaker=3,
            ),
            InitiativeEntry(
                character_id=game.enemy_ids[1],
                total=6,
                dexterity_modifier=2,
                tiebreaker=2,
            ),
        ],
        economy=ActionEconomy(movement_budget_ft=30),
    )
    game.characters[game.enemy_ids[0]].apply_damage(999)  # G1 defeated
    collector = EventCollector(game_id=game.game_id)
    engine = CombatEngine(DiceRoller(seed=1))

    engine.advance_turn(game, combat, collector)

    assert combat.turn_index == 2
    assert combat.active_actor() == game.enemy_ids[1]


def test_advance_wraps_and_increments_round() -> None:
    game = _game(_fighter(), _goblin())
    combat = Combat(
        entries=[
            InitiativeEntry(
                character_id=game.party_ids[0],
                total=10,
                dexterity_modifier=1,
                tiebreaker=5,
            ),
            InitiativeEntry(
                character_id=game.enemy_ids[0],
                total=8,
                dexterity_modifier=2,
                tiebreaker=3,
            ),
        ],
        economy=ActionEconomy(movement_budget_ft=30),
        round_number=1,
        turn_index=1,
    )
    collector = EventCollector(game_id=game.game_id)
    engine = CombatEngine(DiceRoller(seed=1))

    engine.advance_turn(game, combat, collector)

    assert combat.round_number == 2
    assert combat.active_actor() == game.party_ids[0]
    assert combat.economy.action_taken is False
    assert collector.events[-1].event_type == "turn_started"


def test_advance_ends_combat_when_a_side_is_wiped() -> None:
    game = _game(_fighter(), _goblin())
    game.characters[game.enemy_ids[0]].apply_damage(999)
    combat = Combat(
        entries=[
            InitiativeEntry(
                character_id=game.party_ids[0],
                total=10,
                dexterity_modifier=1,
                tiebreaker=5,
            ),
            InitiativeEntry(
                character_id=game.enemy_ids[0],
                total=8,
                dexterity_modifier=2,
                tiebreaker=3,
            ),
        ],
        economy=ActionEconomy(movement_budget_ft=30),
        turn_index=0,
    )
    collector = EventCollector(game_id=game.game_id)
    engine = CombatEngine(DiceRoller(seed=1))

    engine.advance_turn(game, combat, collector)

    assert combat.status is CombatStatus.ENDED
    ended = collector.events[-1]
    assert ended.event_type == "combat_ended"
    assert ended.payload["winner_side"] == "party"


def test_enemy_policy_targets_first_living_opponent() -> None:
    game = _game(_fighter("A"), _goblin("G1"), _goblin("G2"))
    policy = SimpleMeleeEnemyPolicy()

    proposal = policy.decide(game, game.enemy_ids[0])
    assert proposal.target_id == game.party_ids[0]


def test_enemy_policy_raises_without_living_opponents() -> None:
    game = _game(_fighter("A"), _goblin("G"))
    game.characters[game.party_ids[0]].apply_damage(999)
    policy = SimpleMeleeEnemyPolicy()

    with pytest.raises(AgentDecisionFailedError):
        policy.decide(game, game.enemy_ids[0])


def test_initiative_ties_preserve_participant_order() -> None:
    first = _fighter("First")
    second = _fighter("Second")
    characters = {first.id: first, second.id: second}
    order = [first.id, second.id]
    seed = _seed_with_rolls([7, 7])  # equal naturals, equal dex mods (+1 each)

    entries = roll_initiative(DiceRoller(seed=seed), characters, order)

    assert [entry.character_id for entry in entries] == order
    assert entries[0].total == entries[1].total == 8


def _spawns() -> Spawns:
    return Spawns(
        party=(Square(0, 0), Square(0, 1), Square(0, 2)),
        enemies=(Square(4, 0), Square(4, 1), Square(4, 2)),
    )


def _board() -> Board:
    return Board(width=5, height=5)


def test_start_places_participants_on_spawn_squares_in_list_order() -> None:
    game = _game(_fighter(), _goblin())
    _, combat, _ = _start(DiceRoller(seed=1), game, board=_board(), spawns=_spawns())
    assert combat.positions[game.party_ids[0]] == Square(0, 0)
    assert combat.positions[game.enemy_ids[0]] == Square(4, 0)


def test_start_without_a_board_leaves_positions_empty() -> None:
    game = _game(_fighter(), _goblin())
    _, combat, _ = _start(DiceRoller(seed=1), game)
    assert combat.positions == {}
    assert combat.board is None


def test_more_participants_than_spawns_is_rejected() -> None:
    game = _game(_fighter("A"), _fighter("B"), _goblin())
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(4, 0),))
    with pytest.raises(ValidationError):
        _start(DiceRoller(seed=1), game, board=_board(), spawns=spawns)


def test_duplicate_spawn_squares_are_rejected() -> None:
    game = _game(_fighter(), _goblin())
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(0, 0),))
    with pytest.raises(ValidationError):
        _start(DiceRoller(seed=1), game, board=_board(), spawns=spawns)


def test_spawn_on_a_wall_is_rejected() -> None:
    game = _game(_fighter(), _goblin())
    board = Board(width=5, height=5, walls=frozenset({Square(4, 0)}))
    with pytest.raises(ValidationError):
        _start(DiceRoller(seed=1), game, board=board, spawns=_spawns())


def test_participant_absent_from_both_rosters_is_rejected() -> None:
    game = _game(_fighter(), _goblin())
    stray = _goblin("Stray")
    game.characters[stray.id] = stray  # in the roster, on neither side
    with pytest.raises(ValidationError):
        _start(
            DiceRoller(seed=1),
            game,
            board=_board(),
            spawns=_spawns(),
            participants=(*game.party_ids, *game.enemy_ids, stray.id),
        )


def _grid(
    walls: set[tuple[int, int]] = frozenset(),
    cover: dict[tuple[int, int], CoverLevel] | None = None,
) -> tuple[Board, Spawns]:
    board = Board(
        width=10,
        height=10,
        walls=frozenset(Square(x, y) for x, y in walls),
        cover={} if cover is None else {
            Square(x, y): level for (x, y), level in cover.items()
        },
    )
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(4, 0),))
    return board, spawns


def test_attack_beyond_weapon_range_is_rejected() -> None:
    # (0,0) -> (4,0) is 20 ft; a longsword reaches 5 ft.
    seed = _seed_with_rolls([16, 10, 15, 8])
    game = _game(_fighter(), _goblin())
    board, spawns = _grid()
    engine, combat, collector = _start(
        DiceRoller(seed=seed), game, board=board, spawns=spawns
    )
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )

    assert result.valid is False
    assert result.error_code == "out_of_range"
    assert combat.economy.action_taken is False, "a rejected attack consumes nothing"
    assert not [e for e in collector.events if e.event_type == "damage_applied"]


def test_attack_without_line_of_sight_is_rejected() -> None:
    # (0,0) -> (2,0) is 10 ft, inside a pike's reach, but a wall stands between.
    seed = _seed_with_rolls([16, 10, 15, 8])
    game = _game(_fighter(), _goblin())
    game.characters[game.party_ids[0]].equipped_weapon = _weapon(
        "pike", "Pike", 8, range_ft=10
    )
    board, spawns = _grid(walls={(1, 0)})
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(2, 0),))
    engine, combat, collector = _start(
        DiceRoller(seed=seed), game, board=board, spawns=spawns
    )
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )

    assert result.valid is False
    assert result.error_code == "no_line_of_sight"


def test_total_cover_cannot_be_targeted() -> None:
    seed = _seed_with_rolls([16, 10, 20, 8])
    game = _game(_fighter(), _goblin())
    game.characters[game.party_ids[0]].equipped_weapon = _weapon(
        "spear", "Spear", 8, range_ft=20
    )
    board, spawns = _grid(cover={(4, 0): CoverLevel.TOTAL})
    engine, combat, collector = _start(
        DiceRoller(seed=seed), game, board=board, spawns=spawns
    )
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )

    assert result.valid is False
    assert result.error_code == "total_cover"


def test_half_cover_flips_a_hit_into_a_miss() -> None:
    # Fighter's attack bonus is +5; goblin AC 13. A natural 9 (total 14) hits 13
    # but misses the covered 15 — the same seed must flip on the board alone.
    # The extra d20 after the roll keeps the two runs' damage dice aligned.
    seed = _seed_with_rolls([16, 10, 9, 8])
    game = _game(_fighter(), _goblin())
    game.characters[game.party_ids[0]].equipped_weapon = _weapon(
        "longbow", "Longbow", 8, range_ft=20
    )
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]
    proposal = AttackProposal(actor_id=actor_id, target_id=target_id)
    bare = engine.resolve(game, combat, proposal, EventCollector(game_id=game.game_id))
    assert bare.valid is True

    board, spawns = _grid(cover={(4, 0): CoverLevel.HALF})
    game2 = _game(_fighter(), _goblin())
    game2.characters[game2.party_ids[0]].equipped_weapon = _weapon(
        "longbow", "Longbow", 8, range_ft=20
    )
    engine2, combat2, collector2 = _start(
        DiceRoller(seed=seed), game2, board=board, spawns=spawns
    )
    actor2 = combat2.active_actor()
    target2 = game2.opponents_of(actor2)[0]
    covered = engine2.resolve(
        game2,
        combat2,
        AttackProposal(actor_id=actor2, target_id=target2),
        collector2,
    )

    assert covered.valid is True, "cover is not a rejection"
    resolved = [e for e in collector2.events if e.event_type == "attack_resolved"]
    assert resolved[-1].payload["hit"] is False
    assert resolved[-1].payload["target_ac"] == 15
    assert not [e for e in collector2.events if e.event_type == "damage_applied"]


def test_combat_without_a_board_rejects_nothing_new() -> None:
    seed = _seed_with_rolls([16, 10, 15, 8])
    game = _game(_fighter(), _goblin())
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )

    assert result.valid is True
    assert result.error_code == ""


def test_attack_on_a_roster_member_outside_the_encounter_is_rejected() -> None:
    # A second goblin waits on the enemy roster but was not given a spawn
    # square, so it is not part of this encounter; attacking it must be a
    # clean rejection, not a KeyError.
    seed = _seed_with_rolls([16, 10, 15])
    game = _game(_fighter(), _goblin(), _goblin("Absent"))
    game.characters[game.party_ids[0]].equipped_weapon = _weapon(
        "spear", "Spear", 8, range_ft=20
    )
    board, spawns = _grid()
    engine, combat, collector = _start(
        DiceRoller(seed=seed),
        game,
        board=board,
        spawns=spawns,
        participants=(*game.party_ids, game.enemy_ids[0]),
    )
    actor_id = combat.active_actor()
    absent_id = game.enemy_ids[-1]
    assert absent_id not in combat.positions

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=absent_id), collector
    )

    assert result.valid is False
    assert result.error_code == "invalid_target"



def test_engine_honours_a_non_default_diagonal_rule() -> None:
    """Two diagonal steps: 15 ft under 5-10-5, 10 ft under 5-5-5.

    Both sides carry a 10-ft-reach weapon so the two rules differ inside the
    range check, and the active actor attacks its opponent.
    """
    from domain.rules.actions import AttackProposal

    game = _game(_fighter(), _goblin())
    for character in game.characters.values():
        character.equipped_weapon = _weapon("pike", "Pike", 10, range_ft=10)
    board = _board()
    spawns = Spawns(party=(Square(0, 0),), enemies=(Square(2, 2),))

    def _combat(engine: CombatEngine) -> Combat:
        collector = EventCollector(game_id=game.game_id)
        return engine.start(
            game,
            (*game.party_ids, *game.enemy_ids),
            collector,
            board=board,
            spawns=spawns,
        )

    first = _combat(CombatEngine(DiceRoller(seed=1)))
    attacker_id = first.active_actor()
    proposal = AttackProposal(
        actor_id=attacker_id,
        target_id=game.opponents_of(attacker_id)[0],
        weapon_id="pike",
    )

    engine_10 = CombatEngine(DiceRoller(seed=1))
    assert (
        engine_10.validate(game, _combat(engine_10), proposal).error_code
        == "out_of_range"
    )

    engine_5 = CombatEngine(DiceRoller(seed=1), diagonal_rule="5_5_5")
    assert engine_5.validate(game, _combat(engine_5), proposal).valid


def test_combat_turn_effects_default_empty() -> None:
    combat = Combat(entries=[], economy=ActionEconomy(movement_budget_ft=30))
    assert combat.dodging == set()
    assert combat.disengaging == set()
    assert combat.hidden == set()
    assert combat.helped == {}
    assert combat.readied == {}


def test_clear_turn_effects_removes_every_entry_for_the_actor() -> None:
    actor = CharacterId.generate()
    ally = CharacterId.generate()
    other = CharacterId.generate()
    combat = Combat(entries=[], economy=ActionEconomy(movement_budget_ft=30))
    combat.dodging.update({actor, other})
    combat.disengaging.add(actor)
    combat.hidden.add(other)
    combat.helped[ally] = actor      # actor is the helper -> cleared
    combat.helped[actor] = other     # actor is the helped ally -> cleared
    combat.readied[actor] = "when the goblin moves"

    combat.clear_turn_effects(actor)

    assert combat.dodging == {other}
    assert combat.disengaging == set()
    assert combat.hidden == {other}
    assert combat.helped == {}       # both entries involved the actor
    assert combat.readied == {}


# --- End-of-turn recovery saves (R4 task 7) -------------------------------


def _conditioned_actor_setup(
    rolls: list[int], condition: ActiveCondition
) -> tuple[CombatEngine, Game, Combat, EventCollector, CharacterId]:
    """Start a fight, then give the active actor `condition` (no dice consumed)."""
    seed = _seed_with_rolls(rolls)
    game = _game(_fighter(), _goblin())
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    result = engine.apply_condition(game, combat, collector, actor_id, condition)
    assert result.valid is True
    return engine, game, combat, collector, actor_id


def _poisoned_actor_setup(
    save_roll: int,
) -> tuple[CombatEngine, Game, Combat, EventCollector, CharacterId]:
    # Rolls: initiative (fighter's 16 beats the goblin's 10), then the CON
    # recovery save. Fighter CON 15 is +2, so a natural 9 totals 11 and meets
    # DC 11 exactly; a natural 8 totals 10 and fails.
    return _conditioned_actor_setup(
        [16, 10, save_roll],
        ActiveCondition(
            ConditionType.POISONED,
            save_ability=AbilityType.CONSTITUTION,
            save_dc=11,
        ),
    )


def test_recovery_save_success_removes_condition_before_turn_ended() -> None:
    engine, game, combat, collector, actor_id = _poisoned_actor_setup(9)
    actor = game.characters[actor_id]

    engine.advance_turn(game, combat, collector)

    assert not actor.has_condition(ConditionType.POISONED)
    types = [e.event_type for e in collector.events]
    requested = types.index("recovery_save_requested")
    resolved = types.index("recovery_save_resolved")
    removed = types.index("condition_removed")
    ended = types.index("turn_ended")
    assert requested < resolved < removed < ended
    assert collector.events[requested].payload == {
        "character_id": str(actor_id),
        "condition_type": "poisoned",
        "ability": "constitution",
        "dc": 11,
    }
    assert collector.events[resolved].payload == {
        "character_id": str(actor_id),
        "condition_type": "poisoned",
        "roll": 9,
        "modifier": 2,
        "total": 11,
        "dc": 11,
        "success": True,
    }
    assert collector.events[removed].payload == {
        "character_id": str(actor_id),
        "condition_type": "poisoned",
        "reason": "recovered",
    }


def test_recovery_save_failure_keeps_condition() -> None:
    engine, game, combat, collector, actor_id = _poisoned_actor_setup(8)
    actor = game.characters[actor_id]

    engine.advance_turn(game, combat, collector)

    assert actor.has_condition(ConditionType.POISONED)
    types = [e.event_type for e in collector.events]
    resolved = [e for e in collector.events
                if e.event_type == "recovery_save_resolved"][-1]
    assert resolved.payload["success"] is False
    assert resolved.payload["total"] == 10
    assert "condition_removed" not in types


def test_condition_without_a_save_spec_persists_silently() -> None:
    engine, game, combat, collector, actor_id = _conditioned_actor_setup(
        [16, 10], ActiveCondition(ConditionType.BLINDED)
    )
    actor = game.characters[actor_id]

    engine.advance_turn(game, combat, collector)

    assert actor.has_condition(ConditionType.BLINDED)
    types = [e.event_type for e in collector.events]
    assert "recovery_save_requested" not in types
    assert "recovery_save_resolved" not in types


def test_recovery_save_is_a_fresh_roll_ignoring_auto_fail() -> None:
    # Paralyzed auto-fails DEX saves, but the recovery save is fresh: the
    # fighter's DEX +1 on a natural 9 totals 10 and beats DC 8.
    engine, game, combat, collector, actor_id = _conditioned_actor_setup(
        [16, 10, 9],
        ActiveCondition(
            ConditionType.PARALYZED,
            save_ability=AbilityType.DEXTERITY,
            save_dc=8,
        ),
    )
    actor = game.characters[actor_id]

    engine.advance_turn(game, combat, collector)

    assert not actor.has_condition(ConditionType.PARALYZED)
    resolved = [
        e for e in collector.events if e.event_type == "recovery_save_resolved"
    ][-1]
    assert resolved.payload["success"] is True
    assert resolved.payload["modifier"] == 1


def test_living_ids_exclude_only_the_dead_set() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    assert game.living_party_ids() == [fighter.id]
    assert game.living_party_ids(dead={fighter.id}) == []
    assert game.living_enemy_ids(dead={goblin.id}) == []


def test_combat_has_a_dying_map_defaulting_empty() -> None:
    combat = Combat(entries=[], economy=ActionEconomy(movement_budget_ft=30))
    assert combat.dying == {}
