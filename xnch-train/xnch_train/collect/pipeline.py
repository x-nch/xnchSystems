"""Dataset assembly: filter, dedup, cap, scrub, sign, write, transfer."""

import hashlib
import shutil
from collections.abc import Callable
from pathlib import Path

from ..models.records import RecordSource, TrainingRecord
from ..scrub.pseudonymize import EntityPseudonymizer
from ..scrub.scrubber import Scrubber
from ..models.manifest import build_scrub_manifest
from ..extract.dataset_writer import write_dataset


def filter_records(
    records: list[TrainingRecord], *, min_chars: int = 100, max_chars: int = 100_000
) -> list[TrainingRecord]:
    return [r for r in records if min_chars <= len(r.output) <= max_chars]


def dedup_records(records: list[TrainingRecord]) -> list[TrainingRecord]:
    seen: set[str] = set()
    out: list[TrainingRecord] = []
    for record in records:
        digest = hashlib.sha256(record.output.encode("utf-8")).hexdigest()
        if digest not in seen:
            seen.add(digest)
            out.append(record)
    return out


def cap_records(
    records: list[TrainingRecord], *, max_total_mb: int = 250, code_max_mb: int = 120
) -> list[TrainingRecord]:
    total = 0
    code = 0
    total_cap = max_total_mb * 1024 * 1024
    code_cap = code_max_mb * 1024 * 1024
    out: list[TrainingRecord] = []
    for record in records:
        size = len(record.output.encode("utf-8"))
        if total + size > total_cap:
            break
        if record.source is RecordSource.CODE:
            if code + size > code_cap:
                continue
            code += size
        total += size
        out.append(record)
    return out


def build_dataset(
    records: list[TrainingRecord],
    out_dir: Path,
    *,
    signoff_secret: str,
    scrub_key: bytes,
) -> Path:
    if not records:
        raise ValueError("refusing to write an empty dataset")
    scrubbed, counts = Scrubber(scrub_key).scrub_many(records)
    pseudo = EntityPseudonymizer(scrub_key)
    pseudonymized: list[TrainingRecord] = []
    for r in scrubbed:
        pseudo_detail = pseudo.pseudonymize(r.source_detail)
        digest = r.trace_id.rsplit(":", 1)[-1]
        pseudonymized.append(
            r.model_copy(
                update={
                    "source_detail": pseudo_detail,
                    "trace_id": f"{pseudo_detail}:{digest}",
                }
            )
        )
    manifest = build_scrub_manifest(counts, signoff_secret)
    write_dataset(pseudonymized, manifest, out_dir)
    return out_dir


def transfer_and_prune(
    dataset_dir: Path,
    *,
    remote: str,
    staging: Path,
    runner: Callable[[list[str]], int],
    keep_staging: bool = False,
) -> None:
    target = f"{remote.rstrip('/')}/{dataset_dir.name}/"
    code = runner(["rsync", "-a", f"{dataset_dir}/", target])
    if code != 0:
        raise RuntimeError(f"rsync to {target} failed with exit {code}; staging kept")
    if not keep_staging:
        shutil.rmtree(staging, ignore_errors=True)
