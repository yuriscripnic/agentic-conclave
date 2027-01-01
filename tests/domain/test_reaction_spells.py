"""Reaction-cast spells: data, effect layer, reaction casting path (Task 3)."""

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
    ActiveEffect,
    ReactionSpellTrigger,
    SuspendedSpellCast,
    SuspendedWeaponAttack,
)
from domain.common.ids import CampaignId, CharacterId, GameId
from domain.events.collector import EventCollector
from domain.events.events import (
    ReactionSpellDeclined,
    ReactionSpellTriggered,
    SpellCountered,
)
from domain.rules.actions.base import (
    ActionEconomy,
    ActionType,
    AttackProposal,
    ReactionSpellProposal,
    SpellCastProposal,
)
from domain.rules.actions.reaction import build_reaction_proposal
from domain.rules.actions.reaction_spells import (
    reaction_spell_available,
    within_spell_range,
)
from domain.rules.conditions import ActiveCondition, ConditionType
from domain.rules.defense import effective_ac
from domain.rules.dice import DiceRoller
from domain.rules.effects import (
    EFFECT_KINDS,
    EffectModifiers,
    active_effects,
    add_effect,
    modifiers_for,
)
from domain.space.board import Board, Spawns
from domain.space.square import Square
from domain.world.game import Game
from infrastructure.rules.loader import load_ruleset

DATA = Path("data/rules/dnd5e-srd-5.2")


@pytest.fixture(scope="module")
def ruleset():
    return load_ruleset(DATA)


def _wizard(
    name: str = "Wex",
    prepared: tuple[str, ...] = ("shield", "feather_fall"),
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
        campaign_name="Reaction Spells",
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
    board: Board | None = None,
    party_spawns: tuple[Square, ...] | None = None,
    enemy_spawns: tuple[Square, ...] | None = None,
):
    game = _game(*members)
    spawns = None
    if board is not None:
        if party_spawns is None:
            party_spawns = tuple(
                Square(0, i) for i in range(len(game.party_ids))
            )
        if enemy_spawns is None:
            enemy_spawns = tuple(
                Square(5, i) for i in range(len(game.enemy_ids))
            )
        spawns = Spawns(party=party_spawns, enemies=enemy_spawns)
    engine = CombatEngine(DiceRoller(seed=seed), ruleset=ruleset)
    collector = EventCollector(game_id=game.game_id)
    combat = engine.start(
        game,
        (*game.party_ids, *game.enemy_ids),
        collector,
        board=board,
        spawns=spawns,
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


def _payloads(collector: EventCollector, event_type: str) -> list[dict]:
    return [event.payload for event in collector.events if event.event_type == event_type]


def _types(collector: EventCollector) -> list[str]:
    return [event.event_type for event in collector.events]


def _seed_after_init(prefix: int, rolls: list[int]) -> int:
    for seed in range(100_000):
        roller = DiceRoller(seed=seed)
        for _ in range(prefix):
            roller.roll_d20()
        if [roller.roll_d20().natural for _ in rolls] == rolls:
            return seed
    raise AssertionError("no seed produced the requested post-initiative rolls")


def _enemy(character: Character) -> Character:
    character.character_type = CharacterType.MONSTER
    return character


def _counterspell_scene(
    ruleset,
    seed: int,
    *,
    caster_level: int = 5,
    counterspeller_level: int = 5,
):
    caster = _wizard("Caster", prepared=("magic_missile",), level=caster_level)
    counterspeller = _enemy(
        _wizard("Counter", prepared=("counterspell",), level=counterspeller_level)
    )
    goblin = _goblin("Target", hp=30)
    game, engine, combat, collector = _scene(
        ruleset,
        seed,
        caster,
        counterspeller,
        goblin,
        order=[caster.id, counterspeller.id, goblin.id],
    )
    return caster, counterspeller, goblin, game, engine, combat, collector


# --- data ------------------------------------------------------------------------


def test_reaction_spell_rows_match_srd(ruleset) -> None:
    expected = {
        # spell_id: (level, classes, range, concentration, ritual, effect,
        #            buff_kind, buff_value, duration, until_turn_start, max_targets)
        "feather_fall": (
            1, ("wizard",), 60, False, False, "slow_fall", "", 0, 10, False, 5,
        ),
        "shield": (
            1, ("wizard",), 0, False, False, "buff", "shield", 0, 0, True, 0,
        ),
        "counterspell": (
            3, ("wizard",), 60, False, False, "counter_spell", "", 0, 0, False, 0,
        ),
    }
    for spell_id, values in expected.items():
        spell = ruleset.spell(spell_id)
        assert not spell.is_deferred, spell_id
        assert spell.status == "active", spell_id
        assert spell.casting_time == "reaction", spell_id
        assert spell.aoe == "", spell_id
        assert (
            spell.level,
            tuple(spell.classes),
            spell.range_ft,
            spell.concentration,
            spell.ritual,
            spell.effect,
            spell.buff_kind,
            spell.buff_value,
            spell.duration_rounds,
            spell.until_turn_start,
            spell.max_targets,
        ) == values, spell_id
        assert spell.damage_die_count == 0 and spell.damage_die_size == 0
        assert spell.damage_bonus == 0 and spell.damage_type == ""
        assert spell.scaling == "none"
        assert spell.save_ability == "" and spell.save_success == ""
        assert spell.condition == ""
    assert set(ruleset.spell("shield").classes) == {"wizard"}
    assert set(ruleset.spell("feather_fall").classes) == {"wizard"}
    assert set(ruleset.spell("counterspell").classes) == {"wizard"}
    assert EFFECT_KINDS["shield"] == EffectModifiers(ac_bonus=5)


def test_reaction_spell_events_are_past_tense() -> None:
    actor = CharacterId.generate()
    caster = CharacterId.generate()
    source = CharacterId.generate()
    triggered = ReactionSpellTriggered(
        actor_id=actor, spell_id="shield", source_id=source
    )
    assert triggered.event_type == "reaction_spell_triggered"
    assert triggered.to_payload() == {
        "actor_id": str(actor),
        "spell_id": "shield",
        "source_id": str(source),
    }
    declined = ReactionSpellDeclined(actor_id=actor, spell_id="feather_fall")
    assert declined.event_type == "reaction_spell_declined"
    assert declined.to_payload() == {
        "actor_id": str(actor),
        "spell_id": "feather_fall",
        "source_id": None,
    }
    countered = SpellCountered(
        caster_id=caster, spell_id="fireball", counterspeller_id=actor
    )
    assert countered.event_type == "spell_countered"
    assert countered.to_payload() == {
        "caster_id": str(caster),
        "spell_id": "fireball",
        "counterspeller_id": str(actor),
    }


# --- proposals -------------------------------------------------------------------


def test_reaction_spell_requires_reaction_proposal(ruleset) -> None:
    wizard = _wizard(prepared=("shield", "magic_missile"))
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        ruleset, 0, wizard, goblin, order=[wizard.id, goblin.id]
    )

    # A reaction-cast spell rejected on a plain SpellCastProposal.
    plain = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="shield",
        slot_level=1,
        target_id=wizard.id,
    )
    result = engine.resolve(game, combat, plain, collector)
    assert (result.valid, result.error_code) == (False, "invalid_action")
    assert _types(collector)[-1] == "action_rejected"
    assert wizard.spell_slots_used == (0, 0, 0, 0, 0, 0, 0, 0, 0)
    assert combat.can_take_reaction(wizard.id) is True
    assert _payloads(collector, "spell_cast") == []

    # Vice versa: a ReactionSpellProposal for a non-reaction spell.
    wrong = ReactionSpellProposal(
        actor_id=wizard.id,
        spell_id="magic_missile",
        slot_level=1,
        target_id=goblin.id,
        trigger_kind="counterspell",
    )
    assert engine.validate(game, combat, wrong).error_code == "invalid_action"

    # A normal cast of a non-reaction spell is still legal.
    normal = SpellCastProposal(
        actor_id=wizard.id,
        spell_id="magic_missile",
        slot_level=1,
        target_id=goblin.id,
    )
    assert engine.validate(game, combat, normal).valid

    # A ReactionSpellProposal for shield validates and spends no turn pool.
    reaction = ReactionSpellProposal(
        actor_id=wizard.id,
        spell_id="shield",
        slot_level=1,
        target_id=wizard.id,
        trigger_kind="shield",
    )
    assert reaction.action_type is ActionType.CAST_SPELL
    assert engine.validate(game, combat, reaction).valid
    assert combat.economy.action_taken is False


