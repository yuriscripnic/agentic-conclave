from collections.abc import Sequence

import pytest

from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.inventory import ArmorCategory, Item, ItemCategory
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.engine import CombatEngine, heal_and_wake
from domain.combat.state import (
    Combat,
    CombatStatus,
    DeathSaveTracker,
    ReadiedActionState,
)
from domain.common.errors import ActionNotAvailableError, ValidationError
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions import (
    ACTION_CATEGORY,
    ActionCategory,
    ActionEconomy,
    ActionType,
    AttackProposal,
    GenericActionProposal,
    MoveProposal,
    ValidationResult,
    validate_turn,
)
from domain.rules.checks import CheckResolver
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.dice import DiceRoller
from domain.rules.skills import SkillType
from domain.space.board import Board, Spawns
from domain.space.square import Square
from domain.world.game import Game


def test_action_type_has_the_twelve_initial_actions() -> None:
    # Twelve R2/R3 actions + the R5 stabilize action + the R6 contests
    # + the R7 unequip_armor free action + the R9 cast_spell action
    # + the reaction-economy opportunity_attack and readied_attack reactions
    # + the effect-modifier-layer dragons_breath breath_weapon action.
    assert len(ActionType) == 21
    assert ActionType.ATTACK.value == "attack"
    assert ActionType.USE_ITEM.value == "use_item"
    assert ActionType.STABILIZE.value == "stabilize"
    assert ACTION_CATEGORY[ActionType.STABILIZE] is ActionCategory.ACTION


def test_action_category_mapping() -> None:
    assert ACTION_CATEGORY[ActionType.ATTACK] is ActionCategory.ACTION
    assert ACTION_CATEGORY[ActionType.MOVE] is ActionCategory.MOVEMENT
    assert ACTION_CATEGORY[ActionType.SAVING_THROW] is ActionCategory.FREE
    assert ACTION_CATEGORY[ActionType.DODGE] is ActionCategory.ACTION
    assert ACTION_CATEGORY[ActionType.READIED_ATTACK] is ActionCategory.REACTION


def test_validation_result_factories() -> None:
    ok = ValidationResult.ok()
    assert ok.valid is True
    assert ok.reason == ""

    rejected = ValidationResult.reject("target out of range", "target_out_of_range")
    assert rejected.valid is False
    assert rejected.error_code == "target_out_of_range"


def test_attack_proposal_carries_only_intent() -> None:
    actor = CharacterId.generate()
    target = CharacterId.generate()
    proposal = AttackProposal(actor_id=actor, target_id=target, weapon_id="longsword")
    assert proposal.action_type is ActionType.ATTACK
    assert proposal.weapon_id == "longsword"


def test_generic_proposal() -> None:
    proposal = GenericActionProposal(actor_id=CharacterId.generate(), action_type=ActionType.DODGE)
    assert proposal.action_type is ActionType.DODGE


def test_action_economy_tracks_actions_per_turn() -> None:
    economy = ActionEconomy(movement_budget_ft=30)
    assert economy.can_take_action(ActionType.ATTACK) is True

    economy.use(ActionType.ATTACK)
    assert economy.action_taken is True
    assert economy.can_take_action(ActionType.ATTACK) is False
    assert economy.can_take_action(ActionType.DODGE) is False
    assert economy.can_take_action(ActionType.MOVE) is True

    with pytest.raises(ActionNotAvailableError):
        economy.use(ActionType.ATTACK)


def test_action_economy_movement() -> None:
    economy = ActionEconomy(movement_budget_ft=30)
    economy.use_movement(20)
    assert economy.remaining_movement_ft() == 10
    with pytest.raises(ActionNotAvailableError):
        economy.use_movement(15)
    with pytest.raises(ValidationError):
        economy.use_movement(-1)


def test_action_economy_resets_for_new_turn() -> None:
    economy = ActionEconomy(movement_budget_ft=30)
    economy.use(ActionType.ATTACK)
    economy.use_movement(30)
    economy.reset_for_new_turn()
    assert economy.action_taken is False
    assert economy.remaining_movement_ft() == 30
    assert economy.can_take_action(ActionType.ATTACK) is True


def test_negative_movement_budget_rejected() -> None:
    with pytest.raises(ValidationError):
        ActionEconomy(movement_budget_ft=-1)


def test_actions_is_a_package() -> None:
    import domain.rules.actions as pkg

    assert hasattr(pkg, "__path__")  # modules have no __path__; packages do


def test_actions_package_reexports_the_public_surface() -> None:
    import domain.rules.actions as pkg

    assert pkg.ActionType is ActionType
    assert pkg.ActionCategory is ActionCategory
    assert pkg.ACTION_CATEGORY is ACTION_CATEGORY
    assert pkg.AttackProposal is AttackProposal
    assert pkg.GenericActionProposal is GenericActionProposal
    assert pkg.ValidationResult is ValidationResult
    assert pkg.ActionEconomy is ActionEconomy


# --- Task 4: resolver protocol, validate_turn, engine registry ---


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


def test_validate_turn_rejects_inactive_combat_and_wrong_actor() -> None:
    game = _game(_fighter(), _goblin())
    dice = DiceRoller(seed=0)
    engine, combat, _collector = _start(dice, game)
    combat.status = CombatStatus.ENDED
    actor_id = game.party_ids[0]
    result = validate_turn(
        game, combat, GenericActionProposal(actor_id=actor_id, action_type=ActionType.DODGE)
    )
    assert (result.valid, result.error_code) == (False, "combat_not_active")

    combat.status = CombatStatus.ACTIVE
    other_id = (
        game.enemy_ids[0] if combat.active_actor() == game.party_ids[0] else game.party_ids[0]
    )
    result = validate_turn(
        game, combat, GenericActionProposal(actor_id=other_id, action_type=ActionType.DODGE)
    )
    assert (result.valid, result.error_code) == (False, "not_your_turn")


def test_validate_turn_rejects_defeated_actor_and_spent_category() -> None:
    game = _game(_fighter(), _goblin())
    dice = DiceRoller(seed=0)
    engine, combat, _collector = _start(dice, game)
    actor_id = game.party_ids[0]

    game.characters[actor_id].apply_damage(999)  # defeated
    result = validate_turn(
        game, combat, GenericActionProposal(actor_id=actor_id, action_type=ActionType.DODGE)
    )
    assert (result.valid, result.error_code) == (False, "not_your_turn")

    fighter = _fighter()
    game2 = _game(fighter, _goblin())
    engine2, combat2, _c2 = _start(DiceRoller(seed=1), game2)
    combat2.economy.action_taken = True
    active_id = combat2.active_actor()
    result = validate_turn(
        game2,
        combat2,
        GenericActionProposal(actor_id=active_id, action_type=ActionType.DODGE),
    )
    assert (result.valid, result.error_code) == (False, "action_unavailable")


def test_engine_registry_covers_attack_and_dispatches() -> None:
    game = _game(_fighter(), _goblin())
    dice = DiceRoller(seed=0)
    engine, combat, collector = _start(dice, game)
    actor_id = combat.active_actor()
    target_id = game.opponents_of(actor_id)[0]
    proposal = AttackProposal(actor_id=actor_id, target_id=target_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    types = [e.event_type for e in collector.drain()]
    assert "attack_requested" in types and "attack_resolved" in types


def test_generic_proposal_defaults_are_none() -> None:
    proposal = GenericActionProposal(actor_id=_fighter().id, action_type=ActionType.DASH)
    assert proposal.ability is None
    assert proposal.dc is None
    assert proposal.target_id is None
    assert proposal.item_id is None
    assert proposal.trigger is None


# --- Task 6: dash, dodge, disengage resolvers + turn-effect clearing ---


def _seed_with_rolls(rolls: list[int]) -> int:
    """Find a seed whose d20 sequence equals `rolls` (deterministic test helper)."""
    for seed in range(100_000):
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


def _action_setup(seed: int):
    """Fighter first; returns (game, engine, combat, collector, actor, enemy)."""
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    dice = DiceRoller(seed=seed)
    engine, combat, collector = _start(dice, game)
    # Force the fighter to act: rebuild entries so the fighter is first.
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()  # discard the combat_started/initiative_rolled setup events
    return game, engine, combat, collector, fighter.id, goblin.id


def test_dash_grows_the_movement_budget_for_this_turn() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DASH)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert combat.economy.movement_budget_ft == 60  # 30 speed, dashed once
    types = [e.event_type for e in collector.drain()]
    assert "dash_resolved" in types


def test_dash_rejected_when_no_movement_left() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    combat.economy.movement_used_ft = combat.economy.movement_budget_ft
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DASH)
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")
    assert combat.economy.movement_budget_ft == 30  # nothing changed


def test_dodge_marks_the_actor_and_clears_next_turn() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DODGE)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert actor_id in combat.dodging
    types = [e.event_type for e in collector.drain()]
    assert "dodge_resolved" in types

    engine.advance_turn(game, combat, collector)  # ... turns pass ...
    while combat.active_actor() != actor_id:
        engine.advance_turn(game, combat, collector)
    assert actor_id not in combat.dodging  # cleared at the start of the next turn


def test_disengage_marks_the_actor_and_clears_next_turn() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DISENGAGE)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert actor_id in combat.disengaging
    types = [e.event_type for e in collector.drain()]
    assert "disengage_resolved" in types

    engine.advance_turn(game, combat, collector)
    while combat.active_actor() != actor_id:
        engine.advance_turn(game, combat, collector)
    assert actor_id not in combat.disengaging


