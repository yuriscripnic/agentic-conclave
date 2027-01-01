# tests/conformance/test_actions_conformance.py
"""R2/R3 action conformance: every action plays by the SRD 5.2 rules.

Every case is a rulebook play through the public entry points (resolvers,
CombatEngine) with seeded dice; golden values are transcribed from SRD 5.2
(CC-BY-4.0) — never echoed from the implementation.
"""

from __future__ import annotations


import pytest

from conformance._helpers import (
    fighter as _fighter,
)
from conformance._helpers import (
    goblin as _goblin,
)
from conformance._helpers import (
    load_srd_ruleset,
)
from conformance._helpers import (
    scene as _scene,
)
from conformance._helpers import (
    seed_after as _seed_after,
)
from conformance._helpers import (
    seed_with_rolls as _seed_with_rolls,
)
from conformance._helpers import (
    types as _types,
)
from conformance._helpers import (
    weapon as _weapon,
)
from domain.character.abilities import AbilityScores, AbilityType
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.inventory import Item, ItemCategory
from domain.character.vitals import HitPoints
from domain.combat.damage import apply_damage_and_drop
from domain.combat.state import (
    ActiveEffect,
    ReadiedActionState,
    ReadiedActionTrigger,
)
from domain.common.ids import CharacterId
from domain.rules.actions import (
    ACTION_CATEGORY,
    ActionCategory,
    ActionType,
    AttackProposal,
    BreathWeaponProposal,
    GenericActionProposal,
    MoveProposal,
    OpportunityAttackProposal,
    ReadiedAttackProposal,
    SpellCastProposal,
)
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.dice import DiceRoller
from domain.space.square import Square
from domain.world.game import Game


def _cleric() -> Character:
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


def _wizard() -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name="Wex",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=1,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=13,
            constitution=12,
            intelligence=16,
            wisdom=10,
            charisma=10,
        ),
        armor_class=11,
        speed_ft=30,
        hit_points=HitPoints(current=8, maximum=8),
        equipped_weapon=_weapon("shortsword", 6),
    )
    wizard.prepare_spells(["fire_bolt"], [])
    return wizard


# --- every ActionType resolves through its resolver with its event -----------


def _proposal_for(action_type: ActionType, game: Game, actor: Character):
    """A legal proposal for each action type in the default scene."""
    goblin = game.enemy_ids[0]
    ally = next((cid for cid in game.party_ids if cid != actor.id), None)
    if action_type is ActionType.ATTACK:
        return AttackProposal(actor_id=actor.id, target_id=goblin)
    if action_type is ActionType.OPPORTUNITY_ATTACK:
        return OpportunityAttackProposal(actor_id=actor.id, target_id=goblin)
    if action_type is ActionType.READIED_ATTACK:
        return ReadiedAttackProposal(actor_id=actor.id, target_id=goblin)
    if action_type is ActionType.BREATH_WEAPON:
        return BreathWeaponProposal(actor_id=actor.id, direction="e")
    if action_type is ActionType.CAST_SPELL:
        return SpellCastProposal(actor_id=actor.id, spell_id="fire_bolt", target_id=goblin)
    kwargs: dict[str, object] = {"actor_id": actor.id, "action_type": action_type}
    if action_type is ActionType.ABILITY_CHECK:
        kwargs |= {"ability": AbilityType.WISDOM, "dc": 10}
    elif action_type is ActionType.SAVING_THROW:
        kwargs |= {"ability": AbilityType.DEXTERITY, "dc": 10}
    elif action_type in (ActionType.HELP, ActionType.STABILIZE):
        kwargs |= {"target_id": ally}
    elif action_type in (ActionType.GRAPPLE, ActionType.SHOVE):
        kwargs |= {"target_id": goblin}
    elif action_type is ActionType.USE_ITEM:
        kwargs |= {"item_id": "potion"}
    elif action_type is ActionType.READY:
        kwargs |= {"trigger": "when the goblin moves"}
    return GenericActionProposal(**kwargs)  # type: ignore[arg-type]


