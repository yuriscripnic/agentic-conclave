# R6 Skills & Contests — design

Date: 2026-10-08
Programme: Rules Core (R1-R10), item R6
Status: written autonomously per standing directive (no interactive review)
Authorities: `docs/Agentic Conclave-Implementation Plan.md` (Part II, R6),
CLAUDE.md, R3/R4/R5 designs.

## 1. Scope

The SRD skill system over the R3/R4 check machinery: the skill list,
proficiency, passive scores, skill-tagged checks (closing R4's sight/hearing
deferral), the helped-advantage claim (closing R3's recorded-but-unclaimed
mapping), the hide DC tied to observers' passive Perception, and contested
checks with the two SRD special attacks (grapple, shove) plus escaping a
grapple.

**In scope:**

- The 18-skill SRD list, each skill mapped to its ability, with sight/hearing
  tags where SRD-relevant.
- `Character.skill_proficiencies: frozenset[SkillType]` (+ persistence
  round-trip; legacy documents default to empty).
- `ability_check` proposals gain `skill: str | None` — a skill tag selects
  the ability (unless an explicit `ability` overrides) and applies
  proficiency.
- Passive scores: `passive_score(character, skill) = 10 + modifier + prof`
  (perception and investigation are the consumers; the helper is general).
- Hide's DC becomes `10 + each observing enemy's passive Perception`? No —
  one DC per attempt: the MAXIMUM over observing enemies'
  `10 + passive Perception modifier`... Decision (documented): the hide DC is
  `10 + the highest observing enemy's Wisdom (Perception) modifier +
  proficiency if that enemy is proficient in Perception`. R4's fixed-DC-10
  test is updated to this rule (the one planned test update).
- Helped advantage: a character in `combat.helped` (someone helped THEM)
  rolls their next ability check with ADVANTAGE, claimed on use (the mapping
  entry is consumed — removed when the check is rolled).
- Contested checks: `CheckResolver.contest(attacker_mod, defender_mod)` —
  both roll d20 + mod; ties favor the defender (SRD: ties go to the... 5.2
  contest: higher total wins, tie = the status quo wins — the defender).
- `ActionType.GRAPPLE`, `SHOVE`, `ESCAPE` join the enum (attack-replacement
  special melee attacks + the escape action), each with a resolver:
  - `grapple`: one free hand, target within 5 ft, same... (enemy target),
    not already grappled; contest: attacker Athletics vs target's
    Athletics/Acrobatics (target's choice — decision: whichever is higher for
    the target, deterministic). Success → target gains `grappled`
    (speed 0 via R4) with source_id = grappler. Failure → nothing. Economy:
    consumes the ACTION category like attack (SRD: replaces one attack; R6
    simplifies to the whole action — documented).
  - `shove`: same shape; success → target gains `prone`, OR is pushed 5 ft
    (decision: prone, always — pushing needs unoccupied-square logic that
    belongs with movement; document).
  - `escape`: the grappled character contests Athletics/Acrobatics (higher)
    vs the grappler's Athletics; success → `grappled` removed. Validate: the
    actor IS grappled (else `invalid_action`).
- `grappled` joins `ConditionType` with `speed_zero=True` (R4 machinery
  applies it); its removal: escape success, grappler death/incapacitation
  (checked at the grappled character's turn start? Decision: the engine
  clears a grapple when the grappler is dead or incapacitated, at the
  grappled character's turn start — simple, pinned by test).

**Out of scope:**

- Passive Investigation/Insight social consumers (the helper exists; no
  consumer yet).
- Push-on-shove (needs movement/position logic — the movement plan).
- Expertise/ jack-of-all-trades and class feature proficiency grants — R8
  (character creation supplies initial proficiencies via the command layer).
- Tool proficiencies.

Exit criterion (impl plan): `CheckResolver`'s check and save paths are
reachable from real actions.

## 2. Skill model

New module `src/domain/rules/skills.py`:

```python
class SkillType(StrEnum):
    ACROBATICS = "acrobatics"        # dex
    ANIMAL_HANDLING = "animal_handling"  # wis
    ARCANA = "arcana"                # int
    ATHLETICS = "athletics"          # str
    DECEPTION = "deception"          # cha
    HISTORY = "history"              # int
    INSIGHT = "insight"              # wis
    INTIMIDATION = "intimidation"    # cha
    INVESTIGATION = "investigation"  # int
    MEDICINE = "medicine"            # wis
    NATURE = "nature"                # int
    PERCEPTION = "perception"        # wis
    PERFORMANCE = "performance"      # cha
    PERSUASION = "persuasion"        # cha
    RELIGION = "religion"            # int
    SLIGHT_OF_HAND = "slight_of_hand"  # dex
    STEALTH = "stealth"              # dex
    SURVIVAL = "survival"            # wis