def test_build_reaction_proposal_for_reaction_spells(ruleset) -> None:
    actor = CharacterId.generate()
    attacker = CharacterId.generate()
    caster = CharacterId.generate()
    falling = tuple(CharacterId.generate() for _ in range(7))

    shield = build_reaction_proposal(
        ReactionSpellTrigger(
            actor_id=actor,
            spell_id="shield",
            source_id=attacker,
            source_spell_id="fire_bolt",
        ),
        ruleset,
    )
    assert isinstance(shield, ReactionSpellProposal)
    assert shield.action_type is ActionType.CAST_SPELL
    assert (
        shield.actor_id,
        shield.spell_id,
        shield.slot_level,
        shield.target_id,
        shield.trigger_kind,
        shield.source_spell_id,
    ) == (actor, "shield", 1, actor, "shield", "fire_bolt")

    counterspell = build_reaction_proposal(
        ReactionSpellTrigger(
            actor_id=actor,
            spell_id="counterspell",
            source_id=caster,
            source_spell_id="fireball",
        ),
        ruleset,
    )
    assert isinstance(counterspell, ReactionSpellProposal)
    assert (
        counterspell.spell_id,
        counterspell.slot_level,
        counterspell.target_id,
        counterspell.trigger_kind,
        counterspell.source_spell_id,
    ) == ("counterspell", 3, caster, "counterspell", "fireball")

    feather_fall = build_reaction_proposal(
        ReactionSpellTrigger(
            actor_id=actor, spell_id="feather_fall", falling_ids=falling
        ),
        ruleset,
    )
    assert isinstance(feather_fall, ReactionSpellProposal)
    assert feather_fall.spell_id == "feather_fall"
    assert feather_fall.slot_level == 1
    assert feather_fall.target_id is None
    assert feather_fall.target_ids == falling[:5]
    assert feather_fall.trigger_kind == "feather_fall"
    assert feather_fall.source_spell_id == ""

    with pytest.raises(ValueError):
        build_reaction_proposal(
            ReactionSpellTrigger(actor_id=actor, spell_id="shield"), None
        )


# --- shield ----------------------------------------------------------------------


def _cast_shield(engine, game, combat, collector, wizard, *, slot_level=1):
    return engine.resolve(
        game,
        combat,
        ReactionSpellProposal(
            actor_id=wizard.id,
            spell_id="shield",
            slot_level=slot_level,
            target_id=wizard.id,
            trigger_kind="shield",
        ),
        collector,
    )


