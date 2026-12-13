from typer.testing import CliRunner

from xnch_llm.cli.main import app

runner = CliRunner()


def test_help_lists_commands():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for cmd in ["serve", "ui", "stack", "model", "vram", "chat", "events"]:
        assert cmd in result.output


def test_stack_status_hits_daemon(monkeypatch):
    calls = {}

    class FakeClient:
        def __init__(self, base_url):
            calls["url"] = base_url

        def status(self):
            return {"active_stack": 2, "models": []}

    monkeypatch.setenv("XNCH_LLM_URL", "http://example:9999")
    monkeypatch.setattr("xnch_llm.cli.main.RestClient", FakeClient)
    result = runner.invoke(app, ["stack", "status"])
    assert result.exit_code == 0
    assert calls["url"] == "http://example:9999"
    assert "2" in result.output
