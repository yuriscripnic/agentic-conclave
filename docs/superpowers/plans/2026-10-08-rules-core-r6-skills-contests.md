# R6 Skills & Contests Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The SRD skill system (18 skills, proficiency, passive scores, sight/hearing tags), the helped-advantage claim, the hide DC vs observers' passive Perception, and contested checks with grapple/shove/escape.

**Architecture:** `src/domain/rules/skills.py` holds the skill model. Check resolvers compute modifier + proficiency and consult skill tags (blinded/deafened auto-fail), the helped mapping (advantage, consumed), and passive Perception (hide DC). Three new `ActionType` members (grapple, shove, escape) get contest resolvers in `src/domain/rules/actions/contests.py`; `grappled` joins the R4 condition machinery with `speed_zero`.

**Tech Stack:** Python 3.12+, pytest, no new dependencies.

**Spec:** `docs/superpowers/specs/2026-10-08-rules-core-r6-skills-contests-design.md` — the plan argues from the spec; executors read both.

## Global Constraints

- CLAUDE.md mandatory; TDD; seeded determinism; domain purity.
- Contests: higher total wins; a tie goes to the defender (status quo).
- Economy consumed exactly as attack does — after validation, before effects.
- Reused error codes only; no new error types.
- Hide uses the Stealth skill automatically (proficiency applies).
- Saves stay flat ability modifiers until R8 (save proficiencies are class features).
- Every commit ends with `Co-Authored-By: Claude Code <noreply@anthropic.com>`.

## Review Focus

1. **Unknown skill string** → `invalid_action`, never a crash. Task 3.
2. **Helped mapping consumed exactly once** — a second check rolls normal. Task 4.
3. **Tie on a contest → defender** — pinned. Task 5.
4. **Grappled speed-zero via R4** — a grappled character's dash rejects; the budget is 0 at their next turn. Task 5.
5. **Grapple auto-clear** — grappler dead/incapacitated → the grapple ends at the grappled character's turn start. Task 5.

---

## File Structure

```text
src/domain/rules/skills.py                    # NEW: SkillType, SKILL_ABILITY, SKILL_TAGS, passive_score
src/domain/character/character.py             # skill_proficiencies: frozenset[SkillType]
src/infrastructure/persistence/postgres/mapping.py  # proficiencies round-trip
src/domain/rules/actions/base.py              # GRAPPLE/SHOVE/ESCAPE join ActionType + ACTION_CATEGORY
src/domain/rules/actions/contests.py          # NEW: GrappleResolver, ShoveResolver, EscapeResolver
src/domain/rules/actions/checks_actions.py    # skill tags, proficiency, helped advantage
src/domain/rules/actions/hide.py              # DC vs observers' passive Perception; stealth skill
src/domain/rules/checks.py                    # contest()
src/domain/rules/conditions.py                # GRAPPLED member + row (speed_zero)
src/domain/combat/engine.py                   # registrations; grapple auto-clear at turn start
src/application/game_service.py               # (verify generic types pick up new members)
src/session/play.py                           # verbs grapple/shove/escape; check <skill>
src/interfaces/cli/app.py                     # /help text
src/domain/events/events.py                   # 6 new events
tests/domain/test_skills.py                   # NEW
tests/domain/test_actions.py                  # check/hide/contest tests
tests/domain/test_combat.py                   # grapple auto-clear
tests/infrastructure/test_postgres_mapping.py # proficiencies round-trip
```

---

### Task 1: Skill model and passive scores

**Files:**
- Create: `src/domain/rules/skills.py`
- Test: `tests/domain/test_skills.py`

**Interfaces:**
- Produces: `SkillType(StrEnum)` with the 18 members (spec §2, including `SLIGHT_OF_HAND = "slight_of_hand"`); `SKILL_ABILITY: dict[SkillType, AbilityType]` (SRD mapping); `SKILL_TAGS: dict[SkillType, frozenset[str]]` (perception {sight, hearing}, investigation/stealth/survival {sight}, animal_handling/performance/deception/intimidation/persuasion {hearing}, rest empty); `passive_score(character, skill) -> int = 10 + ability modifier + (proficiency_bonus(level) if skill in character.skill_proficiencies else 0)` (the character protocol: anything with `ability_scores`, `level`, `skill_proficiencies`).

