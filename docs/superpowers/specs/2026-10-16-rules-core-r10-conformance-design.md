# R10 Conformance — design

Programme: Rules Core (R1-R10), item R10 — the gate that closes Part II.

Authorities: `docs/Agentic Conclave-Implementation Plan.md` (Part II, R10),
CLAUDE.md, and the exit criteria of R1-R9. The R9 SDD ledger's
`pinned-for-R10` items are inputs to §3 and §5.

## 1. Scope

A seeded SRD 5.2 conformance suite plus a property suite, a generated
rules-coverage report, and structural no-LLM/dependency gates. R10 changes no
game behavior: where a conformance case exposes a real defect, the defect is
fixed (smallest safe change) and the case stays; cases are never skipped or
weakened to pass.

The suite is the Part II exit gate: it pins that the deterministic core
matches SRD 5.2 for everything R1-R9 shipped, that invariants hold under
seeded randomized play, and that the coverage of the ruleset is written down
where a human can read it.

Out of scope: LLM behavior (the suite never imports `ai/`), Part III code,
new rules content beyond what R1-R9 shipped, hypothesis/property-framework
dependencies (seeded loops only).

## 2. Conformance suite (`tests/conformance/`)

End-to-end through public entry points (resolvers, engine, application
services) — conformance cases read like rulebook plays, not unit tests of
internals. Every case is seeded; golden values come from SRD 5.2 tables
pinned in the test file as data (with a comment naming the SRD table).

Per R-area, one module each:

- `test_grid_conformance.py` (R1) — 5e diagonal rule (5-10-5) over a long
  path; cover +2/+5 AC through a real attack; line-of-sight blocking; reach
  boundary (5 ft vs 10 ft weapon); template geometry: sphere radius inclusion,
  cube anchoring, line width symmetric about the ray, cone ±45° ties included,
  walls block templates (line of effect).
- `test_actions_conformance.py` (R2/R3) — every `ActionType` member resolves
  through its resolver with the right event (no dead enum values); action /
  bonus / reaction economy across a round; the nine inert actions behave per
  SRD (Dash doubles speed, Disengage prevents opportunity attacks, Dodge
  grants disadvantage to attackers, Hide vs passive Perception, Ready holds,
  Search, Use Item, Help grants advantage, Ability Check).
- `test_conditions_conformance.py` (R4) — one case per implemented SRD
  condition asserting its mechanical effect at its resolution point (blinded →
  disadvantage attacks/dexterity saves; frightened; grappled speed 0;
  incapacitated; invisible; paralyzed (incapacitated + melee-in crit +
  advantage); petrified; poisoned; prone; restrained; stunned; unconscious),
  plus repeat-save recovery and duration expiry per the R4 machinery.
- `test_death_conformance.py` (R5) — 0 HP → unconscious + dying; death saves
  3/3 with ties continuing; damage at 0 adds a fail (crit adds two); massive
  damage instant death; Medicine stabilization DC 10; healing to 1+ wakes;
  short rest hit-dice spend; long rest restores HP + half hit dice + (R9)
  spell slots.
- `test_skills_conformance.py` (R6) — skill list and ability mapping; only
  proficient skills add proficiency; passive Perception/Investigation =
  10 + modifier (−5 disadvantage rule if implemented, else documented);
  grapple/shove contested checks per SRD DCs.
- `test_inventory_conformance.py` (R7) — unarmored AC 10 + Dex; armor base +
  max-Dex caps (pinned from `weapons.toml`/item data); don/doff action cost;
  consumables consumed on use; carry capacity 15 × STR blocks overload.
- `test_progression_conformance.py` (R8) — for each supported class
  (fighter, rogue, wizard, cleric): XP thresholds 1→20 from `classes.toml`,
  proficiency +2…+6 at the SRD levels, hit-dice accumulation, ASI levels
  (4/8/12/16/19), class feature unlocks pinned per class table.
