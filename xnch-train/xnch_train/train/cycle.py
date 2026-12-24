"""Training cycle orchestrator for Ornith customization (Phase 1, Task 6).

Orders the Train → Merge → Register → Propose steps into a single
`xtrain-cycle@<run>` execution. Crash-safe: registration is the last
successful step, so a failure before it leaves no orphan checkpoint; the
rollback path only enforces registry quota hygiene.

All training/merge run with `fake=True` here (no torch, no GPU, no model
load). The real GPU-gated path is exercised in Step 6 (Node B window).
"""
from __future__ import annotations

import argparse
import datetime
import logging
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

try:
    import fcntl

    _HAVE_FCNTL = True
except ImportError:  # pragma: no cover - non-Linux dev envs
    fcntl = None  # type: ignore[assignment]
    _HAVE_FCNTL = False

from .goal import GoalClient, claim_goal, emit_promotion_proposal
from .merge import merge_and_requant
from .qlora import run_sft
from .registry import CheckpointRegistry
from ..evalharness.runner import BaselineReport
from ..gate.promotion_gate import GateDecision, evaluate_candidate

logger = logging.getLogger(__name__)

_XTRAIN_BASE_URL_ENV = "XTRAIN_XNCH_BASE_URL"
_DEFAULT_BASE_URL = "http://localhost:8080"
_LOCK_NAME = ".cycle.lock"
_GPU_MIN_FREE_ENV = "XTRAIN_GPU_MIN_FREE_MIB"
_DEFAULT_GPU_MIN_FREE_MIB = 2048
_GATE_EPSILON_ENV = "XTRAIN_GATE_EPSILON"
_SERVING_BOUND_ENV = "XTRAIN_SERVING_REGRESSION_BOUND_PCT"
_DEFAULT_GATE_EPSILON = 0.02
_DEFAULT_SERVING_BOUND_PCT = 10.0


def _load_report(path: Path) -> BaselineReport:
    return BaselineReport.model_validate_json(path.read_text(encoding="utf-8"))


def run_cycle(
    client: GoalClient,
    *,
    base_model: str,
    dataset_dir: Path,
    out_dir: Path,
    goal_id: str | None = None,
    autonomous: bool = False,
    baseline_report: Path | None = None,
    candidate_report: Path | None = None,
) -> str | None:
    """Run one training cycle (Train → Merge → Register → Propose).

    Returns the new checkpoint id, or None when no Goal could be claimed (the
    cycle must fail safe and never take the GPU). All heavy steps use
    ``fake=True`` so this is hardware-free.
    """
    lock = _acquire_lock(out_dir)
    try:
        if not _check_gpu_headroom():
            return None
        ckpt_id: str | None = None
        merged: Path | None = None
        try:
            if not autonomous:
                gid = claim_goal(
                    client,
                    objective="Phase 1 training cycle",
                    max_steps=10,
                    lease_owner="xtrain",
                )
                if not gid:
                    logger.warning("no Goal claimed; aborting cycle (fail-safe)")
                    return None

            sft = run_sft(
                base_model=base_model,
                dataset_dir=dataset_dir,
                out_dir=out_dir / "adapter",
                fake=True,
            )
            merged = merge_and_requant(
                adapter_dir=sft.adapter_dir,
                base_model=base_model,
                out_dir=out_dir / "merged",
                fake=True,
            )
            ckpt_id = f"ckpt-{datetime.date.today().isoformat()}-{goal_id or 'manual'}"

            reg = CheckpointRegistry(out_dir / "registry.sqlite")
            reg.register(ckpt_id, merged, datetime.date.today().isoformat())

            gate: GateDecision | None = None
            if baseline_report is not None and candidate_report is not None:
                gate = evaluate_candidate(
                    _load_report(baseline_report),
                    _load_report(candidate_report),
                    epsilon=float(os.environ.get(_GATE_EPSILON_ENV, _DEFAULT_GATE_EPSILON)),
                    serving_bound_pct=float(
                        os.environ.get(_SERVING_BOUND_ENV, _DEFAULT_SERVING_BOUND_PCT)
                    ),
                    checkpoint_id=ckpt_id,
                )
                (out_dir / "report.json").write_text(
                    gate.model_dump_json(indent=2) + "\n", encoding="utf-8"
                )
            if gate is not None and not gate.eligible:
                logger.warning("gate rejected promotion: %s", gate.reasons)
                return ckpt_id

            emit_promotion_proposal(
                client,
                {
                    "type": "checkpoint.promotion",
                    "checkpoint_id": ckpt_id,
                    "goal_id": goal_id,
                    "source": "xnch-train.cycle",
                    "gate": gate.model_dump(mode="json") if gate is not None else None,
                },
            )
            return ckpt_id
        except Exception:
            logger.exception("cycle failed; leaving no orphan checkpoint")
            # Registration is the last successful step, so a failure here means
            # nothing was registered. Enforce quota hygiene and return None so the
            # systemd unit stays idle (Restart=no). Cleanup is best-effort.
            if ckpt_id is not None:
                try:
                    reg = CheckpointRegistry(out_dir / "registry.sqlite")
                    reg.retain()
                except Exception:
                    pass
            return None
    finally:
        _release_lock(lock)


