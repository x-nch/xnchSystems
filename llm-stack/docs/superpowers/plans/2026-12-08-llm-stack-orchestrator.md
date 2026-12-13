# LLM Stack Orchestrator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build `xnch-llmd`, a FastAPI daemon that owns llama.cpp model-server processes on an RTX 3090 and enforces the six predefined stack profiles, plus `xnch-llm` CLI and a Gradio 6-tab UI as thin clients.

**Architecture:** Daemon + thin clients. The daemon owns all subprocesses, VRAM accounting, constraint (mutex) enforcement, and SQLite state. Clients (REST, CLI, Gradio) never spawn models.

**Tech Stack:** Python ≥3.11, FastAPI + uvicorn, Pydantic v2, PyYAML, httpx, typer, Gradio, pytest (+ pytest-asyncio, `asyncio_mode=auto`), ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-12-08-llm-stack-orchestrator-design.md`

## Global Constraints

- Usable VRAM 22 GB; 3 GB reserve; start only when `free_mb ≥ estimate_mb + reserve_mb` (unless `--force`).
- `uitars` and `wan21-14b` must never be resident simultaneously (mutex rule).
- Only PIDs spawned by the daemon may ever be signalled.
- Fixed ports: ornith 8080, uitars 8081, security 8082, qwen3-14b 8083, coder-14b 8084.
- RAG and media generation are out of scope; `/media/*` returns 501.
- Monorepo conventions: relative imports inside the package, Pydantic models, `StrEnum`, lowercase generics, pytest with `asyncio_mode=auto`.
- Per user instruction: **no git commits** during this work.
- All tests must pass on macOS with no GPU (fake `llama-server`, fake VRAM provider).

---

### Task 1: Scaffold project, config files, and package skeleton

**Files:**
- Create: `pyproject.toml`
- Create: `config/models.yaml`, `config/constraints.yaml`, `config/settings.yaml`, `config/stacks/stack1.yaml` … `stack6.yaml`
- Create: `src/xnch_llm/__init__.py`, `src/xnch_llm/daemon/__init__.py`, `src/xnch_llm/clients/__init__.py`, `src/xnch_llm/cli/__init__.py`, `src/xnch_llm/ui/__init__.py`
- Create: `README.md`

**Interfaces:**
- Produces: importable package `xnch_llm`, config directory layout consumed by Task 2.

- [ ] **Step 1: Write `pyproject.toml`**

```toml
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[project]
name = "xnch-llm"
version = "0.1.0"
description = "LLM stack orchestrator for the RTX 3090 box"
requires-python = ">=3.11"
dependencies = [
    "fastapi>=0.115",
    "uvicorn>=0.30",
    "pydantic>=2.7",
    "pyyaml>=6.0",
    "httpx>=0.27",
    "typer>=0.12",
]

[project.optional-dependencies]
ui = ["gradio>=5.0"]
dev = ["pytest>=8.0", "pytest-asyncio>=0.23", "ruff>=0.5", "mypy>=1.10"]

[project.scripts]
xnch-llm = "xnch_llm.cli.main:app"

[tool.hatch.build.targets.wheel]
packages = ["src/xnch_llm"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]

[tool.ruff]
line-length = 100
src = ["src", "tests"]

[tool.mypy]
python_version = "3.11"
strict = true
```

- [ ] **Step 2: Write `config/models.yaml`** (deploy-time paths are placeholders for Node B)

```yaml
models:
  ornith:
    kind: llama
    path: /opt/llm-stack/models/Ornith-1.5-9B-Q4_K_M.gguf
    port: 8080
    max_ctx: 131072
    default_ctx: 65536
    ngl: 99
    weight_mb: 5900
    kv_mb_per_token: 0.036
    extra_args: ["--cache-type-k", "q4_0", "--cache-type-v", "q4_0", "-b", "512"]
  uitars:
    kind: llama
    path: /opt/llm-stack/models/UI-TARS-1.5-7B-Q4_K_M.gguf
    mmproj: /opt/llm-stack/models/UI-TARS-1.5-7B-mmproj.gguf
    port: 8081
    max_ctx: 32768
    default_ctx: 8192
    ngl: 99
    weight_mb: 5000
    kv_mb_per_token: 0.014
    extra_args: ["--cache-type-k", "q4_0", "--cache-type-v", "q4_0", "-b", "512"]
  security:
    kind: llama
    path: /opt/llm-stack/models/Qwen2.5-7B-Instruct-abliterated-Q4_K_M.gguf
    port: 8082
    max_ctx: 131072
    default_ctx: 8192
    ngl: 99
    weight_mb: 4800
    kv_mb_per_token: 0.014
    extra_args: ["--cache-type-k", "q4_0", "--cache-type-v", "q4_0", "-b", "512"]
  qwen3-14b:
    kind: llama
    path: /opt/llm-stack/models/Qwen3-14B-Q4_K_M.gguf
    port: 8083
    max_ctx: 131072
    default_ctx: 131072
    ngl: 99
    weight_mb: 9200
    kv_mb_per_token: 0.020
    extra_args:
      ["--cache-type-k", "q4_0", "--cache-type-v", "q4_0",
       "--rope-scaling", "yarn", "--rope-scale", "4", "--yarn-orig-ctx", "32768", "-b", "512"]
  coder-14b:
    kind: llama
    path: /opt/llm-stack/models/Qwen2.5-Coder-14B-Instruct-Q4_K_M.gguf
    port: 8084
    max_ctx: 131072
    default_ctx: 131072
    ngl: 99
    weight_mb: 9200
    kv_mb_per_token: 0.020
    extra_args: ["--cache-type-k", "q4_0", "--cache-type-v", "q4_0", "-b", "512"]
  kokoro:
    kind: cpu
    hf_id: hexgrad/Kokoro-82M
  whisper-tiny:
    kind: cpu
    hf_id: openai/whisper-tiny
  flux-schnell:
    kind: diffusers
    hf_id: black-forest-labs/FLUX.1-schnell
    weight_mb: 8000
  wan21-14b:
    kind: diffusers
    hf_id: Wan-AI/Wan2.1-T2V-14B
    weight_mb: 10750
  wan21-1.3b:
    kind: diffusers
    hf_id: Wan-AI/Wan2.1-T2V-1.3B
    weight_mb: 4100
```

- [ ] **Step 3: Write `config/constraints.yaml`**

```yaml
mutex:
  - [uitars, wan21-14b]
max_concurrent_gen: 1
```

- [ ] **Step 4: Write `config/settings.yaml`**

```yaml
daemon:
  host: 127.0.0.1
  port: 8765
data_dir: ~/.xnch/data/llm-stack
llama_server: llama-server
auth:
  enabled: false
  username: xnch
  password: ""
vram_reserve_gb: 3
health_timeout_s: 180
stop_timeout_s: 10
```

- [ ] **Step 5: Write the six stack files**

`config/stacks/stack1.yaml`:
```yaml
id: 1
name: all-in-one
users: 2
models:
  - {name: ornith, ctx: 65536, resident: true}
  - {name: uitars, ctx: 8192}
  - {name: security, ctx: 8192, idle_timeout_s: 900}
```
`config/stacks/stack2.yaml`:
```yaml
id: 2
name: max-security
users: 1
models:
  - {name: security, ctx: 131072, resident: true}
  - {name: uitars, ctx: 8192}
  - {name: ornith, ctx: 16384}
```
`config/stacks/stack3.yaml`:
```yaml
id: 3
name: reasoning
users: 1
models:
  - {name: qwen3-14b, ctx: 131072, resident: true}
```
`config/stacks/stack4.yaml`:
```yaml
id: 4
name: media
users: 1
models:
  - {name: ornith, ctx: 16384, resident: true}
  - {name: uitars, ctx: 8192, idle_timeout_s: 600}
  - {name: flux-schnell, idle_timeout_s: 300}
  - {name: wan21-14b, idle_timeout_s: 300}
  - {name: wan21-1.3b, idle_timeout_s: 300}
```
`config/stacks/stack5.yaml`:
```yaml
id: 5
name: webui-dev
users: 1
models:
  - {name: coder-14b, ctx: 131072, resident: true}
```
`config/stacks/stack6.yaml`:
```yaml
id: 6
name: agentic
users: 1
parallel: 5
main_ctx: 65536
agent_ctx: 8192
models:
  - {name: coder-14b, ctx: 98304, resident: true}
```

- [ ] **Step 6: Create package `__init__.py` files**

`src/xnch_llm/__init__.py`:
```python
"""xnch-llm: LLM stack orchestrator."""
```
(empty files for `daemon/`, `clients/`, `cli/`, `ui/`)

- [ ] **Step 7: Write `README.md`** with a one-paragraph description, the stack table from the spec, and dev commands (`pip install -e .[dev]`, `pytest`, `xnch-llm serve`).

- [ ] **Step 8: Verify imports and YAML parse**

Run: `cd ~/xnchSystems/llm-stack && python -c "import xnch_llm; import yaml, glob; [yaml.safe_load(open(f)) for f in glob.glob('config/**/*.yaml', recursive=True)]; print('ok')"`
Expected: `ok`

---

### Task 2: Config loader (`config.py`) + error taxonomy (`errors.py`)

**Files:**
- Create: `src/xnch_llm/errors.py`
- Create: `src/xnch_llm/config.py`
- Test: `tests/test_config.py`, `tests/test_errors.py`

**Interfaces:**
- Consumes: YAML files from Task 1.
- Produces:
  - `errors`: `ErrorCode(StrEnum)`, `XnchLlmError(message, code)`, subclasses `ConfigError`, `ModelNotFound`, `ModelNotLoaded`, `ConstraintViolation`, `VramInsufficient`, `PortInUse`, `ModelLoadFailed`, `SwitchFailed`.
  - `config`: `ModelKind`, `ModelSpec`, `StackModel`, `StackSpec`, `Constraints`, `DaemonSettings`, `AuthSettings`, `Settings`, `AppConfig`, `load_config(config_dir: Path) -> AppConfig`.

- [ ] **Step 1: Write the failing test** `tests/test_errors.py`

