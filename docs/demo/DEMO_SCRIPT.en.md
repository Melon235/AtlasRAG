# AtlasRAG Web Demo Interactive Walkthrough Script (`DEMO_SCRIPT`)

> **Language:** [简体中文](DEMO_SCRIPT.zh-CN.md) | **English**
> **Deployment Prerequisites:** Follow [`docs/web-demo-launch.md`](../web-demo-launch.md) first to bring up the Docker Compose stack, sync your knowledge directory, and launch `atlasrag serve`.

---

## 1. Pre-Demo Verification Checklist

1. Confirm Terminal 1 is running `atlasrag serve` on `http://127.0.0.1:8000/` with a synchronized knowledge base (e.g., the 4 synthetic `OD12-02` documents: `01_helios_overview.md`, `02_helios_cache_policy.md`, `03_aurora_scheduler_notes.txt`, `04_borealis_storage.md`).
2. In Terminal 2, run zero-paid readiness checks (using `--no-sync` to preserve optional CUDA groups):
   ```bash
   uv run --no-sync atlasrag health --ready
   uv run --no-sync atlasrag status --refresh
   ```
   Confirm `mode=SERVING ready=True verified=True` and `HEALTHY` badges for `postgres`, `milvus`, `redis`, `embedding`, and `reranker` (`searxng` may show `UNHEALTHY` in local-only environments without blocking local RAG readiness).
3. Open **`http://127.0.0.1:8000/`** and confirm **`Ready`** and **`knowledge_verified=true`**.

---

## 2. 7-Step Interactive Walkthrough (Mirrors Run 3 Chromium Evidence)

### Step 1 — Allowlist Metadata Filtering & `TABLE` Citation (`Sub-1`)
- **Action:** Under **Optional Query Filters**, set `file_name` = `01_helios_overview.md` and `source_type` = `MD`. Query: `What is the Helios Gateway telemetry port and maintenance window?`. Click **Submit Query**.
- **Expected Result ([`01_sub1_filtered_local_miss.png`](../assets/screenshots/01_sub1_filtered_local_miss.png)):** Streams all 10 SSE events (`1. ACCEPTED` through `10. FINAL`), reports `Cache: MISS`, answers `9443` and `Sunday 02:00 UTC`, and renders **`[L1] 01_helios_overview.md (Type: TABLE | Heading: Telemetry & Ports)`**.

### Step 2 — Clear Filters & Cross-Document Synthesis (`Sub-2`)
- **Action:** Click **Clear Filters**. Query: `Which telemetry port does Aurora Batch Scheduler depend on, and what are Aurora's heartbeat interval and Helios Gateway's warmup time?`.
- **Expected Result ([`02_sub2_cross_doc_miss.png`](../assets/screenshots/02_sub2_cross_doc_miss.png)):** Combines facts across both files (`9443`, `12 seconds`, `18 seconds`) with distinct citations `[L1]` (`03_aurora_scheduler_notes.txt`, `TEXT_PARENT`), `[L2]` (`01_helios_overview.md`, `TEXT_PARENT` without fabricated anchors), and `[L3]` (`01_helios_overview.md`, `TABLE`).

### Step 3 — Same-Session Redis Query Cache HIT (`Sub-3`)
- **Action:** Re-enter the exact Step 1 query and filter values in the **same browser session (Session A)** and submit.
- **Expected Result ([`03_sub3_same_session_hit.png`](../assets/screenshots/03_sub3_same_session_hit.png)):** Emits only `1. ACCEPTED` and `2. FINAL: cache_status=HIT`, skipping retrieval and DeepSeek calls (`0` LLM tokens) and dropping latency from `~2.7s` (`2,712.7 ms` in Run 3) down to **`~5 ms`** (`5.1 ms`).

### Steps 4 & 5 — `New Session` Cross-Session Isolation (`Sub-4` & `Sub-5`)
- **Action:** Click **`New Session`** (generating a fresh `web_*` ID and empty page history), submit the Step 1 query once (`Sub-4`), then submit it a second time (`Sub-5`).
- **Expected Result ([`04_sub4_session_b_miss.png`](../assets/screenshots/04_sub4_session_b_miss.png), [`05_sub5_session_b_hit.png`](../assets/screenshots/05_sub5_session_b_hit.png)):** `Sub-4` strictly executes as **`Cache: MISS`** (`1,388.8 ms` in Run 3, proving Session A cache entries do not leak into Session B), and `Sub-5` achieves **`Cache: HIT`** (`6.7 ms`) under Session B with a distinct `trace_id`.

### Step 6 — In-Flight Browser Abort & Settlement (`Sub-7`)
- **Action:** Filter `file_name` = `04_borealis_storage.md`, query `Summarize Borealis Snapshot Store retention, checksum algorithm, and compression level.`, and immediately click **`Cancel`** while streaming.
- **Expected Result ([`07_sub7_browser_cancelled.png`](../assets/screenshots/07_sub7_browser_cancelled.png)):** Browser `AbortController` terminates the Fetch stream; UI enters amber **`Cancelled`** state with the honest server disconnect/settlement notice while leaving prior turn rows intact.

### Step 7 — Post-Cancel Recovery (`Sub-8`) & Clean CLI Shutdown
- **Action:** Click **Clear Filters**, submit `What are Helios Edge Cache default TTL, max object size, and bypass header?` (cache-miss queries invoke hosted `DeepSeek`), then run `uv run --no-sync atlasrag stop` in Terminal 2.
- **Expected Result ([`08_sub8_post_cancel_recovery.png`](../assets/screenshots/08_sub8_post_cancel_recovery.png)):** Succeeds cleanly on the very next turn (`450 seconds`, `256 KiB`, `X-Helios-Bypass: 1`, `[L1]`/`[L2]` `02_helios_cache_policy.md`), and `atlasrag stop` confirms `Clean shutdown verified` while releasing `runtime.lock`.

---

> **Scope Note:** Live external SearXNG Web search (`Sub-6` / `S12-11`) is explicitly deferred as `DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION` under `ADR-003` and omitted from the local-first demo sequence.
