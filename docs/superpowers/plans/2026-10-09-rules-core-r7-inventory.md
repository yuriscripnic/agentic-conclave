# R7 Inventory Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Inventory as playable state — item/armor models, equip/unequip, armor-to-AC, consumable healing through `use_item`, loot, gold, carry capacity.

**Architecture:** `Item` gains category/stats/weight; `Character` gains `equipped_armor`; `effective_ac()` becomes the single AC source for attacks; `UseItemResolver` widens to inventory items (consumables heal, weapons/armor equip); `unequip_armor` joins the enum (FREE); the service gains `add_item`/`add_gold`/`loot`; persistence round-trips the extensions.

**Tech Stack:** Python 3.12+, pytest, no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-09-rules-core-r7-inventory-design.md` — the plan argues from the spec; executors read both.

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity.
- Capacity: `strength score * 15` lbs; `Inventory` stays capacity-agnostic (the character/service layer checks).
- Loot from DEAD characters only.
- Reused error codes only; no new error types.
- The equipped-weapon path of `use_item` (R3) is unchanged.
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.

## Review Focus

1. **Consumables decrement and vanish at 0** — quantity arithmetic pinned; a second use of a 1-use potion rejects. Task 3.
2. **Armor AC with dex cap** — dex above the cap is clamped; below it is added. Task 2.
3. **Over-capacity add/loot rejected with nothing added** — atomicity of the rejection. Task 4.
4. **Loot from a merely-defeated character rejects** — DEAD only. Task 4.
5. **Mid-combat armor equip changes only SUBSEQUENT attack ACs** — the already-rolled attack is unaffected. Task 3.

---

## File Structure

```text
src/domain/character/inventory.py        # ItemCategory, Item extension, weight_lbs()
src/domain/character/character.py        # equipped_armor, can_carry
src/domain/rules/defense.py              # NEW: effective_ac
src/domain/rules/actions/base.py         # UNEQUIP_ARMOR joins ActionType (FREE)
src/domain/rules/actions/generic.py      # UseItemResolver widened; UnequipArmorResolver
src/domain/rules/actions/attack.py       # target_ac = effective_ac(target)
src/domain/events/events.py              # ItemGained, ItemUsed.detail, ArmorUnequipped
src/application/game_service.py          # add_item, add_gold, loot; consumable heal-up helper
src/infrastructure/persistence/postgres/mapping.py  # Item/armor round-trip
src/session/play.py                      # unequip verb
src/interfaces/cli/app.py                # /help
tests/domain/test_inventory.py           # models/capacity
tests/domain/test_defense.py             # NEW: effective_ac
tests/domain/test_actions.py             # use_item/unequip/AC-in-attack
tests/application/test_game_service.py   # add_item/add_gold/loot
tests/infrastructure/test_postgres_mapping.py
```

---

### Task 1: Item model extension and capacity

**Files:**
- Modify: `src/domain/character/inventory.py` (`ItemCategory`, `Item` extension, `Inventory.weight_lbs()`), `src/domain/character/character.py` (`can_carry(item, quantity) -> bool` = current weight + quantity*weight <= strength*15)
- Test: `tests/domain/test_inventory.py`

**Interfaces:**
- Consumes: existing `Item`/`Inventory`; `AbilityScores` (strength score).
- Produces (spec §2): `ItemCategory(StrEnum)` WEAPON/ARMOR/CONSUMABLE/MISC; `Item` gains `category: ItemCategory = MISC`, `weight_lbs: float = 1.0`, `healing: int = 0`, `armor_class: int = 0`, `dex_cap: int | None = None`, `weapon: Weapon | None = None`; `__post_init__` coherence: a CONSUMABLE must have healing > 0; an ARMOR must have armor_class > 0 and dex_cap >= 0 or None; a WEAPON must carry a weapon; a MISC/WEAPON item's healing/armor fields must be 0/None. `Inventory.weight_lbs() -> float` sums quantity * weight. `Character.can_carry(item, quantity)` uses the strength SCORE (not modifier) * 15.

- [ ] **Step 1: Write the failing tests**: category defaults; coherence rejections (consumable healing 0, armor without AC, misc with healing); weight sums; can_carry boundary (a str-16 fighter: 240 lbs cap).
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** per the Interfaces block.
- [ ] **Step 4: Run** `pytest tests/domain -q` then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain/character tests/domain/test_inventory.py
git commit -m "feat(character): item categories, weights, and carry capacity

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: Armor to AC

**Files:**
- Create: `src/domain/rules/defense.py` (`effective_ac`)
- Modify: `src/domain/character/character.py` (`equipped_armor: Item | None = None`), `src/domain/rules/actions/attack.py` (`target_ac = effective_ac(target)`), `src/infrastructure/persistence/postgres/mapping.py` (equipped_armor round-trip: the armor item's document; legacy documents without the key default None)
- Test: `tests/domain/test_defense.py`, `tests/infrastructure/test_postgres_mapping.py`

**Interfaces:**
- Consumes: Task 1's `Item` armor fields.
- Produces: `effective_ac(character)` per spec §2 (unarmored → `armor_class`; armored → `armor.armor_class + min(dex_mod, dex_cap)` with `dex_cap=None` meaning unlimited); the engine's attack path uses it.

- [ ] **Step 1: Write the failing tests**: unarmored passthrough; armored dex under cap; dex over cap clamped; dex_cap None unlimited; a seeded attack against an armored target hits/misses at the new threshold (discriminating).
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** `defense.py`, the field, the attack switch, the round-trip.
- [ ] **Step 4: Run** `pytest tests/domain -q`, `pytest tests/infrastructure -q`, then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain src/infrastructure tests
git commit -m "feat(rules): equipped armor contributes to AC

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: use_item widened + unequip_armor

**Files:**
- Modify: `src/domain/rules/actions/generic.py` (UseItemResolver widened per spec §3; new `UnequipArmorResolver` — FREE category, event `ArmorUnequipped`), `src/domain/rules/actions/base.py` (`UNEQUIP_ARMOR` joins ActionType/FREE), engine registration, `src/domain/events/events.py` (`ItemUsed` gains `detail: str = ""`, `ItemGained`, `ArmorUnequipped`), `src/application/game_service.py` (consumable heal-up reuses the wake-up block — extract the shared `heal and wake(target, amount, collector)` helper used by both the engine and the resolver path; if the import direction blocks, the resolver calls `target.apply_healing` + records `HealingApplied` + pops the tracker/condition itself, mirroring the engine — pick the clean one), `src/session/play.py` (`unequip armor` verb — argument OPTIONAL: bare `unequip` targets armor; `parse_input` → `("unequip", rest)`), `/help`
- Test: `tests/domain/test_actions.py`, `tests/session/test_play.py`

**Interfaces:**
- Consumes: Tasks 1-2; R5's wake-up semantics; R3's `use_item` resolver shape.
- Produces (spec §3): use_item branches — equipped weapon (unchanged), inventory consumable (heal + decrement + `ItemUsed(detail="consumed")` + `HealingApplied`), inventory weapon (equip swap, detail="equipped"), inventory armor (equip into the slot, detail="equipped"), misc/unknown (`invalid_action`); `UnequipArmorResolver` clears `equipped_armor` (`ArmorUnequipped`; no armor → `invalid_action`).

- [ ] **Step 1: Write the failing tests**:
  - a 1-use healing potion (healing 6): use → hp +6 (clamped at max), quantity gone, `ItemUsed(detail="consumed")` + `HealingApplied`; a second use rejects `invalid_action`.
  - a consumable used by a 0-hp unconscious... (an unconscious character cannot act — R4 blocks_actions; the WAKE path is healing from OUTSIDE: pin that `use_item` on a conscious character works and the wake-up block is shared with the engine's `apply_healing` via a unit test of the helper).
  - a weapon item equips (subsequent attacks use its stats — seeded).
  - an armor item equips → effective AC changes for subsequent attacks (Review Focus 5).
  - misc item → `invalid_action`; unknown id → `invalid_action` (R3 test keeps passing).
  - `unequip armor` clears the slot; with no armor → `invalid_action`; FREE category (usable even after the action is spent).
  - CLI verb reaches the engine.
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** per the Interfaces block.
- [ ] **Step 4: Run** `pytest tests/domain -q`, `pytest tests/session -q`, then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain src/application src/session tests
git commit -m "feat(rules): use_item consumes and equips; armor can be doffed

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: Loot, gold, and the service paths

**Files:**
- Modify: `src/application/game_service.py` (`add_item`, `add_gold`, `loot`)
- Test: `tests/application/test_game_service.py`

**Interfaces:**
- Consumes: Tasks 1-3; `SubmitActionCommand` unchanged (loot is a service path, not a player action).
- Produces (spec §4):
  - `add_item(game_id, character_id, item_id, name, category="misc", quantity=1, **stats) -> None` — capacity check (over → `InsufficientResourceError`-shaped domain error, Review Focus 3: nothing added); `ItemGained` recorded; persists.
  - `add_gold(game_id, character_id, amount) -> None` — amount >= 0; persists (no event — gold totals are visible state; decision: NO event for gold, documented).
  - `loot(game_id, looter_id, source_id, item_id | None, gold: bool = False) -> None` — source must exist AND be DEAD (Review Focus 4: merely-defeated → `invalid_target`); item moves (capacity checked on the looter); gold moves the source's whole purse when `gold=True`; `ItemGained` on the looter; dead source's inventory empties of the looted entry; persists.

- [ ] **Step 1: Write the failing tests**: add_item capacity reject (over cap → error, inventory unchanged); add_item happy path + event; add_gold; loot item from a dead enemy (transfer + event); loot from a stabilized (not dead) enemy → `invalid_target`; loot gold; over-capacity loot rejected atomically.
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** the three service methods.
- [ ] **Step 4: Run** `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/application/game_service.py tests/application/test_game_service.py
git commit -m "feat(application): loot, gold, and inventory service paths

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: Renderer formatters, full suite, README row

