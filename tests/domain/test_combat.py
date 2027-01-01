# tests/domain/test_combat.py
from collections.abc import Sequence

import pytest

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.death import confirm_death
from domain.combat.engine import CombatEngine
from domain.combat.policy import SimpleMeleeEnemyPolicy
from domain.combat.state import (
    ActiveEffect,
    ActiveHitPointBonus,
    Combat,
    CombatStatus,
    DeathSaveTracker,
    InitiativeEntry,
    ReadiedActionState,
    StagedCondition,
    roll_initiative,
)
from domain.common.errors import AgentDecisionFailedError, ValidationError
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions import (
    ActionEconomy,
    ActionType,
    AttackProposal,
    GenericActionProposal,
    MoveProposal,
)
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.dice import DiceRoller
from domain.rules.effects import EFFECT_KINDS, active_effects
from domain.space.board import Board, CoverLevel, Spawns
from domain.space.square import Square
from domain.world.game import Game


def _seed_with_rolls(rolls: list[int]) -> int:
    """Find a seed whose d20 sequence equals `rolls` (deterministic test helper)."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested rolls")


def _seed_where(predicate, count: int = 4) -> int:
    """Find a seed whose first `count` d20 rolls satisfy the predicate."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        rolls = [roller.roll_d20().natural for _ in range(count)]
        if predicate(rolls):
            return seed
    raise AssertionError("no seed satisfied the predicate")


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


def test_enemy_policy_targets_a_down_but_not_dead_opponent() -> None:
    # Final-review hang fix: with every party member at 0 hp (stabilized or
    # dying) the enemy must still propose an attack — otherwise the chain
    # passes turns forever and the fight never ends.
    game = _game(_fighter("A"), _goblin("G"))
    game.characters[game.party_ids[0]].apply_damage(999)
    policy = SimpleMeleeEnemyPolicy()

    proposal = policy.decide(game, game.enemy_ids[0])

    assert proposal.target_id == game.party_ids[0]


def test_enemy_policy_raises_without_living_opponents() -> None:
    game = _game(_fighter("A"), _goblin("G"))
    fighter = game.characters[game.party_ids[0]]
    fighter.apply_damage(999)
    fighter.mark_dead()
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
    combat.helped[actor] = other     # actor is the helped ally -> KEPT
    combat.readied[actor] = ReadiedActionState(trigger="when the goblin moves")
    target = CharacterId.generate()
    combat.illuminated[target] = actor     # actor is the caster -> cleared
    combat.illuminated[actor] = other      # actor is the target -> KEPT

    combat.clear_turn_effects(actor)

    assert combat.dodging == {other}
    assert combat.disengaging == set()
    assert combat.hidden == {other}
    # The help actor RECEIVED survives its own turn start: the benefit is
    # the actor's to claim on this turn (R6 spec §3); it expires when the
    # helper's next turn starts or when it is claimed.
    assert combat.helped == {actor: other}
    assert combat.readied == {}
    # The illumination the actor GRANTED expires at the actor's next turn;
    # a grant by someone else on the actor persists.
    assert combat.illuminated == {actor: other}


def test_illumination_expires_at_the_casters_next_turn() -> None:
    """Deviation closure C3c: guiding bolt's grant is turn-scoped like
    dodge/disengage — clear_turn_effects drops every grant the caster made,
    including after the caster's death (nothing survives a full round)."""
    caster = CharacterId.generate()
    other_caster = CharacterId.generate()
    target = CharacterId.generate()
    other_target = CharacterId.generate()
    combat = Combat(entries=[], economy=ActionEconomy(movement_budget_ft=30))
    combat.illuminated[target] = caster
    combat.illuminated[other_target] = other_caster

    combat.clear_turn_effects(caster)

    assert combat.illuminated == {other_target: other_caster}


def test_illumination_grants_advantage_and_is_consumed_by_the_next_attack() -> None:
    # Rolls: initiative d20s (fighter's 16 beats the goblin's 10), then the
    # attack d20s 7 and 15: NORMAL mode would use the 7 (12 vs AC 13, a
    # miss); ADVANTAGE takes max(7, 15) = 15 (20, a hit).
    seed = _seed_with_rolls([16, 10, 7, 15])
    game = _game(_fighter(), _goblin())
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]
    caster = CharacterId.generate()
    combat.illuminated[target_id] = caster

    engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )

    resolved = [e for e in collector.events if e.event_type == "attack_resolved"][-1]
    assert resolved.payload["hit"] is True
    # The first attack roll consumes the marker regardless of the outcome.
    assert combat.illuminated == {}


def test_illumination_consumed_second_attack_rolls_normally() -> None:
    # Rolls: initiative (fighter 16, ally-fighter 7, goblin 3), the first
    # attack's advantage pair (3, 7 -> max 7: 12 vs AC 13, a miss that still
    # consumes the marker), then the second attacker's d20 of 7: a plain 12
    # misses AC 13 — the marker did not grant a second advantage.
    seed = _seed_with_rolls([16, 7, 3, 3, 7])
    first = _fighter("First")
    second = _fighter("Second")
    goblin = _goblin()
    game = _game(first, second, goblin)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    assert combat.active_actor() == first.id
    combat.illuminated[goblin.id] = CharacterId.generate()

    engine.resolve(
        game, combat, AttackProposal(actor_id=first.id, target_id=goblin.id), collector
    )
    assert combat.illuminated == {}
    engine.advance_turn(game, combat, collector)
    assert combat.active_actor() == second.id

    engine.resolve(
        game, combat, AttackProposal(actor_id=second.id, target_id=goblin.id), collector
    )

    resolved = [e for e in collector.events if e.event_type == "attack_resolved"][-1]
    assert resolved.payload["hit"] is False
    assert combat.illuminated == {}


def test_casters_own_attack_gets_no_illumination_advantage() -> None:
    # Rolls: initiative d20s (fighter's 16 first), then the caster's own
    # attack d20 of 7: 12 vs AC 13 misses — the caster is the excluded
    # attacker, and their marker is not consumed by their own attack.
    seed = _seed_with_rolls([16, 10, 7])
    game = _game(_fighter(), _goblin())
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]
    combat.illuminated[target_id] = actor_id

    engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=target_id), collector
    )

    resolved = [e for e in collector.events if e.event_type == "attack_resolved"][-1]
    assert resolved.payload["hit"] is False
    assert combat.illuminated == {target_id: actor_id}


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


def test_a_corpse_rolls_no_recovery_save_on_its_turn_end() -> None:
    # Final review: a character who died mid-round was popped from
    # `combat.dying`; their own turn end must not emit recovery saves.
    engine, game, combat, collector, actor_id = _poisoned_actor_setup(9)
    actor = game.characters[actor_id]
    actor.apply_damage(actor.hit_points.current)  # hp 0: the corpse state
    actor.mark_dead()

    engine.advance_turn(game, combat, collector)

    types = [e.event_type for e in collector.events]
    assert "recovery_save_requested" not in types
    assert "recovery_save_resolved" not in types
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


# --- Death saving throws and the dying turn (R5 task 5) ---------------------


def _dying_setup(
    rolls: list[int],
) -> tuple[CombatEngine, Game, Combat, EventCollector, CharacterId, CharacterId]:
    """A fight whose goblin is already dying: 0 hp, unconscious, fresh tracker.

    Rolls: the two initiative d20s, then one d20 per death save (the goblin's
    turn ends after two advance_turn calls: fighter's turn, then its own).
    """
    seed = _seed_with_rolls(rolls)
    game = _game(_fighter(), _goblin())
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    enemy_id = game.enemy_ids[0]
    enemy = game.characters[enemy_id]
    enemy.apply_damage(enemy.hit_points.current)
    enemy.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))
    combat.dying[enemy_id] = DeathSaveTracker()
    # Put the dying goblin in the active seat so the next advance_turn ends
    # its turn and rolls its death save.
    combat.turn_index = [
        i for i, entry in enumerate(combat.entries) if entry.character_id == enemy_id
    ][0]
    return engine, game, combat, collector, game.party_ids[0], enemy_id