#: action type -> the events its resolver records on a legal resolution.
EXPECTED_EVENTS: dict[ActionType, tuple[str, ...]] = {
    ActionType.ATTACK: ("attack_resolved",),
    ActionType.ABILITY_CHECK: ("ability_check_resolved",),
    ActionType.SAVING_THROW: ("saving_throw_resolved",),
    ActionType.DASH: ("dash_resolved",),
    ActionType.DODGE: ("dodge_resolved",),
    ActionType.DISENGAGE: ("disengage_resolved",),
    ActionType.HELP: ("help_resolved",),
    ActionType.HIDE: ("hide_attempted", "hide_resolved"),
    ActionType.READY: ("readied_action",),
    ActionType.SEARCH: ("search_requested", "search_resolved"),
    ActionType.USE_ITEM: ("item_used",),
    ActionType.STABILIZE: ("stabilize_requested", "stabilize_resolved"),
    ActionType.GRAPPLE: ("grapple_contested", "grapple_resolved"),
    ActionType.SHOVE: ("shove_contested", "shove_resolved"),
    ActionType.ESCAPE: ("escape_contested", "escape_resolved"),
    ActionType.UNEQUIP_ARMOR: ("armor_unequipped",),
    ActionType.CAST_SPELL: ("spell_cast",),
    ActionType.OPPORTUNITY_ATTACK: ("attack_resolved",),
    ActionType.READIED_ATTACK: ("attack_resolved",),
    ActionType.BREATH_WEAPON: ("breath_weapon_used",),
}


def _stabilize_scene():
    """A dying ally within reach (dropped through the shared R5 drop path)."""
    fighter = _fighter()
    ally = _cleric()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3, 3, 10]), fighter, ally, goblin, first=fighter
    )
    # Setup, not assertion: drop the ally through the same drop path every
    # damage source uses, so the fighter has someone to stabilize. Two
    # wounds of 6 keep the damage below the massive-damage threshold (12).
    ally.apply_damage(6)
    apply_damage_and_drop(game, combat, collector, ally, 6, dice=DiceRoller(seed=0))
    collector.drain()
    return game, engine, combat, collector, fighter


def _escape_scene():
    """The actor is grappled by the adjacent enemy (applied through the
    engine's public condition entry point)."""
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3, 15, 3]), fighter, goblin, first=fighter
    )
    applied = engine.apply_condition(
        game,
        combat,
        collector,
        fighter.id,
        ActiveCondition(type=ConditionType.GRAPPLED, source_id=goblin.id),
    )
    assert applied.valid
    return game, engine, combat, collector, fighter


def _cast_spell_scene():
    fighter = _fighter()
    wizard = _wizard()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3, 3, 12]),
        fighter,
        wizard,
        goblin,
        first=wizard,
        ruleset=load_srd_ruleset(),
    )
    return game, engine, combat, collector, wizard


def _breath_weapon_scene():
    """The fighter carries a dragons_breath effect on an open board."""
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3, 5]), fighter, goblin, first=fighter
    )
    combat.effects[fighter.id] = [
        ActiveEffect(
            spell_id="dragons_breath",
            caster_id=fighter.id,
            target_id=fighter.id,
            kind="dragons_breath",
            value=2,
            save_dc=13,
            concentration=True,
        )
    ]
    return game, engine, combat, collector, fighter


_SCENE_BUILDERS = {
    ActionType.STABILIZE: _stabilize_scene,
    ActionType.ESCAPE: _escape_scene,
    ActionType.CAST_SPELL: _cast_spell_scene,
    ActionType.BREATH_WEAPON: _breath_weapon_scene,
}


def _default_scene(action_type: ActionType):
    """The standard scene for an action type: its actor seated first."""
    if action_type in _SCENE_BUILDERS:
        return _SCENE_BUILDERS[action_type]()
    fighter = _fighter()
    goblin = _goblin()
    if action_type in (ActionType.HELP,):
        ally = _cleric()
        game, engine, combat, collector = _scene(
            _seed_with_rolls([15, 3, 3]), fighter, ally, goblin, first=fighter
        )
        return game, engine, combat, collector, fighter
    if action_type is ActionType.USE_ITEM:
        fighter.inventory.items["potion"] = Item(
            item_id="potion",
            name="Healing Potion",
            quantity=1,
            category=ItemCategory.CONSUMABLE,
            healing=6,
            weight_lbs=0.5,
        )
    elif action_type is ActionType.UNEQUIP_ARMOR:
        # SRD 5.2 armor table: chain shirt, AC 13, Dex cap +2.
        fighter.equipped_armor = Item(
            item_id="chain_shirt",
            name="Chain Shirt",
            quantity=1,
            category=ItemCategory.ARMOR,
            armor_class=13,
            dex_cap=2,
            weight_lbs=20.0,
        )
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]), fighter, goblin, first=fighter
    )
    return game, engine, combat, collector, fighter


