# Bridge — design

Programme: Rules Core (R1-R10) + Bridge — the final Part II item. When the
Bridge exits, Part III unfreezes.

Authorities: `docs/Agentic Conclave-Implementation Plan.md` (Part II, Bridge),
CLAUDE.md, R10's conformance suite (now the standing gate), and the R9/R10 SDD
ledgers' carry-in notes.

## 1. Scope

The Part III agent stack was built against the pre-Rules-Core domain: agents
see name/defeated opponent briefs and may take exactly one action (attack).
The domain now has a battle grid, typed conditions with mechanical effects,
spellcasting (slots, prepared spells, `cast_spell`), bonus actions, and
movement. The Bridge re-integrates the agents onto those interfaces:

- perception carries what the new domain makes knowable — positions,
  distances, observable conditions, spell readiness — under the §20
  information-asymmetry rule;
- the agent decision vocabulary grows from attack-only to the shipped action
  set (attack, move, cast_spell, dash, dodge, disengage);
- the deterministic fallback policy becomes grid-aware;
- enemies play through the same pipeline as party agents (retiring the
  R9 scenario's "attacks first, never moves" MVP policy);
- Part III's frozen status is lifted in the roadmap documents.

Out of scope: new agent capabilities beyond the shipped domain vocabulary
(no memory upgrades, no context-builder rewrite, no new LLM features), new
domain rules (R10 pins the shipped behavior), provider work, evaluation
framework expansion. The frozen-adapter licence ends with the Bridge;
Part III plans 3-12 resume as-is afterward.

## 2. Perception

`AgentPerception` gains:

- `self_square: Square | None` and per-opponent `square: Square | None` +
  `distance_ft: int | None` (Chebyshev × 5 ft, the R1 rule) — None when the
  actor or opponent is not on the board;
- `observable_conditions: tuple[str, ...]` per opponent — the conditions a
  reasonable observer can see (paralyzed, prone, restrained, unconscious,
  stunned, grappled, petrified); hidden-state conditions are not exposed;
- `prepared_spells: tuple[str, ...]` and remaining spell slots (own only) —
  from the actor's `CharacterView`.

Opponent HP/AC stay hidden (existing rule). Opponent squares are visible:
combatants on a battle map can see where bodies are (line-of-sight masking is
a future refinement, out of Bridge scope — documented).

## 3. Decision vocabulary

`ATTACK_DECISION_SCHEMA` becomes `DECISION_SCHEMA`: one object with
`action_type` ∈ {attack, move, cast_spell, dash, dodge, disengage}:

- attack: `target_id` (unchanged semantics);
- move: `square: [x, y]` (integers, on-board, validated by the engine);
- cast_spell: `spell_id` (from the actor's prepared list), optional
  `target_id`, optional `slot_level` (1-9), optional `origin: [x, y]` and
  `direction` (n|e|s|w) for AoE spells;
- dash / dodge / disengage: no parameters.

`map_decision` builds the matching proposal type (`AttackProposal`,
`MoveProposal`, `SpellCastProposal`, `DashProposal`, `DodgeProposal`,
`DisengageProposal`). Agent-level mapping validates only what the perception
already carries (spell is prepared, target is a visible living opponent,
square is integer-paired); the rules engine remains the authority for
reach, LOS, slots, economy, and everything else (§2.1 — the LLM proposes).

The system prompt states the new vocabulary and keeps the structured-output
contract. The bounded-retry loop and fallback policy are unchanged in
mechanism.

## 4. Fallback policy

`first_living_opponent` becomes grid-aware: nearest living opponent by
distance (ties broken by id order); if no opponent is within the actor's
weapon reach and a move can close it, the fallback proposes a move toward the
nearest opponent (one step along the greedy path); if the actor is a caster
with a prepared damage cantrip in range, the fallback may cast it. The
fallback still only proposes — the engine validates. Spell-less fighters
never cast; casters never attack with a weapon they lack (the engine
rejects, the loop retries, the fallback is deterministic).

## 5. Enemy integration

The R9 integration scenario's enemy policy ("attacks the first living
opponent, never moves") is retired: enemies run through `AgentTurnService`
with scripted model gateways (the existing `ScriptedAgentGateway`
pattern) or the deterministic fallback, on the same grid, under the same
validation. The scenario proof (9d exit) is re-expressed so both sides play
by the full vocabulary; combat still ends deterministically.

## 6. Unfreezing Part III

With the Bridge merged:

- `docs/superpowers/plans/README.md`: rows 3-12 status changes from
  `Frozen (pending Rules Core)` to `Complete (unfrozen at the Bridge)`;
- the Part III "(Frozen (pending Rules Core))" annotations in the
  implementation-plan document's Phase 9-21 headings are removed;
- CLAUDE.md's gate sentence is historical text describing a condition —
  R10 + Bridge completion satisfies it; the document is not edited.

## 7. R10 carry-ins (folded into Bridge tasks)

- `src/domain/combat/engine.py` nat-20 stand-up block becomes a
  `heal_and_wake` call (the helper exists precisely to prevent wake-up
  drift);
- `TomlRuleset` gains a public `spells()` accessor; `coverage_report.py`
  and the spell conformance split test stop reading `ruleset._spells`;
- `tests/conformance/_gates.py` documents the network-client gate's exact
  bound (the two-name pin is deliberate) — one comment.

## 8. Errors

Reused error codes only; the agent layer's existing error types
(`InvalidAgentDecisionError`, `AgentRuntimeError`) are unchanged.

## 9. Testing

- Perception tests: field selection under information asymmetry (opponent
  conditions limited to the observable set; HP/AC never present); distances
  match the R1 rule; None handling off-board.
- Decision-mapping tests: each action type maps to the right proposal;
  agent-level rejections (unprepared spell, unknown target, malformed
  square) reject without touching the engine; the engine remains the only
  authority for reach/slots/economy.
- Fallback tests: nearest-opponent selection, move-toward, cantrip fallback
  for casters, no-cast for fighters.
- Integration: the re-expressed scenario — party and enemies both through
  the agent pipeline, on the grid, with spells and conditions in play,
  deterministic end.
- The full suite and the R10 conformance suite stay green throughout.

## 10. Failure modes pinned

- An agent prompt can never see opponent HP/AC or hidden conditions
  (asymmetry test).
- An agent decision can never mutate state directly — every path goes
  through `submit_action` → engine validation (existing tests continue to
  pin this; the new action types get the same pins).
- The fallback never proposes an illegal action (engine-validated in test).
- Enemies and party agents run the identical pipeline (no second decision
  path).
