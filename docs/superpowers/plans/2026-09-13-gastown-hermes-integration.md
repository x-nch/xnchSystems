# Gastown ↔ Gateway Integration + Hermes Soak Completion Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the Hermes soak on node-b, wire the gateway token, verify the full GT dispatch path through the bridge, then retire the agent-runner (M3.4).

**Architecture:** Three phases. Phase A completes Hermes soak verification on node-b (cron trace + skills). Phase B does secrets hygiene (token rotation + sanitized commit). Phase C wires the gateway token and verifies the bridge→bead→convoy→sling dispatch end-to-end, unblocking M3.4 retirement.

**Tech Stack:** launchd (macOS), hermes 0.19.0 (node-b, systemd), `gt`/`bd` (Gas Town 1.1.0 / beads 1.2.2), Python 3.13 stdlib http.server bridge (`clients/gastown/serve.py`), ssh to node-a/node-b.

**Spec:** docs/runbooks/gastown-deploy.md + docs/runbooks/hermes-deploy.md; prior specs at docs/superpowers/plans/2026-09-12-agentic-layer-execution-plan.md

## Global Constraints

- Tokens NEVER enter the repo. `~/.xnch/gastown.env`, `~/.xnch/hermes.env`, `~/.hermes/config.yaml` stay local/uncommitted. Only `.example` templates + the `.sh` script may be committed.
- Bridge auth: Bearer token in `XNCH_GASTOWN_TOKEN` (~/.xnch/gastown.env on Mac) MUST equal `XNCH_MCP_HTTP_TOKEN` on gateway host (192.168.1.10:8001).
- Bridge must run under `com.xnch.gastown.plist` (KeepAlive=true), listening on 127.0.0.1:7474. Do not run manually in a terminal.
- Hermes actions flow ONLY through `xnch_*`/`am_*` MCP tools (T0/T1; T2 `store_note` must 403).
- All repo changes: Python 3.13 conventions per AGENTS.md (modern unions, Annotated fields, snake_case).
- Working directory on Mac: /Users/xnch/xnchSystems. Remote hosts: x-nch@192.168.1.10 (gateway), node-b.

---

### Task 1: Hermes soak — manual cron trigger + DecisionLedger trace (node-b)

**Files:**
- Modify: none (runtime verification only)
- Read: `infra/no-k3s/node-b/hermes.service`, `docs/runbooks/hermes-deploy.md`

**Interfaces:**
- Consumes: hermes daemon (PID active), cron job `a2d6c649463c` (xnch_health_probe), `~/.hermes/config.yaml`
- Produces: DecisionLedger trace ID proving the full automation cycle (recall → tool exec → 403 on T2). Later tasks reference soak-complete as a gate.

- [ ] **Step 1: Trigger the cron manually over ssh**

```bash
ssh x-nch@node-b 'hermes cron run a2d6c649463c'
```

Expected: exit 0; output confirms a queued/started run.

- [ ] **Step 2: Wait ~2 min, then read the DecisionLedger trace**

```bash
ssh x-nch@node-b 'journalctl --user -u hermes --since "5 minutes ago" --no-pager | grep -Ei "decision|ledger|trace|xnch_health" | tail -40'
```

Expected: entries showing the automation cycle. If the ledger has a CLI/DB, also check:

```bash
ssh x-nch@node-b 'hermes ledger list --limit 5 2>/dev/null || ls ~/.hermes/ledger* 2>/dev/null || find ~/.hermes -name "*.db" 2>/dev/null'
```

- [ ] **Step 3: Verify the trace contains recall + tool exec + T2 403**

Check the trace content for three markers: (a) a memory recall call, (b) a successful `xnch_health` execution, (c) any T2 attempt returning 403 with the deprecation message. If (c) never occurred naturally, it is acceptable — Task 1 sign-off requires only (a)+(b); the 403 path was already verified 2026-09-12. Record findings in the runbook soak section.

- [ ] **Step 4: If no trace exists — diagnose before proceeding**

```bash
ssh x-nch@node-b 'journalctl --user -u hermes --since "5 minutes ago" --no-pager | grep -Ei "error|fatal|exception" | tail -20'
```

If FATAL/exception: fix root cause, restart `hermes.service`, re-run Steps 1–3. Do NOT mark soak complete without a real trace.

- [ ] **Step 5: Record result in hermes-deploy.md**