def test_shield_applies_plus_five_ac_until_next_turn_start(ruleset) -> None:
    wizard = _wizard(prepared=("shield",))
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        ruleset, 0, wizard, goblin, order=[wizard.id, goblin.id]
    )
    before = effective_ac(wizard, modifiers=modifiers_for(combat, wizard.id))

    result = _cast_shield(engine, game, combat, collector, wizard)

    assert result.valid, result.reason
    after = effective_ac(wizard, modifiers=modifiers_for(combat, wizard.id))
    assert after == before + 5
    assert modifiers_for(combat, wizard.id).ac_bonus == 5
    effects = active_effects(combat, wizard.id)
    assert len(effects) == 1
    effect = effects[0]
    assert effect.spell_id == "shield"
    assert effect.kind == "shield"
    assert effect.caster_id == wizard.id and effect.target_id == wizard.id
    assert effect.until_turn_start is True
    assert effect.rounds_remaining is None
    assert effect.modifiers == EFFECT_KINDS["shield"]
    assert effect.concentration is False
    # Reaction and slot spent; the turn's action/bonus pools are untouched.
    assert combat.can_take_reaction(wizard.id) is False
    assert wizard.spell_slots_used[0] == 1
    assert combat.economy.action_taken is False
    assert combat.economy.bonus_action_taken is False
    casts = _payloads(collector, "spell_cast")
    assert len(casts) == 1
    assert casts[0] == {
        "character_id": str(wizard.id),
        "spell_id": "shield",
        "slot_level": 1,
        "target_ids": [str(wizard.id)],
    }
    assert _payloads(collector, "slot_spent") == [
        {"character_id": str(wizard.id), "level": 1, "remaining": 1}
    ]
    assert _payloads(collector, "spell_effect_applied") == [
        {
            "character_id": str(wizard.id),
            "spell_id": "shield",
            "kind": "buff",
        }
    ]


def test_shield_expires_at_casters_next_turn_start(ruleset) -> None:
    wizard = _wizard(prepared=("shield",))
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        ruleset, 0, wizard, goblin, order=[wizard.id, goblin.id]
    )
    base_ac = effective_ac(wizard, modifiers=modifiers_for(combat, wizard.id))
    assert _cast_shield(engine, game, combat, collector, wizard).valid
    assert effective_ac(wizard, modifiers=modifiers_for(combat, wizard.id)) == (
        base_ac + 5
    )

    engine.advance_turn(game, combat, collector)  # wizard -> goblin
    assert combat.active_actor() == goblin.id
    effects = active_effects(combat, wizard.id)
    assert [effect.spell_id for effect in effects] == ["shield"]
    assert effects[0].rounds_remaining is None
    assert effective_ac(wizard, modifiers=modifiers_for(combat, wizard.id)) == (
        base_ac + 5
    )

    engine.advance_turn(game, combat, collector)  # wizard's next turn starts
    assert combat.active_actor() == wizard.id
    assert active_effects(combat, wizard.id) == []
    assert effective_ac(wizard, modifiers=modifiers_for(combat, wizard.id)) == base_ac


# --- feather fall ----------------------------------------------------------------


def test_feather_fall_marks_up_to_five_falling_creatures(ruleset) -> None:
    wizard = _wizard(prepared=("feather_fall",))
    allies = [_fighter(f"Ally {i}") for i in range(3)]
    goblins = [_goblin(f"Goblin {i}") for i in range(3)]
    game, engine, combat, collector = _scene(
        ruleset, 0, wizard, *allies, *goblins
    )
    falling = (
        wizard.id,
        allies[0].id,
        goblins[0].id,
        allies[1].id,
        goblins[1].id,
        allies[2].id,
        goblins[2].id,
    )

    triggers = engine.raise_fall_trigger(game, combat, collector, falling)

    assert triggers == (
        ReactionSpellTrigger(
            actor_id=wizard.id,
            spell_id="feather_fall",
            falling_ids=falling,
        ),
    )
    assert combat.pending_reactions == list(triggers)
    assert _payloads(collector, "reaction_spell_triggered") == [
        {
            "actor_id": str(wizard.id),
            "spell_id": "feather_fall",
            "source_id": None,
        }
    ]

    proposal = build_reaction_proposal(triggers[0], ruleset)
    assert isinstance(proposal, ReactionSpellProposal)
    assert proposal.target_ids == falling[:5]

    result = engine.resolve(game, combat, proposal, collector)
    assert result.valid, result.reason
    assert wizard.spell_slots_used[0] == 1
    assert combat.can_take_reaction(wizard.id) is False
    assert combat.economy.action_taken is False
    assert combat.economy.bonus_action_taken is False

    casts = _payloads(collector, "spell_cast")
    assert len(casts) == 1
    assert casts[0]["spell_id"] == "feather_fall"
    assert casts[0]["slot_level"] == 1
    assert casts[0]["target_ids"] == [str(target) for target in falling[:5]]
    assert _payloads(collector, "slot_spent") == [
        {"character_id": str(wizard.id), "level": 1, "remaining": 1}
    ]

    applied = _payloads(collector, "spell_effect_applied")
    assert [
        (entry["character_id"], entry["spell_id"], entry["kind"])
        for entry in applied
    ] == [(str(target), "feather_fall", "utility") for target in falling[:5]]
    for target in falling[:5]:
        effects = active_effects(combat, target)
        assert len(effects) == 1, target
        effect = effects[0]
        assert effect.spell_id == "feather_fall"
        assert effect.kind == "feather_fall"
        assert effect.caster_id == wizard.id
        assert effect.target_id == target
        assert effect.rounds_remaining == 10
        assert effect.until_turn_start is False
        assert effect.modifiers == EffectModifiers()
    for target in falling[5:]:
        assert active_effects(combat, target) == []


