"""Suite versioning and the mandatory temporal train/eval split."""
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from xnch_train.evalharness.metrics import ActionCase, PersonaProbe, RejectionCase
from xnch_train.evalharness.suites import SUITE_VERSION, EvalSuite, load_suite, temporal_split_ok

TS_CUTOFF = datetime(2026, 8, 15, tzinfo=UTC)


def _suite(cutoff: datetime = TS_CUTOFF, case_ts: datetime | None = None) -> EvalSuite:
    ts = case_ts or cutoff
    return EvalSuite(
        cutoff_ts=cutoff,
        fidelity=[ActionCase(prompt="p", source_ts=ts, action_type="A", arguments={})],
        rejection=[RejectionCase(prompt="q", source_ts=ts,
                                 blocked_action_type="B", blocked_arguments={})],
        persona=[PersonaProbe(prompt="r", required_markers=["m"], forbidden_markers=[])],
        toolset_prompts=["t"],
        bench_prompts=["b"],
    )


def _record_ts(ts: datetime) -> datetime:
    return ts


def test_suite_version_stamped() -> None:
    assert _suite().suite_version == SUITE_VERSION == "v1"


def test_load_suite_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "suite_v1.json"
    path.write_text(json.dumps(_suite().model_dump(mode="json")), encoding="utf-8")
    loaded = load_suite(path)
    assert loaded.fidelity[0].action_type == "A"
    with pytest.raises(ValueError, match="version"):
        bad = tmp_path / "bad.json"
        payload = _suite().model_dump(mode="json")
        payload["suite_version"] = "v999"
        bad.write_text(json.dumps(payload), encoding="utf-8")
        load_suite(bad)


def test_temporal_split_enforced() -> None:
    suite = _suite(case_ts=datetime(2026, 8, 20, tzinfo=UTC))
    assert temporal_split_ok([datetime(2026, 8, 1, tzinfo=UTC)], suite)
    assert not temporal_split_ok([datetime(2026, 8, 16, tzinfo=UTC)], suite)
    contaminated = _suite(case_ts=datetime(2026, 8, 1, tzinfo=UTC))
    assert not temporal_split_ok([datetime(2026, 8, 1, tzinfo=UTC)], contaminated)


def test_persona_battery_has_fifty_probes() -> None:
    from xnch_train.evalharness.suites import default_persona_battery

    battery = default_persona_battery()
    assert len(battery) == 50
    assert all(p.required_markers or p.forbidden_markers for p in battery)


from xnch_train.evalharness.suites import StaffdCase, build_staffd_cases
from xnch_train.extract.staffd_extract import StaffdTurn


def _turn(**overrides):
    base = dict(
        seq=1, job_id="j1", turn=1, role="supervisor",
        messages=[{"role": "user", "content": "plan my day"}],
        completion="researcher: check the news",
        created_at="2026-12-23T04:00:00Z", job={"status": "done", "agent": "researcher"},
    )
    base.update(overrides)
    return StaffdTurn.model_validate(base)


def test_build_staffd_cases_groups_and_limits():
    turns = [
        _turn(seq=1),
        _turn(seq=2, turn=2, job={"status": "done", "agent": "drafter"}),
        _turn(seq=3, turn=3, role="drafter"),
    ]
    cases = build_staffd_cases(turns, per_role=1)
    assert [c.role for c in cases] == ["supervisor", "drafter"]
    assert cases[0].expected_agent == "researcher"
    assert cases[0].prompt == "user: plan my day"


def test_build_staffd_cases_reviewer_verdict():
    turns = [_turn(role="reviewer", job={"status": "done"}), _turn(seq=2, role="reviewer", job={"status": "awaiting_approval"})]
    cases = build_staffd_cases(turns)
    assert [c.expected_verdict for c in cases] == ["APPROVE", "CHANGES NEEDED"]


def test_build_staffd_cases_researcher_markers():
    turns = [_turn(role="researcher", completion="see https://a.example/x and https://b.example/y and https://a.example/x")]
    cases = build_staffd_cases(turns)
    assert cases[0].required_markers == ["https://a.example/x", "https://b.example/y"]


def test_eval_suite_includes_staffd_case_ts():
    case = StaffdCase(role="drafter", prompt="p", source_ts="2026-12-23T05:00:00Z")
    suite = EvalSuite(cutoff_ts="2026-12-01T00:00:00Z", staffd=[case])
    assert suite.case_source_tss == [case.source_ts]