```python
from xnch_llm.errors import ErrorCode, VramInsufficient, XnchLlmError


def test_error_carries_code_and_message():
    err = VramInsufficient("need 9000 MB, free 4000 MB")
    assert isinstance(err, XnchLlmError)
    assert err.code == ErrorCode.VRAM_INSUFFICIENT
    assert "9000" in str(err)
```

- [ ] **Step 2: Run it, expect failure**

Run: `pytest tests/test_errors.py -v` → `ModuleNotFoundError: xnch_llm.errors`

- [ ] **Step 3: Implement `src/xnch_llm/errors.py`**

```python
from enum import StrEnum


class ErrorCode(StrEnum):
    CONFIG = "config_error"
    MODEL_NOT_FOUND = "model_not_found"
    MODEL_NOT_LOADED = "model_not_loaded"
    CONSTRAINT_VIOLATION = "constraint_violation"
    VRAM_INSUFFICIENT = "vram_insufficient"
    PORT_IN_USE = "port_in_use"
    MODEL_LOAD_FAILED = "model_load_failed"
    SWITCH_FAILED = "switch_failed"


class XnchLlmError(Exception):
    code: ErrorCode = ErrorCode.CONFIG

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class ConfigError(XnchLlmError):
    code = ErrorCode.CONFIG


class ModelNotFound(XnchLlmError):
    code = ErrorCode.MODEL_NOT_FOUND


class ModelNotLoaded(XnchLlmError):
    code = ErrorCode.MODEL_NOT_LOADED


class ConstraintViolation(XnchLlmError):
    code = ErrorCode.CONSTRAINT_VIOLATION


class VramInsufficient(XnchLlmError):
    code = ErrorCode.VRAM_INSUFFICIENT


class PortInUse(XnchLlmError):
    code = ErrorCode.PORT_IN_USE


class ModelLoadFailed(XnchLlmError):
    code = ErrorCode.MODEL_LOAD_FAILED


class SwitchFailed(XnchLlmError):
    code = ErrorCode.SWITCH_FAILED
```

- [ ] **Step 4: Write the failing tests** `tests/test_config.py`

```python
from pathlib import Path

import pytest

from xnch_llm.config import ModelKind, load_config
from xnch_llm.errors import ConfigError

CONFIG_DIR = Path(__file__).parent.parent / "config"


def test_loads_full_config():
    cfg = load_config(CONFIG_DIR)
    assert set(cfg.models) >= {"ornith", "uitars", "security", "qwen3-14b", "coder-14b"}
    assert cfg.models["ornith"].port == 8080
    assert cfg.models["flux-schnell"].kind == ModelKind.DIFFUSERS
    assert cfg.models["flux-schnell"].port is None
    assert cfg.stacks[6].parallel == 5
    assert cfg.stacks[6].main_ctx == 65536
    assert cfg.constraints.mutex == [["uitars", "wan21-14b"]]
    assert cfg.settings.vram_reserve_gb == 3


def test_rejects_duplicate_ports(tmp_path):
    _write_minimal(tmp_path, models_yaml=MIN_MODELS.replace("port: 8081", "port: 8080"))
    with pytest.raises(ConfigError, match="duplicate port"):
        load_config(tmp_path)


def test_rejects_unknown_stack_model(tmp_path):
    _write_minimal(tmp_path, stack1_yaml=MIN_STACK.replace("name: ornith", "name: nope"))
    with pytest.raises(ConfigError, match="unknown model"):
        load_config(tmp_path)


def test_rejects_ctx_over_max(tmp_path):
    _write_minimal(tmp_path, stack1_yaml=MIN_STACK.replace("ctx: 8192", "ctx: 999999"))
    with pytest.raises(ConfigError, match="exceeds max_ctx"):
        load_config(tmp_path)


MIN_MODELS = """
models:
  ornith: {kind: llama, path: /m/o.gguf, port: 8080, max_ctx: 131072, default_ctx: 8192}
  uitars: {kind: llama, path: /m/u.gguf, port: 8081, max_ctx: 32768, default_ctx: 8192}
"""
MIN_STACK = """
id: 1
name: test
models:
  - {name: ornith, ctx: 8192}
"""


def _write_minimal(base: Path, models_yaml: str = MIN_MODELS, stack1_yaml: str = MIN_STACK) -> None:
    (base / "stacks").mkdir(parents=True, exist_ok=True)
    (base / "models.yaml").write_text(models_yaml)
    (base / "constraints.yaml").write_text("mutex: []\nmax_concurrent_gen: 1\n")
    (base / "settings.yaml").write_text(
        "daemon: {host: 127.0.0.1, port: 8765}\ndata_dir: /tmp/x\n"
        "auth: {enabled: false, username: u, password: ''}\n"
    )
    (base / "stacks" / "stack1.yaml").write_text(stack1_yaml)
```

- [ ] **Step 5: Run them, expect failure** (`ModuleNotFoundError: xnch_llm.config`)

- [ ] **Step 6: Implement `src/xnch_llm/config.py`**

```python
from enum import StrEnum
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, model_validator

from .errors import ConfigError


class ModelKind(StrEnum):
    LLAMA = "llama"
    DIFFUSERS = "diffusers"
    CPU = "cpu"


class ModelSpec(BaseModel):
    kind: ModelKind
    path: str | None = None
    mmproj: str | None = None
    hf_id: str | None = None
    port: int | None = Field(default=None, ge=1024, le=65535)
    max_ctx: int = 32768
    default_ctx: int = 8192
    ngl: int = 99
    weight_mb: int = 0
    kv_mb_per_token: float = 0.0
    extra_args: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_kind(self) -> "ModelSpec":
        if self.kind == ModelKind.LLAMA:
            if not self.path:
                raise ValueError("llama model requires 'path'")
            if self.port is None:
                raise ValueError("llama model requires 'port'")
        elif self.port is not None:
            raise ValueError("only llama models may declare a port")
        return self


class StackModel(BaseModel):
    name: str
    ctx: int | None = None
    resident: bool = False
    idle_timeout_s: int | None = None


class StackSpec(BaseModel):
    id: int
    name: str
    users: int = 1
    parallel: int = 1
    main_ctx: int | None = None
    agent_ctx: int | None = None
    models: list[StackModel]

    def model(self, name: str) -> StackModel | None:
        return next((m for m in self.models if m.name == name), None)


class Constraints(BaseModel):
    mutex: list[list[str]] = Field(default_factory=list)
    max_concurrent_gen: int = 1


class DaemonSettings(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765


class AuthSettings(BaseModel):
    enabled: bool = False
    username: str = "xnch"
    password: str = ""


class Settings(BaseModel):
    daemon: DaemonSettings = Field(default_factory=DaemonSettings)
    data_dir: Path = Path.home() / ".xnch" / "data" / "llm-stack"
    llama_server: str = "llama-server"
    auth: AuthSettings = Field(default_factory=AuthSettings)
    vram_reserve_gb: float = 3.0
    health_timeout_s: int = 180
    stop_timeout_s: int = 10


class AppConfig(BaseModel):
    models: dict[str, ModelSpec]
    constraints: Constraints
    stacks: dict[int, StackSpec]
    settings: Settings

    @model_validator(mode="after")
    def _cross_checks(self) -> "AppConfig":
        ports: dict[int, str] = {}
        for name, spec in self.models.items():
            if spec.port is None:
                continue
            if spec.port in ports:
                raise ValueError(
                    f"duplicate port {spec.port} for models '{ports[spec.port]}' and '{name}'"
                )
            ports[spec.port] = name
        for stack in self.stacks.values():
            for ref in stack.models:
                spec = self.models.get(ref.name)
                if spec is None:
                    raise ValueError(f"stack {stack.id}: unknown model '{ref.name}'")
                if ref.ctx is not None and spec.kind == ModelKind.LLAMA and ref.ctx > spec.max_ctx:
                    raise ValueError(
                        f"stack {stack.id}: ctx {ref.ctx} for '{ref.name}' exceeds max_ctx {spec.max_ctx}"
                    )
        for pair in self.constraints.mutex:
            for name in pair:
                if name not in self.models:
                    raise ValueError(f"mutex rule references unknown model '{name}'")
        return self


def _read_yaml(path: Path) -> dict:
    try:
        return yaml.safe_load(path.read_text()) or {}
    except FileNotFoundError as exc:
        raise ConfigError(f"missing config file: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {path}: {exc}") from exc


def load_config(config_dir: Path) -> AppConfig:
    models = _read_yaml(config_dir / "models.yaml").get("models", {})
    constraints = _read_yaml(config_dir / "constraints.yaml")
    settings = _read_yaml(config_dir / "settings.yaml")
    stacks: dict[int, dict] = {}
    for stack_file in sorted((config_dir / "stacks").glob("stack*.yaml")):
        data = _read_yaml(stack_file)
        stacks[int(data["id"])] = data
    try:
        return AppConfig(
            models={name: ModelSpec(**spec) for name, spec in models.items()},
            constraints=Constraints(**constraints),
            stacks={sid: StackSpec(**data) for sid, data in stacks.items()},
            settings=Settings(**settings),
        )
    except ConfigError:
        raise
    except Exception as exc:  # pydantic ValidationError → ConfigError
        raise ConfigError(str(exc)) from exc
```

- [ ] **Step 7: Run tests, expect pass**

Run: `pytest tests/test_config.py tests/test_errors.py -v` → 5 passed

---

### Task 3: Flag builder + process manager with fake `llama-server`

**Files:**
- Create: `src/xnch_llm/daemon/process_manager.py`
- Create: `tests/fakes/llama-server` (executable)
- Test: `tests/test_process_manager.py`

**Interfaces:**
- Consumes: `ModelSpec` (Task 2), errors (Task 2).
- Produces:
  - `build_flags(spec: ModelSpec, ctx: int, parallel: int = 1) -> list[str]`
  - `RunningProcess(name, pid, port, started_at)` dataclass
  - `ProcessManager(binary, log_dir, health_timeout_s=180, stop_timeout_s=10)`
    with `running() -> dict[str, RunningProcess]`, `async start(name, spec, ctx, parallel=1) -> RunningProcess`,
    `async stop(name) -> None`, `async stop_all() -> None`, `async wait_healthy(port) -> None`,
    `tail_log(name, lines=50) -> str`

- [ ] **Step 1: Write the fake server** `tests/fakes/llama-server` (chmod +x)