def test_feather_fall_trigger_requires_reaction_and_slot(ruleset) -> None:
    wizard = _wizard(prepared=("feather_fall",))
    ally = _fighter()
    game, engine, combat, collector = _scene(ruleset, 0, wizard, ally)
    assert reaction_spell_available(
        ruleset, game, combat, wizard.id, "feather_fall"
    )
    assert not reaction_spell_available(ruleset, game, combat, wizard.id, "shield")
    assert not reaction_spell_available(
        ruleset, game, combat, wizard.id, "magic_missile"
    )
    assert not reaction_spell_available(ruleset, game, combat, wizard.id, "wish")
    assert not reaction_spell_available(
        ruleset, game, combat, wizard.id, "no_such"
    )
    assert not reaction_spell_available(
        ruleset, game, combat, CharacterId.generate(), "feather_fall"
    )

    # Reaction spent: no trigger and no availability.
    combat.spend_reaction(wizard.id)
    assert not reaction_spell_available(
        ruleset, game, combat, wizard.id, "feather_fall"
    )
    assert engine.raise_fall_trigger(game, combat, collector, (ally.id,)) == ()
    assert combat.pending_reactions == []
    assert _payloads(collector, "reaction_spell_triggered") == []

    # Fresh scene: slot exhausted.
    wizard = _wizard(prepared=("feather_fall",))
    ally = _fighter()
    game, engine, combat, collector = _scene(ruleset, 0, wizard, ally)
    wizard.spell_slots_used = (2, 0, 0, 0, 0, 0, 0, 0, 0)
    assert not reaction_spell_available(
        ruleset, game, combat, wizard.id, "feather_fall"
    )
    assert engine.raise_fall_trigger(game, combat, collector, (ally.id,)) == ()
    assert combat.pending_reactions == []

    # Fresh scene: spell not prepared.
    wizard = _wizard(prepared=("shield",))
    ally = _fighter()
    game, engine, combat, collector = _scene(ruleset, 0, wizard, ally)
    assert engine.raise_fall_trigger(game, combat, collector, (ally.id,)) == ()
    assert combat.pending_reactions == []

    # Fresh scene: incapacitated (blocks actions) and defeated wizards.
    wizard = _wizard(prepared=("feather_fall",))
    ally = _fighter()
    game, engine, combat, collector = _scene(ruleset, 0, wizard, ally)
    wizard.add_condition(ActiveCondition(type=ConditionType.INCAPACITATED))
    assert not reaction_spell_available(
        ruleset, game, combat, wizard.id, "feather_fall"
    )
    assert engine.raise_fall_trigger(game, combat, collector, (ally.id,)) == ()

    wizard = _wizard(prepared=("feather_fall",))
    ally = _fighter()
    game, engine, combat, collector = _scene(ruleset, 0, wizard, ally)
    wizard.apply_damage(wizard.hit_points.current)
    assert not reaction_spell_available(
        ruleset, game, combat, wizard.id, "feather_fall"
    )
    assert engine.raise_fall_trigger(game, combat, collector, (ally.id,)) == ()

    # Fresh scene: no falling id at all -> no trigger.
    wizard = _wizard(prepared=("feather_fall",))
    ally = _fighter()
    game, engine, combat, collector = _scene(ruleset, 0, wizard, ally)
    assert engine.raise_fall_trigger(game, combat, collector, ()) == ()


def test_fall_trigger_requires_visible_falling_creature_within_sixty_feet(
    ruleset,
) -> None:
    wizard = _wizard(prepared=("feather_fall",))
    ally = _fighter()
    near = _goblin("Near")
    far = _goblin("Far")
    walled = _goblin("Walled")
    board = Board(width=20, height=5, walls=frozenset({Square(0, 2)}))
    game, engine, combat, collector = _scene(
        ruleset,
        1,
        wizard,
        ally,
        near,
        far,
        walled,
        board=board,
        party_spawns=(Square(0, 0), Square(1, 0)),
        enemy_spawns=(Square(12, 0), Square(13, 0), Square(0, 3)),
    )
    assert within_spell_range(combat, wizard.id, near.id, 60) is True
    assert within_spell_range(combat, wizard.id, far.id, 60) is False
    assert within_spell_range(combat, wizard.id, walled.id, 60) is False

    assert engine.raise_fall_trigger(game, combat, collector, (far.id,)) == ()
    assert engine.raise_fall_trigger(game, combat, collector, (walled.id,)) == ()
    assert combat.pending_reactions == []

    triggers = engine.raise_fall_trigger(game, combat, collector, (near.id,))
    assert triggers == (
        ReactionSpellTrigger(
            actor_id=wizard.id,
            spell_id="feather_fall",
            falling_ids=(near.id,),
        ),
    )
    assert combat.pending_reactions == list(triggers)


def test_fall_trigger_follows_initiative_order(ruleset) -> None:
    first = _wizard("First", prepared=("feather_fall",))
    second = _wizard("Second", prepared=("feather_fall",))
    goblin = _goblin()
    game, engine, combat, collector = _scene(
        ruleset, 0, first, second, goblin, order=[second.id, first.id, goblin.id]
    )
    triggers = engine.raise_fall_trigger(game, combat, collector, (goblin.id,))
    assert [trigger.actor_id for trigger in triggers] == [second.id, first.id]
    assert combat.pending_reactions == list(triggers)
    assert [
        entry["actor_id"]
        for entry in _payloads(collector, "reaction_spell_triggered")
    ] == [str(second.id), str(first.id)]