SKILL_ABILITY: dict[SkillType, AbilityType]
SKILL_TAGS: dict[SkillType, frozenset[str]]  # {"sight"}, {"hearing"}, both, or empty
```

(The SRD's "Sleight of Hand" is spelled `slight_of_hand` as the enum value —
the CLI accepts "sleight of hand" too; the CLI's tolerance is presentation.)

Tags: perception = {sight, hearing}; investigation = {sight}; stealth =
{sight}; survival = {sight}; animal_handling/performance/deception/
intimidation/persuasion = {hearing}; the rest empty. (Documented
interpretation: tags drive blinded/deafened auto-failures; the R4 ruling's
"sight-based" now means "the check's skill carries the sight tag".)

## 3. Resolution changes

- `CheckResolver.ability_check` gains nothing (it takes modifiers); the
  RESOLVERS compute modifier + proficiency:
  `modifier = ability modifier + (proficiency_bonus(level) if proficient)`.
  The event's `modifier` field now includes proficiency (R3's events carry
  the applied total modifier — unchanged shape, richer value).
- `AbilityCheckResolver`: `skill` validated (unknown → `invalid_action`);
  ability = proposal.ability or SKILL_ABILITY[skill]; proficiency from
  `character.skill_proficiencies`; blinded/deafened auto-fail when the
  check's tags intersect the character's sight/hearing auto-fail flags; the
  helped-advantage claim: if the actor is in `combat.helped`, mode becomes
  ADVANTAGE (combined per the stacking rule) and the mapping entry is
  removed (claimed).
- `HideResolver`: DC = 10 + max over observing (living, LOS-having) enemies'
  perception modifier (their wis mod + prof if Perception-proficient); a
  blinded actor already rejects (R4); the hide check itself is a DEX
  (Stealth) check — proficiency applies (decision: hide uses the Stealth
  skill automatically).
- Passive scores: `passive_score(character, skill)` helper in skills.py.
- `SavingThrowResolver`: saves are not skill-tagged in R6 (SRD saves use
  save proficiencies — save proficiency is a class feature; R8 supplies
  initial save proficiencies; the resolver's modifier stays the flat ability
  modifier until then, documented).

## 4. Contests and the three new actions

`CheckResolver.contest(a_mod: int, b_mod: int) -> ContestResult(winner: str,
a_roll, a_total, b_roll, b_total)` — winner "a"/"b", tie → "b" (defender).

New resolvers in `src/domain/rules/actions/contests.py`:

- `GrappleResolver`: validate — `validate_turn`; a board (grappling is
  positional; ungridded → `action_unavailable`); target present/alive/not
  dead/enemy side (`invalid_target`); within 5 ft (`out_of_range`); actor
  has at least one free hand (decision: the actor is not wielding a
  two-handed weapon — no two-handed flag exists yet, so the check is:
  the actor is not the one being grappled and has no `grappled` condition
  themselves; a grappled actor cannot grapple); target not already grappled
  (`invalid_action`). Resolve: `GrappleContested(actor, target)` → contest
  (actor STR + prof-if-Athletics vs target's max(athletics, acrobatics)
  modifiers) → success: target gains `ActiveCondition(type=GRAPPLED,
  source_id=actor)`; events `GrappleResolved(actor, target, success)`.
- `ShoveResolver`: same validation shape (target not prone already? SRD
  allows shoving a prone target — pointless; reject `invalid_action` "already
  prone"); success → target gains `prone` (sourceless); `ShoveResolved`.
- `EscapeResolver`: validate — actor HAS `grappled` (else `invalid_action`);
  resolve: contest (actor's max(athletics, acrobatics) vs grappler's
  athletics) → success: remove `grappled`; `EscapeResolved(actor, success)`.
  Economy: ACTION.
- Grapple auto-clear: at a grappled character's turn start
  (`advance_turn`), if their grappler (`source_id`) is dead or has a
  blocks_actions condition → remove `grappled` (reason "removed"), event
  included in the turn flow (no separate event type — `ConditionRemoved`
  with reason "removed" is the record).

## 5. Events

```text
GrappleContested(actor_id, target_id)   # requested
GrappleResolved(actor_id, target_id, a_roll, a_total, b_roll, b_total, success)
ShoveContested(actor_id, target_id)
ShoveResolved(actor_id, target_id, a_roll, a_total, b_roll, b_total, success)
EscapeContested(actor_id)
EscapeResolved(actor_id, a_roll, a_total, b_roll, b_total, success)
```

(Contest events carry both sides' rolls — both are public outcomes.)

## 6. CLI

New verbs: `grapple <target>`, `shove <target>`, `escape` — routed through
the shared submission block; `/help` updated. `check <ability>` gains
`check <skill> [dc]` — the CLI accepts a skill name; `parse_input` passes it
through and the resolver validates (CLI stays syntax-only).

## 7. Errors

Reused codes only: `invalid_action` (unknown skill, not grappled, already
grappled/prone, ungridded grapple), `invalid_target`, `out_of_range`,
`action_unavailable`, `not_your_turn`, `combat_not_active`. No new types.

## 8. Testing

TDD; seeded.

- Skill model: every skill maps to its SRD ability; tags pinned.
- Proficiency: a proficient character's check modifier includes the bonus;
  a non-proficient one's does not; the event's modifier field reflects it.
- Unknown skill → `invalid_action`; explicit ability overrides the skill's
  default ability.
- Passive scores: formula pinned; perception with proficiency.
- Hide: DC vs observers' passive Perception (seeded: an observer with a high
  passive perception raises the DC); the R4 fixed-10 test updated.
- Helped advantage: a helped actor's check rolls with advantage and the
  mapping is consumed (second check rolls normal).
- Contests: tie → defender; each side's rolls recorded.
- Grapple/shove/escape: validate-reject matrix; seeded success/failure;
  grappled speed-zero via R4 (dash rejects); grapple auto-clear on grappler
  death/incapacitation.
- Persistence: skill_proficiencies round-trip; legacy documents default
  empty.
- Existing suite: the R4 fixed-hide-DC test and any flat-modifier assertions
  are the named updates; everything else byte-for-byte.

## 9. Failure modes

- Unknown skill string → `invalid_action`, never a crash.
- Grapple without a board → `action_unavailable` (positional mechanic).
- Escaping with no grapple → `invalid_action`.
- A grappled character dashing → `action_unavailable` (speed 0 via R4).
- Tie on a contest → defender wins (status quo) — pinned.