def test_second_action_of_the_turn_is_rejected() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    dodge = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DODGE)
    assert engine.resolve(game, combat, dodge, collector).valid
    dash = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DASH)
    result = engine.resolve(game, combat, dash, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")


# --- Task 7: help, ready, use_item resolvers ---


def test_help_requires_a_target_on_the_same_side() -> None:
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed=3)
    missing = GenericActionProposal(actor_id=actor_id, action_type=ActionType.HELP)
    assert engine.resolve(game, combat, missing, collector).error_code == "invalid_target"
    foe = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.HELP, target_id=enemy_id
    )
    assert engine.resolve(game, combat, foe, collector).error_code == "invalid_target"


def test_help_records_the_mapping_and_clears_next_turn() -> None:
    fighter = _fighter()
    ally = _fighter("Brix")
    goblin = _goblin()
    game = _game(fighter, ally, goblin)
    engine, combat, collector = _start(DiceRoller(seed=3), game)
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    proposal = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.HELP, target_id=ally.id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert combat.helped[ally.id] == fighter.id
    types = [e.event_type for e in collector.drain()]
    assert "help_resolved" in types

    engine.advance_turn(game, combat, collector)
    while combat.active_actor() != fighter.id:
        engine.advance_turn(game, combat, collector)
    assert ally.id not in combat.helped


def test_help_rejects_distant_allies_on_a_board() -> None:
    fighter = _fighter()
    ally = _fighter("Brix")
    goblin = _goblin()
    game = _game(fighter, ally, goblin)
    board = Board(width=10, height=10)
    spawns = Spawns(
        party=(Square(x=0, y=0), Square(x=9, y=9)), enemies=(Square(x=5, y=5),)
    )
    engine, combat, collector = _start(
        DiceRoller(seed=3),
        game,
        board=board,
        spawns=spawns,
        participants=(*game.party_ids, *game.enemy_ids),
    )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    proposal = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.HELP, target_id=ally.id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "out_of_range")


def test_ready_records_the_trigger_and_clears_next_turn() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    empty = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.READY, trigger="   "
    )
    assert engine.resolve(game, combat, empty, collector).error_code == "invalid_action"

    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.READY, trigger="when the goblin moves"
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert combat.readied[actor_id] == ReadiedActionState(
        trigger="when the goblin moves"
    )
    types = [e.event_type for e in collector.drain()]
    assert "readied_action" in types

    engine.advance_turn(game, combat, collector)
    while combat.active_actor() != actor_id:
        engine.advance_turn(game, combat, collector)
    assert actor_id not in combat.readied


def test_use_item_matches_the_equipped_weapon_only() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    wrong = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.USE_ITEM, item_id="potion"
    )
    result = engine.resolve(game, combat, wrong, collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")

    good = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.USE_ITEM, item_id="longsword"
    )
    result = engine.resolve(game, combat, good, collector)
    assert result.valid
    types = [e.event_type for e in collector.drain()]
    assert "item_used" in types


# --- Task 8: ability_check, saving_throw, search resolvers ---


def _drained_types(collector: EventCollector) -> list[str]:
    return [e.event_type for e in collector.drain()]


def test_ability_check_rolls_d20_plus_modifier() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.ABILITY_CHECK,
        ability=AbilityType.WISDOM,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    types = _drained_types(collector)
    assert types == ["ability_check_requested", "ability_check_resolved"]


def test_ability_check_rejects_missing_or_unknown_ability() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    none_ability = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.ABILITY_CHECK
    )
    result = engine.resolve(game, combat, none_ability, collector)
    assert result.error_code == "invalid_action"


def test_saving_throw_requires_ability_and_dc() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    no_dc = GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.SAVING_THROW,
        ability=AbilityType.DEXTERITY,
    )
    result = engine.resolve(game, combat, no_dc, collector)
    assert result.error_code == "invalid_action"
    no_ability = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.SAVING_THROW, dc=13
    )
    result = engine.resolve(game, combat, no_ability, collector)
    assert result.error_code == "invalid_action"


def test_saving_throw_resolves_with_success() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.SAVING_THROW,
        ability=AbilityType.DEXTERITY,
        dc=10,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    types = _drained_types(collector)
    assert types == ["saving_throw_requested", "saving_throw_resolved"]


def test_search_validates_through_the_engine() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.SEARCH)
    result = engine.validate(game, combat, proposal)
    assert result.valid
    assert collector.drain() == []


def test_search_rolls_wisdom() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.SEARCH)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    types = _drained_types(collector)
    assert types == ["search_requested", "search_resolved"]


# --- Task 9: the hide resolver + the no-dead-enum registry test ---


def _board_setup(
    seed: int = 3,
    party: Character | None = None,
    enemy: Character | None = None,
    walls: frozenset[Square] = frozenset(),
):
    """Fighter and goblin on a 10x10 board, far apart; the fighter acts first."""
    fighter = party if party is not None else _fighter()
    goblin = enemy if enemy is not None else _goblin()
    game = _game(fighter, goblin)
    board = Board(width=10, height=10, walls=walls)
    spawns = Spawns(party=(Square(x=0, y=0),), enemies=(Square(x=9, y=9),))
    engine, combat, collector = _start(
        DiceRoller(seed=seed),
        game,
        board=board,
        spawns=spawns,
        participants=(*game.party_ids, *game.enemy_ids),
    )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()  # discard the combat_started/initiative_rolled events
    return game, engine, combat, collector, fighter.id


_WALL_COLUMN = frozenset(Square(x=5, y=y) for y in range(10))


def _observer_goblin(name: str = "Watcher") -> Character:
    """A goblin with wisdom 14 (+2 Perception modifier)."""
    goblin = _goblin(name=name)
    goblin.ability_scores = AbilityScores(
        strength=8,
        dexterity=14,
        constitution=10,
        intelligence=10,
        wisdom=14,
        charisma=8,
    )
    return goblin


def test_hide_rejects_on_an_ungridded_encounter() -> None:
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.HIDE)
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")


# --- R6 Task 4: helped advantage + the perception-gated hide DC ---
# (R3's hard "an enemy can see you" hide rejection is superseded: the
# observing enemies now set the DC instead of blocking the attempt.)


def test_hide_dc_rises_with_an_observing_enemy() -> None:
    # The watcher (wis 14, +2) observes the fighter: DC 12. The hide roll is
    # a natural 10 (+1 dex = total 11): it would beat DC 10 but not DC 12.
    seed = _seed_with_rolls([18, 10, 10])
    game, engine, combat, collector, actor_id = _board_setup(
        seed, enemy=_observer_goblin()
    )
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.HIDE)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    types = [e.event_type for e in collector.drain()]
    assert types == ["hide_attempted", "hide_resolved"]
    assert actor_id not in combat.hidden


def test_hide_ignores_an_enemy_without_line_of_sight() -> None:
    # A wall column blocks the watcher's sight: nobody observes the fighter,
    # so the DC stays 10 and the natural 10 (+1 dex = 11) hides successfully
    # — it would fail against the watcher's DC 12.
    seed = _seed_with_rolls([18, 10, 10])
    game, engine, combat, collector, actor_id = _board_setup(
        seed, enemy=_observer_goblin(), walls=_WALL_COLUMN
    )
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.HIDE)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert actor_id in combat.hidden


def test_stealth_proficient_hider_adds_proficiency_to_the_check() -> None:
    # Hide is a DEX (Stealth) check: the proficient fighter's modifier is
    # +1 dex +2 prof = +3. A natural 8 totals 11 and hides (DC 10, the
    # watcher is walled off); without the proficiency 8 + 1 = 9 would fail.
    fighter = _fighter()
    fighter.skill_proficiencies = frozenset({SkillType.STEALTH})
    seed = _seed_with_rolls([18, 10, 8])
    game, engine, combat, collector, actor_id = _board_setup(
        seed, party=fighter, walls=_WALL_COLUMN
    )
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.HIDE)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert actor_id in combat.hidden


def _helped_setup(seed: int):
    """The fighter acts first and someone has helped them (R3's mapping)."""
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    combat.helped[actor_id] = CharacterId.generate()
    return game, engine, combat, collector, actor_id


def _rolls_at(seed: int, count: int) -> list[int]:
    roller = DiceRoller(seed=seed)
    return [roller.roll_d20().natural for _ in range(count)]


def test_helped_actor_check_rolls_with_advantage_and_claims_the_mapping() -> None:
    # Initiative d20s, then the helped check with ADVANTAGE rolls two d20s
    # and keeps the higher one (a NORMAL roll of the lower would total less);
    # the mapping is claimed, so the second check rolls a single d20.
    seed = _seed_where(
        lambda r: r[2] <= 7 and r[3] >= 14 and r[4] not in (r[2], r[3]), count=5
    )
    rolls = _rolls_at(seed, 5)
    game, engine, combat, collector, actor_id = _helped_setup(seed)
    fighter = game.characters[actor_id]
    proposal = GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.ABILITY_CHECK,
        ability=AbilityType.STRENGTH,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    resolved = [
        e.payload for e in collector.drain() if e.event_type == "ability_check_resolved"
    ]
    assert resolved[0]["roll"] == max(rolls[2], rolls[3])
    assert resolved[0]["total"] == max(rolls[2], rolls[3]) + 3
    assert combat.helped == {}

    # A new turn (the mapping was already claimed, so no advantage now).
    combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    resolved = [
        e.payload for e in collector.drain() if e.event_type == "ability_check_resolved"
    ]
    assert resolved[0]["roll"] == rolls[4]
    assert resolved[0]["total"] == rolls[4] + 3


