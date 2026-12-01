# Stage 12 WP-B Execution Plan & Readiness Manifest (`PROPOSED / NOT_AUTHORIZED`)

Status: **WP-A Complete / WP-B Execution Plan Ready for Owner Review / Real Model & Paid Execution NOT_STARTED**

> **Authorization Gate:** Zero Qwen/BGE model downloads, zero GPU initialization, zero real-corpus ingestion, and zero paid DeepSeek API requests are authorized until the owner explicitly approves this manifest and verifies live pricing at the WP-B start gate.

---

## 1. Proposed Synthetic Fixture Manifest (`OD12-02`)

Four non-sensitive English synthetic technical-manual files (`1,222` UTF-8 bytes total) written into an isolated temporary KB directory (never touching production KB or Stage 9 `12/12` artifacts) and ingested strictly through `atlasrag serve` / `atlasrag sync`:

| File (`relative_source_path`) | `SourceType` | UTF-8 Bytes | Proposed SHA-256 | Expected Evidence & `SourceAnchor` |
|---|---|---:|---|---|
| `01_helios_overview.md` | `MD` | `473` | `32a89951e0b6f2df0e1aebd19a344bbb1e3413e909e12876d505b4dc19367717` | `TEXT_PARENT` + `TABLE`; `heading="Helios Gateway v2.4 Architecture"` / `"Telemetry & Ports"` (`warmup 18 seconds`, `helios-core-01`, port `9443`, port `8443`, `Sunday 02:00 UTC`) |
| `02_helios_cache_policy.md` | `MD` | `249` | `567f7b3adb9ef9192e89f2cdce423b61bb0a84d99bf0bbfff8758818f20bf9ca` | `TEXT_PARENT`; `heading="Cache Parameters"` / `"Bypass Rules"` (`450 seconds`, `256 KiB`, `X-Helios-Bypass: 1`) |
| `03_aurora_scheduler_notes.txt` | `TXT` | `305` | `8b8236284fcb5e74d42d63fdbd37b540b7a4525451116abcf5cbe4806b51785c` | `TEXT_PARENT`; `source_anchor=None` (`12 seconds`, `90 seconds`, `ops-aurora-oncall`, port `9443`) |
| `04_borealis_storage.md` | `MD` | `195` | `e5f4cafcb827c45e3032885e92b4cbd4322130c42dc380eef214a80ada294e9d` | `TEXT_PARENT`; `heading="Retention & Integrity"` (`14 days`, `BLAKE3-256`, `zstd-level-3`); filter target & distractor |

### Proposed Exact File Contents (LF Line Endings)

- **`01_helios_overview.md`** (`473` bytes):
  ```markdown
  # Helios Gateway v2.4 Architecture

  Helios Gateway v2.4 completes cold warmup in 18 seconds and elects coordinator node `helios-core-01` before admitting external telemetry streams.

  ## Telemetry & Ports

  | Interface | Port | Schedule / Window | Notes |
  |---|---|---|---|
  | gRPC Telemetry | 9443 | Continuous | Encrypted internal plane |
  | Health Probe | 8443 | Every 5 seconds | Readiness endpoint |
  | Maintenance Window | N/A | Sunday 02:00 UTC | Planned weekly window |
  ```
- **`02_helios_cache_policy.md`** (`249` bytes):
  ```markdown
  # Cache Parameters

  Helios Edge Cache enforces a default entry TTL of 450 seconds and a maximum cacheable object size of 256 KiB.

  ## Bypass Rules

  Requests carrying header `X-Helios-Bypass: 1` skip both edge cache lookup and edge cache population.
  ```
- **`03_aurora_scheduler_notes.txt`** (`305` bytes):
  ```text
  Aurora Batch Scheduler Notes

  Aurora Batch Scheduler emits worker heartbeats every 12 seconds and caps exponential retry backoff at 90 seconds.
  Critical scheduling alerts route to escalation alias ops-aurora-oncall.
  Aurora Batch Scheduler streams job metrics over Helios Gateway gRPC telemetry port 9443.
  ```
