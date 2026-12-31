# tests/conformance/test_conditions_conformance.py
"""R4 condition conformance: every shipped SRD 5.2 condition plays its rule.

Every case is a rulebook play through the public entry points (CombatEngine,
its resolvers) with seeded dice; golden values are transcribed from SRD 5.2
(CC-BY-4.0) — never echoed from the implementation. A condition's case
asserts the effect at its resolution point: the attack roll, the save, the
turn-start economy, or the action gate that consumes it.
"""

from __future__ import annotations

from conformance._helpers import (
    fighter as _fighter,
)
from conformance._helpers import (
    goblin as _goblin,
)
from conformance._helpers import (
    last as _last,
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
from domain.character.abilities import AbilityType
from domain.character.character import Character, CharacterType
from domain.character.weapon import Weapon
from domain.combat.damage import apply_damage_and_drop
from domain.rules.actions import (
    ActionType,
    AttackProposal,
    GenericActionProposal,
    SpellCastProposal,
)
from domain.rules.conditions import EFFECTS, ActiveCondition, ConditionType
from domain.rules.dice import DiceRoller
from domain.rules.skills import SkillType
from domain.space.square import Square


def _apply(engine, game, combat, collector, target, condition) -> None:
    """Setup, not assertion: apply a condition through the engine's public
    entry point (the same rule spell effects use, R4 spec §5)."""
    result = engine.apply_condition(game, combat, collector, target.id, condition)
    assert result.valid, result.reason
    collector.drain()


def _drop(game, combat, collector, target: Character, damage: int = 6) -> None:
    """Setup, not assertion: drop a character through the shared R5 path.

    The target is first staged down to `damage` hp (a single wound below
    the massive-damage threshold cannot drop a full-hp character), so the
    final hit lands it at exactly 0 hp."""
    target.apply_damage(target.hit_points.current - damage)
    apply_damage_and_drop(
        game, combat, collector, target, damage, dice=DiceRoller(seed=0)
    )
    assert target.hit_points.current == 0
    assert target.has_condition(ConditionType.UNCONSCIOUS)
    assert target.id in combat.dying
    collector.drain()


# --- blinded -------------------------------------------------------------------


def test_blinded_disadvantage_attacks_advantage_against_sight_autofail() -> None:
    """SRD 5.2, ch. 9 Blinded: "can't see... attack rolls against you have
    advantage, and your attack rolls have disadvantage"; a sight-based
    check (Perception) automatically fails. The blinded fighter's attack
    keeps the LOWER of [18, 5]; the goblin's attack against the blinded
    fighter keeps the HIGHER of [4, 17]; the fighter's Perception check
    rolls a natural 10 (total 11 vs DC 10) and still fails."""
    fighter = _fighter()
    goblin = _goblin()
    # init x2 (unpinned), the blinded attack pair, the attack-against pair.
    seed = _seed_after(2, [18, 5, 4, 17])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.BLINDED),
    )

    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    attack = _last(collector, "attack_resolved")
    assert attack.payload["roll"] == 5  # min(18, 5): disadvantage
    assert attack.payload["hit"] is False  # 5 + 5 < AC 13

    engine.advance_turn(game, combat, collector)  # the goblin's turn
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=goblin.id, target_id=fighter.id), collector
    ).valid
    against = _last(collector, "attack_resolved")
    assert against.payload["roll"] == 17  # max(4, 17): advantage against blinded
    assert against.payload["hit"] is True  # 17 + 4 >= AC 16

    # A sight-based check (Perception) automatically fails: the same rule's
    # other half, played on the blinded fighter's next turn. The check still
    # rolls a natural 10 (total 11 vs DC 10) and still fails.
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_after(2, [10])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.BLINDED),
    )
    check = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.ABILITY_CHECK,
        skill=SkillType.PERCEPTION,
        dc=10,
    )
    assert engine.resolve(game, combat, check, collector).valid
    resolved = _last(collector, "ability_check_resolved")
    assert resolved.payload["roll"] == 10
    assert resolved.payload["total"] == 11  # Wisdom +1
    assert resolved.payload["success"] is False  # sight auto-fail


# --- deafened ------------------------------------------------------------------