- `test_spell_conformance.py` (R9) — full-caster slot table per level pinned
  for wizard and cleric (cantrips_known and prepared_count arrays from
  `classes.toml` match the SRD tables); DC = 8 + ability mod + prof and
  attack = ability mod + prof; upcast +1 die per level (fireball 7d6 at slot
  4); concentration save DC = max(10, damage//2); AoE template squares for
  one spell per template type; the active/deferred split matches the SRD
  curation (`spell_coverage()` counts equal the pinned counts).

## 3. Documented-deviations register

SRD deviations that R1-R9 deliberately shipped are pinned as such in the
conformance cases (the test asserts the shipped behavior and carries a
comment naming the deviation), so R10 documents rather than hides them:

- thunderwave push is unimplemented (R9 Task 6);
- "creatures of your choice" resolves to everyone-but-caster, per-creature
  independent damage rolls (R9 Task 6);
- bless d4 does not apply to death saving throws (R9 Task 10);
- guiding bolt's advantage rider deferred; resolves as plain
  spell_attack_damage (R9 Task 1);
- corner-touch exemption in `_cell_blocks` vs the "no corner-peeking"
  template docstring (R9 Task 4);
- even line widths and origin-walled sphere/cube asymmetry are pinned by the
  property cases in §4 rather than left ambiguous (R9 Task 4).

## 4. Property suite (`tests/conformance/properties/`)

No property framework — fixed seed lists, deterministic loops:

- `test_replay_determinism.py` — for N fixed seeds (e.g. 20), a scripted
  random-legal-action combat (actions drawn from a seeded PRNG over legal
  ActionType members) produces a byte-identical event stream when re-run
  with the same seed, and a different stream for a different seed.
- `test_state_invariants.py` — across the same seeded runs: HP never below
  the dying representation, never negative below death handling; slot usage
  never negative and never above the table; a dead character acquires no new
  conditions; concentration holds at most one spell; event totals match state
  deltas (damage events sum to HP lost, healing events to HP gained).
- `test_template_asymmetry_pins.py` — the R9 Task 4 unpinned corners: even
  line widths' square counts, origin-walled sphere vs cube exclusion sets.

## 5. Rules-coverage report

`src/infrastructure/rules/coverage_report.py` — a pure function over the
loaded ruleset + domain registries producing report data; a small renderer
formats `docs/rules-coverage.md`. Sections:

- actions: every `ActionType` member → its resolver (or "deferred" with
  reason);
- conditions: implemented SRD conditions vs the SRD 5.2 condition list;
- skills: implemented list vs SRD 5.2 skill list;
- classes: supported classes and their shipped features (extra attack,
  sneak attack, spellcasting…);
- spells: active count / deferred count by first deferred reason (from
  `spell_coverage()`), naming the vocabulary gap each bucket represents;
- documented deviations: the §3 register, rendered.

Freshness is enforced the way the roadmap-consistency test works:
`tests/docs/test_rules_coverage.py` regenerates the report and fails if it
differs from the committed file. The report is committed in the R10 exit
commit and referenced from the plans README row-23 completion note.

## 6. No-LLM and dependency gates

Structural tests in `tests/conformance/test_gates.py`:

- no module under `src/domain/` imports `ai`, `application`,
  `infrastructure`, or `interfaces` (AST walk, not grep — comment strings
  and names must not false-positive);
- no module under `tests/conformance/` imports `ai` or `interfaces`
  (conformance speaks to the domain and the ruleset loader only);
- the suite imports no network client (`httpx`, `openai`, …) anywhere under
  `tests/conformance/`.

These are the machine-checkable form of the R10 exit line: "the suite is the
gate; no LLM anywhere in it."

## 7. Errors

No new error types. Conformance failures are ordinary test failures.

## 8. Testing

R10 is itself tests; its "unit" tests are the structural gates in §6 (they
assert on the walker logic, e.g. an intentionally seeded violation string in
a tmp tree is caught). The full suite must stay green; the conformance suite
runs in CI time comparable to the existing integration scenario.

## 9. Failure modes pinned

- A rules-data drift (someone edits `spells.toml`/`classes.toml` away from
  SRD) fails the conformance golden-value tests, not just the loader schema.
- A domain-purity leak (new import of `ai/` in `src/domain/`) fails the
  structural gate at test time, not at architecture review.
- A stale `docs/rules-coverage.md` fails the freshness test.
- A nondeterministic change (unseeded RNG reaching the engine) fails the
  replay-determinism property.
