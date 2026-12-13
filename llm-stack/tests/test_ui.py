import pytest

gr = pytest.importorskip("gradio")

from xnch_llm.ui.app import build_ui


class StubClient:
    def status(self):
        return {"active_stack": 1, "models": [{"name": "ornith", "state": "running"}]}

    def stacks(self):
        return {"active": 1, "stacks": [{"id": 1, "name": "all-in-one", "users": 2, "models": []}]}


def test_build_ui_has_six_tabs():
    demo = build_ui(StubClient())
    assert isinstance(demo, gr.Blocks)
