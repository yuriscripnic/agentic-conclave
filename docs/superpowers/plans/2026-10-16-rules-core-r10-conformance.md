# R10 Conformance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close Part II with a seeded SRD 5.2 conformance suite, a property suite, structural no-LLM gates, and a generated rules-coverage report.

**Architecture:** End-to-end conformance cases through public entry points (resolvers, engine, services) per R1-R9 area; fixed-seed property loops (no property framework); an AST-based dependency gate; a pure report function over the loaded ruleset rendered to a committed, freshness-pinned `docs/rules-coverage.md`.

**Tech Stack:** Python 3, pytest, existing domain/ruleset code only; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-16-rules-core-r10-conformance-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; seeded determinism; domain purity (domain imports nothing from application/ai/infrastructure/interfaces).
- The conformance suite never imports `ai/` or `interfaces/`; no network clients anywhere under `tests/conformance/`.
- No new third-party dependencies; no property framework — fixed seed lists, deterministic loops.
- Reused error codes only; no new error types.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- Run the full suite (`pytest -q`) before each task's final commit; the suite must stay green (currently 1217 passed, 3 deselected).
- R10 changes no game behavior: a conformance case that exposes a defect is fixed (smallest safe change), never skipped or weakened.

## Review Focus

1. **Golden values must come from SRD 5.2, not from the code** — every pinned table (slot tables, proficiency, XP thresholds, armor AC caps) is transcribed into the test with a comment naming its SRD table, so data drift in `data/rules/*.toml` fails the test instead of being echoed back. Test: each conformance module's golden constants are literals in the test file (pinned in Tasks 2-5).
2. **The no-LLM gate must catch real leaks, not grep noise** — an AST walk over `src/domain/` for `ai`/`application`/`infrastructure`/`interfaces` imports, proven against a deliberately seeded violation. Test: Task 1, `test_gate_catches_a_seeded_violation`.
3. **Replay determinism must fail loudly on unseeded randomness** — same seed → byte-identical event stream; different seed → different stream. Test: Task 5, `test_same_seed_replays_identically` / `test_different_seed_diverges`.
4. **A stale coverage report must fail CI** — the freshness test regenerates `docs/rules-coverage.md` and fails on any diff. Test: Task 6, `test_rules_coverage_report_is_fresh`.
5. **Documented deviations stay visible** — each §3 deviation from the spec is asserted in its owning conformance module with a comment naming the deviation, so "unimplemented" can never silently become "broken". Test: distributed; the coverage report's deviations section is pinned in Task 6.

---

## File Structure

```text
tests/conformance/__init__.py
tests/conformance/_gates.py                     # AST import walker (test infra)
tests/conformance/test_gates.py                 # §6 structural gates
tests/conformance/test_grid_conformance.py      # R1
tests/conformance/test_actions_conformance.py   # R2/R3
tests/conformance/test_conditions_conformance.py# R4
tests/conformance/test_death_conformance.py     # R5
tests/conformance/test_skills_conformance.py    # R6
tests/conformance/test_inventory_conformance.py # R7
tests/conformance/test_progression_conformance.py# R8
tests/conformance/test_spell_conformance.py     # R9
tests/conformance/properties/__init__.py
tests/conformance/properties/_play.py           # seeded random-legal-action driver
tests/conformance/properties/test_replay_determinism.py
tests/conformance/properties/test_state_invariants.py
tests/conformance/properties/test_template_asymmetry_pins.py
src/infrastructure/rules/coverage_report.py     # report data + markdown renderer
docs/rules-coverage.md                          # generated, committed
tests/docs/test_rules_coverage.py               # freshness gate
docs/superpowers/plans/README.md                # row 23 → Complete (Task 6)
```

### Task 1: Structural gates + scaffold

**Files:**
- Create: `tests/conformance/__init__.py`, `tests/conformance/_gates.py`, `tests/conformance/test_gates.py`

**Interfaces:**
- Produces: `_gates.imports_of(tree_paths: list[str]) -> dict[str, set[str]]` — maps module relpath → set of top-level imported names, via `ast` walk; `test_gates.py` uses it to assert no `ai`/`application`/`infrastructure`/`interfaces` import appears under `src/domain/`, and no `ai`/`interfaces`/`httpx`/`openai` import under `tests/conformance/`.