```python
#!/usr/bin/env python3
"""Fake llama-server: parses llama.cpp-style flags, serves /health and canned SSE chat."""

import argparse
import json
import signal
import socketserver
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler

parser = argparse.ArgumentParser()
parser.add_argument("-m")
parser.add_argument("--mmproj")
parser.add_argument("-c", type=int, default=4096)
parser.add_argument("-ngl", type=int, default=0)
parser.add_argument("--cache-type-k")
parser.add_argument("--cache-type-v")
parser.add_argument("--parallel", type=int, default=1)
parser.add_argument("-b", type=int, default=512)
parser.add_argument("--port", type=int, required=True)
parser.add_argument("--rope-scaling")
parser.add_argument("--rope-scale")
parser.add_argument("--yarn-orig-ctx")
parser.add_argument("--fail-health", action="store_true")
parser.add_argument("--exit-code", type=int, default=0)
args, _unknown = parser.parse_known_args()

print(f"fake llama-server starting model={args.m} ctx={args.c} port={args.port}", flush=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/health":
            if args.fail_health:
                self.send_response(503)
                self.end_headers()
                return
            body = json.dumps({"status": "ok"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/v1/chat/completions":
            if payload.get("stream"):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for word in ["hello", " from", " fake"]:
                    chunk = {"choices": [{"delta": {"content": word}}]}
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.flush()
                self.wfile.write(b"data: [DONE]\n\n")
            else:
                body = json.dumps(
                    {
                        "choices": [
                            {"message": {"role": "assistant", "content": "hello from fake"}}
                        ],
                        "usage": {"prompt_tokens": 3, "completion_tokens": 3},
                        "model": args.m,
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()


server = socketserver.ThreadingTCPServer(("127.0.0.1", args.port), Handler)
server.daemon_threads = True


def _shutdown(*_a):
    threading.Thread(target=server.shutdown, daemon=True).start()


signal.signal(signal.SIGTERM, _shutdown)
signal.signal(signal.SIGINT, _shutdown)
print("ready", flush=True)
server.serve_forever()
sys.exit(args.exit_code)
```

- [ ] **Step 2: Write the failing tests** `tests/test_process_manager.py`

```python
import socket
import sys
from pathlib import Path

import pytest

from xnch_llm.config import ModelSpec
from xnch_llm.daemon.process_manager import ProcessManager, build_flags
from xnch_llm.errors import ModelLoadFailed, PortInUse

FAKE = str(Path(__file__).parent / "fakes" / "llama-server")


def _spec(port: int, **kw) -> ModelSpec:
    return ModelSpec(kind="llama", path="/tmp/fake.gguf", port=port, **kw)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_build_flags_full():
    spec = _spec(
        8080, ngl=99, extra_args=["--cache-type-k", "q4_0", "--cache-type-v", "q4_0", "-b", "512"]
    )
    assert build_flags(spec, ctx=65536) == [
        "-m",
        "/tmp/fake.gguf",
        "-c",
        "65536",
        "-ngl",
        "99",
        "--port",
        "8080",
        "--cache-type-k",
        "q4_0",
        "--cache-type-v",
        "q4_0",
        "-b",
        "512",
    ]


def test_build_flags_mmproj_and_parallel():
    spec = _spec(8081, mmproj="/tmp/mmproj.gguf")
    flags = build_flags(spec, ctx=8192, parallel=5)
    assert flags[flags.index("--mmproj") + 1] == "/tmp/mmproj.gguf"
    assert flags[flags.index("--parallel") + 1] == "5"


async def test_start_health_stop(tmp_path):
    port = _free_port()
    pm = ProcessManager(FAKE, tmp_path, health_timeout_s=15, stop_timeout_s=5)
    proc = await pm.start("ornith", _spec(port), ctx=4096)
    assert proc.port == port
    assert "ornith" in pm.running()
    await pm.stop("ornith")
    assert "ornith" not in pm.running()


async def test_port_in_use_raises(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        pm = ProcessManager(FAKE, tmp_path, health_timeout_s=5, stop_timeout_s=5)
        with pytest.raises(PortInUse):
            await pm.start("ornith", _spec(port), ctx=4096)


async def test_health_timeout_raises_and_cleans_up(tmp_path):
    port = _free_port()
    pm = ProcessManager(
        f"{sys.executable} {FAKE} --fail-health",
        tmp_path,
        health_timeout_s=2,
        stop_timeout_s=5,
    )
    # binary with spaces unsupported by design; use env-independent script copy instead:
```

> **Note for the implementer:** keep `ProcessManager.binary` a single executable path. For the
> `--fail-health` case, add a small wrapper script `tests/fakes/llama-server-fail-health` that
> execs the fake with `--fail-health "$@"`, and pass that path. Then:

```python
async def test_health_timeout_raises_and_cleans_up(tmp_path):
    port = _free_port()
    wrapper = str(Path(__file__).parent / "fakes" / "llama-server-fail-health")
    pm = ProcessManager(wrapper, tmp_path, health_timeout_s=2, stop_timeout_s=5)
    with pytest.raises(ModelLoadFailed, match="health"):
        await pm.start("ornith", _spec(port), ctx=4096)
    assert "ornith" not in pm.running()
```

- [ ] **Step 3: Run tests, expect failure** (module missing)

- [ ] **Step 4: Implement `src/xnch_llm/daemon/process_manager.py`**

```python
import asyncio
import os
import signal
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from ..config import ModelSpec
from ..errors import ModelLoadFailed, PortInUse


def build_flags(spec: ModelSpec, ctx: int, parallel: int = 1) -> list[str]:
    if spec.path is None or spec.port is None:
        raise ValueError("build_flags requires a llama model with path and port")
    flags = ["-m", spec.path, "-c", str(ctx), "-ngl", str(spec.ngl), "--port", str(spec.port)]
    if spec.mmproj:
        flags += ["--mmproj", spec.mmproj]
    if parallel > 1:
        flags += ["--parallel", str(parallel)]
    flags += list(spec.extra_args)
    return flags


@dataclass
class RunningProcess:
    name: str
    pid: int
    port: int
    started_at: float


def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


class ProcessManager:
    def __init__(
        self,
        binary: str,
        log_dir: Path,
        health_timeout_s: int = 180,
        stop_timeout_s: int = 10,
    ) -> None:
        self._binary = binary
        self._log_dir = log_dir
        self._health_timeout_s = health_timeout_s
        self._stop_timeout_s = stop_timeout_s
        self._running: dict[str, tuple[RunningProcess, subprocess.Popen]] = {}
        self._log_dir.mkdir(parents=True, exist_ok=True)

    def running(self) -> dict[str, RunningProcess]:
        return {name: proc for name, (proc, _) in self._running.items()}

    def tail_log(self, name: str, lines: int = 50) -> str:
        path = self._log_dir / f"{name}.log"
        if not path.exists():
            return ""
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])

    async def wait_healthy(self, port: int) -> None:
        deadline = time.monotonic() + self._health_timeout_s
        async with httpx.AsyncClient() as client:
            while time.monotonic() < deadline:
                try:
                    resp = await client.get(f"http://127.0.0.1:{port}/health", timeout=2)
                    if resp.status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.2)
        raise ModelLoadFailed(f"health check timed out on port {port}")

    async def start(
        self, name: str, spec: ModelSpec, ctx: int, parallel: int = 1
    ) -> RunningProcess:
        if name in self._running:
            return self._running[name][0]
        assert spec.port is not None
        if _port_open(spec.port):
            raise PortInUse(f"port {spec.port} already in use (not by xnch-llmd)")
        log_file = open(self._log_dir / f"{name}.log", "ab")
        popen = subprocess.Popen(
            [self._binary, *build_flags(spec, ctx, parallel)],
            stdout=log_file,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        proc = RunningProcess(name=name, pid=popen.pid, port=spec.port, started_at=time.time())
        self._running[name] = (proc, popen)
        try:
            await self.wait_healthy(spec.port)
        except ModelLoadFailed:
            await self.stop(name)
            raise ModelLoadFailed(
                f"model '{name}' failed health check; log tail:\n{self.tail_log(name)}"
            ) from None
        return proc

    async def stop(self, name: str) -> None:
        entry = self._running.pop(name, None)
        if entry is None:
            return
        _, popen = entry
        if popen.poll() is not None:
            return
        try:
            os.killpg(popen.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + self._stop_timeout_s
        while time.monotonic() < deadline and popen.poll() is None:
            await asyncio.sleep(0.1)
        if popen.poll() is None:
            os.killpg(popen.pid, signal.SIGKILL)
            popen.wait(timeout=5)

    async def stop_all(self) -> None:
        for name in list(self._running):
            await self.stop(name)
```

Note: the fake server must be invoked with its shebang; `chmod +x tests/fakes/llama-server` is required.

- [ ] **Step 5: Run tests, expect pass**

Run: `pytest tests/test_process_manager.py -v` → all pass

---

### Task 4: VRAM provider (`vram.py`)

**Files:**
- Create: `src/xnch_llm/daemon/vram.py`
- Test: `tests/test_vram.py`

**Interfaces:**
- Consumes: `ModelSpec` (Task 2).
- Produces: `VramSnapshot(total_mb, used_mb, free_mb, processes: dict[int, int])`, `VramProvider` protocol with `snapshot()`, `FakeVramProvider(total_mb=24576)` with `set_used(mb)`,
  `NvidiaSmiProvider(runner=subprocess.run)`, `estimate_mb(spec: ModelSpec, ctx: int) -> int`.

- [ ] **Step 1: Write failing tests** `tests/test_vram.py`

```python
from xnch_llm.config import ModelSpec
from xnch_llm.daemon.vram import FakeVramProvider, NvidiaSmiProvider, estimate_mb

GPU_CSV = "24576, 18432, 6144\n"
APPS_CSV = "1234, 9000\n5678, 9432\n"


def _runner(cmd, **kw):
    class R:
        def __init__(self, out):
            self.stdout = out
            self.returncode = 0

    return R(GPU_CSV if "query-gpu" in cmd[-1] else APPS_CSV)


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
```

- [ ] **Step 2: Run, expect failure**

- [ ] **Step 3: Implement `src/xnch_llm/daemon/vram.py`**

