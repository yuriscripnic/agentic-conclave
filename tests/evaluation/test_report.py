# tests/evaluation/test_report.py
"""Report writer tests (spec §4.6): naming, shape, and hygiene."""

import json

from evaluation.model import (
    EventSummary,
    RunRecord,
    Scenario,
    ScenarioResult,
    TurnSummary,
)
from evaluation.report import write_report

_METRICS = {
    "legal_action_rate": 1.0,
    "rejection_count": 3,
    "retry_count": 0,
    "rule_adherence": 0.5,
    "fallback_rate": 0.5,
    "invalid_decision_count": 3,
    "memory_retrievals_per_game": 2,
    "memory_retrievals_per_turn": 1.5,
}


def _result() -> ScenarioResult:
    scenario = Scenario(
        name="goblin-skirmish", description="d", seed=42, steps=("attack goblin scout",)
    )
    run = RunRecord(
        run_index=0,
        seed=42,
        event_summaries=(
            EventSummary(sequence=1, event_type="combat_started"),
            EventSummary(sequence=2, event_type="turn_started", actor="Arin"),
        ),
        invocation_summaries=(),
        turn_reports=("accepted",),
        party_messages=("Brix: Focus the nearest standing foe.",),
        duration_ms=120,
        turns=(
            TurnSummary(
                actor_name="Brix",
                accepted=True,
                proposal_source="model",
                action_attempts=2,
                rejection_count=1,
                memory_retrieved=3,
            ),
        ),
    )
    return ScenarioResult(
        scenario=scenario,
        provider="fake",
        model="z-ai/glm-5.3-flash",
        runs=(run,),
        checks=(),
        metrics=dict(_METRICS),
        rejection_reasons={"invalid target": 3},
        rejection_action_types={"attack": 2, "escape": 1},
    )


def test_write_report_writes_parseable_json_with_the_contract_name(tmp_path) -> None:
    path = write_report(_result(), tmp_path)

    assert path.parent == tmp_path
    assert path.name.startswith("goblin-skirmish-fake-z-ai-glm-5.3-flash-42-")
    assert path.name.endswith(".json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["scenario"]["name"] == "goblin-skirmish"
    assert payload["provider"] == "fake"
    assert payload["metrics"]["legal_action_rate"] == 1.0
    assert payload["runs"][0]["event_types"] == ["combat_started", "turn_started"]
    assert payload["runs"][0]["party_messages"] == ["Brix: Focus the nearest standing foe."]


def test_report_includes_turn_summaries_and_action_type_breakdown(tmp_path) -> None:
    path = write_report(_result(), tmp_path)

    payload = json.loads(path.read_text(encoding="utf-8"))

    assert payload["rejection_action_types"] == {"attack": 2, "escape": 1}
    assert payload["runs"][0]["turn_reports"] == ["accepted"]
    assert payload["runs"][0]["turns"] == [
        {
            "actor_name": "Brix",
            "accepted": True,
            "proposal_source": "model",
            "action_attempts": 2,
            "rejection_count": 1,
            "memory_retrieved": 3,
        }
    ]
    assert payload["metrics"] == _METRICS


def test_write_report_creates_a_missing_out_dir(tmp_path) -> None:
    out_dir = tmp_path / "nested" / "eval-results"

    path = write_report(_result(), out_dir)

    assert out_dir.is_dir()
    assert path.exists()


def test_report_never_contains_secrets_or_prompts(tmp_path) -> None:
    path = write_report(_result(), tmp_path)

    text = path.read_text(encoding="utf-8")
    assert "OPENROUTER_API_KEY" not in text
    assert "api_key" not in text.lower()
    assert "prompt" not in text.lower()