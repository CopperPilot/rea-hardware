# RCA: chat streams dropping on test.copperpilot.ai, 11 Nov 2026

Status: root cause inferred from code, deploy config, the client log and local benchmarks. Server logs, pod events and metrics were not available, so none of the ranked causes below is confirmed on the server yet. Section 6 lists the exact lines that would confirm each one.

Sources:
- Backend: copper-pilot-server `main` at `491af15` (fresh clone, 11 Nov).
- Deploy: copper-pilot-terraform `main` (`src/test/**`, `apply-k8s-manifests.sh`).
- Earlier work: server #153 and #157, tech #26 (`e2e/perf/chat_resilience/REPORT.md` and `OPEN_ITEMS.md`), CLI #45 and #52.
- Client evidence: `cp-drops-all.log` (copper-pilot-cli diagnostics, 11 Nov 11:38 to 12 Nov 00:22 IST, one machine, about 10 to 15 concurrent ACP sessions).

## 1. Summary

1. **The backend's single event loop stalls for 20 s or more, so every chat socket on that pod misses its pong at the same moment.**
   - The CopperPilot KiCad tools parse and re-serialize the whole `.kicad_sch` / `.kicad_pcb` file synchronously on the asyncio loop, on every tool call. The code is in `copper_pilot_core/core/analyzer.py` (the `_Schematic*/_PCB*ContextAsync` classes, `_write_*_after_edit` and `_refresh_default_*_cache`).
   - Measured locally (pure Python; prod runs a Cython build of the same code): one edit of the 22 MB rk3588 board blocks the loop for about 16 s (parse 4.6 s + write 7 s + re-parse 4.6 s). An edit of the 10 MB board blocks it for about 7 s.
   - With 10 to 15 agent sessions plus subagents sharing two event loops, these blocks queue back to back and exceed the client's 20 s pong timeout.
   - Confidence: **high** for the mechanism, **medium-high** that it is the main cause of the 570 1011 drops.
2. **A process-wide parse-tree cache never frees anything, so it leaks memory on every KiCad tool call.**
   - `copper_pilot_core/parser/sexp/util.py` `_pristine_snapshots` stores a `deepcopy` of every parsed tree, keyed by (path, mtime, size). Every read goes through a fresh `NamedTemporaryFile`, so no key is ever reused and no entry is ever evicted.
   - Measured leak per parse: about 10 MB for the 2 MB schematic, 25 to 50 MB for the 4 MB board, 65 MB for the 10 MB board and 145 MB for the 22 MB board. An edit of the default board leaks two trees.
   - The test pod's limit is 6 GiB, so a few dozen board edits are enough for an OOM kill. Before that point, the growing heap makes each full GC pass longer.
   - Confidence: **high** that the leak exists (measured), **medium** that it caused the three abrupt all-session disconnects (12:15, 20:23, 23:02 IST) through OOM kills.
3. **The test topology turns one stalled pod into HTTP 503s for everyone.**
   - The test cluster has one node, the HPA allows 1 or 2 replicas, and each replica runs one uvicorn process.
   - The GCLB health-checks the node's NodePort, not the pods, and kube-proxy pins the prober to one pod (`sessionAffinity: ClientIP`, 6000 s).
   - Confidence: **medium**.
4. **Pod drains were handled correctly and are a minor contributor.**
   - 14 drain events produced 30 resumable `server_restarting` finals. There was no server release on 11 Nov, so these drains are HPA scale-downs or kubelet restarts.
   - Low impact: 33 of 679 drops.
5. **Ruled out:**
   - GCLB socket lifetime: no `socket_rotation` finals, and no drops near 4800 s.
   - Client or network trouble: every session drops in the same second, and a separate HTTP heartbeat connection times out at the same time.
   - A periodic server job: all background loops offload their work, and the burst cadence is explained by resume timing (section 3.3).

The fix with the most leverage is two small backend changes. Section 7 has the full list.
- Bound or remove the snapshot cache, and invalidate the temp paths.
- Run the KiCad parse/serialize work in a worker thread, so the loop keeps answering pings.

## 2. What the client log shows (verified)

Counts come from the `Chat turn dropped` lines, one per dropped attempt (`/tmp/rca/an.py`).

