import asyncio
import subprocess
import time
from dataclasses import dataclass, field

from ..config import AppConfig, ModelKind, ModelSpec, StackSpec
from ..errors import (
    ConstraintViolation,
    ModelNotFound,
    ModelNotLoaded,
    VramInsufficient,
)
from .constraints import ConstraintChecker
from .media_worker import MediaWorker, StubMediaWorker
from .process_manager import ProcessManager
from .state import ModelState, ModelStatus, StateStore
from .vram import VramProvider, VramSnapshot, estimate_mb


@dataclass
class SwitchPlan:
    start: list[tuple[str, int, int]] = field(default_factory=list)
    stop: list[str] = field(default_factory=list)
    keep: list[str] = field(default_factory=list)


def plan_switch(stack: StackSpec, running: set[str]) -> SwitchPlan:
    target: list[tuple[str, int, int]] = []
    for ref in stack.models:
        ctx = ref.ctx or 0
        target.append((ref.name, ctx, stack.parallel))
    target_names = {name for name, _, _ in target}
    return SwitchPlan(
        start=[t for t in target if t[0] not in running],
        stop=sorted(running - target_names),
        keep=[name for name, _, _ in target if name in running],
    )


@dataclass(frozen=True)
class ModelStatusView:
    name: str
    state: str
    pid: int | None
    port: int | None
    ctx: int | None
    est_vram_mb: int


@dataclass(frozen=True)
class StatusReport:
    active_stack: int | None
    reserve_gb: float
    vram: VramSnapshot | None
    models: list[ModelStatusView]


