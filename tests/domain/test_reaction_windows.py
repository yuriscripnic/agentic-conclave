"""Suspended reaction windows: shield/counterspell pause and resume (Task 4)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from domain.character.abilities import AbilityScores
from domain.character.character import Character, CharacterClass, CharacterType
from domain.character.vitals import HitPoints
from domain.character.weapon import Weapon
from domain.combat.engine import CombatEngine
from domain.combat.state import (
    SuspendedSpellCast,
    SuspendedWeaponAttack,
)
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.rules.actions.base import (
    ActionEconomy,
    ActionType,
    AttackProposal,
    GenericActionProposal,
    MoveProposal,
    SpellCastProposal,
)
from domain.rules.actions.reaction import build_reaction_proposal
from domain.rules.dice import DiceRoller
from domain.space.square import Square
from domain.world.game import Game
from infrastructure.rules.loader import load_ruleset

DATA = Path("data/rules/dnd5e-srd-5.2")


@pytest.fixture(scope="module")
def ruleset():
    return load_ruleset(DATA)


def _wizard(
    name: str = "Wex",
    prepared: tuple[str, ...] = ("shield",),
    level: int = 1,
) -> Character:
    wizard = Character(
        id=CharacterId.generate(),
        name=name,
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.WIZARD,
        level=level,
        ability_scores=AbilityScores(
            strength=8,
            dexterity=13,
            constitution=12,
            intelligence=16,
            wisdom=10,
            charisma=10,
        ),
        armor_class=12,
        speed_ft=30,
        hit_points=HitPoints(current=10, maximum=10),
    )
    wizard.prepare_spells(cantrips=("fire_bolt",), prepared=prepared)
    return wizard


def _enemy(character: Character) -> Character:
    character.character_type = CharacterType.MONSTER
    return character


def _fighter(name: str = "Arin", level: int = 1) -> Character:
    return Character(
        id=CharacterId.generate(),
        name=name,
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=CharacterClass.FIGHTER,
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
        equipped_weapon=Weapon(
            weapon_id="longsword",
            name="Longsword",
            damage_die_count=1,
            damage_die_size=8,
            range_ft=5,
        ),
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
        equipped_weapon=Weapon(
            weapon_id="scimitar",
            name="Scimitar",
            damage_die_count=1,
            damage_die_size=6,
            range_ft=5,
        ),
    )


def _game(*members: Character) -> Game:
    game = Game(
        game_id=GameId.generate(),
        campaign_id=CampaignId.generate(),
        campaign_name="Reaction Windows",
        seed=1,
    )
    for member in members:
        if member.character_type is CharacterType.MONSTER:
            game.add_enemy(member)
        else:
            game.add_party_member(member)
    return game


def _scene(
    ruleset,
    seed: int,
    *members: Character,
    order: Sequence[CharacterId] | None = None,
):
    game = _game(*members)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
    )
    if order is not None:
        entries = {entry.character_id: entry for entry in combat.entries}
        combat.entries = [entries[character_id] for character_id in order]
        combat.turn_index = 0
        combat.economy = ActionEconomy(
            movement_budget_ft=game.characters[order[0]].speed_ft
        )
    collector.drain()
    return game, engine, combat, collector


def _seed_after_init(prefix: int, rolls: list[int]) -> int:
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        for _ in range(prefix):
            roller.roll_d20()
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested post-initiative rolls")


def _payloads(collector: EventCollector, event_type: str) -> list[dict]:
    return [event.payload for event in collector.events if event.event_type == event_type]


def _shield_window(ruleset, seed: int):
    wizard = _wizard(prepared=("shield",))
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        ruleset, seed, wizard, goblin, order=[goblin.id, wizard.id]
    )
    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    )
    assert result.valid, result.reason
    assert isinstance(combat.suspended_resolution, SuspendedWeaponAttack)
    return wizard, goblin, game, engine, combat, collector


def test_suspended_weapon_attack_rejects_other_actions_until_answered(
    ruleset,
) -> None:
    seed = _seed_after_init(2, [13])
    wizard, goblin, game, engine, combat, collector = _shield_window(ruleset, seed)
    trigger = combat.pending_reactions[0]
    dodge = GenericActionProposal(actor_id=goblin.id, action_type=ActionType.DODGE)
    blocked = engine.validate(game, combat, dodge)
    assert (blocked.valid, blocked.error_code) == (False, "reaction_pending")
    blocked_resolve = engine.resolve(game, combat, dodge, collector)
    assert (blocked_resolve.valid, blocked_resolve.error_code) == (
        False,
        "reaction_pending",
    )
    assert combat.suspended_resolution is not None
    assert combat.pending_reactions == [trigger]
    assert combat.can_take_reaction(wizard.id) is True
    move = MoveProposal(actor_id=goblin.id, square=Square(2, 0))
    assert engine.validate(game, combat, move).error_code == "reaction_pending"
    # The reaction proposal itself is allowed while suspended.
    proposal = build_reaction_proposal(trigger, ruleset)
    assert engine.validate(game, combat, proposal).valid
    answer = engine.answer_reaction(
        game, combat, trigger, collector, take=True, proposal=proposal
    )
    assert answer.valid, answer.reason
    assert combat.suspended_resolution is None
    assert combat.pending_reactions == []
    # After the answer normal validation resumes; the goblin's action is spent.
    after = engine.validate(game, combat, dodge)
    assert (after.valid, after.error_code) == (False, "action_unavailable")


def test_suspended_weapon_attack_resumes_without_rerolling_d20(ruleset) -> None:
    seed = _seed_after_init(2, [13, 2])  # attack roll 13; the next d20 would be 2
    wizard, goblin, game, engine, combat, collector = _shield_window(ruleset, seed)
    assert _payloads(collector, "attack_resolved") == []
    trigger = combat.pending_reactions[0]
    answer = engine.answer_reaction(
        game,
        combat,
        trigger,
        collector,
        take=True,
        proposal=build_reaction_proposal(trigger, ruleset),
    )
    assert answer.valid, answer.reason
    resolved = _payloads(collector, "attack_resolved")
    assert len(resolved) == 1
    assert resolved[0]["roll"] == 13
    assert resolved[0]["total"] == 14
    assert resolved[0]["target_ac"] == 17
    assert resolved[0]["hit"] is False
    # The reaction window consumed no dice: the stream is still right after the
    # original attack d20 (two initiative rolls + one attack roll).
    mirror = DiceRoller(seed=seed)
    for _ in range(3):
        mirror.roll_d20()
    assert engine._dice.roll_d20().natural == mirror.roll_d20().natural  # noqa: SLF001


def test_extra_attack_repeats_resume_after_shield_window(ruleset) -> None:
    fighter = _fighter("Arin", level=5)
    wizard = _enemy(_wizard("Shielded", prepared=("shield",)))
    # Two initiative rolls, first attack 8 (hits AC 12, misses AC 17), repeat 15.
    seed = _seed_after_init(2, [8, 15])
    game, engine, combat, collector = _scene(
        ruleset, seed, fighter, wizard, order=[fighter.id, wizard.id]
    )
    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=wizard.id),
        collector,
    )
    assert result.valid, result.reason
    suspension = combat.suspended_resolution
    assert isinstance(suspension, SuspendedWeaponAttack)
    assert suspension.attacks_remaining == 1
    assert combat.economy.action_taken is True
    assert _payloads(collector, "attack_resolved") == []

    trigger = combat.pending_reactions[0]
    answer = engine.answer_reaction(
        game,
        combat,
        trigger,
        collector,
        take=True,
        proposal=build_reaction_proposal(trigger, ruleset),
    )
    assert answer.valid, answer.reason
    assert combat.suspended_resolution is None
    resolved = _payloads(collector, "attack_resolved")
    assert len(resolved) == 2
    first, second = resolved
    assert (first["roll"], first["target_ac"], first["hit"]) == (8, 17, False)
    assert (second["roll"], second["target_ac"], second["hit"]) == (15, 17, True)
    damage = _payloads(collector, "damage_applied")
    assert len(damage) == 1
    assert damage[0]["character_id"] == str(wizard.id)
    assert wizard.hit_points.current < wizard.hit_points.maximum


def test_advance_turn_is_noop_while_suspended(ruleset) -> None:
    seed = _seed_after_init(2, [13])
    wizard, goblin, game, engine, combat, collector = _shield_window(ruleset, seed)
    suspension = combat.suspended_resolution
    pending = list(combat.pending_reactions)
    event_count = len(collector.events)
    assert combat.active_actor() == goblin.id
    engine.advance_turn(game, combat, collector)
    assert combat.active_actor() == goblin.id
    assert combat.turn_index == 0
    assert combat.round_number == 1
    assert combat.economy.action_taken is True
    assert combat.pending_reactions == pending
    assert combat.suspended_resolution is suspension
    assert combat.can_take_reaction(wizard.id) is True
    assert len(collector.events) == event_count


def test_counterspell_failure_clears_suspension_and_remaining_triggers(
    ruleset,
) -> None:
    caster = _wizard("Caster", prepared=("magic_missile",), level=5)
    first = _enemy(_wizard("Counter One", prepared=("counterspell",), level=5))
    second = _enemy(_wizard("Counter Two", prepared=("counterspell",), level=5))
    goblin = _goblin("Target", hp=30)
    seed = _seed_after_init(4, [5])  # first counterspeller's Con save fails
    game, engine, combat, collector = _scene(
        ruleset,
        seed,
        caster,
        first,
        second,
        goblin,
        order=[caster.id, first.id, second.id, goblin.id],
    )
    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=caster.id,
            spell_id="magic_missile",
            slot_level=1,
            target_id=goblin.id,
        ),
        collector,
    ).valid
    suspension = combat.suspended_resolution
    assert isinstance(suspension, SuspendedSpellCast)
    assert suspension.phase == "counterspell"
    assert [trigger.actor_id for trigger in combat.pending_reactions] == [
        first.id,
        second.id,
    ]
    first_trigger, second_trigger = combat.pending_reactions
    assert suspension.triggers == (first_trigger, second_trigger)

    answer = engine.answer_reaction(
        game,
        combat,
        first_trigger,
        collector,
        take=True,
        proposal=build_reaction_proposal(first_trigger, ruleset),
    )
    assert answer.valid, answer.reason
    assert combat.suspended_resolution is None
    assert combat.pending_reactions == []
    assert combat.can_take_reaction(second.id) is True
    assert second.spell_slots_used == (0,) * 9
    assert caster.spell_slots_used == (0,) * 9
    assert combat.economy.action_taken is True
    assert _payloads(collector, "spell_countered") == [
        {
            "caster_id": str(caster.id),
            "spell_id": "magic_missile",
            "counterspeller_id": str(first.id),
        }
    ]
    assert _payloads(collector, "damage_applied") == []
    assert goblin.hit_points.current == 30


def test_multiple_counterspellers_answered_in_initiative_order(ruleset) -> None:
    caster = _wizard("Caster", prepared=("magic_missile",), level=5)
    counter_a = _enemy(_wizard("Counter A", prepared=("counterspell",), level=5))
    counter_b = _enemy(_wizard("Counter B", prepared=("counterspell",), level=5))
    goblin = _goblin("Target", hp=30)
    # Initiative order is caster -> counter_b -> counter_a -> goblin; the first
    # counterspell's save succeeds (18), the second's fails (5).
    seed = _seed_after_init(4, [18, 5])
    game, engine, combat, collector = _scene(
        ruleset,
        seed,
        caster,
        counter_a,
        counter_b,
        goblin,
        order=[caster.id, counter_b.id, counter_a.id, goblin.id],
    )
    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=caster.id,
            spell_id="magic_missile",
            slot_level=1,
            target_id=goblin.id,
        ),
        collector,
    ).valid
    assert isinstance(combat.suspended_resolution, SuspendedSpellCast)
    assert [trigger.actor_id for trigger in combat.pending_reactions] == [
        counter_b.id,
        counter_a.id,
    ]
    first_trigger = combat.pending_reactions[0]
    second_trigger = combat.pending_reactions[1]

    first_answer = engine.answer_reaction(
        game,
        combat,
        first_trigger,
        collector,
        take=True,
        proposal=build_reaction_proposal(first_trigger, ruleset),
    )
    assert first_answer.valid, first_answer.reason
    # The made save leaves the cast suspended for the next counterspeller.
    assert isinstance(combat.suspended_resolution, SuspendedSpellCast)
    assert combat.pending_reactions == [second_trigger]
    assert caster.spell_slots_used == (0,) * 9
    assert counter_b.id in combat.reaction_used
    assert counter_b.spell_slots_used[2] == 1
    assert goblin.hit_points.current == 30
    assert _payloads(collector, "spell_countered") == []

    second_answer = engine.answer_reaction(
        game,
        combat,
        second_trigger,
        collector,
        take=True,
        proposal=build_reaction_proposal(second_trigger, ruleset),
    )
    assert second_answer.valid, second_answer.reason
    assert combat.suspended_resolution is None
    assert combat.pending_reactions == []
    assert caster.spell_slots_used == (0,) * 9
    assert goblin.hit_points.current == 30
    saves = _payloads(collector, "spell_save_resolved")
    assert [(entry["success"], entry["character_id"]) for entry in saves] == [
        (True, str(caster.id)),
        (False, str(caster.id)),
    ]
    assert _payloads(collector, "spell_countered") == [
        {
            "caster_id": str(caster.id),
            "spell_id": "magic_missile",
            "counterspeller_id": str(counter_a.id),
        }
    ]
    assert counter_b.spell_slots_used[2] == 1
    assert counter_a.spell_slots_used[2] == 1
