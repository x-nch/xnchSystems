# Hermes + Gas Town Gap Fixes — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix all 6 identified gaps in the hermes ↔ Gas Town ↔ xnchSystems integration.

**Architecture:** Three independent subsystem changes (Gas Town bridge, xnch gateway, nexi engine) that can be implemented in parallel. Each gap is self-contained with its own test cycle.

**Tech Stack:** Python 3.13+, FastAPI, httpx, asyncio, pytest

**Spec:** `docs/superpowers/specs/2026-09-15-hermes-gastown-gap-fixes-design.md`

## Global Constraints

- Python 3.13+ (`pyproject.toml` requirement)
- Modern union syntax: `str | None`, not `Optional[str]`
- Annotate ALL function signatures (params + return types)
- Use `logging.getLogger(__name__)` for loggers
- Pydantic `BaseModel` for request/response types
- No comments unless asked
- TDD: write failing test first, then implement

## File Structure

| # | File | Responsibility |
|---|------|---------------|
| 1 | `xnch/tests/test_hermes_actor.py` | Fix trust tier test assertion |
| 2 | `clients/gastown/serve.py` | Add `/healthz` endpoint + callback support in spawn/poll |
| 3 | `xnch_mcp/gastown.py` | Add `health()` method to `GastownClient` |
| 4 | `xnch_mcp/handlers/workstream.py` | Add `route_through_supervisor` flag to spawn handler |
| 5 | `xnch/main.py` | Add `POST /api/workstream-callback` route |
| 6 | `xnch_mcp/tests/test_workstream_handlers.py` | Add concurrent spawn test + supervisor path test |
| 7 | `nexi/execution/main.py` | Wire `_exec_web_search` and `_exec_agent_dispatch` |
| 8 | `nexi/main.py` | Add `_enqueue_retry` helper and wire to TODO |
| 9 | `nexi/tests/test_retry.py` | Test `_enqueue_retry` logic |

---

## Task 1: Fix trust tier test (Gap 1)

**Files:**
- Modify: `xnch/tests/test_hermes_actor.py:13-15`

**Interfaces:**
- Consumes: `xnch_mcp.auth.max_tier_for_role()`, `xnch_mcp.tiers.ToolTier`
- Produces: test assertion aligned with production `auth.py:11`

- [ ] **Step 1: Update test assertion**

```python
# xnch/tests/test_hermes_actor.py:13-15
def test_hermes_max_tier():
    """hermes maps to T2_EXEC (upgraded for workstream spawning)."""
    assert max_tier_for_role("hermes") is ToolTier.T2_EXEC
```

- [ ] **Step 2: Run test**

Run: `pytest xnch/tests/test_hermes_actor.py -v`
Expected: 2/2 PASS

- [ ] **Step 3: Commit**

```bash
git add xnch/tests/test_hermes_actor.py
git commit -m "fix(test): align hermes max tier assertion with T2_EXEC production mapping"
```

---

## Task 2: Gas Town `/healthz` endpoint (Gap 4a)

**Files:**
- Modify: `clients/gastown/serve.py` — add handler in `Handler` class

**Interfaces:**
- Consumes: `_gt_exists()` (existing helper)
- Produces: `GET /healthz` → `{"status": "ok", "gt_available": bool}`

- [ ] **Step 1: Write the healthz handler**

Add to `clients/gastown/serve.py` inside the `Handler` class, after the existing `do_GET` method:

```python
    def do_GET(self):
        if self.path == "/healthz":
            self._send(200, {"status": "ok", "gt_available": _gt_exists()})
            return
        # ... existing GET logic unchanged
```

Modify the existing `do_GET` to add the healthz check before the existing routes (insert at the top of `do_GET`):

```python
    def do_GET(self):
        if self.path == "/healthz":
            self._send(200, {"status": "ok", "gt_available": _gt_exists()})
            return
        if self.path == "/api/workstreams":
            # ... existing code
```

- [ ] **Step 2: Test manually**

Run the bridge and verify:
```bash
python clients/gastown/serve.py &
curl http://127.0.0.1:7474/healthz
# Expected: {"status": "ok", "gt_available": true}
kill %1
```

- [ ] **Step 3: Commit**

```bash
git add clients/gastown/serve.py
git commit -m "feat(gastown): add GET /healthz endpoint for liveness checks"
```

