# tests/conformance/properties/test_state_invariants.py
"""State invariants across the seeded runs (R10 spec §4).

The same seeded plays the determinism property runs, checked against the
engine's own invariants: HP and the dying representation agree, slot usage
stays within the ruleset's table, the dead acquire nothing, concentration
holds at most one spell, and the event totals match the state deltas.
"""

from __future__ import annotations

from collections import defaultdict

from conformance.properties._play import _DATA, _run_full
from domain.rules.conditions import ConditionType
from domain.rules.spells import slot_totals
from infrastructure.rules.loader import load_ruleset

#: The same fixed seed list the determinism property runs.
SEEDS = tuple(range(101, 121))
TURNS = 30


def _runs():
    for seed in SEEDS:
        yield seed, _run_full(seed, TURNS)


def test_hp_never_below_the_dying_representation() -> None:
    """HP is never negative, and a 0-hp character is exactly where the R5
    machinery put them: dying (a tracker), stabilized (unconscious), or
    confirmed dead — never a bare 0 hp with no representation."""
    for seed, run in _runs():
        for character_id, character in run.game.characters.items():
            hp = character.hit_points.current
            assert hp >= 0, (seed, str(character_id), hp)
            if hp == 0:
                represented = (
                    character_id in run.combat.dying
                    or character.is_dead()
                    or character.has_condition(ConditionType.UNCONSCIOUS)
                )
                assert represented, (seed, str(character_id))
        # Per damage event, hp never dipped below zero.
        for event in run.events:
            if event["event_type"] == "damage_applied":
                assert event["hp_after"] >= 0, (seed, event)


def test_slot_usage_never_negative_or_above_the_table() -> None:
    """A caster's spent slots stay within 0..table for their class level —
    the resolver's own bound, checked from the run's end state."""
    ruleset = load_ruleset(_DATA)
    for seed, run in _runs():
        for character in run.game.characters.values():
            used = character.spell_slots_used
            assert len(used) == 9
            assert all(count >= 0 for count in used), (seed, character.name)
            if character.character_class is None:
                assert not any(used), (seed, character.name)
                continue
            class_data = ruleset.character_class(character.character_class.value)
            if class_data.caster_type == "none":
                assert not any(used), (seed, character.name)
                continue
            totals = slot_totals(class_data.caster_type, character.level, ruleset)
            for level, count in enumerate(used, start=1):
                assert count <= totals[level - 1], (
                    seed, character.name, level, count, totals[level - 1]
                )


def test_dead_characters_acquire_no_new_conditions() -> None:
    """Once a character's death is recorded, no later event applies a
    condition to them (a corpse is out of the fight; validation refuses it)."""
    for seed, run in _runs():
        dead: set[str] = set()
        for event in run.events:
            if event["event_type"] == "character_defeated":
                dead.add(event["character_id"])
            elif event["event_type"] == "condition_applied":
                assert event["character_id"] not in dead, (seed, event)


def test_concentration_holds_at_most_one_spell() -> None:
    """Per caster, concentration starts and breaks alternate: a second
    start while one is held (without a break between) would be the SRD's
    auto-end rule failing. End state: at most one held id per character."""
    for seed, run in _runs():
        held: dict[str, str | None] = defaultdict(lambda: None)
        for event in run.events:
            if event["event_type"] == "concentration_started":
                character_id = event["character_id"]
                assert held[character_id] is None, (seed, event)
                held[character_id] = event["spell_id"]
            elif event["event_type"] == "concentration_broken":
                character_id = event["character_id"]
                assert held[character_id] == event["spell_id"], (seed, event)
                held[character_id] = None
        for character in run.game.characters.values():
            if character.concentrating_on is None:
                assert held[str(character.id)] is None, (seed, character.name)


def test_event_totals_match_state_deltas() -> None:
    """Within each run: the damage events' actual HP decrements minus the
    healing events' actual HP increments equal each character's observed HP
    change (level-up gains included, since they raise current HP too)."""
    for seed, run in _runs():
        delta: dict[str, int] = defaultdict(int)
        for event in run.events:
            kind = event["event_type"]
            if kind == "damage_applied":
                delta[event["character_id"]] -= (
                    event["hp_before"] - event["hp_after"]
                )
            elif kind == "healing_applied":
                delta[event["character_id"]] += (
                    event["hp_after"] - event["hp_before"]
                )
            elif kind == "level_gained":
                delta[event["character_id"]] += event["hp_gained"]
        for character_id, character in run.game.characters.items():
            key = str(character_id)
            observed = character.hit_points.current - run.initial_hp[key]
            assert delta[key] == observed, (seed, key, delta[key], observed)
