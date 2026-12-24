"""xnch-train CLI — extract, validate-dataset, suite, baseline, cycle."""
import asyncio
import json
import logging
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Optional

import typer

from .collect.harvest import harvest_code, harvest_docs, harvest_nodea, harvest_opencode, harvest_staffd
from .collect.pipeline import build_dataset, cap_records, dedup_records, filter_records, transfer_and_prune
from .config import XtrainSettings
from .evalharness.client import ModelClient
from .evalharness.runner import BaselineReport
from .extract.dataset_writer import write_dataset
from .extract.pg_extract import PgExtractor
from .extract.staffd_extract import extract_staffd_traces, load_turns
from .models.manifest import build_scrub_manifest, validate_dataset
from .models.records import TrainingRecord
from .scrub.scrubber import Scrubber
from .train.cycle import run_cycle
from .train.goal import GoalClient
from .train.promote import promote

app = typer.Typer(help="xnch-train Phase 0: data pipeline + eval harness")

logger = logging.getLogger(__name__)


@app.command("validate-dataset")
def validate_dataset_cmd(directory: Annotated[Path, typer.Argument()]) -> None:
    """Gate check: a dataset is usable only with a valid scrub manifest."""
    settings = XtrainSettings()
    result = validate_dataset(directory, signoff_secret=settings.pseudonymize_secret or None)
    typer.echo(result.model_dump_json(indent=2))
    raise typer.Exit(code=0 if result.valid else 1)


@app.command("extract")
def extract_cmd(
    out: Annotated[Path, typer.Option(help="Output dataset directory")],
    pg_dsn: Annotated[Optional[str], typer.Option()] = None,
    skip_langfuse: Annotated[bool, typer.Option()] = False,
) -> None:
    """Extract → scrub → manifest → write. Nothing raw touches disk."""
    settings = XtrainSettings()
    records: list[TrainingRecord] = []

    async def _gather() -> list[TrainingRecord]:
        found: list[TrainingRecord] = []
        if pg_dsn is None:
            pg_dsn_effective = settings.postgres_url
        else:
            pg_dsn_effective = pg_dsn
        pg = PgExtractor(pg_dsn_effective)
        await pg.connect()
        try:
            found.extend(await pg.extract_outcomes())
            found.extend(await pg.extract_corrections())
        finally:
            await pg.close()
        if not skip_langfuse and settings.langfuse_host:
            from .extract.langfuse_extract import LangfuseExtractor

            lf = LangfuseExtractor(
                host=settings.langfuse_host,
                public_key=settings.langfuse_public_key,
                secret_key=settings.langfuse_secret_key,
                page_size=settings.extract_page_size,
            )
            try:
                found.extend(await lf.extract_verdicts())
            finally:
                await lf.aclose()
        return found

    records = asyncio.run(_gather())
    scrubber = Scrubber(settings.pseudonymize_key())
    scrubbed, counts = scrubber.scrub_many(records)
    manifest = build_scrub_manifest(counts, settings.pseudonymize_secret)
    write_dataset(scrubbed, manifest, out)
    typer.echo(f"wrote {len(scrubbed)} scrubbed records to {out}; counts={counts}")


@app.command("extract-staffd")
def extract_staffd_cmd(
    traces: Annotated[Path, typer.Option(help="staffd traces JSONL export")],
    out: Annotated[Path, typer.Option(help="Output dataset directory")],
    delivered_only: Annotated[bool, typer.Option()] = False,
) -> None:
    """Build a scrubbed dataset from staffd trace exports."""
    settings = XtrainSettings()
    records = extract_staffd_traces(traces, delivered_only=delivered_only)
    scrubbed, counts = Scrubber(settings.pseudonymize_key()).scrub_many(records)
    manifest = build_scrub_manifest(counts, settings.pseudonymize_secret)
    path = write_dataset(scrubbed, manifest, out)
    typer.echo(f"wrote {len(scrubbed)} records -> {path}")