class Orchestrator:
    def __init__(
        self,
        config: AppConfig,
        processes: ProcessManager,
        vram: VramProvider,
        state: StateStore,
        constraints: ConstraintChecker | None = None,
        media: MediaWorker | None = None,
    ) -> None:
        self._config = config
        self._processes = processes
        self._vram = vram
        self._state = state
        self._constraints = constraints or ConstraintChecker(config.constraints)
        self._media: MediaWorker = media or StubMediaWorker()
        self._lock = asyncio.Lock()

    @property
    def processes(self) -> ProcessManager:
        return self._processes

    @property
    def state(self) -> StateStore:
        return self._state

    @property
    def media(self) -> MediaWorker:
        return self._media

    # ---------------------------------------------------------------- helpers

    def _spec(self, name: str) -> ModelSpec:
        spec = self._config.models.get(name)
        if spec is None:
            raise ModelNotFound(f"unknown model '{name}'")
        return spec

    def _reserve_mb(self) -> int:
        return int(self._config.settings.vram_reserve_gb * 1024)

    def _guard_vram(self, needs_mb: int, force: bool) -> None:
        if force:
            return
        try:
            snap = self._vram.snapshot()
        except (OSError, subprocess.SubprocessError, ValueError):
            return  # no GPU (dev machine) → estimates only
        required = needs_mb + self._reserve_mb()
        if snap.free_mb < required:
            raise VramInsufficient(
                f"need {required} MB (incl. {self._reserve_mb()} MB reserve), free {snap.free_mb} MB"
            )

    async def _start(self, name: str, ctx: int, parallel: int, force: bool) -> None:
        spec = self._spec(name)
        if spec.kind != ModelKind.LLAMA:
            raise ConstraintViolation(
                f"model '{name}' is {spec.kind}; only llama models start via llama-server"
            )
        ctx = ctx or spec.default_ctx
        self._guard_vram(estimate_mb(spec, ctx), force)
        self._state.set_model_status(ModelStatus(name=name, state=ModelState.STARTING))
        try:
            proc = await self._processes.start(name, spec, ctx, parallel)
        except Exception:  # any failure marks the model FAILED, then re-raises
            self._state.set_model_status(ModelStatus(name=name, state=ModelState.FAILED))
            raise
        self._state.set_model_status(
            ModelStatus(
                name=name,
                state=ModelState.RUNNING,
                pid=proc.pid,
                port=proc.port,
                ctx=ctx,
                started_at=proc.started_at,
                last_used=time.time(),
            )
        )
        self._state.add_event("model_started", model=name, detail={"port": proc.port, "ctx": ctx})

    async def _stop(self, name: str) -> None:
        self._state.set_model_status(ModelStatus(name=name, state=ModelState.STOPPING))
        if name in self._media.loaded():
            await self._media.unload(name)
        else:
            await self._processes.stop(name)
        self._state.set_model_status(ModelStatus(name=name, state=ModelState.STOPPED))
        self._state.add_event("model_stopped", model=name)

    def _running_names(self) -> set[str]:
        return set(self._processes.running()) | self._media.loaded()

    # ------------------------------------------------------------ operations

    async def activate(self, stack_id: int, force: bool = False) -> StatusReport:
        stack = self._config.stacks.get(stack_id)
        if stack is None:
            raise ModelNotFound(f"unknown stack {stack_id}")
        async with self._lock:
            plan = plan_switch(stack, self._running_names())
            self._state.add_event(
                "stack_switch",
                detail={
                    "stack": stack_id,
                    "start": [s[0] for s in plan.start],
                    "stop": plan.stop,
                    "keep": plan.keep,
                },
            )
            planned_start = {name for name, _, _ in plan.start}
            for a, b in self._constraints.mutex_conflicts(set(plan.keep), planned_start):
                if a in planned_start and b in planned_start:
                    raise ConstraintViolation(f"mutex violated within stack: {a} + {b}")
                victim = a if a not in planned_start else b
                if victim in plan.keep:
                    plan.keep.remove(victim)
                    plan.stop.append(victim)
            gen_starting = sum(
                1
                for name, _, _ in plan.start
                if self._config.models[name].kind == ModelKind.DIFFUSERS
            )
            gen_running = sum(
                1 for name in plan.keep if self._config.models[name].kind == ModelKind.DIFFUSERS
            )
            if self._constraints.gen_conflicts(gen_running, gen_starting):
                raise ConstraintViolation("max concurrent generative models exceeded")

            started: list[tuple[str, int, int]] = []
            plan.start = [
                entry
                for entry in plan.start
                if self._config.models[entry[0]].kind == ModelKind.LLAMA
            ]
            try:
                for name in plan.stop:
                    await self._stop(name)
                for name, ctx, parallel in plan.start:
                    await self._start(name, ctx, parallel, force)
                    started.append((name, ctx, parallel))
            except Exception as exc:
                for name, _, _ in started:
                    await self._stop(name)
                self._state.add_event(
                    "switch_failed", detail={"stack": stack_id, "error": str(exc)}
                )
                raise
            self._state.set_active_stack(stack_id)
            self._state.add_event("stack_activated", detail={"stack": stack_id})
        return await self.status()

    async def deactivate(self) -> None:
        async with self._lock:
            for name in sorted(self._running_names()):
                await self._stop(name)
            self._state.set_active_stack(None)
            self._state.add_event("stack_deactivated")

    async def load_model(self, name: str, force: bool = False) -> None:
        spec = self._spec(name)
        async with self._lock:
            running = self._running_names()
            if name in running:
                return
            conflicts = self._constraints.mutex_conflicts(running, {name})
            if conflicts:
                raise ConstraintViolation(f"cannot load '{name}': conflicts with {conflicts}")
            gen_running = sum(
                1 for other in running if self._config.models[other].kind == ModelKind.DIFFUSERS
            )
            if spec.kind == ModelKind.DIFFUSERS:
                if self._constraints.gen_conflicts(gen_running, 1):
                    raise ConstraintViolation("max concurrent generative models exceeded")
                self._guard_vram(spec.weight_mb, force)
                await self._media.load(name, spec)
                self._state.set_model_status(
                    ModelStatus(name=name, state=ModelState.RUNNING, last_used=time.time())
                )
                self._state.add_event("model_started", model=name, detail={"worker": "media"})
                return
            await self._start(name, spec.default_ctx, 1, force)

    async def unload_model(self, name: str) -> None:
        async with self._lock:
            if name not in self._running_names():
                raise ModelNotLoaded(f"model '{name}' is not loaded")
            await self._stop(name)

    async def status(self) -> StatusReport:
        vram = None
        try:
            vram = self._vram.snapshot()
        except (OSError, subprocess.SubprocessError, ValueError):
            pass  # no GPU or nvidia-smi unavailable (dev machine) → VRAM shown as unknown
        statuses = self._state.get_model_status()
        processes = self._processes.running()
        views: list[ModelStatusView] = []
        for name, spec in self._config.models.items():
            st = statuses.get(name)
            live = processes.get(name)
            state = "running" if live else (st.state if st else ModelState.STOPPED)
            ctx = st.ctx if st else None
            views.append(
                ModelStatusView(
                    name=name,
                    state=str(state),
                    pid=live.pid if live else (st.pid if st else None),
                    port=spec.port,
                    ctx=ctx,
                    est_vram_mb=estimate_mb(spec, ctx) if ctx else spec.weight_mb,
                )
            )
        return StatusReport(
            active_stack=self._state.get_active_stack(),
            reserve_gb=self._config.settings.vram_reserve_gb,
            vram=vram,
            models=views,
        )

    async def ensure_fallback(self, require_no_stack: bool = False) -> str | None:
        """Load the fallback model when nothing else is running.

        Returns the loaded model name, or None when a model is already running (or the
        active stack should be left alone) or the load failed.
        """
        if self._running_names():
            return None
        if require_no_stack and self._state.get_active_stack() is not None:
            return None
        name = self._config.settings.fallback_model
        try:
            await self.load_model(name)
        except Exception as exc:  # noqa: BLE001 - a failed fallback must not take the daemon down
            self._state.add_event("fallback_load_failed", model=name, detail={"error": str(exc)})
            return None
        return name

    async def reap_idle(self, now: float | None = None) -> list[str]:
        stack_id = self._state.get_active_stack()
        if stack_id is None:
            return []
        stack = self._config.stacks[stack_id]
        now = now or time.time()
        reaped: list[str] = []
        for ref in stack.models:
            if ref.resident or ref.idle_timeout_s is None or ref.name not in self._running_names():
                continue
            st = self._state.get_model_status().get(ref.name)
            last = st.last_used if st and st.last_used else 0
            if now - last > ref.idle_timeout_s:
                async with self._lock:
                    await self._stop(ref.name)
                reaped.append(ref.name)
        return reaped