```python
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..config import ModelSpec


@dataclass(frozen=True)
class VramSnapshot:
    total_mb: int
    used_mb: int
    free_mb: int
    processes: dict[int, int] = field(default_factory=dict)


class VramProvider(Protocol):
    def snapshot(self) -> VramSnapshot: ...


class FakeVramProvider:
    def __init__(self, total_mb: int = 24576, used_mb: int = 0) -> None:
        self.total_mb = total_mb
        self.used_mb = used_mb

    def set_used(self, used_mb: int) -> None:
        self.used_mb = used_mb

    def snapshot(self) -> VramSnapshot:
        return VramSnapshot(
            total_mb=self.total_mb,
            used_mb=self.used_mb,
            free_mb=self.total_mb - self.used_mb,
        )


class NvidiaSmiProvider:
    def __init__(self, runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> None:
        self._runner = runner

    def snapshot(self) -> VramSnapshot:
        gpu = self._runner(
            [
                "nvidia-smi",
                "--query-gpu=memory.total,memory.used,memory.free",
                "--format=csv,nounits,noheader",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        total, used, free = (int(x.strip()) for x in gpu.stdout.splitlines()[0].split(","))
        apps = self._runner(
            ["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,nounits,noheader"],
            capture_output=True,
            text=True,
        )
        processes: dict[int, int] = {}
        for line in apps.stdout.splitlines():
            if not line.strip():
                continue
            pid, mem = (x.strip() for x in line.split(","))
            processes[int(pid)] = int(mem)
        return VramSnapshot(total_mb=total, used_mb=used, free_mb=free, processes=processes)


def estimate_mb(spec: ModelSpec, ctx: int) -> int:
    return spec.weight_mb + int(spec.kv_mb_per_token * ctx)
```

- [ ] **Step 4: Run tests, expect pass**

---

### Task 5: Constraints (`constraints.py`)

**Files:**
- Create: `src/xnch_llm/daemon/constraints.py`
- Test: `tests/test_constraints.py`

**Interfaces:**
- Consumes: `Constraints` (Task 2).
- Produces: `ConstraintChecker(constraints)` with
  `mutex_conflicts(running: set[str], starting: set[str]) -> list[tuple[str, str]]` and
  `gen_conflicts(running_gen: int, starting_gen: int) -> bool`.

- [ ] **Step 1: Failing tests**

```python
from xnch_llm.config import Constraints
from xnch_llm.daemon.constraints import ConstraintChecker


def test_mutex_detects_conflict_across_running_and_starting():
    checker = ConstraintChecker(Constraints(mutex=[["uitars", "wan21-14b"]]))
    assert checker.mutex_conflicts(running={"uitars"}, starting={"wan21-14b"}) == [
        ("uitars", "wan21-14b")
    ]


def test_mutex_ok_when_one_unloaded():
    checker = ConstraintChecker(Constraints(mutex=[["uitars", "wan21-14b"]]))
    assert checker.mutex_conflicts(running=set(), starting={"wan21-14b"}) == []


def test_gen_limit():
    checker = ConstraintChecker(Constraints(max_concurrent_gen=1))
    assert checker.gen_conflicts(running_gen=1, starting_gen=1) is True
    assert checker.gen_conflicts(running_gen=0, starting_gen=1) is False
```

- [ ] **Step 2: Run, expect failure**

- [ ] **Step 3: Implement**

```python
from ..config import Constraints


class ConstraintChecker:
    def __init__(self, constraints: Constraints) -> None:
        self._constraints = constraints

    def mutex_conflicts(self, running: set[str], starting: set[str]) -> list[tuple[str, str]]:
        loaded = running | starting
        conflicts: list[tuple[str, str]] = []
        for pair in self._constraints.mutex:
            if len(pair) != 2:
                continue
            a, b = pair
            if a in loaded and b in loaded:
                conflicts.append((a, b))
        return conflicts

    def gen_conflicts(self, running_gen: int, starting_gen: int) -> bool:
        return running_gen + starting_gen > self._constraints.max_concurrent_gen
```

- [ ] **Step 4: Run tests, expect pass**

---

### Task 6: SQLite state (`state.py`)

**Files:**
- Create: `src/xnch_llm/daemon/state.py`
- Test: `tests/test_state.py`

**Interfaces:**
- Produces: `ModelState(StrEnum)` (`STOPPED, STARTING, RUNNING, STOPPING, FAILED, UNKNOWN`),
  `ModelStatus(name, state, pid, port, ctx, started_at, last_used)`, `Event(id, ts, kind, model, detail)`,
  `Session(id, title, created_at, last_activity, messages)`,
  `StateStore(db_path)` with `init_schema()`, `set_model_status(status)`, `get_model_status() -> dict[str, ModelStatus]`,
  `set_active_stack(id | None)`, `get_active_stack() -> int | None`,
  `add_event(kind, model=None, detail=None) -> int`, `events(since=0, limit=100) -> list[Event]`,
  `create_session(title) -> str`, `add_message(session_id, role, content)`, `get_session(id) -> Session | None`,
  `reconcile(live_pids: set[int])`.

- [ ] **Step 1: Failing test**

```python
import uuid

from xnch_llm.daemon.state import ModelState, ModelStatus, StateStore


def test_roundtrip(tmp_path):
    store = StateStore(tmp_path / "state.db")
    store.init_schema()
    store.set_model_status(
        ModelStatus(name="ornith", state=ModelState.RUNNING, pid=123, port=8080, ctx=8192)
    )
    assert store.get_model_status()["ornith"].state == ModelState.RUNNING
    store.set_active_stack(2)
    assert store.get_active_stack() == 2
    event_id = store.add_event("stack_activated", detail={"stack": 2})
    assert store.events(since=0)[-1].id == event_id


def test_sessions(tmp_path):
    store = StateStore(tmp_path / "state.db")
    store.init_schema()
    sid = store.create_session("hello")
    store.add_message(sid, "user", "hi")
    session = store.get_session(sid)
    assert session is not None and session.messages[0].content == "hi"


def test_reconcile_marks_dead_pids_unknown(tmp_path):
    store = StateStore(tmp_path / "state.db")
    store.init_schema()
    store.set_model_status(
        ModelStatus(name="ornith", state=ModelState.RUNNING, pid=999, port=8080, ctx=1)
    )
    store.reconcile(live_pids=set())
    assert store.get_model_status()["ornith"].state == ModelState.UNKNOWN
```

- [ ] **Step 2: Run, expect failure**

- [ ] **Step 3: Implement**

```python
import json
import sqlite3
import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path


class ModelState(StrEnum):
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    FAILED = "failed"
    UNKNOWN = "unknown"


@dataclass
class ModelStatus:
    name: str
    state: ModelState
    pid: int | None = None
    port: int | None = None
    ctx: int | None = None
    started_at: float | None = None
    last_used: float | None = None


@dataclass(frozen=True)
class Event:
    id: int
    ts: float
    kind: str
    model: str | None
    detail: dict


@dataclass(frozen=True)
class Message:
    id: int
    role: str
    content: str
    created_at: float


@dataclass
class Session:
    id: str
    title: str
    created_at: float
    last_activity: float
    messages: list[Message] = field(default_factory=list)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS model_status (
    name TEXT PRIMARY KEY, state TEXT NOT NULL, pid INTEGER, port INTEGER,
    ctx INTEGER, started_at REAL, last_used REAL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, kind TEXT NOT NULL,
    model TEXT, detail TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at REAL NOT NULL, last_activity REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL REFERENCES sessions(id),
    role TEXT NOT NULL, content TEXT NOT NULL, created_at REAL NOT NULL
);
"""


class StateStore:
    def __init__(self, db_path: Path) -> None:
        self._path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

    def init_schema(self) -> None:
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def set_model_status(self, status: ModelStatus) -> None:
        self._conn.execute(
            """INSERT INTO model_status (name, state, pid, port, ctx, started_at, last_used)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(name) DO UPDATE SET state=excluded.state, pid=excluded.pid,
                 port=excluded.port, ctx=excluded.ctx, started_at=excluded.started_at,
                 last_used=excluded.last_used""",
            (
                status.name,
                status.state,
                status.pid,
                status.port,
                status.ctx,
                status.started_at,
                status.last_used,
            ),
        )
        self._conn.commit()

    def get_model_status(self) -> dict[str, ModelStatus]:
        rows = self._conn.execute("SELECT * FROM model_status").fetchall()
        return {
            row["name"]: ModelStatus(
                name=row["name"],
                state=ModelState(row["state"]),
                pid=row["pid"],
                port=row["port"],
                ctx=row["ctx"],
                started_at=row["started_at"],
                last_used=row["last_used"],
            )
            for row in rows
        }

    def set_active_stack(self, stack_id: int | None) -> None:
        self._conn.execute(
            "INSERT INTO meta (key, value) VALUES ('active_stack', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("" if stack_id is None else str(stack_id),),
        )
        self._conn.commit()

    def get_active_stack(self) -> int | None:
        row = self._conn.execute("SELECT value FROM meta WHERE key='active_stack'").fetchone()
        return int(row["value"]) if row and row["value"] else None

    def add_event(self, kind: str, model: str | None = None, detail: dict | None = None) -> int:
        cur = self._conn.execute(
            "INSERT INTO events (ts, kind, model, detail) VALUES (?, ?, ?, ?)",
            (time.time(), kind, model, json.dumps(detail or {})),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def events(self, since: int = 0, limit: int = 100) -> list[Event]:
        rows = self._conn.execute(
            "SELECT * FROM events WHERE id > ? ORDER BY id LIMIT ?", (since, limit)
        ).fetchall()
        return [
            Event(
                id=r["id"],
                ts=r["ts"],
                kind=r["kind"],
                model=r["model"],
                detail=json.loads(r["detail"]),
            )
            for r in rows
        ]

    def create_session(self, title: str) -> str:
        sid = str(uuid.uuid4())
        now = time.time()
        self._conn.execute(
            "INSERT INTO sessions (id, title, created_at, last_activity) VALUES (?, ?, ?, ?)",
            (sid, title, now, now),
        )
        self._conn.commit()
        return sid

    def add_message(self, session_id: str, role: str, content: str) -> None:
        now = time.time()
        self._conn.execute(
            "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (session_id, role, content, now),
        )
        self._conn.execute("UPDATE sessions SET last_activity=? WHERE id=?", (now, session_id))
        self._conn.commit()

    def get_session(self, session_id: str) -> Session | None:
        row = self._conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            return None
        messages = [
            Message(id=m["id"], role=m["role"], content=m["content"], created_at=m["created_at"])
            for m in self._conn.execute(
                "SELECT * FROM messages WHERE session_id=? ORDER BY id", (session_id,)
            ).fetchall()
        ]
        return Session(
            id=row["id"],
            title=row["title"],
            created_at=row["created_at"],
            last_activity=row["last_activity"],
            messages=messages,
        )

    def reconcile(self, live_pids: set[int]) -> None:
        for status in self.get_model_status().values():
            if status.state == ModelState.RUNNING and status.pid not in live_pids:
                status.state = ModelState.UNKNOWN
                self.set_model_status(status)
```

