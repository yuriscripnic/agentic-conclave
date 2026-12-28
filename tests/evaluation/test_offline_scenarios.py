# tests/evaluation/test_offline_scenarios.py
"""Offline end-to-end checks for the two later scenarios (spec §4.4)."""

from collections.abc import Mapping
from typing import Any

import pytest

import session.factory as factory_module
from ai.models.fake import FakeModelGateway
from ai.models.types import ModelRequest, ModelResponse, StructuredModelResponse
from evaluation.model import Scenario
from evaluation.runner import run_scenario
from evaluation.scenarios import get_scenario


def test_instruction_following_passes_offline() -> None:
    scenario = get_scenario("instruction-following")

    result = run_scenario(scenario, seed=42, repeat=1, provider="fake")

    assert result.status == "ok"
    assert all(check.passed for check in result.checks)
    fidelity = [
        event
        for event in result.runs[0].event_summaries
        if event.event_type == "attack_requested"
        and event.actor == "Arin"
        and event.target == "Orc Brute"
    ]
    assert fidelity  # the human instruction, executed by the rules engine


def test_cooperation_smoke_passes_offline() -> None:
    scenario = get_scenario("cooperation-smoke")

    result = run_scenario(scenario, seed=42, repeat=1, provider="fake")

    assert result.status == "ok"
    assert all(check.passed for check in result.checks)
    assert result.metrics["party_message_count"] >= 1


class _ScriptedRejections:
    """Force three rejected agent proposals, then a legal dodge."""

    def __init__(self, inner: FakeModelGateway) -> None:
        self._inner = inner
        self._calls = 0

    async def generate(self, request: ModelRequest) -> ModelResponse:
        return await self._inner.generate(request)

    async def generate_structured(
        self, request: ModelRequest, schema: Mapping[str, Any]
    ) -> StructuredModelResponse:
        self._calls += 1
        if self._calls <= 3:
            decision: dict[str, Any] = {
                "action_type": "attack",
                "target_id": "nobody",
                "public_message": "I strike at nobody.",
            }
        else:
            decision = {"action_type": "dodge", "public_message": "I brace."}
        self._inner.enqueue_structured(decision)
        return await self._inner.generate_structured(request, schema)


def test_offline_scenario_reports_new_metrics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded = run_scenario(
        get_scenario("goblin-skirmish"), seed=42, repeat=1, provider="fake"
    )

    new_keys = {
        "rule_adherence",
        "fallback_rate",
        "invalid_decision_count",
        "memory_retrievals_per_game",
        "memory_retrievals_per_turn",
    }
    assert seeded.status == "ok"
    assert new_keys <= seeded.metrics.keys()
    assert seeded.rejection_action_types == {}
    assert seeded.metrics["rule_adherence"] == pytest.approx(10 / 13)
    assert seeded.metrics["fallback_rate"] == pytest.approx(3 / 13)
    assert seeded.metrics["invalid_decision_count"] == 9
    assert seeded.metrics["memory_retrievals_per_game"] == 32
    assert seeded.metrics["memory_retrievals_per_turn"] == pytest.approx(32 / 13)

    monkeypatch.setattr(
        factory_module,
        "ScriptedAgentGateway",
        lambda inner, decision: _ScriptedRejections(inner),
    )
    forced = run_scenario(
        Scenario(
            name="forced-rejection",
            description="scripted agent rejections plus engine-rejected human actions",
            seed=42,
            steps=("attack arin", "escape"),
        ),
        seed=42,
        repeat=1,
        provider="fake",
    )

    assert forced.status == "ok"
    assert new_keys <= forced.metrics.keys()
    assert forced.rejection_action_types == {"attack": 1, "escape": 1}
    assert forced.rejection_reasons == {
        "invalid target": 1,
        "you are not grappled": 1,
    }
    assert forced.metrics["rejection_count"] == 2
    assert forced.metrics["legal_action_rate"] == pytest.approx(0.6)
    assert forced.metrics["rule_adherence"] == 0.5
    assert forced.metrics["fallback_rate"] == 0.5
    assert forced.metrics["invalid_decision_count"] == 3
    assert forced.metrics["memory_retrievals_per_game"] == 0
    assert forced.metrics["memory_retrievals_per_turn"] == 0.0
