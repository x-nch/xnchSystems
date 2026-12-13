import time
from pathlib import Path

import pytest

from xnch_llm.config import AppConfig, Constraints, ModelSpec, Settings, StackModel, StackSpec
from xnch_llm.daemon.constraints import ConstraintChecker
from xnch_llm.daemon.orchestrator import Orchestrator, plan_switch
from xnch_llm.daemon.process_manager import ProcessManager
from xnch_llm.daemon.state import StateStore
from xnch_llm.daemon.vram import FakeVramProvider
from xnch_llm.errors import ConstraintViolation, VramInsufficient

FAKE = str(Path(__file__).parent / "fakes" / "llama-server")


def _config(tmp_path, reserve_gb: float = 3) -> AppConfig:
    models = {
        "ornith": ModelSpec(
            kind="llama",
            path="/tmp/f.gguf",
            port=18080,
            weight_mb=5900,
            kv_mb_per_token=0.036,
            max_ctx=131072,
        ),
        "qwen3": ModelSpec(
            kind="llama",
            path="/tmp/f.gguf",
            port=18081,
            weight_mb=5000,
            kv_mb_per_token=0.014,
            max_ctx=32768,
        ),
        "wan21-14b": ModelSpec(kind="diffusers", hf_id="x", weight_mb=10750),
        "flux-schnell": ModelSpec(kind="diffusers", hf_id="x", weight_mb=8000),
    }
    stacks = {
        1: StackSpec(id=1, name="s1", models=[StackModel(name="ornith", ctx=8192, resident=True)]),
        2: StackSpec(id=2, name="s2", models=[StackModel(name="qwen3", ctx=8192, resident=True)]),
        3: StackSpec(
            id=3,
            name="s3",
            models=[
                StackModel(name="ornith", ctx=8192, resident=True),
                StackModel(name="qwen3", ctx=8192),
            ],
        ),
    }
    return AppConfig(
        models=models,
        constraints=Constraints(mutex=[["qwen3", "wan21-14b"]]),
        stacks=stacks,
        settings=Settings(
            data_dir=tmp_path / "data",
            vram_reserve_gb=reserve_gb,
            health_timeout_s=15,
            stop_timeout_s=5,
        ),
    )


def _orchestrator(config: AppConfig, tmp_path, free_mb: int = 24576, media=None) -> Orchestrator:
    state = StateStore(tmp_path / "state.db")
    state.init_schema()
    return Orchestrator(
        config=config,
        processes=ProcessManager(FAKE, tmp_path / "logs", health_timeout_s=15, stop_timeout_s=5),
        vram=FakeVramProvider(total_mb=free_mb),
        state=state,
        constraints=ConstraintChecker(config.constraints),
        media=media,
    )


@pytest.fixture
async def make_orch(tmp_path):
    created: list[Orchestrator] = []

    def factory(config: AppConfig | None = None, free_mb: int = 24576, media=None) -> Orchestrator:
        orch = _orchestrator(config or _config(tmp_path), tmp_path, free_mb, media=media)
        created.append(orch)
        return orch

    yield factory
    for orch in created:
        await orch.deactivate()


def test_plan_switch_diff():
    stack = StackSpec(
        id=1,
        name="s",
        models=[StackModel(name="ornith", ctx=16384), StackModel(name="qwen3", ctx=8192)],
    )
    plan = plan_switch(stack, running={"ornith", "security"})
    assert plan.keep == ["ornith"]
    assert plan.stop == ["security"]
    assert plan.start == [("qwen3", 8192, 1)]


async def test_activate_and_status(make_orch):
    orch = make_orch()
    report = await orch.activate(1)
    assert report.active_stack == 1
    assert [m.name for m in report.models if m.state == "running"] == ["ornith"]
    again = await orch.activate(1)
    assert again.active_stack == 1


async def test_switch_stops_then_starts(make_orch):
    orch = make_orch()
    await orch.activate(1)
    report = await orch.activate(2)
    running = {m.name for m in report.models if m.state == "running"}
    assert running == {"qwen3"}


async def test_vram_guard_refuses(make_orch):
    orch = make_orch(free_mb=2000)
    with pytest.raises(VramInsufficient):
        await orch.activate(1)
    report = await orch.activate(1, force=True)
    assert report.active_stack == 1


async def test_mutex_blocks_diffusers_while_qwen3_running(make_orch):
    orch = make_orch()
    await orch.activate(2)
    with pytest.raises(ConstraintViolation):
        await orch.load_model("wan21-14b")


async def test_deactivate_stops_everything(make_orch):
    orch = make_orch()
    await orch.activate(1)
    await orch.deactivate()
    report = await orch.status()
    assert report.active_stack is None
    assert all(m.state != "running" for m in report.models)


def _config_with_idle_stack(tmp_path) -> AppConfig:
    config = _config(tmp_path)
    config.stacks[4] = StackSpec(
        id=4,
        name="idle",
        models=[StackModel(name="ornith", ctx=8192, idle_timeout_s=10)],
    )
    return config


async def test_ensure_fallback_loads_ornith_when_idle(make_orch):
    orch = make_orch()
    loaded = await orch.ensure_fallback(require_no_stack=True)
    assert loaded == "ornith"
    assert "ornith" in orch.processes.running()


async def test_ensure_fallback_skips_when_model_running(make_orch):
    orch = make_orch()
    await orch.load_model("qwen3")
    loaded = await orch.ensure_fallback(require_no_stack=True)
    assert loaded is None
    assert set(orch.processes.running()) == {"qwen3"}


async def test_ensure_fallback_skips_active_stack_on_startup(make_orch):
    orch = make_orch()
    orch.state.set_active_stack(1)
    loaded = await orch.ensure_fallback(require_no_stack=True)
    assert loaded is None
    assert not orch.processes.running()


async def test_ensure_fallback_after_reap_loads_ornith(make_orch, tmp_path):
    orch = make_orch(_config_with_idle_stack(tmp_path))
    await orch.activate(4)
    assert "ornith" in orch.processes.running()
    reaped = await orch.reap_idle(now=time.time() + 60)
    assert reaped == ["ornith"]
    assert not orch.processes.running()
    loaded = await orch.ensure_fallback()
    assert loaded == "ornith"
    assert "ornith" in orch.processes.running()


async def test_ensure_fallback_failure_records_event(make_orch, tmp_path):
    config = _config(tmp_path)
    config.settings.fallback_model = "missing"
    orch = make_orch(config)
    loaded = await orch.ensure_fallback()
    assert loaded is None
    assert not orch.processes.running()
    assert "fallback_load_failed" in [e.kind for e in orch.state.events()]