- [ ] **Step 1: Write the failing tests** — `test_domain_imports_no_outer_layers` (walk `src/domain/`, assert none of the four names appear); `test_conformance_imports_no_llm` (walk `tests/conformance/`, assert none of `ai`, `interfaces`, `httpx`, `openai`); `test_gate_catches_a_seeded_violation` — write a tmp module importing `ai.models` into a tmp dir, point the walker at it, assert it is reported (walker must accept explicit paths to be testable).
- [ ] **Step 2: FAIL** → **Step 3: implement `_gates.py`** (AST walk, top-level `ast.Import`/`ast.ImportFrom` names only; `if TYPE_CHECKING` imports count — they are still imports) → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `test(conformance): structural no-LLM and layer gates for the rules core`.

### Task 2: R1-R3 conformance

**Files:**
- Create: `tests/conformance/test_grid_conformance.py`, `tests/conformance/test_actions_conformance.py`

**Interfaces:**
- Consumes: Board/templates/resolvers/engine from R1-R3 code (public entry points only).
- Produces: conformance pins per spec §2 first two bullets.

- [ ] **Step 1: Write the failing cases** — grid: `test_diagonal_rule_is_5_10_5` (pinned path distances), `test_cover_adds_two_and_half_adds_five_through_a_real_attack` (seeded attacks over the AC boundary), `test_line_of_sight_blocks_a_seeded_attack`, `test_reach_boundary_five_vs_ten_feet`, `test_template_geometry_pins` (sphere inclusion radius, cube anchor, line width symmetric, cone ties included, walls block — one case per template). actions: `test_every_action_type_resolves_with_its_event` (loop `ActionType`, assert resolver + event, no dead members), `test_action_economy_across_a_round`, `test_dash_dodge_disengage_hide_help_search_use_item_ready_per_srd` (one seeded case per inert action asserting the SRD-stated effect).
- [ ] **Step 2: FAIL** (any case that already passes on existing behavior passes immediately — record which; that is conformance, not a miss) → **Step 3: fix exposed defects only** → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `test(conformance): grid and action conformance cases`.

### Task 3: R4-R5 conformance

**Files:**
- Create: `tests/conformance/test_conditions_conformance.py`, `tests/conformance/test_death_conformance.py`

**Interfaces:**
- Consumes: R4 condition machinery, R5 life/death/rests.
- Produces: per-condition mechanical-effect pins; the full down-and-recover cycle.

- [ ] **Step 1: Write the failing cases** — one test per implemented condition asserting its SRD effect at its resolution point (blinded, frightened, grappled, incapacitated, invisible, paralyzed, petrified, poisoned, prone, restrained, stunned, unconscious) + `test_condition_recovery_and_expiry`; death: `test_dying_cycle_three_fails_three_successes`, `test_damage_at_zero_adds_a_fail_crit_adds_two`, `test_massive_damage_kills_instantly`, `test_medicine_stabilization_dc_10`, `test_healing_wakes_at_one`, `test_short_rest_spends_hit_dice`, `test_long_rest_restores_hp_hit_dice_and_slots`.
- [ ] **Step 2: FAIL** → **Step 3: fix exposed defects only** → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `test(conformance): condition and life-death conformance cases`.

### Task 4: R6-R8 conformance

**Files:**
- Create: `tests/conformance/test_skills_conformance.py`, `tests/conformance/test_inventory_conformance.py`, `tests/conformance/test_progression_conformance.py`

**Interfaces:**
- Consumes: R6 CheckResolver, R7 inventory/AC, R8 progression + `classes.toml`/`weapons.toml` data.
- Produces: skill/armor/progression golden-table pins.

