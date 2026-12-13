import asyncio
import os
import signal
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from ..config import ModelSpec
from ..errors import ModelLoadFailed, PortInUse


def build_flags(spec: ModelSpec, ctx: int, parallel: int = 1) -> list[str]:
    if spec.path is None or spec.port is None:
        raise ValueError("build_flags requires a llama model with path and port")
    flags = ["-m", spec.path, "-c", str(ctx), "-ngl", str(spec.ngl), "--port", str(spec.port)]
    if spec.mmproj:
        flags += ["--mmproj", spec.mmproj]
    if parallel > 1:
        flags += ["--parallel", str(parallel)]
    flags += list(spec.extra_args)
    return flags


@dataclass
class RunningProcess:
    name: str
    pid: int
    port: int
    started_at: float


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


class ProcessManager:
    def __init__(
        self,
        binary: str,
        log_dir: Path,
        health_timeout_s: int = 180,
        stop_timeout_s: int = 10,
    ) -> None:
        self._binary = binary
        self._log_dir = log_dir
        self._health_timeout_s = health_timeout_s
        self._stop_timeout_s = stop_timeout_s
        self._running: dict[str, tuple[RunningProcess, subprocess.Popen[bytes]]] = {}
        self._log_dir.mkdir(parents=True, exist_ok=True)

    def running(self) -> dict[str, RunningProcess]:
        return {name: proc for name, (proc, _) in self._running.items()}

    def tail_log(self, name: str, lines: int = 50) -> str:
        path = self._log_dir / f"{name}.log"
        if not path.exists():
            return ""
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])

    async def wait_healthy(self, port: int) -> None:
        deadline = time.monotonic() + self._health_timeout_s
        async with httpx.AsyncClient() as client:
            while time.monotonic() < deadline:
                try:
                    resp = await client.get(f"http://127.0.0.1:{port}/health", timeout=2)
                    if resp.status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.2)
        raise ModelLoadFailed(f"health check timed out on port {port}")

    async def start(
        self, name: str, spec: ModelSpec, ctx: int, parallel: int = 1
    ) -> RunningProcess:
        if name in self._running:
            return self._running[name][0]
        assert spec.port is not None
        if _port_open(spec.port):
            raise PortInUse(f"port {spec.port} already in use (not by xnch-llmd)")
        log_file = open(self._log_dir / f"{name}.log", "ab")  # noqa: ASYNC230, SIM115
        popen = subprocess.Popen(  # noqa: ASYNC220
            [self._binary, *build_flags(spec, ctx, parallel)],
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        proc = RunningProcess(name=name, pid=popen.pid, port=spec.port, started_at=time.time())
        self._running[name] = (proc, popen)
        try:
            await self.wait_healthy(spec.port)
        except ModelLoadFailed:
            await self.stop(name)
            raise ModelLoadFailed(
                f"model '{name}' failed health check; log tail:\n{self.tail_log(name)}"
            ) from None
        return proc

    async def stop(self, name: str) -> None:
        entry = self._running.pop(name, None)
        if entry is None:
            return
        _, popen = entry
        if popen.poll() is not None:
            return
        try:
            os.killpg(popen.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + self._stop_timeout_s
        while time.monotonic() < deadline and popen.poll() is None:
            await asyncio.sleep(0.1)
        if popen.poll() is None:
            os.killpg(popen.pid, signal.SIGKILL)
            popen.wait(timeout=5)

    async def stop_all(self) -> None:
        for name in list(self._running):
            await self.stop(name)