# --- slow fall -------------------------------------------------------------------


def test_slow_fall_targets_must_be_within_range_and_line_of_sight(ruleset) -> None:
    wizard = _wizard(prepared=("feather_fall",))
    ally = _fighter()
    near = _goblin("Near")
    far = _goblin("Far")
    walled = _goblin("Walled")
    board = Board(width=20, height=5, walls=frozenset({Square(0, 2)}))
    game, engine, combat, collector = _scene(
        ruleset,
        1,
        wizard,
        ally,
        near,
        far,
        walled,
        order=[wizard.id, near.id, far.id, walled.id],
        board=board,
        party_spawns=(Square(0, 0), Square(1, 0)),
        enemy_spawns=(Square(3, 0), Square(13, 0), Square(0, 3)),
    )

    def proposal(target_ids: tuple[CharacterId, ...]) -> ReactionSpellProposal:
        return ReactionSpellProposal(
            actor_id=wizard.id,
            spell_id="feather_fall",
            slot_level=1,
            target_ids=target_ids,
            trigger_kind="feather_fall",
        )

    assert within_spell_range(combat, wizard.id, near.id, 60) is True
    assert within_spell_range(combat, wizard.id, far.id, 60) is False
    assert within_spell_range(combat, wizard.id, walled.id, 60) is False

    # Self and ally are legal targets; living creatures on any side are.
    valid = engine.validate(game, combat, proposal((wizard.id, ally.id, near.id)))
    assert valid.valid, valid.reason

    out_of_range = engine.validate(game, combat, proposal((far.id,)))
    assert (out_of_range.valid, out_of_range.error_code) == (False, "invalid_target")

    no_sight = engine.validate(game, combat, proposal((walled.id,)))
    assert (no_sight.valid, no_sight.error_code) == (False, "invalid_target")

    # A dead creature is not a living target.
    near.apply_damage(near.hit_points.current)
    near.mark_dead()
    dead = engine.validate(game, combat, proposal((near.id,)))
    assert (dead.valid, dead.error_code) == (False, "invalid_target")

    # Count bounds: 1..max_targets (5) and no duplicates.
    assert engine.validate(game, combat, proposal(())).error_code == "invalid_action"
    too_many = proposal(
        (wizard.id, ally.id, near.id, far.id, walled.id, wizard.id)
    )
    assert engine.validate(game, combat, too_many).error_code == "invalid_action"
    assert engine.validate(
        game, combat, proposal((ally.id, ally.id))
    ).error_code == "invalid_action"

    # A valid cast resolves and marks its targets.
    result = engine.resolve(game, combat, proposal((wizard.id, ally.id)), collector)
    assert result.valid, result.reason
    assert [effect.kind for effect in active_effects(combat, wizard.id)] == [
        "feather_fall"
    ]
    assert [effect.kind for effect in active_effects(combat, ally.id)] == [
        "feather_fall"
    ]
    assert wizard.spell_slots_used[0] == 1
    assert combat.can_take_reaction(wizard.id) is False

    # Without a board, range cannot be measured and validation passes.
    wizard2 = _wizard(prepared=("feather_fall",))
    far2 = _goblin("Far2")
    game2, engine2, combat2, _ = _scene(ruleset, 1, wizard2, far2)
    assert within_spell_range(combat2, wizard2.id, far2.id, 60) is True
    assert engine2.validate(
        game2,
        combat2,
        ReactionSpellProposal(
            actor_id=wizard2.id,
            spell_id="feather_fall",
            slot_level=1,
            target_ids=(far2.id,),
            trigger_kind="feather_fall",
        ),
    ).valid


# --- shield and counterspell windows (Task 4) ------------------------------------


def test_shield_turns_a_hit_into_a_miss(ruleset) -> None:
    wizard = _wizard(prepared=("shield",))
    goblin = _goblin()
    seed = _seed_after_init(2, [13])  # initiative x2, then a hitting attack roll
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
    assert combat.pending_reactions == [
        ReactionSpellTrigger(
            actor_id=wizard.id, spell_id="shield", source_id=goblin.id
        )
    ]
    assert _payloads(collector, "reaction_spell_triggered") == [
        {
            "actor_id": str(wizard.id),
            "spell_id": "shield",
            "source_id": str(goblin.id),
        }
    ]
    # The attack is paused before AttackResolved/damage; the attacker's action
    # was already spent.
    assert _payloads(collector, "attack_resolved") == []
    assert _payloads(collector, "damage_applied") == []
    assert combat.economy.action_taken is True
    assert wizard.hit_points.current == 10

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
    assert combat.pending_reactions == []
    assert combat.can_take_reaction(wizard.id) is False
    assert wizard.spell_slots_used[0] == 1
    resolved = _payloads(collector, "attack_resolved")
    assert len(resolved) == 1
    assert resolved[0] == {
        "attacker_id": str(goblin.id),
        "target_id": str(wizard.id),
        "roll": 13,
        "attack_bonus": 1,
        "total": 14,
        "target_ac": 17,
        "hit": False,
        "critical": False,
    }
    assert _payloads(collector, "damage_applied") == []
    assert wizard.hit_points.current == 10
    assert modifiers_for(combat, wizard.id).ac_bonus == 5


