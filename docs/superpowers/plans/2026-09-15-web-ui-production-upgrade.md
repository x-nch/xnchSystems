# Web UI Production Upgrade Plan (frozen)

- Status: frozen (pre-implementation)
- Date: 2026-09-15
- Scope: `web/` — operator console + public (marketing) site
- Basis: audit of `web/` at master (`b4272c0`) + `xnch` submodule at `f991e5f` + origin branches (`feat/apex-ui-backend`), design reference `web/xnchSystems-Public-Site.png`
- Rule: this document freezes intent. Discoveries during execution amend it here, not in chat-only decisions.

## 1. Visual Audit & Design Parsing

Target identity (from `xnchSystems-Public-Site.png`): the updated public-site editorial
identity — near-black ground `#0c0f14`, chartreuse functional accent `#c8ff00` used only
for actions/live state, data-dense mono labels, hairline grid/noise texture layers,
disciplined section rhythm. Treatment (grain + scanlines + vignette) confined to
marketing per `web/src/styles/marketing.css` tokens and `contrast.test.ts` guardrails.
The reference is a system spec, not decoration.

Current-state deltas vs. reference:

| Issue | Location | Severity |
|---|---|---|
| Marketing noise/glitch/sweep layers updated in isolation; no shared token contract with operator shell | `marketing.css` vs `globals.css` | Medium (brand drift) |
| Operator views use ad-hoc Tailwind colors (`emerald-400`, `red-950/40`, `amber-200`) instead of `--state-healthy` / `--destructive` / `--state-degraded` tokens | `src/app/(operator)/agents/page.tsx:86-88,105` | High |
| Several operator views (agents, workflows) have no owned scroll container: `space-y-6 p-4` under `main` rendered `overflow-hidden` in `app-shell.tsx:25`, so tall content is unreachable below the fold | `agents/page.tsx:59`, `workflows/page.tsx` | **Critical** |
| Deprecated Apex utilities (`glow-*`, `hud-grid`, scanlines, vignette) still referenced by views; they are no-op stubs in `globals.css:229-251`, so remnants render unstyled | `globals.css:229-251` | Medium |
| Graph/network canvases lack empty-state and virtualization strategy for heavy graphs | `src/components/graph/`, `src/components/network/` | High |

Stub/dummy mapping: the drag-drop workflow canvas editor and step library assume live
workflow CRUD the backend no longer provides; re-scope (§2), do not restyle in place.

## 2. Git & Backend Delta Analysis

Backend (`xnch` @ `f991e5f`) moved ahead of frontend. Broken / missing handlers:

1. **Workflow machinery removed** (`f991e5f`): `workflow_store` → in-memory
   `approval_store`; goal/workflow routing deleted. `xnch/routes/workflows.py` exposes
   ONLY `/approvals` (list / get / decide / events).
   - Dead frontend calls: `src/lib/api/workflows.ts:104-133`
     (`listWorkflows`, `getWorkflow`, `createWorkflow`, `updateWorkflow`,
     `deleteWorkflow`, `runWorkflow`, `listRuns`) → guaranteed 404.
   - Affected views: `workflows-view.tsx`, `canvas/workflow-canvas-editor.tsx`,
     zustand `workflow-store.ts` (orphaned).
   - Aligned (needs no rewrite): `decideApproval` vs backend `ApprovalDecideRequest`.
2. **`/mcp/call` requires `X-MCP-Token`** (`e7b755c`, `a4a53ce`, `12f328f`). Frontend
   `client.ts:20-34` sends only `Authorization` + `X-Actor-Role` → Tools page fails.
3. **`/graph/stream` is now an SSE relay for remote-memory mode** (`1a46511`).
   Frontend parser exists (`client.ts:171-224`); verify new envelope + add
   reconnect/backoff semantics matching the relay.
4. **Workstream supervisor + HITL interrupt** (`5406966`): new producer/payload shapes
   flow into `/approvals` from LangGraph interrupts. `ApprovalDTO` must tolerate the new
   payload variants; `/approvals/{id}/events` (SSE) is unconsumed by the UI and should
   drive decided-state sync instead of blind polling.
