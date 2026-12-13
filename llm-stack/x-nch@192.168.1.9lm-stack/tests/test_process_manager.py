import socket
from pathlib import Path

import pytest

from xnch_llm.config import ModelSpec
from xnch_llm.daemon.process_manager import ProcessManager, build_flags
from xnch_llm.errors import ModelLoadFailed, PortInUse

FAKE = str(Path(__file__).parent / "fakes" / "llama-server")
FAKE_FAIL_HEALTH = str(Path(__file__).parent / "fakes" / "llama-server-fail-health")


def _spec(port: int, **kw) -> ModelSpec:
    return ModelSpec(kind="llama", path="/tmp/fake.gguf", port=port, **kw)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_build_flags_full():
    spec = _spec(
        8080, ngl=99, extra_args=["--cache-type-k", "q4_0", "--cache-type-v", "q4_0", "-b", "512"]
    )
    assert build_flags(spec, ctx=65536) == [
        "-m",
        "/tmp/fake.gguf",
        "-c",
        "65536",
        "-ngl",
        "99",
        "--port",
        "8080",
        "--cache-type-k",
        "q4_0",
        "--cache-type-v",
        "q4_0",
        "-b",
        "512",
    ]


def test_build_flags_mmproj_and_parallel():
    spec = _spec(8081, mmproj="/tmp/mmproj.gguf")
    flags = build_flags(spec, ctx=8192, parallel=5)
    assert flags[flags.index("--mmproj") + 1] == "/tmp/mmproj.gguf"
    assert flags[flags.index("--parallel") + 1] == "5"


async def test_start_health_stop(tmp_path):
    port = _free_port()
    pm = ProcessManager(FAKE, tmp_path, health_timeout_s=15, stop_timeout_s=5)
    proc = await pm.start("ornith", _spec(port), ctx=4096)
    assert proc.port == port
    assert "ornith" in pm.running()
    await pm.stop("ornith")
    assert "ornith" not in pm.running()


async def test_port_in_use_raises(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        pm = ProcessManager(FAKE, tmp_path, health_timeout_s=5, stop_timeout_s=5)
        with pytest.raises(PortInUse):
            await pm.start("ornith", _spec(port), ctx=4096)


async def test_health_timeout_raises_and_cleans_up(tmp_path):
    port = _free_port()
    pm = ProcessManager(FAKE_FAIL_HEALTH, tmp_path, health_timeout_s=2, stop_timeout_s=5)
    with pytest.raises(ModelLoadFailed, match="health"):
        await pm.start("ornith", _spec(port), ctx=4096)
    assert "ornith" not in pm.running()