@pytest.mark.parametrize(
    "action_type",
    [member for member in ActionType if member is not ActionType.MOVE],
    ids=lambda member: member.value,
)
def test_every_action_type_resolves_with_its_event(action_type: ActionType) -> None:
    """No dead enum members: every action type but MOVE resolves through a
    registered resolver and records its own event. MOVE also has a resolver
    (Bridge design §3) but is excluded here because the shared scene has no
    battle map — the grid-move domain tests (tests/domain/test_actions.py)
    pin its validation and its ``moved`` event."""
    game, engine, combat, collector, actor = _default_scene(action_type)
    proposal = _proposal_for(action_type, game, actor)
    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, f"{action_type.value} rejected: {result.reason}"
    types = _types(collector)
    for expected in EXPECTED_EVENTS[action_type]:
        assert expected in types, f"{action_type.value} recorded {types}"


# --- action economy across a round --------------------------------------------


def test_action_economy_across_a_round() -> None:
    """SRD 5.2, ch. 9 "Turns": one action and one bonus action per turn
    (a reaction exists but nothing in R3 spends it), refreshed at the
    actor's next turn; the round increments after everyone has acted."""
    # SRD 5.2 spells table: healing word, 1d4 + modifier, bonus action.
    cleric = _cleric()
    cleric.apply_damage(6)  # hp 6 of 12: something to heal
    cleric.prepare_spells([], ["healing_word"])
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3, 14])  # cleric first; attack natural 14
    game, engine, combat, collector = _scene(seed, cleric, goblin, first=cleric, ruleset=load_srd_ruleset())

    cast = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="healing_word",
        slot_level=1,
        target_id=cleric.id,
    )
    assert engine.resolve(game, combat, cast, collector).valid
    # The bonus action is spent; the main action is still available.
    assert combat.economy.bonus_action_taken is True
    assert combat.economy.action_taken is False
    assert cleric.hit_points.current > 6

    attack = AttackProposal(actor_id=cleric.id, target_id=goblin.id)
    assert engine.resolve(game, combat, attack, collector).valid
    assert combat.economy.action_taken is True

    # Both pools spent: a second bonus cast and a second attack are refused.
    again = SpellCastProposal(
        actor_id=cleric.id,
        spell_id="healing_word",
        slot_level=1,
        target_id=cleric.id,
    )
    assert engine.resolve(game, combat, again, collector).error_code == ("action_unavailable")
    assert engine.resolve(game, combat, attack, collector).error_code == ("action_unavailable")
    # No reaction trigger fired this round: the per-combatant reaction pool
    # lives on the Combat state and both combatants still have their reaction.
    assert combat.reaction_used == set()
    assert combat.can_take_reaction(cleric.id) is True
    assert combat.can_take_reaction(goblin.id) is True

    # A full cycle refreshes the pools and increments the round.
    engine.advance_turn(game, combat, collector)  # goblin's turn
    engine.advance_turn(game, combat, collector)  # back to the cleric
    assert combat.round_number == 2
    assert combat.active_actor() == cleric.id
    assert combat.economy.action_taken is False
    assert combat.economy.bonus_action_taken is False
    assert combat.economy.movement_budget_ft == cleric.speed_ft


def test_opportunity_attack_trigger_conformance() -> None:
    """SRD 5.2, ch. 9 Opportunity Attacks: "You can make an Opportunity
    Attack when a creature that you can see leaves your reach." and
    Disengage: "your movement doesn't provoke Opportunity Attacks." A move
    out of the goblin's 5 ft reach appends exactly one trigger for it; a
    Disengage first raises none."""
    seed = _seed_with_rolls([15, 3])

    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    assert combat.positions[fighter.id] == Square(0, 0)
    assert combat.positions[goblin.id] == Square(1, 0)
    result = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=fighter.id, square=Square(0, 2)),
        collector,
    )
    assert result.valid, result.reason
    assert len(combat.pending_reactions) == 1
    trigger = combat.pending_reactions[0]
    assert (trigger.mover_id, trigger.enemy_id) == (fighter.id, goblin.id)
    assert (trigger.from_square, trigger.to_square) == (
        Square(0, 0),
        Square(0, 2),
    )
    assert "opportunity_attack_triggered" in _types(collector)

    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    disengage = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.DISENGAGE
    )
    assert engine.resolve(game, combat, disengage, collector).valid
    result = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=fighter.id, square=Square(0, 2)),
        collector,
    )
    assert result.valid, result.reason
    assert combat.pending_reactions == []
    assert "opportunity_attack_triggered" not in _types(collector)


