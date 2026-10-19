# Armor Equipment Data Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the R7 deviation "the armor item data file is missing": ship `armor.toml` (SRD 5.2 light/medium/heavy + shield), expose armor through the Ruleset port, give shields a slot, and route don/doff through data-driven items.

**Architecture:** One new pure-domain value object (`ArmorData`) behind the existing Ruleset port; one new data file parsed by the existing strict loader; `effective_ac` extended for the shield slot; one additive `add_item` keyword for data-driven armor. No resolver changes — AC consumers already read `effective_ac`.

**Tech Stack:** Python 3, pytest; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-19-armor-equipment-data-design.md` (the plan argues from it; executors read both)

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity; no new dependencies.
- SRD 5.2 CC-BY-4.0 content only; golden values transcribed from SRD ch. 5, never echoed from the implementation.
- Do not touch the PART II GATE / FROZEN ADAPTER LICENCE blocks (historical markers already landed); roadmap-consistency tests stay green.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.
- Full suite (`pytest -q`) green before each task's final commit (currently 1390 passed, 3 deselected, 1 warning). The R10 conformance suite and the coverage-report freshness gate stay green.
- **Keep every response SHORT (one line between tool calls)** — a prior agent died twice on the 32000 output-token cap. Commit incrementally.

## Review Focus

1. **Armored AC must come from the data file, not hand-built stats** — the conformance armor table iterates `ruleset.armors()`, not an inline dict. Test: Task 5, `test_armor_ac_caps_match_item_data` (rewritten to read the loaded ruleset).
2. **The shield is a real data row with SRD-fixed +2** — a shield row with any other `base_ac` fails at load. Test: Task 2, `test_loader_rejects_shield_base_ac_other_than_two`.
3. **Legacy behavior is untouched** — `armor_category=None` items, unarmored authored AC, and existing seeds behave exactly as today. Test: Task 3, `test_legacy_armor_item_behaves_unchanged`; the unmodified `test_unarmored_ac_is_ten_plus_dex`.
4. **Data-driven don cannot be subverted** — `add_item(armor_id=...)` with hand-supplied AC stats is rejected before any state change. Test: Task 4, `test_add_item_armor_path_rejects_hand_supplied_stats`.
5. **Deviation bookkeeping is honest** — the closed deviation line disappears from the report and the unarmored line states the narrowed scope. Test: Task 6, `tests/docs/test_rules_coverage.py` (regenerated file).

---

## File Structure

```text
src/domain/rules/armor.py                     # NEW: ArmorCategory, ArmorData (T1)
src/domain/character/inventory.py             # Item.armor_category + coherence (T1)
src/domain/rules/ruleset.py                   # Ruleset.armor() (T2)
src/infrastructure/rules/loader.py            # armor.toml parsing (T2)
data/rules/dnd5e-srd-5.2/armor.toml           # NEW: 13 SRD rows (T2)
src/domain/character/character.py             # equipped_shield slot (T3)
src/domain/rules/defense.py                   # shield-aware effective_ac (T3)
src/domain/rules/actions/generic.py           # shield slot routing (T3)
src/application/game_service.py               # add_item armor_id path (T4)
src/infrastructure/persistence/postgres/mapping.py  # shield round-trip (T4)
src/infrastructure/persistence/in_memory/     # shield round-trip (T4)
tests/domain/test_armor.py                    # NEW (T1)
tests/domain/test_inventory.py                # extend (T1)
tests/infrastructure/rules/test_ruleset_loader.py   # extend (T2)
tests/domain/test_ruleset_data_files.py       # extend (T2)
tests/domain/test_ruleset_port.py             # fake gains armor() (T2)
tests/application/test_game_service.py        # fake gains armor() (T2); extend (T4)
tests/domain/test_defense.py                  # extend (T3)
tests/domain/test_actions.py                  # extend (T3)
tests/infrastructure/test_in_memory_save.py   # extend (T4)
tests/infrastructure/test_postgres_mapping.py # extend (T4)
tests/conformance/test_inventory_conformance.py     # data-driven table (T5)
src/infrastructure/rules/coverage_report.py   # deviation text (T6)
docs/rules-coverage.md                        # regenerated (T6)
```

### Task 1: ArmorData domain model + Item armor_category

**Files:** New `src/domain/rules/armor.py`; modify `src/domain/character/inventory.py`; tests `tests/domain/test_armor.py` (new), `tests/domain/test_inventory.py` (extend).

**Interfaces:** Produces `ArmorCategory(StrEnum)` (light/medium/heavy/shield) and `ArmorData(armor_id: str, name: str, category: ArmorCategory, base_ac: int, dex_cap: int | None, weight_lbs: float)` with constructor validation (non-empty id/name, `base_ac >= 1`, `weight_lbs >= 0`, `dex_cap is None or dex_cap >= 0`, `category is SHIELD implies base_ac == 2`). `Item` gains `armor_category: ArmorCategory | None = None`; `_validate_coherence` rules: non-ARMOR items must have it `None`; a SHIELD-category item must have `armor_class == 2`.

- [x] **Step 1: failing tests** — `test_armor_data_validates_category_and_caps` (bad `base_ac`, negative `dex_cap`, shield `base_ac != 2` raise `ValidationError`); `test_item_armor_category_coherence` (SHIELD item with `armor_class != 2` rejected; non-ARMOR item with a category rejected; `None` default constructs as today).
- [x] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(domain): armor data model and item armor category`.