def test_deafened_hearing_check_autofails() -> None:
    """SRD 5.2, ch. 9 Deafened: "can't hear and automatically fails any
    ability check that requires hearing." Perception carries the hearing
    tag: the check still rolls (natural 15, total 16 vs DC 10) but fails."""
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3, 15])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.DEAFENED),
    )
    check = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.ABILITY_CHECK,
        skill=SkillType.PERCEPTION,
        dc=10,
    )
    assert engine.resolve(game, combat, check, collector).valid
    resolved = _last(collector, "ability_check_resolved")
    assert resolved.payload["roll"] == 15
    assert resolved.payload["total"] == 16
    assert resolved.payload["success"] is False  # hearing auto-fail


# --- frightened ----------------------------------------------------------------


def test_frightened_disadvantage_only_while_the_source_is_in_sight() -> None:
    """SRD 5.2, ch. 9 Frightened: "disadvantage on ability checks and
    attack rolls while the source of fear is within line of sight."
    With the source seen, the attack keeps the LOWER of [19, 12]; with no
    source (nothing to see), the same natural 19 is a plain roll."""
    fighter = _fighter()
    goblin = _goblin()
    # init x2, then the frightened attack pair.
    seed = _seed_with_rolls([15, 3, 19, 12])

    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.FRIGHTENED, source_id=goblin.id),
    )
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 12  # min(19, 12)

    fighter = _fighter()
    goblin = _goblin()
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.FRIGHTENED, source_id=None),
    )
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 19  # plain roll


# --- grappled ------------------------------------------------------------------


def test_grappled_speed_zero_but_still_acts() -> None:
    """SRD 5.2, ch. 9 Grappled: "speed becomes 0" — and the R4 ruling keeps
    the grappled creature acting (no blocks_actions): it can still attack."""
    fighter = _fighter()
    goblin = _goblin()
    # init x2, then the fighter's attack on their next turn.
    seed = _seed_with_rolls([15, 3, 15])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.GRAPPLED, source_id=goblin.id),
    )

    engine.advance_turn(game, combat, collector)  # the goblin's turn
    engine.advance_turn(game, combat, collector)  # the fighter's next turn
    # The turn-start economy rebuild zeroes the grappled fighter's speed.
    assert combat.economy.movement_budget_ft == 0
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid  # grappling does not block actions
    assert _last(collector, "attack_resolved").payload["roll"] == 15


# --- incapacitated -------------------------------------------------------------


def test_incapacitated_cannot_take_actions() -> None:
    """SRD 5.2, ch. 9 Incapacitated: "can't take actions or reactions."
    The action gate rejects the attack before any roll is made."""
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.INCAPACITATED),
    )
    result = engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    )
    assert result.valid is False
    assert result.error_code == "action_unavailable"
    assert _last(collector, "action_rejected").payload["reason"] == (
        "you are incapacitated and cannot take actions"
    )
    assert "attack_resolved" not in _types(collector)


# --- invisible -----------------------------------------------------------------


def test_invisible_advantage_attacking_disadvantage_attacked() -> None:
    """SRD 5.2, ch. 9 Invisible: "attack rolls against you have
    disadvantage, and your attack rolls have advantage." The invisible
    fighter's attack keeps the HIGHER of [5, 18]; the goblin's attack
    against the invisible fighter keeps the LOWER of [18, 5]."""
    fighter = _fighter()
    goblin = _goblin()
    # init x2 (unpinned), the invisible attack pair, the attack-against pair.
    # The fighter's attack MISSES (7 + 5 < AC 13), so no damage roll shifts
    # the d20 stream before the goblin's pair.
    seed = _seed_after(2, [2, 7, 18, 5])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.INVISIBLE),
    )

    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 7  # max(2, 7)

    engine.advance_turn(game, combat, collector)  # the goblin's turn
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=goblin.id, target_id=fighter.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 5  # min(18, 5)


# --- paralyzed -----------------------------------------------------------------