- **`04_borealis_storage.md`** (`195` bytes):
  ```markdown
  # Retention & Integrity

  Borealis Snapshot Store retains immutable volume checkpoints for 14 days, verifies manifests using BLAKE3-256 checksums, and stores blocks with zstd-level-3 compression.
  ```

---

## 2. Frozen Registered Browser Query Plan (`8` Submissions Max)

Resolves the earlier `6` / `7` / `8` submission-count ambiguity: **exactly 8 browser submissions** (`Sub-1`..`Sub-8`) are registered for WP-B real execution (`6` core RAG/cache/Web assertions + `1` mid-stream Cancel exercise + `1` post-cancel recovery verification):

| # | Browser Tab / Session | Query & `QueryFilters` | Expected Cache | Expected Outcome & Key Evidence | Est. DeepSeek HTTP Calls (Nominal) |
|---|---|---|---|---|---|
| `Sub-1` | Page A (`Session A`) | `"What is the Helios Gateway telemetry port and maintenance window?"` with `filters={"source_type":"MD","file_name":"01_helios_overview.md"}` | `MISS` | Local filtered RAG; answer cites `9443` & `Sunday 02:00 UTC`; `[L1]` `01_helios_overview.md` (`heading="Telemetry & Ports"`) | `2` (1 rewrite + 1 gen) |
| `Sub-2` | Page A (`Session A`) | `"Which telemetry port does Aurora Batch Scheduler depend on, and what are Aurora's heartbeat interval and Helios Gateway's warmup time?"` (`filters=null`) | `MISS` | Cross-doc synthesis (`9443`, `12 seconds`, `18 seconds`); `[L1]` & `[L2]` covering `.md` + `.txt` (`source_anchor=None` on `.txt`) | `2` (1 rewrite + 1 gen) |
| `Sub-3` | Page A (`Session A`) | Exact repeat of `Sub-1` (query + filters unchanged) | `HIT` | Redis Query Cache `HIT`; SSE omits retrieval/gen stages; new `trace_id` | `0` |
| — | Page A -> `New Session` / Page B (`Session B`) | Session reset / second browser tab | — | `Session B` (`web_* != Session A`); `Session A` unchanged | `0` |
| `Sub-4` | Page B (`Session B`) | Exact repeat of `Sub-1` (`Session B`) | `MISS` | Proves cross-session Redis isolation against `Session A` | `2` |
| `Sub-5` | Page B (`Session B`) | Exact repeat of `Sub-1` (`Session B`) | `HIT` | Same-session Redis cache hit in `Session B`; new `trace_id` | `0` |
| `Sub-6` | Page B (`Session B`) | `"What HTTP status code number is defined for Too Many Requests in RFC 6585?"` (`filters=null`) | `MISS` | Local `INSUFFICIENT` -> `ROUTING: WEB` -> `SearXNG` + `DirectWebEvidenceStrategy`; `[W*]` Web citation (`https://`); uncached (`WEB_INVOKED`) | `2` (`sanitized-content`: 0 summary calls) |
| `Sub-7` | Page B (`Session B`) | `"Summarize Borealis Snapshot Store retention, checksum algorithm, and compression level."` (`filters={"file_name":"04_borealis_storage.md"}`), then click **Cancel** mid-stream | Cancelled | Browser `AbortController` + server disconnect settlement (`active_queries` -> `0`); UI shows `Cancelled` with non-settled notice | `0–2` (depends on abort instant) |
| `Sub-8` | Page B (`Session B`) | `"What are Helios Edge Cache default TTL, max object size, and bypass header?"` (`filters=null`) | `MISS` | Verifies healthy post-cancel pipeline recovery (`450 seconds`, `256 KiB`, `X-Helios-Bypass: 1`, `[L1]` `02_helios_cache_policy.md`) | `2` |