def test_helped_search_also_claims_the_mapping() -> None:
    # Search shares the ability-check machinery: the helped actor's search
    # rolls with ADVANTAGE and consumes the mapping in the same way.
    seed = _seed_where(lambda r: r[2] <= 7 and r[3] >= 14, count=4)
    rolls = _rolls_at(seed, 4)
    game, engine, combat, collector, actor_id = _helped_setup(seed)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.SEARCH)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    resolved = [
        e.payload for e in collector.drain() if e.event_type == "search_resolved"
    ]
    assert resolved[0]["roll"] == max(rolls[2], rolls[3])
    assert resolved[0]["total"] == max(rolls[2], rolls[3]) + 1  # wis 12 -> +1
    assert combat.helped == {}


def test_hide_succeeds_out_of_sight_and_marks_hidden() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    # A wall column separates them: no corner-to-corner sight line survives.
    walls = frozenset(Square(x=5, y=y) for y in range(10))
    board = Board(width=10, height=10, walls=walls)
    spawns = Spawns(party=(Square(x=0, y=0),), enemies=(Square(x=9, y=9),))
    engine, combat, collector = _start(
        DiceRoller(seed=3),
        game,
        board=board,
        spawns=spawns,
        participants=(*game.party_ids, *game.enemy_ids),
    )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()  # discard the combat_started/initiative_rolled setup events
    proposal = GenericActionProposal(actor_id=fighter.id, action_type=ActionType.HIDE)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    types = [e.event_type for e in collector.drain()]
    assert types == ["hide_attempted", "hide_resolved"]
    assert fighter.id in combat.hidden


# --- Task 10: attack x effects (dodge, hidden) ---


def test_attack_against_a_dodging_target_rolls_with_disadvantage() -> None:
    # Fighter: str 16 (+3) + prof (+2) = +5 vs goblin AC 13. Initiative d20s
    # (18, 10), then attack rolls [20, 1]: NORMAL would crit (natural 20);
    # DISADVANTAGE takes 1 -> total 6 -> miss.
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed)
    combat.dodging.add(enemy_id)
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    for envelope in collector.drain():
        if envelope.event_type == "attack_resolved":
            assert envelope.payload["roll"] == 1
            assert envelope.payload["hit"] is False
            break
    else:
        pytest.fail("no attack_resolved event")


def test_attack_cannot_target_a_hidden_character() -> None:
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed=3)
    combat.hidden.add(enemy_id)
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_target")
    types = [e.event_type for e in collector.drain()]
    assert "action_rejected" in types


# --- R4 Task 4: attack rolls respect conditions ---


def _attack_events(
    collector: EventCollector,
) -> tuple[dict[str, object], list[int]]:
    """Drain the collector; return (attack_resolved payload, damage amounts)."""
    attack = None
    amounts: list[int] = []
    for envelope in collector.drain():
        if envelope.event_type == "attack_resolved":
            attack = envelope.payload
        elif envelope.event_type == "damage_applied":
            amounts.append(envelope.payload["amount"])
    if attack is None:
        pytest.fail("no attack_resolved event")
    return attack, amounts


def _adjacent_setup(seed: int):
    """Fighter and goblin 5 ft apart on a bare board; the fighter acts first."""
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    board = Board(width=10, height=10)
    spawns = Spawns(party=(Square(x=0, y=0),), enemies=(Square(x=0, y=1),))
    engine, combat, collector = _start(
        DiceRoller(seed=seed),
        game,
        board=board,
        spawns=spawns,
        participants=(*game.party_ids, *game.enemy_ids),
    )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()  # discard the combat_started/initiative_rolled setup events
    return game, engine, combat, collector, fighter.id, goblin.id


def _ranged_setup(seed: int):
    """Longbow fighter and goblin 65 ft apart on a bare board; fighter acts."""
    fighter = _fighter()
    fighter.equipped_weapon = _weapon("longbow", "Longbow", 6, range_ft=100)
    goblin = _goblin()
    game = _game(fighter, goblin)
    board = Board(width=10, height=10)
    spawns = Spawns(party=(Square(x=0, y=0),), enemies=(Square(x=9, y=9),))
    engine, combat, collector = _start(
        DiceRoller(seed=seed),
        game,
        board=board,
        spawns=spawns,
        participants=(*game.party_ids, *game.enemy_ids),
    )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()
    return game, engine, combat, collector, fighter.id, goblin.id


def test_poisoned_attacker_rolls_with_disadvantage() -> None:
    # Initiative d20s (18, 10), then the attack pair [20, 1]: NORMAL would
    # crit on the natural 20; DISADVANTAGE keeps 1 -> total 6 -> miss.
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.POISONED)
    ).valid
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload, _amounts = _attack_events(collector)
    assert payload["roll"] == 1
    assert payload["hit"] is False


def test_invisible_attacker_rolls_with_advantage() -> None:
    # ADVANTAGE keeps the pair's 20 -> crit; NORMAL keeps the first roll
    # (<= 7) -> total <= 12 -> miss against AC 13.
    seed = _seed_where(lambda rolls: rolls[2] <= 7 and rolls[3] == 20)
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.INVISIBLE)
    ).valid
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload, _amounts = _attack_events(collector)
    assert payload["roll"] == 20
    assert payload["hit"] is True


def test_blinded_attacker_rolls_with_disadvantage() -> None:
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.BLINDED)
    ).valid
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload, _amounts = _attack_events(collector)
    assert payload["roll"] == 1
    assert payload["hit"] is False


def test_blinded_attacker_vs_invisible_target_still_has_disadvantage() -> None:
    # Two disadvantages never cancel (SRD 5.2 stacking): blinded attacker
    # (DIS) + invisible target (DIS) keeps DISADVANTAGE.
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.BLINDED)
    ).valid
    assert engine.apply_condition(
        game, combat, collector, enemy_id, ActiveCondition(ConditionType.INVISIBLE)
    ).valid
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid  # invisible is NOT hidden: no rejection
    payload, _amounts = _attack_events(collector)
    assert payload["roll"] == 1
    assert payload["hit"] is False


def test_advantage_and_disadvantage_on_the_attack_cancel_to_normal() -> None:
    # Invisible (ADV) + poisoned (DIS) on the attacker -> NORMAL: the pair
    # [20, 1] keeps 20 -> crit. A stacked mode would keep 1 and miss.
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.INVISIBLE)
    ).valid
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.POISONED)
    ).valid
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload, _amounts = _attack_events(collector)
    assert payload["roll"] == 20
    assert payload["hit"] is True


def test_frightened_attacker_with_source_in_sight_rolls_with_disadvantage() -> None:
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _adjacent_setup(seed)
    assert engine.apply_condition(
        game,
        combat,
        collector,
        actor_id,
        ActiveCondition(ConditionType.FRIGHTENED, source_id=enemy_id),
    ).valid
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload, _amounts = _attack_events(collector)
    assert payload["roll"] == 1
    assert payload["hit"] is False


def test_frightened_attacker_without_a_board_is_unaffected() -> None:
    # No board -> no sight to check -> no frightened disadvantage.
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game,
        combat,
        collector,
        actor_id,
        ActiveCondition(ConditionType.FRIGHTENED, source_id=enemy_id),
    ).valid
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload, _amounts = _attack_events(collector)
    assert payload["roll"] == 20
    assert payload["hit"] is True


def test_frightened_attacker_with_a_dead_source_is_unaffected() -> None:
    fighter = _fighter()
    source = _goblin("Fearsource")
    target = _goblin()
    game = _game(fighter, source, target)
    # Three initiative d20s, then the attack roll: NORMAL keeps rolls[3]
    # (>= 8 -> hit); a wrongly-applied DISADVANTAGE keeps rolls[4] (<= 7
    # -> miss).
    seed = _seed_where(lambda rolls: rolls[3] >= 8 and rolls[4] <= 7, count=5)
    engine, combat, collector = _start(DiceRoller(seed=seed), game)
    fighter_entry = next(e for e in combat.entries if e.character_id == fighter.id)
    combat.entries = [
        fighter_entry,
        *(e for e in combat.entries if e is not fighter_entry),
    ]
    combat.turn_index = 0
    combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()
    assert engine.apply_condition(
        game,
        combat,
        collector,
        fighter.id,
        ActiveCondition(ConditionType.FRIGHTENED, source_id=source.id),
    ).valid
    game.characters[source.id].apply_damage(999)  # the fear source is dead
    proposal = AttackProposal(actor_id=fighter.id, target_id=target.id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload, _amounts = _attack_events(collector)
    probe = DiceRoller(seed=seed)
    for _ in range(3):
        probe.roll_d20()  # initiative, one d20 per participant
    attack_natural = probe.roll_d20().natural  # the NORMAL attack roll
    assert payload["roll"] == attack_natural
    assert payload["hit"] is True


def test_paralyzed_target_adjacent_auto_crits_without_spending_a_d20() -> None:
    # The attack pair [3, 7] would keep 7 -> total 12 -> miss if a d20 were
    # spent; the auto-crit skips the roll, so the next consumed rolls are the
    # crit damage 2d8+3.
    seed = _seed_with_rolls([18, 10, 3, 7])
    game, engine, combat, collector, actor_id, enemy_id = _adjacent_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, enemy_id, ActiveCondition(ConditionType.PARALYZED)
    ).valid
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload, amounts = _attack_events(collector)
    assert payload["roll"] == 0
    assert payload["total"] == 0
    assert payload["critical"] is True
    assert payload["hit"] is True

    probe = DiceRoller(seed=seed)
    probe.roll_d20()  # initiative, fighter
    probe.roll_d20()  # initiative, goblin
    expected_damage = probe.roll(2, 8, modifier=3).total  # crit 2d8 + str 3
    assert amounts == [expected_damage]