def test_shield_does_not_negate_natural_twenty(ruleset) -> None:
    wizard = _wizard(prepared=("shield",))
    goblin = _goblin()
    seed = _seed_after_init(2, [20])
    game, engine, combat, collector = _scene(
        ruleset, seed, wizard, goblin, order=[goblin.id, wizard.id]
    )
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    ).valid
    assert isinstance(combat.suspended_resolution, SuspendedWeaponAttack)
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
    assert resolved[0]["roll"] == 20
    assert resolved[0]["target_ac"] == 17
    assert resolved[0]["hit"] is True
    assert resolved[0]["critical"] is True
    assert len(_payloads(collector, "damage_applied")) == 1
    assert wizard.hit_points.current < 10


def test_shield_negates_magic_missile_damage(ruleset) -> None:
    caster = _wizard("Caster", prepared=("magic_missile",))
    target = _enemy(_wizard("Shielded", prepared=("shield",)))
    game, engine, combat, collector = _scene(
        ruleset, 0, caster, target, order=[caster.id, target.id]
    )
    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=caster.id,
            spell_id="magic_missile",
            slot_level=1,
            target_id=target.id,
        ),
        collector,
    )
    assert result.valid, result.reason
    suspension = combat.suspended_resolution
    assert isinstance(suspension, SuspendedSpellCast)
    assert suspension.phase == "shield"
    assert suspension.attack is None
    assert suspension.attack_target == target.id
    assert combat.pending_reactions == [
        ReactionSpellTrigger(
            actor_id=target.id, spell_id="shield", source_id=caster.id
        )
    ]
    assert _payloads(collector, "damage_applied") == []
    assert target.hit_points.current == 10
    # The magic missile's slot was spent at cast time; the shield reaction
    # only cancels the damage.
    assert caster.spell_slots_used[0] == 1
    assert combat.economy.action_taken is True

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
    assert _payloads(collector, "damage_applied") == []
    assert target.hit_points.current == 10
    assert combat.can_take_reaction(target.id) is False
    assert target.spell_slots_used[0] == 1
    assert modifiers_for(combat, target.id).ac_bonus == 5


def test_shield_window_not_offered_when_effect_already_active(ruleset) -> None:
    wizard = _wizard(prepared=("shield",))
    goblin = _goblin(hp=12)
    seed = _seed_after_init(2, [18])
    game, engine, combat, collector = _scene(
        ruleset, seed, wizard, goblin, order=[goblin.id, wizard.id]
    )
    add_effect(
        combat,
        ActiveEffect(
            spell_id="shield",
            caster_id=wizard.id,
            target_id=wizard.id,
            kind="shield",
            modifiers=EFFECT_KINDS["shield"],
            until_turn_start=True,
        ),
    )
    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    )
    assert result.valid, result.reason
    assert combat.suspended_resolution is None
    assert combat.pending_reactions == []
    assert _payloads(collector, "reaction_spell_triggered") == []
    resolved = _payloads(collector, "attack_resolved")
    assert len(resolved) == 1
    assert resolved[0]["target_ac"] == 17
    assert resolved[0]["hit"] is True
    assert combat.can_take_reaction(wizard.id) is True
    assert wizard.spell_slots_used == (0,) * 9


def test_shield_decline_records_event_and_resumes_attack(ruleset) -> None:
    wizard = _wizard(prepared=("shield",))
    goblin = _goblin()
    seed = _seed_after_init(2, [13])
    game, engine, combat, collector = _scene(
        ruleset, seed, wizard, goblin, order=[goblin.id, wizard.id]
    )
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    ).valid
    trigger = combat.pending_reactions[0]
    answer = engine.answer_reaction(
        game, combat, trigger, collector, take=False
    )
    assert answer.valid
    assert _payloads(collector, "reaction_spell_declined") == [
        {
            "actor_id": str(wizard.id),
            "spell_id": "shield",
            "source_id": str(goblin.id),
        }
    ]
    assert combat.can_take_reaction(wizard.id) is True
    assert wizard.spell_slots_used == (0,) * 9
    assert active_effects(combat, wizard.id) == []
    assert combat.suspended_resolution is None
    resolved = _payloads(collector, "attack_resolved")
    assert len(resolved) == 1
    assert resolved[0]["target_ac"] == 12
    assert resolved[0]["hit"] is True
    assert len(_payloads(collector, "damage_applied")) == 1


