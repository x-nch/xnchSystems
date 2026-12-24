"""collect CLI end to end with fake local roots."""

from pathlib import Path

from typer.testing import CliRunner

from xnch_train.cli import app


def test_collect_cli_builds_dataset(tmp_path: Path, monkeypatch) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# Note\n\n" + "useful text " * 20)
    code = tmp_path / "code"
    code.mkdir()
    (code / "a.py").write_text("print(1)  # " + "x" * 120)
    monkeypatch.setenv("XTRAIN_COLLECT_DOCS_ROOT", str(docs))
    monkeypatch.setenv("XTRAIN_COLLECT_CODE_ROOT", str(code))
    monkeypatch.setenv("XTRAIN_COLLECT_STAGING", str(tmp_path / "staging"))
    out = tmp_path / "ds"
    result = CliRunner().invoke(
        app,
        ["collect", "--out", str(out), "--sources", "mac_docs,mono_code", "--no-transfer"],
    )
    assert result.exit_code == 0, result.output
    assert (out / "records.jsonl").exists()
    assert (out / "scrub_manifest.json").exists()


def test_collect_cli_survives_missing_source_db(tmp_path: Path, monkeypatch) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "a.md").write_text("# Note\n\n" + "useful text " * 20)
    monkeypatch.setenv("XTRAIN_COLLECT_DOCS_ROOT", str(docs))
    monkeypatch.setenv("XTRAIN_COLLECT_OPENCODE_DB", str(tmp_path / "missing.db"))
    monkeypatch.setenv("XTRAIN_COLLECT_STAGING", str(tmp_path / "staging"))
    out = tmp_path / "ds"
    result = CliRunner().invoke(
        app,
        ["collect", "--out", str(out), "--sources", "mac_opencode,mac_docs", "--no-transfer"],
    )
    assert result.exit_code == 0, result.output
    lines = (out / "records.jsonl").read_text().splitlines()
    assert len(lines) == 1
    assert '"source": "doc"' in lines[0] or '"source":"doc"' in lines[0]


def test_collect_cli_rejects_unknown_source(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app, ["collect", "--out", str(tmp_path / "ds"), "--sources", "bogus", "--no-transfer"]
    )
    assert result.exit_code == 2