---

## Task 3: `GastownClient.health()` method (Gap 4b)

**Files:**
- Modify: `xnch_mcp/gastown.py` — add `health()` method
- Create: `xnch_mcp/tests/test_gastown_health.py`

**Interfaces:**
- Consumes: `GastownClient` (existing class)
- Produces: `async health(self) -> bool`

- [ ] **Step 1: Write the failing test**

```python
# xnch_mcp/tests/test_gastown_health.py
"""GastownClient.health() method tests."""

from __future__ import annotations

import pytest
import httpx

from xnch_mcp.gastown import GastownClient


async def test_health_returns_true_on_ok():
    """health() returns True when /healthz returns 200 with status ok."""
    transport = httpx.MockTransport(lambda request: httpx.Response(
        200, json={"status": "ok", "gt_available": True}
    ))
    client = GastownClient("http://fake:7474", token="t", transport=transport)
    assert await client.health() is True


async def test_health_returns_false_on_error():
    """health() returns False when /healthz returns 500."""
    transport = httpx.MockTransport(lambda request: httpx.Response(500))
    client = GastownClient("http://fake:7474", token="t", transport=transport)
    assert await client.health() is False


async def test_health_returns_false_on_connection_error():
    """health() returns False when connection fails."""
    def _raise(request):
        raise httpx.ConnectError("refused")
    transport = httpx.MockTransport(_raise)
    client = GastownClient("http://fake:7474", token="t", transport=transport)
    assert await client.health() is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest xnch_mcp/tests/test_gastown_health.py -v`
Expected: FAIL — `AttributeError: 'GastownClient' object has no attribute 'health'`

- [ ] **Step 3: Implement `health()` method**

Add to `xnch_mcp/gastown.py` inside the `GastownClient` class, after the `status()` method:

```python
    async def health(self) -> bool:
        """Check if Gas Town bridge is alive."""
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url, timeout=self.timeout, transport=self._transport
            ) as client:
                resp = await client.get("/healthz")
                if resp.status_code == 200:
                    return resp.json().get("status") == "ok"
                return False
        except httpx.HTTPError:
            return False
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest xnch_mcp/tests/test_gastown_health.py -v`
Expected: 3/3 PASS

- [ ] **Step 5: Commit**

```bash
git add xnch_mcp/gastown.py xnch_mcp/tests/test_gastown_health.py
git commit -m "feat(gastown): add health() method to GastownClient"
```

---

## Task 4: Gas Town callback on spawn + poll (Gap 3a)

**Files:**
- Modify: `clients/gastown/serve.py` — add `callback_url` to spawn body + fire callback in `_poll_states()`

**Interfaces:**
- Consumes: `_poll_states()` (existing), `_load_registry()` (existing)
- Produces: `callback_url` field in workstream registry, fire-and-forget POST on terminal state

- [ ] **Step 1: Add `callback_url` to spawn request body**

In `clients/gastown/serve.py`, inside the `do_POST` method, after line 232 (`"agent_hint": body.get("agent_hint"),`), add:

```python
                "callback_url": body.get("callback_url"),
```

- [ ] **Step 2: Add fire-and-forget callback helper**

Add a new function after `_poll_states()` in `clients/gastown/serve.py`:

```python
def _fire_callback(callback_url: str, ws_id: str, state: str, title: str) -> None:
    """POST workstream result to callback URL. Fire-and-forget with retries."""
    import urllib.request
    import urllib.error
    payload = json.dumps({"id": ws_id, "state": state, "title": title}).encode()
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                callback_url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            urllib.request.urlopen(req, timeout=10)
            return
        except (urllib.error.URLError, OSError):
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
```

- [ ] **Step 3: Wire callback into `_poll_states()`**

In `clients/gastown/serve.py`, inside `_poll_states()`, after the line that sets `ws["state"] = "completed"` (line 166) and the `changed = True` (line 167), add:

```python
                        if ws.get("callback_url"):
                            cb_url = ws["callback_url"]
                            threading.Thread(
                                target=_fire_callback,
                                args=(cb_url, ws_id, "completed", ws.get("title", "")),
                                daemon=True,
                            ).start()
```

Similarly, after the `ws["state"] = "failed"` block (line 170-171), add the same callback pattern with `"failed"` state.

- [ ] **Step 4: Test manually**

