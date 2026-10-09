# R7 Inventory — design

Date: 2026-10-09
Programme: Rules Core (R1-R10), item R7
Status: written autonomously per standing directive (no interactive review)
Authorities: `docs/Agentic Conclave-Implementation Plan.md` (Part II, R7),
CLAUDE.md, R2 ruleset (data/rules/*.toml), R3/R4/R5/R6 designs.

## 1. Scope

Inventory as playable state: item and armor models, equip/unequip, armor
contributing to AC, consumables usable through `use_item`, loot, gold, and
carry capacity.

**In scope:**

- Item categories: `weapon` (exists — `Weapon`), `armor`, `consumable`,
  `misc`. Armor: `armor_class` base, `dex_cap` (None = unlimited), weight.
  Consumable: `healing` amount (the only consumable effect until R9), uses.
- `use_item` widened (R3 stub): validates the id against the character's
  INVENTORY (equipped weapon OR any inventory item); a consumable heals the
  user and decrements its quantity (gone at 0); a weapon item equips
  (swapping the equipped weapon); armor equips into the armor slot; anything
  else → `invalid_action` "not usable".
- Armor to AC: `Character.equipped_armor: Armor | None`; effective AC =
  `armor.base + min(dex modifier, armor.dex_cap)` when armor is equipped,
  else the character's `armor_class` (unarmored). The engine's `target_ac`
  reads the effective AC (a helper `effective_ac(character)`).
- Equip/unequip: part of `use_item` (equip) + a `unequip` action? Decision:
  keep ONE new verb `unequip armor` (armor only — swapping weapons is
  `use <weapon>`). `ActionType.UNEQUIP_ARMOR` joins the enum.
- Loot: `GameService.loot(game_id, character_id, item_id, quantity)` —
  moves an item from a defeated (dead OR unconscious-stable... decision:
  DEAD only) character's inventory to the given looter's; gold likewise.
  Also `add_item` service path for GM/scene setup.
- Gold: `Inventory.gold` exists; service path `add_gold` + loot transfers.
- Carry capacity: `strength * 15` lbs (SRD); `add_item`/`loot` validate
  against remaining capacity; item weights (armor has weight; weapons get a
  `weight_lbs` field; consumables/misc default 1 lb each unit).

**Out of scope:**

- Buying/selling/shop economy — later plan (Part III scenes).
- Ammunition, containers, attunement — R9/R8 territory.
- Item rarity/effects beyond armor + consumable healing — R9.

Exit criterion (impl plan): inventory is playable state, not
persistence-only.

## 2. Models

`src/domain/character/inventory.py` gains:

```python
class ItemCategory(StrEnum):
    WEAPON = "weapon"
    ARMOR = "armor"
    CONSUMABLE = "consumable"
    MISC = "misc"

@dataclass
class Item:            # extended
    item_id: str
    name: str
    quantity: int
    category: ItemCategory = ItemCategory.MISC
    weight_lbs: float = 1.0
    healing: int = 0          # consumable only
    armor_class: int = 0      # armor only
    dex_cap: int | None = None  # armor only
    weapon: Weapon | None = None  # weapon items carry their stats
```

`Character` gains `equipped_armor: Armor | None` — decision: armor is an
Item in the inventory marked equipped? Simpler and honest: `equipped_armor:
Item | None` (the equipped armor IS an inventory item; equipping does not
remove it from the inventory, it marks it). `effective_ac(character)` in
`src/domain/rules/defense.py`:

```python
def effective_ac(character) -> int:
    armor = character.equipped_armor
    if armor is None:
        return character.armor_class
    dex_mod = character.ability_scores.modifier(AbilityType.DEXTERITY)
    if armor.dex_cap is None:
        return armor.armor_class + dex_mod
    return armor.armor_class + min(dex_mod, armor.dex_cap)
```

Weight: `Inventory.weight_lbs()` sums quantity * weight; capacity =
`strength score * 15`; `Inventory.add_item` gains a weight check via a
capacity parameter passed by the service (the Inventory stays
capacity-agnostic; `Character.can_carry(item, quantity)` checks).

## 3. Resolution changes

- `UseItemResolver` (R3 stub) widens:
  - `item_id` matches the equipped weapon → today's behavior (ItemUsed, no
    effect) — keep.
  - `item_id` matches an inventory CONSUMABLE → consume one use: heal the
    user `item.healing` hp (the R5 `HealingApplied` path semantics — direct
    `apply_healing` + event; the engine's `apply_healing` validates combat
    active — a consumable used in combat is fine; on 0→above-0 the same
    wake-up applies — reuse the engine's heal-up block via a shared helper),
    quantity decremented (item removed at 0), events: `ItemUsed` +
    `HealingApplied` (when healing > 0).
  - `item_id` matches a WEAPON item → equip: `equipped_weapon` swaps to the
    item's weapon; event `ItemUsed` (+ `Equipped(item_id)`? Decision: one
    event `ItemUsed` with a `detail: str` field — "equipped"/"consumed"/
    "used" — keeps the event vocabulary small).
  - `item_id` matches ARMOR → equip into `equipped_armor`; `ItemUsed`
    detail "equipped".
  - MISC or unknown-to-inventory id → `invalid_action` (R3 behavior for
    unknown ids preserved).
- `unequip_armor` (new ActionType, category ACTION? Decision: FREE —
  doffing armor is an interaction; keep ACTION to stay conservative? SRD:
  doffing takes 1 minute — not a combat action at all. Decision: category
  FREE, resolves immediately, event `ArmorUnequipped(character_id)`).
- AC consumers (`AttackResolver.resolve`'s `target_ac = target.armor_class`)
  switch to `effective_ac(target)`.

## 4. Application surface

- `AddCharacterCommand` gains optional starting inventory? Decision: NO —
  items enter via the new service paths (`add_item`, loot), keeping
  character creation unchanged.
- `GameService.add_item(game_id, character_id, item_id, name, category,
  quantity, **stats)` — validates capacity, persists, no event (inventory
  setup is not a game event... decision: record `ItemGained(character_id,
  item_id, quantity)` — loot/setup both record it; events record what
  happened).
- `GameService.loot(game_id, looter_id, source_id, item_id)` — source must
  be DEAD (`invalid_target` otherwise); moves the item (or gold) to the
  looter; `ItemGained` on the looter side; no event for the dead (they are
  dead).
- `GameService.add_gold(game_id, character_id, amount)` + loot transfers
  gold.

## 5. Events

```text
ItemGained(character_id, item_id, quantity)
ItemUsed(actor_id, item_id, detail)     # ItemUsed extended with detail
ArmorUnequipped(character_id)
```

(`HealingApplied` reused for consumables.)

## 6. CLI

New verbs: `unequip armor`; `use <item>` already routes (R3) — now reaches
inventory items; `/help` updated. No loot verb (loot is a service path for
later scene/agent work — the exit criterion is playable state, exercised
through `use`).

## 7. Errors

Reused codes: `invalid_action` (unknown/not-usable item, capacity exceeded
at the service boundary → `InsufficientResourceError`-shaped domain error),
`invalid_target` (loot from a living/nonexistent character),
`combat_not_active` (unequip during combat is allowed — FREE category — so
no check), `not_your_turn`. No new error types.

## 8. Testing

TDD; seeded.

- Models: item validation (category stats coherence — an armor item with
  healing > 0 is rejected), weight sums, capacity math.
- effective_ac: unarmored → armor_class; armored with dex under/over cap;
  the engine's attack path uses it (seeded: an armored target's AC changes
  the hit threshold).
- use_item: consumable heals + decrements + removes at 0; wake-up from 0 hp;
  weapon equip swaps; armor equip changes AC; misc/unknown reject.
- unequip_armor: removes the armor slot; AC reverts.
- loot: from dead only; item and gold transfer; capacity respected.
- Persistence: Item extension + equipped_armor round-trip; legacy documents
  default (no armor, items without category default MISC).
- Existing suite: `use_item`'s R3 tests still pass (equipped-weapon path
  unchanged); the attack tests' AC numbers unchanged (no armor equipped by
  default).

## 9. Failure modes

- A consumable with healing <= 0 → model rejected at construction.
- Equipping armor mid-combat changes AC for subsequent attacks only (the
  already-rolled attack is unaffected) — pinned.
- Over-capacity add/loot → rejected, nothing added.
- Loot from a merely-defeated (dying/stabilized) character → `invalid_target`
  (DEAD only).
- ItemUsed's detail field is presentation-honest: the event says what the
  use did.