- [ ] **Step 1: Write the failing cases** — skills: `test_skill_list_and_ability_mapping`, `test_proficiency_applies_only_to_proficient_skills`, `test_passive_scores_are_ten_plus_modifier`, `test_grapple_and_shove_contest_per_srd`. inventory: `test_unarmored_ac_is_ten_plus_dex`, `test_armor_ac_caps_match_item_data` (golden caps transcribed from SRD 5.2 armor table, cross-checked against `weapons.toml`/item data), `test_consumables_are_consumed`, `test_carry_capacity_blocks_overload`. progression: for each supported class `test_<class>_progression_table` pinning XP thresholds, proficiency +2…+6, hit dice, ASI levels 4/8/12/16/19, feature-unlock levels — transcribed from SRD 5.2 with the table named in a comment.
- [ ] **Step 2: FAIL** → **Step 3: fix exposed defects only** → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `test(conformance): skills, inventory, and progression conformance cases`.

### Task 5: R9 spell conformance + property suite

**Files:**
- Create: `tests/conformance/test_spell_conformance.py`, `tests/conformance/properties/__init__.py`, `tests/conformance/properties/_play.py`, `tests/conformance/properties/test_replay_determinism.py`, `tests/conformance/properties/test_state_invariants.py`, `tests/conformance/properties/test_template_asymmetry_pins.py`

**Interfaces:**
- Consumes: R9 spell math/slots/templates/concentration; Task 1 gates.
- Produces: `_play.run_seeded_combat(seed: int, turns: int) -> list[dict]` — a seeded driver that picks legal ActionType members from a PRNG and returns the event stream as payload dicts; the two property modules consume it.

- [ ] **Step 1: Write the failing cases** — spells: `test_full_caster_slot_tables_match_srd` (wizard+cleric 1-20, transcribed), `test_cantrips_and_prepared_counts_match_srd`, `test_spell_dc_and_attack_bonus_formulas`, `test_upcast_scaling_fireball_7d6_at_slot_4`, `test_concentration_save_dc_is_max_ten_or_half`, `test_one_template_case_per_spell_type`, `test_active_deferred_split_matches_curation` (spell_coverage() == pinned (44, 241) and wish deferred). properties: `test_same_seed_replays_identically` / `test_different_seed_diverges` (20 fixed seeds); invariants: HP/dying consistency, slot bounds, no conditions on dead, single concentration, damage-event sums == HP lost; `test_even_line_widths_and_walled_sphere_vs_cube` (the Task-4-unpinned corners).
- [ ] **Step 2: FAIL** → **Step 3: implement `_play.py`** (seeded legal-action driver; no LLM, no network) and fix exposed defects → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `test(conformance): spell conformance and seeded property suites`.

### Task 6: Coverage report + freshness gate + exit

**Files:**
- Create: `src/infrastructure/rules/coverage_report.py`, `docs/rules-coverage.md`, `tests/docs/test_rules_coverage.py`
- Modify: `docs/superpowers/plans/README.md` (row 23 → Complete)

**Interfaces:**
- Consumes: loaded TomlRuleset, `spell_coverage()`, ActionType registry, condition/skill/class registries.
- Produces: `build_coverage_report(ruleset) -> str` (deterministic markdown); freshness test; row 23 Complete.

- [ ] **Step 1: Write the failing tests** — `test_report_is_deterministic` (two builds byte-equal), `test_report_sections_present` (actions/conditions/skills/classes/spells/deviations sections per spec §5), `test_report_lists_documented_deviations` (each §3 deviation named), `test_rules_coverage_report_is_fresh` (regenerate, compare to committed `docs/rules-coverage.md`).
- [ ] **Step 2: FAIL** → **Step 3: implement `coverage_report.py`**, generate and commit `docs/rules-coverage.md` → **Step 4: PASS** →
- [ ] **Step 5: full suite + commit** — `feat(rules): rules-coverage report with freshness gate`.
- [ ] **Step 6: Update `docs/superpowers/plans/README.md` row 23 → Complete** (row 24 Bridge stays Planned) and commit — `docs(plans): mark R10 conformance complete`.

## Self-Review Checklist (run before execution)

- Spec §2 per-area modules map to Tasks 2-5. ✔
- Spec §3 deviations pinned in owning modules (Review Focus 5). ✔
- Spec §4 properties map to Task 5. ✔
- Spec §5 report maps to Task 6; §6 gates map to Task 1. ✔
- No step writes a function body the signature+tests already determine. ✔