def test_death_save_success_counts_and_keeps_the_character_dying() -> None:
    engine, game, combat, collector, _party, enemy_id = _dying_setup([16, 10, 14])

    engine.advance_turn(game, combat, collector)

    tracker = combat.dying[enemy_id]
    assert tracker.successes == 1
    assert tracker.failures == 0
    enemy = game.characters[enemy_id]
    assert enemy.hit_points.current == 0
    assert enemy.has_condition(ConditionType.UNCONSCIOUS)
    assert not enemy.is_dead()
    resolved = [e for e in collector.events if e.event_type == "death_save_resolved"]
    assert len(resolved) == 1
    assert resolved[0].payload == {
        "character_id": str(enemy_id),
        "roll": 14,
        "success": True,
    }


def test_three_death_save_successes_stabilize_and_leave_dying() -> None:
    engine, game, combat, collector, _party, enemy_id = _dying_setup(
        [16, 10, 14, 12, 13]
    )
    combat.dying[enemy_id].successes = 2  # two successes already banked

    engine.advance_turn(game, combat, collector)

    enemy = game.characters[enemy_id]
    assert enemy_id not in combat.dying  # the tracker leaves on stabilization
    assert enemy.hit_points.current == 0
    assert enemy.has_condition(ConditionType.UNCONSCIOUS)  # still unconscious
    assert not enemy.is_dead()
    types = [e.event_type for e in collector.events]
    assert "stabilized" in types
    resolved = [e for e in collector.events if e.event_type == "death_save_resolved"]
    assert resolved[0].payload["success"] is True


def test_nat_20_heals_a_hit_point_and_stands_the_dying_character() -> None:
    engine, game, combat, collector, _party, enemy_id = _dying_setup([16, 10, 20])
    enemy = game.characters[enemy_id]

    engine.advance_turn(game, combat, collector)

    assert enemy.hit_points.current == 1  # healed back up
    assert enemy_id not in combat.dying  # the stale tracker is gone (concern b)
    assert not enemy.has_condition(ConditionType.UNCONSCIOUS)
    assert not enemy.is_dead()
    resolved = [e for e in collector.events if e.event_type == "death_save_resolved"]
    assert resolved[0].payload == {
        "character_id": str(enemy_id),
        "roll": 20,
        "success": None,
    }
    removals = [
        e for e in collector.events
        if e.event_type == "condition_removed"
        and e.payload["reason"] == "removed"
        and e.payload["condition_type"] == "unconscious"
    ]
    assert len(removals) == 1


def test_nat_1_counts_as_two_failures() -> None:
    engine, game, combat, collector, _party, enemy_id = _dying_setup([16, 10, 1])

    engine.advance_turn(game, combat, collector)

    assert combat.dying[enemy_id].failures == 2
    resolved = [e for e in collector.events if e.event_type == "death_save_resolved"]
    assert resolved[0].payload == {
        "character_id": str(enemy_id),
        "roll": 1,
        "success": False,
    }
    assert not game.characters[enemy_id].is_dead()
    assert "character_defeated" not in [e.event_type for e in collector.events]


def test_death_saves_are_unmodified_d20s() -> None:
    # A dying goblin with a poisoned condition's save spec still rolls a bare
    # d20: the resolved event carries modifier-free evidence (roll == the
    # natural, and the goblin's DEX +2 never appears in a total).
    engine, game, combat, collector, _party, enemy_id = _dying_setup([16, 10, 14])
    game.characters[enemy_id].add_condition(
        ActiveCondition(
            ConditionType.POISONED,
            save_ability=AbilityType.DEXTERITY,
            save_dc=2,
        )
    )

    engine.advance_turn(game, combat, collector)

    resolved = [e for e in collector.events if e.event_type == "death_save_resolved"]
    assert resolved[0].payload["roll"] == 14
    assert "recovery_save_resolved" not in [
        e.event_type for e in collector.events
    ]


def test_bless_d4_rides_a_blessed_dying_character_death_save() -> None:
    # Deviation C5 (closed): bless's d4 rides death saving throws. A natural
    # 9 fails bare but 9 + any d4 (10..13) succeeds, so the outcome flips.
    engine, game, combat, collector, party_id, enemy_id = _dying_setup([16, 10, 9])
    game.characters[party_id].start_concentration("bless", targets=(enemy_id,))

    engine.advance_turn(game, combat, collector)

    resolved = [e for e in collector.events if e.event_type == "death_save_resolved"]
    assert 10 <= resolved[0].payload["roll"] <= 13
    assert resolved[0].payload["success"] is True


def test_bless_death_save_specials_stay_keyed_on_the_natural() -> None:
    # A natural 1 still counts as two failures even though the d4 lifts the
    # recorded total above 1; the total (not the natural) is what's recorded.
    engine, game, combat, collector, party_id, enemy_id = _dying_setup([16, 10, 1])
    game.characters[party_id].start_concentration("bless", targets=(enemy_id,))

    engine.advance_turn(game, combat, collector)

    resolved = [e for e in collector.events if e.event_type == "death_save_resolved"]
    assert 2 <= resolved[0].payload["roll"] <= 5
    assert resolved[0].payload["success"] is False
    assert combat.dying[enemy_id].failures == 2
    assert not game.characters[enemy_id].is_dead()


def test_third_death_save_failure_kills_the_character() -> None:
    engine, game, combat, collector, _party, enemy_id = _dying_setup([16, 10, 3])
    combat.dying[enemy_id].failures = 2  # two failures already banked
    enemy = game.characters[enemy_id]

    engine.advance_turn(game, combat, collector)

    assert enemy.is_dead()
    assert enemy_id not in combat.dying  # dead characters leave the map (concern c)
    assert not enemy.has_condition(ConditionType.UNCONSCIOUS)
    types = [e.event_type for e in collector.events]
    resolved = [e for e in collector.events if e.event_type == "death_save_resolved"]
    assert resolved[0].payload["success"] is False
    removals = [
        e for e in collector.events
        if e.event_type == "condition_removed"
        and e.payload["reason"] == "defeated"
    ]
    assert len(removals) == 1
    assert "character_defeated" in types


def test_death_save_failure_accumulates_across_rounds() -> None:
    # Review Focus 1: the tracker survives the round wrap. Two goblin turns,
    # one failure each, still dying after round 2.
    engine, game, combat, collector, _party, enemy_id = _dying_setup(
        [16, 10, 5, 5]
    )

    engine.advance_turn(game, combat, collector)  # goblin: failure 1
    engine.advance_turn(game, combat, collector)  # fighter's turn
    engine.advance_turn(game, combat, collector)  # goblin: failure 2

    assert combat.dying[enemy_id].failures == 2
    assert not game.characters[enemy_id].is_dead()
    assert combat.round_number == 3  # one fighter turn between the two saves
    assert combat.status is CombatStatus.ACTIVE


def test_combat_ends_when_a_side_is_dead() -> None:
    # Review Focus 5: the last standing member of a side dying ends the fight.
    engine, game, combat, collector, _party, enemy_id = _dying_setup([16, 10, 3])
    combat.dying[enemy_id].failures = 2

    engine.advance_turn(game, combat, collector)

    assert combat.status is CombatStatus.ENDED
    ended = [e for e in collector.events if e.event_type == "combat_ended"]
    assert len(ended) == 1
    assert ended[0].payload["winner_side"] == "party"


def test_combat_continues_while_a_side_has_a_stable_member() -> None:
    # Carried concern (a): a stabilized member (0 hp, unconscious, no tracker)
    # must NOT read as side-wiped.
    engine, game, combat, collector, _party, enemy_id = _dying_setup([16, 10, 12])
    combat.dying[enemy_id].successes = 2

    engine.advance_turn(game, combat, collector)  # the goblin stabilizes

    assert enemy_id not in combat.dying
    assert combat.status is CombatStatus.ACTIVE
    assert "combat_ended" not in [e.event_type for e in collector.events]


