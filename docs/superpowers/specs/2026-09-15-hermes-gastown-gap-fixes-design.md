# Hermes + Gas Town Integration Gap Fixes

**Date**: 2026-09-15
**Scope**: 6 gaps across hermes, Gas Town bridge, xnch gateway, nexi execution engine

## Overview

Fix all identified gaps in the hermes ↔ Gas Town ↔ xnchSystems integration. Changes span three subsystems: the xnch gateway (trust, supervisor, callback), the Gas Town bridge server (health, callback), and the nexi execution engine (TODO stubs).

---

## Gap 1: Trust Tier Mismatch (test vs auth.py)

**Problem**: `xnch_mcp/auth.py:11` maps `TRUSTED_AGENT → T2_EXEC`, but `xnch/tests/test_hermes_actor.py:14-15` asserts `T1_WRITE`. The production code is correct — hermes was upgraded to T2_EXEC to enable `xnch_workstream_spawn` (a T2 tool).

**Changes**:

| File | Change |
|------|--------|
| `xnch/tests/test_hermes_actor.py:14-15` | Assert `ToolTier.T2_EXEC` instead of `ToolTier.T1_WRITE`. Update docstring from "new agents get at most T1" to "hermes is upgraded to T2 for workstream spawning". |

**Verification**: `pytest xnch/tests/test_hermes_actor.py` passes.

---

## Gap 2: Supervisor Graph Wiring (both paths)

**Problem**: `xnch/agents/supervisor_graph.py` is built and tested but never wired into the gateway. Hermes calls `xnch_workstream_spawn` directly. Need both: direct dispatch (default) and supervisor-routed dispatch (opt-in).

**Changes**:

| File | Change |
|------|--------|
| `xnch_mcp/handlers/workstream.py` | Add optional `route_through_supervisor: bool` field to `xnch_workstream_spawn` input schema. In `_spawn()`, when `route_through_supervisor=True`, import `build_supervisor`, build the graph, invoke it with `{"goal_text": goal, "actor": actor.id}`, handle the `interrupt()` result (HITL approval), and only proceed to GastownClient dispatch if approved. When `False` (default), current behavior unchanged. |
| `xnch/agents/supervisor_graph.py` | No changes needed — already supports the `{goal_text, actor}` input contract. |

**Flow when `route_through_supervisor=True`**:
```
spawn called → build_supervisor() → graph.ainvoke({goal_text, actor})
  → decide: regex match → action="awaiting_approval"
  → gate: interrupt({type: "workstream_spawn", ...})
    → HITL approval via /approvals/* endpoint
    → resume with True → _spawn_tool → GastownClient.spawn()
    → resume with False → action="rejected"
```

**Flow when `route_through_supervisor=False`** (default):
```
spawn called → GastownClient.spawn() directly (current behavior)
```

**Verification**: Existing `test_workstream_handlers.py` tests still pass (default path). Add new test for `route_through_supervisor=True` path.

---

## Gap 3: Post-Completion Callback

**Problem**: No mechanism for Gas Town to notify xnch when a workstream finishes. Hermes must poll manually.

**Changes**:

### Gas Town bridge (`clients/gastown/serve.py`)

| Change | Detail |
|--------|--------|
| Spawn request body | Add optional `callback_url: str` field. Stored in workstream registry entry. |
| `_poll_states()` | When a workstream transitions to `completed` or `failed`, if `callback_url` is set, fire `POST callback_url` with `{"id": ws_id, "state": ws["state"], "title": ws.get("title")}` in a fire-and-forget thread. Max 3 retries with 2s backoff on transport errors. |

### xnch gateway

| File | Change |
|------|--------|
| `xnch/main.py` | Add `POST /api/workstream-callback` route. Accepts `{id, state, title}`. Logs the callback. Optionally stores a memory episode via `pg_episodic.store_episode()` if `pg_episodic` is available. Returns `{status: "ok"}`. No auth required (callback is internal, from Gas Town on the same network). |

**Verification**: Manual test: spawn a workstream with `callback_url`, let it complete, verify the callback fires.

---

## Gap 4: Gas Town Health Endpoint

**Problem**: `serve.py` has no `/healthz`. Liveness check relies on root URL returning 404 — fragile.

**Changes**:

| File | Change |
|------|--------|
| `clients/gastown/serve.py` | Add `GET /healthz` handler (no auth required). Returns `{"status": "ok", "gt_available": bool}` where `gt_available` is `_gt_exists()`. |
| `xnch_mcp/gastown.py` | Add `async health(self) -> bool` method to `GastownClient`. GETs `/healthz`, returns `True` if 200 + `{"status": "ok"}`. |

**Verification**: `curl http://localhost:7474/healthz` returns `{"status": "ok", "gt_available": true}`.

---

## Gap 5: Concurrent Dispatch Test

**Problem**: `test_workstream_handlers.py` only tests single sequential spawns. No verification that concurrent spawns work correctly.

**Changes**:

| File | Change |
|------|--------|
| `xnch_mcp/tests/test_workstream_handlers.py` | Add `test_concurrent_spawns`: monkeypatch `GastownClient.spawn` to return unique IDs, fire 5 parallel `_spawn` calls via `asyncio.gather`, assert all 5 return unique IDs and no exceptions. |

**Verification**: `pytest xnch_mcp/tests/test_workstream_handlers.py -k concurrent` passes.

---

## Gap 6: Nexi TODO Stubs

**Problem**: Three incomplete stubs in the nexi execution engine.

### 6a: `_exec_web_search` (`nexi/execution/main.py:209`)

**Change**: Wire to xnch gateway. Make an HTTP POST to `http://127.0.0.1:8000/mcp/call` with JSON-RPC body `{"method": "tools/call", "params": {"name": "xnch_web_search", "arguments": {"query": query}}}`. Use `httpx.AsyncClient`. If the gateway returns an error or the tool doesn't exist, fall back to the current mock behavior with a logged warning.

### 6b: `_exec_agent_dispatch` (`nexi/execution/main.py:217`)

**Change**: Shell out to `opencode` CLI in the workspace directory:
```python
proc = await asyncio.create_subprocess_exec(
    "opencode", "run", prompt,
    cwd=str(workspace),
    stdout=asyncio.subprocess.PIPE,
    stderr=asyncio.subprocess.PIPE,
)
stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=300)
```
Return the output as the result delta. On timeout or failure, return `outcome: "FAILURE"` with the error.

### 6c: Retry logic (`nexi/main.py:244`)

**Change**: Add a module-level `_retry_queue: list[tuple[callable, dict, int]]` and an async helper:
```python
async def _enqueue_retry(fn, kwargs, attempt=0, max_attempts=5, base_delay=2.0):
    if attempt >= max_attempts:
        logger.error("Retry exhausted for %s", fn.__name__)
        return
    delay = base_delay * (2 ** attempt)
    await asyncio.sleep(delay)
    try:
        await fn(**kwargs)
    except Exception as exc:
        logger.warning("Retry %d/%d failed: %s", attempt + 1, max_attempts, exc)
        await _enqueue_retry(fn, kwargs, attempt + 1, max_attempts, base_delay)
```
Replace the TODO at line 244 with `_enqueue_retry(_write_callback, callback_kwargs)`.

**Verification**: Existing nexi tests pass. New unit test for `_enqueue_retry` with mocked sleep and function.

---

## Files Modified (summary)

| # | File | Gap |
|---|------|-----|
| 1 | `xnch/tests/test_hermes_actor.py` | 1 |
| 2 | `xnch_mcp/handlers/workstream.py` | 2 |
| 3 | `clients/gastown/serve.py` | 3, 4 |
| 4 | `xnch/main.py` | 3 |
| 5 | `xnch_mcp/gastown.py` | 4 |
| 6 | `xnch_mcp/tests/test_workstream_handlers.py` | 2, 5 |
| 7 | `nexi/execution/main.py` | 6a, 6b |
| 8 | `nexi/main.py` | 6c |

## Risk Assessment

- **Gap 1** (test fix): Zero risk — test-only change.
- **Gap 2** (supervisor wiring): Low risk — default path unchanged. New `route_through_supervisor` flag is opt-in.
- **Gap 3** (callback): Low risk — fire-and-forget, no blocking. Callback endpoint is internal-only.
- **Gap 4** (health): Zero risk — additive endpoint, no existing behavior changed.
- **Gap 5** (concurrent test): Zero risk — test-only addition.
- **Gap 6** (nexi stubs): Medium risk — replacing mock behavior with real implementations. Each stub has a graceful fallback if the real service is unavailable.