- [ ] **Step 1: Write the failing tests**

```python
# tests/domain/test_skills.py
import pytest

from domain.character.abilities import AbilityType
from domain.rules.progression import proficiency_bonus
from domain.rules.skills import SKILL_ABILITY, SKILL_TAGS, SkillType, passive_score


def test_all_eighteen_skills_map_to_srd_abilities() -> None:
    assert SKILL_ABILITY[SkillType.ATHLETICS] is AbilityType.STRENGTH
    assert SKILL_ABILITY[SkillType.ACROBATICS] is AbilityType.DEXTERITY
    assert SKILL_ABILITY[SkillType.ARCANA] is AbilityType.INTELLIGENCE
    assert SKILL_ABILITY[SkillType.PERCEPTION] is AbilityType.WISDOM
    assert SKILL_ABILITY[SkillType.DECEPTION] is AbilityType.CHARISMA
    assert len(SKILL_ABILITY) == 18


def test_sight_and_hearing_tags() -> None:
    assert SKILL_TAGS[SkillType.PERCEPTION] == frozenset({"sight", "hearing"})
    assert SKILL_TAGS[SkillType.STEALTH] == frozenset({"sight"})
    assert SKILL_TAGS[SkillType.ATHLETICS] == frozenset()


class _Char:
    """Minimal stand-in satisfying the passive_score protocol."""

    level = 1

    def __init__(self, profs: frozenset[SkillType]) -> None:
        from domain.character.abilities import AbilityScores

        self.ability_scores = AbilityScores(
            strength=10, dexterity=10, constitution=10,
            intelligence=10, wisdom=14, charisma=10,
        )
        self.skill_proficiencies = profs


def test_passive_score_formula() -> None:
    plain = _Char(frozenset())
    assert passive_score(plain, SkillType.PERCEPTION) == 12  # 10 + 2 wis
    skilled = _Char(frozenset({SkillType.PERCEPTION}))
    assert passive_score(skilled, SkillType.PERCEPTION) == 14  # +2 prof
```

- [ ] **Step 2: Run to verify they fail** (ImportError).
- [ ] **Step 3: Implement** `skills.py` per the Interfaces block.
- [ ] **Step 4: Run** `pytest tests/domain/test_skills.py -v` then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/skills.py tests/domain/test_skills.py
git commit -m "feat(rules): add the SRD skill model and passive scores

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 2: Character skill proficiencies + persistence

**Files:**
- Modify: `src/domain/character/character.py` (`skill_proficiencies: frozenset[SkillType] = frozenset()`), `src/infrastructure/persistence/postgres/mapping.py` (serialize as sorted type-value list; load accepts a list of strings, unknown → corrupt-state error; legacy documents without the key default empty)
- Test: `tests/domain/test_character.py`, `tests/infrastructure/test_postgres_mapping.py`

**Interfaces:**
- Consumes: Task 1's `SkillType`.
- Produces: the field (constructor kwarg, defaults empty); persistence round-trip.