### Task 2: armor.toml + loader + Ruleset port

**Files:** New `data/rules/dnd5e-srd-5.2/armor.toml` (13 rows per spec §2, header comment naming the deviations kept); modify `src/infrastructure/rules/loader.py`, `src/domain/rules/ruleset.py`; tests `tests/infrastructure/rules/test_ruleset_loader.py` (extend), `tests/domain/test_ruleset_data_files.py` (extend), `tests/domain/test_ruleset_port.py` (extend).

**Interfaces:** `_armor(directory: Path) -> dict[str, ArmorData]` parsed in `load_ruleset` (after weapons, before statblocks); duplicate-id, unknown-category, non-int/negative fields and shield-base-ac errors are `RulesetError` naming `armor.toml` and the row. `TomlRuleset` gains `_armor`, `armor(armor_id) -> ArmorData` (`UnknownRuleEntry("armor", armor_id)`), and read-only `armors() -> Mapping[str, ArmorData]`. The `Ruleset` protocol gains `armor`; the `_EmptyRuleset` fakes in `tests/domain/test_ruleset_port.py` and `tests/application/test_game_service.py` gain `def armor(self, armor_id): raise UnknownRuleEntry("armor", armor_id)`.

- [x] **Step 1: failing tests** — `test_armor_toml_defines_the_thirteen_srd_rows` (ids + categories + caps match spec §2, in `test_ruleset_data_files.py`); `test_loader_parses_armor_rows` (golden `plate` = heavy/18/cap 0/65 lbs; `studded_leather` cap `None`); `test_loader_rejects_duplicate_armor_id`, `test_loader_rejects_unknown_armor_category`, `test_loader_rejects_shield_base_ac_other_than_two`; `test_armor_accessor_unknown_id_raises` and `test_armors_accessor_is_read_only` (port tests).
- [x] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): SRD 5.2 armor data file behind the ruleset port`.

### Task 3: shield slot + shield-aware effective_ac

**Files:** Modify `src/domain/character/character.py`, `src/domain/rules/defense.py`, `src/domain/rules/actions/generic.py`; tests `tests/domain/test_defense.py` (extend), `tests/domain/test_actions.py` (extend).

**Interfaces:** `Character` gains `equipped_shield: Item | None = None` (keyword default, last field). `effective_ac(character)` per spec §4 (authored AC when unarmored; base + Dex clamp when armored; + `shield.armor_class` when a shield is equipped). `UseItemResolver`: an ARMOR item with `armor_category is ArmorCategory.SHIELD` sets `equipped_shield` (event `ItemUsed(detail="equipped")`); other ARMOR items keep today's `equipped_armor` path. `UnequipArmorResolver`: doffs `equipped_armor` first; else `equipped_shield` if present; else today's `invalid_action` "no armor is equipped".

- [x] **Step 1: failing tests** — `test_shield_adds_two_over_authored_and_armored_ac` (authored-13 scout + shield = 15; chain-shirt wearer + shield = 17 with DEX 14); `test_shield_don_fills_shield_slot` (use_item on a SHIELD-category item does not touch `equipped_armor`); `test_unequip_doffs_armor_before_shield` (both equipped → armor goes, shield stays; armor empty → shield goes); `test_legacy_armor_item_behaves_unchanged` (`armor_category=None` item equips into `equipped_armor`; `effective_ac` identical to today's formula).
- [x] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(rules): shield slot and data-driven shield AC`.