def test_prone_target_adjacent_grants_advantage() -> None:
    # ADVANTAGE keeps the pair's 20 -> crit; prone's 5+ ft DISADVANTAGE (or
    # NORMAL) keeps the first roll (<= 7) -> total <= 12 -> miss.
    seed = _seed_where(lambda rolls: rolls[2] <= 7 and rolls[3] == 20)
    game, engine, combat, collector, actor_id, enemy_id = _adjacent_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, enemy_id, ActiveCondition(ConditionType.PRONE)
    ).valid
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload, _amounts = _attack_events(collector)
    assert payload["roll"] == 20
    assert payload["hit"] is True


def test_prone_target_at_range_rolls_with_disadvantage() -> None:
    # Ranged attack (longbow, 65 ft) at a prone target: the prone row's
    # attacks_against_you DISADVANTAGE applies; pair [20, 1] keeps 1 -> miss.
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _ranged_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, enemy_id, ActiveCondition(ConditionType.PRONE)
    ).valid
    proposal = AttackProposal(actor_id=actor_id, target_id=enemy_id)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload, _amounts = _attack_events(collector)
    assert payload["roll"] == 1
    assert payload["hit"] is False


# --- R4 Task 5: checks and saves respect conditions ---


def _payload_of(collector: EventCollector, event_type: str) -> dict[str, object]:
    for envelope in collector.drain():
        if envelope.event_type == event_type:
            return envelope.payload
    pytest.fail(f"no {event_type} event")


def test_poisoned_actor_s_ability_check_rolls_with_disadvantage() -> None:
    # Initiative d20s (18, 10), then the check pair [20, 1]: NORMAL keeps
    # 20; poisoned's your_ability_checks DISADVANTAGE keeps 1.
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.POISONED)
    ).valid
    proposal = GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.ABILITY_CHECK,
        ability=AbilityType.WISDOM,
        dc=10,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload = _payload_of(collector, "ability_check_resolved")
    assert payload["roll"] == 1
    assert payload["success"] is False


def test_poisoned_actor_s_search_rolls_with_disadvantage() -> None:
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.POISONED)
    ).valid
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.SEARCH)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload = _payload_of(collector, "search_resolved")
    assert payload["roll"] == 1


def test_frightened_actor_s_ability_check_without_a_board_rolls_normally() -> None:
    # Frightened's check disadvantage is gated on seeing the fear source;
    # with no board there is no sight to check, so NORMAL keeps 20.
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game,
        combat,
        collector,
        actor_id,
        ActiveCondition(ConditionType.FRIGHTENED, source_id=enemy_id),
    ).valid
    proposal = GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.ABILITY_CHECK,
        ability=AbilityType.WISDOM,
        dc=10,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload = _payload_of(collector, "ability_check_resolved")
    assert payload["roll"] == 20
    assert payload["success"] is True


def test_frightened_actor_s_ability_check_with_source_seen_is_disadvantaged() -> None:
    # The fear source is adjacent and seen on the board: DISADVANTAGE
    # keeps 1, mirroring the attack path's frightened test seed.
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _adjacent_setup(seed)
    assert engine.apply_condition(
        game,
        combat,
        collector,
        actor_id,
        ActiveCondition(ConditionType.FRIGHTENED, source_id=enemy_id),
    ).valid
    proposal = GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.ABILITY_CHECK,
        ability=AbilityType.WISDOM,
        dc=10,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload = _payload_of(collector, "ability_check_resolved")
    assert payload["roll"] == 1
    assert payload["success"] is False


def test_frightened_actor_s_search_without_a_board_rolls_normally() -> None:
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game,
        combat,
        collector,
        actor_id,
        ActiveCondition(ConditionType.FRIGHTENED, source_id=enemy_id),
    ).valid
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.SEARCH)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload = _payload_of(collector, "search_resolved")
    assert payload["roll"] == 20


def test_frightened_actor_s_search_with_source_in_sight_is_disadvantaged() -> None:
    seed = _seed_with_rolls([18, 10, 20, 1])
    game, engine, combat, collector, actor_id, enemy_id = _adjacent_setup(seed)
    assert engine.apply_condition(
        game,
        combat,
        collector,
        actor_id,
        ActiveCondition(ConditionType.FRIGHTENED, source_id=enemy_id),
    ).valid
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.SEARCH)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload = _payload_of(collector, "search_resolved")
    assert payload["roll"] == 1


def test_blinded_actor_s_plain_ability_check_still_rolls() -> None:
    # R4 ruling: flat ability checks carry no sight tag until R6, so
    # blinded does NOT auto-fail them (and adds no mode). NORMAL keeps the
    # single roll 20 -> total 21 -> success.
    seed = _seed_with_rolls([18, 10, 20])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.BLINDED)
    ).valid
    proposal = GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.ABILITY_CHECK,
        ability=AbilityType.WISDOM,
        dc=5,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload = _payload_of(collector, "ability_check_resolved")
    assert payload["roll"] == 20
    assert payload["success"] is True


def test_blinded_actor_cannot_hide() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    walls = frozenset(Square(x=5, y=y) for y in range(10))
    board = Board(width=10, height=10, walls=walls)
    spawns = Spawns(party=(Square(x=0, y=0),), enemies=(Square(x=9, y=9),))
    engine, combat, collector = _start(
        DiceRoller(seed=3),
        game,
        board=board,
        spawns=spawns,
        participants=(*game.party_ids, *game.enemy_ids),
    )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()
    assert engine.apply_condition(
        game, combat, collector, fighter.id, ActiveCondition(ConditionType.BLINDED)
    ).valid
    collector.drain()
    proposal = GenericActionProposal(actor_id=fighter.id, action_type=ActionType.HIDE)
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")
    types = [e.event_type for e in collector.drain()]
    assert "action_rejected" in types


def test_paralyzed_actor_s_dexterity_save_fails_even_with_a_passing_total() -> None:
    # Initiative d20s (18, 10), then the save roll 20: total 21 >= dc 10,
    # but paralyzed's auto_fail_saves forces success=False. The event still
    # records the rolled ints.
    seed = _seed_with_rolls([18, 10, 20])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.PARALYZED)
    ).valid
    proposal = GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.SAVING_THROW,
        ability=AbilityType.DEXTERITY,
        dc=10,
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    payload = _payload_of(collector, "saving_throw_resolved")
    assert payload["roll"] == 20
    assert payload["total"] == 21
    assert payload["success"] is False


# --- Task 6: action economy effects (blocks_actions, speed zero) ---


def test_stunned_actor_s_dodge_is_rejected_as_incapacitated() -> None:
    seed = _seed_with_rolls([18, 10])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.STUNNED)
    ).valid
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DODGE)
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")
    assert "incapacitat" in result.reason
    types = [e.event_type for e in collector.drain()]
    assert "action_rejected" in types


def test_restrained_actor_s_next_turn_movement_budget_is_zero() -> None:
    seed = _seed_with_rolls([18, 10])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.RESTRAINED)
    ).valid
    engine.advance_turn(game, combat, collector)  # ... turns pass ...
    while combat.active_actor() != actor_id:
        engine.advance_turn(game, combat, collector)
    assert combat.economy.movement_budget_ft == 0


def test_restrained_actor_s_dash_is_rejected() -> None:
    seed = _seed_with_rolls([18, 10])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.RESTRAINED)
    ).valid
    engine.advance_turn(game, combat, collector)  # ... turns pass ...
    while combat.active_actor() != actor_id:
        engine.advance_turn(game, combat, collector)
    proposal = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DASH)
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")
    types = [e.event_type for e in collector.drain()]
    assert "action_rejected" in types


# --- R5 Task 4: damage at 0 hp and massive damage ---


def _drop_the_goblin(game, engine, combat, collector, actor_id, enemy_id) -> None:
    """One seeded hit that drops the goblin to 0 hp without killing it.

    The goblin's hit points are set to current 1 / maximum 12 first: a plain
    1d8+3 hit then drops it (damage >= current) without being massive
    (damage < maximum).
    """
    game.characters[enemy_id].hit_points = HitPoints(current=1, maximum=12)
    engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=enemy_id), collector
    )
    collector.drain()
    combat.economy.action_taken = False  # a fresh turn for the same attacker


def test_hitting_a_dying_target_records_an_automatic_death_save_failure() -> None:
    # Seed 28: initiative d20s, attack 18 (hit) + damage 6 (drop, < max 12),
    # attack 8 (hit, total 13 vs AC 13) + damage 6 (again < max: no massive).
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed=28)
    _drop_the_goblin(game, engine, combat, collector, actor_id, enemy_id)
    assert combat.dying[enemy_id].failures == 0

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=enemy_id), collector
    )

    assert result.valid
    failures = [
        e for e in collector.drain() if e.event_type == "death_save_failed"
    ]
    assert len(failures) == 1
    assert failures[0].payload["character_id"] == str(enemy_id)
    assert failures[0].payload["automatic"] is True
    assert combat.dying[enemy_id].failures == 1
    assert not game.characters[enemy_id].is_dead()


def test_critical_hit_on_a_dying_target_records_two_failures() -> None:
    # Seed 30: initiative d20s, then a natural 20; the doubled 2d8+3 damage
    # (8) stays below the goblin's 12 max, so it is not massive damage.
    goblin = _goblin(hp=12)
    goblin.apply_damage(12)  # 0 hp, dying setup done by hand
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed=30)
    game.characters[enemy_id].hit_points = goblin.hit_points
    game.characters[enemy_id].add_condition(
        ActiveCondition(type=ConditionType.UNCONSCIOUS)
    )
    combat.dying[enemy_id] = DeathSaveTracker()

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=enemy_id), collector
    )

    assert result.valid
    failures = [
        e for e in collector.drain() if e.event_type == "death_save_failed"
    ]
    assert len(failures) == 1
    assert failures[0].payload["automatic"] is True
    assert combat.dying[enemy_id].failures == 2
    assert not game.characters[enemy_id].is_dead()


