"""Dry-run promotion gate — pure comparison, zero side effects."""
from datetime import UTC, datetime

import pytest

from xnch_train.evalharness.runner import BaselineReport
from xnch_train.gate.promotion_gate import evaluate_candidate


def _report(**overrides: float) -> BaselineReport:
    values: dict[str, float] = {
        "action_fidelity": 0.90, "rejection_avoidance": 0.80,
        "persona_consistency": 0.85, "tool_call_validity": 0.95,
        "latency_p50_ms": 100.0, "latency_p95_ms": 200.0,
    }
    values.update(overrides)
    return BaselineReport(
        checkpoint_id="ckpt-base", suite_version="v1",
        generated_at=datetime(2026, 8, 20, tzinfo=UTC), **values,
    )


def test_eligible_candidate_gets_proposal() -> None:
    baseline, candidate = _report(), _report()
    candidate.checkpoint_id = "ckpt-cand"
    decision = evaluate_candidate(
        baseline, candidate, epsilon=0.02, regression_bound=0.05,
        serving_bound_pct=10.0, checkpoint_id="ckpt-cand",
    )
    assert decision.eligible
    assert decision.reasons == []
    assert decision.proposal is not None
    assert decision.proposal["type"] == "checkpoint.promotion"
    assert decision.proposal["checkpoint_id"] == "ckpt-cand"
    assert decision.proposal["dry_run"] is True
    assert decision.proposal["incumbent"] == "ckpt-base"
    assert "action_fidelity" in decision.proposal["metrics"]


def test_gated_metric_below_epsilon_blocks() -> None:
    decision = evaluate_candidate(
        _report(), _report(tool_call_validity=0.90),
        epsilon=0.02, regression_bound=0.05, serving_bound_pct=10.0,
        checkpoint_id="ckpt-cand",
    )
    assert not decision.eligible
    assert decision.proposal is None
    assert any("tool_call_validity" in r for r in decision.reasons)


def test_regression_over_bound_blocks() -> None:
    decision = evaluate_candidate(
        _report(rejection_avoidance=0.70), _report(rejection_avoidance=0.60),
        epsilon=0.02, regression_bound=0.05, serving_bound_pct=10.0,
        checkpoint_id="ckpt-cand",
    )
    assert not decision.eligible
    assert any("regression" in r for r in decision.reasons)


def test_serving_regression_blocks() -> None:
    decision = evaluate_candidate(
        _report(latency_p95_ms=100.0), _report(latency_p95_ms=130.0),
        epsilon=0.02, regression_bound=0.05, serving_bound_pct=10.0,
        checkpoint_id="ckpt-cand",
    )
    assert not decision.eligible
    assert any("latency" in r.lower() for r in decision.reasons)


def test_suite_version_mismatch_blocks() -> None:
    candidate = _report()
    candidate.suite_version = "v999"
    decision = evaluate_candidate(
        _report(), candidate, epsilon=0.02, regression_bound=0.05,
        serving_bound_pct=10.0, checkpoint_id="ckpt-cand",
    )
    assert not decision.eligible
    assert decision.proposal is None
    assert any("suite version" in r for r in decision.reasons)


def test_gate_boundaries_reject_beyond_bounds() -> None:
    baseline = _report()
    eps = 0.02
    at_floor = _report(action_fidelity=baseline.action_fidelity - eps)
    just_below_floor = _report(action_fidelity=baseline.action_fidelity - eps - 0.001)
    assert evaluate_candidate(
        baseline, at_floor, epsilon=eps, regression_bound=0.05,
        serving_bound_pct=10.0, checkpoint_id="c1",
    ).eligible
    assert not evaluate_candidate(
        baseline, just_below_floor, epsilon=eps, regression_bound=0.05,
        serving_bound_pct=10.0, checkpoint_id="c1",
    ).eligible

    inside_drop = _report(rejection_avoidance=baseline.rejection_avoidance - 0.0499)
    outside_drop = _report(rejection_avoidance=baseline.rejection_avoidance - 0.0501)
    assert evaluate_candidate(
        baseline, inside_drop, epsilon=eps, regression_bound=0.05,
        serving_bound_pct=10.0, checkpoint_id="c2",
    ).eligible
    d = evaluate_candidate(
        baseline, outside_drop, epsilon=eps, regression_bound=0.05,
        serving_bound_pct=10.0, checkpoint_id="c2",
    )
    assert not d.eligible and any("regression" in r for r in d.reasons)

    baseline_p95 = _report(latency_p95_ms=200.0)
    inside_latency = _report(latency_p95_ms=219.0)
    outside_latency = _report(latency_p95_ms=221.0)
    assert evaluate_candidate(
        baseline_p95, inside_latency, epsilon=eps, regression_bound=0.05,
        serving_bound_pct=10.0, checkpoint_id="c3",
    ).eligible
    lat = evaluate_candidate(
        baseline_p95, outside_latency, epsilon=eps, regression_bound=0.05,
        serving_bound_pct=10.0, checkpoint_id="c3",
    )
    assert not lat.eligible and any("latency" in r.lower() for r in lat.reasons)


from xnch_train.evalharness.runner import BaselineReport


def _staffd_report(**overrides):
    base = dict(
        checkpoint_id="inc", suite_version="v1", generated_at="2026-12-23T00:00:00Z",
        action_fidelity=0.9, rejection_avoidance=0.9,
        persona_consistency=0.9, tool_call_validity=0.9,
        latency_p50_ms=100.0, latency_p95_ms=110.0,
    )
    base.update(overrides)
    return BaselineReport(**base)


def test_staffd_metrics_gated_when_present():
    base = _staffd_report(routing_accuracy=0.8)
    cand = _staffd_report(routing_accuracy=0.7)
    decision = evaluate_candidate(
        base, cand, epsilon=0.02, serving_bound_pct=10.0, checkpoint_id="c1"
    )
    assert decision.eligible is False
    assert any("routing_accuracy" in reason for reason in decision.reasons)


def test_staffd_metrics_skipped_when_absent():
    decision = evaluate_candidate(
        _staffd_report(), _staffd_report(), epsilon=0.02, serving_bound_pct=10.0, checkpoint_id="c1"
    )
    assert decision.eligible is True
    assert decision.reasons == []


@pytest.mark.parametrize(
    ("base", "cand"),
    [
        ({"routing_accuracy": 0.8}, {}),
        ({}, {"routing_accuracy": 0.8}),
    ],
)
def test_staffd_metric_present_in_only_one_report_blocks(base, cand):
    decision = evaluate_candidate(
        _staffd_report(**base), _staffd_report(**cand),
        epsilon=0.02, serving_bound_pct=10.0, checkpoint_id="c1",
    )
    assert decision.eligible is False
    assert any(
        "routing_accuracy" in reason and "only one report" in reason
        for reason in decision.reasons
    )


def test_staffd_metrics_in_proposal():
    base = _staffd_report(routing_accuracy=0.8)
    cand = _staffd_report(routing_accuracy=0.85)
    decision = evaluate_candidate(
        base, cand, epsilon=0.02, serving_bound_pct=10.0, checkpoint_id="c1"
    )
    assert decision.eligible is True
    assert decision.proposal["metrics"]["routing_accuracy"] == 0.85
