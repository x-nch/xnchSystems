from pathlib import Path

from xnch_llm.config import ModelSpec
from xnch_llm.daemon.media_worker import DiffusersMediaWorker

SPEC = ModelSpec(kind="diffusers", hf_id="x", weight_mb=8000)


class FakeImage:
    def __init__(self, log):
        self._log = log

    def save(self, path):
        self._log.append(("save", str(path)))
        Path(path).write_bytes(b"png")


class FakeResult:
    def __init__(self, log):
        self.images = [FakeImage(log)]


class FakePipeline:
    def __init__(self, log):
        self._log = log

    def __call__(self, prompt, num_inference_steps):
        self._log.append(("generate", prompt, num_inference_steps))
        return FakeResult(self._log)


async def test_load_generate_unload(tmp_path):
    log: list = []
    worker = DiffusersMediaWorker(tmp_path / "out", pipeline_factory=lambda spec: FakePipeline(log))
    await worker.load("flux-schnell", SPEC)
    assert worker.loaded() == {"flux-schnell"}
    path = await worker.generate_image("a cat", steps=4)
    assert path.exists()
    assert ("generate", "a cat", 4) in log
    await worker.unload("flux-schnell")
    assert worker.loaded() == set()


async def test_loading_second_model_unloads_first(tmp_path):
    log: list = []
    worker = DiffusersMediaWorker(tmp_path / "out", pipeline_factory=lambda spec: FakePipeline(log))
    await worker.load("flux-schnell", SPEC)
    await worker.load("wan21-14b", SPEC)
    assert worker.loaded() == {"wan21-14b"}


def test_make_media_worker_falls_back_to_stub(monkeypatch, tmp_path):
    from xnch_llm.daemon import media_worker as mw

    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    assert isinstance(mw.make_media_worker(tmp_path), mw.StubMediaWorker)