| Measure | Brief said | Verified |
|---|---|---|
| Dropped turn attempts | 679 | **679** |
| close 1011 "keepalive ping timeout" | 570, sent by client | **570**: 565 sent by the client (its 15 s ping got no pong within 20 s), 5 *received* from the server (uvicorn's own 20 s/20 s keepalive) |
| HTTP 503 at the handshake | 50 | **50** dropped attempts, built from **119** failed handshakes (each attempt retries before giving up) |
| No close code | (not stated) | **59**: 33 resumable finals (30 `server_restarting` "moving this chat to another server" and 3 `stream_stalled` "stopped responding for a while") and 26 abrupt closes with no close frame at all |
| `GET /api/heartbeat` failed (ReadTimeout, 5 s client timeout) | 153 | **153** |
| Opening-handshake timeouts (30 s `open_timeout`) | 12 | **12**, all retried inside an attempt, so they are not counted as drops |
| `socket_rotation` finals | "several" | **0**. The resumable finals are all `server_restarting` ("moving this chat to another server"), not rotation |
| Attempts that had received frames | 629/679 | **629/679**. The other 50 are exactly the 503 attempts |
| Attempt length at drop | 46 / 455 / 178 | 46 under 30 s, 455 or 456 from 30 to 300 s, 177 or 178 over 300 s. The split depends on whether 300 s counts as the lower or the upper bin |
| Largest burst | 10 per minute | 10 at 17:08 (8×1011 + 2×503) and 10 at 23:02:45, all 10 in the same millisecond with no close frame |

Distribution of 1011 drops by time since the socket opened, in 15 s bins: the peak is 75 to 135 s, most fall between 45 and 200 s, and there is a long tail out to 1400 s.

Drops per hour (IST): 11→2, 12→59, 13→57, 14→13, 15→13, 16→52, **17→141**, 18→12, 19→87, 20→18, 21→80, 22→87, 23→36, 00→22.

## 3. How the evidence points at a backend stall

### 3.1 All open sessions drop together, over and over

Every burst is the full set of sessions open at that moment. The same root turns re-attach within seconds and drop together again 2 to 3 minutes later. Here is 12:27 to 12:49 (root turn prefix, then close code and seconds since the socket opened):

```
12:27  2c8cc0ce(1011,375) 07269c34(1011,135) 44ab5574(1011,660) 3bc676ac(1011,390) 76f6365d(1011,390)
12:32  3bc676ac(1011,285) 76f6365d(1011,285) 07269c34(1011,300) 44ab5574(1011,300) 44ab5574(503,0) 2c8cc0ce(1011,315)
12:35  07269c34(1011,195) 44ab5574(1011,165) 76f6365d(1011,195) 3bc676ac(1011,195) 2c8cc0ce(1011,165)
12:38  76f6365d(1011,120) 16d03664(1011,75) 3bc676ac(1011,120) 07269c34(1011,120) 44ab5574(1011,120)
12:40  3bc676ac(1011,108) 44ab5574(1011,105) afd4de6f(1011,78) 07269c34(1011,120) 16d03664(1011,120)
12:43  ... 12:46 ... 12:49   (same pattern; new sessions join the set as they start)
```

Sessions that re-attached together carry identical elapsed values (for example 390, 390, 390), so they also die together. A network fault on one client would not produce this pattern. A process that stops answering everything would.

### 3.2 Other symptoms at the same moments

- The 5 s `/api/heartbeat` check times out in the same minutes (153 times). The heartbeat uses a separate HTTPS connection, and its handler only awaits a Mongo `ping`.
- New WebSocket handshakes either time out after 30 s (12 times) or get HTTP 503 from the load balancer (119 times).
- Five times the *server* closed with 1011 "keepalive ping timeout". That is uvicorn's own ping timer firing once the loop runs again.

Everything above happens on the event loop, or depends on the pod being considered healthy.

### 3.3 Why the bursts repeat every 2 to 3 minutes: resumes reload the board

After a drop, every CLI session resumes within about 1 to 5 s (CLI #45). CLI #52, which adds jittered backoff for headless agents, merged at 00:33 IST on 12 Nov, after this log window.
1. The server rebuilds each turn from the client journal.
2. The model makes one or two calls (median 17 to 19 s each, per tech #26 `AGENT_TIMING`).
3. The agent goes back to the board or schematic, so the KiCad tools parse it again.
4. Several sessions do this at the same moment and serialize on the one loop. The loop stalls, every socket drops, and the cycle repeats.

This feedback loop explains three things: the 45 to 200 s peak in time-to-drop, the fixed cadence, and why the bursts were worst at 17:00 and 19:00 to 22:50, when the most sessions were open.

The boards these sessions worked on are in `/media/NG/rea-hardware/runs`. They were touched between 11:00 and 00:30 on 11 Nov:
- rk3588-devboard: 7.3 to 10 MB `.kicad_pcb` variants, and 22 MB by 12 Nov;
- flip-phone: 4.2 MB board;
- vr-glasses: 3.5 to 3.6 MB boards.

## 4. How the chat WebSocket is served (Q1)

| Item | Value | Source |
|---|---|---|
| Framework | FastAPI / Starlette. `@router.websocket("/chat/ws")` and `/agent/ws` call `run_chat_websocket_session` | `server/routes/analyze.py:132`, `server/services/chat_ws/ws_session.py` |
| Server process | **One uvicorn process per pod, one asyncio event loop, no `--workers`**: `CMD ["uvicorn", "server.server:app", "--host", "0.0.0.0", "--port", "8000", "--log-level", "info"]` | `server/Dockerfile` (last line) |
| WS implementation | uvicorn `--ws auto`. `wsproto==1.3.2` is pinned; `websockets` comes in through `google-genai`, so auto most likely selects `websockets` (not verified in the image) | `server/requirements.txt` |
| Server ping | uvicorn defaults: `ws_ping_interval=20`, `ws_ping_timeout=20`. Pongs to the *client's* pings are also produced by the event loop | uvicorn 0.38 defaults |
| Client ping | 15 s interval, 20 s timeout, 30 s `open_timeout`, 5 s heartbeat request timeout | copper-pilot-cli `copper_protocol.py` (`PING_INTERVAL_SECONDS`, `PING_TIMEOUT_SECONDS`, `heartbeat(request_timeout=5.0)`) |
| Pods (test) | Deployment `test-backend`: requests 1500m / 4 Gi, **limits 2000m / 6 Gi**. HPA **min 1, max 2** on CPU **40 %** of the request (600m), with a 600 s scale-down window. `maxUnavailable: 0`, `maxSurge: 25%` | `src/test/kubernetes/test-backend-deployment.yaml`, `test-hpa-backend.yaml`, `apply-k8s-manifests.sh` (`GKE_TEST_BACKEND_*`, `GKE_BACKEND_CPU_TARGET=40`) |
| Node pool (test) | **One** `e2-standard-4` node (4 vCPU, 16 GB), autoscaling min 1 / max 1, auto-repair and auto-upgrade on | `src/test/gke.tf`, `src/test/variables.tf` |
| Probes | liveness `/api/heartbeat` every 10 s, **timeout 15 s, failureThreshold 5** (restart after about 50 to 75 s of no answer). Readiness `/api/heartbeat` every 10 s, **timeout 8 s, failureThreshold 3** (out of rotation after about 30 s) | `test-backend-deployment.yaml` |
| Heartbeat handler | `async def heartbeat(db=Depends(get_mongodb))`, which runs `await db.command("ping")` against Mongo | `server/server.py:245` |
| LB (live) | Terraform `google_compute_backend_service.test_api_backend_service`, `EXTERNAL_MANAGED`, **`timeout_sec = 86400`**, backends = the node pool's **instance groups on NodePort 30080** (not container-native NEGs). The health check is `/api/heartbeat` on port 30080: 10 s interval, 8 s timeout, unhealthy after 3 failures. The K8s `BackendConfig` and `Ingress` are not authoritative (per the comment in that file) | `src/test/load_balancer.tf`, `test-backend-config.yaml` |
| Service | `type: NodePort`, **`sessionAffinity: ClientIP` with a 6000 s timeout** | `test-backend-service.yaml` |
| Drain | preStop runs `curl -m 10 -X POST /api/internal/chat/drain; sleep 15` with `terminationGracePeriodSeconds: 60`. A SIGTERM hook (`install_sigterm_drain`) also sends `server_restarting` finals. Rotation happens at `CHAT_WS_MAX_LIFETIME_SECONDS=4800` | `session_registry.py`, deployment |
| docker-compose / nginx | Used only for laptop and dev. nginx `/api/` has 6000 s proxy timeouts, and the compose files run `autoheal` on `/api/heartbeat`. Not used on test | `docker-compose*.yml`, `nginx.conf` |

What this means for the test server:
- At most **two event loops** serve every chat on test, and both run on one 4-vCPU node.
- A 600m CPU target is roughly 60 % of one Python thread, so under load the HPA sits at its maximum of 2. No further capacity is possible.
- Each pod's chats depend on its single loop staying responsive. This is the same "one asyncio process" assumption that tech #26 `loop_lag.py` makes.

## 5. Synchronous work on the event loop (Q2)

### 5.1 The KiCad tool path (main finding)

Every schematic and PCB tool (`schematic_edit_tools.py`, `pcb_edit_tools.py`, `kicad_schematic_batch_tools.py`, `wiring_tools.py`, `connection_tools.py` and others: 214 `async def _arun` across `copper_pilot_core/tools`) uses the analyzer's async contexts. In `copper_pilot_core/core/analyzer.py`:

| Function | Synchronous work done on the loop |
|---|---|
| `_SchematicReadContextAsync.__aenter__` / `_PCBReadContextAsync.__aenter__` | `_materialize_*_temp(source)` writes the whole file to a tempfile, then `parser.Schematic(...)` / `parser.PCB(...)` does a full parse plus object build |
| `_SchematicEditContextAsync.__aenter__` / `_PCBEditContextAsync.__aenter__` | the same parse |
| `_write_schematic_after_edit` / `_write_pcb_after_edit` | `tmp.write()` runs `writeTree`: `copy.deepcopy` of the tree, `remove_nones`, `sexpdata.dumps`, about 25 regex passes over the whole text, then `os.fsync`. It then reads the file back |
| `_refresh_default_schematic_cache` / `_refresh_default_pcb_cache` | `durable.write_text(content)`, then **a second full parse** of what was just serialized |
| `load_schematic_from_path` / `load_pcb_from_path` | parse. The tempfile is never unlinked, so it also leaks on disk |

The parser (`copper_pilot_core/parser/sexp/util.py`) is a character-by-character Python tokenizer (`_fast_loads`), followed by `copy.deepcopy` into `_pristine_snapshots`. In prod it is compiled with Cython but keeps the same algorithm.

Only a handful of tools offload work: `document_tools`, `memory_tools`, `footprint_tools`, `symbol_tools`, `connection_tools:2036`, `pathway_exists`, `wiring.py:1210`, `subagent_pool` PNG rendering and `compaction_service` token counting. **None of the analyzer contexts use `asyncio.to_thread`.**

Local benchmark on this workstation, pure-Python source build. The script is in the appendix; each iteration copies the file to a tempfile, then parses, writes and unlinks it, as the edit context does:

| File | Parse + build | Write (`writeTree`) | One edit on the default board (parse + write + re-parse) | Leaked per parse (RSS growth, `_pristine_snapshots` +1) | Full `gc.collect()` |
|---|---|---|---|---|---|
| compact-tablet `.kicad_sch` 2.1 MB | 0.4 to 0.6 s | 0.5 s | about 1.5 s | about 10 MB | 0.08 to 0.12 s |
| flip-phone `.kicad_pcb` 4.2 MB | 0.7 to 1.1 s | 1.4 s | about 3 s | 30 to 50 MB | 0.05 to 0.12 s |
| rk3588 `test_zone_netname.kicad_pcb` 10.1 MB | 1.9 to 2.8 s | 3.0 to 3.2 s | about 7 s | about 65 MB | 0.14 to 0.26 s |
| rk3588 `rk3588-sbc.kicad_pcb` 22.2 MB | 4.3 to 4.6 s | 7.0 to 7.4 s | **about 16 s** | **about 145 MB** | 0.30 to 0.54 s |

Notes:
- The workstation's cores are faster than an `e2-standard-4` vCPU. Cython recovers some of that difference but not an order of magnitude, so take these numbers as the right scale for prod.
- asyncio runs every ready callback before it polls sockets again. If two or three sessions reach a parse or write step in the same loop iteration, their blocks add up before any pong is sent. This is the case after a synchronized resume. A single 22 MB edit already comes close to the 20 s budget.

### 5.2 Smaller items on the chat path

- `ws_session._send_frame_with_diagnostics` calls `json.dumps` on each frame **only to log its size**, then `send_json` serializes it again. That is a lot of wasted work on multi-MB `final` frames, though not on its own enough to explain 20 s stalls.
- `websocket.receive_json()` on `chat_start` parses the whole resume journal, `session_state` and context, and pydantic validates it. This costs milliseconds to around a second for very large journals, and it spikes when every session resumes at once.
- `writeTree` calls `os.fsync` on the loop. Each call is short, but there is one per write.

### 5.3 Ruled out as stall sources

- **Billing / Stripe / analytics background jobs:** they offload with `asyncio.to_thread` (`billing_reconcile.py:205` and `:1278`, `analytics_sources.py`).
- **Compaction token counting:** offloaded (`compaction_service.py:380`).
- **FreeRouting and Altium autorouter runners:** shipped to and run on the client (`kicad_autorouter/cli.py`), not in the pod.

### 5.4 Per-worker concurrency limits

There is **no admission limit** on concurrent chat turns, KiCad parses or resumes per process. The only per-session serialization is `analyzer._async_schematic_lock` / `_async_pcb_lock`, which apply to one analyzer, that is one turn. Subagents (up to 6 workers per session since #155) multiply the number of concurrent tool calls.

## 6. Restart, scale and memory behaviour (Q3), and how to confirm each cause (Q4)

### 6.1 Abrupt all-session disconnects (12:15:17, 20:23:23, 23:02:45)

At each of these moments, 6, 9 and 10 sessions closed in the same millisecond with **no close frame**. The resumable `server_restarting` final was never sent. Heartbeats failed for 14 to 20 s afterwards, then the service was "reachable again". A drain sends finals (preStop or SIGTERM), so this pattern means a process was killed without a drain. The candidates are:
- **OOM kill** at the 6 GiB limit (SIGKILL, no preStop). The snapshot leak in 5.1 makes this likely during multi-hour board work.
- A **liveness-probe restart** after about 50 to 75 s without a heartbeat answer. kubelet does run preStop, but the drain `curl -m 10` goes to the same blocked loop and times out, so no finals are sent.
- A node event (auto-repair or auto-upgrade) on the single node.

With 2 replicas, the quick "reachable again" fits one pod dying while the other keeps serving.

### 6.2 Graceful drains (`server_restarting`, 30 finals in 14 events)

These happened at 12:21, 13:34, 14:10, 15:15, 16:22, 21:08, 21:50, 22:05, 22:57, 23:12, 23:41, 23:48 to 23:49 and 00:00. There was no server release on 11 Nov; the latest is 1.0.2 on 5 Nov, and #162 merged at 20:52 IST without a release tag. Possible causes:
- HPA scale-down after 10 quiet minutes, which is plausible while drops make CPU flap;
- a manual `:latest` rollout;
- a liveness restart where the drain call got through.

The drains worked as designed: clients resumed in about 1 s.

### 6.3 Periodic triggers

No server-side periodic job lines up with the bursts. The 2 to 3 minute cadence comes from the resume feedback loop (3.3).

### 6.4 What would confirm each cause

| # | Cause | Confirm with |
|---|---|---|
| 1 | Loop blocked by sync KiCad parse/serialize | Backend container logs. (a) Gaps of 20 s or more with no log line at all, followed by bursts of `WebSocket client disconnected endpoint=... close_code=1011` (from `_recv_loop`) for many `conversation_id`s at the same second. (b) Just before each gap, the tool status/`AGENT_TIMING` entries for `place_pcb_footprint` / `pose_pcb_footprint` / schematic edit tools, or `Sending WebSocket event frame ... (bytes=...)` lines for large frames. Strongest proof: run `py-spy dump --pid 1` (or `py-spy record` for 2 min) in the pod during a burst and look for `_fast_loads`, `deepcopy`, `writeTree` or `sexpdata.dumps` on the main thread. Optional: deploy a loop-lag watchdog (7.3) and look for `event_loop_lag_ms` above 5000 |
| 2 | Snapshot leak leading to OOM | `kubectl get pod -l app=test-backend -o jsonpath='{..lastState.terminated.reason} {..restartCount}'` shows `OOMKilled` with a restart count above 0. Events: `OOMKilling` / `Memory cgroup out of memory: Killed process ... (uvicorn)` in the `k8s_node` logs around 12:15, 20:23 and 23:02 IST. Cloud Monitoring `kubernetes.io/container/memory/used_bytes` for `backend` should show a sawtooth that climbs toward 6 GiB and resets |
| 2b | Liveness restart instead | Events: `Liveness probe failed: Get "http://...:8000/api/heartbeat": context deadline exceeded` five times, then `Container backend failed liveness probe, will be restarted`. `lastState.terminated.reason` would be `Error` or `Completed` with exit 137 or 143, not `OOMKilled` |
| 3 | 503s from the single-node LB topology | LB request logs (`log_config` sample rate 1.0) for `copper-pilot-test-api-backend-service`: `httpRequest.status=503` with `jsonPayload.statusDetails` = `failed_to_pick_backend` (no healthy backend) or `failed_to_connect_to_backend`. Health-check logs: node instance group `UNHEALTHY` in the same minutes. Readiness events: `Readiness probe failed ... context deadline exceeded` |
| 4 | Pod churn | `kubectl describe hpa test-backend-hpa` shows `New size: 1; reason: All metrics below target`. Rollout history with `kubectl rollout history deploy/test-backend`. Server log `Chat drain reason=server_restarting sessions=N flushed=M` at the 14 drain times |
| 5 | CPU throttling (possible contributor) | `kubernetes.io/container/cpu/limit_utilization` near 1, or cAdvisor `container_cpu_cfs_throttled_periods_total` rising during bursts |

## 7. Ranked causes and fixes

| Rank | Cause | Confidence | Evidence | Fix |
|---|---|---|---|---|
| 1 | Synchronous KiCad parse/serialize on the single asyncio loop starves pings for every socket on the pod. Amplified by synchronized resumes | High (mechanism), medium-high (dominant share) | All sessions drop together (3.1). Heartbeats and handshakes time out at the same moments (3.2). Code path (5.1). Benchmark: 7 to 16 s per board edit. tech #26 had already measured 5 to 48 s stalls with about 6 sessions and left "offload KiCad parsing" open (OPEN_ITEMS #5) | 7.1 and 7.2 |
| 2 | Unbounded `_pristine_snapshots` parse-tree cache, leading to memory growth, longer GC passes and OOM kills | High (leak), medium (caused the 3 abrupt events) | `util.py` `loadTree` → `_remember_pristine_snapshot` deep-copies every tree under a unique tempfile key. `invalidate_tree_cache` only runs in `writeTree` for the path that was *written*, never for the parsed temp path. Benchmark: +65 MB per 10 MB board parse, +145 MB per 22 MB parse. 6 GiB pod limit | 7.1 |
| 3 | Test topology: 2 single-loop pods on 1 node, with LB health checks through NodePort, kube-proxy and ClientIP affinity | Medium | 119 handshake 503s that line up with stall bursts. An app stall cannot return HTTP 503; only the LB or proxy can. One stalled pod that the prober is pinned to can mark the only backend unhealthy | 7.4 |
| 4 | Pod churn (HPA scale-down or liveness restart) | Medium (cause unknown), low impact | 14 drain events, 30 resumable finals, all resumed in about 1 s | 7.4 (liveness probe), HPA unchanged |
| 5 | Liveness restarts during long stalls, which make a stall a hard kill with no finals | Low-medium | Probe tolerance of about 50 to 75 s versus measured stalls of up to 48 s (tech #26) and more under the current load | 7.4 |
| — | GCLB lifetime, client network, periodic job | Ruled out | 0 `socket_rotation` finals, `timeout_sec=86400`. Drops are simultaneous across sessions. Background jobs offload their work | — |

### 7.1 Stop the leak (smallest change, do first)

File `server/copper_pilot_core/parser/sexp/util.py`:
- `loadTree`: stop calling `_remember_pristine_snapshot` by default. Make it opt-in (`remember=True`) for callers that reload the same durable path; today that is only `SourceFile.reload` through `reload_pristine_tree`. Alternatively, replace the dict with a bounded LRU (for example 4 entries or 512 MB) keyed by path, mtime and size.
- Drop the `copy.deepcopy` on store, or keep the snapshot only when a reload is actually expected.

File `server/copper_pilot_core/core/analyzer.py`:
- In every `_*ContextAsync.__aexit__` (and on the error path in `__aenter__`), call `invalidate_tree_cache(str(self._tmp_path))` before `unlink`.
- `load_schematic_from_path` / `load_pcb_from_path`: unlink the tempfile and invalidate it after parsing.
- `_refresh_default_*_cache`: reuse the already-edited object instead of re-parsing the content just serialized (point `self.pcb` / `self.schematic` at `tmp_pcb` / `tmp_schem` with the durable path). This removes one full parse per edit, for example 4.6 s on the 22 MB board.

Add a test that parses the same content through the edit context 50 times and asserts that `len(_pristine_snapshots)` stays bounded and RSS stays flat.

### 7.2 Get KiCad work off the event loop

File `server/copper_pilot_core/core/analyzer.py`:
- In `__aenter__`, run the materialize-and-parse step in a thread: `self.tmp_pcb = await asyncio.to_thread(_materialize_and_parse_pcb, source)`, and the same for the schematic.
- In `_write_*_after_edit`, run `tmp.write(...)` plus the read-back in `asyncio.to_thread`.
- In `_refresh_default_*_cache`, if it still re-parses after 7.1, run that in a thread as well.

A thread is enough here. The parse is pure Python and holds the GIL, but CPython switches threads every 5 ms, so the loop keeps answering pings, heartbeats and handshakes. The parsed objects must stay in this process for the tool to change them, so a process pool doesn't fit. `_snapshot_lock` already guards the shared dict, and the per-analyzer `asyncio.Lock` still serializes edits within a turn.

Add a process-wide `asyncio.Semaphore` for heavy KiCad loads, for example 2 per pod, sized by file bytes. It bounds peak memory and CPU when a burst of resumes reloads boards at the same moment.

File `server/copper_pilot_core/parser/sexp/util.py`, `writeTree`: drop the `copy.deepcopy(tree)` by stripping `None`s while serializing, fold the 25 regex passes into the serializer, and leave the `os.fsync` to the thread.

File `server/server/services/chat_ws/ws_session.py`, `_send_frame_with_diagnostics`: log `len(text)` after a single `json.dumps`, and send that text with `send_text`, instead of serializing twice.

### 7.3 Make stalls visible

File `server/server/server.py`: add a startup task that sleeps 1 s in a loop and logs `event_loop_lag_ms=<n> rss_mb=<n> chat_sessions=<active_session_count()> snapshots=<len(_pristine_snapshots)>` at WARNING whenever the lag is over 1000 ms, and at INFO once a minute otherwise. Optionally set `loop.slow_callback_duration = 1.0` under an env flag and log the callbacks that exceed it.

This would turn every future 1011 burst into one log line that names the cause.

### 7.4 Deployment (copper-pilot-terraform, `src/test/**`)

- **Health checks per pod:** move the API backend service from node instance groups and NodePort to container-native NEGs. The Service already carries `cloud.google.com/neg`, but `load_balancer.tf` uses `managed_instance_group_urls`. Then the LB health-checks each pod and can route around a stalled one instead of failing the only node. Also drop `sessionAffinity: ClientIP`: chat state lives in the client journal, so affinity buys nothing, and it pins the health-check prober to one pod.
- **Liveness probe:** point it at a dependency-free endpoint, for example a new `GET /api/livez` returning `{"ok": true}` with no Mongo call, so a Mongo blip or a short stall does not restart the pod. Keep `/api/heartbeat` (with Mongo) for readiness only.
- **Capacity:** 10 to 15 concurrent agent sessions with subagents is beyond 2 event loops on one `e2-standard-4`. Until 7.1 and 7.2 land, raise `gke_test_max_node_count` and the HPA max (`TF_VAR_gke_test_backend_max_replicas`), or run fewer concurrent rea-hw sessions against test.
- Optionally run 2 uvicorn workers per pod with a 1-core request each. This needs care: `install_sigterm_drain` wraps the handler per worker process, and the session registry is per process, so drain would need checking per worker.

### 7.5 Clients (context only; outside this backend change)

- CLI #52 (merged 12 Nov 00:33 IST) adds jittered exponential backoff for headless agents. This should break the synchronized-resume cycle from 3.3 for ACP sessions. None of the 11 Nov sessions had it.
- A server-side guard would also help: on `chat_start` with `request.resume`, acquire the 7.2 semaphore before the first tool reloads a board.

## 8. What I could not verify

- **No server-side data.** I had no backend container logs, Kubernetes events, pod restart counts, HPA history, LB or health-check logs, or Cloud Monitoring metrics for 11 Nov. gcloud access was not available here; tech #26 OPEN_ITEMS #1 records the same block. Every ranking above is inferred, and section 6.4 lists what would confirm it.
- **Which `ws` implementation uvicorn picked.** I inferred `websockets` from the requirements; I did not inspect the image.
- **The live test deployment may differ from the repo.** It runs image tag `backend:latest`. I could not confirm which commit was deployed on 11 Nov, or whether the live replica counts, limits and probes match the terraform manifests.
- **Prod-like timings.** The benchmarks ran the pure-Python source on this workstation, not the Cython wheel on an `e2-standard-4`. The leak size and the number of parses are build-independent. The seconds are not.
- **Which tools the sessions called, and on which files.** The client log records no tool names or paths. The link to the rk3588, flip-phone and vr-glasses boards comes from file modification times in `runs/`.
- **Cause of the 14 graceful drains** (HPA, rollout or liveness), and whether the three abrupt events were OOM kills or liveness kills.

## Appendix: reproduce the benchmark

```bash
# Read-only on the clone; needs sexpdata==1.0.2, pydantic and python-dotenv in a venv.
cd /media/NG/rea-hardware/scratch/cp-server/server
export ANTHROPIC_API_KEY=x GOOGLE_AI_STUDIO_API_KEY=x STRIPE_SECRET_API_KEY=x \
       STRIPE_WEBHOOK_SECRET_KEY=x MONGO_URI=mongodb://localhost:1/x
python bench.py <file.kicad_pcb|.kicad_sch> <pcb|sch> <iterations>
```

```python
# bench.py: the edit-context pattern (tempfile, parse, write, unlink), repeated
import sys, os, time, tempfile, gc
sys.path.insert(0, '.')
from copper_pilot_core.parser.sexp import util
from copper_pilot_core.parser.unified import PCB, Schematic
src, kind, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
cls = PCB if kind == 'pcb' else Schematic
rss = lambda: int(open('/proc/self/status').read().split('VmRSS:')[1].split()[0]) // 1024
text = open(src).read()
for i in range(n):
    h = tempfile.NamedTemporaryFile('w', suffix='.kicad_' + kind, delete=False); h.write(text); h.close()
    t1 = time.perf_counter(); obj = cls(h.name); t2 = time.perf_counter()
    out = tempfile.NamedTemporaryFile('w', suffix='.kicad_' + kind, delete=False).name
    obj.write(out); t3 = time.perf_counter()
    os.unlink(h.name); os.unlink(out); del obj
    t4 = time.perf_counter(); gc.collect(); t5 = time.perf_counter()
    print(f'iter {i}: parse {t2-t1:.1f}s write {t3-t2:.1f}s gc {t5-t4:.2f}s '
          f'snapshots={len(util._pristine_snapshots)} rss={rss()}MB')
```

The client-log counts come from parsing the `Chat turn dropped (... close_code=..., close_reason=..., elapsed=...s, saw_frames=...)` lines, plus the `Hosted chat transport failed`, `Heartbeat failed` and `Hosted turn ended unsuccessfully (... error_code=...)` lines.