def test_advance_turn_skips_dead_characters() -> None:
    # A dead roster member is never seated: with the dead goblin's turn
    # ending, the next advance must seat the second goblin, not the corpse.
    game = _game(_fighter(), _goblin(), _goblin("Second"))
    engine, combat, collector = _start(DiceRoller(seed=1), game)
    goblin_id = game.enemy_ids[0]
    game.characters[goblin_id].mark_dead()
    combat.turn_index = [
        i for i, e in enumerate(combat.entries) if e.character_id == goblin_id
    ][0]

    engine.advance_turn(game, combat, collector)

    survivors = [game.party_ids[0], game.enemy_ids[1]]
    assert combat.active_actor() in survivors
    started = [
        e.payload["actor_id"]
        for e in collector.events
        if e.event_type == "turn_started"
    ]
    assert started[-1] == str(combat.active_actor())


def test_a_healed_up_character_who_drops_again_gets_a_fresh_tracker() -> None:
    # Carried concern (b): after the nat-20 stand-up, a later hit that drops
    # the character again must record a NEW DroppedUnconscious with a fresh
    # tracker, not an automatic failure against the stale one. Rolls: the two
    # initiative d20s, the nat-20 death save, then a 15 (total 20, a hit on
    # AC 13); the d20s are contiguous because no other dice roll in between.
    engine, game, combat, collector, party_id, enemy_id = _dying_setup(
        [16, 10, 20, 15]
    )
    enemy = game.characters[enemy_id]

    engine.advance_turn(game, combat, collector)  # nat 20: stands at 1 hp
    assert enemy_id not in combat.dying
    assert enemy.hit_points.current == 1
    # A larger maximum so the follow-up hit drops without being massive.
    from domain.character.vitals import HitPoints

    enemy.hit_points = HitPoints(current=1, maximum=12)

    engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=party_id, target_id=enemy_id),
        collector,
    )

    types = [e.event_type for e in collector.events]
    assert "dropped_unconscious" in types
    assert enemy_id in combat.dying  # a fresh tracker exists again
    assert combat.dying[enemy_id].failures == 0
    assert "death_save_failed" not in types


def test_attacking_a_dead_target_is_rejected() -> None:
    # Carried concern (c): a corpse is out of the fight — the death path
    # removes the dead character from combat.dying, so the 0-hp target check
    # rejects the attack instead of re-recording death-save failures.
    # Rolls: three initiative d20s, then the dying goblin's death save.
    seed = _seed_with_rolls([16, 10, 10, 3])
    game = _game(_fighter(), _goblin(), _goblin("Second"))
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    dying_id = game.enemy_ids[0]
    dying = game.characters[dying_id]
    dying.apply_damage(dying.hit_points.current)
    dying.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))
    combat.dying[dying_id] = DeathSaveTracker()
    combat.dying[dying_id].failures = 2
    combat.turn_index = [
        i for i, e in enumerate(combat.entries) if e.character_id == dying_id
    ][0]

    engine.advance_turn(game, combat, collector)  # the goblin dies
    assert game.characters[dying_id].is_dead()
    assert combat.status is CombatStatus.ACTIVE  # the second goblin stands
    engine.advance_turn(game, combat, collector)  # seat the fighter again

    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=game.party_ids[0], target_id=dying_id),
        collector,
    )

    assert result.valid is False
    assert result.error_code == "invalid_target"
    assert "death_save_failed" not in [e.event_type for e in collector.events]


def test_attacking_a_stabilized_target_is_legal_and_reenters_dying() -> None:
    # A stabilized member (0 hp, unconscious, no tracker) is unconscious, not
    # gone: a hit on it is legal, records an automatic death-save failure and
    # re-enters it into dying with a fresh tracker.
    engine, game, combat, collector, party_id, enemy_id = _dying_setup(
        [16, 10, 10, 16, 14, 17, 7]
    )
    enemy = game.characters[enemy_id]

    engine.advance_turn(game, combat, collector)  # success 1 (14)
    engine.advance_turn(game, combat, collector)  # fighter's turn
    engine.advance_turn(game, combat, collector)  # success 2 (12)
    engine.advance_turn(game, combat, collector)  # fighter's turn
    engine.advance_turn(game, combat, collector)  # success 3 (13): stabilize
    assert enemy_id not in combat.dying
    assert enemy.hit_points.current == 0
    # A larger maximum so the follow-up hit is not massive damage.
    from domain.character.vitals import HitPoints

    enemy.hit_points = HitPoints(current=0, maximum=12)

    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=party_id, target_id=enemy_id),
        collector,
    )

    assert result.valid is True
    types = [e.event_type for e in collector.events]
    assert "death_save_failed" in types
    assert enemy_id in combat.dying  # dying again, fresh tracker
    assert combat.dying[enemy_id].failures == 1
    assert not enemy.is_dead()


# --- Healing (R5 task 7) ------------------------------------------------------


def _healing_setup() -> tuple[
    CombatEngine, Game, Combat, EventCollector, CharacterId, CharacterId
]:
    """A fight whose fighter is down: 0 hp, unconscious, dying tracker."""
    game = _game(_fighter(), _goblin())
    engine, combat, collector = _start(DiceRoller(seed=7), game)
    party_id = game.party_ids[0]
    fighter = game.characters[party_id]
    fighter.apply_damage(fighter.hit_points.current)
    fighter.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))
    combat.dying[party_id] = DeathSaveTracker()
    return engine, game, combat, collector, party_id, game.enemy_ids[0]


def test_healing_a_dying_character_stands_them_up() -> None:
    engine, game, combat, collector, party_id, _ = _healing_setup()

    result = engine.apply_healing(
        game, combat, collector, party_id, amount=5
    )

    assert result.valid is True
    fighter = game.characters[party_id]
    assert fighter.hit_points.current == 5
    assert not fighter.has_condition(ConditionType.UNCONSCIOUS)
    assert party_id not in combat.dying  # the stale tracker is gone
    types = [e.event_type for e in collector.events]
    assert "healing_applied" in types
    removed = [
        e
        for e in collector.events
        if e.event_type == "condition_removed"
        and e.payload["reason"] == "removed"
    ]
    assert len(removed) == 1
    applied = [e for e in collector.events if e.event_type == "healing_applied"][0]
    assert applied.payload["hp_before"] == 0
    assert applied.payload["hp_after"] == 5


def test_healing_a_stabilized_character_stands_them_up() -> None:
    # Stabilized: 0 hp, unconscious, no tracker left (R5 task 6).
    engine, game, combat, collector, party_id, _ = _healing_setup()
    fighter = game.characters[party_id]
    del combat.dying[party_id]

    result = engine.apply_healing(
        game, combat, collector, party_id, amount=5
    )

    assert result.valid is True
    assert fighter.hit_points.current == 5
    assert not fighter.has_condition(ConditionType.UNCONSCIOUS)
    assert party_id not in combat.dying


def test_healing_a_dead_character_is_rejected() -> None:
    engine, game, combat, collector, party_id, _ = _healing_setup()
    fighter = game.characters[party_id]
    fighter.mark_dead()

    result = engine.apply_healing(
        game, combat, collector, party_id, amount=5
    )

    assert result.valid is False
    assert result.error_code == "invalid_target"
    assert fighter.hit_points.current == 0  # no state change


def test_healing_a_full_hp_character_records_the_clamped_event() -> None:
    # Decision: the healing HAPPENED and was clamped by max hp, so
    # HealingApplied is recorded with hp_before == hp_after.
    engine, game, combat, collector, party_id, _ = _healing_setup()
    fighter = game.characters[party_id]
    fighter.apply_healing(12)  # back to full, still unconscious in this setup
    del combat.dying[party_id]
    before = len(collector.events)

    result = engine.apply_healing(
        game, combat, collector, party_id, amount=5
    )

    assert result.valid is True
    assert fighter.hit_points.current == fighter.hit_points.maximum
    applied = [e for e in collector.events if e.event_type == "healing_applied"]
    assert len(applied) == 1
    assert applied[0].payload["hp_before"] == applied[0].payload["hp_after"]
    assert len(collector.events) == before + 1  # no condition removal


def test_healing_requires_an_active_combat() -> None:
    engine, game, combat, collector, party_id, _ = _healing_setup()
    combat.status = CombatStatus.ENDED

    result = engine.apply_healing(
        game, combat, collector, party_id, amount=5
    )

    assert result.valid is False
    assert result.error_code == "combat_not_active"