- [ ] **Step 1: Write the failing tests**: constructor + round-trip (a character with `{ATHLETICS, STEALTH}` survives save→load; a legacy document without the key loads empty).
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** the field and the mapping changes.
- [ ] **Step 4: Run** `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain/character/character.py src/infrastructure/persistence/postgres/mapping.py tests
git commit -m "feat(character): add skill proficiencies with persistence

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 3: Skill-tagged checks with proficiency

**Files:**
- Modify: `src/application/commands.py` (`SubmitActionCommand.skill: str | None = None`), `src/application/game_service.py` (`_proposal_from` passes skill through), `src/domain/rules/actions/base.py` (`GenericActionProposal.skill: SkillType | None = None` — validated at the boundary like ability), `src/domain/rules/actions/checks_actions.py` (skill → ability + proficiency + tags; blinded/deafened auto-fail when the skill's tags intersect the combined auto-fail flags)
- Test: `tests/domain/test_actions.py`, `tests/application/test_game_service.py`

**Interfaces:**
- Consumes: Tasks 1-2; R4's effects table (`auto_fail_checks_sight/hearing`).
- Produces: check resolution rule — `ability = proposal.ability or SKILL_ABILITY[skill]` when a skill is given; unknown skill → boundary `InvalidActionError` (like ability) AND domain `invalid_action`; `modifier = ability modifier + (proficiency_bonus(level) if skill in proficiencies)`; blinded + a sight-tagged skill → the check auto-fails (rolled, success=False — same shape as the R4 save auto-fail); deafened + hearing-tagged → same. No skill → today's flat behavior (blinded does NOT auto-fail a tagless check — R4 ruling stands).

- [ ] **Step 1: Write the failing tests**:
  - a Perception-proficient character's `check perception` has modifier = wis + prof (seeded total pinned).
  - a non-proficient character's same check lacks the bonus.
  - unknown skill `check flying` → rejected, no crash (boundary + domain).
  - an explicit `ability` overrides the skill's default ability.
  - a blinded character's `check perception` (sight tag) auto-fails; their `check athletics` (no tag) rolls normally.
  - a deafened character's `check animal_handling` (hearing tag) auto-fails.
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** the boundary pass-through and the resolver changes.
- [ ] **Step 4: Run** `pytest tests/domain -q`, `pytest tests/application -q`, then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/application/commands.py src/application/game_service.py src/domain/rules/actions tests
git commit -m "feat(rules): skill-tagged checks with proficiency

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 4: Helped advantage and the hide DC

**Files:**
- Modify: `src/domain/rules/actions/checks_actions.py` (helped claim), `src/domain/rules/actions/hide.py` (DC = 10 + max observing enemy's perception modifier; the check is DEX (Stealth) with proficiency)
- Test: `tests/domain/test_actions.py`

**Interfaces:**
- Consumes: Tasks 1-3; R3's `combat.helped` mapping (helped ally → helper); R4's `fear_source_in_sight` pattern for the observer loop (`line_of_sight`).
- Produces:
  - In `AbilityCheckResolver.resolve` (and `SearchResolver`? Decision: NO — help's benefit applies to ability checks the helped character makes; search is the same machinery, so INCLUDE search — both claim the mapping): if `actor.id in combat.helped` → mode gains ADVANTAGE (stacking rule) and the mapping entry is REMOVED (claimed once; Review Focus 2).
  - `HideResolver`: DC = `10 + max(perception modifier of observing enemies)` where an observing enemy is living, positioned, and has LOS to the actor's square; no observing enemies → DC 10. The hide check's modifier = dex + (prof if Stealth proficient).

- [ ] **Step 1: Write the failing tests**:
  - a helped actor's check rolls with ADVANTAGE (seeded, discriminating) and `combat.helped` is empty afterwards; a second check rolls NORMAL.
  - hide DC: an enemy with wis 14 (+2) observing → DC 12 (seed a roll that beats DC 10 but not 12 — e.g. natural 11 with dex +1 = 12... choose seeds carefully with `_seed_where`); an enemy without LOS → not observing (DC 10).
  - a Stealth-proficient hider's modifier includes the proficiency bonus.
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** both.
- [ ] **Step 4: Run** `pytest tests/domain -q` then `pytest -q` — the R4 fixed-DC-10 hide test updates here (named update).
- [ ] **Step 5: Commit**

```bash
git add src/domain/rules/actions/checks_actions.py src/domain/rules/actions/hide.py tests/domain/test_actions.py
git commit -m "feat(rules): helped advantage and perception-gated hiding

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 5: Contests and grapple/shove/escape

**Files:**
- Modify: `src/domain/rules/checks.py` (`contest`), `src/domain/rules/conditions.py` (`GRAPPLED` member + row `speed_zero=True`), `src/domain/rules/actions/base.py` (`GRAPPLE`/`SHOVE`/`ESCAPE` → ActionType, ACTION category), `src/domain/rules/actions/contests.py` (NEW: three resolvers), engine registration, `src/domain/combat/engine.py` `advance_turn` (grapple auto-clear at turn start), `src/session/play.py` (verbs `grapple <t>`, `shove <t>`, `escape`), `src/interfaces/cli/app.py` (/help)
- Test: `tests/domain/test_actions.py`, `tests/domain/test_combat.py`, `tests/session/test_play.py`