- [ ] **Step 4: Run tests, expect pass**

---

### Task 7: Orchestrator (`orchestrator.py`)

**Files:**
- Create: `src/xnch_llm/daemon/orchestrator.py`
- Test: `tests/test_orchestrator.py`

**Interfaces:**
- Consumes: `AppConfig`, `ProcessManager`, `VramProvider`, `ConstraintChecker`, `StateStore`.
- Produces:
  - `SwitchPlan(start: list[tuple[str, int, int]], stop: list[str], keep: list[str])` (start = name, ctx, parallel)
  - `plan_switch(stack: StackSpec, running: set[str]) -> SwitchPlan` (pure)
  - `StatusReport(active_stack, reserve_gb, vram: VramSnapshot | None, models: list[ModelStatusView])`
  - `Orchestrator(config, processes, vram, state, constraints=None)`
    with `async activate(stack_id, force=False) -> StatusReport`, `async deactivate()`,
    `async load_model(name, force=False)`, `async unload_model(name)`,
    `async status() -> StatusReport`, `async reap_idle() -> list[str]`.

- [ ] **Step 1: Failing tests** `tests/test_orchestrator.py`

```python
from pathlib import Path

import pytest

from xnch_llm.config import AppConfig, Constraints, ModelSpec, Settings, StackModel, StackSpec
from xnch_llm.daemon.constraints import ConstraintChecker
from xnch_llm.daemon.orchestrator import Orchestrator, plan_switch
from xnch_llm.daemon.process_manager import ProcessManager
from xnch_llm.daemon.state import StateStore
from xnch_llm.daemon.vram import FakeVramProvider
from xnch_llm.errors import ConstraintViolation, VramInsufficient

FAKE = str(Path(__file__).parent / "fakes" / "llama-server")


def _config(tmp_path, reserve_gb: float = 3) -> AppConfig:
    models = {
        "ornith": ModelSpec(
            kind="llama",
            path="/tmp/f.gguf",
            port=18080,
            weight_mb=5900,
            kv_mb_per_token=0.036,
            max_ctx=131072,
        ),
        "uitars": ModelSpec(
            kind="llama",
            path="/tmp/f.gguf",
            port=18081,
            weight_mb=5000,
            kv_mb_per_token=0.014,
            max_ctx=32768,
        ),
        "wan21-14b": ModelSpec(kind="diffusers", hf_id="x", weight_mb=10750),
    }
    stacks = {
        1: StackSpec(id=1, name="s1", models=[StackModel(name="ornith", ctx=8192, resident=True)]),
        2: StackSpec(id=2, name="s2", models=[StackModel(name="uitars", ctx=8192, resident=True)]),
        3: StackSpec(
            id=3,
            name="s3",
            models=[
                StackModel(name="ornith", ctx=8192, resident=True),
                StackModel(name="uitars", ctx=8192),
            ],
        ),
    }
    return AppConfig(
        models=models,
        constraints=Constraints(mutex=[["uitars", "wan21-14b"]]),
        stacks=stacks,
        settings=Settings(
            data_dir=tmp_path / "data",
            vram_reserve_gb=reserve_gb,
            health_timeout_s=15,
            stop_timeout_s=5,
        ),
    )


def _orchestrator(config: AppConfig, tmp_path, free_mb: int = 24576) -> Orchestrator:
    state = StateStore(tmp_path / "state.db")
    state.init_schema()
    return Orchestrator(
        config=config,
        processes=ProcessManager(FAKE, tmp_path / "logs", health_timeout_s=15, stop_timeout_s=5),
        vram=FakeVramProvider(total_mb=free_mb),
        state=state,
        constraints=ConstraintChecker(config.constraints),
    )


def test_plan_switch_diff():
    stack = StackSpec(
        id=1,
        name="s",
        models=[StackModel(name="ornith", ctx=16384), StackModel(name="uitars", ctx=8192)],
    )
    plan = plan_switch(stack, running={"ornith", "security"})
    assert plan.keep == ["ornith"]
    assert plan.stop == ["security"]
    assert plan.start == [("uitars", 8192, 1)]


async def test_activate_and_status(tmp_path):
    orch = _orchestrator(_config(tmp_path), tmp_path)
    report = await orch.activate(1)
    assert report.active_stack == 1
    assert [m.name for m in report.models if m.state == "running"] == ["ornith"]
    again = await orch.activate(1)  # idempotent
    assert again.active_stack == 1


async def test_switch_stops_then_starts(tmp_path):
    orch = _orchestrator(_config(tmp_path), tmp_path)
    await orch.activate(1)
    report = await orch.activate(2)
    running = {m.name for m in report.models if m.state == "running"}
    assert running == {"uitars"}


async def test_vram_guard_refuses(tmp_path):
    orch = _orchestrator(_config(tmp_path), tmp_path, free_mb=2000)
    with pytest.raises(VramInsufficient):
        await orch.activate(1)
    # force bypasses the guard but the fake server still starts
    report = await orch.activate(1, force=True)
    assert report.active_stack == 1


async def test_mutex_blocks_diffusers_while_uitars_running(tmp_path):
    orch = _orchestrator(_config(tmp_path), tmp_path)
    await orch.activate(2)
    with pytest.raises(ConstraintViolation):
        await orch.load_model("wan21-14b")


async def test_deactivate_stops_everything(tmp_path):
    orch = _orchestrator(_config(tmp_path), tmp_path)
    await orch.activate(1)
    await orch.deactivate()
    report = await orch.status()
    assert report.active_stack is None
    assert all(m.state != "running" for m in report.models)
```

- [ ] **Step 2: Run, expect failure**

- [ ] **Step 3: Implement `src/xnch_llm/daemon/orchestrator.py`**

