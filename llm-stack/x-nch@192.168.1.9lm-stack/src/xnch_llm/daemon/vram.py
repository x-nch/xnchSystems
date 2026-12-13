import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..config import ModelSpec


@dataclass(frozen=True)
class VramSnapshot:
    total_mb: int
    used_mb: int
    free_mb: int
    processes: dict[int, int] = field(default_factory=dict)


class VramProvider(Protocol):
    def snapshot(self) -> VramSnapshot: ...


class FakeVramProvider:
    def __init__(self, total_mb: int = 24576, used_mb: int = 0) -> None:
        self.total_mb = total_mb
        self.used_mb = used_mb

    def set_used(self, used_mb: int) -> None:
        self.used_mb = used_mb

    def snapshot(self) -> VramSnapshot:
        return VramSnapshot(
            total_mb=self.total_mb,
            used_mb=self.used_mb,
            free_mb=self.total_mb - self.used_mb,
        )


class NvidiaSmiProvider:
    def __init__(
        self, runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run
    ) -> None:
        self._runner = runner

    def snapshot(self) -> VramSnapshot:
        gpu = self._runner(
            [
                "nvidia-smi",
                "--query-gpu=memory.total,memory.used,memory.free",
                "--format=csv,nounits,noheader",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        total, used, free = (int(x.strip()) for x in gpu.stdout.splitlines()[0].split(","))
        apps = self._runner(
            ["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,nounits,noheader"],
            capture_output=True,
            text=True,
        )
        processes: dict[int, int] = {}
        for line in apps.stdout.splitlines():
            if not line.strip():
                continue
            pid, mem = (x.strip() for x in line.split(","))
            processes[int(pid)] = int(mem)
        return VramSnapshot(total_mb=total, used_mb=used, free_mb=free, processes=processes)


def estimate_mb(spec: ModelSpec, ctx: int) -> int:
    return spec.weight_mb + int(spec.kv_mb_per_token * ctx)