@app.command("suite")
def suite_cmd(
    out: Annotated[Path, typer.Option()],
    cutoff: Annotated[Optional[str], typer.Option()] = None,
) -> None:
    """Write a starter eval suite JSON (persona battery populated; case lists empty until Phase 2 data exists)."""
    from datetime import UTC, datetime

    from .evalharness.suites import EvalSuite, default_persona_battery

    cutoff_ts = (
        datetime.fromisoformat(cutoff).replace(tzinfo=UTC)
        if cutoff else datetime.now(tz=UTC)
    )
    starter = EvalSuite(
        cutoff_ts=cutoff_ts,
        persona=default_persona_battery(),
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(starter.model_dump_json(indent=2), encoding="utf-8")
    typer.echo(f"wrote starter suite v{starter.suite_version} to {out}")


@app.command("suite-staffd")
def suite_staffd_cmd(
    traces: Annotated[Path, typer.Option(help="staffd traces JSONL export")],
    out: Annotated[Path, typer.Option()],
    per_role: Annotated[int, typer.Option()] = 5,
    cutoff: Annotated[Optional[str], typer.Option()] = None,
) -> None:
    """Write an eval suite of staffd cases (bounded per role) from a trace export."""
    from datetime import datetime, timezone

    from .evalharness.suites import EvalSuite, build_staffd_cases

    cases = build_staffd_cases(load_turns(traces), per_role=per_role)
    cutoff_ts = datetime.fromisoformat(cutoff) if cutoff else datetime.now(timezone.utc)
    if cutoff_ts.tzinfo is None:
        cutoff_ts = cutoff_ts.replace(tzinfo=timezone.utc)
    if cases:
        earliest = min(
            c.source_ts if c.source_ts.tzinfo is not None
            else c.source_ts.replace(tzinfo=timezone.utc)
            for c in cases
        )
        if cutoff_ts > earliest:
            typer.echo(
                f"warning: cutoff {cutoff_ts.isoformat()} is later than the earliest case"
                f" timestamp {earliest.isoformat()}; the temporal-split guard will reject"
                " this suite",
                err=True,
            )
    out.write_text(EvalSuite(cutoff_ts=cutoff_ts, staffd=cases).model_dump_json(indent=2), encoding="utf-8")
    typer.echo(f"wrote {len(cases)} staffd cases -> {out}")


@app.command("baseline")
def baseline_cmd(
    base_url: Annotated[str, typer.Option()],
    model: Annotated[str, typer.Option()],
    suite: Annotated[Path, typer.Option()],
    out: Annotated[Path, typer.Option()],
    checkpoint_id: Annotated[str, typer.Option()] = "incumbent",
    fake_reply: Annotated[Optional[str], typer.Option()] = None,
) -> None:
    """Capture an incumbent-only baseline report (five gate numbers)."""
    from .evalharness.client import FakeModelClient, VllmOpenAIClient
    from .evalharness.runner import run_baseline
    from .evalharness.suites import load_suite

    eval_suite = load_suite(suite)
    if fake_reply is not None:
        client: ModelClient = FakeModelClient([fake_reply])
    else:
        client = VllmOpenAIClient(base_url=base_url, model=model)

    async def _run() -> BaselineReport:
        try:
            return await run_baseline(client, eval_suite, checkpoint_id=checkpoint_id)
        finally:
            close = getattr(client, "aclose", None)
            if close is not None:
                await close()

    report = asyncio.run(_run())
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    typer.echo(f"wrote baseline report for {checkpoint_id} to {out}")


_XTRAIN_BASE_URL_ENV = "XTRAIN_XNCH_BASE_URL"


@app.command("cycle")
def cycle_cmd(
    out: Annotated[Path, typer.Option(help="Cycle output directory")],
    base: Annotated[str, typer.Option(help="Base model name or path")],
    dataset: Annotated[Path, typer.Option(help="Scrubbed dataset directory")],
    goal_id: Annotated[Optional[str], typer.Option()] = None,
    autonomous: Annotated[bool, typer.Option()] = False,
) -> None:
    """Run one training cycle: Train → Merge → Register → Propose."""
    client = GoalClient(
        base_url=os.environ.get(_XTRAIN_BASE_URL_ENV, "http://localhost:8080")
    )
    result = run_cycle(
        client,
        base_model=base,
        dataset_dir=dataset,
        out_dir=out,
        goal_id=goal_id,
        autonomous=autonomous,
    )
    typer.echo(result if result is not None else "no goal")


@app.command("promote")
def promote_cmd(
    checkpoint_id: Annotated[str, typer.Argument()],
    registry_db: Annotated[Optional[Path], typer.Option()] = None,
    current_link: Annotated[Optional[Path], typer.Option()] = None,
) -> None:
    """Promote a registered checkpoint: flip symlink + smoke (fake-safe)."""
    promote(
        checkpoint_id,
        registry_db=registry_db,
        current_link=current_link,
    )
    typer.echo(f"promoted {checkpoint_id}")


_SOURCE_NAMES = ("mac_opencode", "mac_staffd", "mac_docs", "mono_code", "nodea_extra")
_CODE_EXTENSIONS = frozenset({".py", ".ts", ".tsx", ".js", ".md", ".sh", ".yaml", ".yml", ".json", ".toml"})


def _env_path(name: str, default: str) -> Path:
    return Path(os.environ.get(name, default)).expanduser()


def _ssh_runner(cmd: list[str]) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=120).stdout


