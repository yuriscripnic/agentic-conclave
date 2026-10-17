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
    "thunderwave push",
    "everyone-but-caster",
    "death saving throws",
    "guiding bolt",
    "cantrips",
    "sacred flame",
    "sunburst",
    "ray_of_sickness",
    "anchors east",
    "magic missile",
    "petrified",
    "paralyzed",
    "unarmored",
    "Extra Attack",
    "Sneak Attack",
    "armor item data",
    "path-independent straight-line cost",
)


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
    ):
        assert member in report, member


def test_report_conditions_compare_against_srd_list() -> None:
    report = build_coverage_report(_ruleset())
    for condition in SRD_CONDITIONS:
        assert condition in report, condition
    # The three SRD conditions not shipped are named as gaps.
    for gap in ("charmed", "exhaustion", "petrified"):
        assert gap in report, gap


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


def test_rules_coverage_report_is_fresh() -> None:
    """Regenerating the report must reproduce the committed file exactly."""
    committed = COMMITTED.read_text(encoding="utf-8")
    assert build_coverage_report(_ruleset()) == committed