# --- the nine inert actions, one seeded case per SRD effect --------------------


def test_dash_doubles_speed() -> None:
    """SRD 5.2, ch. 9 Dash: "your speed is doubled for the current turn" —
    the movement budget gains one speed, and only until the next turn."""
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]), fighter, goblin, first=fighter
    )
    proposal = GenericActionProposal(actor_id=fighter.id, action_type=ActionType.DASH)
    assert engine.resolve(game, combat, proposal, collector).valid
    assert combat.economy.movement_budget_ft == 60  # 30 speed, dashed once
    assert "dash_resolved" in _types(collector)
    engine.advance_turn(game, combat, collector)
    engine.advance_turn(game, combat, collector)  # the fighter's next turn
    assert combat.economy.movement_budget_ft == 30  # the dash does not carry


def test_disengage_prevents_opportunity_attacks() -> None:
    """SRD 5.2, ch. 9 Disengage: "your movement doesn't provoke opportunity
    attacks for the rest of the current turn." The engine pins the shipped
    mark: set on resolve, held through the round, cleared at the actor's
    next turn start. (Opportunity-attack triggers themselves are not
    implemented — no reaction machinery in R3 — so the mark's lifecycle is
    the observable conformance surface.)"""
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]), fighter, goblin, first=fighter
    )
    proposal = GenericActionProposal(actor_id=fighter.id, action_type=ActionType.DISENGAGE)
    assert engine.resolve(game, combat, proposal, collector).valid
    assert fighter.id in combat.disengaging
    assert "disengage_resolved" in _types(collector)
    engine.advance_turn(game, combat, collector)  # the goblin's turn
    assert fighter.id in combat.disengaging  # held through the round
    engine.advance_turn(game, combat, collector)  # the fighter's next turn
    assert fighter.id not in combat.disengaging


def test_dodge_grants_disadvantage_to_attackers() -> None:
    """SRD 5.2, ch. 9 Dodge: "attack rolls against you can't hit you with
    advantage... attackers have disadvantage." Same seed with and without
    the dodge: a natural 20 crits normally and misses under disadvantage."""
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3, 20, 1])  # init, then the goblin's pair

    # Without the dodge the natural 20 is a critical hit.
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    engine.advance_turn(game, combat, collector)  # the goblin attacks
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=fighter.id),
        collector,
    ).valid
    resolved = [e for e in collector.events if e.event_type == "attack_resolved"][-1]
    assert resolved.payload["roll"] == 20
    assert resolved.payload["critical"] is True

    # With the dodge the same dice roll 20 and 1: disadvantage keeps the 1.
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(actor_id=fighter.id, action_type=ActionType.DODGE),
        collector,
    ).valid
    assert fighter.id in combat.dodging
    engine.advance_turn(game, combat, collector)
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=fighter.id),
        collector,
    ).valid
    resolved = [e for e in collector.events if e.event_type == "attack_resolved"][-1]
    assert resolved.payload["roll"] == 1
    assert resolved.payload["hit"] is False


def test_hide_vs_passive_perception() -> None:
    """SRD 5.2, ch. 9 Hide: a Dexterity (Stealth) check against a perceptive
    observer — the engine's DC is 10 + the best observer's Perception
    modifier (passive Perception's 10 + modifier). The same natural 8
    (Stealth +1 = 9) hides from a Wisdom 8 observer (DC 9) and fails
    against a Wisdom 18 observer (DC 14)."""
    seed = _seed_with_rolls([15, 3, 8])  # init, then the hide check

    fighter = _fighter()
    goblin = _goblin(wisdom=8)  # Perception modifier -1 -> DC 9
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(actor_id=fighter.id, action_type=ActionType.HIDE),
        collector,
    ).valid
    resolved = [e for e in collector.events if e.event_type == "hide_resolved"][-1]
    assert resolved.payload["hidden"] is True
    assert fighter.id in combat.hidden

    fighter = _fighter()
    goblin = _goblin(wisdom=18)  # Perception modifier +4 -> DC 14
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(actor_id=fighter.id, action_type=ActionType.HIDE),
        collector,
    ).valid
    resolved = [e for e in collector.events if e.event_type == "hide_resolved"][-1]
    assert resolved.payload["hidden"] is False
    assert fighter.id not in combat.hidden


