# Armor Equipment Data — design

Roadmap row: Part IV, row 28 (`docs/superpowers/plans/README.md`).

Authorities: CLAUDE.md, the R7 inventory design (`2026-10-09-rules-core-r7-inventory-design.md`),
the R10 conformance suite (standing gate), `docs/rules-coverage.md` (deviations
list), SRD 5.2 (CC-BY-4.0 — see `data/rules/NOTICE`).

## 1. Scope

Close the R7 deviation "the armor item data file is missing: AC comes from
authored statblocks and the don/doff armor flow works off `weapons.toml`-
adjacent data only". Armor becomes ruleset data: a validated `armor.toml`,
an `ArmorData` domain model behind the Ruleset port, and a service path that
builds armor items from that data so don/doff plays off real data.

**In scope:**

- `data/rules/dnd5e-srd-5.2/armor.toml` — the SRD 5.2 armor table: all 12
  body armors (light/medium/heavy) plus the shield. SRD 5.2 ch. 5 is
  CC-BY-4.0; the NOTICE already covers the directory.
- `ArmorData` domain value object + `ArmorCategory` enum
  (`src/domain/rules/armor.py`), exposed through the Ruleset port as
  `armor(armor_id)`.
- Loader parsing/validation for `armor.toml` (strict, same style as
  `weapons.toml`).
- Shield handling: a second equipment slot (`Character.equipped_shield`),
  don via `use_item`, doff via the existing `unequip_armor` verb.
- `GameService.add_item` gains an `armor_id` path that builds the Item from
  ruleset data (name, base AC, dex cap, weight, category) instead of
  hand-supplied stats.
- The R7 inventory conformance cases pin their golden armor values against
  the shipped data file instead of an inline dict.
- The coverage report drops the closed deviation line and regenerates
  `docs/rules-coverage.md`.

**Out of scope:**

- Closing the unarmored-AC deviation (see §6 — it stays).
- Armor-class features (Defense fighting style, barbarian/monk unarmored
  defense), don/doff real-time costs (the uniform-cost deviation stays),
  stealth disadvantage / strength minimums on armor, ammunition, attunement.
- Shop economy, armor proficiency checks on don.

Exit criterion: AC for an armored character is computed from
`data/rules/.../armor.toml` through the Ruleset port, and a character can
don/doff armor that entered the game as a data-file row.

## 2. Data file

`data/rules/dnd5e-srd-5.2/armor.toml`, one `[[armor]]` array of tables,
same style as `weapons.toml` (header comment, snake_case ids):

```toml
# Armor in play, SRD 5.2 ch. 5 (CC-BY-4.0; see data/rules/NOTICE).
# category: light | medium | heavy | shield.
# dex_cap: absent = unlimited Dexterity bonus; 0 = no Dexterity bonus.
# Documented deviations kept: don/doff is a uniform cost (use_item action /
# unequip_armor FREE), not the SRD's per-armor times; unarmored AC stays the
# authored statblock state.

[[armor]]
armor_id = "padded"
name = "Padded Armor"
category = "light"
base_ac = 11
weight_lbs = 8.0
```

The 13 rows (golden values transcribed from SRD 5.2, ch. 5 "Armor"):

| armor_id | category | base_ac | dex_cap | weight_lbs |
|---|---|---|---|---|
| padded | light | 11 | (absent) | 8.0 |
| leather | light | 11 | (absent) | 10.0 |
| studded_leather | light | 12 | (absent) | 13.0 |
| hide | medium | 12 | 2 | 12.0 |
| chain_shirt | medium | 13 | 2 | 20.0 |
| scale_mail | medium | 14 | 2 | 45.0 |
| breastplate | medium | 14 | 2 | 20.0 |
| half_plate | medium | 15 | 2 | 40.0 |
| ring_mail | heavy | 14 | 0 | 40.0 |
| chain_mail | heavy | 16 | 0 | 55.0 |
| splint | heavy | 17 | 0 | 60.0 |
| plate | heavy | 18 | 0 | 65.0 |
| shield | shield | 2 | (absent) | 6.0 |

The shield row's `base_ac` is its AC bonus (SRD: "Shield: +2"); it is never
used as a standing AC — see §4.

## 3. Domain model and port

`src/domain/rules/armor.py` (new, pure domain):

