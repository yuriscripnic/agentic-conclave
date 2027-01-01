"""The rules-coverage report (R10 spec §5): sections, deviations, freshness."""

from pathlib import Path

from infrastructure.rules.coverage_report import build_coverage_report
from infrastructure.rules.loader import load_ruleset

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data/rules/dnd5e-srd-5.2"
COMMITTED = ROOT / "docs/rules-coverage.md"

# SRD 5.2 condition list (SRD 5.2, ch. 2 "Appendix A: Conditions").
SRD_CONDITIONS = (
    "blinded",
    "charmed",
    "deafened",
    "exhaustion",
    "frightened",
    "grappled",
    "incapacitated",
    "invisible",
    "paralyzed",
    "petrified",
    "poisoned",
    "prone",
    "restrained",
    "stunned",
    "unconscious",
)

# Spec §3 documented-deviations register: each entry is named in the report.
DEVIATIONS = (
    "everyone-but-caster",
    "anchors east",
    "magic missile",
    "petrified's narrative clauses",
    "speed-0 rider",
    "Magic-action retry",
    "committed petrification persists",
    "paralyzed",
    "unarmored",
    "Sneak Attack",
    "path-independent straight-line cost",
    "haste's extra-Attack rider",
    "haste's detrimental end",
    "jump geometry",
    "cylinder AoE templates have no height",
    "ice_storm's split damage",
    "10-minute casting time",
    "scale damage dice by slot level",
    "invisibility ends when the target makes an attack roll",
    "no difficult-terrain movement model",
    "possession/dominate clause",
    "choice of skill for guidance",
    "does not model size categories",
    "shared through the effect lookup by spell attacks",
    "not on movement",
    "success-side clause",
    "allies-within-30-ft aura",
    "retaliates with 2d8 of the other type",
    "applies to spell attack hits",
    "sanctuary forces a WIS save before weapon and spell attack rolls only",
    "spending 10 ft of movement for one move of up to 30 ft",
    "fixed radiant damage",
    "15-ft cone breath action",
    "bane requires three targets",
    "death_ward clamps",
    "bane's save penalty die is not subtracted from death saving throws",
    "concentration effects do not expire at their spell's duration",
    "the stabilize check is a flat Wisdom check",
    "cone origin is accepted from the proposal",
    "700-point pool is allocated to the named targets in proposal order",
    "Prone reaction stand-up is not modeled",
    "restricted to the caster's side",
    "one-hour riders",
    "ignore the time-since-death limits",
    "-4 penalty to D20 Tests",
    "ten-day limit and willingness clause",
    "one-hour casting times are modeled as actions",
    "only `poisoned` is ended on revival",
    "recorded no-op",
    "Hit-Point-maximum-reduction vocabulary",
    "end one condition per cast",
    "keep-or-replace choice is pinned to keeping the larger pool",
    "do not reverse XP already awarded at death",
    "only the shipped cleric/wizard classes",
    "diamonds, prayer wheel, white cloth, alcohol",
    "now uses weapon reach for opportunity attacks",
    "readied-action vocabulary is intentionally narrow",
    "readied triggers fire only on grid `move`",
    "counterspell has no component data",
    "shield triggers only on an attack-roll hit",
    "feather_fall has no vertical or falling model",
    "reach is a property of the equipped melee weapon",
    "nested reaction windows are suppressed while a suspension is active",
    "no new AI capability beyond reaction decisions",
    "a human reaction has no timeout",
    "mobility spells use the 2D grid with no vertical axis",
    "`fly`'s concentration end does not drop a flying target",
    "`levitate` targets one creature with a CON save through `save_buff`",
    "`spider_climb`'s extra target per slot above 2 is not modeled",
    "describe/visualise (no-sight) destinations are restricted to board squares",
    "`blink`'s Ethereal Plane is a `Combat.vanished` flag",
    "`reverse_gravity` affects everyone in the `cylinder(50)` except the caster",
    "`telekinesis` resolves once at cast as a Strength saving throw",
    "`floating_disk`, `rope_trick` and `knock` are deterministic recorded utility outcomes",
    "the rows list only the shipped wizard class until the class framework",
)

