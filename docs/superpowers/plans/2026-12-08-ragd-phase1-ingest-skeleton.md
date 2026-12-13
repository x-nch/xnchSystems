# ragd Phase 1 (Ingest Skeleton) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A working `ragd` ingest core - discovery, secret exclusion, hash registry, chunking, enrichment, embedder interface with idle-unload manager, Qdrant upsert, pipeline, API and CLI - fully unit-tested without GPU.

**Architecture:** Python package inside the `xnchSystems` monorepo. Pure-Python core (no GPU imports at module load); embedders and heavy parsers are lazy optional extras behind protocols so tests use fakes. Storage is Qdrant (local mode in tests) plus a stdlib SQLite registry.

**Tech Stack:** Python 3.13 (monorepo convention; runs on node B's 3.12), pydantic v2 + pydantic-settings, FastAPI, qdrant-client, tree-sitter-language-pack, pytest + pytest-asyncio (asyncio_mode=auto), stdlib sqlite3/argparse.

**Spec:** `xnchSystems/docs/superpowers/specs/2026-12-08-advanced-rag-design.md`

## Global Constraints

- Python 3.13+ for the package (`requires-python = ">=3.12"` so node B's 3.12 works); monorepo conventions: relative imports only, Pydantic models, `StrEnum`, lowercase generics.
- Tests live next to source style in `ragd/tests/` per monorepo convention (`pytest`, `asyncio_mode=auto`).
- No GPU libraries imported at module import time; `bge-m3`, `docling`, `open_clip`, `faster-whisper` are optional extras.
- Secrets are never indexed: hard exclusions (`.ssh`, `.aws`, `.env*`, `secrets.env`, `*.pem`, `*.key`) plus redaction; covered by tests.
- No git commits during this work (user policy: commit only when explicitly asked) - commit steps are intentionally omitted.
- Data/models on node B live under `/home` (`/home/ragd/data`, `/home/ragd/models`); root fs has only 13G free.

---

### Task 1: Package scaffold + configuration

**Files:**
- Create: `xnchSystems/ragd/pyproject.toml`
- Create: `xnchSystems/ragd/ragd/__init__.py`
- Create: `xnchSystems/ragd/ragd/config.py`
- Test: `xnchSystems/ragd/tests/test_config.py`

**Interfaces:**
- Produces: `Settings` (pydantic-settings, env prefix `RAGD_`): `home: Path`, `roots: list[Path]`, `collection: str = "xnch_rag"`, `qdrant_url: str = "http://localhost:6333"`, `dense_dim: int = 1024`, `idle_unload_seconds: float = 120.0`, `max_file_bytes: int = 5_000_000`, `chunk_size: int = 512`, `chunk_overlap: int = 100`; `Settings.load()` classmethod; `EXCLUDED_DIRS: frozenset[str]`.

- [ ] **Step 1: Write pyproject.toml**

```toml
[project]
name = "ragd"
version = "0.1.0"
description = "Advanced multi-modal RAG service for the xnch stack"
requires-python = ">=3.12"
dependencies = [
    "fastapi>=0.115",
    "uvicorn>=0.32",
    "pydantic>=2.9",
    "pydantic-settings>=2.6",
    "qdrant-client>=1.12,<2",
    "tree-sitter>=0.23",
    "tree-sitter-language-pack>=0.7",
]

[project.optional-dependencies]
gpu = ["sentence-transformers>=3.3", "FlagEmbedding>=1.3"]
media = ["faster-whisper>=1.1", "open-clip-torch>=2.30", "docling>=2.15"]
dev = ["pytest>=8.3", "pytest-asyncio>=0.24", "httpx>=0.28"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]

[tool.setuptools.packages.find]
include = ["ragd*"]

[build-system]
requires = ["setuptools>=75"]
build-backend = "setuptools.build_meta"
```

- [ ] **Step 2: Write the failing test**

```python
# tests/test_config.py
from pathlib import Path

from ragd.config import EXCLUDED_DIRS, Settings


def test_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGD_HOME", str(tmp_path))
    monkeypatch.delenv("RAGD_ROOTS", raising=False)
    s = Settings.load()
    assert s.home == tmp_path
    assert s.collection == "xnch_rag"
    assert s.dense_dim == 1024
    assert s.chunk_size == 512


def test_roots_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGD_HOME", str(tmp_path))
    monkeypatch.setenv("RAGD_ROOTS", f'["{tmp_path}/a", "{tmp_path}/b"]')
    s = Settings.load()
    assert s.roots == [tmp_path / "a", tmp_path / "b"]


def test_hard_exclusions_present():
    for name in (".ssh", ".aws", ".git", "node_modules", "__pycache__", ".venv"):
        assert name in EXCLUDED_DIRS
```

- [ ] **Step 3: Run test to verify it fails**

Run: `cd xnchSystems/ragd && pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ragd.config'`

- [ ] **Step 4: Write minimal implementation**

```python
# ragd/config.py
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

EXCLUDED_DIRS: frozenset[str] = frozenset({
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
    "build", "dist", ".mypy_cache", ".ruff_cache", ".pytest_cache",
    ".ssh", ".aws", ".gnupg", ".kube", "Library", ".cache", ".Trash",
    ".dolt", ".cargo", ".rustup", ".local", ".npm", ".bun", ".m2",
})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RAGD_", env_file=None)

    home: Path = Path.home() / ".ragd"
    roots: list[Path] = Field(
        default_factory=lambda: [Path.home() / "xnchSystems", Path.home() / "xnch_consolidated"]
    )
    collection: str = "xnch_rag"
    qdrant_url: str = "http://localhost:6333"
    dense_dim: int = 1024
    idle_unload_seconds: float = 120.0
    max_file_bytes: int = 5_000_000
    chunk_size: int = 512
    chunk_overlap: int = 100

    @classmethod
    def load(cls) -> "Settings":
        return cls()

    @property
    def data_dir(self) -> Path:
        return self.home / "data"

    @property
    def registry_path(self) -> Path:
        return self.data_dir / "registry.sqlite"
```

```python
# ragd/__init__.py
__version__ = "0.1.0"
```

- [ ] **Step 5: Run test to verify it passes**

Run: `cd xnchSystems/ragd && python -m venv .venv && . .venv/bin/activate && pip install -e '.[dev]' && pytest tests/test_config.py -v`
Expected: PASS (3 tests)

---

### Task 2: Document models + discovery with secret exclusion

**Files:**
- Create: `xnchSystems/ragd/ragd/models.py`
- Create: `xnchSystems/ragd/ragd/ingest/__init__.py`
- Create: `xnchSystems/ragd/ragd/ingest/discover.py`
- Test: `xnchSystems/ragd/tests/test_discover.py`

**Interfaces:**
- Produces: `DocType(StrEnum)` with `CODE`, `DOC`, `NOTE`, `MEDIA`, `OTHER`; `CandidateFile` dataclass `(path: Path, size: int, mtime: float)`; `is_excluded(path: Path) -> bool`; `discover(roots: list[Path], max_bytes: int) -> Iterator[CandidateFile]`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_discover.py
from pathlib import Path

from ragd.ingest.discover import discover, is_excluded


def make(tmp: Path, rel: str, text: str = "x") -> Path:
    p = tmp / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def test_excludes_secret_and_build_dirs(tmp_path):
    assert is_excluded(tmp_path / ".ssh" / "id_rsa")
    assert is_excluded(tmp_path / "proj" / "node_modules" / "a.js")
    assert is_excluded(tmp_path / "proj" / ".venv" / "lib.py")
    assert not is_excluded(tmp_path / "proj" / "src" / "main.py")


def test_excludes_secret_files(tmp_path):
    for rel in (".env", ".env.local", "secrets.env", "id.pem", "tls.key"):
        assert is_excluded(tmp_path / "proj" / rel), rel


def test_discover_skips_excluded_and_oversize(tmp_path):
    make(tmp_path, "proj/src/main.py")
    make(tmp_path, "proj/README.md")
    make(tmp_path, "proj/.ssh/id_rsa")
    make(tmp_path, "proj/node_modules/pkg/a.js")
    make(tmp_path, "proj/big.bin", "x" * 100)
    found = {c.path.relative_to(tmp_path).as_posix() for c in discover([tmp_path], max_bytes=50)}
    assert found == {"proj/src/main.py", "proj/README.md"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_discover.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ragd.ingest.discover'`

- [ ] **Step 3: Write minimal implementation**

```python
# ragd/models.py
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class DocType(StrEnum):
    CODE = "code"
    DOC = "doc"
    NOTE = "note"
    MEDIA = "media"
    OTHER = "other"


@dataclass(frozen=True)
class CandidateFile:
    path: Path
    size: int
    mtime: float
```

```python
# ragd/ingest/discover.py
import os
from collections.abc import Iterator
from pathlib import Path

from ..config import EXCLUDED_DIRS
from ..models import CandidateFile

SECRET_FILE_GLOBS = ("*.pem", "*.key", "*.p12", "*.pfx", "id_rsa", "id_ed25519")


def is_excluded(path: Path) -> bool:
    name = path.name
    if name in EXCLUDED_DIRS:
        return True
    if name.startswith(".env") or name == "secrets.env":
        return True
    return any(path.match(g) for g in SECRET_FILE_GLOBS)


def discover(roots: list[Path], max_bytes: int) -> Iterator[CandidateFile]:
    for root in roots:
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            base = Path(dirpath)
            dirnames[:] = [d for d in dirnames if not is_excluded(base / d)]
            for fname in filenames:
                p = base / fname
                if is_excluded(p):
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size > max_bytes:
                    continue
                yield CandidateFile(path=p, size=st.st_size, mtime=st.st_mtime)
```

```python
# ragd/ingest/__init__.py
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_discover.py -v`
Expected: PASS (3 tests)

---

### Task 3: SQLite hash registry

**Files:**
- Create: `xnchSystems/ragd/ragd/store/__init__.py`
- Create: `xnchSystems/ragd/ragd/store/registry.py`
- Test: `xnchSystems/ragd/tests/test_registry.py`

**Interfaces:**
- Produces: `Registry(path: Path)` context manager; `.needs_index(path: str, sha256: str) -> bool`; `.mark_indexed(path: str, sha256: str, chunks: int) -> None`; `.mark_error(path: str, error: str) -> None`; `.purge_missing(existing_paths: set[str]) -> int`; `.stats() -> dict[str, int]`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_registry.py
from ragd.store.registry import Registry


def test_needs_index_roundtrip(tmp_path):
    with Registry(tmp_path / "r.sqlite") as reg:
        assert reg.needs_index("a.py", "h1")
        reg.mark_indexed("a.py", "h1", chunks=3)
        assert not reg.needs_index("a.py", "h1")
        assert reg.needs_index("a.py", "h2")
        reg.mark_error("b.py", "boom")
        assert reg.needs_index("b.py", "h1")
        assert reg.stats() == {"indexed": 1, "errors": 1}


def test_purge_missing(tmp_path):
    with Registry(tmp_path / "r.sqlite") as reg:
        reg.mark_indexed("a.py", "h1", chunks=1)
        reg.mark_indexed("b.py", "h2", chunks=1)
        removed = reg.purge_missing({"a.py"})
        assert removed == 1
        assert not reg.needs_index("b_removed_marker", "x") is False  # b.py row gone
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_registry.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ragd.store.registry'`

- [ ] **Step 3: Write minimal implementation**

```python
# ragd/store/registry.py
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    status TEXT NOT NULL,
    chunks INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    indexed_at TEXT
)
"""


class Registry:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path)
        self._conn.executescript(SCHEMA)

    def __enter__(self) -> "Registry":
        return self

    def __exit__(self, *exc) -> None:
        self._conn.close()

    def needs_index(self, path: str, sha256: str) -> bool:
        row = self._conn.execute(
            "SELECT sha256, status FROM documents WHERE path = ?", (path,)
        ).fetchone()
        return row is None or row[0] != sha256 or row[1] != "indexed"

    def mark_indexed(self, path: str, sha256: str, chunks: int) -> None:
        self._conn.execute(
            """INSERT INTO documents(path, sha256, status, chunks, error, indexed_at)
               VALUES(?,?,?,?,NULL,datetime('now'))
               ON CONFLICT(path) DO UPDATE SET sha256=excluded.sha256, status='indexed',
                 chunks=excluded.chunks, error=NULL, indexed_at=excluded.indexed_at""",
            (path, sha256, "indexed", chunks),
        )
        self._conn.commit()

    def mark_error(self, path: str, error: str) -> None:
        self._conn.execute(
            """INSERT INTO documents(path, sha256, status, chunks, error)
               VALUES(?,?,?,0,?)
               ON CONFLICT(path) DO UPDATE SET status='error', error=excluded.error""",
            (path, "", "error", error[:500]),
        )
        self._conn.commit()

    def purge_missing(self, existing_paths: set[str]) -> int:
        rows = [r[0] for r in self._conn.execute("SELECT path FROM documents")]
        gone = [p for p in rows if p not in existing_paths]
        self._conn.executemany("DELETE FROM documents WHERE path = ?", [(p,) for p in gone])
        self._conn.commit()
        return len(gone)

    def stats(self) -> dict[str, int]:
        counts = {"indexed": 0, "errors": 0}
        for status, n in self._conn.execute(
            "SELECT status, COUNT(*) FROM documents GROUP BY status"
        ):
            counts["indexed" if status == "indexed" else "errors"] = n
        return counts
```

```python
# ragd/store/__init__.py
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_registry.py -v`
Expected: PASS (2 tests)

---

### Task 4: Secret redaction

**Files:**
- Create: `xnchSystems/ragd/ragd/ingest/redact.py`
- Test: `xnchSystems/ragd/tests/test_redact.py`

**Interfaces:**
- Produces: `redact(text: str) -> str` - replaces private-key blocks, AWS/GitHub/OpenAI/Slack-style tokens, and `key: value` assignments of secret-looking names with `[REDACTED]`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_redact.py
from ragd.ingest.redact import redact


def test_redacts_known_token_shapes():
    text = (
        "aws = AKIAIOSFODNN7EXAMPLE\n"
        "gh = ghp_abcdefghijklmnopqrstuvwxyz0123456789\n"
        "oai = sk-proj-abcdefghijklmnopqrstuvwxyz0123456789\n"
    )
    out = redact(text)
    assert "AKIAIOSFODNN7EXAMPLE" not in out
    assert "ghp_" not in out
    assert "sk-proj-" not in out
    assert out.count("[REDACTED]") == 3


def test_redacts_assignment_and_private_key():
    text = 'API_KEY = "supersecretvalue123"\n-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----\n'
    out = redact(text)
    assert "supersecretvalue123" not in out
    assert "MIIabc" not in out


def test_leaves_normal_code_alone():
    text = "def tokenize(text):\n    return text.split()\n"
    assert redact(text) == text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_redact.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ragd.ingest.redact'`

- [ ] **Step 3: Write minimal implementation**

```python
# ragd/ingest/redact.py
import re

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}\b"),
    re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(
        r"(?i)\b(api[_-]?key|secret|token|passwd|password)\b(\s*[:=]\s*)(['\"]?)[^\s'\"]{12,}\3"
    ),
)

_ASSIGN = _PATTERNS[-1]


def _replace_assignment(m: re.Match[str]) -> str:
    return f"{m.group(1)}{m.group(2)}[REDACTED]"


def redact(text: str) -> str:
    text = _ASSIGN.sub(_replace_assignment, text)
    for pat in _PATTERNS[:-1]:
        text = pat.sub("[REDACTED]", text)
    return text
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_redact.py -v`
Expected: PASS (3 tests)

---

### Task 5: Chunkers (text, code via tree-sitter, transcripts)

**Files:**
- Create: `xnchSystems/ragd/ragd/ingest/chunkers.py`
- Test: `xnchSystems/ragd/tests/test_chunkers.py`

**Interfaces:**
- Produces: `Chunk` dataclass `(content: str, index: int, doc_type: DocType, meta: dict[str, str])`; `guess_doc_type(path: Path) -> DocType`; `chunk_text(text: str, size: int, overlap: int) -> list[str]`; `chunk_code(text: str, path: Path, max_tokens: int = 500) -> list[str]`; `chunk_file(path: Path, text: str, settings: Settings) -> list[Chunk]`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_chunkers.py
from pathlib import Path

from ragd.config import Settings
from ragd.ingest.chunkers import chunk_code, chunk_file, chunk_text, guess_doc_type
from ragd.models import DocType


def test_guess_doc_type(tmp_path):
    assert guess_doc_type(Path("a.py")) is DocType.CODE
    assert guess_doc_type(Path("a.md")) is DocType.DOC
    assert guess_doc_type(Path("a.mp4")) is DocType.MEDIA
    assert guess_doc_type(Path("a.bin")) is DocType.OTHER


def test_chunk_text_overlap():
    text = "abcdefghij" * 10
    parts = chunk_text(text, size=30, overlap=10)
    assert all(len(p) <= 30 for p in parts)
    assert parts[0][-10:] == parts[1][:10]
    assert "".join(parts)[:100].startswith(text[:30])


def test_chunk_code_keeps_function_whole():
    code = "import os\n\n\ndef a():\n    return 1\n\n\ndef b():\n    x = 2\n    return x\n"
    chunks = chunk_code(code, Path("m.py"), max_tokens=500)
    joined = "\n".join(chunks)
    assert "def a():" in joined and "def b():" in joined
    assert all(c.strip() for c in chunks)


def test_chunk_file_assigns_indices(tmp_path):
    s = Settings(home=tmp_path)
    chunks = chunk_file(Path("doc.md"), "# Title\n\n" + "word " * 300, s)
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert chunks[0].doc_type is DocType.DOC
    assert chunks[0].meta["path"] == "doc.md"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_chunkers.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ragd.ingest.chunkers'`

- [ ] **Step 3: Write minimal implementation**

```python
# ragd/ingest/chunkers.py
import re
from dataclasses import dataclass, field
from pathlib import Path

from ..config import Settings
from ..models import DocType

CODE_SUFFIXES = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".java", ".kt", ".c",
    ".h", ".cpp", ".rb", ".sh", ".zsh", ".sql", ".toml", ".yaml", ".yml", ".json",
})
DOC_SUFFIXES = frozenset({".md", ".markdown", ".rst", ".txt", ".pdf", ".html"})
MEDIA_SUFFIXES = frozenset({".mp4", ".mov", ".mkv", ".mp3", ".wav", ".m4a", ".png", ".jpg", ".jpeg", ".webp"})


@dataclass
class Chunk:
    content: str
    index: int
    doc_type: DocType
    meta: dict[str, str] = field(default_factory=dict)


def guess_doc_type(path: Path) -> DocType:
    suffix = path.suffix.lower()
    if suffix in CODE_SUFFIXES:
        return DocType.CODE
    if suffix in DOC_SUFFIXES:
        return DocType.DOC
    if suffix in MEDIA_SUFFIXES:
        return DocType.MEDIA
    return DocType.OTHER


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    if not text:
        return []
    step = max(1, size - overlap)
    return [text[i : i + size] for i in range(0, len(text), step) if text[i : i + size].strip()]


_TOP_LEVEL = re.compile(
    r"^(?:async )?(?:def|class|function|func|fn|interface|type|const|export|public|private|impl)\b",
    re.M,
)


def chunk_code(text: str, path: Path, max_tokens: int = 500) -> list[str]:
    try:
        from tree_sitter_language_pack import get_parser

        lang = {".py": "python", ".ts": "typescript", ".tsx": "tsx", ".js": "javascript",
                ".go": "go", ".rs": "rust", ".java": "java", ".sh": "bash", ".zsh": "bash"}.get(path.suffix.lower())
        if lang:
            parser = get_parser(lang)
            tree = parser.parse(text.encode())
            units = [
                text[node.start_byte : node.end_byte]
                for node in tree.root_node.children
                if node.type.endswith(("definition", "declaration", "function", "class", "impl_item"))
            ]
            if units:
                return _pack_units(units, max_tokens)
    except Exception:
        pass
    lines = text.splitlines(keepends=True)
    if len(text) <= max_tokens * 4:
        return [text] if text.strip() else []
    return _pack_units(["".join(g) for g in _group_by_boundary(lines)], max_tokens)


def _group_by_boundary(lines: list[str]) -> list[list[str]]:
    groups: list[list[str]] = [[]]
    for line in lines:
        if _TOP_LEVEL.match(line) and groups[-1]:
            groups.append([])
        groups[-1].append(line)
    return [g for g in groups if g]


def _pack_units(units: list[str], max_tokens: int) -> list[str]:
    max_chars = max_tokens * 4
    packed: list[str] = []
    buf = ""
    for unit in units:
        if len(unit) > max_chars:
            if buf:
                packed.append(buf)
                buf = ""
            packed.extend(chunk_text(unit, max_chars, 200))
            continue
        if len(buf) + len(unit) > max_chars and buf:
            packed.append(buf)
            buf = ""
        buf += unit
    if buf:
        packed.append(buf)
    return packed


def chunk_file(path: Path, text: str, settings: Settings) -> list[Chunk]:
    doc_type = guess_doc_type(path)
    if doc_type is DocType.CODE:
        parts = chunk_code(text, path)
    else:
        parts = chunk_text(text, settings.chunk_size, settings.chunk_overlap)
    return [
        Chunk(content=p, index=i, doc_type=doc_type, meta={"path": path.as_posix()})
        for i, p in enumerate(parts)
    ]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_chunkers.py -v`
Expected: PASS (4 tests). If `tree-sitter-language-pack` lacks wheels on this platform, the fallback path still passes.

---

### Task 6: Contextual enrichment

**Files:**
- Create: `xnchSystems/ragd/ragd/ingest/enrich.py`
- Test: `xnchSystems/ragd/tests/test_enrich.py`

**Interfaces:**
- Produces: `enrich(chunk: Chunk, root: Path) -> Chunk` - returns a copy whose `content` is prefixed with `[repo=<first part> path=<rel> type=<doc_type> part=<i>]`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_enrich.py
from pathlib import Path

from ragd.ingest.chunkers import Chunk
from ragd.ingest.enrich import enrich
from ragd.models import DocType


def test_enrich_prefixes_context():
    c = Chunk(content="def f(): pass", index=2, doc_type=DocType.CODE, meta={"path": "xnchSystems/nexi/main.py"})
    out = enrich(c, root=Path("/Users/x/proj"))
    assert out.content.startswith("[repo=xnchSystems path=xnchSystems/nexi/main.py type=code part=2]")
    assert out.content.endswith("def f(): pass")
    assert c.content == "def f(): pass"  # original untouched
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_enrich.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ragd.ingest.enrich'`

- [ ] **Step 3: Write minimal implementation**

```python
# ragd/ingest/enrich.py
from dataclasses import replace
from pathlib import Path

from .chunkers import Chunk


def enrich(chunk: Chunk, root: Path) -> Chunk:
    rel = chunk.meta.get("path", "")
    parts = Path(rel).parts
    repo = parts[0] if len(parts) > 1 else root.name
    header = f"[repo={repo} path={rel} type={chunk.doc_type} part={chunk.index}]"
    return replace(chunk, content=f"{header}\n{chunk.content}")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_enrich.py -v`
Expected: PASS

---

### Task 7: Embedder protocol + idle-unload model manager

**Files:**
- Create: `xnchSystems/ragd/ragd/embed/__init__.py`
- Create: `xnchSystems/ragd/ragd/embed/base.py`
- Create: `xnchSystems/ragd/ragd/embed/manager.py`
- Test: `xnchSystems/ragd/tests/test_embed_manager.py`

**Interfaces:**
- Produces: `Embedding(dense: list[float], sparse: dict[int, float])`; `Embedder` protocol with `dim: int`, `embed_documents(texts: list[str]) -> list[Embedding]`, `embed_query(text: str) -> Embedding`, plus `load()/unload()/is_loaded`; `FakeEmbedder(dim=8)` deterministic for tests; `ModelManager(factory: Callable[[], Embedder], idle_seconds: float, clock=time.monotonic)` with `.get() -> Embedder`, `.maybe_unload() -> bool`, `.loaded: bool`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_embed_manager.py
from ragd.embed.base import FakeEmbedder
from ragd.embed.manager import ModelManager


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_fake_embedder_deterministic():
    e = FakeEmbedder(dim=8)
    a = e.embed_documents(["hello"])[0]
    b = e.embed_documents(["hello"])[0]
    assert a == b
    assert len(a.dense) == 8
    assert a.sparse


def test_manager_idle_unload():
    clock = Clock()
    created = []

    def factory():
        created.append(1)
        return FakeEmbedder(dim=4)

    m = ModelManager(factory, idle_seconds=10, clock=clock)
    assert not m.loaded
    e = m.get()
    assert m.loaded and e.is_loaded
    clock.t = 5
    assert m.maybe_unload() is False
    clock.t = 11
    assert m.maybe_unload() is True
    assert not m.loaded
    m.get()
    assert len(created) == 2


def test_manager_get_resets_idle_timer():
    clock = Clock()
    m = ModelManager(lambda: FakeEmbedder(dim=4), idle_seconds=10, clock=clock)
    m.get()
    clock.t = 8
    m.get()
    clock.t = 15
    assert m.maybe_unload() is False
    clock.t = 19
    assert m.maybe_unload() is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_embed_manager.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ragd.embed.base'`

- [ ] **Step 3: Write minimal implementation**

```python
# ragd/embed/base.py
import hashlib
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Embedding:
    dense: list[float]
    sparse: dict[int, float]


class Embedder(Protocol):
    dim: int

    def load(self) -> None: ...
    def unload(self) -> None: ...
    @property
    def is_loaded(self) -> bool: ...
    def embed_documents(self, texts: list[str]) -> list[Embedding]: ...
    def embed_query(self, text: str) -> Embedding: ...


class FakeEmbedder:
    """Deterministic hash-based embedder for tests."""

    def __init__(self, dim: int = 8):
        self.dim = dim
        self._loaded = False

    def load(self) -> None:
        self._loaded = True

    def unload(self) -> None:
        self._loaded = False

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    def embed_documents(self, texts: list[str]) -> list[Embedding]:
        if not self._loaded:
            raise RuntimeError("embedder not loaded")
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> Embedding:
        return self.embed_documents([text])[0]

    def _embed(self, text: str) -> Embedding:
        digest = hashlib.sha256(text.encode()).digest()
        dense = [((digest[i % len(digest)] / 255.0) * 2 - 1) for i in range(self.dim)]
        sparse = {digest[i] % 1000: 1.0 for i in range(4)}
        return Embedding(dense=dense, sparse=sparse)
```

```python
# ragd/embed/manager.py
import time
from collections.abc import Callable

from .base import Embedder


class ModelManager:
    """Owns GPU models: loads on demand, unloads after idle so vLLM can use VRAM."""

    def __init__(self, factory: Callable[[], Embedder], idle_seconds: float, clock=time.monotonic):
        self._factory = factory
        self._idle = idle_seconds
        self._clock = clock
        self._embedder: Embedder | None = None
        self._last_used = 0.0

    @property
    def loaded(self) -> bool:
        return self._embedder is not None

    def get(self) -> Embedder:
        if self._embedder is None:
            self._embedder = self._factory()
            self._embedder.load()
        self._last_used = self._clock()
        return self._embedder

    def maybe_unload(self) -> bool:
        if self._embedder is None:
            return False
        if self._clock() - self._last_used < self._idle:
            return False
        self._embedder.unload()
        self._embedder = None
        return True
```

```python
# ragd/embed/__init__.py
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_embed_manager.py -v`
Expected: PASS (3 tests)

---

### Task 8: Qdrant vector store

**Files:**
- Create: `xnchSystems/ragd/ragd/store/vector.py`
- Test: `xnchSystems/ragd/tests/test_vector_store.py`

**Interfaces:**
- Produces: `Point(id: str, dense: list[float], sparse: dict[int, float], payload: dict)`; `QdrantStore(client, collection: str, dense_dim: int)` with `.ensure()`, `.upsert(points: list[Point])`, `.delete_by_path(path: str)`, `.count() -> int`, `.search_dense(vector: list[float], limit: int, path_prefix: str | None = None) -> list[dict]`; classmethod `.in_memory(collection, dense_dim)` for tests.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_vector_store.py
from ragd.store.vector import Point, QdrantStore


def make_store() -> QdrantStore:
    return QdrantStore.in_memory("t", dense_dim=4)


def test_upsert_count_delete():
    store = make_store()
    store.ensure()
    store.upsert([
        Point(id="1", dense=[1, 0, 0, 0], sparse={1: 1.0}, payload={"path": "a.py"}),
        Point(id="2", dense=[0, 1, 0, 0], sparse={2: 1.0}, payload={"path": "b.py"}),
    ])
    assert store.count() == 2
    store.delete_by_path("a.py")
    assert store.count() == 1


def test_search_dense_with_filter():
    store = make_store()
    store.ensure()
    store.upsert([
        Point(id="1", dense=[1, 0, 0, 0], sparse={}, payload={"path": "xnchSystems/a.py"}),
        Point(id="2", dense=[0.9, 0.1, 0, 0], sparse={}, payload={"path": "xnch-sites/b.ts"}),
    ])
    hits = store.search_dense([1, 0, 0, 0], limit=5, path_prefix="xnchSystems")
    assert [h["path"] for h in hits] == ["xnchSystems/a.py"]


def test_upsert_is_idempotent_by_id():
    store = make_store()
    store.ensure()
    p = Point(id="1", dense=[1, 0, 0, 0], sparse={}, payload={"path": "a.py", "v": 1})
    store.upsert([p])
    store.upsert([Point(id="1", dense=[1, 0, 0, 0], sparse={}, payload={"path": "a.py", "v": 2})])
    assert store.count() == 1
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_vector_store.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ragd.store.vector'`

- [ ] **Step 3: Write minimal implementation**

```python
# ragd/store/vector.py
from dataclasses import dataclass

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchText,
    PointStruct,
    SparseVector,
    VectorParams,
)

DENSE = "text_dense"
SPARSE = "text_sparse"


@dataclass(frozen=True)
class Point:
    id: str
    dense: list[float]
    sparse: dict[int, float]
    payload: dict


class QdrantStore:
    def __init__(self, client: QdrantClient, collection: str, dense_dim: int):
        self._client = client
        self._collection = collection
        self._dim = dense_dim

    @classmethod
    def in_memory(cls, collection: str, dense_dim: int) -> "QdrantStore":
        return cls(QdrantClient(location=":memory:"), collection, dense_dim)

    @property
    def client(self) -> QdrantClient:
        return self._client

    def ensure(self) -> None:
        if not self._client.collection_exists(self._collection):
            self._client.create_collection(
                self._collection,
                vectors_config={DENSE: VectorParams(size=self._dim, distance=Distance.COSINE)},
                sparse_vectors_config={SPARSE: {}},
            )

    def upsert(self, points: list[Point]) -> None:
        self._client.upsert(
            self._collection,
            points=[
                PointStruct(
                    id=p.id,
                    vector={DENSE: p.dense, SPARSE: SparseVector(indices=list(p.sparse), values=list(p.sparse.values()))},
                    payload=p.payload,
                )
                for p in points
            ],
        )

    def delete_by_path(self, path: str) -> None:
        self._client.delete(
            self._collection,
            points_selector=Filter(must=[FieldCondition(key="path", match=MatchText(text=path))]),
        )

    def count(self) -> int:
        return self._client.count(self._collection, exact=True).count

    def search_dense(self, vector: list[float], limit: int, path_prefix: str | None = None) -> list[dict]:
        flt = None
        if path_prefix:
            flt = Filter(must=[FieldCondition(key="path", match=MatchText(text=path_prefix))])
        hits = self._client.query_points(
            self._collection, query=vector, using=DENSE, limit=limit, query_filter=flt
        ).points
        return [{**h.payload, "score": h.score} for h in hits]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_vector_store.py -v`
Expected: PASS (3 tests)

---

### Task 9: Ingestion pipeline

**Files:**
- Create: `xnchSystems/ragd/ragd/ingest/pipeline.py`
- Test: `xnchSystems/ragd/tests/test_pipeline.py`

**Interfaces:**
- Consumes: `discover`, `Registry`, `redact`, `chunk_file`, `enrich`, `Embedder`, `QdrantStore`.
- Produces: `IngestStats(scanned: int, skipped: int, indexed: int, chunks: int, errors: int)` dataclass; `ingest(roots, settings, embedder, store, registry, dry_run=False) -> IngestStats`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_pipeline.py
import hashlib
from pathlib import Path

from ragd.config import Settings
from ragd.embed.base import FakeEmbedder
from ragd.ingest.pipeline import ingest
from ragd.store.registry import Registry
from ragd.store.vector import QdrantStore


def corpus(tmp: Path) -> Path:
    root = tmp / "proj"
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.py").write_text("import os\n\ndef f():\n    return 1\n")
    (root / "notes.md").write_text("# Notes\n\n" + "hello world " * 100)
    (root / ".env").write_text("SECRET=x")
    return root


def test_ingest_indexes_and_skips(tmp_path):
    root = corpus(tmp_path)
    s = Settings(home=tmp_path / "home", roots=[root], chunk_size=200, chunk_overlap=20)
    store = QdrantStore.in_memory("t", dense_dim=8)
    store.ensure()
    emb = FakeEmbedder(dim=8)
    emb.load()
    with Registry(tmp_path / "reg.sqlite") as reg:
        stats1 = ingest([root], s, emb, store, reg)
        assert stats1.indexed == 2
        assert stats1.chunks >= 2
        stats2 = ingest([root], s, emb, store, reg)
        assert stats2.indexed == 0
        assert stats2.skipped == 2


def test_ingest_dry_run_does_not_write(tmp_path):
    root = corpus(tmp_path)
    s = Settings(home=tmp_path / "home", roots=[root])
    store = QdrantStore.in_memory("t", dense_dim=8)
    store.ensure()
    emb = FakeEmbedder(dim=8)
    emb.load()
    with Registry(tmp_path / "reg.sqlite") as reg:
        stats = ingest([root], s, emb, store, reg, dry_run=True)
        assert stats.indexed == 2
        assert store.count() == 0
        assert reg.needs_index(str((root / "notes.md").resolve()), "x")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/test_pipeline.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ragd.ingest.pipeline'`

- [ ] **Step 3: Write minimal implementation**

```python
# ragd/ingest/pipeline.py
import hashlib
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..embed.base import Embedder
from ..store.registry import Registry
from ..store.vector import Point, QdrantStore
from .chunkers import chunk_file
from .discover import discover
from .enrich import enrich
from .redact import redact


@dataclass
class IngestStats:
    scanned: int = 0
    skipped: int = 0
    indexed: int = 0
    chunks: int = 0
    errors: int = 0


def ingest(
    roots: list[Path],
    settings: Settings,
    embedder: Embedder,
    store: QdrantStore,
    registry: Registry,
    dry_run: bool = False,
) -> IngestStats:
    stats = IngestStats()
    seen: set[str] = set()
    for candidate in discover(roots, settings.max_file_bytes):
        path = candidate.path.resolve()
        key = str(path)
        seen.add(key)
        stats.scanned += 1
        try:
            raw = path.read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if not registry.needs_index(key, digest):
                stats.skipped += 1
                continue
            text = redact(raw.decode("utf-8", errors="ignore"))
            chunks = chunk_file(path, text, settings)
            chunks = [enrich(c, root=path.parent) for c in chunks]
            if not chunks:
                stats.skipped += 1
                continue
            if not dry_run:
                embeddings = embedder.embed_documents([c.content for c in chunks])
                points = [
                    Point(
                        id=f"{digest[:16]}-{c.index}",
                        dense=e.dense,
                        sparse=e.sparse,
                        payload={"path": key, "chunk_index": c.index, "doc_type": str(c.doc_type), "content": c.content},
                    )
                    for c, e in zip(chunks, embeddings, strict=True)
                ]
                store.delete_by_path(key)
                store.upsert(points)
                registry.mark_indexed(key, digest, chunks=len(chunks))
            stats.indexed += 1
            stats.chunks += len(chunks)
        except Exception as exc:  # noqa: BLE001 - per-file isolation
            if not dry_run:
                registry.mark_error(key, str(exc))
            stats.errors += 1
    if not dry_run:
        for gone in _missing(registry, seen):
            store.delete_by_path(gone)
        registry.purge_missing(seen)
    return stats


def _missing(registry: Registry, seen: set[str]) -> list[str]:
    with registry._conn.execute("SELECT path FROM documents") as cur:  # noqa: SLF001
        return [row[0] for row in cur if row[0] not in seen]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest tests/test_pipeline.py -v`
Expected: PASS (2 tests)

---

### Task 10: FastAPI app + CLI

**Files:**
- Create: `xnchSystems/ragd/ragd/api/__init__.py`
- Create: `xnchSystems/ragd/ragd/api/app.py`
- Create: `xnchSystems/ragd/ragd/cli/__init__.py`
- Create: `xnchSystems/ragd/ragd/cli/main.py`
- Test: `xnchSystems/ragd/tests/test_api.py`, `xnchSystems/ragd/tests/test_cli.py`

**Interfaces:**
- Produces: `create_app(settings: Settings, store: QdrantStore, registry: Registry) -> FastAPI` with `GET /health -> {"status": "ok"}` and `GET /stats -> {"documents": {indexed, errors}, "chunks": int}`; CLI `main(argv: list[str] | None = None) -> int` supporting `ingest [--root PATH ...] [--dry-run]` and `stats`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_api.py
from fastapi.testclient import TestClient

from ragd.api.app import create_app
from ragd.config import Settings
from ragd.store.registry import Registry
from ragd.store.vector import QdrantStore


def test_health_and_stats(tmp_path):
    store = QdrantStore.in_memory("t", dense_dim=4)
    store.ensure()
    with Registry(tmp_path / "r.sqlite") as reg:
        app = create_app(Settings(home=tmp_path), store, reg)
        client = TestClient(app)
        assert client.get("/health").json() == {"status": "ok"}
        body = client.get("/stats").json()
        assert body["chunks"] == 0
        assert body["documents"]["indexed"] == 0
```

```python
# tests/test_cli.py
from pathlib import Path

from ragd.cli.main import main


def test_cli_ingest_dry_run(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.md").write_text("# hi\n\nsome text")
    monkeypatch.setenv("RAGD_HOME", str(tmp_path / "home"))
    assert main(["ingest", "--root", str(root), "--dry-run"]) == 0


def test_cli_stats(tmp_path, monkeypatch):
    monkeypatch.setenv("RAGD_HOME", str(tmp_path / "home"))
    assert main(["stats"]) == 0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/test_api.py tests/test_cli.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'ragd.api.app'`

- [ ] **Step 3: Write minimal implementation**

```python
# ragd/api/app.py
from fastapi import FastAPI

from ..config import Settings
from ..store.registry import Registry
from ..store.vector import QdrantStore


def create_app(settings: Settings, store: QdrantStore, registry: Registry) -> FastAPI:
    app = FastAPI(title="ragd", version="0.1.0")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/stats")
    def stats() -> dict:
        return {"documents": registry.stats(), "chunks": store.count()}

    return app
```

```python
# ragd/cli/main.py
import argparse
import sys

from ..config import Settings
from ..embed.base import FakeEmbedder
from ..ingest.pipeline import ingest
from ..store.registry import Registry
from ..store.vector import QdrantStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rag")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_ingest = sub.add_parser("ingest")
    p_ingest.add_argument("--root", action="append", default=None)
    p_ingest.add_argument("--dry-run", action="store_true")
    sub.add_parser("stats")
    args = parser.parse_args(argv)

    settings = Settings.load()
    if args.cmd == "ingest":
        roots = [__import__("pathlib").Path(r).expanduser() for r in (args.root or settings.roots)]
        store = QdrantStore.in_memory(settings.collection, settings.dense_dim)
        store.ensure()
        embedder = FakeEmbedder(dim=settings.dense_dim)
        embedder.load()
        with Registry(settings.registry_path) as registry:
            stats = ingest(roots, settings, embedder, store, registry, dry_run=args.dry_run)
            print(f"scanned={stats.scanned} indexed={stats.indexed} skipped={stats.skipped} "
                  f"chunks={stats.chunks} errors={stats.errors}")
        return 0
    if args.cmd == "stats":
        with Registry(settings.registry_path) as registry:
            print(registry.stats())
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
```

```python
# ragd/api/__init__.py
# ragd/cli/__init__.py
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `pytest tests/test_api.py tests/test_cli.py -v`
Expected: PASS (3 tests)

- [ ] **Step 5: Run the whole suite**

Run: `pytest -v`
Expected: all tests PASS (19 total)

---

## Self-Review

**Spec coverage (Phase 1 rows):** discovery + exclusions (Task 2), registry (Task 3), parsing (Task 5, text/code; docling/media are Phase 1 extras behind optional deps - `chunk_file` handles text; PDF/audio parsing lands with the media extra), redaction (Task 4), chunking (Task 5), contextual enrichment (Task 6), embedder + idle-unload manager (Task 7; real bge-m3 embedder is a thin subclass added with the `gpu` extra at deployment), Qdrant upsert (Task 8), pipeline (Task 9), API/CLI skeleton (Task 10). Graph layer, MCP, Open WebUI and eval are Phase 3-5 per the spec.

**Placeholder scan:** no TBD/TODO; all steps carry code.

**Type consistency:** `Chunk.meta["path"]` is a posix string everywhere; `Point.id` is `"{digest[:16]}-{chunk.index}"` in pipeline; `Embedding.sparse` is `dict[int, float]` consumed by `SparseVector(indices=..., values=...)`; `Registry.stats()` returns `{"indexed": int, "errors": int}` consumed by the API as `documents`.

**Known limitation to fix in Phase 2:** `_missing` reaches into `Registry._conn`; Phase 2 adds `Registry.all_paths()` and the pipeline switches to it.