Spawn a workstream with `callback_url` pointing to a local netcat/socat, verify the POST fires on completion.

- [ ] **Step 5: Commit**

```bash
git add clients/gastown/serve.py
git commit -m "feat(gastown): fire POST callback on workstream terminal state"
```

---

## Task 5: xnch gateway callback endpoint (Gap 3b)

**Files:**
- Modify: `xnch/main.py` — add `POST /api/workstream-callback` route
- Create: `xnch/tests/test_workstream_callback.py`

**Interfaces:**
- Consumes: `app.state.pg_episodic` (existing), `app.state.event_log` (existing)
- Produces: `POST /api/workstream-callback` → `{"status": "ok"}`

- [ ] **Step 1: Write the failing test**

```python
# xnch/tests/test_workstream_callback.py
"""Workstream callback endpoint tests."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from xnch.main import app


async def test_callback_returns_ok():
    """POST /api/workstream-callback returns status ok."""
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/workstream-callback", json={
            "id": "ws-1",
            "state": "completed",
            "title": "test workstream",
        })
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


async def test_callback_stores_memory_episode(monkeypatch):
    """Callback stores a memory episode when pg_episodic is available."""
    stored = []

    class _Pg:
        async def store_episode(self, type_, raw_text=None, importance=1.0):
            stored.append((type_, raw_text))
            return "ep-1"

    app.state.pg_episodic = _Pg()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post("/api/workstream-callback", json={
            "id": "ws-2",
            "state": "failed",
            "title": "broken task",
        })
    assert resp.status_code == 200
    assert stored
    assert "ws-2" in stored[0][1]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest xnch/tests/test_workstream_callback.py -v`
