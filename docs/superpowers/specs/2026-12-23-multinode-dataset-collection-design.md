# Multi-node dataset collection - design

Status: approved design, spec under review
Date: 2026-12-23
Approach: hybrid of Mac-centric collection and node-b storage

## Goal

Build one scrubbed, manifest-signed SFT dataset from the usable text data across the
three-node fleet (Mac, node-a, node-b) for the qwen3-14b staffd fine-tune, with the
final artifact stored on node-b where training runs.

## Research findings (verified 2026-12-23)

| Node | Usable text/trace data | Notes |
|---|---|---|
| Mac | `~/.local/share/opencode` 1.0 GB (agent sessions), staffd `jobs.db`/`staffd.db`, CoS workspace docs (drafts/briefings/journal, exports 12 MB), `~/.xnch/data` 87 MB | Essentially all conversational data; 36 GB disk free |
| node-a | `~/builds` 7.4 GB, dev/code dirs (`covert-copilot`, `codegen_loop.py`, `dev`) | Code/build material only; 721 GB free |
| node-b | HF hub 134 GB + models 245 GB (weights), datasets cache 2.8 GB = FLEURS (speech) only | No text-corpus data; 1 TB free - it stores the dataset and runs training |

## Decisions

| Question | Decision |
|---|---|
| Dataset content | Agent interaction traces + code/build artifacts + curated docs, mixed with source tags |
| Where built | Harvest/convert/scrub on the Mac (privacy), signed dataset then rsynced to node-b |
| Staging | Local on the Mac, deleted after transfer unless `--keep-staging` |
| Code location | New module `xnch_train/collect/` + `xtrain collect` CLI in xnch-train (single-home registry) |
| Privacy | Everything scrubbed before any dataset write; raw personal data never leaves the Mac |

## Architecture

Pipeline, run on the Mac:

```
harvest (per source) → convert (per source) → filter/dedup → scrub
→ sign manifest → write_dataset → rsync to node-b → prune staging
```

### Harvest (read-only)

Staging dir `~/.xnch/chief-of-staff/state/dataset-staging/<UTC timestamp>/<source>/`.

| Source | Mechanism | Content |
|---|---|---|
| `mac_opencode` | local probe of `~/.local/share/opencode` storage | session transcripts |
| `mac_staffd` | sqlite read of `state/jobs.db` | job prompt + final result |
| `mac_docs` | local walk of the CoS workspace | markdown docs |
| `mono_code` | local walk of `~/xnchSystems` | text files, extension allowlist |
| `nodea_extra` | ssh read-only (`~/covert-copilot`, `~/codegen_loop.py`, `~/dev`) | text samples |
| `nodeb` | none | recorded in the manifest as "no text data" |

Shell-outs (ssh) and the filesystem root are injectable so tests never touch the network
or the real home directory.

### Convert + filter

One converter per source producing normalized JSONL lines
`{"text": ..., "source": "<name>", "meta": {...}}`:

- chat transcripts: `user: … / assistant: …` turns, tool calls flattened to text
- code: `# path: <relative path>` header followed by file content
- docs: raw markdown

Filters: 100 chars minimum, 100,000 chars maximum per record; dedup by SHA-256 of the
normalized text; per-source caps (250 MB total by default, code ≤ 120 MB).

### Scrub, sign, write

All records (including code/docs) pass through `Scrubber` →
`build_scrub_manifest` → `write_dataset`, so a dataset dir cannot exist unscrubbed and
its manifest is HMAC-signed with `XTRAIN_PSEUDONYMIZE_SECRET`. Output:
`datasets/collected-<date>/{records.jsonl, scrub_manifest.json}`.

### Transfer

`rsync -a` the dataset dir to `node-b:~/xtrain-data/collected-<date>/`; then delete the
staging dir unless `--keep-staging`. The dataset stays on the Mac only if requested
(`--keep-local`).

## CLI

```
xtrain collect --out ./datasets/collected-2026-12-23 \
  [--sources mac_opencode,mac_staffd,mac_docs,mono_code,nodea_extra] \
  [--max-total-mb 250] [--keep-staging] [--keep-local] \
  [--remote node-b:~/xtrain-data] [--no-transfer]
```

Defaults: all sources, transfer on, staging pruned, one dataset copy kept remotely.

## Error handling

- A failed source harvest logs a warning and the pipeline continues with the others;
  the manifest records per-source counts (including zeros).
- A failed rsync keeps the local dataset and staging and exits non-zero.
- Refuse to write if zero records survive filtering.

## Testing

- Unit tests per converter with tiny fixture trees (no ssh, no real home dir).
- Harvest tests inject a fake runner and a fake filesystem root.
- Dedup/filter boundary tests (99/100/100_000/100_001 chars).
- End-to-end: fake sources → scrub → manifest validates → transfer command captured by
  an injected runner, staging pruned.
- No test touches the network, node-a, or node-b.

## Open questions (resolve during implementation)

- Exact on-disk format of opencode session storage (probed at build time).
- Whether node-a's ssh is reachable in the collector's environment; the collector must
  degrade gracefully (warning + skip) when it is not.