def test_paralyzed_adjacent_melee_auto_crits_and_blocks_actions() -> None:
    """SRD 5.2, ch. 9 Paralyzed: "incapacitated... any attack that hits the
    creature is a critical hit if the attacker is within 5 feet" — and the
    R4 ruling makes that adjacency crit DETERMINISTIC: no d20 is consumed,
    the roll reads 0 and critical is True. Paralyzed also incapacitates:
    the goblin's own attack is rejected, and its speed is 0."""
    fighter = _fighter()
    goblin = _goblin(hp=20)  # sturdy enough that the auto-crit does not drop it
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine,
        game,
        combat,
        collector,
        goblin,
        ActiveCondition(type=ConditionType.PARALYZED, source_id=fighter.id),
    )

    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    attack = _last(collector, "attack_resolved")
    assert attack.payload["roll"] == 0  # deterministic auto-crit: no d20
    assert attack.payload["critical"] is True
    assert goblin.hit_points.current < 20

    engine.advance_turn(game, combat, collector)  # the goblin's turn
    assert combat.economy.movement_budget_ft == 0  # paralyzed speed is 0
    result = engine.resolve(
        game, combat, AttackProposal(actor_id=goblin.id, target_id=fighter.id), collector
    )
    assert result.valid is False
    assert result.error_code == "action_unavailable"


# --- petrified ------------------------------------------------------------------


def test_petrified_is_shipped_in_the_condition_registry() -> None:
    """SRD 5.2 lists Petrified among the conditions; the registry now ships
    the member and its effects row (petrified-condition design §2). The full
    mechanical cases live with the resistance/immunity conformance work."""
    assert "petrified" in [member.value for member in ConditionType]
    assert "petrified" in [condition.value for condition in EFFECTS]


def test_petrified_halves_typed_damage_rounding_down() -> None:
    """SRD 5.2, ch. 9 Petrified: "Resistance to all damage." A petrified
    goblin taking 9 slashing takes 4 (halved, round down); 1 slashing rounds
    down to 0 and changes no hit points (zero resisted damage never walks
    the drop path)."""
    fighter = _fighter()
    goblin = _goblin(hp=20)
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, goblin,
        ActiveCondition(type=ConditionType.PETRIFIED),
    )

    apply_damage_and_drop(
        game, combat, collector, goblin, 9,
        dice=DiceRoller(seed=0), damage_type="slashing",
    )
    hit = _last(collector, "damage_applied")
    assert hit.payload["amount"] == 4
    assert hit.payload["damage_type"] == "slashing"
    assert hit.payload["hp_before"] == 20 and hit.payload["hp_after"] == 16
    assert goblin.hit_points.current == 16

    apply_damage_and_drop(
        game, combat, collector, goblin, 1,
        dice=DiceRoller(seed=0), damage_type="slashing",
    )
    zero = _last(collector, "damage_applied")
    assert zero.payload["amount"] == 0
    assert goblin.hit_points.current == 16


def test_damage_immunity_nulls_typed_damage_before_resistance() -> None:
    """SRD 5.2: immunity nulls typed damage (zero) and is checked before
    resistance (halve). No shipped condition grants damage immunity, so the
    rule is pinned at the rules layer that apply_damage_and_drop calls."""
    from domain.rules.damage import resisted_amount

    both = frozenset({"fire"})
    assert resisted_amount(
        17, "fire", resistances=both, immunities=both
    ) == 0
    assert resisted_amount(
        9, "fire", resistances=both, immunities=frozenset()
    ) == 4


def test_untyped_damage_is_unaffected_on_a_petrified_target() -> None:
    """SRD 5.2, ch. 9 Petrified: "Resistance to all damage" matches a
    typed damage instance; untyped, empty, and unknown-type instances have
    no matching resistance entry, so the full amount lands and the recorded
    damage type is the caller's (empty for untyped)."""
    fighter = _fighter()
    goblin = _goblin(hp=20)
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, goblin,
        ActiveCondition(type=ConditionType.PETRIFIED),
    )

    apply_damage_and_drop(
        game, combat, collector, goblin, 5, dice=DiceRoller(seed=0)
    )
    untyped = _last(collector, "damage_applied")
    assert untyped.payload["amount"] == 5
    assert untyped.payload["damage_type"] == ""
    assert goblin.hit_points.current == 15

    apply_damage_and_drop(
        game, combat, collector, goblin, 5,
        dice=DiceRoller(seed=0), damage_type="",
    )
    empty = _last(collector, "damage_applied")
    assert empty.payload["amount"] == 5
    assert empty.payload["damage_type"] == ""
    assert goblin.hit_points.current == 10

    apply_damage_and_drop(
        game, combat, collector, goblin, 5,
        dice=DiceRoller(seed=0), damage_type="sonic",
    )
    unknown = _last(collector, "damage_applied")
    assert unknown.payload["amount"] == 5
    assert unknown.payload["damage_type"] == "sonic"
    assert goblin.hit_points.current == 5