# Deferred-reason buckets after the spell-vocabulary-growth activations,
# the Task 4 reason refresh, flesh_to_stone's activation in the
# petrified-condition row, the effect-modifier layer's activation of the
# 27 buff/debuff spells, the restoration-life-effects row's 14
# activations, and the reaction-economy row's 3 reaction-cast activations
# (row 36 mobility Task 1 added 3, Task 2 added 2, Task 3 added 1,
# Task 4 added 1, Task 5 added 1 and Task 6 added 3: 112 active / 173
# deferred of 285).
DEFERRED_BUCKETS = {
    "bespoke spell semantics are not in implemented vocabulary": 4,
    "condition or forced behavior is not in implemented vocabulary": 25,
    "effect is not in implemented vocabulary": 45,
    "effect not in implemented vocabulary": 1,
    "multi-area template placement is not in implemented vocabulary": 2,
    "out-of-combat or ritual utility is not in implemented vocabulary": 10,
    "raising or creating undead is not in implemented vocabulary": 2,
    "summoning a creature or object is not in implemented vocabulary": 14,
    "sustained effect is not in implemented vocabulary": 10,
    "sustained illusion is not in implemented vocabulary": 4,
    "transformation or terrain change is not in implemented vocabulary": 13,
    "travel or planar effect is not in implemented vocabulary": 13,
    "vision or sense effect is not in implemented vocabulary": 13,
    "vision-blocking or light-level effect is not in implemented vocabulary": 4,
    "wall or barrier template is not in implemented vocabulary": 13,
}


def _ruleset():
    return load_ruleset(DATA)


def test_report_is_deterministic() -> None:
    assert build_coverage_report(_ruleset()) == build_coverage_report(_ruleset())


def test_report_sections_present() -> None:
    report = build_coverage_report(_ruleset())
    for heading in (
        "## Actions",
        "## Conditions",
        "## Skills",
        "## Classes",
        "## Spells",
        "## Documented deviations",
    ):
        assert heading in report, heading


def test_report_actions_section_covers_every_action_type() -> None:
    report = build_coverage_report(_ruleset())
    for member in (
        "attack",
        "ability_check",
        "saving_throw",
        "dash",
        "dodge",
        "disengage",
        "help",
        "hide",
        "ready",
        "search",
        "use_item",
        "move",
        "stabilize",
        "grapple",
        "shove",
        "escape",
        "unequip_armor",
        "cast_spell",
        "opportunity_attack",
        "readied_attack",
        "breath_weapon",
    ):
        assert member in report, member
    assert "All 21 members" in report


def test_report_conditions_compare_against_srd_list() -> None:
    report = build_coverage_report(_ruleset())
    for condition in SRD_CONDITIONS:
        assert condition in report, condition
    # Every SRD 5.2 condition is shipped (`exhaustion` as the `exhausted`
    # track); the report names no condition gap and no deviation saying a
    # condition is missing.
    assert "Implemented: 15 of the 15 SRD 5.2 conditions" in report
    assert "Not implemented: none" in report
    assert "not shipped" not in report.lower()


def test_report_spells_section_counts_match_registry() -> None:
    from infrastructure.rules.loader import spell_coverage

    ruleset = _ruleset()
    active, deferred = spell_coverage(ruleset)
    report = build_coverage_report(ruleset)
    assert f"{active} active" in report
    assert f"{deferred} deferred" in report


def test_report_lists_documented_deviations() -> None:
    report = build_coverage_report(_ruleset())
    for deviation in DEVIATIONS:
        assert deviation in report, deviation


def test_report_spells_section_pins_deferred_reason_buckets() -> None:
    ruleset = _ruleset()
    report = build_coverage_report(ruleset)
    assert "unmapped vocabulary gap" not in report
    assert sum(DEFERRED_BUCKETS.values()) == 173
    buckets: dict[str, int] = {}
    for line in report.splitlines():
        if line.startswith("| ") and line.endswith(" |") and " | " in line:
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if len(cells) == 3 and cells[1].isdigit():
                buckets[cells[0]] = int(cells[1])
    assert buckets == DEFERRED_BUCKETS


def test_reaction_economy_completion_register() -> None:
    """Row 35's register: reaction-cast spells are active, the reaction-cast
    deferred bucket is gone, the actions section pins 21 members, and the
    reaction-economy deviations are listed."""
    from infrastructure.rules.loader import spell_coverage

    ruleset = _ruleset()
    report = build_coverage_report(ruleset)
    assert spell_coverage(ruleset) == (112, 173)
    assert "112 active and 173 deferred" in report
    assert "All 21 members" in report
    assert "readied_attack" in report
    assert "reaction cast is not in implemented vocabulary" not in report
    for deviation in (
        "now uses weapon reach for opportunity attacks",
        "readied-action vocabulary is intentionally narrow",
        "readied triggers fire only on grid `move`",
        "counterspell has no component data",
        "shield triggers only on an attack-roll hit",
        "feather_fall has no vertical or falling model",
        "reach is a property of the equipped melee weapon",
        "nested reaction windows are suppressed while a suspension is active",
        "no new AI capability beyond reaction decisions",
        "a human reaction has no timeout",
    ):
        assert deviation in report, deviation


def test_rules_coverage_report_is_fresh() -> None:
    """Regenerating the report must reproduce the committed file exactly."""
    committed = COMMITTED.read_text(encoding="utf-8")
    assert build_coverage_report(_ruleset()) == committed
