# tests/conformance/test_skills_conformance.py
"""R6 skill conformance: the skill list, proficiency, and contested checks.

Every case is a rulebook play through the public entry points (SkillType,
passive_score, CombatEngine's resolvers) with seeded dice; golden values are
transcribed from SRD 5.2 (CC-BY-4.0) — never echoed from the implementation.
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
    scene as _scene,
)
from conformance._helpers import (
    seed_after as _seed_after,
)
from domain.character.character import Character
from domain.rules.actions import ActionType, GenericActionProposal
from domain.rules.conditions import ConditionType
from domain.rules.skills import SKILL_ABILITY, SkillType, passive_score

# SRD 5.2, ch. 7 "Proficiencies": the skill list and the ability each check
# uses. Eighteen skills; the mapping is the SRD's, transcribed as literals.
SRD_SKILL_ABILITY: dict[str, str] = {
    "acrobatics": "dexterity",
    "animal_handling": "wisdom",
    "arcana": "intelligence",
    "athletics": "strength",
    "deception": "charisma",
    "history": "intelligence",
    "insight": "wisdom",
    "intimidation": "charisma",
    "investigation": "intelligence",
    "medicine": "wisdom",
    "nature": "intelligence",
    "perception": "wisdom",
    "performance": "charisma",
    "persuasion": "charisma",
    "religion": "intelligence",
    # Documented deviation (R6 spec §2): the SRD spells this "Sleight of
    # Hand"; the shipped enum value is "slight_of_hand" — pinned as shipped.
    "slight_of_hand": "dexterity",
    "stealth": "dexterity",
    "survival": "wisdom",
}


def _proficient_fighter(*skills: SkillType) -> Character:
    """The standard fighter carrying a chosen proficiency set."""
    fighter = _fighter()
    fighter.skill_proficiencies = frozenset(skills)
    return fighter


def _check(actor: Character, skill: SkillType, dc: int = 10) -> GenericActionProposal:
    return GenericActionProposal(
        actor_id=actor.id,
        action_type=ActionType.ABILITY_CHECK,
        skill=skill,
        dc=dc,
    )


# --- the skill list and its ability mapping ------------------------------------


def test_skill_list_and_ability_mapping() -> None:
    """SRD 5.2, ch. 7 "Proficiencies": the game ships exactly the SRD's
    eighteen skills, each keyed to the ability its check uses."""
    assert {skill.value for skill in SkillType} == set(SRD_SKILL_ABILITY)
    shipped = {skill.value: ability.value for skill, ability in SKILL_ABILITY.items()}
    assert shipped == SRD_SKILL_ABILITY


# --- proficiency applies only to proficient skills -------------------------------


def test_proficiency_applies_only_to_proficient_skills() -> None:
    """SRD 5.2, ch. 7 "Proficiency": "you add your proficiency bonus to an
    ability check if you're using a skill you're proficient in" — and only
    then. The level-1 fighter (+2) is proficient in Athletics (STR +3 →
    modifier +5) but not in Survival (WIS +1 → modifier +1)."""
    fighter = _proficient_fighter(SkillType.ATHLETICS, SkillType.PERCEPTION)
    goblin = _goblin()
    # init x2 (unpinned); the Athletics check rolls 14, the Survival check
    # (the fighter's next turn) rolls 6.
    seed = _seed_after(2, [14, 6])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)

    assert engine.resolve(game, combat, _check(fighter, SkillType.ATHLETICS), collector).valid
    requested = _last(collector, "ability_check_requested")
    assert requested.payload["skill"] == "athletics"
    assert requested.payload["ability"] == "strength"  # the skill's ability
    athletics = _last(collector, "ability_check_resolved")
    assert athletics.payload["modifier"] == 5  # STR +3 + proficiency +2
    assert athletics.payload["roll"] == 14
    assert athletics.payload["total"] == 19
    assert athletics.payload["success"] is True  # 19 >= DC 10

    engine.advance_turn(game, combat, collector)  # the goblin's turn
    engine.advance_turn(game, combat, collector)  # the fighter's next turn
    assert engine.resolve(game, combat, _check(fighter, SkillType.SURVIVAL), collector).valid
    survival = _last(collector, "ability_check_resolved")
    assert _last(collector, "ability_check_requested").payload["skill"] == "survival"
    assert survival.payload["modifier"] == 1  # WIS +1, no proficiency
    assert survival.payload["roll"] == 6
    assert survival.payload["total"] == 7
    assert survival.payload["success"] is False  # 7 < DC 10


# --- passive scores ---------------------------------------------------------------


def test_passive_scores_are_ten_plus_modifier() -> None:
    """SRD 5.2, ch. 7 "Passive Scores": 10 + the check's modifier — and the
    proficiency bonus when the skill is proficient. The fighter (WIS +1,
    INT +0, STR +3, proficiency +2): Perception (proficient) 13,
    Investigation (not proficient) 10, Athletics (proficient) 15."""
    fighter = _proficient_fighter(SkillType.PERCEPTION, SkillType.ATHLETICS)
    assert passive_score(fighter, SkillType.PERCEPTION) == 13  # 10 + 1 + 2
    assert passive_score(fighter, SkillType.INVESTIGATION) == 10  # 10 + 0
    assert passive_score(fighter, SkillType.ATHLETICS) == 15  # 10 + 3 + 2

    # Documented deviation: the SRD's "-5 if the creature has disadvantage"
    # passive rule is not implemented — passive_score carries no mode/flag,
    # so a disadvantaged creature's passive score is not reduced (R6 gap).
    assert "mode" not in passive_score.__code__.co_varnames


# --- the contested special actions: grapple and shove -----------------------------


def test_grapple_and_shove_contest_per_srd() -> None:
    """SRD 5.2, ch. 9 Grapple/Shove: STR (Athletics) contested by the
    target's best of Athletics/Acrobatics; success grapples (speed 0) /
    knocks prone; a tie keeps the status quo (the defender wins)."""
    fighter = _proficient_fighter(SkillType.ATHLETICS)  # STR +3 + prof +2 = +5
    goblin = _goblin()  # Acrobatics (DEX +2) beats Athletics (STR -1): best +2

    # Success: the fighter's 15 (total 20) beats the goblin's 8 (total 10).
    seed = _seed_after(2, [15, 8])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    proposal = GenericActionProposal(
        actor_id=fighter.id, action_type=ActionType.GRAPPLE, target_id=goblin.id
    )
    assert engine.resolve(game, combat, proposal, collector).valid
    contested = _last(collector, "grapple_contested")
    assert contested.payload["actor_id"] == str(fighter.id)
    resolved = _last(collector, "grapple_resolved")
    assert resolved.payload["a_roll"] == 15
    assert resolved.payload["a_total"] == 20  # 15 + Athletics 5
    assert resolved.payload["b_roll"] == 8
    assert resolved.payload["b_total"] == 10  # 8 + the goblin's best skill +2
    assert resolved.payload["success"] is True
    assert goblin.has_condition(ConditionType.GRAPPLED)
    condition = goblin.conditions[0]
    assert condition.type is ConditionType.GRAPPLED
    assert condition.source_id == fighter.id  # the fighter is the grappler
    # The defender's BEST of Athletics/Acrobatics is used: with the
    # attacker's 10 (total 15) against the goblin's 15, Acrobatics (17)
    # beats the attacker but Athletics (14) would not — the defender wins.
    fighter = _proficient_fighter(SkillType.ATHLETICS)
    goblin = _goblin()
    seed = _seed_after(2, [10, 15])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id, action_type=ActionType.GRAPPLE, target_id=goblin.id
        ),
        collector,
    ).valid
    resolved = _last(collector, "grapple_resolved")
    assert resolved.payload["a_total"] == 15  # 10 + 5
    assert resolved.payload["b_total"] == 17  # 15 + Acrobatics 2 (best-of)
    assert resolved.payload["success"] is False
    assert not goblin.has_condition(ConditionType.GRAPPLED)

    # A tie keeps the status quo: 4 (total 9) vs 7 (total 9) — the defender
    # wins and the goblin is not grappled.
    fighter = _proficient_fighter(SkillType.ATHLETICS)
    goblin = _goblin()
    seed = _seed_after(2, [4, 7])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id, action_type=ActionType.GRAPPLE, target_id=goblin.id
        ),
        collector,
    ).valid
    resolved = _last(collector, "grapple_resolved")
    assert resolved.payload["a_total"] == resolved.payload["b_total"] == 9
    assert resolved.payload["success"] is False
    assert not goblin.has_condition(ConditionType.GRAPPLED)

    # Shove: the same contest; success knocks the target prone. A second
    # play with the defender's rolls winning leaves the target standing.
    fighter = _proficient_fighter(SkillType.ATHLETICS)
    goblin = _goblin()
    seed = _seed_after(2, [15, 8])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id, action_type=ActionType.SHOVE, target_id=goblin.id
        ),
        collector,
    ).valid
    resolved = _last(collector, "shove_resolved")
    assert resolved.payload["a_total"] == 20  # 15 + 5
    assert resolved.payload["b_total"] == 10  # 8 + 2
    assert resolved.payload["success"] is True
    assert goblin.has_condition(ConditionType.PRONE)

    fighter = _proficient_fighter(SkillType.ATHLETICS)
    goblin = _goblin()
    seed = _seed_after(2, [5, 15])
    game, engine, combat, collector = _scene(seed, fighter, goblin, first=fighter)
    assert engine.resolve(
        game,
        combat,
        GenericActionProposal(
            actor_id=fighter.id, action_type=ActionType.SHOVE, target_id=goblin.id
        ),
        collector,
    ).valid
    resolved = _last(collector, "shove_resolved")
    assert resolved.payload["a_total"] == 10  # 5 + 5
    assert resolved.payload["b_total"] == 17  # 15 + 2
    assert resolved.payload["success"] is False
    assert not goblin.has_condition(ConditionType.PRONE)