def test_healing_rejects_non_positive_amounts() -> None:
    engine, game, combat, collector, party_id, _ = _healing_setup()

    for amount in (0, -3):
        result = engine.apply_healing(
            game, combat, collector, party_id, amount=amount
        )
        assert result.valid is False
        assert result.error_code == "invalid_action"


def test_healing_an_unknown_target_is_rejected() -> None:
    engine, game, combat, collector, _party, _ = _healing_setup()

    result = engine.apply_healing(
        game, combat, collector, CharacterId.generate(), amount=5
    )

    assert result.valid is False
    assert result.error_code == "invalid_target"


# --- R6 Task 5: the grapple auto-clear at turn start --------------------------


def _grapple_pair_setup(seed: int):
    """Fighter and goblin 5 ft apart; the fighter grapples the goblin.

    A second party member stands far away so a death on the party side does
    not end the fight before the goblin's next turn.
    """
    from domain.rules.actions import ActionType, GenericActionProposal

    fighter = _fighter()
    ally = _fighter("Brix")
    goblin = _goblin()
    game = _game(fighter, ally, goblin)
    board = Board(width=10, height=10)
    spawns = Spawns(
        party=(Square(x=0, y=0), Square(x=9, y=9)), enemies=(Square(x=0, y=1),)
    )
    engine, combat, collector = _start(
        DiceRoller(seed=seed),
        game,
        board=board,
        spawns=spawns,
        participants=(*game.party_ids, *game.enemy_ids),
    )
    if combat.active_actor() != fighter.id:
        combat.turn_index = [
            i
            for i, entry in enumerate(combat.entries)
            if entry.character_id == fighter.id
        ][0]
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()
    proposal = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.GRAPPLE, target_id=goblin.id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    return engine, game, combat, collector, fighter.id, goblin.id


def test_grapple_auto_clears_when_the_grappler_dies() -> None:
    # Three initiative d20s, then the contest: the fighter (+3) beats the
    # goblin's best (+2) when the fighter's natural is not lower.
    engine, game, combat, collector, fighter_id, goblin_id = _grapple_pair_setup(
        _seed_where(lambda r: r[3] >= r[4], count=5)
    )
    assert game.characters[goblin_id].has_condition(ConditionType.GRAPPLED)
    grappler = game.characters[fighter_id]
    grappler.apply_damage(grappler.hit_points.current)
    grappler.mark_dead()

    engine.advance_turn(game, combat, collector)
    while combat.active_actor() != goblin_id:
        engine.advance_turn(game, combat, collector)

    assert not game.characters[goblin_id].has_condition(ConditionType.GRAPPLED)
    removals = [
        e
        for e in collector.events
        if e.event_type == "condition_removed"
        and e.payload["condition_type"] == "grappled"
        and e.payload["reason"] == "removed"
    ]
    assert len(removals) == 1
    # The freed goblin moves normally again.
    assert combat.economy.movement_budget_ft == game.characters[goblin_id].speed_ft


def test_grapple_auto_clears_when_the_grappler_is_incapacitated() -> None:
    engine, game, combat, collector, fighter_id, goblin_id = _grapple_pair_setup(
        _seed_where(lambda r: r[3] >= r[4], count=5)
    )
    game.characters[fighter_id].add_condition(
        ActiveCondition(type=ConditionType.STUNNED)
    )

    engine.advance_turn(game, combat, collector)

    assert not game.characters[goblin_id].has_condition(ConditionType.GRAPPLED)


def test_grapple_survives_a_live_grappler_s_turn_start() -> None:
    engine, game, combat, collector, fighter_id, goblin_id = _grapple_pair_setup(
        _seed_where(lambda r: r[3] >= r[4], count=5)
    )

    engine.advance_turn(game, combat, collector)

    assert game.characters[goblin_id].has_condition(ConditionType.GRAPPLED)
    # Speed zero applies through R4 while the grapple holds.
    assert combat.economy.movement_budget_ft == 0


# -- R8 Task 3: defeat awards XP with deterministic auto-level ----------------


def _xp_combat(*members: Character) -> tuple[Game, Combat, EventCollector]:
    game = _game(*members)
    combat = Combat(
        entries=[], economy=ActionEconomy(movement_budget_ft=30)
    )
    collector = EventCollector(game_id=game.game_id)
    return game, combat, collector


def _payloads(collector: EventCollector, event_type: str) -> list[dict]:
    return [
        e.payload for e in collector.events if e.event_type == event_type
    ]


def test_defeat_splits_xp_evenly_with_remainder_to_earlier_roster_order() -> None:
    # Review Focus 1: 100 xp over 3 living party members is 34/33/33, and the
    # extra units go to the EARLIER members of the opposing side's roster.
    fighters = [_fighter("A"), _fighter("B"), _fighter("C")]
    goblin = _goblin()
    goblin.xp_value = 100
    game, combat, collector = _xp_combat(*fighters, goblin)

    confirm_death(game, combat, collector, goblin.id)

    assert [f.xp for f in fighters] == [34, 33, 33]
    awarded = _payloads(collector, "xp_awarded")
    assert [(p["character_id"], p["amount"], p["source_id"]) for p in awarded] == [
        (str(fighters[0].id), 34, str(goblin.id)),
        (str(fighters[1].id), 33, str(goblin.id)),
        (str(fighters[2].id), 33, str(goblin.id)),
    ]


def test_defeat_awards_the_opposing_side_not_the_dead_side() -> None:
    # A party death pays the ENEMIES, and a dead enemy recipient is skipped.
    fighter = _fighter()
    goblins = [_goblin("One"), _goblin("Two")]
    goblins[1].mark_dead()
    game, combat, collector = _xp_combat(fighter, *goblins)
    fighter.xp_value = 90

    confirm_death(game, combat, collector, fighter.id)

    assert goblins[0].xp == 90  # the dead goblin gets nothing
    assert goblins[1].xp == 0
    assert _payloads(collector, "xp_awarded") == [
        {
            "character_id": str(goblins[0].id),
            "amount": 90,
            "source_id": str(fighter.id),
        }
    ]


def test_defeat_awards_monsters_xp_but_never_auto_levels_them() -> None:
    # Monsters have no class: their xp accumulates but level and hp stay put.
    fighter = _fighter()
    fighter.xp_value = 500
    goblin = _goblin()
    game, combat, collector = _xp_combat(fighter, goblin)

    confirm_death(game, combat, collector, fighter.id)

    assert goblin.xp == 500
    assert goblin.level == 1
    assert goblin.hit_points.maximum == 7
    assert _payloads(collector, "level_gained") == []


def test_threshold_crossing_auto_levels_with_average_hit_die_plus_con() -> None:
    # 300 xp crosses the level-2 threshold: the fighter (d10, con 15 -> +2)
    # gains the 6 average + 2 con = 8 hp and one LevelGained event.
    fighter = _fighter()
    goblin = _goblin()
    goblin.xp_value = 300
    game, combat, collector = _xp_combat(fighter, goblin)

    confirm_death(game, combat, collector, goblin.id)

    assert fighter.xp == 300
    assert fighter.level == 2
    assert fighter.hit_points.maximum == 20  # 12 + 8
    assert fighter.hit_points.current == 20
    assert _payloads(collector, "level_gained") == [
        {
            "character_id": str(fighter.id),
            "level": 2,
            "hp_gained": 8,
        }
    ]


def test_one_award_crossing_two_levels_emits_two_level_gained_events() -> None:
    # 900 xp from level 1 crosses the 300 and 900 thresholds exactly, ending
    # at level 3: two level-ups, each granting the fighter's average + con
    # hp, and two hit dice into the pool.
    fighter = _fighter()
    goblin = _goblin()
    goblin.xp_value = 900
    game, combat, collector = _xp_combat(fighter, goblin)

    confirm_death(game, combat, collector, goblin.id)

    assert fighter.level == 3
    assert fighter.hit_points.maximum == 12 + 8 + 8
    levels = [p["level"] for p in _payloads(collector, "level_gained")]
    assert levels == [2, 3]
    assert fighter.hit_dice_total == 2  # one die gained per level-up