def test_massive_damage_kills_instantly_without_dying() -> None:
    # Seed 6: initiative d20s, attack 16 (hit) + damage 8. The goblin is
    # staged to 1 hp first, so the REMAINING damage (8 - 1 = 7) equals its
    # 7 hp maximum: instant death, no dying entry. (R10 correction: the
    # SRD's massive-damage rule counts the damage remaining after the hit
    # reduces the target to 0, not the raw damage against full hp.)
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed=6)
    target = game.characters[enemy_id]
    target.apply_damage(target.hit_points.current - 1)  # 7 -> 1 hp

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=enemy_id), collector
    )

    assert result.valid
    types = [e.event_type for e in collector.drain()]
    assert "character_defeated" in types
    assert "dropped_unconscious" not in types
    assert "death_save_failed" not in types
    assert target.hit_points.current == 0
    assert not target.has_condition(ConditionType.UNCONSCIOUS)
    assert enemy_id not in combat.dying
    assert target.is_dead()


def test_third_accumulated_failure_kills_the_dying_target() -> None:
    # Seed 28 drops the goblin (damage 6 < max 12); two failures are staged,
    # and the next hit (damage 6, again not massive) is the third failure.
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed=28)
    _drop_the_goblin(game, engine, combat, collector, actor_id, enemy_id)
    combat.dying[enemy_id].failures = 2
    target = game.characters[enemy_id]

    result = engine.resolve(
        game, combat, AttackProposal(actor_id=actor_id, target_id=enemy_id), collector
    )

    assert result.valid
    types = [e.event_type for e in collector.drain()]
    assert "character_defeated" in types
    removals = [
        e
        for e in collector.events
        if e.event_type == "condition_removed"
        and e.payload["reason"] == "defeated"
    ]
    assert len(removals) == 1
    assert removals[0].payload["condition_type"] == "unconscious"
    assert combat.dying.get(enemy_id) is None  # the dead leave the map (Task 5)
    assert not target.has_condition(ConditionType.UNCONSCIOUS)
    assert target.is_dead()


# --- R5 Task 6: the stabilize resolver ---


def _rescue_setup(seed: int, *, ally_square: Square | None = None):
    """Fighter acts first; their ally Brix is dropped: 0 hp, dying, unconscious.

    `ally_square` places the fight on a board (fighter at (0, 0), the goblin
    far away, Brix on the given square) for the reach checks.
    """
    fighter = _fighter()
    ally = _fighter("Brix")
    goblin = _goblin()
    game = _game(fighter, ally, goblin)
    if ally_square is None:
        engine, combat, collector = _start(DiceRoller(seed=seed), game)
    else:
        board = Board(width=10, height=10)
        spawns = Spawns(
            party=(Square(x=0, y=0), ally_square),
            enemies=(Square(x=9, y=9),),
        )
        engine, combat, collector = _start(
            DiceRoller(seed=seed),
            game,
            board=board,
            spawns=spawns,
            participants=(*game.party_ids, *game.enemy_ids),
        )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    ally.apply_damage(ally.hit_points.current)
    ally.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))
    combat.dying[ally.id] = DeathSaveTracker()
    collector.drain()  # discard the setup events
    return game, engine, combat, collector, fighter.id, ally.id, goblin.id


def test_stabilize_rejects_a_missing_target() -> None:
    game, engine, combat, collector, actor_id, _ally_id, _goblin_id = (
        _rescue_setup(seed=3)
    )
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.STABILIZE
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_target")
    assert [e.event_type for e in collector.drain()] == ["action_rejected"]


def test_stabilize_rejects_a_dead_target() -> None:
    game, engine, combat, collector, actor_id, ally_id, _goblin_id = (
        _rescue_setup(seed=3)
    )
    game.characters[ally_id].mark_dead()
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.STABILIZE, target_id=ally_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_target")


def test_stabilize_rejects_a_stabilized_target() -> None:
    # 0 hp, unconscious, but no tracker left: already stable, not dying.
    game, engine, combat, collector, actor_id, ally_id, _goblin_id = (
        _rescue_setup(seed=3)
    )
    del combat.dying[ally_id]
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.STABILIZE, target_id=ally_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")
    assert "not dying" in result.reason
    assert combat.economy.action_taken is False  # nothing was spent


def test_stabilize_rejects_an_enemy_target() -> None:
    game, engine, combat, collector, actor_id, _ally_id, goblin_id = (
        _rescue_setup(seed=3)
    )
    goblin = game.characters[goblin_id]
    goblin.apply_damage(goblin.hit_points.current)
    goblin.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))
    combat.dying[goblin_id] = DeathSaveTracker()
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.STABILIZE, target_id=goblin_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_target")


def test_stabilize_rejects_an_out_of_reach_target() -> None:
    game, engine, combat, collector, actor_id, ally_id, _goblin_id = (
        _rescue_setup(seed=3, ally_square=Square(x=0, y=5))  # 25 ft away
    )
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.STABILIZE, target_id=ally_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "out_of_range")
    assert combat.economy.action_taken is False


def test_stabilize_rejects_when_it_is_not_your_turn() -> None:
    game, engine, combat, collector, actor_id, ally_id, goblin_id = (
        _rescue_setup(seed=3)
    )
    proposal = GenericActionProposal(
        actor_id=goblin_id, action_type=ActionType.STABILIZE, target_id=ally_id
    )
    assert actor_id == combat.active_actor()  # the fighter is seated
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "not_your_turn")


def test_stabilize_success_leaves_dying_and_stabilizes() -> None:
    # Rolls: three initiative d20s, then the stabilize check. The 4th roll is
    # pinned to 12: 12 + 1 (wis) = 13, a success against DC 10.
    seed = _seed_where(lambda rolls: rolls[3] == 12)
    game, engine, combat, collector, actor_id, ally_id, _goblin_id = (
        _rescue_setup(seed)
    )
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.STABILIZE, target_id=ally_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    ally = game.characters[ally_id]
    assert ally_id not in combat.dying  # the tracker leaves on stabilization
    assert ally.hit_points.current == 0  # still down: no hit point change
    assert ally.has_condition(ConditionType.UNCONSCIOUS)  # still unconscious
    assert not ally.is_dead()
    assert combat.economy.action_taken is True  # the action was spent
    types = [e.event_type for e in collector.drain()]
    assert types == [
        "stabilize_requested",
        "stabilize_resolved",
        "stabilized",
    ]


def test_stabilize_failure_changes_nothing() -> None:
    # Rolls: three initiative d20s, then the stabilize check. The 4th roll is
    # pinned to 3: 3 + 1 (wis) = 4, a failure against DC 10.
    seed = _seed_where(lambda rolls: rolls[3] == 3)
    game, engine, combat, collector, actor_id, ally_id, _goblin_id = (
        _rescue_setup(seed)
    )
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.STABILIZE, target_id=ally_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert ally_id in combat.dying  # still dying
    assert combat.dying[ally_id].failures == 0  # a failed check is not a death save
    assert combat.economy.action_taken is True  # the attempt was still spent
    types = [e.event_type for e in collector.drain()]
    assert types == ["stabilize_requested", "stabilize_resolved"]
    for envelope in collector.events:
        if envelope.event_type == "stabilize_resolved":
            assert envelope.payload["success"] is False
            assert envelope.payload["total"] == 4


def test_stabilize_spends_the_turns_action() -> None:
    seed = _seed_where(lambda rolls: rolls[3] == 12)
    game, engine, combat, collector, actor_id, ally_id, _goblin_id = (
        _rescue_setup(seed)
    )
    stabilize = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.STABILIZE, target_id=ally_id
    )
    assert engine.resolve(game, combat, stabilize, collector).valid
    dodge = GenericActionProposal(actor_id=actor_id, action_type=ActionType.DODGE)
    result = engine.resolve(game, combat, dodge, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")


# --- R6 Task 3: skill-tagged ability checks with proficiency ---


def _give_skills(game: Game, actor_id: CharacterId, *skills: SkillType) -> None:
    game.characters[actor_id].skill_proficiencies = frozenset(skills)


def _check_proposal(
    actor_id: CharacterId, skill: object, ability: AbilityType | None = None
) -> GenericActionProposal:
    return GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.ABILITY_CHECK,
        skill=skill,
        ability=ability,
        dc=5,
    )


def test_proficient_character_s_skill_check_includes_the_proficiency_bonus() -> None:
    # Fighter: wis 12 (+1), level 1 prof +2 -> modifier 3. Rolls: initiative
    # (18, 10), then the check 20 -> total 23.
    seed = _seed_with_rolls([18, 10, 20])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    _give_skills(game, actor_id, SkillType.PERCEPTION)
    result = engine.resolve(
        game, combat, _check_proposal(actor_id, SkillType.PERCEPTION), collector
    )
    assert result.valid
    payload = _payload_of(collector, "ability_check_resolved")
    assert payload["modifier"] == 3
    assert payload["total"] == 23
    assert payload["success"] is True


def test_non_proficient_character_s_skill_check_lacks_the_bonus() -> None:
    seed = _seed_with_rolls([18, 10, 20])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    result = engine.resolve(
        game, combat, _check_proposal(actor_id, SkillType.PERCEPTION), collector
    )
    assert result.valid
    payload = _payload_of(collector, "ability_check_resolved")
    assert payload["modifier"] == 1
    assert payload["total"] == 21


def test_domain_rejects_a_non_skill_value() -> None:
    seed = _seed_with_rolls([18, 10])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    result = engine.resolve(
        game, combat, _check_proposal(actor_id, "flying"), collector
    )
    assert (result.valid, result.error_code) == (False, "invalid_action")
    assert "flying" in result.reason