def test_petrified_target_ignores_poisoned() -> None:
    """SRD 5.2, ch. 9 Petrified: "Immunity to poison." A poisoned condition
    applied to a petrified goblin is a silent successful no-op: no stored
    condition and no ConditionApplied event."""
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, goblin,
        ActiveCondition(type=ConditionType.PETRIFIED),
    )
    applied_before = [
        e for e in collector.events if e.event_type == "condition_applied"
    ]

    result = engine.apply_condition(
        game,
        combat,
        collector,
        goblin.id,
        ActiveCondition(
            type=ConditionType.POISONED,
            source_id=fighter.id,
            save_ability=AbilityType.CONSTITUTION,
            save_dc=13,
        ),
    )
    assert result.valid is True
    assert not goblin.has_condition(ConditionType.POISONED)
    assert goblin.has_condition(ConditionType.PETRIFIED)
    applied_after = [
        e for e in collector.events if e.event_type == "condition_applied"
    ]
    assert applied_after == applied_before
    assert all(
        e.payload["condition_type"] != "poisoned" for e in applied_after
    )


# --- poisoned ------------------------------------------------------------------


def test_poisoned_disadvantage_on_attacks_and_checks() -> None:
    """SRD 5.2, ch. 9 Poisoned: "disadvantage on attack rolls and ability
    checks." The poisoned fighter's attack keeps the LOWER of [20, 3]; the
    poisoned Wisdom check keeps the LOWER of [4, 15]."""
    fighter = _fighter()
    goblin = _goblin()
    # init x2 (unpinned), the poisoned attack pair, the poisoned check pair.
    # The attack MISSES (3 + 5 < AC 13): no damage roll shifts the stream.
    seed = _seed_after(2, [20, 3, 4, 15])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.POISONED),
    )

    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 3  # min(20, 3)

    # The check is the fighter's NEXT turn's action (one action per turn).
    engine.advance_turn(game, combat, collector)  # the goblin's turn
    engine.advance_turn(game, combat, collector)  # the fighter's next turn
    check = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.ABILITY_CHECK,
        ability=AbilityType.WISDOM,
        dc=10,
    )
    assert engine.resolve(game, combat, check, collector).valid
    resolved = _last(collector, "ability_check_resolved")
    assert resolved.payload["roll"] == 4  # min(4, 15)
    assert resolved.payload["total"] == 5  # Wisdom +1
    assert resolved.payload["success"] is False


# --- prone ---------------------------------------------------------------------


def test_prone_adjacent_advantage_ranged_and_prone_attacker_disadvantage() -> None:
    """SRD 5.2, ch. 9 Prone: "the only movement options... are to crawl...
    an attack roll against the creature has advantage if the attacker is
    within 5 feet, otherwise disadvantage; the creature's own attack rolls
    have disadvantage." Three plays: adjacent melee attack keeps the HIGHER
    of [3, 18]; a 15 ft ranged attack keeps the LOWER of [18, 5]; the prone
    fighter's own melee attack keeps the LOWER of [18, 5]."""
    # (a) adjacent melee attack against a prone goblin: advantage.
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3, 3, 18])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, goblin,
        ActiveCondition(type=ConditionType.PRONE),
    )
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 18  # max(3, 18)

    # (b) ranged attack from 15 ft against a prone goblin: disadvantage.
    # SRD 5.2 weapons table: shortbow, 1d6 piercing, dexterity, 80/320 ft.
    archer = _fighter(weapon=Weapon(
        weapon_id="shortbow", name="Shortbow",
        damage_die_count=1, damage_die_size=6,
        ability=AbilityType.DEXTERITY, range_ft=80,
    ))
    goblin = _goblin()
    seed = _seed_after(2, [18, 5])
    game, engine, combat, collector = _scene(seed, archer, goblin, first=archer)
    _apply(
        engine, game, combat, collector, goblin,
        ActiveCondition(type=ConditionType.PRONE),
    )
    # Reposition the goblin 15 ft away: the default spawn square is adjacent,
    # and adjacency would flip the prone row to its within-5-ft advantage.
    combat.positions[goblin.id] = Square(3, 3)
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=archer.id, target_id=goblin.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 5  # min(18, 5)

    # (c) the prone fighter's own melee attack: disadvantage.
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3, 18, 5])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, fighter,
        ActiveCondition(type=ConditionType.PRONE),
    )
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 5  # min(18, 5)


