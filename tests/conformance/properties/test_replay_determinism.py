# tests/conformance/properties/test_replay_determinism.py
"""Replay determinism: the same seed replays byte-identically (R10 spec §4).

A nondeterministic change (unseeded RNG reaching the engine) fails here.
No property framework — fixed seed lists, deterministic loops.
"""

from __future__ import annotations

import json

from conformance.properties._play import run_seeded_combat

#: The fixed seed list (R10 spec §4: e.g. 20 seeds).
SEEDS: tuple[int, ...] = tuple(range(101, 121))

TURNS = 30


def _serialized(seed: int) -> str:
    """The run's event stream as deterministic JSON (byte-comparable)."""
    return json.dumps(run_seeded_combat(seed, TURNS), sort_keys=True)


def test_same_seed_replays_identically() -> None:
    """Every fixed seed replays byte-identically: same events, same order,
    same payloads (json with sorted keys, so dict order cannot flake)."""
    for seed in SEEDS:
        first = _serialized(seed)
        second = _serialized(seed)
        assert first == second, seed


def test_different_seed_diverges() -> None:
    """A different seed produces a different stream: every adjacent seed
    pair differs, and the 20 seeds do not all collapse onto one stream."""
    streams = {seed: _serialized(seed) for seed in SEEDS}
    assert len(set(streams.values())) == len(SEEDS)
    for seed in SEEDS:
        assert streams[seed] != _serialized(seed + 1), seed