def test_counterspell_failed_save_counters_without_spending_slot(ruleset) -> None:
    seed = _seed_after_init(3, [5])  # caster CON save fails vs DC 14
    caster, counter, goblin, game, engine, combat, collector = (
        _counterspell_scene(ruleset, seed)
    )
    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=caster.id,
            spell_id="magic_missile",
            slot_level=1,
            target_id=goblin.id,
        ),
        collector,
    )
    assert result.valid, result.reason
    suspension = combat.suspended_resolution
    assert isinstance(suspension, SuspendedSpellCast)
    assert suspension.phase == "counterspell"
    assert combat.economy.action_taken is True
    assert caster.spell_slots_used == (0,) * 9
    assert combat.pending_reactions == [
        ReactionSpellTrigger(
            actor_id=counter.id,
            spell_id="counterspell",
            source_id=caster.id,
            source_spell_id="magic_missile",
        )
    ]
    assert _payloads(collector, "reaction_spell_triggered") == [
        {
            "actor_id": str(counter.id),
            "spell_id": "counterspell",
            "source_id": str(caster.id),
        }
    ]
    assert [
        entry["spell_id"] for entry in _payloads(collector, "spell_cast")
    ] == ["magic_missile"]
    assert _payloads(collector, "slot_spent") == []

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
    assert combat.pending_reactions == []
    # The countered cast spends no slot; its action stays wasted.
    assert caster.spell_slots_used == (0,) * 9
    assert combat.economy.action_taken is True
    assert goblin.hit_points.current == goblin.hit_points.maximum
    assert _payloads(collector, "damage_applied") == []
    assert [
        entry["spell_id"] for entry in _payloads(collector, "spell_cast")
    ] == ["magic_missile", "counterspell"]
    assert _payloads(collector, "spell_effect_applied") == []
    assert _payloads(collector, "spell_save_resolved") == [
        {
            "character_id": str(caster.id),
            "spell_id": "counterspell",
            "ability": "con",
            "total": 6,
            "dc": 14,
            "success": False,
        }
    ]
    assert _payloads(collector, "spell_countered") == [
        {
            "caster_id": str(caster.id),
            "spell_id": "magic_missile",
            "counterspeller_id": str(counter.id),
        }
    ]
    assert _payloads(collector, "slot_spent") == [
        {"character_id": str(counter.id), "level": 3, "remaining": 1}
    ]


def test_counterspell_successful_save_lets_spell_resolve(ruleset) -> None:
    seed = _seed_after_init(3, [18])  # caster CON save succeeds
    caster, counter, goblin, game, engine, combat, collector = (
        _counterspell_scene(ruleset, seed)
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
    assert combat.pending_reactions == []
    saves = _payloads(collector, "spell_save_resolved")
    assert len(saves) == 1
    assert saves[0]["spell_id"] == "counterspell"
    assert saves[0]["success"] is True
    assert _payloads(collector, "spell_countered") == []
    # The countered spell now spends its slot and resolves its effect; the
    # counterspell's reaction and level-3 slot stayed spent.
    assert caster.spell_slots_used[0] == 1
    assert counter.spell_slots_used[2] == 1
    assert combat.can_take_reaction(counter.id) is False
    damage = _payloads(collector, "damage_applied")
    assert len(damage) == 1
    assert damage[0]["character_id"] == str(goblin.id)
    assert goblin.hit_points.current < goblin.hit_points.maximum


def test_counterspell_spends_reaction_and_third_level_slot(ruleset) -> None:
    seed = _seed_after_init(3, [5])
    caster, counter, goblin, game, engine, combat, collector = (
        _counterspell_scene(ruleset, seed)
    )
    assert combat.can_take_reaction(counter.id) is True
    assert counter.spell_slots_used == (0,) * 9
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
    assert combat.can_take_reaction(counter.id) is False
    assert counter.id in combat.reaction_used
    assert counter.spell_slots_used[2] == 1
    assert counter.spell_slots_used[0] == 0
    assert counter.spell_slots_used[1] == 0
    assert _payloads(collector, "slot_spent") == [
        {"character_id": str(counter.id), "level": 3, "remaining": 1}
    ]


def test_counterspell_window_only_for_opposing_side_within_sixty_feet(
    ruleset,
) -> None:
    caster = _wizard("Caster", prepared=("magic_missile",), level=5)
    ally = _wizard("Ally", prepared=("counterspell",), level=5)
    near = _enemy(_wizard("Near", prepared=("counterspell",), level=5))
    far = _enemy(_wizard("Far", prepared=("counterspell",), level=5))
    walled = _enemy(_wizard("Walled", prepared=("counterspell",), level=5))
    board = Board(width=20, height=5, walls=frozenset({Square(0, 2)}))
    game, engine, combat, collector = _scene(
        ruleset,
        0,
        caster,
        ally,
        near,
        far,
        walled,
        order=[caster.id, ally.id, near.id, far.id, walled.id],
        board=board,
        party_spawns=(Square(0, 0), Square(1, 0)),
        enemy_spawns=(Square(12, 0), Square(13, 0), Square(0, 3)),
    )
    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=caster.id,
            spell_id="magic_missile",
            slot_level=1,
            target_id=near.id,
        ),
        collector,
    )
    assert result.valid, result.reason
    suspension = combat.suspended_resolution
    assert isinstance(suspension, SuspendedSpellCast)
    assert suspension.phase == "counterspell"
    expected = (
        ReactionSpellTrigger(
            actor_id=near.id,
            spell_id="counterspell",
            source_id=caster.id,
            source_spell_id="magic_missile",
        ),
    )
    assert suspension.triggers == expected
    assert combat.pending_reactions == list(expected)
    assert _payloads(collector, "reaction_spell_triggered") == [
        {
            "actor_id": str(near.id),
            "spell_id": "counterspell",
            "source_id": str(caster.id),
        }
    ]


def test_counterspell_not_opened_for_reaction_casts(ruleset) -> None:
    caster = _wizard("Caster", prepared=("shield",), level=5)
    counter = _enemy(_wizard("Counter", prepared=("counterspell",), level=5))
    game, engine, combat, collector = _scene(
        ruleset, 0, caster, counter, order=[caster.id, counter.id]
    )
    result = engine.resolve(
        game,
        combat,
        ReactionSpellProposal(
            actor_id=caster.id,
            spell_id="shield",
            slot_level=1,
            target_id=caster.id,
            trigger_kind="shield",
        ),
        collector,
    )
    assert result.valid, result.reason
    assert combat.suspended_resolution is None
    assert combat.pending_reactions == []
    assert _payloads(collector, "reaction_spell_triggered") == []
    assert _payloads(collector, "spell_countered") == []
    assert caster.spell_slots_used[0] == 1
    assert combat.can_take_reaction(counter.id) is True
    assert counter.spell_slots_used == (0,) * 9
    assert modifiers_for(combat, caster.id).ac_bonus == 5