# --- restrained ----------------------------------------------------------------


def test_restrained_advantage_against_dex_save_autofail_speed_zero() -> None:
    """SRD 5.2, ch. 9 Restrained: "attack rolls against you have advantage...
    your attack rolls have disadvantage... you have disadvantage on
    Dexterity saving throws... speed becomes 0." The attack keeps the HIGHER
    of [2, 7]; the goblin's Dexterity save rolls a natural 20 (total 22 vs
    DC 10) and still fails; the turn-start economy zeroes its speed."""
    fighter = _fighter()
    goblin = _goblin()
    # init x2 (unpinned), the attack-against pair, then the goblin's d20
    # save. The attack MISSES (7 + 5 < AC 13): no damage roll shifts the
    # d20 stream before the save.
    seed = _seed_after(2, [2, 7, 20])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, goblin,
        ActiveCondition(type=ConditionType.RESTRAINED),
    )

    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 7  # max(2, 7)

    engine.advance_turn(game, combat, collector)  # the goblin's turn
    assert combat.economy.movement_budget_ft == 0  # restrained speed is 0
    save = GenericActionProposal(
        actor_id=goblin.id,
        action_type=ActionType.SAVING_THROW,
        ability=AbilityType.DEXTERITY,
        dc=10,
    )
    assert engine.resolve(game, combat, save, collector).valid
    resolved = _last(collector, "saving_throw_resolved")
    assert resolved.payload["roll"] == 20
    assert resolved.payload["total"] == 22  # Dexterity +2
    assert resolved.payload["success"] is False  # restrained DEX auto-fail


# --- stunned -------------------------------------------------------------------


def test_stunned_advantage_against_and_cannot_act() -> None:
    """SRD 5.2, ch. 9 Stunned: "incapacitated... attack rolls against you
    have advantage." The adjacent attack keeps the HIGHER of [3, 18]; the
    stunned goblin's own attack is rejected by the action gate. (Its STR/DEX
    save auto-fail has no reachable resolution point: an incapacitated
    creature cannot take the voluntary save action, and spell-driven saves
    resolve without the auto-fail table — a coverage gap R10 documents, not
    a defect it fixes.)"""
    fighter = _fighter()
    goblin = _goblin(hp=20)  # sturdy enough that the hit does not kill it
    seed = _seed_with_rolls([15, 3, 3, 18])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, goblin,
        ActiveCondition(type=ConditionType.STUNNED, source_id=fighter.id),
    )

    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 18  # max(3, 18)

    engine.advance_turn(game, combat, collector)  # the goblin's turn
    result = engine.resolve(
        game, combat, AttackProposal(actor_id=goblin.id, target_id=fighter.id), collector
    )
    assert result.valid is False
    assert result.error_code == "action_unavailable"


# --- unconscious ---------------------------------------------------------------


def test_unconscious_dropped_adjacent_attack_auto_crits_and_cannot_act() -> None:
    """SRD 5.2, ch. 9 Unconscious: "incapacitated... any attack that hits
    the creature is a critical hit if the attacker is within 5 feet."
    The goblin is dropped through the shared R5 drop path, then the
    adjacent attack auto-crits (roll 0, critical True) and lands an
    automatic death-save failure (a critical adds two, R5)."""
    fighter = _fighter()
    goblin = _goblin(hp=20)
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    # Setup, not assertion: drop the goblin through the shared R5 drop path.
    _drop(game, combat, collector, goblin)

    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    attack = _last(collector, "attack_resolved")
    assert attack.payload["roll"] == 0  # deterministic auto-crit: no d20
    assert attack.payload["critical"] is True
    # The critical hit at 0 hp is two automatic death-save failures (R5).
    assert combat.dying[goblin.id].failures == 2

    engine.advance_turn(game, combat, collector)  # the goblin's turn
    assert combat.economy.movement_budget_ft == 0  # unconscious speed is 0
    result = engine.resolve(
        game, combat, AttackProposal(actor_id=goblin.id, target_id=fighter.id), collector
    )
    assert result.valid is False
    # The shared turn gate rejects a defeated (0 hp) actor before the
    # incapacitation branch: "actor cannot act" — the unconscious creature
    # cannot take actions either way.
    assert result.error_code == "not_your_turn"
    assert result.reason == "actor cannot act"