def test_zero_xp_value_awards_nothing_and_records_no_event() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game, combat, collector = _xp_combat(fighter, goblin)

    confirm_death(game, combat, collector, goblin.id)

    assert fighter.xp == 0
    assert _payloads(collector, "xp_awarded") == []
    assert _payloads(collector, "level_gained") == []


# --- Extra Attack and Sneak Attack (R8 task 4) -----------------------------


def _hero(character_class: CharacterClass, level: int) -> Character:
    """A fighter-shaped PC of an arbitrary class and level (R8 task 4)."""
    return Character(
        id=CharacterId.generate(),
        name="Hero",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=character_class,
        level=level,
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


def _attack_setup(hero: Character, seed: int, goblin_hp: int = 100):
    """The hero acts first against a tough goblin; setup events are drained."""
    goblin = _goblin(hp=goblin_hp)
    game = _game(hero, goblin)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    if combat.active_actor() != hero.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=hero.speed_ft)
    collector.drain()
    return game, engine, combat, collector, goblin.id


def test_level5_fighter_makes_two_attacks() -> None:
    # Seed 5: initiative d20s 20/9 put the fighter first, then the attack
    # rolls 12 and 15 both hit AC 13 with the level-5 fighter's +6 (str +3,
    # prof +3). Both hit, so a third attack would also appear — exactly two
    # pins Review Focus 2.
    seed = 5
    hero = _hero(CharacterClass.FIGHTER, level=5)
    game, engine, combat, collector, enemy_id = _attack_setup(hero, seed)

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=hero.id, target_id=enemy_id), collector
    )

    assert result.valid is True
    resolved = _payloads(collector, "attack_resolved")
    assert len(resolved) == 2
    assert all(p["hit"] for p in resolved)
    assert len(_payloads(collector, "damage_applied")) == 2
    assert combat.economy.action_taken is True  # one Attack, two attacks


def test_level4_fighter_makes_one_attack() -> None:
    # Extra Attack starts at level 5: a level-4 fighter's 15 still hits.
    seed = _seed_with_rolls([16, 10, 15])
    hero = _hero(CharacterClass.FIGHTER, level=4)
    game, engine, combat, collector, enemy_id = _attack_setup(hero, seed)

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=hero.id, target_id=enemy_id), collector
    )

    assert result.valid is True
    resolved = _payloads(collector, "attack_resolved")
    assert len(resolved) == 1
    assert resolved[0]["hit"] is True


def test_level17_fighter_makes_three_attacks_no_chaining() -> None:
    # Second Extra Attack (SRD 5.2 fighter table, 17th level): a level-17
    # fighter's Attack action resolves THREE attack rolls — and no more. The
    # loop calls the single-attack resolver directly, so a third attack can
    # never trigger a fourth. Seed: initiative 16/10, then attack rolls 15,
    # 15, 15 — all hit AC 13 with +10 (str +3, prof +6). A fourth attack
    # would also hit, so exactly three pins the no-chaining property.
    seed = _seed_with_rolls([16, 10, 15, 15, 15])
    hero = _hero(CharacterClass.FIGHTER, level=17)
    game, engine, combat, collector, enemy_id = _attack_setup(hero, seed)

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=hero.id, target_id=enemy_id), collector
    )

    assert result.valid is True
    resolved = _payloads(collector, "attack_resolved")
    assert len(resolved) == 3
    assert all(p["hit"] for p in resolved)
    assert len(_payloads(collector, "damage_applied")) == 3
    assert combat.economy.action_taken is True  # one Attack, three attacks


def test_rogue_advantage_hit_adds_sneak_attack_dice() -> None:
    # The same seed twice: a fighter's advantage hit and a rogue's advantage
    # hit consume identical d20s and weapon dice, so the rogue's extra damage
    # is exactly the sneak dice (level 1 -> one d6).
    seed = _seed_where(lambda r: 8 <= max(r[2], r[3]) <= 19, count=4)
    fighter = _hero(CharacterClass.FIGHTER, level=1)
    rogue = _hero(CharacterClass.ROGUE, level=1)
    game_f, engine_f, combat_f, collector_f, enemy_f = _attack_setup(fighter, seed)
    game_r, engine_r, combat_r, collector_r, enemy_r = _attack_setup(rogue, seed)

    for engine, combat, collector, _enemy in (
        (engine_f, combat_f, collector_f, enemy_f),
        (engine_r, combat_r, collector_r, enemy_r),
    ):
        assert engine.apply_condition(
            game_f if engine is engine_f else game_r,
            combat,
            collector,
            rogue.id if engine is engine_r else fighter.id,
            ActiveCondition(ConditionType.INVISIBLE),
        ).valid
        collector.drain()

    engine_f.resolve(
        game_f,
        combat_f,
        AttackProposal(actor_id=fighter.id, target_id=enemy_f),
        collector_f,
    )
    engine_r.resolve(
        game_r,
        combat_r,
        AttackProposal(actor_id=rogue.id, target_id=enemy_r),
        collector_r,
    )

    assert _payloads(collector_f, "sneak_attack_applied") == []
    sneak = _payloads(collector_r, "sneak_attack_applied")
    assert len(sneak) == 1
    assert sneak[0]["dice"] == 1
    damage_f = _payloads(collector_f, "damage_applied")[0]["amount"]
    damage_r = _payloads(collector_r, "damage_applied")[0]["amount"]
    assert sneak[0]["amount"] == damage_r - damage_f
    assert 1 <= sneak[0]["amount"] <= 6
    # SneakAttackApplied is recorded before DamageApplied, whose amount
    # includes the sneak damage.
    types = [e.event_type for e in collector_r.events]
    assert types.index("sneak_attack_applied") < types.index("damage_applied")


def test_rogue_normal_mode_hit_has_no_sneak_attack() -> None:
    seed = _seed_with_rolls([16, 10, 15])
    rogue = _hero(CharacterClass.ROGUE, level=1)
    game, engine, combat, collector, enemy_id = _attack_setup(rogue, seed)

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=rogue.id, target_id=enemy_id), collector
    )

    assert result.valid is True
    assert _payloads(collector, "attack_resolved")[0]["hit"] is True
    assert _payloads(collector, "sneak_attack_applied") == []
    assert len(_payloads(collector, "damage_applied")) == 1


def test_fighter_advantage_hit_has_no_sneak_attack() -> None:
    seed = _seed_where(lambda r: 8 <= max(r[2], r[3]) <= 19, count=4)
    fighter = _hero(CharacterClass.FIGHTER, level=1)
    game, engine, combat, collector, enemy_id = _attack_setup(fighter, seed)
    assert engine.apply_condition(
        game, combat, collector, fighter.id,
        ActiveCondition(ConditionType.INVISIBLE),
    ).valid
    collector.drain()

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=enemy_id), collector
    )

    assert result.valid is True
    resolved = _payloads(collector, "attack_resolved")
    assert len(resolved) == 1 and resolved[0]["hit"] is True
    assert _payloads(collector, "sneak_attack_applied") == []


def test_sneak_attack_dice_are_ceil_level_over_two() -> None:
    # Levels 1/2/3 -> 1/1/2 d6. One seed: every level's +5 hits on a natural
    # 8+, and the advantage pair's higher die stays below a crit.
    seed = _seed_where(lambda r: 8 <= max(r[2], r[3]) <= 19, count=4)
    dice_counts = []
    for level in (1, 2, 3):
        rogue = _hero(CharacterClass.ROGUE, level=level)
        game, engine, combat, collector, enemy_id = _attack_setup(rogue, seed)
        assert engine.apply_condition(
            game, combat, collector, rogue.id,
            ActiveCondition(ConditionType.INVISIBLE),
        ).valid
        collector.drain()
        engine.resolve(
            game, combat, AttackProposal(actor_id=rogue.id, target_id=enemy_id), collector
        )
        sneak = _payloads(collector, "sneak_attack_applied")
        assert len(sneak) == 1
        dice_counts.append(sneak[0]["dice"])
    assert dice_counts == [1, 1, 2]