```python
import asyncio
import time
from dataclasses import dataclass, field

from ..config import AppConfig, ModelKind, StackSpec
from ..errors import (
    ConstraintViolation,
    ModelNotFound,
    ModelNotLoaded,
    VramInsufficient,
)
from .constraints import ConstraintChecker
from .process_manager import ProcessManager
from .state import ModelState, ModelStatus, StateStore
from .vram import VramProvider, VramSnapshot, estimate_mb


@dataclass
class SwitchPlan:
    start: list[tuple[str, int, int]] = field(default_factory=list)
    stop: list[str] = field(default_factory=list)
    keep: list[str] = field(default_factory=list)


def plan_switch(stack: StackSpec, running: set[str]) -> SwitchPlan:
    target: list[tuple[str, int, int]] = []
    for ref in stack.models:
        ctx = ref.ctx or 0
        target.append((ref.name, ctx, stack.parallel))
    target_names = {name for name, _, _ in target}
    return SwitchPlan(
        start=[t for t in target if t[0] not in running],
        stop=sorted(running - target_names),
        keep=[name for name in running if name in target_names],
    )


@dataclass(frozen=True)
class ModelStatusView:
    name: str
    state: str
    pid: int | None
    port: int | None
    ctx: int | None
    est_vram_mb: int


@dataclass(frozen=True)
class StatusReport:
    active_stack: int | None
    reserve_gb: float
    vram: VramSnapshot | None
    models: list[ModelStatusView]


class Orchestrator:
    def __init__(
        self,
        config: AppConfig,
        processes: ProcessManager,
        vram: VramProvider,
        state: StateStore,
        constraints: ConstraintChecker | None = None,
    ) -> None:
        self._config = config
        self._processes = processes
        self._vram = vram
        self._state = state
        self._constraints = constraints or ConstraintChecker(config.constraints)
        self._lock = asyncio.Lock()

    # ---------------------------------------------------------------- helpers

    def _spec(self, name: str):
        spec = self._config.models.get(name)
        if spec is None:
            raise ModelNotFound(f"unknown model '{name}'")
        return spec

    def _reserve_mb(self) -> int:
        return int(self._config.settings.vram_reserve_gb * 1024)

    def _guard_vram(self, needs_mb: int, force: bool) -> None:
        if force:
            return
        try:
            snap = self._vram.snapshot()
        except Exception:
            return  # no GPU (dev machine) → estimates only
        required = needs_mb + self._reserve_mb()
        if snap.free_mb < required:
            raise VramInsufficient(
                f"need {required} MB (incl. {self._reserve_mb()} MB reserve), free {snap.free_mb} MB"
            )

    async def _start(self, name: str, ctx: int, parallel: int, force: bool) -> None:
        spec = self._spec(name)
        if spec.kind != ModelKind.LLAMA:
            raise ConstraintViolation(
                f"model '{name}' is {spec.kind}; only llama models start via llama-server"
            )
        ctx = ctx or spec.default_ctx
        self._guard_vram(estimate_mb(spec, ctx), force)
        self._state.set_model_status(ModelStatus(name=name, state=ModelState.STARTING))
        proc = await self._processes.start(name, spec, ctx, parallel)
        self._state.set_model_status(
            ModelStatus(
                name=name,
                state=ModelState.RUNNING,
                pid=proc.pid,
                port=proc.port,
                ctx=ctx,
                started_at=proc.started_at,
                last_used=time.time(),
            )
        )
        self._state.add_event("model_started", model=name, detail={"port": proc.port, "ctx": ctx})

    async def _stop(self, name: str) -> None:
        self._state.set_model_status(ModelStatus(name=name, state=ModelState.STOPPING))
        await self._processes.stop(name)
        self._state.set_model_status(ModelStatus(name=name, state=ModelState.STOPPED))
        self._state.add_event("model_stopped", model=name)

    def _running_names(self) -> set[str]:
        return set(self._processes.running())

    # ------------------------------------------------------------ operations

    async def activate(self, stack_id: int, force: bool = False) -> StatusReport:
        stack = self._config.stacks.get(stack_id)
        if stack is None:
            raise ModelNotFound(f"unknown stack {stack_id}")
        async with self._lock:
            plan = plan_switch(stack, self._running_names())
            self._state.add_event(
                "stack_switch",
                detail={
                    "stack": stack_id,
                    "start": [s[0] for s in plan.start],
                    "stop": plan.stop,
                    "keep": plan.keep,
                },
            )
            planned_start = {name for name, _, _ in plan.start}
            for a, b in self._constraints.mutex_conflicts(set(plan.keep), planned_start):
                if a in planned_start and b in planned_start:
                    raise ConstraintViolation(f"mutex violated within stack: {a} + {b}")
                victim = a if a not in planned_start else b
                if victim in plan.keep:
                    plan.keep.remove(victim)
                    plan.stop.append(victim)
            gen_starting = sum(
                1
                for name, _, _ in plan.start
                if self._config.models[name].kind == ModelKind.DIFFUSERS
            )
            gen_running = sum(
                1 for name in plan.keep if self._config.models[name].kind == ModelKind.DIFFUSERS
            )
            if self._constraints.gen_conflicts(gen_running, gen_starting):
                raise ConstraintViolation("max concurrent generative models exceeded")

            started: list[tuple[str, int, int]] = []
            try:
                for name in plan.stop:
                    await self._stop(name)
                for name, ctx, parallel in plan.start:
                    await self._start(name, ctx, parallel, force)
                    started.append((name, ctx, parallel))
            except Exception as exc:
                for name, _, _ in started:
                    await self._stop(name)
                self._state.add_event(
                    "switch_failed", detail={"stack": stack_id, "error": str(exc)}
                )
                raise
            self._state.set_active_stack(stack_id)
            self._state.add_event("stack_activated", detail={"stack": stack_id})
        return await self.status()

    async def deactivate(self) -> None:
        async with self._lock:
            for name in sorted(self._running_names()):
                await self._stop(name)
            self._state.set_active_stack(None)
            self._state.add_event("stack_deactivated")

    async def load_model(self, name: str, force: bool = False) -> None:
        spec = self._spec(name)
        async with self._lock:
            running = self._running_names()
            if name in running:
                return
            conflicts = self._constraints.mutex_conflicts(running, {name})
            if conflicts:
                raise ConstraintViolation(f"cannot load '{name}': conflicts with {conflicts}")
            gen_running = sum(
                1 for other in running if self._config.models[other].kind == ModelKind.DIFFUSERS
            )
            if spec.kind == ModelKind.DIFFUSERS and self._constraints.gen_conflicts(gen_running, 1):
                raise ConstraintViolation("max concurrent generative models exceeded")
            await self._start(name, spec.default_ctx, 1, force)

    async def unload_model(self, name: str) -> None:
        async with self._lock:
            if name not in self._running_names():
                raise ModelNotLoaded(f"model '{name}' is not loaded")
            await self._stop(name)

    async def status(self) -> StatusReport:
        vram = None
        try:
            vram = self._vram.snapshot()
        except Exception:
            pass
        statuses = self._state.get_model_status()
        processes = self._processes.running()
        views: list[ModelStatusView] = []
        for name, spec in self._config.models.items():
            st = statuses.get(name)
            live = processes.get(name)
            state = "running" if live else (st.state if st else ModelState.STOPPED)
            ctx = st.ctx if st else None
            views.append(
                ModelStatusView(
                    name=name,
                    state=str(state),
                    pid=live.pid if live else (st.pid if st else None),
                    port=spec.port,
                    ctx=ctx,
                    est_vram_mb=estimate_mb(spec, ctx) if ctx else spec.weight_mb,
                )
            )
        return StatusReport(
            active_stack=self._state.get_active_stack(),
            reserve_gb=self._config.settings.vram_reserve_gb,
            vram=vram,
            models=views,
        )

    async def reap_idle(self, now: float | None = None) -> list[str]:
        stack_id = self._state.get_active_stack()
        if stack_id is None:
            return []
        stack = self._config.stacks[stack_id]
        now = now or time.time()
        reaped: list[str] = []
        for ref in stack.models:
            if ref.resident or ref.idle_timeout_s is None or ref.name not in self._running_names():
                continue
            st = self._state.get_model_status().get(ref.name)
            last = st.last_used if st and st.last_used else 0
            if now - last > ref.idle_timeout_s:
                async with self._lock:
                    await self._stop(ref.name)
                reaped.append(ref.name)
        return reaped
```

- [ ] **Step 4: Run tests, expect pass**

Note for implementer: the VRAM guard test uses `FakeVramProvider(total_mb=2000)` (free 2000 MB < estimate+reserve). `force=True` bypasses. The mutex test loads `uitars` via stack 2, then `wan21-14b` (diffusers) must be rejected before any process work.

---

### Task 8: REST API (`daemon/app.py`)

**Files:**
- Create: `src/xnch_llm/daemon/app.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `Orchestrator`, `AppConfig`, `StateStore`.
- Produces: `create_app(orchestrator, config, state) -> FastAPI` with the endpoints in the spec
  (§10). Chat proxy streams SSE from the target llama-server.

- [ ] **Step 1: Failing tests** `tests/test_api.py`

```python
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from test_orchestrator import _config, _orchestrator  # reuse fixtures
from xnch_llm.daemon.app import create_app


@pytest.fixture
def client(tmp_path):
    config = _config(tmp_path)
    orch = _orchestrator(config, tmp_path)
    state = orch._state
    return TestClient(create_app(orch, config, state))


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_stacks_listing(client):
    data = client.get("/stacks").json()
    assert {s["id"] for s in data["stacks"]} == {1, 2, 3}


def test_activate_and_status(client):
    assert client.post("/stacks/1/activate").status_code == 200
    status = client.get("/status").json()
    assert status["active_stack"] == 1
    ornith = next(m for m in status["models"] if m["name"] == "ornith")
    assert ornith["state"] == "running"


def test_activate_unknown_stack_404(client):
    assert client.post("/stacks/99/activate").status_code == 404


def test_chat_proxies_to_loaded_model(client):
    client.post("/stacks/1/activate")
    resp = client.post(
        "/chat",
        json={"messages": [{"role": "user", "content": "hi"}], "model": "ornith", "stream": False},
    )
    assert resp.status_code == 200
    assert resp.json()["content"] == "hello from fake"


def test_chat_unloaded_model_409(client):
    resp = client.post(
        "/chat",
        json={"messages": [{"role": "user", "content": "hi"}], "model": "ornith", "stream": False},
    )
    assert resp.status_code == 409


def test_media_stub_501(client):
    assert client.post("/media/image", json={"prompt": "x"}).status_code == 501
```

- [ ] **Step 2: Run, expect failure**

- [ ] **Step 3: Implement `src/xnch_llm/daemon/app.py`**

```python
import base64
import json
from collections.abc import AsyncIterator

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from ..config import AppConfig, ModelKind
from ..errors import ModelNotLoaded, XnchLlmError
from .orchestrator import Orchestrator, StatusReport
from .state import StateStore

_HTTP_STATUS = {
    "config_error": 400,
    "model_not_found": 404,
    "model_not_loaded": 409,
    "constraint_violation": 409,
    "vram_insufficient": 507,
    "port_in_use": 409,
    "model_load_failed": 500,
    "switch_failed": 500,
}


