from xnch_llm.config import ModelSpec
from xnch_llm.daemon.vram import FakeVramProvider, NvidiaSmiProvider, estimate_mb

GPU_CSV = "24576, 18432, 6144\n"
APPS_CSV = "1234, 9000\n5678, 9432\n"


def _runner(cmd, **kw):
    class R:
        def __init__(self, out):
            self.stdout = out
            self.returncode = 0

    return R(GPU_CSV if any("query-gpu" in c for c in cmd) else APPS_CSV)


def test_nvidia_smi_parses():
    snap = NvidiaSmiProvider(runner=_runner).snapshot()
    assert (snap.total_mb, snap.used_mb, snap.free_mb) == (24576, 18432, 6144)
    assert snap.processes == {1234: 9000, 5678: 9432}


def test_fake_provider():
    fake = FakeVramProvider(total_mb=24576)
    fake.set_used(10000)
    assert fake.snapshot().free_mb == 14576


def test_estimate_mb():
    spec = ModelSpec(kind="llama", path="/m.gguf", port=8080, weight_mb=5900, kv_mb_per_token=0.036)
    assert estimate_mb(spec, 65536) == 5900 + int(0.036 * 65536)