# --- spell-vocabulary-growth Task 2: duration-tracked numeric buffs ---------------


def _buff_setup_fighter_first() -> tuple[Game, CombatEngine, Combat, EventCollector, Character]:
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    engine, combat, collector = _start(DiceRoller(seed=7), game)
    index = next(
        i for i, entry in enumerate(combat.entries) if entry.character_id == fighter.id
    )
    combat.turn_index = index
    combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    return game, engine, combat, collector, fighter


def test_speed_buff_raises_the_round_start_movement_budget() -> None:
    game, engine, combat, collector, fighter = _buff_setup_fighter_first()
    combat.effects[fighter.id] = [
        ActiveEffect(
            spell_id="longstrider",
            caster_id=fighter.id,
            target_id=fighter.id,
            kind="speed",
            modifiers=EFFECT_KINDS["speed"],
            value=10,
            rounds_remaining=None,
        )
    ]

    engine.advance_turn(game, combat, collector)  # goblin's turn starts
    engine.advance_turn(game, combat, collector)  # fighter's turn starts

    assert combat.active_actor() == fighter.id
    assert combat.economy.movement_budget_ft == fighter.speed_ft + 10


def test_haste_double_speed_raises_the_round_start_movement_budget() -> None:
    game, engine, combat, collector, fighter = _buff_setup_fighter_first()
    combat.effects[fighter.id] = [
        ActiveEffect(
            spell_id="haste",
            caster_id=fighter.id,
            target_id=fighter.id,
            kind="haste",
            modifiers=EFFECT_KINDS["haste"],
            value=0,
            rounds_remaining=None,
        )
    ]

    engine.advance_turn(game, combat, collector)
    engine.advance_turn(game, combat, collector)

    assert combat.active_actor() == fighter.id
    assert combat.economy.movement_budget_ft == fighter.speed_ft * 2


def test_speed_buff_does_not_override_speed_zero() -> None:
    game, engine, combat, collector, fighter = _buff_setup_fighter_first()
    fighter.add_condition(ActiveCondition(type=ConditionType.RESTRAINED))
    combat.effects[fighter.id] = [
        ActiveEffect(
            spell_id="haste",
            caster_id=fighter.id,
            target_id=fighter.id,
            kind="haste",
            modifiers=EFFECT_KINDS["haste"],
            value=0,
            rounds_remaining=None,
        )
    ]

    engine.advance_turn(game, combat, collector)
    engine.advance_turn(game, combat, collector)

    assert combat.economy.movement_budget_ft == 0


def test_fly_effect_sets_the_turn_budget_and_dash_adds_fly_speed() -> None:
    game, engine, combat, collector, fighter = _buff_setup_fighter_first()
    combat.effects[fighter.id] = [
        ActiveEffect(
            spell_id="fly",
            caster_id=fighter.id,
            target_id=fighter.id,
            kind="fly",
            modifiers=EFFECT_KINDS["fly"],
            value=60,
            rounds_remaining=None,
        )
    ]

    engine.advance_turn(game, combat, collector)
    engine.advance_turn(game, combat, collector)

    assert combat.active_actor() == fighter.id
    assert combat.economy.movement_budget_ft == 60

    dash = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.DASH
    )
    assert engine.resolve(game, combat, dash, collector).valid
    assert combat.economy.movement_budget_ft == 120


def test_levitate_effect_zeroes_the_turn_budget() -> None:
    game, engine, combat, collector, fighter = _buff_setup_fighter_first()
    combat.effects[fighter.id] = [
        ActiveEffect(
            spell_id="levitate",
            caster_id=fighter.id,
            target_id=fighter.id,
            kind="levitate",
            modifiers=EFFECT_KINDS["levitate"],
            value=0,
            rounds_remaining=None,
        )
    ]

    engine.advance_turn(game, combat, collector)
    engine.advance_turn(game, combat, collector)

    assert combat.active_actor() == fighter.id
    assert combat.economy.movement_budget_ft == 0


def test_duration_buff_ticks_down_at_end_of_turn_and_expires() -> None:
    game, engine, combat, collector, fighter = _buff_setup_fighter_first()
    combat.effects[fighter.id] = [
        ActiveEffect(
            spell_id="longstrider",
            caster_id=fighter.id,
            target_id=fighter.id,
            kind="speed",
            modifiers=EFFECT_KINDS["speed"],
            value=10,
            rounds_remaining=2,
        )
    ]

    engine.advance_turn(game, combat, collector)  # ends the fighter's turn
    assert active_effects(combat, fighter.id)[0].rounds_remaining == 1

    engine.advance_turn(game, combat, collector)  # goblin's turn
    engine.advance_turn(game, combat, collector)  # fighter's turn starts
    engine.advance_turn(game, combat, collector)  # and ends -> expiry

    assert active_effects(combat, fighter.id) == []


# --- damage-type recording (petrified-condition Task 1) -------------------------


def test_damage_applied_records_damage_type() -> None:
    hero = _fighter()
    hero.equipped_weapon = Weapon(
        weapon_id="longsword",
        name="Longsword",
        damage_die_count=1,
        damage_die_size=8,
        damage_type="slashing",
    )
    seed = _seed_with_rolls([16, 10, 15])
    game, engine, combat, collector, enemy_id = _attack_setup(hero, seed)

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=hero.id, target_id=enemy_id), collector
    )

    assert result.valid is True
    assert (
        _payloads(collector, "damage_applied")[-1]["damage_type"] == "slashing"
    )


# --- staged-save conditions (petrified-condition Task 2) ---------------------


def _staged_tracker(caster_id: CharacterId, **overrides) -> StagedCondition:
    fields = {
        "spell_id": "flesh_to_stone",
        "caster_id": caster_id,
        "condition": ConditionType.PETRIFIED,
        "initial_condition": ConditionType.RESTRAINED,
        "save_ability": AbilityType.CONSTITUTION,
        "save_dc": 11,
        "failures_to_commit": 3,
        "successes_to_end": 3,
    }
    fields.update(overrides)
    return StagedCondition(**fields)


def test_staged_condition_end_of_turn_hook_rolls_a_fresh_save() -> None:
    seed = _seed_with_rolls([16, 10, 5])
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    assert combat.active_actor() == fighter.id
    applied = engine.apply_condition(
        game,
        combat,
        collector,
        goblin.id,
        ActiveCondition(ConditionType.RESTRAINED, source_id=fighter.id),
    )
    assert applied.valid
    tracker = _staged_tracker(fighter.id)
    combat.staged_conditions[goblin.id] = tracker

    engine.advance_turn(game, combat, collector)  # fighter's turn ends
    engine.advance_turn(game, combat, collector)  # goblin's turn ends: roll 5

    assert tracker.failures == 1 and tracker.successes == 0
    assert goblin.has_condition(ConditionType.RESTRAINED)
    assert not goblin.has_condition(ConditionType.PETRIFIED)
    request = _payloads(collector, "recovery_save_requested")[-1]
    assert request == {
        "character_id": str(goblin.id),
        "condition_type": "petrified",
        "ability": "constitution",
        "dc": 11,
    }
    resolved = _payloads(collector, "recovery_save_resolved")[-1]
    assert resolved["condition_type"] == "petrified"
    assert resolved["roll"] == 5 and resolved["modifier"] == 0
    assert resolved["total"] == 5 and resolved["success"] is False


def test_staged_condition_success_at_threshold_frees_the_target() -> None:
    seed = _seed_with_rolls([16, 10, 11])
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    assert combat.active_actor() == fighter.id
    engine.apply_condition(
        game,
        combat,
        collector,
        goblin.id,
        ActiveCondition(ConditionType.RESTRAINED, source_id=fighter.id),
    )
    combat.staged_conditions[goblin.id] = _staged_tracker(
        fighter.id, successes=2
    )

    engine.advance_turn(game, combat, collector)  # fighter's turn ends
    engine.advance_turn(game, combat, collector)  # goblin's turn ends: roll 11

    assert goblin.id not in combat.staged_conditions
    assert not goblin.has_condition(ConditionType.RESTRAINED)
    assert not goblin.has_condition(ConditionType.PETRIFIED)
    removed = _payloads(collector, "condition_removed")[-1]
    assert removed == {
        "character_id": str(goblin.id),
        "condition_type": "restrained",
        "reason": "recovered",
    }