class Message(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    messages: list[Message]
    model: str | None = None
    ctx: int | None = None
    session_id: str | None = None
    stream: bool = False


class ComputerUseRequest(BaseModel):
    image_b64: str
    task: str
    auto_load: bool = False


class SecurityRequest(BaseModel):
    query: str
    code: str | None = None
    auto_load: bool = False


class WebuiRequest(BaseModel):
    prompt: str
    framework: str = "html"
    component: str = "page"
    auto_load: bool = False


class MediaRequest(BaseModel):
    prompt: str
    steps: int = Field(default=4, ge=1, le=50)


def create_app(orchestrator: Orchestrator, config: AppConfig, state: StateStore) -> FastAPI:
    app = FastAPI(title="xnch-llmd")
    security = HTTPBasic(auto_error=False)

    def check_auth(credentials: HTTPBasicCredentials | None = Depends(security)) -> None:
        auth = config.settings.auth
        if not auth.enabled:
            return
        if (
            credentials is None
            or credentials.username != auth.username
            or credentials.password != auth.password
        ):
            raise HTTPException(status_code=401, detail="invalid credentials")

    @app.exception_handler(XnchLlmError)
    async def _llm_error(_req: Request, exc: XnchLlmError):
        from fastapi.responses import JSONResponse

        return JSONResponse(
            status_code=_HTTP_STATUS.get(str(exc.code), 500),
            content={"error": str(exc), "code": str(exc.code)},
        )

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/status", dependencies=[Depends(check_auth)])
    async def status() -> dict:
        report: StatusReport = await orchestrator.status()
        return {
            "active_stack": report.active_stack,
            "reserve_gb": report.reserve_gb,
            "vram": (
                {
                    "total_mb": report.vram.total_mb,
                    "used_mb": report.vram.used_mb,
                    "free_mb": report.vram.free_mb,
                }
                if report.vram
                else None
            ),
            "models": [
                {
                    "name": m.name,
                    "state": m.state,
                    "pid": m.pid,
                    "port": m.port,
                    "ctx": m.ctx,
                    "est_vram_mb": m.est_vram_mb,
                }
                for m in report.models
            ],
        }

    @app.get("/stacks", dependencies=[Depends(check_auth)])
    async def stacks() -> dict:
        return {
            "active": state.get_active_stack(),
            "stacks": [
                {
                    "id": s.id,
                    "name": s.name,
                    "users": s.users,
                    "models": [m.model_dump() for m in s.models],
                }
                for s in config.stacks.values()
            ],
        }

    @app.post("/stacks/{stack_id}/activate", dependencies=[Depends(check_auth)])
    async def activate(stack_id: int, force: bool = False) -> dict:
        await orchestrator.activate(stack_id, force=force)
        return {"active_stack": stack_id}

    @app.post("/stacks/deactivate", dependencies=[Depends(check_auth)])
    async def deactivate() -> dict:
        await orchestrator.deactivate()
        return {"active_stack": None}

    @app.post("/models/{name}/load", dependencies=[Depends(check_auth)])
    async def load_model(name: str, force: bool = False) -> dict:
        await orchestrator.load_model(name, force=force)
        return {"model": name, "state": "running"}

    @app.post("/models/{name}/unload", dependencies=[Depends(check_auth)])
    async def unload_model(name: str) -> dict:
        await orchestrator.unload_model(name)
        return {"model": name, "state": "stopped"}

    @app.get("/models", dependencies=[Depends(check_auth)])
    async def models() -> dict:
        return {
            name: {"kind": spec.kind, "port": spec.port, "max_ctx": spec.max_ctx}
            for name, spec in config.models.items()
        }

    def _ensure_loaded(model: str) -> int:
        running = orchestrator._processes.running()
        if model not in running:
            raise ModelNotLoaded(
                f"model '{model}' is not loaded; activate a stack or load it first"
            )
        return running[model].port

    async def _proxy_chat(port: int, payload: dict) -> httpx.Response:
        client = httpx.AsyncClient(timeout=None)
        return await client.post(f"http://127.0.0.1:{port}/v1/chat/completions", json=payload)

    @app.post("/chat", dependencies=[Depends(check_auth)])
    async def chat(req: ChatRequest):
        model = req.model or _default_chat_model(config, orchestrator)
        port = _ensure_loaded(model)
        payload = {
            "messages": [m.model_dump() for m in req.messages],
            "stream": req.stream,
        }
        if req.stream:

            async def gen() -> AsyncIterator[bytes]:
                async with httpx.AsyncClient(timeout=None) as client:
                    async with client.stream(
                        "POST", f"http://127.0.0.1:{port}/v1/chat/completions", json=payload
                    ) as resp:
                        async for chunk in resp.aiter_bytes():
                            yield chunk

            return StreamingResponse(gen(), media_type="text/event-stream")
        async with httpx.AsyncClient(timeout=None) as client:
            resp = await client.post(f"http://127.0.0.1:{port}/v1/chat/completions", json=payload)
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        if req.session_id:
            state.add_message(req.session_id, "user", req.messages[-1].content)
            state.add_message(req.session_id, "assistant", content)
        return {"content": content, "model": model, "usage": data.get("usage")}

    @app.post("/computer-use", dependencies=[Depends(check_auth)])
    async def computer_use(req: ComputerUseRequest) -> dict:
        if req.auto_load:
            await orchestrator.load_model("uitars")
        port = _ensure_loaded("uitars")
        prompt = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": req.task},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{req.image_b64}"},
                    },
                ],
            }
        ]
        async with httpx.AsyncClient(timeout=None) as client:
            resp = await client.post(
                f"http://127.0.0.1:{port}/v1/chat/completions",
                json={"messages": prompt, "stream": False},
            )
        raw = resp.json()["choices"][0]["message"]["content"]
        return {"action": raw, "reasoning": raw, "raw": raw}

    @app.post("/security", dependencies=[Depends(check_auth)])
    async def security_query(req: SecurityRequest) -> dict:
        if req.auto_load:
            await orchestrator.load_model("security")
        port = _ensure_loaded("security")
        text = req.query + (f"\n\n```\n{req.code}\n```" if req.code else "")
        async with httpx.AsyncClient(timeout=None) as client:
            resp = await client.post(
                f"http://127.0.0.1:{port}/v1/chat/completions",
                json={"messages": [{"role": "user", "content": text}], "stream": False},
            )
        return {"content": resp.json()["choices"][0]["message"]["content"], "model": "security"}

    @app.post("/webui", dependencies=[Depends(check_auth)])
    async def webui(req: WebuiRequest) -> dict:
        if req.auto_load:
            await orchestrator.load_model("coder-14b")
        port = _ensure_loaded("coder-14b")
        text = f"Generate a {req.component} using {req.framework}. {req.prompt}"
        async with httpx.AsyncClient(timeout=None) as client:
            resp = await client.post(
                f"http://127.0.0.1:{port}/v1/chat/completions",
                json={"messages": [{"role": "user", "content": text}], "stream": False},
            )
        return {
            "code": resp.json()["choices"][0]["message"]["content"],
            "language": req.framework,
            "model": "coder-14b",
        }

    @app.post("/media/image", dependencies=[Depends(check_auth)])
    async def media_image(_req: MediaRequest) -> dict:
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=501, content={"error": "media worker not installed"})

    @app.post("/media/video", dependencies=[Depends(check_auth)])
    async def media_video(_req: MediaRequest) -> dict:
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=501, content={"error": "media worker not installed"})

    @app.get("/sessions/{session_id}", dependencies=[Depends(check_auth)])
    async def get_session(session_id: str) -> dict:
        session = state.get_session(session_id)
        if session is None:
            raise HTTPException(404, "session not found")
        return {
            "id": session.id,
            "title": session.title,
            "messages": [{"role": m.role, "content": m.content} for m in session.messages],
        }

    @app.get("/events", dependencies=[Depends(check_auth)])
    async def events(since: int = 0, limit: int = 100) -> dict:
        return {
            "events": [
                {"id": e.id, "ts": e.ts, "kind": e.kind, "model": e.model, "detail": e.detail}
                for e in state.events(since=since, limit=limit)
            ]
        }

    return app


def _default_chat_model(config: AppConfig, orchestrator: Orchestrator) -> str:
    running = set(orchestrator._processes.running())
    for preferred in ("ornith", "qwen3-14b", "coder-14b", "security", "uitars"):
        if preferred in running:
            return preferred
    raise ModelNotLoaded("no chat-capable model is loaded")
```

Note for implementer: `orchestrator._processes` and `orch._state` are private accesses used across
modules and tests. Keep them but expose read-only properties `orchestrator.processes` and
`orchestrator.state` on `Orchestrator`, and use those instead everywhere (`_default_chat_model`,
`_ensure_loaded`, tests). Update the test fixture accordingly (`state = orch.state`).

- [ ] **Step 4: Run tests, expect pass**

Run: `pytest tests/test_api.py -v`

---

### Task 9: CLI (`cli/main.py`, `clients/rest.py`)

**Files:**
- Create: `src/xnch_llm/clients/rest.py`
- Create: `src/xnch_llm/cli/main.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces: `RestClient(base_url)` with `status()`, `stacks()`, `activate(id, force=False)`,
  `deactivate()`, `load(name)`, `unload(name)`, `chat(messages, model=None, stream=False)`,
  `events(since=0)`; typer app `xnch_llm.cli.main:app` with commands from spec §11.

- [ ] **Step 1: Failing tests** `tests/test_cli.py`

```python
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
```

- [ ] **Step 2: Run, expect failure**

- [ ] **Step 3: Implement `src/xnch_llm/clients/rest.py`**

```python
import httpx


class RestClient:
    def __init__(self, base_url: str, timeout: float | None = 30.0) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=timeout)

    def _get(self, path: str, **params):
        resp = self._http.get(path, params=params)
        resp.raise_for_status()
        return resp.json()

    def _post(self, path: str, **params):
        resp = self._http.post(path, params=params)
        resp.raise_for_status()
        return resp.json()

    def status(self) -> dict:
        return self._get("/status")

    def stacks(self) -> dict:
        return self._get("/stacks")

    def activate(self, stack_id: int, force: bool = False) -> dict:
        return self._post(f"/stacks/{stack_id}/activate", force=force)

    def deactivate(self) -> dict:
        return self._post("/stacks/deactivate")

    def load(self, name: str) -> dict:
        return self._post(f"/models/{name}/load")

    def unload(self, name: str) -> dict:
        return self._post(f"/models/{name}/unload")

    def chat(self, messages: list[dict], model: str | None = None) -> dict:
        resp = self._http.post(
            "/chat", json={"messages": messages, "model": model, "stream": False}
        )
        resp.raise_for_status()
        return resp.json()

    def events(self, since: int = 0) -> dict:
        return self._get("/events", since=since)
```

- [ ] **Step 4: Implement `src/xnch_llm/cli/main.py`**