# --- charmed --------------------------------------------------------------------


def _wizard() -> Character:
    """A level-1 wizard: INT 16, AC 12, 6 hp (the spell-conformance caster)."""
    from domain.character.abilities import AbilityScores as _AS
    from domain.character.character import CharacterClass as _CC
    from domain.character.vitals import HitPoints as _HP
    from domain.common.ids import CharacterId as _CID

    return Character(
        id=_CID.generate(),
        name="Wren",
        character_type=CharacterType.PLAYER_CHARACTER,
        character_class=_CC.WIZARD,
        level=1,
        ability_scores=_AS(
            strength=8, dexterity=13, constitution=12,
            intelligence=16, wisdom=10, charisma=10,
        ),
        armor_class=12,
        speed_ft=30,
        hit_points=_HP(current=6, maximum=6),
    )


def test_charmed_cannot_attack_the_charmer() -> None:
    """SRD 5.2, ch. 9 Charmed: "can't attack the charmer"; the charmed
    fighter's attack on the charmer is rejected before any roll — the
    seeded d20 is untouched and lands on the next legal attack instead."""
    fighter = _fighter()
    charmer = _goblin()
    other = _goblin()
    other.name = "Goblin B"
    # init x3 (unpinned); the rejected attempt consumes nothing, so the
    # legal attack against the second goblin rolls the pinned natural 20.
    seed = _seed_after(3, [20])
    game, engine, combat, collector = _scene(
        seed, fighter, charmer, other, first=fighter
    )
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.CHARMED, source_id=charmer.id),
    )
    result = engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=charmer.id),
        collector,
    )
    assert not result.valid
    assert result.reason == "you are charmed by the target"
    assert result.error_code == "invalid_target"
    assert _types(collector)[-1] == "action_rejected"  # no roll, no attack event
    assert "attack_resolved" not in _types(collector)

    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=other.id),
        collector,
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 20


def test_charmed_cannot_spell_attack_the_charmer() -> None:
    """SRD 5.2, ch. 9 Charmed: the charmer cannot be targeted by harmful
    abilities either — the charmed wizard's fire bolt at the charmer is
    rejected by the spell-attack target validation before any roll."""
    wizard = _wizard()
    wizard.prepare_spells(["fire_bolt"], [])
    charmer = _goblin()
    seed = 0  # no rolls pinned: the cast is rejected before any roll
    game, engine, combat, collector = _scene(
        seed, wizard, charmer, first=wizard, ruleset=load_srd_ruleset()
    )
    _apply(
        engine,
        game,
        combat,
        collector,
        wizard,
        ActiveCondition(type=ConditionType.CHARMED, source_id=charmer.id),
    )
    result = engine.resolve(
        game,
        combat,
        SpellCastProposal(actor_id=wizard.id, spell_id="fire_bolt", target_id=charmer.id),
        collector,
    )
    assert not result.valid
    assert result.reason == "you are charmed by the target"
    assert result.error_code == "invalid_target"
    assert _types(collector)[-1] == "action_rejected"
    assert "spell_attack" not in " ".join(_types(collector))


