# Agentic Conclave — Implementation Plan Roadmap

This directory contains the executable implementation plans for the Agentic Conclave
Multi-Agent RPG. Plans are derived from, and must not contradict:

- `CLAUDE.md` — development rules (source-of-truth priority #3)
- `docs/Agentic Conclave-Implementation Plan.md` — phase sequence (source-of-truth priority #4-ish, per its §29)
- `docs/Agentic Conclave-architecture-overview.md` — architecture baseline

## Roadmap structure

> **PART II GATE: No Part III work resumes, and no new agentic plan is written, until R10 and the Bridge are complete.**
(historical — satisfied by R10 + the Bridge, 2026-10)

**Part I - Deterministic core.** Plans 1-2. Complete; unchanged.

**Part II - Rules Core (R1-R10) + Bridge.** The only active work. Rows 14-24.

**Part III - AI platform.** Plans 3-12. Complete (unfrozen at the Bridge); green; Part III work resumes.

## Plan series

Each plan produces working, testable software on its own and follows the phase order
mandated by the Implementation Plan document.

> **Numbering note:** session shorthand for the 2026-09-06 work called the party
> plan "Plan 5" and the agent-memory plan "Plan 6". The canonical numbers are the
> table rows below (party = #6, memory = #7); the Status column is the authority
> on what has shipped.

| # | Plan file | Covers (Implementation Plan doc) | Status |
|---|-----------|----------------------------------|--------|
| 1 | `2026-09-03-deterministic-core-mvp0.md` | Phases 0-7 - domain primitives, dice, checks, actions, combat, events, first playable CLI (MVP-0) | Complete |
| 2 | `2026-09-04-persistence-postgres.md` | Phase 8 - PostgreSQL repositories, transactions, optimistic locking | Complete |
| 3 | `2026-09-04-model-gateway.md` | Phases 9-10 - ModelGateway + FakeModelGateway, model profiles, OpenRouter adapter | Complete (unfrozen at the Bridge) |
| 4 | `2026-09-05-character-agent.md` | Phases 11-12 - character agent, decision pipeline, bounded retry, fallback | Complete (unfrozen at the Bridge) |
| 5 | `2026-09-08-gm-agent.md` | Phase 13 - GM agent, narration, NPC talk | Complete (unfrozen at the Bridge) |
| 6 | `2026-09-06-multi-agent-party.md` | Phase 14 - dynamic party, scheduler, party communication | Complete (unfrozen at the Bridge) |
| 7 | `2026-09-06-agent-memory-pgvector.md` | Phases 15-16 - memory types, pgvector, context builder | Complete (unfrozen at the Bridge) |
| 8 | `2026-09-09-observability.md` | Phase 17 - LLMInvocation telemetry, logging, correlation IDs | Complete (unfrozen at the Bridge) |
| 9 | `2026-09-10-evaluation-design.md` | Phase 18 - evaluation scenarios and metrics | Complete (unfrozen at the Bridge) |
| 10 | `2026-09-13-web-api.md` | Phase 19 - FastAPI adapter, DTOs, idempotency keys | Complete (unfrozen at the Bridge) |
| 11 | `2026-09-13-web-ui.md` | Phase 20 - static web UI over the API | Complete (unfrozen at the Bridge) |
| 12 | `2026-09-13-full-adventure-loop.md` | Phase 21 - locations, travel, scene loop, scene-tagged memory | Complete (unfrozen at the Bridge) |
| 13 | `2026-10-06-rules-core-reprioritisation.md` | Roadmap re-prioritisation: four authority documents + consistency tests | Complete |
| 14 | `2026-10-06-rules-core-r1-grid.md` | R1 Grid & space - battle map, coordinates, distance, reach, cover, line of sight | Complete |
| 15 | `2026-10-07-rules-core-r2-ruleset.md` | R2 Ruleset & data - Ruleset port, `data/rules/*.toml`, loader, SRD NOTICE | Complete |
| 16 | `2026-10-08-rules-core-r3-actions.md` | R3 Actions - resolvers and events for the nine inert actions, bonus/reaction members | Complete |
| 17 | `2026-10-08-rules-core-r4-conditions.md` | R4 Conditions - typed SRD conditions with mechanical effects | Complete |
| 18 | `2026-10-08-rules-core-r5-life-death.md` | R5 Life & death - dying, death saves, stabilization, healing, rests | Complete |
| 19 | `2026-10-08-rules-core-r6-skills-contests.md` | R6 Skills & contests - skills, passive scores, grapple/shove | Complete |
| 20 | `2026-10-09-rules-core-r7-inventory.md` | R7 Inventory - items, equip, armor to AC, consumables, loot, gold | Complete |
| 21 | `2026-10-09-rules-core-r8-progression.md` | R8 Progression - XP, level-up, hit dice, ASI, class features | Complete |
| 22 | `2026-10-16-rules-core-r9-spells.md` | R9 Spellcasting - slots, casting, AoE templates, concentration | Complete |
| 23 | `2026-10-16-rules-core-r10-conformance.md` | R10 Conformance - seeded SRD conformance and coverage report | Complete |
| 24 | `2026-10-17-rules-core-bridge.md` | Bridge - re-integrate agents onto the new interfaces; unpause Part III | Complete (unfrozen at the Bridge) |

Row 23 completion note: the seeded SRD 5.2 conformance suite, the property
suite, and the structural no-LLM/dependency gates are green, and the generated
rules-coverage report is committed at `docs/rules-coverage.md` (freshness-pinned
by `tests/docs/test_rules_coverage.py`).

Rows 14-24 name their plan files as `<date>-rules-core-<id>.md`; the owning plan
substitutes its real `YYYY-MM-DD` date when written. Row 13 is this plan.

**Part IV - Backlog Resumption.** Rows 25-31. The Rules Core is complete; these
plans close the documented gaps the R10 coverage report and the R9/R10/Bridge
final reviews left on the record. Ordering is the recommended priority: hardening
first (cheap, clears the deck), then rules-correctness closures (the conformance
suite makes each closure safe), then new rules content, then measurement.

| # | Plan file | Covers | Status |
|---|-----------|--------|--------|
| 25 | `2026-10-17-backlog-hardening.md` | Part III backlog items from the Bridge final review, stale test-hygiene minors, suite warning, historical markers | Complete |
| 26 | `2026-10-19-deviation-closures.md` | Close the documented SRD deviations the vocabulary already supports: cantrip level scaling, cover on spell saves + sacred-flame rider, dropped riders (sunburst, ray_of_sickness, guiding bolt, thunderwave push), Extra Attack at 17, bless d4 on death saves | Complete |
| 27 | `2026-10-19-conditions-completion.md` | Charmed and exhaustion conditions with mechanical effects; petrified stays deferred unless vocabulary grows | Complete |
| 28 | `2026-10-19-armor-equipment-data.md` | Armor item data file, AC from armor data, don/doff off real data | Complete |
| 29 | `2026-10-19-reaction-economy.md` | Reaction pool, opportunity attacks, reaction trigger wiring | Complete |
| 30 | `2026-10-19-spell-vocabulary-growth.md` | Activate deferred spells by bucket (largest vocabulary gaps first) | Complete |
| 31 | `2026-10-19-evaluation-metrics.md` | CLAUDE.md §65 metric set: legal action rate, invalid tool calls, rule adherence, memory relevance, information leakage, cost/latency per game | Complete |

Row 25 completion note: Tasks 1-5 and 7 shipped as planned. Task 6 (suite
warning) is documented rather than fixed: starlette's TestClient prefers
`httpx2`, which is not installed, so importing `starlette.testclient` emits one
benign `StarletteDeprecationWarning`. The runtime HTTP client remains `httpx`
(two LLM adapters import it); installing `httpx2` is a new test-path dependency
and is deferred per CLAUDE.md §55. The suite stays at 1 warning.

Row 26 completion note: all eight tasks shipped and reviewed clean (commits
d4fa03f..406e980). Seven register entries closed (the brief's "six" undercounted
its own enumeration); the coverage report regenerated byte-for-byte. Deferred
minors are recorded in the plan's ledger; none block the roadmap.

Row 27 completion note: all five tasks shipped and reviewed clean (commits
203cc6a..7aba7ca; this report commit closes Task 5). CHARMED and EXHAUSTED are
live in the registry; the charmed targeting gate blocks attacks and spell
attacks at the charmer; exhaustion levels resolve at their SRD points with
level-6 death at application and reapplication escalating the level. The four
remaining gaps (charmed social advantage and narrative text, exhaustion
1/3-save/4, level advancement outside play) are recorded as deviations in the
coverage report; petrified stays deferred.

Row 28 completion note: all six tasks shipped and reviewed clean (commits
3187ce9..ce8949a; this report commit closes Task 6). `data/rules/dnd5e-srd-5.2/armor.toml`
is live behind the Ruleset port, AC resolves from armor data with the shield
slot, and don/doff is data-driven; the armor-data deviation is closed in the
coverage report and the unarmored-AC deviation is narrowed to the authored
statblock state.

Row 29 completion note: all six tasks shipped and reviewed clean (commits
9dc767f..436a0fd; this report commit closes Task 6). `Combat` carries a
per-combatant reaction pool (`reaction_used`, `pending_reactions`, reset at
the spender's own turn start); `ActionType.OPPORTUNITY_ATTACK` and
`OpportunityAttackProposal` resolve through the shared `AttackResolver` on
the `reaction=True` validation path with the trigger's provoking square
threaded through for pre-move range geometry; `MoveResolver` records
`OpportunityAttackTriggered` and `OpportunityAttackDeclined`; and
`SubmitReactionCommand`/`submit_reaction` (with `GameView.pending_reactions`)
drains triggers after a move. `GameService` accepts a `ReactionDecider` and
`ReactionTurnService` wires itself into it when constructed through the agent
decision pipeline with a deterministic decline fallback; however,
`src/session/factory.py` has no enemy-agent profiles and does not construct
`ReactionTurnService`, so factory-built games use the deterministic decline
fallback for AI-side triggers. The final review fix wave added the SRD
visibility check (a hidden mover provokes no trigger) and capped reaction
resolves to one attack (Extra Attack no longer applies to opportunity
attacks). Readied actions, reaction spells, reach > 5 ft weapons, other
triggers, and a human reaction UI remain deferred as the spec records;
parked review minors (stale-trigger lifetime, no production composition root
for `ReactionTurnService`) are recorded in the plan ledger.

Row 30 completion note: all five tasks shipped and reviewed clean (commits
c3ab283..0694754; tick commits through c0b80c7). Twelve deferred SRD spells are
active across three machinery buckets: multi-target casts (mass_healing_word,
prayer_of_healing, mass_cure_wounds, scorching_ray, chain_lightning, with
`SpellCastProposal.target_ids`/`SpellData.targets_count` and all-or-nothing
validation), duration-tracked numeric buffs (longstrider, expeditious_retreat,
shield_of_faith, haste, with `Combat.buffs`, `ActiveBuff`, AC/movement consult
lookups, duration ticks and concentration-break clearing), and the cylinder AoE
template (flame_strike, ice_storm, stinking_cloud, sharing the sphere disc with
line-of-effect semantics). A controller ruling corrected the plan's buff
durations to SRD-accurate rounds (600/100/100/10). The coverage report now
shows 56 active / 229 deferred (285 total) with all 24 reason buckets mapped and
the new deviations registered (haste extra-Attack rider and detrimental end,
chain_lightning jump geometry, cylinder height, ice_storm split damage,
prayer_of_healing casting time, upcast scaling). Deferred minors are recorded
in the plan ledger; none block the roadmap.

Row 31 completion note: all five tasks shipped and reviewed clean (commits
2ac1344..f2f8577; tick commits through 6a0fc26). `EventSummary.action_type`
and `ScenarioResult.rejection_action_types` break rejections down by action
type; `TurnSummary`/`RunRecord.turns` feed `rule_adherence`, `fallback_rate`,
and `invalid_decision_count`; `InvocationSummary.retrieval_count` feeds
`memory_retrievals_per_game`/`memory_retrievals_per_turn`; the report payload
carries per-run turns plus top-level rejection breakdowns and the CLI adds a
"Decision and memory metrics" table; the offline end-to-end proof pins the
seeded ground truth (goblin-skirmish seed 42: 10/13 rule adherence, 3/13
fallback, 9 invalid decisions, 32 retrievals per game / 32/13 per turn) and a
forced-rejection scenario, and the original evaluation-design spec carries the
one-line cross-reference. Deferred minors are recorded in the plan ledger;
none block the roadmap.

**Part V - Full SRD 5.2 Completeness.** Rows 32-57. The Part IV backlog is
closed; this programme takes the documented gap list to zero: all 285 SRD 5.2
spells active, all 15 conditions implemented, all 12 SRD classes playable at
levels 1-20, and the reaction economy finished. Programme design:
`docs/superpowers/specs/2026-12-31-full-srd-5.2-completeness-design.md`.

| # | Plan file | Covers | Status |
|---|-----------|--------|--------|
| 32 | `2026-12-31-petrified-condition.md` | Petrified condition, damage resistance/immunity layer, condition immunity, staged-save tracker, `flesh_to_stone` | Complete |
| 33 | `2026-12-31-effect-modifier-layer.md` | Generalised active-effect modifier layer + defensive/offensive buffs and debuffs: 27 spells | Complete |
| 34 | `2026-12-31-restoration-life-effects.md` | Heal/revive/remove-condition/temp-HP/max-HP vocabulary: 14 spells | Complete |
| 35 | `2026-12-31-reaction-economy-completion.md` | Readied-action triggers, reaction-cast spells (`feather_fall`, `shield`, `counterspell`), weapon reach, factory/UI wiring | Complete |
| 36 | `2026-12-31-mobility-and-teleport.md` | Movement modes and teleport primitives: 11 spells | Complete |
| 37 | `2026-12-31-vision-light-detection.md` | Vision/sense effects and light/obscurity: 17 spells | Planned |
| 38 | `2026-12-31-mental-control.md` | Charm, domination, command and forced behavior: 12 spells | Planned |
| 39 | `2026-12-31-conditions-power-words.md` | New debuff conditions and power words: 15 spells | Planned |
| 40 | `2026-12-31-illusions.md` | Illusion subsystem: 8 spells | Planned |
| 41 | `2026-12-31-transformation-terrain.md` | Transformation and terrain change: 12 spells | Planned |
| 42 | `2026-12-31-summoning-created-entities.md` | Summoned creatures, created objects and undead: 22 spells | Planned |
| 43 | `2026-12-31-sustained-zones.md` | Sustained round-over-round zones and multi-area templates: 17 spells | Planned |
| 44 | `2026-12-31-walls-and-barriers.md` | Wall/barrier/antimagic templates: 15 spells | Planned |
| 45 | `2026-12-31-travel-and-planar.md` | Travel, planar and imprisonment effects: 13 spells | Planned |
| 46 | `2026-12-31-utility-and-communication.md` | Out-of-combat/ritual utility, communication and information: 26 spells | Planned |
| 47 | `2026-12-31-high-magic-and-damage.md` | Remaining damage spells and high-level arcane effects: 16 spells | Planned |
| 48 | `2026-12-31-class-framework.md` | `CharacterClass` x12, class resources, feature registry, half/pact casters, class spell lists | Planned |
| 49 | `2026-12-31-class-barbarian.md` | Barbarian levels 1-20 | Planned |
| 50 | `2026-12-31-class-bard.md` | Bard levels 1-20 | Planned |
| 51 | `2026-12-31-class-druid.md` | Druid levels 1-20 | Planned |
| 52 | `2026-12-31-class-monk.md` | Monk levels 1-20 | Planned |
| 53 | `2026-12-31-class-paladin.md` | Paladin levels 1-20 | Planned |
| 54 | `2026-12-31-class-ranger.md` | Ranger levels 1-20 | Planned |
| 55 | `2026-12-31-class-sorcerer.md` | Sorcerer levels 1-20 | Planned |
| 56 | `2026-12-31-class-warlock.md` | Warlock levels 1-20 | Planned |
| 57 | `2026-12-31-full-srd-5.2-conformance.md` | Final conformance sweep: all spells active, all conditions, all classes, coverage register closed | Planned |

Row 32 completion note: all three tasks shipped and reviewed clean (commits
c145616, 64de619, 9ba5c32, fix de12b69; tick commits through c517439). PETRIFIED
is live in the condition registry (15 of 15 conditions) with resistance to all
damage, immunity to poisoned, and the SRD save/attack/speed rows; damage types
are a closed vocabulary threaded through `apply_damage_and_drop` and
`DamageApplied.damage_type`; condition immunity is enforced as a silent no-op;
`Combat.staged_conditions` drives end-of-turn staged saves and `flesh_to_stone`
is active (57 active / 228 deferred spells, transformation bucket 13). The
report lists the petrified/flesh_to_stone deviations. Final whole-plan review
clean; controller full suite at HEAD 1564 passed, 3 deselected, 1 warning.
Parked minors: zero-damage early-return direct test; staged success does not
end the caster's concentration (spec §5 item 3; candidate deviation note in a
docs pass); loader deferred rows bypass staged validation; duplicate conformance
assertions.

Row 33 completion note: all six tasks shipped and reviewed clean (code commits
81838b9, fd851c1, e853aa9, 0faeaf7 + fix b3a7a9b, 4fed478 + fix 0695324, a0c3aeb;
final-review fix wave 9162cdc; tick commits through 797d916). `Combat.buffs` /
`ActiveBuff` / `spell_buff_*` are retired in favour of `Combat.effects` /
`ActiveEffect` / `EffectModifiers` (`src/domain/rules/effects.py`), consulted
through one combined lookup at AC, attack, save, check, damage, movement,
healing, death-save and duration/concentration sites. 27 spells are active:
12 defensive buffs (choice plumbing + `creature_type` for protection_from_evil),
8 roll-modifier spells (`save_buff` verb, one-shot guidance/resistance dice,
repeat saves, warding_bond transfer), 4 reactive buffs (fire_shield,
death_ward, mirror_image, sanctuary), 3 granted actions/movement (jump,
true_strike `weapon_attack` verb, dragons_breath `BREATH_WEAPON` action +
`BreathWeaponResolver`). Coverage: 84 active / 201 deferred (285 total),
20 actions; 21 deviation lines registered. Final whole-plan review found no
Critical/Important; the fix wave added the missing bless d4 on spell attacks
and registered the death-save bane, concentration-duration, stabilize-Medicina
and breath-origin deviations. Controller full suite at 797d916: 1641 passed,
3 deselected, 1 warning; after fix wave 9162cdc: 1642 passed (implementer).
Parked minors in the plan ledger; none block the roadmap.

Row 34 completion note: all six tasks shipped and reviewed clean (code commits
ce3473c, f9f1401, 07d7f49, ed321af, b593da3, 9c7fba0; final-review fix wave
97f8422; tick commits through 1170e4e). 14 spells are active: extended `heal`
(heal, mass_heal, power_word_heal, regenerate), condition restoration with
`condition_choice` (lesser_restoration, greater_restoration, remove_curse),
`stabilize`/`revive` (spare_the_dying, revivify, resurrection,
true_resurrection, raise_dead), and `temp_hp`/`hp_bonus` (false_life, aid).
`HitPoints.temporary`, max-HP increase/decrease, `Character.revive`, and the
`DamageApplied` temp fields (omitted when zero) landed; `Combat.hp_bonuses`
reverts at turn tick, recast and combat end; long rest clears temporary HP.
Final whole-plan review found one Important (aid on a dying/0-HP ally left the
dying tracker and UNCONSCIOUS behind) — fixed by extracting `wake_on_stand_up`
and calling it from `_hp_bonus`, with two new tests. Coverage: 98 active / 187
deferred (285 total), 16 deviation lines registered; controller full suite at
1170e4e: 1708 passed, 3 deselected, 1 warning; after fix wave 1710 passed
(implementer). Parked minors in the plan ledger; none block the roadmap. Noted
for later API work: HTTP `ActionRequest` has no `target_ids` field (pre-existing;
multi-target casts are not expressible over HTTP).

Row 35 completion note: all seven tasks complete (tasks 1-6 reviewed clean;
code commits 13f1efc, 9202ff7, 2433ddd, 85cab50 + fix 093daa1, a70054f, 650c106,
plus this task-7 docs commit). The reaction economy is complete: weapon reach
(`reach_ft` on the weapon model, loader, commands, persistence and the
glaive/halberd/pike/whip rows) drives opportunity-attack reach and melee attack
range; readied actions use the closed `hostile_enters_reach` /
`hostile_leaves_reach` + `weapon_attack` vocabulary with deterministic
`MoveResolver` triggers (legacy free-text triggers still store but never fire);
`shield`, `counterspell`, and `feather_fall` are active reaction casts with
shielded-attack and counterspell-window suspensions that resume without
re-rolling d20s; the composition root wires `ReactionTurnService` and enemy
reaction profiles, and the CLI/FastAPI/web surfaces expose pending reactions
with `react take|decline`, `POST /api/v1/games/{game_id}/reactions`, and the web
reaction panel. Coverage: 101 active / 184 deferred spells (285 total), 21
actions, the reaction-cast deferred bucket removed, the row-29 reaction
deviation rewritten, and 8 reaction-economy deviation lines registered (readied
narrow vocabulary, readied triggers on grid move only, counterspell
components/ally/recursion, shield trigger scope, feather-fall no fall physics,
armed reach with statblocks unchanged, nested reaction windows suppressed,
human reaction no timeout / no new AI capability). Controller full suite at the
final tree: 1810 passed, 3 deselected, 1 warning. Parked minors in the plan
ledger (True Strike reach geometry follow-up, action-window application wiring
notes, and the rest); none block the roadmap.

Row 36 completion note: all seven tasks shipped and reviewed clean (code
commits 4a769f3, b6f9a1d, 2997098, 2654d10, d0372e3, 49b6922, 778c80a; tick
commits through 0fae0f0). 11 spells active: movement modes + effective_speed_ft
(fly, levitate, spider_climb), teleport primitive with destination threading
and `Teleported` event (misty_step, dimension_door), blink ethereal
`Combat.vanished` vanish/return (blink), `aoe_save_buff` (reverse_gravity),
telekinesis STR save/push/source-scoped RESTRAINED strip (telekinesis), and
target-less utility outcomes (floating_disk, knock, rope_trick). Coverage: 112
active / 173 deferred (285 total), 10 new deviation lines registered,
mobility conformance suite added; controller full suite at 0fae0f0: 1860
passed, 3 deselected, 1 warning. Final whole-plan review CLEAN; parked minors
in the plan ledger (vanished-guard scope follow-up, vanished squares in
teleport occupancy/ally checks, blink seed-search cost, utility early-return
breadth). None block the roadmap.

## Known documentation gaps (resolve before the corresponding plan)

- Resolved (Plan 2): PostgreSQL test/dev strategy uses `pgserver` (pip-installable,
  root-free, pgvector bundled for Plan 7; session-scoped fixture verified against
  PostgreSQL 16.2); runtime uses `psycopg` 3 + `DATABASE_URL` with plain-SQL
  migrations. CLAUDE.md §36 needed no amendments.
- Resolved (pre-Plan 10): the API/domain-model contract lives at
  `docs/architecture/domain-model-and-api.md` (endpoint schemas, DTO shapes,
  error→HTTP map, idempotency semantics, persistence model). Plan 10 *web-api*
  argues from it. The duplicate `docs/Agentic Conclave-domain-model-and-api.md`
  remains an architecture-overview copy.
- Resolved (Rules Core R2): SRD 5.2 data (weapons, classes, conditions, spells)
  licensing and source-file layout. R2 ships the `Ruleset` port, the
  `data/rules/*.toml` layout, the validating loader, and the CC-BY-4.0 NOTICE;
  every later R-plan adds its own data file there.

## Conventions for all plans

- TDD: every task is test-first, bite-sized steps, frequent commits.
- Conventional commits scoped by architectural layer, e.g. `feat(domain): ...`.
- No LLM, PostgreSQL, FastAPI, or AI-framework dependencies until their phase's plan.
- The domain layer never imports application, AI, infrastructure, or interface code.