def _harvest_safe(name: str, fn: Callable[[], list]) -> list:
    """Run one harvester; a failed source warns and yields nothing instead of aborting."""
    try:
        return fn()
    except Exception as exc:
        logger.warning("harvest source %s failed: %s", name, exc)
        return []


@app.command("collect")
def collect_cmd(
    out: Annotated[Path, typer.Option(help="Output dataset directory")],
    sources: Annotated[str, typer.Option(help="Comma list or 'all'")] = "all",
    max_total_mb: Annotated[int, typer.Option()] = 250,
    keep_staging: Annotated[bool, typer.Option()] = False,
    keep_local: Annotated[bool, typer.Option()] = True,
    remote: Annotated[str, typer.Option(help="rsync target, e.g. node-b:~/xtrain-data")] = "",
    no_transfer: Annotated[bool, typer.Option()] = False,
) -> None:
    """Harvest fleet text sources into a scrubbed dataset, then transfer it."""
    settings = XtrainSettings()
    wanted = set(_SOURCE_NAMES) if sources == "all" else {s.strip() for s in sources.split(",")}
    unknown = wanted - set(_SOURCE_NAMES)
    if unknown:
        typer.echo(f"unknown source(s): {', '.join(sorted(unknown))}", err=True)
        raise typer.Exit(code=2)
    staging = _env_path("XTRAIN_COLLECT_STAGING", str(Path.home() / ".xnch/chief-of-staff/state/dataset-staging")) / str(int(time.time()))
    staging.mkdir(parents=True, exist_ok=True)
    records: list[TrainingRecord] = []
    if "mac_opencode" in wanted:
        opencode_db = _env_path("XTRAIN_COLLECT_OPENCODE_DB", "~/.local/share/opencode/opencode.db")
        records += _harvest_safe("mac_opencode", lambda: harvest_opencode(opencode_db))
    if "mac_staffd" in wanted:
        staffd_db = _env_path("XTRAIN_COLLECT_STAFFD_DB", "~/.xnch/chief-of-staff/state/jobs.db")
        records += _harvest_safe("mac_staffd", lambda: harvest_staffd(staffd_db, workspace=staffd_db.parent.parent))
    if "mac_docs" in wanted:
        docs_root = _env_path("XTRAIN_COLLECT_DOCS_ROOT", "~/.xnch/chief-of-staff")
        records += _harvest_safe("mac_docs", lambda: harvest_docs(docs_root))
    if "mono_code" in wanted:
        code_root = _env_path("XTRAIN_COLLECT_CODE_ROOT", "~/xnchSystems")
        records += _harvest_safe("mono_code", lambda: harvest_code(code_root, extensions=_CODE_EXTENSIONS))
    if "nodea_extra" in wanted:
        nodea_host = os.environ.get("XTRAIN_COLLECT_NODEA_HOST", "192.168.1.10")
        nodea_dir = os.environ.get("XTRAIN_COLLECT_NODEA_DIR", "/home/x-nch/dev")
        records += _harvest_safe(
            "nodea_extra", lambda: harvest_nodea(_ssh_runner, host=nodea_host, remote_dir=nodea_dir)
        )
    records = cap_records(dedup_records(filter_records(records)), max_total_mb=max_total_mb)
    dataset = build_dataset(
        records, out, signoff_secret=settings.pseudonymize_secret, scrub_key=settings.pseudonymize_key()
    )
    by_source: dict[str, int] = {}
    for record in records:
        by_source[record.source.value] = by_source.get(record.source.value, 0) + 1
    (out / "collect_report.json").write_text(json.dumps({"by_source": by_source, "total": len(records)}, indent=2) + "\n")
    typer.echo(f"wrote {len(records)} records -> {dataset}")
    if remote and not no_transfer:
        transfer_and_prune(
            dataset, remote=remote, staging=staging,
            runner=lambda cmd: subprocess.run(cmd, check=False).returncode,
            keep_staging=keep_staging,
        )
        typer.echo(f"transferred to {remote}")
        if not keep_local:
            import shutil

            shutil.rmtree(dataset, ignore_errors=True)


if __name__ == "__main__":
    app()