def test_ready_holds() -> None:
    """SRD 5.2, ch. 9 Ready: "decide what perceivable circumstance will
    trigger your reaction" — the readied trigger holds through the round
    and is cleared when the actor's next turn starts."""
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]), fighter, goblin, first=fighter
    )
    proposal = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="when the goblin moves",
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert combat.readied[fighter.id] == ReadiedActionState(
        trigger="when the goblin moves", response=""
    )
    assert "readied_action" in _types(collector)
    engine.advance_turn(game, combat, collector)  # the goblin's turn
    assert combat.readied[fighter.id] == ReadiedActionState(
        trigger="when the goblin moves", response=""
    )  # still held
    engine.advance_turn(game, combat, collector)  # the fighter's next turn
    assert fighter.id not in combat.readied


def test_readied_attack_conformance() -> None:
    """SRD 5.2, ch. 9 Ready: a readied attack is taken as a reaction when
    its trigger occurs. A fighter readies an attack for a hostile entering
    reach; the goblin steps into reach, raising the trigger, and resolving
    the readied attack spends the reaction (one attack) and consumes the
    readied mark."""
    seed = _seed_with_rolls([15, 3, 15])  # initiative, then a hitting attack
    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    combat.positions[goblin.id] = Square(3, 0)  # starts 15 ft away
    ready = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.READY,
        trigger="hostile_enters_reach",
    )
    assert engine.resolve(game, combat, ready, collector).valid
    assert combat.readied[fighter.id] == ReadiedActionState(
        trigger="hostile_enters_reach", response="weapon_attack"
    )
    engine.advance_turn(game, combat, collector)  # goblin's turn
    move = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(1, 0)),
        collector,
    )
    assert move.valid, move.reason
    assert len(combat.pending_reactions) == 1
    trigger = combat.pending_reactions[0]
    assert isinstance(trigger, ReadiedActionTrigger)
    assert (trigger.actor_id, trigger.trigger, trigger.target_id) == (
        fighter.id,
        "hostile_enters_reach",
        goblin.id,
    )
    assert "readied_action_triggered" in _types(collector)

    result = engine.resolve(
        game,
        combat,
        ReadiedAttackProposal(actor_id=fighter.id, target_id=goblin.id),
        collector,
    )
    assert result.valid, result.reason
    assert combat.can_take_reaction(fighter.id) is False
    assert fighter.id not in combat.readied
    resolved = [
        event
        for event in collector.events
        if event.event_type == "attack_resolved"
    ][-1]
    assert resolved.payload["hit"] is True


def test_reach_weapon_opportunity_attack_conformance() -> None:
    """SRD 5.2 Reach: a reach weapon (glaive, 10 ft) extends the opportunity
    attack trigger: a creature moving from 5 ft to 10 ft stays within reach
    and provokes nothing, while moving from 5 ft to 15 ft leaves reach and
    raises exactly one trigger."""
    ruleset = load_srd_ruleset()
    reach_rows = {
        weapon_id: ruleset.weapon(weapon_id).reach_ft
        for weapon_id in ("glaive", "halberd", "pike", "whip")
    }
    assert reach_rows == {
        "glaive": 10,
        "halberd": 10,
        "pike": 10,
        "whip": 10,
    }

    # The goblin moves from 5 ft to 10 ft from the glaive-wielding fighter:
    # still inside the 10 ft reach, so no opportunity attack is triggered.
    seed = _seed_with_rolls([15, 3])
    fighter = _fighter(weapon=ruleset.weapon("glaive"))
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        seed, fighter, goblin, first=goblin, ruleset=ruleset
    )
    assert combat.positions[fighter.id] == Square(0, 0)
    assert combat.positions[goblin.id] == Square(1, 0)
    within = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(2, 0)),
        collector,
    )
    assert within.valid, within.reason
    assert combat.pending_reactions == []
    assert "opportunity_attack_triggered" not in _types(collector)

    # A move from 5 ft to 15 ft leaves the glaive's 10 ft reach and provokes.
    fighter = _fighter(weapon=ruleset.weapon("glaive"))
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        seed, fighter, goblin, first=goblin, ruleset=ruleset
    )
    away = engine.resolve(
        game,
        combat,
        MoveProposal(actor_id=goblin.id, square=Square(3, 0)),
        collector,
    )
    assert away.valid, away.reason
    assert len(combat.pending_reactions) == 1
    trigger = combat.pending_reactions[0]
    assert (trigger.mover_id, trigger.enemy_id) == (goblin.id, fighter.id)
    assert (trigger.from_square, trigger.to_square) == (
        Square(1, 0),
        Square(3, 0),
    )
    assert "opportunity_attack_triggered" in _types(collector)