**Interfaces:**
- Consumes: Tasks 1-4; R4's `apply_condition`/`effects_for`; `CheckResolver`.
- Produces (spec §4):
  - `CheckResolver.contest(a_mod, b_mod) -> ContestResult(winner, a_roll, a_total, b_roll, b_total)` — tie → "b".
  - `GrappleResolver` / `ShoveResolver` / `EscapeResolver` per spec §4's contracts (validation orders, events `GrappleContested/Resolved`, `ShoveContested/Resolved`, `EscapeContested/Resolved`).
  - Grapple auto-clear: at the grappled character's turn start, grappler dead or blocks_actions → `grappled` removed (reason "removed").
  - CLI verbs through the shared block.

- [ ] **Step 1: Write the failing tests**:
  - contest tie → defender (seeded equal rolls).
  - grapple reject matrix: no board, missing/dead/ally target, out of reach, already grappled target, grappled actor.
  - seeded grapple success → target has `grappled` with source_id=actor; failure → nothing; economy consumed either way.
  - grappled target's dash rejects; their next-turn budget is 0.
  - shove success → target prone; already-prone target rejects.
  - escape: not-grappled actor rejects; seeded success removes the condition; failure keeps it.
  - grapple auto-clear: grappler killed → at the grappled character's next turn start the condition is gone.
  - CLI verbs reach the engine.
- [ ] **Step 2: Run to verify they fail.**
- [ ] **Step 3: Implement** per spec §4 (the contest resolvers mirror the R3 resolver pattern).
- [ ] **Step 4: Run** `pytest tests/domain -q`, `pytest tests/session -q`, then `pytest -q`.
- [ ] **Step 5: Commit**

```bash
git add src/domain src/application src/session tests
git commit -m "feat(rules): contested checks with grapple, shove, and escape

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

### Task 6: Renderer formatters, full suite, README row

**Files:**
- Modify: `src/interfaces/cli/renderer.py` (formatters for the 6 new events), `docs/superpowers/plans/README.md` (R6 row → Complete)
- Test: `tests/interfaces/test_renderer.py`, whole suite

- [ ] **Step 1: Write the failing renderer test** (non-None for each new event type).
- [ ] **Step 2: Run to verify it fails.**
- [ ] **Step 3: Implement** the formatters.
- [ ] **Step 4: Full suite** `pytest -q` — PASS, counts reported.
- [ ] **Step 5: README row + commit**

```bash
git add src/interfaces/cli/renderer.py tests/interfaces/test_renderer.py docs/superpowers/plans/README.md
git commit -m "docs(plans): mark R6 skills and contests complete

Co-Authored-By: Claude Code <noreply@anthropic.com>"
```

---

## Self-Review Checklist (run before execution)

1. **Spec coverage** — §2 skill model → Task 1; proficiencies → Task 2; §3 resolution changes → Tasks 3-4; §4 contests → Task 5; §5 events → Task 5; §6 CLI → Tasks 5; §7 errors → throughout; §8 testing → each task; §9 failure modes → Review Focus 1-5 in Tasks 3, 4, 5, 5, 5.
2. **Placeholder scan** — Tasks 3-5's test steps are behavioral pins over existing helpers (named); implementation steps name exact consultation points. No TBD/TODO.
3. **Type consistency** — `SkillType`/`SKILL_ABILITY`/`SKILL_TAGS`/`passive_score`; `ContestResult(winner, a_roll, a_total, b_roll, b_total)`; event field names match spec §5.
4. **Review Focus** — unknown skill (T3), helped-once (T4), tie-to-defender (T5), grappled speed-zero (T5), auto-clear (T5).
## Ledger rulings

Grapple/shove success applies the condition directly and records only GrappleResolved/ShoveResolved(success=True) — no ConditionApplied; R10 conformance reads the resolved events, not condition events.