```python
class ArmorCategory(StrEnum):
    LIGHT = "light"
    MEDIUM = "medium"
    HEAVY = "heavy"
    SHIELD = "shield"

@dataclass(frozen=True)
class ArmorData:
    armor_id: str
    name: str
    category: ArmorCategory
    base_ac: int          # shield rows carry the +2 bonus here
    dex_cap: int | None   # None = unlimited
    weight_lbs: float
```

Constructor validation mirrors `Weapon`: non-empty ids/name, `base_ac >= 1`,
`weight_lbs >= 0`, `dex_cap is None or dex_cap >= 0`, and
`category is SHIELD implies base_ac == 2` (the SRD shield is fixed at +2 —
the loader rejects any other shield row).

`Item` (`src/domain/character/inventory.py`) gains one optional field:

```python
armor_category: ArmorCategory | None = None   # armor items only
```

`None` means a legacy hand-built body-armor item (existing tests keep
constructing those unchanged). Coherence rules in `_validate_coherence`:
ARMOR items may carry `armor_category`; non-ARMOR items must have it `None`;
a SHIELD-category item must have `armor_class == 2`.

`Ruleset` protocol (`src/domain/rules/ruleset.py`) gains:

```python
def armor(self, armor_id: str) -> ArmorData: ...
```

`TomlRuleset` gains `_armor: dict[str, ArmorData]`, the `armor()` accessor
(`UnknownRuleEntry("armor", armor_id)` when absent) and a read-only
`armors() -> Mapping[str, ArmorData]` (same `MappingProxyType` pattern as
`spells()`). The `_EmptyRuleset` fakes in `tests/domain/test_ruleset_port.py`
and `tests/application/test_game_service.py` gain a matching `armor` method.

## 4. AC computation

`effective_ac(character)` (`src/domain/rules/defense.py`) becomes:

```python
def effective_ac(character: Character) -> int:
    armor = character.equipped_armor
    shield = character.equipped_shield
    if armor is None:
        total = character.armor_class          # authored unarmored AC (deviation kept)
    else:
        dex_mod = character.ability_scores.modifier(AbilityType.DEXTERITY)
        cap = armor.dex_cap
        total = armor.armor_class + (dex_mod if cap is None else min(dex_mod, cap))
    if shield is not None:
        total += shield.armor_class            # +2 from the data row
    return total
```

Rules per SRD 5.2 ch. 5, all decided by the data row, never by the LLM:
light = base + full Dex; medium = base + min(Dex, 2); heavy = base + 0;
shield = +2 on top of whatever the body provides. `AttackResolver` and every
other AC consumer keep reading `effective_ac` — no resolver changes.

`Character` gains `equipped_shield: Item | None = None` (default `None`, so
every existing constructor call and every persisted legacy document round-trips
unchanged). `MIN_AC`/`MAX_AC` bounds on `Character.armor_class` are untouched.