def test_concentration_break_frees_restrained_not_petrified() -> None:
    # Uncommitted staged target: breaking the caster's concentration (the
    # incapacitated path) frees the restrained creature and drops the tracker.
    seed = _seed_with_rolls([16, 10])
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    fighter.start_concentration("flesh_to_stone")
    engine.apply_condition(
        game,
        combat,
        collector,
        goblin.id,
        ActiveCondition(ConditionType.RESTRAINED, source_id=fighter.id),
    )
    combat.staged_conditions[goblin.id] = _staged_tracker(fighter.id)

    engine.apply_condition(
        game,
        combat,
        collector,
        fighter.id,
        ActiveCondition(ConditionType.STUNNED),
    )

    assert fighter.concentrating_on is None
    assert goblin.id not in combat.staged_conditions
    assert not goblin.has_condition(ConditionType.RESTRAINED)
    assert not goblin.has_condition(ConditionType.PETRIFIED)
    removed = [
        p
        for p in _payloads(collector, "condition_removed")
        if p["condition_type"] == "restrained"
    ]
    assert removed[-1]["reason"] == "removed"

    # Committed petrified target: the third failed save commits petrified and
    # drops the tracker; a later concentration break leaves petrified in place.
    seed = _seed_with_rolls([16, 10, 5])
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    fighter.start_concentration("flesh_to_stone")
    engine.apply_condition(
        game,
        combat,
        collector,
        goblin.id,
        ActiveCondition(ConditionType.RESTRAINED, source_id=fighter.id),
    )
    combat.staged_conditions[goblin.id] = _staged_tracker(
        fighter.id, failures=2
    )
    engine.advance_turn(game, combat, collector)  # fighter's turn ends
    engine.advance_turn(game, combat, collector)  # goblin fails: commits
    assert goblin.has_condition(ConditionType.PETRIFIED)
    assert not goblin.has_condition(ConditionType.RESTRAINED)
    assert goblin.id not in combat.staged_conditions

    engine.apply_condition(
        game,
        combat,
        collector,
        fighter.id,
        ActiveCondition(ConditionType.STUNNED),
    )

    assert fighter.concentrating_on is None
    assert goblin.has_condition(ConditionType.PETRIFIED)
    assert not goblin.has_condition(ConditionType.RESTRAINED)


# -- effect-modifier layer Task 3: effect repeat saves --------------------------


def test_effect_repeat_save_ends_effect_on_success_and_keeps_on_failure() -> None:
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([16, 10, 2, 18])  # init, repeat fail (2+2), repeat save (18+2)
    game = _game(fighter, goblin)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    assert combat.active_actor() == fighter.id
    combat.effects[fighter.id] = [
        ActiveEffect(
            spell_id="ray_of_enfeeblement",
            caster_id=goblin.id,
            target_id=fighter.id,
            kind="ray_of_enfeeblement",
            modifiers=EFFECT_KINDS["ray_of_enfeeblement"],
            save_ability=AbilityType.CONSTITUTION,
            save_dc=13,
            concentration=True,
        )
    ]

    engine._roll_recovery_saves(game, combat, collector, fighter.id)
    requested = _payloads(collector, "recovery_save_requested")
    assert requested[-1]["condition_type"] == "ray_of_enfeeblement"
    assert requested[-1]["ability"] == "constitution"
    assert requested[-1]["dc"] == 13
    recoveries = _payloads(collector, "recovery_save_resolved")
    assert recoveries[-1]["condition_type"] == "ray_of_enfeeblement"
    assert recoveries[-1]["dc"] == 13
    assert recoveries[-1]["success"] is False
    assert active_effects(combat, fighter.id)[0].kind == "ray_of_enfeeblement"

    engine._roll_recovery_saves(game, combat, collector, fighter.id)
    recoveries = _payloads(collector, "recovery_save_resolved")
    assert recoveries[-1]["success"] is True
    assert active_effects(combat, fighter.id) == []


def test_death_ward_effect_intercepts_a_drop_to_zero_once() -> None:
    from domain.combat.damage import apply_damage_and_drop
    from domain.rules.effects import add_effect

    fighter = _fighter()
    goblin = _goblin()
    fighter.apply_damage(7)  # 5/12 hp
    game = _game(fighter, goblin)
    engine, combat, collector = _start(DiceRoller(seed=7), game)
    add_effect(
        combat,
        ActiveEffect(
            spell_id="death_ward",
            caster_id=fighter.id,
            target_id=fighter.id,
            kind="death_ward",
            modifiers=EFFECT_KINDS["death_ward"],
            rounds_remaining=4800,
        ),
    )
    collector.drain()

    apply_damage_and_drop(
        game, combat, collector, fighter, 12, DiceRoller(seed=1), damage_type="necrotic"
    )

    assert fighter.hit_points.current == 1
    assert active_effects(combat, fighter.id) == []
    assert fighter.id not in combat.dying
    assert not fighter.has_condition(ConditionType.UNCONSCIOUS)
    payloads = [e.payload for e in collector.events]
    assert any(
        p["kind"] == "death_ward_triggered"
        for p in payloads
        if "kind" in p
    )
    damage = [p for p in payloads if "hp_after" in p][-1]
    assert damage["amount"] == 4
    assert damage["hp_after"] == 1

    # The ward is spent: a second drop runs the ordinary drop path.
    apply_damage_and_drop(
        game, combat, collector, fighter, 5, DiceRoller(seed=1), damage_type="necrotic"
    )
    assert fighter.hit_points.current == 0
    assert fighter.has_condition(ConditionType.UNCONSCIOUS)
    assert fighter.id in combat.dying


def test_jump_use_flag_resets_at_the_actors_next_turn() -> None:
    game, engine, combat, collector, fighter = _buff_setup_fighter_first()
    combat.jump_used.add(fighter.id)
    engine.advance_turn(game, combat, collector)  # goblin's turn starts
    assert fighter.id in combat.jump_used  # held through the round
    engine.advance_turn(game, combat, collector)  # fighter's next turn starts
    assert combat.active_actor() == fighter.id
    assert fighter.id not in combat.jump_used


def test_aid_bonus_expires_on_turn_tick_and_combat_end() -> None:
    # A 1-round bonus ticks down at the beneficiary's turn end and reverts.
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    seed = _seed_where(lambda rolls: rolls[0] + 1 > rolls[1] + 2, count=2)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    assert combat.active_actor() == fighter.id
    fighter.increase_hit_point_maximum(5)
    combat.hp_bonuses[fighter.id] = ActiveHitPointBonus(
        spell_id="aid", caster_id=fighter.id, bonus=5, rounds_remaining=1
    )

    engine.advance_turn(game, combat, collector)

    assert (fighter.hit_points.current, fighter.hit_points.maximum) == (12, 12)
    assert combat.hp_bonuses == {}
    assert combat.status is CombatStatus.ACTIVE

    # A bonus still ticking reverts when combat ends, even for a non-actor.
    fighter_end = _fighter("Borin")
    goblin_end = _goblin("Snag")
    game_end = _game(fighter_end, goblin_end)
    seed_end = _seed_where(lambda rolls: rolls[0] + 1 > rolls[1] + 2, count=2)
    engine_end, combat_end, collector_end = _start(
        DiceRoller(seed=seed_end), game_end
    )
    assert combat_end.active_actor() == fighter_end.id
    fighter_end.increase_hit_point_maximum(5)
    combat_end.hp_bonuses[fighter_end.id] = ActiveHitPointBonus(
        spell_id="aid",
        caster_id=fighter_end.id,
        bonus=5,
        rounds_remaining=4800,
    )
    goblin_end.apply_damage(goblin_end.hit_points.current)
    confirm_death(game_end, combat_end, collector_end, goblin_end.id)

    engine_end.advance_turn(game_end, combat_end, collector_end)

    assert combat_end.status is CombatStatus.ENDED
    assert (
        fighter_end.hit_points.current,
        fighter_end.hit_points.maximum,
    ) == (12, 12)
    assert combat_end.hp_bonuses == {}
    assert any(
        event.event_type == "combat_ended" for event in collector_end.events
    )