Append to `docs/runbooks/hermes-deploy.md` under Soak Follow-up: date, cron job id, trace id/marker lines, PASS. Commit:

```bash
git add docs/runbooks/hermes-deploy.md
git commit -m "docs(hermes): record DecisionLedger soak trace for xnch_health_probe"
```

---

### Task 2: Generate Hermes skills (node-b)

**Files:**
- Create (remote, uncommitted): `/home/x-nch/.xnch/hermes-skills/*`
- Read: `scripts/gen_agent_skills.py`

**Interfaces:**
- Consumes: `scripts/gen_agent_skills.py` in repo (pulled to node-b working copy)
- Produces: skill files at `/home/x-nch/.xnch/hermes-skills/` that Task 3's re-run cron should consume.

- [ ] **Step 1: Run the generator**

```bash
ssh x-nch@node-b 'cd ~/xnchSystems && python3 scripts/gen_agent_skills.py --out /home/x-nch/.xnch/hermes-skills'
```

Expected: exit 0; files written to the output dir.

- [ ] **Step 2: Verify skill files are non-empty and well-formed**

```bash
ssh x-nch@node-b 'ls -la /home/x-nch/.xnch/hermes-skills/ && find /home/x-nch/.xnch/hermes-skills -name "*.md" -size +0 | wc -l'
```

Expected: >0 files, count > 0.

- [ ] **Step 3: Confirm hermes picks up the skills dir**

If `~/.hermes/config.yaml` has a skills path setting, ensure it points at `/home/x-nch/.xnch/hermes-skills` (edit via ssh if needed), then restart:

```bash
ssh x-nch@node-b 'systemctl --user restart hermes && sleep 5 && systemctl --user is-active hermes'
```

Expected: `active`.

---

### Task 3: Soak sign-off — post-skills cron run (node-b)

**Files:**
- Modify: `docs/runbooks/hermes-deploy.md`

**Interfaces:**
- Consumes: skills from Task 2, cron job from Task 1
- Produces: final soak PASS. Gates Phase C.

- [ ] **Step 1: Trigger cron again post-skills**

```bash
ssh x-nch@node-b 'hermes cron run a2d6c649463c'
```

- [ ] **Step 2: Verify trace shows skill-informed cycle**

```bash
ssh x-nch@node-b 'journalctl --user -u hermes --since "5 minutes ago" --no-pager | grep -Ei "skill|decision|ledger" | tail -30'
```

Expected: new ledger entry; skill reference if hermes logs skill usage. Absence of skill logs is a soft warning, not a hard fail — record it either way.

- [ ] **Step 3: Mark soak follow-up DONE in runbook and commit**

Edit `docs/runbooks/hermes-deploy.md`: flip soak items from ⚠️ to ✅ with dates.

```bash
git add docs/runbooks/hermes-deploy.md
git commit -m "docs(hermes): soak follow-up complete (cron trace + skills)"
```

---

### Task 4: Rotate Gastown token + sanitized config commit (Mac)