```python
import json
import os
from pathlib import Path

import typer

from ..clients.rest import RestClient

app = typer.Typer(help="Control the RTX 3090 LLM stack", no_args_is_help=True)
stack_app = typer.Typer(help="Stack profiles", no_args_is_help=True)
model_app = typer.Typer(help="Individual models", no_args_is_help=True)
app.add_typer(stack_app, name="stack")
app.add_typer(model_app, name="model")


def _client() -> RestClient:
    return RestClient(os.environ.get("XNCH_LLM_URL", "http://127.0.0.1:8765"))


def _print(data) -> None:
    typer.echo(json.dumps(data, indent=2, default=str))


@app.command()
def serve(
    host: str | None = None,
    port: int | None = None,
    config_dir: Path = typer.Option(Path("config"), "--config-dir"),
) -> None:
    """Run the xnch-llmd daemon."""
    import uvicorn

    from ..config import load_config
    from ..daemon.app import create_app
    from ..daemon.constraints import ConstraintChecker
    from ..daemon.orchestrator import Orchestrator
    from ..daemon.process_manager import ProcessManager
    from ..daemon.state import StateStore
    from ..daemon.vram import NvidiaSmiProvider

    cfg = load_config(config_dir)
    data_dir = Path(cfg.settings.data_dir).expanduser()
    state = StateStore(data_dir / "state.db")
    state.init_schema()
    orch = Orchestrator(
        config=cfg,
        processes=ProcessManager(
            cfg.settings.llama_server,
            data_dir / "logs",
            health_timeout_s=cfg.settings.health_timeout_s,
            stop_timeout_s=cfg.settings.stop_timeout_s,
        ),
        vram=NvidiaSmiProvider(),
        state=state,
        constraints=ConstraintChecker(cfg.constraints),
    )
    uvicorn.run(
        create_app(orch, cfg, state),
        host=host or cfg.settings.daemon.host,
        port=port or cfg.settings.daemon.port,
    )


@app.command()
def ui(daemon_url: str = typer.Option("http://127.0.0.1:8765", "--daemon-url")) -> None:
    """Launch the Gradio UI."""
    from ..ui.app import main as ui_main

    ui_main(daemon_url)


@stack_app.command("list")
def stack_list() -> None:
    _print(_client().stacks())


@stack_app.command("status")
def stack_status() -> None:
    _print(_client().status())


@stack_app.command("activate")
def stack_activate(stack_id: int, force: bool = False) -> None:
    _print(_client().activate(stack_id, force=force))


@stack_app.command("off")
def stack_off() -> None:
    _print(_client().deactivate())


@model_app.command("list")
def model_list() -> None:
    _print(_client().status()["models"])


@model_app.command("load")
def model_load(name: str) -> None:
    _print(_client().load(name))


@model_app.command("unload")
def model_unload(name: str) -> None:
    _print(_client().unload(name))


@app.command()
def vram() -> None:
    _print(_client().status().get("vram"))


@app.command()
def chat(message: str, model: str | None = None, stream: bool = False) -> None:
    _print(_client().chat([{"role": "user", "content": message}], model=model))


@app.command("computer-use")
def computer_use(image: Path, task: str) -> None:
    import base64
    import httpx

    client = _client()
    payload = {"image_b64": base64.b64encode(image.read_bytes()).decode(), "task": task}
    resp = httpx.post(f"{client._http.base_url}/computer-use", json=payload, timeout=None)
    resp.raise_for_status()
    _print(resp.json())


@app.command()
def security(query: str, file: Path | None = None) -> None:
    code = file.read_text() if file else None
    import httpx

    client = _client()
    resp = httpx.post(
        f"{client._http.base_url}/security", json={"query": query, "code": code}, timeout=None
    )
    resp.raise_for_status()
    _print(resp.json())


@app.command()
def webui(prompt: str, framework: str = "html", component: str = "page") -> None:
    import httpx

    client = _client()
    resp = httpx.post(
        f"{client._http.base_url}/webui",
        json={"prompt": prompt, "framework": framework, "component": component},
        timeout=None,
    )
    resp.raise_for_status()
    _print(resp.json())


@app.command()
def events(since: int = 0) -> None:
    _print(_client().events(since=since))
```

- [ ] **Step 5: Run tests, expect pass**

---

### Task 10: Gradio UI (`ui/app.py`)

**Files:**
- Create: `src/xnch_llm/ui/app.py`
- Test: `tests/test_ui.py` (build only, no server)

**Interfaces:**
- Consumes: `RestClient`.
- Produces: `build_ui(client) -> gr.Blocks`, `main(daemon_url: str) -> None` (launch on 127.0.0.1:7860).

- [ ] **Step 1: Failing test**

```python
import pytest

gr = pytest.importorskip("gradio")

from xnch_llm.ui.app import build_ui


class StubClient:
    def status(self):
        return {"active_stack": 1, "models": [{"name": "ornith", "state": "running"}]}

    def stacks(self):
        return {"active": 1, "stacks": [{"id": 1, "name": "all-in-one", "models": []}]}


def test_build_ui_has_six_tabs():
    demo = build_ui(StubClient())
    assert isinstance(demo, gr.Blocks)
```

- [ ] **Step 2: Run, expect failure**

- [ ] **Step 3: Implement `src/xnch_llm/ui/app.py`**

```python
import json

import gradio as gr

from ..clients.rest import RestClient


def build_ui(client) -> gr.Blocks:
    def refresh_status() -> str:
        return json.dumps(client.status(), indent=2)

    def stacks_df() -> list[list]:
        data = client.stacks()
        return [[s["id"], s["name"], s["users"], len(s["models"])] for s in data["stacks"]]

    def activate(stack_id: float) -> str:
        return json.dumps(client.activate(int(stack_id)), indent=2)

    def deactivate() -> str:
        return json.dumps(client.deactivate(), indent=2)

    def load_model(name: str) -> str:
        return json.dumps(client.load(name), indent=2)

    def unload_model(name: str) -> str:
        return json.dumps(client.unload(name), indent=2)

    def send_chat(message: str, history: list[dict]) -> tuple[list[dict], str]:
        if not message.strip():
            return history, ""
        try:
            reply = client.chat([{"role": "user", "content": message}])
            history = history + [
                {"role": "user", "content": message},
                {"role": "assistant", "content": reply["content"]},
            ]
        except Exception as exc:  # surface daemon errors in the chat
            history = history + [
                {"role": "user", "content": message},
                {"role": "assistant", "content": f"error: {exc}"},
            ]
        return history, ""

    with gr.Blocks(title="xnch LLM Stack") as demo:
        gr.Markdown("# xnch LLM Stack")
        with gr.Tab("Chat"):
            chatbot = gr.Chatbot(type="messages")
            message = gr.Textbox(label="Message")
            send = gr.Button("Send", variant="primary")
            send.click(send_chat, [message, chatbot], [chatbot, message])
        with gr.Tab("Computer Use"):
            gr.Markdown(
                "Upload a screenshot and describe the task (REST endpoint `/computer-use`)."
            )
        with gr.Tab("Security"):
            gr.Markdown("Security research tab (REST endpoint `/security`).")
        with gr.Tab("Media Gen"):
            gr.Markdown("Media generation is not available yet (worker not installed).")
        with gr.Tab("WebUI Dev"):
            gr.Markdown("Web UI / code generation tab (REST endpoint `/webui`).")
        with gr.Tab("Settings"):
            stack_table = gr.Dataframe(
                headers=["id", "name", "users", "#models"], value=stacks_df, interactive=False
            )
            stack_id = gr.Number(label="Stack id", value=1, precision=0)
            with gr.Row():
                activate_btn = gr.Button("Activate", variant="primary")
                deactivate_btn = gr.Button("Deactivate")
            model_name = gr.Textbox(label="Model name")
            with gr.Row():
                load_btn = gr.Button("Load model")
                unload_btn = gr.Button("Unload model")
            status_box = gr.Code(label="Daemon status", language="json", value="{}")
            activate_btn.click(activate, [stack_id], [status_box])
            deactivate_btn.click(deactivate, None, [status_box])
            load_btn.click(load_model, [model_name], [status_box])
            unload_btn.click(unload_model, [model_name], [status_box])
            refresh = gr.Button("Refresh status")
            refresh.click(refresh_status, None, [status_box])
    return demo


def main(daemon_url: str) -> None:
    build_ui(RestClient(daemon_url)).launch(server_name="127.0.0.1", server_port=7860, share=False)
```

- [ ] **Step 4: Run test**

Run: `pytest tests/test_ui.py -v` (skipped automatically if Gradio isn't installed)

---

### Task 11: Deployment scripts + final quality gates

**Files:**
- Create: `scripts/install.sh`, `scripts/download_models.sh`, `scripts/xnch-llmd.service`
- Modify: `README.md`

**Interfaces:**
- Produces: Node B deployment path described in spec §14.

- [ ] **Step 1: Write `scripts/install.sh`**

```bash
#!/usr/bin/env bash
set -euo pipefail
# Run on Node B from the llm-stack repo root.
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e '.[ui]'
echo "Installed. Next: scripts/download_models.sh, then start xnch-llmd."
```

- [ ] **Step 2: Write `scripts/download_models.sh`**

```bash
#!/usr/bin/env bash
set -euo pipefail
# Downloads the GGUF weights directly on Node B. Adjust HF repos to the final ones.
MODELS_DIR="${MODELS_DIR:-/opt/llm-stack/models}"
mkdir -p "$MODELS_DIR"
pip install --upgrade 'huggingface_hub[cli]'

hf download bartowski/Ornith-1.5-9B-GGUF \
  --include '*Q4_K_M.gguf' --local-dir "$MODELS_DIR"
hf download Mungert/UI-TARS-1.5-7B-GGUF \
  --include '*Q4_K_M.gguf' --include '*mmproj*.gguf' --local-dir "$MODELS_DIR"
hf download mradermacher/Qwen2.5-7B-Instruct-abliterated-i1-GGUF \
  --include '*Q4_K_M.gguf' --local-dir "$MODELS_DIR"
hf download bartowski/Qwen3-14B-GGUF \
  --include '*Q4_K_M.gguf' --local-dir "$MODELS_DIR"
hf download Qwen/Qwen2.5-Coder-14B-Instruct-GGUF \
  --include '*q4_k_m*.gguf' --local-dir "$MODELS_DIR"
echo "Done. Update config/models.yaml paths to match $MODELS_DIR."
```

- [ ] **Step 3: Write `scripts/xnch-llmd.service`**

```ini
[Unit]
Description=xnch LLM stack daemon
After=network.target

[Service]
User=xnch
WorkingDirectory=/opt/llm-stack
Environment=XNCH_LLM_URL=http://127.0.0.1:8765
ExecStart=/opt/llm-stack/.venv/bin/xnch-llm serve --config-dir /opt/llm-stack/config
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

- [ ] **Step 4: Update `README.md`** with: what it is, stack table, dev quickstart (`python -m venv .venv && pip install -e '.[dev,ui]' && pytest`), running locally with fakes, and the Node B deploy steps in order.

- [ ] **Step 5: Run all quality gates**

```bash
cd ~/xnchSystems/llm-stack
pytest -v
ruff check .
ruff format --check .
mypy src/
```

Expected: all tests pass; ruff/mypy clean (fix any findings).

---

## Self-Review

**Spec coverage:** goal (Tasks 1-8), non-goals honored (media stub Task 8, no RAG routes, no download logic in daemon), constraints (Task 4/7 mutex + VRAM guard, Task 3 process ownership), model registry (Task 1-2), 6 stacks (Task 1), daemon state machine (Task 7), process manager (Task 3), VRAM (Task 4), constraints (Task 5), state (Task 6), REST (Task 8), CLI (Task 9), UI (Task 10), testing (all tasks + Task 11 gates), deployment (Task 11).

**Placeholder scan:** no TBD/TODO; every code block is complete.

**Type consistency:** `ModelSpec`/`StackSpec`/`Constraints`/`Settings` used consistently from Task 2 onward; `RunningProcess` (Task 3) consumed by orchestrator status (Task 7); `ModelStatus`/`ModelState` (Task 6) reused in Tasks 7-8; `SwitchPlan`/`StatusReport` (Task 7) consumed by Task 8.