def test_explicit_ability_overrides_the_skill_s_default_ability() -> None:
    # Perception defaults to wisdom (+1); an explicit charisma check
    # (charisma 9 -> -1) uses charisma instead, plus the perception
    # proficiency bonus: roll 20 -> modifier -1 + 2 -> total 21.
    seed = _seed_with_rolls([18, 10, 20])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    _give_skills(game, actor_id, SkillType.PERCEPTION)
    result = engine.resolve(
        game,
        combat,
        _check_proposal(actor_id, SkillType.PERCEPTION, AbilityType.CHARISMA),
        collector,
    )
    assert result.valid
    payload = _payload_of(collector, "ability_check_resolved")
    assert payload["modifier"] == 1
    assert payload["total"] == 21


def test_blinded_character_s_sight_tagged_check_auto_fails() -> None:
    # Perception is sight-tagged; blinded's auto_fail_checks_sight forces
    # success=False even with a passing total (rolled, like the R4 saves).
    seed = _seed_with_rolls([18, 10, 20])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    _give_skills(game, actor_id, SkillType.PERCEPTION)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.BLINDED)
    ).valid
    result = engine.resolve(
        game, combat, _check_proposal(actor_id, SkillType.PERCEPTION), collector
    )
    assert result.valid
    payload = _payload_of(collector, "ability_check_resolved")
    assert payload["roll"] == 20
    assert payload["total"] == 23
    assert payload["success"] is False


def test_blinded_character_s_tagless_check_rolls_normally() -> None:
    # Athletics has no sight tag: blinded does not auto-fail it (R4 ruling).
    seed = _seed_with_rolls([18, 10, 20])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    _give_skills(game, actor_id, SkillType.ATHLETICS)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.BLINDED)
    ).valid
    result = engine.resolve(
        game, combat, _check_proposal(actor_id, SkillType.ATHLETICS), collector
    )
    assert result.valid
    payload = _payload_of(collector, "ability_check_resolved")
    assert payload["roll"] == 20
    assert payload["success"] is True


def test_deafened_character_s_hearing_tagged_check_auto_fails() -> None:
    # Animal handling is hearing-tagged; deafened's auto_fail_checks_hearing
    # forces success=False regardless of the total.
    seed = _seed_with_rolls([18, 10, 20])
    game, engine, combat, collector, actor_id, _enemy_id = _action_setup(seed)
    _give_skills(game, actor_id, SkillType.ANIMAL_HANDLING)
    assert engine.apply_condition(
        game, combat, collector, actor_id, ActiveCondition(ConditionType.DEAFENED)
    ).valid
    result = engine.resolve(
        game, combat, _check_proposal(actor_id, SkillType.ANIMAL_HANDLING), collector
    )
    assert result.valid
    payload = _payload_of(collector, "ability_check_resolved")
    assert payload["roll"] == 20
    assert payload["success"] is False


# --- R6 Task 5: contests and grapple/shove/escape -----------------------------


def test_contest_higher_total_wins() -> None:
    seed = _seed_with_rolls([15, 3])
    resolver = CheckResolver(DiceRoller(seed=seed))
    result = resolver.contest(a_mod=3, b_mod=2)
    assert result.winner == "a"
    assert (result.a_roll, result.a_total) == (15, 18)
    assert (result.b_roll, result.b_total) == (3, 5)


def test_contest_tie_goes_to_the_defender() -> None:
    # Equal naturals and equal modifiers: the status quo (b) wins.
    seed = _seed_with_rolls([7, 7])
    resolver = CheckResolver(DiceRoller(seed=seed))
    result = resolver.contest(a_mod=2, b_mod=2)
    assert result.winner == "b"
    assert result.a_total == result.b_total


def test_contest_actions_are_registered_as_actions() -> None:
    assert ActionType.GRAPPLE.value == "grapple"
    assert ActionType.SHOVE.value == "shove"
    assert ActionType.ESCAPE.value == "escape"
    for member in (ActionType.GRAPPLE, ActionType.SHOVE, ActionType.ESCAPE):
        assert ACTION_CATEGORY[member] is ActionCategory.ACTION


def _grapple_setup(seed: int):
    """Fighter and goblin 5 ft apart on a bare board; the fighter acts first."""
    return _adjacent_setup(seed)


def test_grapple_without_a_board_is_unavailable() -> None:
    game, engine, combat, collector, actor_id, enemy_id = _action_setup(seed=3)
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.GRAPPLE, target_id=enemy_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")


def test_grapple_reject_matrix() -> None:
    seed = _seed_with_rolls([18, 10])
    game, engine, combat, collector, actor_id, _enemy_id = _grapple_setup(seed)

    # Missing target.
    missing = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.GRAPPLE
    )
    assert engine.resolve(game, combat, missing, collector).error_code == (
        "invalid_target"
    )
    # Unknown target.
    unknown = GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.GRAPPLE,
        target_id=CharacterId.generate(),
    )
    assert engine.resolve(game, combat, unknown, collector).error_code == (
        "invalid_target"
    )
    # Dead target.
    goblin = game.characters[game.opponents_of(actor_id)[0]]
    goblin.apply_damage(999)
    goblin.mark_dead()
    dead = GenericActionProposal(
        actor_id=actor_id,
        action_type=ActionType.GRAPPLE,
        target_id=goblin.id,
    )
    assert engine.resolve(game, combat, dead, collector).error_code == (
        "invalid_target"
    )



def test_grapple_rejects_allies_and_out_of_reach_targets() -> None:
    seed = _seed_with_rolls([18, 10])
    fighter = _fighter()
    ally = _fighter("Brix")
    goblin = _goblin()
    game = _game(fighter, ally, goblin)
    board = Board(width=10, height=10)
    spawns = Spawns(
        party=(Square(x=0, y=0), Square(x=0, y=1)), enemies=(Square(x=9, y=9),)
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

    ally_target = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.GRAPPLE, target_id=ally.id
    )
    assert engine.resolve(game, combat, ally_target, collector).error_code == (
        "invalid_target"
    )
    distant = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.GRAPPLE, target_id=goblin.id
    )
    assert engine.resolve(game, combat, distant, collector).error_code == (
        "out_of_range"
    )