**Files:**
- Modify: `src/interfaces/cli/renderer.py` (formatters: item_gained, item_used detail-aware, armor_unequipped), `docs/superpowers/plans/README.md` (R7 row → Complete)
- Test: `tests/interfaces/test_renderer.py`, whole suite

- [ ] **Step 1: Write the failing renderer test** (non-None + one line each; `item_used` renders the detail when present).
- [ ] **Step 2: Run to verify it fails.**
- [ ] **Step 3: Implement** the formatters.
- [ ] **Step 4: Full suite** `pytest -q` — PASS, counts reported.
- [ ] **Step 5: README row + commit**

```bash
git add src/interfaces/cli/renderer.py tests/interfaces/test_renderer.py docs/superpowers/plans/README.md
git commit -m "docs(plans): mark R7 inventory complete

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Self-Review Checklist (run before execution)

1. **Spec coverage** — §2 models → Task 1-2; §3 resolution → Tasks 2-3; §4 application → Task 4; §5 events → Tasks 3; §6 CLI → Task 3; §7 errors → throughout; §8 testing → each task; §9 failure modes → Review Focus 1-5 in Tasks 3, 2, 4, 4, 3.
2. **Placeholder scan** — Tasks 3-4's test steps are behavioral pins over named helpers; implementation steps name exact touch-points. No TBD/TODO.
3. **Type consistency** — `ItemCategory`, `effective_ac`, `can_carry`, `ItemUsed.detail` used identically; event fields match spec §5.
4. **Review Focus** — consumable lifecycle (T3), dex cap (T2), atomic capacity rejection (T4), dead-only loot (T4), subsequent-attacks-only AC (T3).
## Ledger rulings

- Armor swap: equipping armor while wearing armor replaces the equipped slot; the doffed piece stays in inventory. One `ItemUsed detail="equipped"` is recorded and no `ArmorUnequipped` is emitted for the replaced piece (pinned by `test_use_item_armor_swap_replaces_the_slot_and_keeps_the_old_armor`).