def test_charmed_still_attacks_others() -> None:
    """SRD 5.2, ch. 9 Charmed: only the charmer is warded — the charmed
    fighter attacks the other goblin normally (a plain natural 15)."""
    fighter = _fighter()
    charmer = _goblin()
    other = _goblin()
    other.name = "Goblin B"
    seed = _seed_after(3, [15])
    game, engine, combat, collector = _scene(
        seed, fighter, charmer, other, first=fighter
    )
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.CHARMED, source_id=charmer.id),
    )
    assert engine.resolve(
        game,
        combat,
        AttackProposal(actor_id=fighter.id, target_id=other.id),
        collector,
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 15


def test_charmed_without_a_source_gates_nothing() -> None:
    """A charmed condition with no source (the frightened ruling's
    source-less case) has no charmer to ward: the attack lands."""
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_after(2, [15])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine,
        game,
        combat,
        collector,
        fighter,
        ActiveCondition(type=ConditionType.CHARMED, source_id=None),
    )
    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 15


# --- exhausted ------------------------------------------------------------------


def test_exhaustion_level_two_disadvantages_ability_checks() -> None:
    """SRD 5.2, ch. 9 Exhaustion (level 2): "Speed reduced by 10 feet...
    disadvantage on ability checks." The exhausted fighter's Wisdom check
    keeps the LOWER of [4, 15]."""
    fighter = _fighter()
    goblin = _goblin()
    # init x2 (unpinned), then the exhausted check pair.
    seed = _seed_after(2, [4, 15])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, fighter,
        ActiveCondition(type=ConditionType.EXHAUSTED, exhaustion_level=2),
    )

    engine.advance_turn(game, combat, collector)  # the goblin's turn
    engine.advance_turn(game, combat, collector)  # the fighter's next turn
    check = GenericActionProposal(
        actor_id=fighter.id,
        action_type=ActionType.ABILITY_CHECK,
        ability=AbilityType.WISDOM,
        dc=10,
    )
    assert engine.resolve(game, combat, check, collector).valid
    resolved = _last(collector, "ability_check_resolved")
    assert resolved.payload["roll"] == 4  # min(4, 15)
    assert resolved.payload["total"] == 5  # Wisdom +1
    assert resolved.payload["success"] is False


def test_exhaustion_level_three_disadvantages_attacks() -> None:
    """SRD 5.2, ch. 9 Exhaustion (level 3): "Speed halved... disadvantage on
    attack rolls and ability checks." The exhausted fighter's attack keeps
    the LOWER of [20, 3]."""
    fighter = _fighter()
    goblin = _goblin()
    # init x2 (unpinned), then the exhausted attack pair. The attack MISSES
    # (3 + 5 < AC 13): no damage roll shifts the stream.
    seed = _seed_after(2, [20, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, fighter,
        ActiveCondition(type=ConditionType.EXHAUSTED, exhaustion_level=3),
    )

    assert engine.resolve(
        game, combat, AttackProposal(actor_id=fighter.id, target_id=goblin.id), collector
    ).valid
    assert _last(collector, "attack_resolved").payload["roll"] == 3  # min(20, 3)


def test_exhaustion_level_five_zeroes_speed() -> None:
    """SRD 5.2, ch. 9 Exhaustion (level 5): "Speed reduced to 0." The
    turn-start economy rebuild zeroes the exhausted fighter's speed."""
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, fighter,
        ActiveCondition(type=ConditionType.EXHAUSTED, exhaustion_level=5),
    )

    engine.advance_turn(game, combat, collector)  # the goblin's turn
    engine.advance_turn(game, combat, collector)  # the fighter's next turn
    assert combat.economy.movement_budget_ft == 0


def test_exhaustion_level_six_kills_at_application() -> None:
    """SRD 5.2, ch. 9 Exhaustion (level 6): "Death." Level 6 is an
    application-time death through the ONE shared confirm_death path: the
    CharacterDefeated is recorded, XP is paid to the opposing side, and no
    EXHAUSTED condition is stored on the corpse."""
    fighter = _fighter()
    goblin = _goblin()
    goblin.xp_value = 25
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)

    result = engine.apply_condition(
        game, combat, collector, goblin.id,
        ActiveCondition(type=ConditionType.EXHAUSTED, exhaustion_level=6),
    )
    assert result.valid
    defeated = _last(collector, "character_defeated")
    assert defeated.payload["character_id"] == str(goblin.id)
    awarded = _last(collector, "xp_awarded")
    assert awarded.payload["character_id"] == str(fighter.id)
    assert awarded.payload["amount"] == 25
    assert awarded.payload["source_id"] == str(goblin.id)
    assert goblin.is_marked_dead()
    assert not goblin.has_condition(ConditionType.EXHAUSTED)
    assert goblin.id not in combat.dying
    assert "condition_applied" not in _types(collector)