**Files:**
- Create: `clients/gastown/gastown.env.example`
- Create: `clients/gastown/xnch-mcp.sh` (copy of node-b's `/home/x-nch/.bin/xnch-mcp.sh`, sanitized)
- Modify: `~/.xnch/gastown.env` (local only — never committed)

**Interfaces:**
- Consumes: existing token `439a40566be787977d6851bc9022037f` (compromised: pasted in plaintext in chat/memory)
- Produces: new token in `~/.xnch/gastown.env`; `XNCH_GASTOWN_TOKEN=<new>` is the exact value later tasks write to the gateway as `XNCH_MCP_HTTP_TOKEN`.

- [ ] **Step 1: Generate a new token**

```bash
openssl rand -hex 16
```

Expected: 32-char hex string. Use it in the next step (call it $NEW_TOKEN).

- [ ] **Step 2: Update local env file (NOT in repo)**

```bash
NEW_TOKEN=$(openssl rand -hex 16)
printf 'XNCH_GASTOWN_URL=http://localhost:7474\nXNCH_GASTOWN_TOKEN=%s\n' "$NEW_TOKEN" > ~/.xnch/gastown.env
chmod 600 ~/.xnch/gastown.env
```

Expected: file rewritten, perms 600. Old token is now dead.

- [ ] **Step 3: Restart bridge so it reads the new token**

```bash
launchctl bootout gui/$(id -u)/com.xnch.gastown 2>/dev/null; sleep 2
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.xnch.gastown.plist
sleep 3
lsof -iTCP:7474 -sTCP:LISTEN
```

Expected: a Python PID listening on 127.0.0.1:7474.

- [ ] **Step 4: Verify auth works with new token, fails with old**

```bash
T=$(grep XNCH_GASTOWN_TOKEN ~/.xnch/gastown.env | cut -d= -f2)
curl -s -o /dev/null -w "%{http_code}\n" -H "Authorization: Bearer $T" http://localhost:7474/api/workstreams
curl -s -o /dev/null -w "%{http_code}\n" -H "Authorization: Bearer 439a40566be787977d6851bc9022037f" http://localhost:7474/api/workstreams
```

Expected: `200` then `401`.

- [ ] **Step 5: Create sanitized template + script for repo**

Write `clients/gastown/gastown.env.example`:

```bash
# Copy to ~/.xnch/gastown.env and fill in.
# XNCH_GASTOWN_TOKEN must equal XNCH_MCP_HTTP_TOKEN on the gateway host.
XNCH_GASTOWN_URL=http://localhost:7474
XNCH_GASTOWN_TOKEN=<openssl rand -hex 16>
```

Then copy the node-b helper script into the repo after scrubbing any embedded tokens:

```bash
scp x-nch@node-b:/home/x-nch/.bin/xnch-mcp.sh clients/gastown/xnch-mcp.sh
chmod +x clients/gastown/xnch-mcp.sh
grep -n "TOKEN\|token\|Bearer" clients/gastown/xnch-mcp.sh
```

If the script embeds a token literal, replace it with `${XNCH_MCP_TOKEN:?set in ~/.xnch/hermes.env}` before committing.

- [ ] **Step 6: Verify no secrets staged, then commit**

```bash
git add clients/gastown/gastown.env.example clients/gastown/xnch-mcp.sh
git diff --cached | grep -Ei "[0-9a-f]{32}" && echo "LEAK: 32-hex in staged diff — STOP" || echo "clean"
```

Expected: `clean`. Then:

```bash
git commit -m "feat(gastown): sanitized env template and mcp helper script"
```

---

### Task 5: Wire gateway token (gateway host 192.168.1.10)

**Files:**
- Modify (remote): gateway env/config holding `XNCH_MCP_HTTP_TOKEN`

**Interfaces:**
- Consumes: new token from Task 4 Step 2
- Produces: gateway accepts bridge's bearer. Gates Task 6 dispatch tests from remote path.

- [ ] **Step 1: Locate where XNCH_MCP_HTTP_TOKEN is set**

```bash
ssh x-nch@192.168.1.10 'grep -rn "XNCH_MCP_HTTP_TOKEN" ~/.xnch/ ~/.config/ /etc/systemd/system/xnch* 2>/dev/null | head'
```

- [ ] **Step 2: Update the value to the new token**

Write the same token Task 4 generated (retrieve from Mac: `grep XNCH_GASTOWN_TOKEN ~/.xnch/gastown.env`). Update the file found in Step 1:

```bash
ssh x-nch@192.168.1.10 'echo "XNCH_MCP_HTTP_TOKEN=$(ssh-add -L >/dev/null 2>&1; cat)"'  # adjust to actual mechanism found in Step 1
```

(Concretely: `ssh x-nch@192.168.1.10 'sed -i "s/^XNCH_MCP_HTTP_TOKEN=.*/XNCH_MCP_HTTP_TOKEN=<NEW_TOKEN>/" <file-from-step-1>'`)

- [ ] **Step 3: Restart the gateway service**

```bash
ssh x-nch@192.168.1.10 'sudo systemctl restart xnch-gateway 2>/dev/null || sudo systemctl restart xnch'
```

Adjust unit name to whatever `systemctl list-units | grep -i xnch` shows.

- [ ] **Step 4: Verify gateway health after restart**

```bash
ssh x-nch@192.168.1.10 'curl -s http://localhost:8001/health'
```

Expected: healthy/200 response.

---

### Task 6: GT dispatch verification through the bridge (Mac)

**Files:**
- Modify: none (runtime verification)
- Read: `clients/gastown/serve.py` (`_try_dispatch`, `_parse_bead_id`), `xnch_mcp/gastown.py`

**Interfaces:**
- Consumes: bridge on :7474 (Task 4), gateway token (Task 5)
- Produces: proof that POST → bead create → convoy → `gt sling mayor` → state transition works. Gates Task 7 (M3.4).

- [ ] **Step 1: Create a test workstream via the bridge API**

```bash
T=$(grep XNCH_GASTOWN_TOKEN ~/.xnch/gastown.env | cut -d= -f2)
curl -s -X POST -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
  -d '{"title":"bridge smoke test","goal":"Verify gt sling dispatch works end to end. Close this bead when done."}' \
  http://localhost:7474/api/workstreams
```

Expected: `{"id":"ws-...","state":"queued"}` (or `"running"` if dispatch completes synchronously).

- [ ] **Step 2: Inspect dispatch result within ~30s**

```bash
WS_ID=<id from step 1>
T=$(grep XNCH_GASTOWN_TOKEN ~/.xnch/gastown.env | cut -d= -f2)
curl -s -H "Authorization: Bearer $T" "http://localhost:7474/api/workstreams/$WS_ID" | python3 -m json.tool
```

Expected fields: `bead_id` non-null, no `dispatch_error`, `state` moving toward `running`.

- [ ] **Step 3: Confirm bead exists in the beads DB**

```bash
cd ~/xnch-workstreams && bd show <bead_id>
```

Expected: issue visible with the test title/description.

- [ ] **Step 4: Confirm gt actually slung the bead to mayor**

```bash
cd ~/xnch-workstreams && gt status
```

Expected: mayor cell visible; sling recorded for the bead. If `sling` failed (dispatch_error present), capture `gt sling <bead> mayor --args "test"` output manually, fix the flag/behavior in `serve.py`, and re-run Steps 1–3.

- [ ] **Step 5: Verify state transition to completed**

Wait for the mayor agent to process (or close the bead manually: `cd ~/xnch-workstreams && bd close <bead_id>`), then within ~poll interval (15s default):

```bash
curl -s -H "Authorization: Bearer $T" "http://localhost:7474/api/workstreams/$WS_ID" | python3 -c 'import json,sys; print(json.load(sys.stdin)["state"])'
```

Expected: `completed`.

- [ ] **Step 6: Record verification in runbook and commit**

Append a "Bridge dispatch verified" section to `docs/runbooks/gastown-deploy.md` with date, ws id, bead id, final state.

```bash
git add docs/runbooks/gastown-deploy.md
git commit -m "docs(gastown): bridge dispatch verified end-to-end (bead+convoy+sling)"
```

---

### Task 7: Retire agent-runner (M3.4)

**Files:**
- Modify: `~/Library/LaunchAgents/com.xnch.agent-runner.plist` (remove), `docs/runbooks/gastown-deploy.md`

**Interfaces:**
- Consumes: Task 6 dispatch verification (hard gate — do not start without PASS)
- Produces: agent-runner retired; Gas Town is the sole Mac-side workstream runner.

- [ ] **Step 1: Confirm the gate — Task 6 step 6 committed?**

If Task 6 is not committed, STOP. M3.4 proceeds only on verified GT dispatch.

- [ ] **Step 2: Unload and remove the agent-runner plist**

```bash
launchctl bootout gui/$(id -u)/com.xnch.agent-runner
rm ~/Library/LaunchAgents/com.xnch.agent-runner.plist
launchctl list | grep -i agent-runner || echo "retired"
```

Expected: `retired`.

- [ ] **Step 3: Verify Gas Town path still works post-retirement**

Re-run Task 6 Step 1 once (smoke workstream). Expected: 201 + bead created.

- [ ] **Step 4: Update runbook M3.4 status and commit**

Mark M3.4 complete in `docs/runbooks/gastown-deploy.md` with date + evidence (bead id).

```bash
git add docs/runbooks/gastown-deploy.md
git commit -m "docs(gastown): retire agent-runner (M3.4) — Gas Town is sole runner"
```

---

## Task Dependency Summary

```
Task 1 (cron trace) → Task 2 (skills) → Task 3 (soak sign-off)
Task 4 (rotate+commit) → Task 5 (gateway token) → Task 6 (GT dispatch verify) → Task 7 (M3.4 retire)
Task 3 and Task 7 are the two terminal gates. Tasks 1-3 (node-b) and 4-7 (Mac+gateway) are parallelizable tracks.
```