### Task 4: data-driven don via the service path

**Files:** Modify `src/application/game_service.py`, `src/infrastructure/persistence/postgres/mapping.py`, in-memory persistence; tests `tests/application/test_game_service.py` (extend), `tests/infrastructure/test_in_memory_save.py` (extend), `tests/infrastructure/test_postgres_mapping.py` (extend).

**Interfaces:** `GameService.add_item` gains `armor_id: str | None = None` and `name: str | None = None` (the `name` parameter widens; non-armor callers passing a name are unaffected). Armor path: `ruleset.armor(armor_id)` builds the Item (row's name/base_ac/dex_cap/weight, `armor_category` from the row); `category` must be `"armor"` and no `armor_class`/`dex_cap`/`weight_lbs` stats may be supplied (`ValidationError`); unknown id → `UnknownRuleEntry`. Persistence: `_item_document`/character mapping gains `armor_category` and the `equipped_shield` document slot; deserialization defaults both to `None` for legacy documents.

- [x] **Step 1: failing tests** — `test_add_item_armor_path_builds_from_ruleset_data` (don `chain_shirt` via `armor_id`, then `use_item` equips it; AC 15 for DEX 16); `test_add_item_armor_path_rejects_hand_supplied_stats` (`armor_class=` alongside `armor_id` → `ValidationError`, nothing added, no `ItemGained`); `test_add_item_armor_path_rejects_wrong_category`; `test_add_item_armor_path_unknown_id_raises`; `test_shield_round_trips_through_persistence` (in-memory + postgres mapping; legacy document without the fields loads with `None`).
- [x] **Step 2: FAIL** → **Step 3: implement** → **Step 4: PASS** →
- [x] **Step 5: full suite + commit** — `feat(application): data-driven armor don through add_item`.

### Task 5: conformance reads the shipped data

**Files:** Modify `tests/conformance/test_inventory_conformance.py`.

**Interfaces:** `SRD_ARMOR` inline dict is replaced by the loaded ruleset (`_helpers.load_srd_ruleset()`); `_armor(item_id)` builds the Item from `ruleset.armor(item_id)` plus `ItemCategory.ARMOR`; the shield cases (Review Focus 1/3 additions from Task 3) move here as `test_shield_ac_matches_item_data`. Golden assertions keep the SRD-transcribed numbers; only the source of the item stats changes.

- [x] **Step 1: failing test first** — rewrite `test_armor_ac_caps_match_item_data` to iterate `ruleset.armors()`; it FAILS only if the data/port wiring regresses (it should pass immediately after Tasks 1-4 — if it does not, fix the wiring, not the test).
- [x] **Step 2: PASS** → add `test_shield_ac_matches_item_data` (shield +2 over authored and armored AC through a seeded attack) →
- [x] **Step 3: full suite incl. conformance + commit** — `test(conformance): inventory armor cases read the shipped armor data`.

### Task 6: deviation bookkeeping + coverage regeneration

**Files:** Modify `src/infrastructure/rules/coverage_report.py` (`_DEVIATIONS` ~lines 320-325); regenerate `docs/rules-coverage.md`.

- [x] **Step 1: edit the deviation text** — delete "the armor item data file is missing ... (R7)"; replace the unarmored line with "unarmored AC is the authored statblock state, not a computed 10 + Dex (R7); armored AC is data-driven from armor.toml (row 28)".
- [x] **Step 2: regenerate** `docs/rules-coverage.md` via the report's own entry point; `tests/docs/test_rules_coverage.py` must pass byte-for-byte.
- [x] **Step 3: full suite + commit** — `docs(rules): close the armor-data deviation in the coverage report`.

## Self-Review Checklist

- Spec §2 → Task 2; §3 → Tasks 1-2; §4 → Task 3; §5 → Task 4; §6 (deviation kept) → Task 6 text; §7 → Task 6; §9 cases distributed across Tasks 1-6. ✔
- Review Focus 1-5 have owning tests. ✔
- No step writes a body the signature+tests determine. ✔
- No new dependencies; no resolver signature changes; `unequip_armor`/`use_item` verbs unchanged. ✔