# --- mobility and teleport Task 3: blink and the Ethereal state ------------------


def _blink_payloads(collector: EventCollector, event_type: str) -> list[dict]:
    return [e.payload for e in collector.events if e.event_type == event_type]


def _seed_for_blink_rolls(predicate) -> int:
    """A seed whose ten blink d6 rolls (after the two initiative d20s) pass."""
    for seed in range(1_000_000):
        roller = DiceRoller(seed=seed)
        roller.roll_d20()
        roller.roll_d20()
        rolls = [roller.roll(1, 6).total for _ in range(10)]
        if predicate(rolls):
            return seed
    raise AssertionError("no seed produced the requested blink rolls")


def _blink_setup(
    seed: int, *, board: bool = True, rounds_remaining: int = 10
):
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    battle_map = Board(width=6, height=6) if board else None
    spawns = (
        Spawns(party=(Square(0, 0),), enemies=(Square(1, 0),))
        if board
        else None
    )
    engine, combat, collector = _start(
        DiceRoller(seed=seed), game, board=battle_map, spawns=spawns
    )
    index = next(
        i
        for i, entry in enumerate(combat.entries)
        if entry.character_id == fighter.id
    )
    combat.turn_index = index
    combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    combat.effects[fighter.id] = [
        ActiveEffect(
            spell_id="blink",
            caster_id=fighter.id,
            target_id=fighter.id,
            kind="blink",
            modifiers=EFFECT_KINDS["blink"],
            rounds_remaining=rounds_remaining,
        )
    ]
    collector.drain()
    return game, engine, combat, collector, fighter, goblin


def test_blink_rolls_d6_at_turn_end_and_vanishes_on_four_to_six() -> None:
    low_seed = _seed_for_blink_rolls(lambda rolls: rolls[0] <= 3)
    game, engine, combat, collector, fighter, goblin = _blink_setup(low_seed)
    engine.advance_turn(game, combat, collector)
    rolled = _blink_payloads(collector, "blink_rolled")
    assert len(rolled) == 1
    assert 1 <= rolled[0]["roll"] <= 3
    assert rolled[0]["vanished"] is False
    assert fighter.id not in combat.vanished
    assert active_effects(combat, fighter.id)[0].rounds_remaining == 9

    high_seed = _seed_for_blink_rolls(lambda rolls: rolls[0] >= 4)
    game, engine, combat, collector, fighter, goblin = _blink_setup(high_seed)
    engine.advance_turn(game, combat, collector)
    rolled = _blink_payloads(collector, "blink_rolled")
    assert len(rolled) == 1
    assert 4 <= rolled[0]["roll"] <= 6
    assert rolled[0]["vanished"] is True
    assert combat.vanished[fighter.id] == Square(0, 0)
    assert active_effects(combat, fighter.id)[0].rounds_remaining == 9

    # Without a battle map there is no position to leave: the roll is
    # recorded but the creature does not vanish.
    game, engine, combat, collector, fighter, goblin = _blink_setup(
        high_seed, board=False
    )
    engine.advance_turn(game, combat, collector)
    rolled = _blink_payloads(collector, "blink_rolled")
    assert 4 <= rolled[0]["roll"] <= 6
    assert rolled[0]["vanished"] is False
    assert fighter.id not in combat.vanished


def test_vanished_character_cannot_be_targeted_and_returns_within_ten_feet() -> None:
    seed = _seed_for_blink_rolls(lambda rolls: rolls[0] >= 4)
    game, engine, combat, collector, fighter, goblin = _blink_setup(seed)
    engine.advance_turn(game, combat, collector)  # fighter's turn ends: vanish
    assert combat.vanished[fighter.id] == Square(0, 0)
    assert combat.active_actor() == goblin.id
    rejected = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=fighter.id),
        collector,
    )
    assert (rejected.valid, rejected.error_code) == (False, "invalid_target")
    collector.drain()

    engine.advance_turn(game, combat, collector)  # goblin ends -> fighter starts
    assert combat.active_actor() == fighter.id
    assert fighter.id not in combat.vanished
    assert combat.positions[fighter.id] == Square(0, 0)
    assert _blink_payloads(collector, "blink_returned") == [
        {"character_id": str(fighter.id), "to_square": {"x": 0, "y": 0}}
    ]

    # A vanished attacker is rejected too.
    combat.vanished[fighter.id] = combat.positions[fighter.id]
    attacker_rejected = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    )
    assert (attacker_rejected.valid, attacker_rejected.error_code) == (
        False,
        "invalid_target",
    )
    del combat.vanished[fighter.id]

    # With the origin occupied, the return lands on the first free square
    # within 10 ft in (distance, Square) order: (0, 1) here.
    game2, engine2, combat2, collector2, fighter2, goblin2 = _blink_setup(seed)
    engine2.advance_turn(game2, combat2, collector2)
    combat2.positions[goblin2.id] = Square(0, 0)
    collector2.drain()
    engine2.advance_turn(game2, combat2, collector2)
    assert combat2.positions[fighter2.id] == Square(0, 1)
    assert fighter2.id not in combat2.vanished
    assert _blink_payloads(collector2, "blink_returned") == [
        {"character_id": str(fighter2.id), "to_square": {"x": 0, "y": 1}}
    ]


def test_blink_expiry_returns_vanished_character() -> None:
    seed = _seed_for_blink_rolls(
        lambda rolls: all(roll <= 3 for roll in rolls[:9]) and rolls[9] >= 4
    )
    game, engine, combat, collector, fighter, goblin = _blink_setup(seed)
    fighter_ends = 0
    while fighter_ends < 10:
        actor = combat.active_actor()
        engine.advance_turn(game, combat, collector)
        if actor == fighter.id:
            fighter_ends += 1
            if fighter_ends < 10:
                remaining = active_effects(combat, fighter.id)[0]
                assert remaining.rounds_remaining == 10 - fighter_ends
    assert active_effects(combat, fighter.id) == []
    assert fighter.id not in combat.vanished
    assert combat.positions[fighter.id] == Square(0, 0)
    rolled = _blink_payloads(collector, "blink_rolled")
    assert len(rolled) == 10
    assert rolled[-1]["vanished"] is True
    assert _blink_payloads(collector, "blink_returned") == [
        {"character_id": str(fighter.id), "to_square": {"x": 0, "y": 0}}
    ]


def test_vanished_mover_does_not_trigger_opportunity_attacks() -> None:
    seed = 7
    # Control: an ordinary move out of reach triggers an opportunity attack.
    game, engine, combat, collector, fighter, goblin = _blink_setup(seed)
    combat.effects.pop(fighter.id, None)
    collector.drain()
    control = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=fighter.id, square=Square(0, 2)),
        collector,
    )
    assert control.valid, control.reason
    assert len(_blink_payloads(collector, "opportunity_attack_triggered")) == 1

    # A vanished mover triggers no opportunity attacks.
    game, engine, combat, collector, fighter, goblin = _blink_setup(seed)
    combat.vanished[fighter.id] = combat.positions[fighter.id]
    collector.drain()
    mover = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=fighter.id, square=Square(0, 2)),
        collector,
    )
    assert mover.valid, mover.reason
    assert combat.positions[fighter.id] == Square(0, 2)
    assert combat.pending_reactions == []
    assert _blink_payloads(collector, "opportunity_attack_triggered") == []

    # A vanished enemy triggers no opportunity attacks either.
    game, engine, combat, collector, fighter, goblin = _blink_setup(seed)
    combat.effects.pop(fighter.id, None)
    combat.vanished[goblin.id] = combat.positions[goblin.id]
    collector.drain()
    enemy = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=fighter.id, square=Square(0, 2)),
        collector,
    )
    assert enemy.valid, enemy.reason
    assert combat.pending_reactions == []
    assert _blink_payloads(collector, "opportunity_attack_triggered") == []