### Offline vs Paid Scenario Boundary
- **Offline Zero-Cost (`0` paid API calls, verified cleanly in WP-A — NEVER rerun against DeepSeek):** XSS payload sanitization (`<script>`, `<img onerror>`, `[bad](javascript:...)`), unsafe citation scheme rejection (`javascript:`), `source_anchor=null` non-fabrication, `404 SESSION_NOT_FOUND` non-replay, `Host`/`Origin`/CSP/traversal rejection, `BLOCKED`/`MAINTENANCE`/`SHUTTING_DOWN` gates, strict SSE truncation/duplicate-final guards, and session-timeout/coalescing races.
- **Zero-LLM Live Ops (`0` DeepSeek calls):** `/api/v1/status` dependency/mode observation, CLI `atlasrag sync`, and CLI `atlasrag stop` (`CLEAN_SHUTDOWN` receipt).

---

## 3. Inspected Production Provider Configuration & HTTP Attempt Bounds

Verified against [`src/atlasrag/runtime/production.py`](../../src/atlasrag/runtime/production.py) and [`src/atlasrag/providers/generation/deepseek.py`](../../src/atlasrag/providers/generation/deepseek.py):

- **Query Rewrite (`DeepSeekQueryRewriteProvider`):**
  - `model_id = config.models.query_model_id` (proposed: `deepseek-flash`), `temperature=0.0`, `response_format={"type":"json_object"}`, `max_tokens=256`, `max_retries=1` (up to `2` HTTP attempts per `rewrite()` call).
  - Driven by `QueryConstructionService` (up to `3` attempts) -> worst-case `3 x 2 = 6` HTTP attempts per `MISS`.
- **Answer Generation (`DeepSeekGenerationProvider`):**
  - `model_id = config.models.generation_model_id` (proposed: `deepseek-flash`), `temperature=0.0`, `response_format={"type":"json_object"}`, `max_tokens=1024`, `max_retries=2` (up to `3` HTTP attempts per `generate()` call).
  - Driven by `AnswerProfile(max_regenerations=1)` (initial + up to `1` review regeneration) -> worst-case `2 x 3 = 6` HTTP attempts per `MISS`.
- **Web Evidence (`answer.web_evidence_strategy`):**
  - Proposed: `"sanitized-content"` -> `DirectWebEvidenceStrategy` (`WebEvidenceProfile.top_k=5`, `fetch_timeout_seconds=5.0`, `total_content_chars=12000`) -> **`0`** `DeepSeekSummaryProvider` HTTP calls (note: `"summary"` would construct `DeepSeekSummaryProvider` with `max_retries=2, max_tokens=1024` and must remain disabled).
- **Corrective Retry (`RETRY_LOCAL`):** `0` DeepSeek calls (`construct_query` is not rerun).
- **Cache `HIT` (`SessionQueryCache`):** `0` DeepSeek calls.
- **Total DeepSeek HTTP Envelope across `8` Registered Submissions:** `10–12` nominal HTTP calls; hard admission cap **`24`** HTTP requests.

---

## 4. Executable Budget Guard Proposal (`OD12-03` Gate Design)

Implement solely inside the WP-B execution harness/runner by wrapping `SharedResources.deepseek_http: httpx.AsyncClient` with a dedicated `httpx.AsyncBaseTransport` wrapper (leaving production providers [`deepseek.py`](../../src/atlasrag/providers/generation/deepseek.py) untouched):

1. **Pre-Transmission Admission Gate (Fail-Closed):**
   - Intercept every outgoing `POST` to `api.deepseek.com` inside the transport wrapper *before* transmitting bytes to the network.
   - Maintain a lock-protected monotonic counter of admitted HTTP attempts across initial calls, provider HTTP retries (`429/5xx/timeout`), `QueryConstructionService` retries, and `AnswerProfile` regenerations.
   - Once admitted count reaches **`24`**, reject the 25th attempt *prior to socket send* (`0` network bytes transmitted on attempt 25) and latch a global `halted = True` flag so no subsequent retries or queued queries fire.