def test_search() -> None:
    """SRD 5.2, ch. 9 Search: a Wisdom (Perception or Investigation) check —
    the engine rolls Wisdom plus the character's modifier."""
    fighter = _fighter()  # Wisdom 12 -> +1
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3, 11]), fighter, goblin, first=fighter
    )
    proposal = GenericActionProposal(actor_id=fighter.id, action_type=ActionType.SEARCH)
    assert engine.resolve(game, combat, proposal, collector).valid
    resolved = [e for e in collector.events if e.event_type == "search_resolved"][-1]
    assert resolved.payload["roll"] == 11
    assert resolved.payload["modifier"] == 1
    assert resolved.payload["total"] == 12


def test_use_item_consumes_a_potion() -> None:
    """SRD 5.2, ch. 9 Use an Object + ch. 5 healing potions: drinking a
    potion spends an action, restores hit points, and consumes the dose."""
    fighter = _fighter()
    fighter.apply_damage(6)  # hp 6 of 12
    fighter.inventory.items["potion"] = Item(
        item_id="potion",
        name="Healing Potion",
        quantity=1,
        category=ItemCategory.CONSUMABLE,
        healing=6,
        weight_lbs=0.5,
    )
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3]), fighter, goblin, first=fighter
    )
    proposal = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.USE_ITEM, item_id="potion"
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    assert fighter.hit_points.current == 12  # 6 + 6, clamped at maximum
    assert "potion" not in fighter.inventory.items  # the dose is consumed
    used = [e for e in collector.events if e.event_type == "item_used"][-1]
    assert used.payload["detail"] == "consumed"
    healed = [e for e in collector.events if e.event_type == "healing_applied"][-1]
    assert healed.payload["amount"] == 6


def test_help_grants_advantage() -> None:
    """SRD 5.2, ch. 9 Help: "the target's next ability check... has
    advantage" — and the benefit is claimed once (R6 spec §3)."""
    fighter = _fighter()
    cleric = _cleric()  # Wisdom 16 -> +3
    goblin = _goblin()
    # init x3 (unpinned), then the helped check's advantage pair [8, 12],
    # then the second (unhelped) check's natural 8.
    seed = _seed_after(3, [8, 12, 8])
    game, engine, combat, collector = _scene(seed, fighter, cleric, goblin, first=fighter)
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id, action_type=ActionType.HELP, target_id=cleric.id
        ),
        collector,
    ).valid
    assert combat.helped[cleric.id] == fighter.id
    assert "help_resolved" in _types(collector)

    # The cleric's turn: the check rolls advantage (8, 12 -> 12) + 3 = 15,
    # a success the plain 8 would not have earned.
    engine.advance_turn(game, combat, collector)  # the fighter's turn ends
    assert combat.active_actor() == cleric.id
    check = GenericActionProposal(
        actor_id=cleric.id,
        action_type=ActionType.ABILITY_CHECK,
        ability=AbilityType.WISDOM,
        dc=15,
    )
    assert engine.resolve(game, combat, check, collector).valid
    resolved = [e for e in collector.events if e.event_type == "ability_check_resolved"][-1]
    assert resolved.payload["success"] is True

    # The benefit was claimed: the cleric's next check rolls plain d20 + 3.
    engine.advance_turn(game, combat, collector)  # the goblin's turn
    engine.advance_turn(game, combat, collector)  # the fighter's next turn
    engine.advance_turn(game, combat, collector)  # the cleric's next turn
    assert combat.active_actor() == cleric.id
    assert engine.resolve(game, combat, check, collector).valid
    resolved = [e for e in collector.events if e.event_type == "ability_check_resolved"][-1]
    assert resolved.payload["roll"] == 8
    assert resolved.payload["total"] == 11
    assert resolved.payload["success"] is False