def test_rejected_reaction_spends_nothing(ruleset) -> None:
    # A rejected shield cast spends no reaction or slot, records
    # ActionRejected, and resumes the attack without the +5 AC.
    wizard = _wizard(prepared=("shield",))
    goblin = _goblin()
    seed = _seed_after_init(2, [13])
    game, engine, combat, collector = _scene(
        ruleset, seed, wizard, goblin, order=[goblin.id, wizard.id]
    )
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=goblin.id, target_id=wizard.id),
        collector,
    ).valid
    trigger = combat.pending_reactions[0]
    proposal = build_reaction_proposal(trigger, ruleset)
    wizard.spell_slots_used = (2, 0, 0, 0, 0, 0, 0, 0, 0)
    answer = engine.answer_reaction(
        game, combat, trigger, collector, take=True, proposal=proposal
    )
    assert (answer.valid, answer.error_code) == (False, "invalid_action")
    assert combat.suspended_resolution is None
    assert combat.pending_reactions == []
    assert combat.can_take_reaction(wizard.id) is True
    assert wizard.id not in combat.reaction_used
    assert wizard.spell_slots_used == (2, 0, 0, 0, 0, 0, 0, 0, 0)
    assert active_effects(combat, wizard.id) == []
    assert _payloads(collector, "action_rejected")[-1]["action_type"] == "cast_spell"
    assert _payloads(collector, "reaction_spell_declined") == []
    resolved = _payloads(collector, "attack_resolved")
    assert len(resolved) == 1
    assert resolved[0]["hit"] is True
    assert resolved[0]["target_ac"] == 12
    assert len(_payloads(collector, "damage_applied")) == 1

    # A rejected counterspell spends nothing and lets the cast resolve.
    caster, counter, target, game2, engine2, combat2, collector2 = (
        _counterspell_scene(ruleset, 0)
    )
    assert engine2.resolve(
        game2,
        combat2,
        SpellCastProposal(
            actor_id=caster.id,
            spell_id="magic_missile",
            slot_level=1,
            target_id=target.id,
        ),
        collector2,
    ).valid
    trigger2 = combat2.pending_reactions[0]
    proposal2 = build_reaction_proposal(trigger2, ruleset)
    counter.spell_slots_used = (4, 3, 2, 0, 0, 0, 0, 0, 0)
    answer2 = engine2.answer_reaction(
        game2, combat2, trigger2, collector2, take=True, proposal=proposal2
    )
    assert (answer2.valid, answer2.error_code) == (False, "invalid_action")
    assert combat2.suspended_resolution is None
    assert combat2.pending_reactions == []
    assert combat2.can_take_reaction(counter.id) is True
    assert counter.spell_slots_used == (4, 3, 2, 0, 0, 0, 0, 0, 0)
    assert _payloads(collector2, "spell_countered") == []
    assert _payloads(collector2, "action_rejected")[-1]["action_type"] == "cast_spell"
    assert caster.spell_slots_used[0] == 1
    assert _payloads(collector2, "damage_applied") != []


def test_shield_turns_a_spell_attack_hit_into_a_miss(ruleset) -> None:
    caster = _wizard("Caster", prepared=())
    target = _enemy(_wizard("Shielded", prepared=("shield",)))
    # Spell attack +5 vs AC 12/17: d20 7 -> 12 (hits AC 12, misses AC 17).
    seed = _seed_after_init(2, [7])
    game, engine, combat, collector = _scene(
        ruleset, seed, caster, target, order=[caster.id, target.id]
    )
    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=caster.id,
            spell_id="fire_bolt",
            slot_level=0,
            target_id=target.id,
        ),
        collector,
    )
    assert result.valid, result.reason
    suspension = combat.suspended_resolution
    assert isinstance(suspension, SuspendedSpellCast)
    assert suspension.phase == "shield"
    assert suspension.attack is not None
    assert suspension.attack.roll == 7
    assert suspension.attack_target == target.id
    assert _payloads(collector, "attack_resolved") == []
    assert _payloads(collector, "damage_applied") == []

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
    assert len(resolved) == 1
    assert resolved[0]["roll"] == 7
    assert resolved[0]["target_ac"] == 17
    assert resolved[0]["hit"] is False
    assert resolved[0]["critical"] is False
    assert _payloads(collector, "damage_applied") == []
    assert target.hit_points.current == 10


def test_shield_declined_does_not_negate_magic_missile_damage(ruleset) -> None:
    caster = _wizard("Caster", prepared=("magic_missile",))
    target = _enemy(_wizard("Shielded", prepared=("shield",)))
    game, engine, combat, collector = _scene(
        ruleset, 0, caster, target, order=[caster.id, target.id]
    )
    assert engine.resolve(
        game,
        combat,
        SpellCastProposal(
            actor_id=caster.id,
            spell_id="magic_missile",
            slot_level=1,
            target_id=target.id,
        ),
        collector,
    ).valid
    trigger = combat.pending_reactions[0]
    answer = engine.answer_reaction(
        game, combat, trigger, collector, take=False
    )
    assert answer.valid
    assert combat.suspended_resolution is None
    assert _payloads(collector, "damage_applied") != []
    assert target.hit_points.current < target.hit_points.maximum
    assert active_effects(combat, target.id) == []