Slot routing: `UseItemResolver` (`src/domain/rules/actions/generic.py`) — an
ARMOR item whose `armor_category is ArmorCategory.SHIELD` equips into
`equipped_shield`; every other ARMOR item equips into `equipped_armor`
(today's behavior). Event stays `ItemUsed(detail="equipped")`.
`UnequipArmorResolver` doffs `equipped_armor` first; if no armor is equipped
but a shield is, it doffs the shield (documented ruling: one doff verb, the
body slot has priority). `ArmorUnequipped(character_id)` is unchanged — the
event records the character's unequip, not which slot.

## 5. Data-driven don/doff (service path)

`GameService.add_item` gains one keyword:

```python
def add_item(
    self, game_id: GameId, character_id: CharacterId, item_id: str, name: str,
    category: str = "misc", quantity: int = 1, *,
    weapon: WeaponSpec | None = None,
    armor_id: str | None = None,
    **stats: object,
) -> None:
```

When `armor_id` is given: `category` must be `"armor"` (else
`ValidationError`), no `armor_class`/`dex_cap`/`weight_lbs` stats may be
supplied (they come from the data), and the Item is built from
`ruleset.armor(armor_id)` — `name` defaults to the data row's name when the
caller passes `""`... decision: **`name` must still be supplied by the caller
or default to the data row's name** — ruling: the data row's name wins; the
`name` parameter becomes optional (`name: str | None = None`) and falls back
to `ArmorData.name` on the armor path. The built Item carries
`armor_category` from the row, so a shield row dons into the shield slot.
Capacity, `ItemGained`, and persistence behavior are unchanged.

Hand-supplied armor stats (`armor_class=`/`dex_cap=` on the legacy path) stay
legal for tests and GM improvisation; the deviation closes because the
*normal* path is now data-driven, not because hand-built armor becomes
illegal.

## 6. The unarmored-AC deviation: kept, and why

`docs/rules-coverage.md` deviation "unarmored AC is the authored statblock
state, not a computed 10 + Dex (R7)" **stays**. Justification:

1. Authored statblocks legitimately encode non-10+Dex unarmored ACs (natural
   armor on monsters; the orc's 15 is not 10 + Dex). Recomputing would
   silently change every shipped encounter.
2. SRD unarmored AC formulas that beat 10 + Dex are class features
   (barbarian, monk) outside the shipped four classes.
3. Closing it would change the conformance golden for
   `test_unarmored_ac_is_ten_plus_dex` and every statblock-derived combat
   seed — a game-behavior change this row does not buy.

The deviation is *narrowed*, not removed: unarmored AC is authored; armored
AC is data-driven. The coverage report text is updated to say exactly that.

## 7. Deviation bookkeeping

`src/infrastructure/rules/coverage_report.py` `_DEVIATIONS` (lines ~320-325):

- DELETE: "the armor item data file is missing: ... (R7)".
- REPLACE the unarmored line with: "unarmored AC is the authored statblock
  state, not a computed 10 + Dex (R7); armored AC is data-driven from
  armor.toml (row 28)".

`docs/rules-coverage.md` is regenerated by the report (the freshness test
`tests/docs/test_rules_coverage.py` enforces byte-equality). The don/doff
uniform-cost deviation line stays (it is a different deviation, still true).

## 8. Errors

No new error types. Reused: `RulesetError`/`UnknownRuleEntry` (loader),
`ValidationError` (ArmorData/Item coherence, `add_item` armor-path misuse),
`InsufficientResourceError` (capacity), `invalid_action` (unknown armor id
reaches the resolver only through the existing item-not-in-inventory path).

## 9. Testing

TDD; seeded; every golden value transcribed from SRD 5.2 ch. 5, never echoed
from the implementation.

- `ArmorData` construction/coherence (shield fixed at +2; bad caps rejected).
- Loader: armor.toml parses; duplicate ids, unknown category, bad caps,
  shield base_ac != 2 all raise `RulesetError` naming file and row;
  `armor()` unknown id raises `UnknownRuleEntry`; `armors()` is read-only.
- Data file: the 13 ids exist, categories/caps match §2 (a data-file test in
  `tests/domain/test_ruleset_data_files.py`).
- `effective_ac`: full 13-row table for a DEX 14 wearer; DEX 16 clamped by
  chain shirt (15) and plate (18); shield +2 over authored unarmored AC and
  over armored AC; legacy `armor_category=None` items behave exactly as today.
- Don/doff: shield don via `use_item` fills the shield slot; `unequip_armor`
  doffs armor first, shield only when the armor slot is empty; AC changes
  observable through a seeded attack.
- Service: `add_item(armor_id=...)` builds from data (name/stats from the
  row); `armor_id` with hand stats or wrong category rejected; capacity and
  `ItemGained` unchanged.
- Persistence: `equipped_shield` + `armor_category` round-trip (in-memory and
  postgres mapping); legacy documents default (`None`).
- Conformance: `test_inventory_conformance.py` reads its armor table from the
  loaded ruleset instead of `SRD_ARMOR` inline.
- Coverage freshness: report regenerated; `tests/docs/test_rules_coverage.py`
  green.

## 10. Failure modes

- A shield row with base_ac != 2 → loader rejects at load time.
- Donning a shield mid-combat changes AC for subsequent attacks only —
  already-rolled attacks unaffected (pinned).
- `add_item(armor_id=...)` with `armor_class=` stats → `ValidationError`,
  nothing added.
- An unknown `armor_id` → `UnknownRuleEntry` at the service boundary before
  any state change.
- Legacy persisted characters (no shield field) load with
  `equipped_shield=None` — no migration.