def test_ability_check() -> None:
    """SRD 5.2, ch. 7 Ability Checks: d20 + ability modifier against the
    DC; meet or beat it."""
    fighter = _fighter()  # Wisdom 12 -> +1
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        _seed_with_rolls([15, 3, 9]), fighter, goblin, first=fighter
    )
    proposal = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.ABILITY_CHECK,
        ability=AbilityType.WISDOM,
        dc=10,
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    resolved = [e for e in collector.events if e.event_type == "ability_check_resolved"][-1]
    assert resolved.payload["roll"] == 9
    assert resolved.payload["modifier"] == 1
    assert resolved.payload["total"] == 10
    assert resolved.payload["dc"] == 10
    assert resolved.payload["success"] is True  # meet or beat


# --- documented deviations, pinned (R10 spec §3) -------------------------------


def test_thunderwave_deviation_pins() -> None:
    """Thunderwave's shipped deviations, asserted where they live:
    - "creatures of your choice" resolves to EVERYONE BUT THE CASTER — the
      cleric ally in the cube is not spared (deterministic engine; choosing
      targets is the proposing agent's concern, R9 Task 6);
    - each creature in the area rolls its own save and its own damage
      (per-creature independent damage rolls);
    - the push rider is UNIMPLEMENTED — nobody moves;
    - with no target/origin the cube anchors the caster's square and grows
      east and south (the grid file pins the geometry)."""
    wizard = _wizard()
    wizard.prepare_spells(["fire_bolt"], ["thunderwave"])
    cleric = _cleric()
    goblin = _goblin()
    # init x3 (unpinned); then per affected creature (roster order: the
    # cleric, then the goblin): a Constitution save and an independent 2d8
    # roll each. The seed picks failed saves and two DIFFERENT damage sums;
    # the golden damage amounts are rolled here, from the seed, and the
    # resolver must produce exactly them.
    seed = 0
    for candidate in range(200_000):
        roller = DiceRoller(seed=candidate)
        for _ in range(3):
            roller.roll_d20()
        cleric_save = roller.roll_d20().natural
        cleric_damage = roller.roll(2, 8).total
        goblin_save = roller.roll_d20().natural
        goblin_damage = roller.roll(2, 8).total
        if (
            cleric_save < 13  # dex +0: fails DC 13
            and goblin_save + 2 < 13  # dex +2: fails DC 13
            and cleric_damage != goblin_damage
        ):
            seed = candidate
            break
    else:
        pytest.fail("no seed with failed saves and differing damage")
    game, engine, combat, collector = _scene(
        seed, wizard, cleric, goblin, first=wizard, ruleset=load_srd_ruleset()
    )
    positions_before = dict(combat.positions)
    hp_before = {cid: game.characters[cid].hit_points.current for cid in combat.positions}

    proposal = SpellCastProposal(actor_id=wizard.id, spell_id="thunderwave", slot_level=1)
    assert engine.resolve(game, combat, proposal, collector).valid

    saves = [e.payload for e in collector.events if e.event_type == "spell_save_resolved"]
    # SRD 5.2 thunderwave: Constitution save vs the caster's spell DC —
    # 8 + Intelligence modifier (+3) + proficiency (+2) = 13.
    assert [s["dc"] for s in saves] == [13, 13]
    assert [s["success"] for s in saves] == [False, False]
    damages = [e.payload for e in collector.events if e.event_type == "damage_applied"]
    # SRD 5.2 thunderwave: 2d8 thunder damage, rolled per creature — the
    # amounts are the seed's own rolls, so matching them proves the
    # resolver rolled each creature's damage independently.
    assert [d["amount"] for d in damages] == [cleric_damage, goblin_damage]
    assert {d["character_id"] for d in damages} == {str(cleric.id), str(goblin.id)}

    # Deviation: the ally took the hit (everyone-but-caster); the caster
    # did not.
    assert cleric.hit_points.current < hp_before[cleric.id]
    assert wizard.hit_points.current == hp_before[wizard.id]
    # Deviation: the push rider is unimplemented — nobody moved.
    assert combat.positions == positions_before
    # The slot was spent.
    assert wizard.spell_slots_used[0] == 1
