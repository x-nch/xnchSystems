"""Tests for the synchronous training cycle orchestrator (Task 6).

Uses httpx.MockTransport (part of the already-declared `httpx` dependency)
instead of pytest-httpx, so no new dependency is introduced. The mock handler
captures issued requests so we can assert the promotion proposal was POSTed to
`/policy/verdict`.
"""
from __future__ import annotations

import json

import httpx
import pytest
from pathlib import Path

from xnch_train.evalharness.runner import BaselineReport
from xnch_train.train.cycle import run_cycle
from xnch_train.train.goal import GoalClient


@pytest.fixture(autouse=True)
def _no_real_gpu_probe(monkeypatch):
    """Keep every cycle test GPU-independent by default.

    ``run_cycle`` gates on ``_check_gpu_headroom()``, which shells out to the
    real ``nvidia-smi``. Stub it so tests behave the same on a Mac, on a GPU
    host, or on node-b while llm-stack holds the 3090. A test that needs a
    specific free-VRAM value overrides this with its own ``monkeypatch.setattr``.

    Calls that pass an explicit ``runner`` (the ``_gpu_free_mib`` unit tests)
    still exercise the real parsing logic; only the real ``nvidia-smi`` probe
    (no runner injected) is neutralized.
    """
    from xnch_train.train import cycle

    real = cycle._gpu_free_mib
    monkeypatch.setattr(
        cycle,
        "_gpu_free_mib",
        lambda runner=None: None if runner is None else real(runner),
    )


def _make_transport() -> tuple[httpx.MockTransport, list[httpx.Request]]:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if request.url.path == "/goals":
            return httpx.Response(200, json={"goal_id": "g-1"})
        if request.url.path == "/goals/claim":
            return httpx.Response(200, json={})
        if request.url.path == "/policy/verdict":
            return httpx.Response(200, json={})
        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(handler), captured


def test_cycle_runs_and_proposes_promotion(tmp_path: Path) -> None:
    (tmp_path / "ds").mkdir()
    (tmp_path / "ds" / "records.jsonl").write_text('{"text":"hi"}\n')
    (tmp_path / "ds" / "scrub_manifest.json").write_text('{"version":"1"}')

    transport, captured = _make_transport()
    client = GoalClient(base_url="http://xnch.test", transport=transport)

    ckpt = run_cycle(
        client,
        base_model="b",
        dataset_dir=tmp_path / "ds",
        out_dir=tmp_path / "cycle",
    )

    assert isinstance(ckpt, str)
    assert ckpt.startswith("ckpt-")
    assert any(
        r.method == "POST" and r.url.path == "/policy/verdict" for r in captured
    )


import subprocess


def _dataset(tmp_path: Path) -> Path:
    ds = tmp_path / "ds"
    ds.mkdir()
    (ds / "records.jsonl").write_text('{"text":"hi"}\n')
    (ds / "scrub_manifest.json").write_text('{"version":"1"}')
    return ds


def test_gpu_free_mib_parses_nvidia_smi(monkeypatch) -> None:
    from xnch_train.train import cycle

    def runner(*args, **kwargs) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(args, 0, stdout="24576, 9051\n", stderr="")

    assert cycle._gpu_free_mib(runner) == 15525


def test_gpu_free_mib_none_without_gpu() -> None:
    from xnch_train.train import cycle

    def runner(*args, **kwargs) -> subprocess.CompletedProcess:
        raise FileNotFoundError("nvidia-smi")

    assert cycle._gpu_free_mib(runner) is None


def test_check_gpu_headroom_refuses_when_low(monkeypatch) -> None:
    from xnch_train.train import cycle

    monkeypatch.setattr(cycle, "_gpu_free_mib", lambda: 1024)
    assert cycle._check_gpu_headroom(2048) is False


def test_check_gpu_headroom_allows_without_gpu(monkeypatch) -> None:
    from xnch_train.train import cycle

    monkeypatch.setattr(cycle, "_gpu_free_mib", lambda: None)
    assert cycle._check_gpu_headroom() is True


def test_run_cycle_aborts_on_low_headroom(tmp_path, monkeypatch) -> None:
    from xnch_train.train import cycle
    from xnch_train.train.goal import GoalClient
    import httpx

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "g-1"})

    monkeypatch.setenv("XTRAIN_GPU_MIN_FREE_MIB", "2048")
    monkeypatch.setattr(cycle, "_gpu_free_mib", lambda: 512)
    result = cycle.run_cycle(
        GoalClient(base_url="http://test", transport=httpx.MockTransport(handler)),
        base_model="m", dataset_dir=_dataset(tmp_path), out_dir=tmp_path / "run",
    )
    assert result is None
    assert seen == []


def _make_report(**overrides) -> BaselineReport:
    base = dict(
        checkpoint_id="inc", suite_version="v1", generated_at="2026-12-23T00:00:00Z",
        action_fidelity=0.9, rejection_avoidance=0.9, persona_consistency=0.9,
        tool_call_validity=0.9, latency_p50_ms=100.0, latency_p95_ms=110.0,
    )
    base.update(overrides)
    return BaselineReport(**base)


def _reports(tmp_path: Path, **candidate_overrides) -> tuple[Path, Path]:
    baseline = tmp_path / "baseline.json"
    candidate = tmp_path / "candidate.json"
    baseline.write_text(_make_report().model_dump_json())
    candidate.write_text(_make_report(**candidate_overrides).model_dump_json())
    return baseline, candidate


def _goal_client(seen: list[httpx.Request]) -> GoalClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    return GoalClient(base_url="http://test", transport=httpx.MockTransport(handler))


def _proposals(seen: list[httpx.Request]) -> int:
    return sum(1 for r in seen if "/policy/verdict" in str(r.url))


def test_cycle_gate_eligible_emits_proposal(tmp_path: Path) -> None:
    from xnch_train.train.cycle import run_cycle

    seen: list[httpx.Request] = []
    baseline, candidate = _reports(tmp_path, action_fidelity=0.95)
    ckpt = run_cycle(
        _goal_client(seen), base_model="m", dataset_dir=_dataset(tmp_path), out_dir=tmp_path / "run",
        autonomous=True, baseline_report=baseline, candidate_report=candidate,
    )
    assert ckpt is not None
    assert _proposals(seen) == 1
    report = json.loads((tmp_path / "run" / "report.json").read_text())
    assert report["eligible"] is True


def test_cycle_gate_ineligible_suppresses_proposal(tmp_path: Path) -> None:
    from xnch_train.train.cycle import run_cycle

    seen: list[httpx.Request] = []
    baseline, candidate = _reports(tmp_path, action_fidelity=0.5)
    ckpt = run_cycle(
        _goal_client(seen), base_model="m", dataset_dir=_dataset(tmp_path), out_dir=tmp_path / "run",
        autonomous=True, baseline_report=baseline, candidate_report=candidate,
    )
    assert ckpt is not None
    assert _proposals(seen) == 0
    report = json.loads((tmp_path / "run" / "report.json").read_text())
    assert report["eligible"] is False
    assert report["reasons"]


def test_cycle_without_reports_skips_gate(tmp_path: Path) -> None:
    from xnch_train.train.cycle import run_cycle

    seen: list[httpx.Request] = []
    ckpt = run_cycle(
        _goal_client(seen), base_model="m", dataset_dir=_dataset(tmp_path), out_dir=tmp_path / "run",
        autonomous=True,
    )
    assert ckpt is not None
    assert not (tmp_path / "run" / "report.json").exists()
    assert _proposals(seen) == 1