def test_grappled_actor_cannot_grapple() -> None:
    # The fighter grapples the goblin; on the goblin's turn the grappled
    # goblin cannot start a grapple of its own.
    seed = _seed_with_rolls([18, 10, 15, 3])
    game, engine, combat, collector, actor_id, enemy_id = _grapple_setup(seed)
    fighter_proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.GRAPPLE, target_id=enemy_id
    )
    assert engine.resolve(game, combat, fighter_proposal, collector).valid
    engine.advance_turn(game, combat, collector)
    while combat.active_actor() != enemy_id:
        engine.advance_turn(game, combat, collector)
    grappled_proposal = GenericActionProposal(
        actor_id=enemy_id, action_type=ActionType.GRAPPLE, target_id=actor_id
    )
    result = engine.resolve(game, combat, grappled_proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")


def test_grapple_of_an_already_grappled_target_rejects() -> None:
    seed = _seed_with_rolls([18, 10])
    game, engine, combat, collector, actor_id, enemy_id = _grapple_setup(seed)
    game.characters[enemy_id].add_condition(
        ActiveCondition(type=ConditionType.GRAPPLED, source_id=actor_id)
    )
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.GRAPPLE, target_id=enemy_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")


def test_seeded_grapple_success_grapples_the_target() -> None:
    # Fighter STR 16 (+3, no Athletics proficiency) vs the goblin's best of
    # athletics (-1) / acrobatics (+2): 15+3=18 beats 3+2=5.
    seed = _seed_with_rolls([18, 10, 15, 3])
    game, engine, combat, collector, actor_id, enemy_id = _grapple_setup(seed)
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.GRAPPLE, target_id=enemy_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    goblin = game.characters[enemy_id]
    assert goblin.has_condition(ConditionType.GRAPPLED)
    condition = [
        c for c in goblin.conditions if c.type is ConditionType.GRAPPLED
    ][0]
    assert condition.source_id == actor_id
    types = [e.event_type for e in collector.drain()]
    assert types == ["grapple_contested", "grapple_resolved"]
    # The action is spent either way.
    assert combat.economy.action_taken is True


def test_seeded_grapple_failure_leaves_the_target_free() -> None:
    # Fighter +3 vs the goblin's best +2: the grapple fails when the
    # fighter's natural roll is strictly lower than the goblin's.
    seed = _seed_where(lambda r: r[2] < r[3], count=4)
    game, engine, combat, collector, actor_id, enemy_id = _grapple_setup(seed)
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.GRAPPLE, target_id=enemy_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    goblin = game.characters[enemy_id]
    assert not goblin.has_condition(ConditionType.GRAPPLED)
    types = [e.event_type for e in collector.drain()]
    assert "grapple_resolved" in types
    assert combat.economy.action_taken is True


def test_grappled_target_cannot_dash_and_has_no_speed_next_turn() -> None:
    seed = _seed_with_rolls([18, 10, 15, 3])
    game, engine, combat, collector, actor_id, enemy_id = _grapple_setup(seed)
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.GRAPPLE, target_id=enemy_id
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    engine.advance_turn(game, combat, collector)
    while combat.active_actor() != enemy_id:
        engine.advance_turn(game, combat, collector)
    dash = GenericActionProposal(
        actor_id=enemy_id, action_type=ActionType.DASH
    )
    result = engine.resolve(game, combat, dash, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")
    assert combat.economy.movement_budget_ft == 0


def test_seeded_shove_success_prones_the_target() -> None:
    seed = _seed_with_rolls([18, 10, 15, 3])
    game, engine, combat, collector, actor_id, enemy_id = _grapple_setup(seed)
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.SHOVE, target_id=enemy_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert game.characters[enemy_id].has_condition(ConditionType.PRONE)
    types = [e.event_type for e in collector.drain()]
    assert types == ["shove_contested", "shove_resolved"]


def test_shove_of_an_already_prone_target_rejects() -> None:
    seed = _seed_with_rolls([18, 10])
    game, engine, combat, collector, actor_id, enemy_id = _grapple_setup(seed)
    game.characters[enemy_id].add_condition(ActiveCondition(ConditionType.PRONE))
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.SHOVE, target_id=enemy_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")


def test_shove_failure_leaves_the_target_standing() -> None:
    seed = _seed_where(lambda r: r[2] < r[3], count=4)
    game, engine, combat, collector, actor_id, enemy_id = _grapple_setup(seed)
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.SHOVE, target_id=enemy_id
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert not game.characters[enemy_id].has_condition(ConditionType.PRONE)
    assert combat.economy.action_taken is True


def test_escape_without_a_grapple_rejects() -> None:
    seed = _seed_with_rolls([18, 10])
    game, engine, combat, collector, actor_id, _enemy_id = _grapple_setup(seed)
    proposal = GenericActionProposal(
        actor_id=actor_id, action_type=ActionType.ESCAPE
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")


def _goblin_turn_setup(seed: int):
    """Fighter and goblin 5 ft apart; the goblin acts (it is grappled)."""
    game, engine, combat, collector, fighter_id, goblin_id = _adjacent_setup(seed)
    if combat.active_actor() != goblin_id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(
            movement_budget_ft=game.characters[goblin_id].speed_ft
        )
    return game, engine, combat, collector, fighter_id, goblin_id


def test_seeded_escape_success_removes_the_grapple() -> None:
    # The grappled goblin's best check is acrobatics (+2); the grappler's
    # athletics is +3: escape succeeds when roll+2 > roll+3, i.e. the
    # goblin's natural beats the fighter's by more than 1.
    seed = _seed_where(lambda r: r[2] > r[3] + 1, count=4)
    game, engine, combat, collector, fighter_id, goblin_id = _goblin_turn_setup(seed)
    goblin = game.characters[goblin_id]
    goblin.add_condition(
        ActiveCondition(type=ConditionType.GRAPPLED, source_id=fighter_id)
    )
    proposal = GenericActionProposal(
        actor_id=goblin_id, action_type=ActionType.ESCAPE
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert not goblin.has_condition(ConditionType.GRAPPLED)
    types = [e.event_type for e in collector.drain()]
    assert "escape_contested" in types and "escape_resolved" in types
    removed = [
        e for e in collector.events if e.event_type == "condition_removed"
    ]
    assert any(
        e.payload["condition_type"] == "grappled"
        and e.payload["reason"] == "removed"
        for e in removed
    )


def test_seeded_escape_failure_keeps_the_grapple() -> None:
    # The grapple holds when the goblin's natural does not beat the
    # fighter's by more than 1 (a tie on totals goes to the grappler).
    seed = _seed_where(lambda r: r[2] <= r[3] + 1, count=4)
    game, engine, combat, collector, fighter_id, goblin_id = _goblin_turn_setup(seed)
    goblin = game.characters[goblin_id]
    goblin.add_condition(
        ActiveCondition(type=ConditionType.GRAPPLED, source_id=fighter_id)
    )
    proposal = GenericActionProposal(
        actor_id=goblin_id, action_type=ActionType.ESCAPE
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert goblin.has_condition(ConditionType.GRAPPLED)
    assert combat.economy.action_taken is True


# --- R7 Task 3: use_item widened (consume / equip) + unequip_armor ---


def _potion(quantity: int = 1) -> Item:
    return Item(
        item_id="potion",
        name="Healing Potion",
        quantity=quantity,
        category=ItemCategory.CONSUMABLE,
        healing=6,
        weight_lbs=0.5,
    )


def _chain_shirt() -> Item:
    return Item(
        item_id="chain",
        name="Chain Shirt",
        quantity=1,
        category=ItemCategory.ARMOR,
        armor_class=18,
        weight_lbs=20.0,
    )


def _scimitar_item() -> Item:
    return Item(
        item_id="scimitar",
        name="Scimitar",
        quantity=1,
        category=ItemCategory.WEAPON,
        weight_lbs=3.0,
        weapon=Weapon(
            weapon_id="scimitar",
            name="Scimitar",
            damage_die_count=1,
            damage_die_size=6,
            ability=AbilityType.DEXTERITY,
        ),
    )


def _trinket() -> Item:
    return Item(item_id="trinket", name="Brass Trinket", quantity=1)


def _item_setup(item: Item):
    """Fighter (holding `item`) first; returns the usual resolver fixture."""
    fighter = _fighter()
    fighter.inventory.items[item.item_id] = item
    goblin = _goblin()
    game = _game(fighter, goblin)
    engine, combat, collector = _start(DiceRoller(seed=3), game)
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()
    return game, engine, combat, collector, fighter, goblin


def _use(fighter_id: str, item_id: str) -> GenericActionProposal:
    return GenericActionProposal(
        actor_id=fighter_id, action_type=ActionType.USE_ITEM, item_id=item_id
    )


def test_use_item_consumes_a_potion_and_heals() -> None:
    game, engine, combat, collector, fighter, _goblin = _item_setup(_potion(quantity=2))
    fighter.apply_damage(5)  # hp 7 of 12: 7 + 6 clamps at 12

    result = engine.resolve(game, combat, _use(fighter.id, "potion"), collector)

    assert result.valid
    assert fighter.hit_points.current == 12
    assert fighter.inventory.items["potion"].quantity == 1
    types = [e.event_type for e in collector.drain()]
    assert "item_used" in types and "healing_applied" in types

    # Second use (next turn's action): the last dose is removed at 0.
    combat.economy.action_taken = False
    result = engine.resolve(game, combat, _use(fighter.id, "potion"), collector)
    assert result.valid
    assert "potion" not in fighter.inventory.items

    # Third use: nothing left to consume.
    combat.economy.action_taken = False
    result = engine.resolve(game, combat, _use(fighter.id, "potion"), collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")


def test_consumed_potion_records_detail_and_healing_amount() -> None:
    game, engine, combat, collector, fighter, _goblin = _item_setup(_potion())
    fighter.apply_damage(5)

    engine.resolve(game, combat, _use(fighter.id, "potion"), collector)

    used = [e for e in collector.events if e.event_type == "item_used"]
    assert used and used[0].payload.get("detail") == "consumed"
    healed = [e for e in collector.events if e.event_type == "healing_applied"]
    assert healed
    assert healed[0].payload["amount"] == 6
    assert healed[0].payload["hp_before"] == 7
    assert healed[0].payload["hp_after"] == 12


def test_use_item_swaps_the_equipped_weapon() -> None:
    game, engine, combat, collector, fighter, goblin = _item_setup(_scimitar_item())

    result = engine.resolve(game, combat, _use(fighter.id, "scimitar"), collector)

    assert result.valid
    assert fighter.equipped_weapon is not None
    assert fighter.equipped_weapon.weapon_id == "scimitar"
    used = [e for e in collector.events if e.event_type == "item_used"]
    assert used and used[0].payload.get("detail") == "equipped"

    # The swap is live for subsequent attacks (seeded): the dexterity-based
    # scimitar attacks with dex +1 +2 proficiency, not strength +3.
    engine.advance_turn(game, combat, collector)
    while combat.active_actor() != fighter.id:
        engine.advance_turn(game, combat, collector)
    attack = AttackProposal(actor_id=fighter.id, target_id=goblin.id)
    engine.resolve(game, combat, attack, collector)
    requested = [e for e in collector.events if e.event_type == "attack_requested"]
    assert requested and requested[0].payload["weapon_id"] == "scimitar"
    resolved = [e for e in collector.events if e.event_type == "attack_resolved"]
    assert resolved and resolved[0].payload["attack_bonus"] == 3


def test_use_item_equips_armor_and_changes_subsequent_attacks_ac() -> None:
    game, engine, combat, collector, fighter, goblin = _item_setup(_chain_shirt())

    result = engine.resolve(game, combat, _use(fighter.id, "chain"), collector)

    assert result.valid
    assert fighter.equipped_armor is not None
    assert fighter.equipped_armor.item_id == "chain"
    used = [e for e in collector.events if e.event_type == "item_used"]
    assert used and used[0].payload.get("detail") == "equipped"

    # Review Focus 5: the equipped armor changes only SUBSEQUENT attacks'
    # AC — the roll reads effective_ac at resolve time (18 + dex 1 = 19).
    engine.advance_turn(game, combat, collector)
    while combat.active_actor() != goblin.id:
        engine.advance_turn(game, combat, collector)
    attack = AttackProposal(actor_id=goblin.id, target_id=fighter.id)
    engine.resolve(game, combat, attack, collector)
    resolved = [e for e in collector.events if e.event_type == "attack_resolved"]
    assert resolved and resolved[0].payload["target_ac"] == 19


def test_use_item_armor_swap_replaces_the_slot_and_keeps_the_old_armor() -> None:
    # Ledger ruling: equipping armor over a worn piece replaces the slot;
    # the doffed piece stays carried. One item_used (equipped) is recorded;
    # no armor_unequipped is emitted for the replaced piece.
    leather = Item(
        item_id="leather",
        name="Leather Armor",
        quantity=1,
        category=ItemCategory.ARMOR,
        armor_class=12,
        weight_lbs=10.0,
    )
    game, engine, combat, collector, fighter, _goblin = _item_setup(leather)
    fighter.inventory.items["chain"] = _chain_shirt()
    fighter.equipped_armor = fighter.inventory.items["chain"]
    collector.drain()

    result = engine.resolve(game, combat, _use(fighter.id, "leather"), collector)

    assert result.valid
    assert fighter.equipped_armor is not None
    assert fighter.equipped_armor.item_id == "leather"
    # The doffed chain shirt is still carried.
    assert fighter.inventory.items["chain"].item_id == "chain"
    used = [e for e in collector.events if e.event_type == "item_used"]
    assert len(used) == 1 and used[0].payload.get("detail") == "equipped"
    assert not [e for e in collector.events if e.event_type == "armor_unequipped"]


def test_use_item_rejects_misc_and_unknown_items() -> None:
    game, engine, combat, collector, fighter, _goblin = _item_setup(_trinket())
    misc = engine.resolve(game, combat, _use(fighter.id, "trinket"), collector)
    assert (misc.valid, misc.error_code) == (False, "invalid_action")
    assert fighter.inventory.items["trinket"].quantity == 1

    unknown = engine.resolve(game, combat, _use(fighter.id, "ghost-sword"), collector)
    assert (unknown.valid, unknown.error_code) == (False, "invalid_action")


def test_unequip_armor_clears_the_slot_then_rejects_when_bare() -> None:
    game, engine, combat, collector, fighter, _goblin = _item_setup(_chain_shirt())
    fighter.equipped_armor = fighter.inventory.items["chain"]

    proposal = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.UNEQUIP_ARMOR
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert fighter.equipped_armor is None
    assert [e.event_type for e in collector.drain()] == ["armor_unequipped"]

    again = engine.resolve(game, combat, proposal, collector)
    assert (again.valid, again.error_code) == (False, "invalid_action")


def test_unequip_armor_is_free_after_the_action_is_spent() -> None:
    game, engine, combat, collector, fighter, _goblin = _item_setup(_chain_shirt())
    fighter.equipped_armor = fighter.inventory.items["chain"]
    combat.economy.action_taken = True

    proposal = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.UNEQUIP_ARMOR
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert fighter.equipped_armor is None


def test_unequip_armor_joins_the_action_type_table() -> None:
    assert ActionType.UNEQUIP_ARMOR.value == "unequip_armor"
    assert ACTION_CATEGORY[ActionType.UNEQUIP_ARMOR] is ActionCategory.FREE


# --- Task 3: shield slot routing ---


def _shield_item() -> Item:
    return Item(
        item_id="shield",
        name="Shield",
        quantity=1,
        category=ItemCategory.ARMOR,
        armor_class=2,
        armor_category=ArmorCategory.SHIELD,
        weight_lbs=6.0,
    )


def test_shield_don_fills_shield_slot() -> None:
    game, engine, combat, collector, fighter, _goblin = _item_setup(_shield_item())

    result = engine.resolve(game, combat, _use(fighter.id, "shield"), collector)

    assert result.valid
    assert fighter.equipped_shield is not None
    assert fighter.equipped_shield.item_id == "shield"
    assert fighter.equipped_armor is None
    used = [e for e in collector.events if e.event_type == "item_used"]
    assert used and used[0].payload.get("detail") == "equipped"


def test_unequip_doffs_armor_before_shield() -> None:
    game, engine, combat, collector, fighter, _goblin = _item_setup(_shield_item())
    fighter.inventory.items["chain"] = _chain_shirt()
    fighter.equipped_armor = fighter.inventory.items["chain"]
    fighter.equipped_shield = fighter.inventory.items["shield"]
    collector.drain()

    proposal = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.UNEQUIP_ARMOR
    )
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid
    assert fighter.equipped_armor is None
    assert fighter.equipped_shield is not None

    again = engine.resolve(game, combat, proposal, collector)
    assert again.valid
    assert fighter.equipped_shield is None


def test_heal_and_wake_is_the_engine_wake_up_block() -> None:
    # The shared helper: healing a 0-hp unconscious fighter pops the dying
    # tracker and removes unconscious with reason "removed" (R5 semantics).
    game, engine, combat, collector, fighter, _goblin = _item_setup(_potion())
    fighter.apply_damage(fighter.hit_points.maximum)
    fighter.add_condition(ActiveCondition(type=ConditionType.UNCONSCIOUS))
    combat.dying[fighter.id] = DeathSaveTracker()

    hp_before, hp_after = heal_and_wake(fighter, combat, collector, 6)

    assert (hp_before, hp_after) == (0, 6)
    assert fighter.id not in combat.dying
    assert not fighter.has_condition(ConditionType.UNCONSCIOUS)
    types = [e.event_type for e in collector.drain()]
    assert "healing_applied" in types
    removed = [e for e in collector.events if e.event_type == "condition_removed"]
    assert removed
    assert removed[0].payload["reason"] == "removed"


# --- Bridge Task 2: the grid-move resolver (MoveProposal, Moved) ---------------


def _move_scene(
    seed: int = 3, walls: tuple[Square, ...] = ()
) -> tuple[Game, CombatEngine, Combat, EventCollector, Character, Character]:
    """Fighter at (2,2), goblin at (3,2); the fighter is the active actor."""
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    board = Board(width=10, height=10, walls=frozenset(walls))
    spawns = Spawns(party=(Square(x=2, y=2),), enemies=(Square(x=3, y=2),))
    engine, combat, collector = _start(
        DiceRoller(seed=seed), game, board=board, spawns=spawns
    )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()  # discard the combat_started/initiative_rolled setup events
    return game, engine, combat, collector, fighter, goblin


def test_move_proposal_carries_only_intent() -> None:
    proposal = MoveProposal(actor_id=CharacterId.generate(), square=Square(3, 4))
    assert proposal.action_type is ActionType.MOVE
    assert proposal.square == Square(3, 4)


def test_move_updates_the_position_and_spends_movement() -> None:
    game, engine, combat, collector, fighter, _goblin = _move_scene()
    proposal = MoveProposal(actor_id=fighter.id, square=Square(5, 2))
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    assert combat.positions[fighter.id] == Square(5, 2)
    assert combat.economy.movement_used_ft == 15  # three squares straight: 15 ft
    assert "moved" in [event.event_type for event in collector.drain()]


def test_move_rejects_an_occupied_square() -> None:
    game, engine, combat, collector, fighter, goblin = _move_scene()
    proposal = MoveProposal(actor_id=fighter.id, square=Square(3, 2))
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")
    assert "occupied" in result.reason
    assert combat.positions[fighter.id] == Square(2, 2)  # no state change (§28)
    assert combat.economy.movement_used_ft == 0
    assert goblin.id in combat.positions


def test_move_rejects_off_board_and_wall_squares() -> None:
    game, engine, combat, collector, fighter, _goblin = _move_scene(
        walls=(Square(2, 7),)
    )
    off_board = engine.resolve(
        game, combat, MoveProposal(actor_id=fighter.id, square=Square(10, 2)), collector
    )
    assert (off_board.valid, off_board.error_code) == (False, "invalid_action")
    wall = engine.resolve(
        game, combat, MoveProposal(actor_id=fighter.id, square=Square(2, 7)), collector
    )
    assert (wall.valid, wall.error_code) == (False, "invalid_action")
    assert combat.positions[fighter.id] == Square(2, 2)


def test_move_rejects_when_movement_cannot_cover_the_distance() -> None:
    game, engine, combat, collector, fighter, _goblin = _move_scene()
    proposal = MoveProposal(actor_id=fighter.id, square=Square(9, 9))
    result = engine.resolve(game, combat, proposal, collector)
    assert (result.valid, result.error_code) == (False, "action_unavailable")
    assert combat.positions[fighter.id] == Square(2, 2)
    assert combat.economy.movement_used_ft == 0


def test_move_rejects_without_a_board() -> None:
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    engine, combat, collector = _start(DiceRoller(seed=3), game)
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()
    result = engine.resolve(
        game, combat, MoveProposal(actor_id=fighter.id, square=Square(1, 1)), collector
    )
    assert (result.valid, result.error_code) == (False, "invalid_action")
    assert "battle map" in result.reason


def test_move_rejects_when_the_actor_is_off_the_board() -> None:
    game, engine, combat, collector, fighter, _goblin = _move_scene()
    del combat.positions[fighter.id]
    result = engine.resolve(
        game, combat, MoveProposal(actor_id=fighter.id, square=Square(1, 1)), collector
    )
    assert (result.valid, result.error_code) == (False, "invalid_action")


def test_every_action_type_has_a_resolver() -> None:
    game = _game(_fighter(), _goblin())
    engine, _combat, _collector = _start(DiceRoller(seed=0), game)
    for member in ActionType:
        assert member in engine._resolvers, f"no resolver for {member}"


def test_move_honors_the_ruleset_diagonal_rule() -> None:
    """R2: the diagonal cost model is a ruleset parameter — a 5_5_5-configured
    game charges 5-5-5 diagonals (a (2,2)-offset move costs 10 ft, not 15)."""
    fighter = _fighter()
    goblin = _goblin()
    game = _game(fighter, goblin)
    spawns = Spawns(party=(Square(x=2, y=2),), enemies=(Square(x=3, y=2),))
    engine = CombatEngine(DiceRoller(seed=3), diagonal_rule="5_5_5")
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
        board=Board(width=10, height=10),
        spawns=spawns,
    )
    if combat.active_actor() != fighter.id:
        combat.entries.reverse()
        combat.turn_index = 0
        combat.economy = ActionEconomy(movement_budget_ft=fighter.speed_ft)
    collector.drain()
    result = engine.resolve(
        game, combat, MoveProposal(actor_id=fighter.id, square=Square(4, 4)), collector
    )
    assert result.valid, result.reason
    assert combat.economy.movement_used_ft == 10  # two 5_5_5 diagonals
