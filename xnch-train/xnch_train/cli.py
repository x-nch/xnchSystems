"""xnch-train CLI — extract, validate-dataset, suite, baseline, cycle."""
import asyncio
import os
from pathlib import Path
from typing import Annotated, Optional

import typer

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


if __name__ == "__main__":
    app()