def _acquire_lock(out_dir: Path) -> tuple[Path, object]:
    """Acquire an exclusive in-process lock for ``out_dir``.

    Uses ``fcntl.flock`` on Linux (Node B). On platforms without fcntl a
    sentinel file is ``touch``-created instead so dev/test still runs.
    Returns ``(lock_path, fd_or_None)`` for the release step.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    lock_path = out_dir / _LOCK_NAME
    if _HAVE_FCNTL:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise
        return lock_path, fd
    lock_path.touch()
    return lock_path, None


def _release_lock(lock: tuple[Path, object]) -> None:
    """Release the lock acquired by ``_acquire_lock`` (best-effort)."""
    lock_path, fd = lock
    try:
        if _HAVE_FCNTL and fd is not None:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        if lock_path.exists():
            lock_path.unlink()
    except OSError:
        pass


def _gpu_free_mib(
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> int | None:
    """Free VRAM in MiB, or None when no GPU/nvidia-smi is available."""
    try:
        proc = runner(
            ["nvidia-smi", "--query-gpu=memory.total,memory.used",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=True,
        )
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None
    first = (proc.stdout or "").strip().splitlines()
    if not first:
        return None
    total, used = (int(part) for part in first[0].split(",")[:2])
    return total - used


def _check_gpu_headroom(min_free_mib: int | None = None) -> bool:
    """True when no GPU is detectable (dev) or free VRAM meets the floor."""
    want = (
        min_free_mib
        if min_free_mib is not None
        else int(os.environ.get(_GPU_MIN_FREE_ENV, _DEFAULT_GPU_MIN_FREE_MIB))
    )
    free = _gpu_free_mib()
    if free is None:
        return True
    if free < want:
        logger.warning(
            "GPU headroom %d MiB below required %d MiB; refusing cycle", free, want
        )
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint: `python -m xnch_train.train.cycle %i`.

    The positional ``run_id`` comes from systemd ``%i``; it identifies this
    cycle run but does not change the orchestration order.
    """
    parser = argparse.ArgumentParser(description="Run one xnch-train cycle.")
    parser.add_argument("run_id", help="Cycle run id (systemd %%i).")
    parser.add_argument("--base", required=True, help="Base model name or path.")
    parser.add_argument("--dataset", type=Path, required=True, help="Scrubbed dataset dir.")
    parser.add_argument("--out", type=Path, required=True, help="Cycle output dir.")
    parser.add_argument("--goal-id", default=None, help="Explicit Goal id (optional).")
    parser.add_argument(
        "--autonomous", action="store_true", help="Skip Goal claim (manual mode)."
    )
    parser.add_argument("--baseline-report", type=Path, default=None, help="Incumbent BaselineReport JSON.")
    parser.add_argument("--candidate-report", type=Path, default=None, help="Candidate BaselineReport JSON.")
    args = parser.parse_args(argv)

    client = GoalClient(
        base_url=os.environ.get(_XTRAIN_BASE_URL_ENV, _DEFAULT_BASE_URL)
    )
    result = run_cycle(
        client,
        base_model=args.base,
        dataset_dir=args.dataset,
        out_dir=args.out,
        goal_id=args.goal_id,
        autonomous=args.autonomous,
        baseline_report=args.baseline_report,
        candidate_report=args.candidate_report,
    )
    if result is None:
        print("no goal")
    else:
        print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