5. **MCP surface growth** (`origin/feat/apex-ui-backend`): `xnch_workstream_spawn` (T2),
   `xnch_workstream_status` (T0), 18-agent roster, dynamic persona + per-task model
   router. Tools panel needs trust-tier badges + capability manifest rendering.
6. **Still-valid surfaces (no action):** `/health`, `/system/*`, `/nexi/*`, `/memory/*`
   REST; observability surfaces (`/observability/hitl`, `/inference`) match frontend panels.

## 3. Production-Grade Architecture Plan

### Scroll & layout engineering
- Hard layout contract: every operator view mounts inside `<main>` (`overflow-hidden`,
  `app-shell.tsx:25`) and MUST own exactly one scroll container — a shared `view-scroll`
  utility (`min-h-0 flex-1 overflow-y-auto`) plus `sticky` toolbars.
- Canvas views (graph / network / workflow-canvas) are exception-only full-bleed
  surfaces with no page scroll.
- Lists that can exceed ~200 items (approvals history, graph entities, MCP tools) get
  virtualized rows or cursor-paginated increments (TanStack `useInfiniteQuery`). Never
  a full DOM render of a graph page.

### State hardening
- Route-level `error.tsx` / `loading.tsx` per `(operator)` route group (currently ZERO —
  any render throw white-screens the whole shell). Error view renders by `ApiError.status`
  (401 → re-auth prompt; reuse existing 503 gateway-banner pattern).
- Skeleton system: extend existing `.skeleton` shimmer to per-view skeleton shapes.
- Migrate `agents` page from 5s `setInterval` + `useState` to `useQuery` (5s stale-time);
  then unify polling cadence in one tuned plugin.
- Optimistic decisions: approve/reject gains onMutate optimistic status with rollback on
  failure; consume `/approvals/{id}/events` SSE for decided-state sync.
- Chat streaming: harden `chat-store` for out-of-order frames, abort-on-unmount, and
  reconnect (backend envelope already supports `delta`/`tool_call`/`tool_result`).

## 4. Phased Implementation Roadmap

### Phase 1 — Core foundation & layout (sprint 1)
1. Scroll contract + `view-scroll` utility applied to all operator routes.
2. Route-group `error.tsx` / `loading.tsx` + global `not-found`.
3. Token consolidation: fold marketing tokens into a shared base palette reference;
   purge legacy Apex utilities and their call-sites.
4. Visual QA of every operator page against `xnchSystems-Public-Site.png`
   (spacing, mono-label discipline, state-token colors; remove raw emerald/red classes).

### Phase 2 — State overhaul & backend integration (sprint 2–3)
1. `X-MCP-Token` plumbing in `buildHeaders` (settings-store credential + gateway
   proxy passthrough) — unblocks the Tools page.
2. Excise dead workflow CRUD from `workflows.ts`; re-scope the canvas editor to a
   read-only supervisor-graph / workstream surface backed by `xnch_workstream_status`.
3. Adopt LangGraph HITL approval payload variants + `/approvals/{id}/events` SSE.
4. `agents` page → react-query.
5. Contract tests mirroring `api/gateway/[...path]/route.test.ts` for every touched
   endpoint.

### Phase 3 — UX polish & robustness (sprint 4)
1. Optimistic approval decisions with undo (reuse existing undo-toast path).
2. Virtualized / infinite lists (graph entities, tools, approvals history).
3. Form validation; retain idempotency-key semantics on decide.
4. `prefers-reduced-motion` sweep on new canvases (existing rule set in `globals.css`).
5. Extend `contrast.test.ts` to any new tokenized colors.
6. E2E green: spend→commit→bridge chain incl. approvals flow soak (ref
   `2026-09-13-gastown-hermes-integration.md` runbook).

## Verification gates
- [ ] `cd web && npm run build && npm run lint` clean
- [ ] `cd web && npx vitest run` green (incl. new contract tests)
- [ ] Zero dead `/workflows` fetch calls remain (grep gate)
- [ ] `X-MCP-Token` present on all `/mcp/call` traffic
- [ ] Every operator route has error/loading boundaries and one scroll owner