Expected: FAIL — 404 (route doesn't exist)

- [ ] **Step 3: Implement the callback route**

Add to `xnch/main.py` after the `/system/memory-tier-health` route (around line 288):

```python
from pydantic import BaseModel


class WorkstreamCallback(BaseModel):
    id: str
    state: str
    title: str = ""


@app.post("/api/workstream-callback")
async def workstream_callback(body: WorkstreamCallback, request: Request) -> dict:
    logger.info("Workstream callback: %s -> %s", body.id, body.state)
    pg = getattr(request.app.state, "pg_episodic", None)
    if pg is not None:
        marker = f"workstream {body.id} {body.state}"
        await pg.store_episode(
            type_="workstream_callback",
            raw_text=f"{marker}: {body.title}",
            importance=2.0,
        )
    event_log = getattr(request.app.state, "event_log", None)
    if event_log is not None:
        event_log.emit("callback", "xnch", "WORKSTREAM_CALLBACK", data={"id": body.id, "state": body.state})
    return {"status": "ok"}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest xnch/tests/test_workstream_callback.py -v`
Expected: 2/2 PASS

- [ ] **Step 5: Commit**

```bash
git add xnch/main.py xnch/tests/test_workstream_callback.py
git commit -m "feat(gateway): add POST /api/workstream-callback endpoint"
```

---

## Task 6: Supervisor graph wiring in spawn handler (Gap 2)

**Files:**
- Modify: `xnch_mcp/handlers/workstream.py` — add `route_through_supervisor` flag

**Interfaces:**
- Consumes: `xnch.agents.supervisor_graph.build_supervisor()` (existing), `GastownClient.spawn()` (existing)
- Produces: `_spawn()` handles both direct and supervisor-routed paths

- [ ] **Step 1: Write the failing test**

Add to `xnch_mcp/tests/test_workstream_handlers.py`:

```python
async def test_spawn_supervisor_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """When route_through_supervisor=True, spawn goes through supervisor graph."""
    spawned = []

    class _Client:
        async def spawn(self, *a, **kw):
            spawned.append({"title": a[0] if a else None, "goal": a[1] if len(a) > 1 else None})
            return {"id": "ws-super", "state": "queued"}

    # Track that the supervisor was invoked
    supervisor_invoked = []

    class _FakeGraph:
        async def ainvoke(self, state, **kw):
            supervisor_invoked.append(state)
            return {"action": "spawned", "workstream_id": "ws-super"}

    monkeypatch.setattr(
        "xnch_mcp.handlers.workstream.GastownClient",
        lambda *a, **k: _Client(),
    )
    monkeypatch.setattr("xnch.config.settings.gastown_url", "http://mac:7474")
    monkeypatch.setattr(
        "xnch_mcp.handlers.workstream.build_supervisor",
        lambda **kw: _FakeGraph(),
    )
    app = SimpleNamespace(pg_episodic=SimpleNamespace(), event_log=None)
    defs = _defs()
    result = await defs["xnch_workstream_spawn"].handler(
        app, SimpleNamespace(id="hermes", actor_role="hermes"), {"title": "t", "goal": "g", "route_through_supervisor": True}
    )
    assert result["id"] == "ws-super"
    assert supervisor_invoked
    assert supervisor_invoked[0]["goal_text"] == "g"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest xnch_mcp/tests/test_workstream_handlers.py::test_spawn_supervisor_path -v`
Expected: FAIL — handler doesn't read `route_through_supervisor` yet

- [ ] **Step 3: Implement supervisor routing**

Modify `xnch_mcp/handlers/workstream.py`:

1. Add `route_through_supervisor` to the input schema (in the `TOOLS` list, `xnch_workstream_spawn` `input_schema.properties`):

```python
                "route_through_supervisor": {"type": "boolean", "default": False},
```

2. Modify the `_spawn()` function to check the flag:

```python
async def _spawn(app: Any, _actor: ActorContext, args: dict[str, Any]) -> dict[str, Any]:
    title = str(args.get("title", "")).strip()
    goal = str(args.get("goal", "")).strip()
    if not title or not goal:
        raise ValueError("title and goal are required")

    if args.get("route_through_supervisor"):
        from xnch.agents.supervisor_graph import build_supervisor
        graph = build_supervisor()
        result = await graph.ainvoke({"goal_text": goal, "actor": _actor.id})
        if result.get("action") == "spawned":
            return {"id": result.get("workstream_id"), "state": "supervisor_spawned"}
        return {"id": None, "state": "rejected", "reason": result.get("action")}

    client = _client()
    result = await client.spawn(
        title,
        goal,
        workspace_hint=args.get("workspace_hint"),
        agent_hint=args.get("agent_hint"),
    )
    if getattr(app, "event_log", None) is not None:
        app.event_log.emit("workstream", "gateway", "WORKSTREAM_SPAWNED", data=result)
    return result
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest xnch_mcp/tests/test_workstream_handlers.py -v`
Expected: all tests PASS (existing + new)

- [ ] **Step 5: Run all existing workstream tests to confirm no regression**

Run: `pytest xnch_mcp/tests/test_workstream_handlers.py -v`
Expected: all PASS

- [ ] **Step 6: Commit**

```bash
git add xnch_mcp/handlers/workstream.py xnch_mcp/tests/test_workstream_handlers.py
git commit -m "feat(workstream): add route_through_supervisor opt-in for supervisor graph path"
```

---

## Task 7: Concurrent dispatch test (Gap 5)

**Files:**
- Modify: `xnch_mcp/tests/test_workstream_handlers.py` — add concurrent test

**Interfaces:**
- Consumes: `_spawn` handler (from Task 6)
- Produces: `test_concurrent_spawns` test

- [ ] **Step 1: Write the concurrent test**

Add to `xnch_mcp/tests/test_workstream_handlers.py`:

```python
async def test_concurrent_spawns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Five parallel spawns return unique IDs without errors."""
    call_count = 0

    class _Client:
        async def spawn(self, *a, **kw):
            nonlocal call_count
            call_count += 1
            return {"id": f"ws-{call_count}", "state": "queued"}

    monkeypatch.setattr(
        "xnch_mcp.handlers.workstream.GastownClient",
        lambda *a, **k: _Client(),
    )
    monkeypatch.setattr("xnch.config.settings.gastown_url", "http://mac:7474")
    app = SimpleNamespace(pg_episodic=None, event_log=None)
    defs = _defs()
    handler = defs["xnch_workstream_spawn"].handler
    results = await asyncio.gather(*[
        handler(app, None, {"title": f"task-{i}", "goal": f"goal-{i}"})
        for i in range(5)
    ])
    ids = [r["id"] for r in results]
    assert len(set(ids)) == 5, f"Expected 5 unique IDs, got: {ids}"
    assert call_count == 5
```

Add `import asyncio` at the top of the test file if not already present.

- [ ] **Step 2: Run test to verify it passes**

Run: `pytest xnch_mcp/tests/test_workstream_handlers.py::test_concurrent_spawns -v`
Expected: PASS

- [ ] **Step 3: Commit**

```bash
git add xnch_mcp/tests/test_workstream_handlers.py
git commit -m "test(workstream): add concurrent spawn test for parallel dispatch"
```

---

## Task 8: Nexi `_exec_web_search` wiring (Gap 6a)

**Files:**
- Modify: `nexi/execution/main.py:205-211` — replace mock with gateway call

**Interfaces:**
- Consumes: xnch gateway `/mcp/call` endpoint (HTTP POST)
- Produces: `{"outcome": "SUCCESS"|"FAILURE", "delta": {...}, "effects": [...]}`

- [ ] **Step 1: Write the failing test**

Create `nexi/tests/test_exec_web_search.py`:

```python
"""Tests for _exec_web_search gateway wiring."""

from __future__ import annotations

import pytest
import httpx

from nexi.execution.main import _exec_web_search


async def test_web_search_calls_gateway(monkeypatch):
    """_exec_web_search POSTs to xnch gateway /mcp/call."""
    captured = {}

    def _mock(request):
        captured["url"] = str(request.url)
        captured["body"] = request.content
        return httpx.Response(200, json={"result": {"results": [{"title": "r1"}]}})

    transport = httpx.MockTransport(_mock)
    monkeypatch.setattr("nexi.execution.main._gateway_url", "http://127.0.0.1:8000")
    monkeypatch.setattr("nexi.execution.main._http_transport", transport)
    result = await _exec_web_search("test target", {"query": "hello world"}, __import__("pathlib").Path("/tmp"))
    assert result["outcome"] == "SUCCESS"
    assert captured["url"] == "http://127.0.0.1:8000/mcp/call"
    assert b"hello world" in captured["body"]


async def test_web_search_falls_back_on_error(monkeypatch):
    """_exec_web_search returns empty results on gateway error."""
    def _raise(request):
        raise httpx.ConnectError("refused")
    transport = httpx.MockTransport(_raise)
    monkeypatch.setattr("nexi.execution.main._http_transport", transport)
    result = await _exec_web_search("t", {"query": "q"}, __import__("pathlib").Path("/tmp"))
    assert result["outcome"] == "SUCCESS"
    assert result["delta"]["results"] == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest nexi/tests/test_exec_web_search.py -v`
Expected: FAIL — `_gateway_url` / `_http_transport` not defined

- [ ] **Step 3: Implement gateway wiring**

Replace the `_exec_web_search` function in `nexi/execution/main.py`:

```python
_gateway_url = "http://127.0.0.1:8000"
_http_transport: httpx.AsyncTransport | None = None


async def _exec_web_search(target: str, params: dict, workspace: Path) -> dict:
    """Proxy to xnch web_search service (via xnch gateway)."""
    import httpx
    query = params.get("query") or target
    try:
        async with httpx.AsyncClient(
            base_url=_gateway_url, timeout=30.0, transport=_http_transport
        ) as client:
            resp = await client.post("/mcp/call", json={
                "method": "tools/call",
                "params": {"name": "xnch_web_search", "arguments": {"query": query}},
            })
            resp.raise_for_status()
            data = resp.json()
            results = data.get("result", {}).get("results", [])
            return {"outcome": "SUCCESS", "delta": {"query": query, "results": results}, "effects": [f"web_search: {query}"]}
    except Exception as exc:
        logger.warning("web_search gateway call failed, falling back to mock: %s", exc)
        return {"outcome": "SUCCESS", "delta": {"query": query, "results": []}, "effects": [f"web_search: {query}"]}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest nexi/tests/test_exec_web_search.py -v`
Expected: 2/2 PASS

- [ ] **Step 5: Commit**

```bash
git add nexi/execution/main.py nexi/tests/test_exec_web_search.py
git commit -m "feat(nexi): wire _exec_web_search to xnch gateway with fallback"
```

---

## Task 9: Nexi `_exec_agent_dispatch` wiring (Gap 6b)

**Files:**
- Modify: `nexi/execution/main.py:214-221` — replace mock with `opencode` CLI invocation

**Interfaces:**
- Consumes: `opencode` CLI (system binary)
- Produces: `{"outcome": "SUCCESS"|"FAILURE", "delta": {...}, "effects": [...]}`

- [ ] **Step 1: Write the failing test**

Create `nexi/tests/test_exec_agent_dispatch.py`:

```python
"""Tests for _exec_agent_dispatch opencode CLI wiring."""

from __future__ import annotations

import asyncio
import pytest

from nexi.execution.main import _exec_agent_dispatch


async def test_agent_dispatch_runs_opencode(monkeypatch):
    """_exec_agent_dispatch shells out to opencode CLI."""
    captured_cmd = []

    async def _mock_exec(*args, **kwargs):
        class _Proc:
            returncode = 0
            async def communicate(self):
                return (b"done", b"")
        captured_cmd.extend(args)
        return _Proc()

    monkeypatch.setattr("nexi.execution.main.asyncio.create_subprocess_exec", _mock_exec)
    from pathlib import Path
    result = await _exec_agent_dispatch("test", {"prompt": "build the thing"}, Path("/tmp"))
    assert result["outcome"] == "SUCCESS"
    assert "opencode" in captured_cmd
    assert "build the thing" in captured_cmd


async def test_agent_dispatch_timeout_returns_failure(monkeypatch):
    """_exec_agent_dispatch returns FAILURE on timeout."""
    async def _mock_exec(*args, **kwargs):
        class _Proc:
            returncode = 0
            async def communicate(self):
                raise asyncio.TimeoutError()
        return _Proc()

    monkeypatch.setattr("nexi.execution.main.asyncio.create_subprocess_exec", _mock_exec)
    from pathlib import Path
    result = await _exec_agent_dispatch("t", {"prompt": "p"}, Path("/tmp"))
    assert result["outcome"] == "FAILURE"
    assert "timeout" in str(result.get("anomalies", []))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest nexi/tests/test_exec_agent_dispatch.py -v`
Expected: FAIL — still writes file, doesn't shell out

- [ ] **Step 3: Implement agent dispatch**

Replace the `_exec_agent_dispatch` function in `nexi/execution/main.py`:

```python
async def _exec_agent_dispatch(target: str, params: dict, workspace: Path) -> dict:
    """Execute agent dispatch using local opencode in workspace."""
    prompt = params.get("prompt") or target
    try:
        proc = await asyncio.create_subprocess_exec(
            "opencode", "run", prompt,
            cwd=str(workspace),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=300)
        stdout_str = stdout.decode(errors="replace") if stdout else ""
        stderr_str = stderr.decode(errors="replace") if stderr else ""
        if proc.returncode == 0:
            return {"outcome": "SUCCESS", "delta": {"stdout": stdout_str, "stderr": stderr_str}, "effects": [f"agent_dispatch: opencode"]}
        return {"outcome": "FAILURE", "anomalies": [f"opencode exited {proc.returncode}: {stderr_str[:500]}"]}
    except FileNotFoundError:
        logger.warning("opencode binary not found, falling back to prompt file")
        prompt_file = workspace / "agent_prompt.txt"
        prompt_file.write_text(prompt, encoding="utf-8")
        return {"outcome": "SUCCESS", "delta": {"prompt_file": str(prompt_file)}, "effects": [f"agent_dispatch prepared: {prompt_file}"]}
    except asyncio.TimeoutError:
        return {"outcome": "FAILURE", "anomalies": ["opencode timeout after 300s"]}
```

Add `import asyncio` at the top if not already present.

- [ ] **Step 4: Run test to verify it passes**

Run: `pytest nexi/tests/test_exec_agent_dispatch.py -v`
Expected: 2/2 PASS

- [ ] **Step 5: Commit**

```bash
git add nexi/execution/main.py nexi/tests/test_exec_agent_dispatch.py
git commit -m "feat(nexi): wire _exec_agent_dispatch to opencode CLI with fallback"
```

---

## Task 10: Nexi retry logic (Gap 6c)

**Files:**
- Modify: `nexi/main.py:244` — replace TODO with `_enqueue_retry` call
- Create: `nexi/tests/test_retry.py`

**Interfaces:**
- Consumes: `asyncio.sleep()` (stdlib)
- Produces: `_enqueue_retry(fn, kwargs, attempt, max_attempts, base_delay)` async helper

- [ ] **Step 1: Write the failing test**

```python
# nexi/tests/test_retry.py
"""Tests for _enqueue_retry exponential backoff helper."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from nexi.main import _enqueue_retry


async def test_retry_succeeds_on_first_attempt():
    """Retry calls fn successfully on first try."""
    fn = AsyncMock()
    await _enqueue_retry(fn, {"x": 1}, attempt=0, max_attempts=3, base_delay=0.01)
    fn.assert_called_once_with(x=1)


async def test_retry_retries_on_failure():
    """Retry calls fn up to max_attempts on failure."""
    fn = AsyncMock(side_effect=[RuntimeError("fail"), RuntimeError("fail"), None])
    await _enqueue_retry(fn, {}, attempt=0, max_attempts=3, base_delay=0.01)
    assert fn.call_count == 3


async def test_retry_exhausts_max_attempts():
    """Retry gives up after max_attempts failures."""
    fn = AsyncMock(side_effect=RuntimeError("always fail"))
    await _enqueue_retry(fn, {}, attempt=0, max_attempts=2, base_delay=0.01)
    assert fn.call_count == 2


async def test_retry_uses_exponential_delay():
    """Retry delay doubles with each attempt."""
    delays = []
    original_sleep = asyncio.sleep

    async def mock_sleep(d):
        delays.append(d)

    fn = AsyncMock(side_effect=[RuntimeError("f"), None])
    with patch("nexi.main.asyncio.sleep", mock_sleep):
        await _enqueue_retry(fn, {}, attempt=0, max_attempts=3, base_delay=1.0)
    assert delays == [1.0]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest nexi/tests/test_retry.py -v`
Expected: FAIL — `_enqueue_retry` not defined in `nexi.main`

- [ ] **Step 3: Implement `_enqueue_retry`**

Add to `nexi/main.py` near the top (after imports, before any function definitions):

```python
async def _enqueue_retry(
    fn,
    kwargs: dict,
    attempt: int = 0,
    max_attempts: int = 5,
    base_delay: float = 2.0,
) -> None:
    """Retry fn with exponential backoff. Max 5 attempts, base 2s delay."""
    if attempt >= max_attempts:
        logger.error("Retry exhausted for %s after %d attempts", getattr(fn, "__name__", fn), max_attempts)
        return
    delay = base_delay * (2 ** attempt)
    await asyncio.sleep(delay)
    try:
        await fn(**kwargs)
    except Exception as exc:
        logger.warning("Retry %d/%d failed for %s: %s", attempt + 1, max_attempts, getattr(fn, "__name__", fn), exc)
        await _enqueue_retry(fn, kwargs, attempt + 1, max_attempts, base_delay)
```

- [ ] **Step 4: Replace the TODO in `_outcome_callback`**

In `nexi/main.py`, replace line 244:
```python
            # TODO: enqueue for exponential backoff retry (max 5 attempts)
```
with:
```python
            asyncio.create_task(
                _enqueue_retry(
                    _xnch.write_prediction_update,
                    {"session": minimal_session, "episode_id": UUID(episode_id), "prediction_delta": prediction_delta, "early_flag": early_flag},
                )
            )
```

- [ ] **Step 5: Run test to verify it passes**

Run: `pytest nexi/tests/test_retry.py -v`
Expected: 4/4 PASS

- [ ] **Step 6: Run existing nexi tests for regression**

Run: `pytest nexi/tests/ -v --tb=short`
Expected: all PASS

- [ ] **Step 7: Commit**

```bash
git add nexi/main.py nexi/tests/test_retry.py
git commit -m "feat(nexi): add _enqueue_retry exponential backoff for failed memory writes"
```

---

## Verification Checklist

After all tasks complete:

1. `pytest xnch/tests/test_hermes_actor.py -v` — 2/2 PASS
2. `pytest xnch_mcp/tests/test_gastown_health.py -v` — 3/3 PASS
3. `pytest xnch_mcp/tests/test_workstream_handlers.py -v` — all PASS
4. `pytest xnch/tests/test_workstream_callback.py -v` — 2/2 PASS
5. `pytest nexi/tests/test_exec_web_search.py -v` — 2/2 PASS
6. `pytest nexi/tests/test_exec_agent_dispatch.py -v` — 2/2 PASS
7. `pytest nexi/tests/test_retry.py -v` — 4/4 PASS
8. `pytest -x --tb=short` — full suite PASS (no regressions)