2. **Exact Returned Usage Accounting & Unknown-Usage Fail-Closed Handling:**
   - Parse `response.json().get("usage")` on every completed HTTP `200` response and extract integer `prompt_tokens`, `completion_tokens`, and `total_tokens`.
   - Never estimate or claim `byte_length / 3` as a token upper bound. If `usage` is missing or malformed on a `200`, record explicit `usage_status = "USAGE_UNKNOWN"` and latch `halted = True` immediately to block further paid HTTP admissions.
3. **Stopping Thresholds vs Provider Billing Distinction:**
   - Check cumulative tokens >= **`40,000`** combined tokens or cumulative estimated cost >= **`USD 0.10`** (evaluated strictly against current official DeepSeek pricing verified at the WP-B authorization gate, not cached Stage 9 numbers) after every HTTP response.
   - **Important distinction:** Client-side thresholds prevent any *further* HTTP dispatch once crossed; they do not cancel an already in-flight HTTP request previously admitted before the threshold was reached.
4. **No Auto-Reruns & Redacted Execution Ledger:**
   - On `401/403`, `402`/billing failure, `USAGE_UNKNOWN`, admission cap, or stopping threshold breach, abort the run cleanly without automatic retry loops.
   - Emit a redacted JSON ledger recording per-attempt timestamp, sanitized URL host/path (Authorization header and query secrets stripped), HTTP status, token usage / `USAGE_UNKNOWN`, cumulative call count, cumulative tokens, and estimated USD cost.
5. **Mandatory Offline Qualification Before Live Spend:**
   - Before setting any real `DEEPSEEK_API_KEY`, qualify the transport guard against `httpx.MockTransport` proving: (a) 24 requests succeed and the 25th request is blocked pre-wire; (b) `USAGE_UNKNOWN` stops subsequent dispatches; (c) `40,000` tokens / `USD 0.10` halt subsequent dispatches; (d) zero API keys appear in ledger output.

---

## 5. Environment & Resource Preparation Plan

- **Python Environment:** Authorize `uv sync --frozen --group indexing-embedding` in a dedicated local runtime checkout/venv only when WP-B is approved (do not mutate Stage 1–12 WP-A lockfile/pyproject verification baseline).
- **Pinned Local Models (`allow_download=False` at Runtime):**
  - `Qwen/Qwen3-Embedding-0.6B` revision `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3` (`1024` dims, FP16)
  - `BAAI/bge-reranker-v2-m3` revision `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e` (FP16)
  - Pre-download exact pinned snapshots into `~/.cache/huggingface/hub/` cleanly *before* launching `atlasrag serve`.
- **Hardware & Container Preflight:**
  - Design-time host baseline (`2026-11-30`): `NVIDIA GeForce RTX 3070 Laptop GPU` (`8,192 MiB` total / `~4,599 MiB` free VRAM) and WSL2 memory (`7.6 GiB` total / `~4.4 GiB` available, `2.0 GiB` swap).
  - Re-run fresh `nvidia-smi`, `free -m`, and `docker ps` preflight before starting WP-B; ensure sufficient VRAM (`>= 3,500 MiB` free) and WSL2 RAM (`>= 3.5 GiB` available) to co-host Qwen + BGE FP16 alongside isolated Docker `postgres`, `redis`, `etcd`, `minio`, `milvus`, and `searxng`.
- **Clean Shutdown & Teardown:**
  - Stop via `atlasrag stop` (verify `CLEAN_SHUTDOWN` receipt and lock removal), tear down isolated WP-B Compose containers/volumes (`remaining=0`), delete temporary WP-B KB directory, and re-verify Stage 9 artifact integrity (`12/12 PASS`).