def test_exhaustion_application_requires_a_level_in_range() -> None:
    """An EXHAUSTED condition carries its SRD 5.2 track level (1-6): an
    application without a level, or outside the track, is rejected before
    anything is stored or recorded."""
    fighter = _fighter()
    goblin = _goblin()
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    for level in (None, 0, 7):
        result = engine.apply_condition(
            game, combat, collector, fighter.id,
            ActiveCondition(type=ConditionType.EXHAUSTED, exhaustion_level=level),
        )
        assert result.valid is False
        assert result.error_code == "invalid_action"
        assert result.reason == "exhaustion requires a level in 1..6"
    assert not fighter.has_condition(ConditionType.EXHAUSTED)
    assert "condition_applied" not in _types(collector)


# --- R4 recovery machinery: repeat saves and duration expiry --------------------


def test_condition_recovery_and_expiry() -> None:
    """SRD 5.2, ch. 9 conditions end by successful repeat saves or by
    duration. A poisoned goblin with a Constitution save (DC 13) fails the
    first end-of-turn save (natural 8) and keeps the condition, then passes
    the second (natural 18) and loses it with reason "recovered". A blinded
    goblin carrying a 2-round duration and no save machinery ticks one round
    per turn end and expires at zero with reason "removed"."""
    fighter = _fighter()
    goblin = _goblin()
    # init x2 (unpinned); then two recovery saves at the goblin's turn ends:
    # the first fails (natural 8), the second passes (natural 18).
    seed = _seed_after(2, [8, 18])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, goblin,
        ActiveCondition(
            type=ConditionType.POISONED,
            source_id=fighter.id,
            save_ability=AbilityType.CONSTITUTION,
            save_dc=13,
        ),
    )

    engine.advance_turn(game, combat, collector)  # the goblin's turn
    engine.advance_turn(game, combat, collector)  # save 1 at the goblin's turn end
    requested = _last(collector, "recovery_save_requested")
    assert requested.payload["condition_type"] == "poisoned"
    assert requested.payload["ability"] == "constitution"
    assert requested.payload["dc"] == 13
    first = _last(collector, "recovery_save_resolved")
    assert first.payload["condition_type"] == "poisoned"
    assert first.payload["roll"] == 8
    assert first.payload["success"] is False
    assert goblin.has_condition(ConditionType.POISONED)  # failure keeps it

    engine.advance_turn(game, combat, collector)  # the fighter's next turn
    engine.advance_turn(game, combat, collector)  # save 2 at the goblin's turn end
    second = _last(collector, "recovery_save_resolved")
    assert second.payload["roll"] == 18
    assert second.payload["success"] is True
    assert not goblin.has_condition(ConditionType.POISONED)
    removed = _last(collector, "condition_removed")
    assert removed.payload["condition_type"] == "poisoned"
    assert removed.payload["reason"] == "recovered"

    # Duration expiry: a 2-round blinded condition with no save machinery
    # ticks at each turn end and is removed with reason "removed" at zero.
    fighter = _fighter()
    goblin = _goblin()
    # init x2; the two turn ends tick the duration (no d20 rolls).
    seed = _seed_with_rolls([15, 3])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    _apply(
        engine, game, combat, collector, goblin,
        ActiveCondition(type=ConditionType.BLINDED, rounds_remaining=2),
    )
    assert goblin.conditions[0].rounds_remaining == 2

    engine.advance_turn(game, combat, collector)  # the fighter's turn ends
    engine.advance_turn(game, combat, collector)  # the goblin's turn ends: tick 1
    assert goblin.conditions[0].rounds_remaining == 1
    assert "condition_removed" not in _types(collector)
    engine.advance_turn(game, combat, collector)  # the fighter's turn ends
    engine.advance_turn(game, combat, collector)  # the goblin's turn ends: tick 2
    assert not goblin.has_condition(ConditionType.BLINDED)
    expired = _last(collector, "condition_removed")
    assert expired.payload["condition_type"] == "blinded"
    assert expired.payload["reason"] == "removed"
