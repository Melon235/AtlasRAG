# Stage 12 WP-B Execution Bundle & Readiness Manifest (`READY_FOR_OWNER_APPROVAL / PAID_EXECUTION_NOT_AUTHORIZED`)

Status: **WP-B0 Local Preparation & Offline Budget Qualification Complete / Paid Execution `PENDING_OWNER_APPROVAL`**

> **Authorization Gate:** `Paid execution authorization: PENDING_OWNER_APPROVAL`. All live DeepSeek HTTP execution remains **fail-closed** (`OwnerAuthorizationError` / `DenyAllDeepSeekTransport`) until the owner explicitly authorizes WP-B1 execution with a live API key and confirms execution timing.

---

## 1. WP-B0 Preparation Summary (`0` Paid API Calls Executed)

| Verification Dimension | Verified WP-B0 Evidence |
|---|---|
| Final WP-A Residual Correction | `executeSessionRequestWithTimeout` in [`src/atlasrag/server/web/app.js`](../../../src/atlasrag/server/web/app.js) bounds both `fetch` headers and `res.json()` response-body parsing cleanly; regression test in [`tests/stage12/web_client.test.mjs`](../../../tests/stage12/web_client.test.mjs) |
| Isolated `indexing-embedding` Env | `/home/melon/.cache/atlasrag-wpb-venv` created via `uv sync --frozen --group indexing-embedding` (`pyproject.toml`, `uv.lock`, and repo `.venv` untouched); Python `3.11.16`, `torch==2.13.0+cu126`, `transformers==5.19.0`, `huggingface-hub==1.33.0`, `safetensors==0.8.0` |
| Pinned Weight Snapshots (`local_files_only=True`) | `Qwen/Qwen3-Embedding-0.6B` rev `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3` (`6` files, `1,207,469,240` bytes); `BAAI/bge-reranker-v2-m3` rev `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e` (`6` files, `2,293,242,108` bytes) |
| Real CUDA Initialization (`HF_HUB_OFFLINE=1`) | `NVIDIA GeForce RTX 3070 Laptop GPU`; `QwenEmbeddingProvider` (`1024` dims, norm `1.0`) + `BgeRerankerProvider` (`reranker_not_none=true`, scores `[0.547464, 2.2e-05]`); `model_init_elapsed_seconds=26.684` |
| Measured Host VRAM / RAM Under Active Serving | Baseline VRAM `2,621` used / `5,400` free / `8,192` total MiB -> Serving VRAM `4,734` used / `3,287` free MiB (`torch` allocated `2,227.53 MiB`, reserved `2,252.0 MiB`); Baseline RAM `4,562 MiB` avail (`3,243 MiB` used, swap `818 MiB`) -> Serving RAM `2,325 MiB` avail (`5,480 MiB` used, swap `1,356 MiB`) |
| Isolated 6-Container Infrastructure | Ephemeral Stage 10/12 Compose stack (`postgres`, `redis`, `etcd`, `minio`, `milvus`, `searxng`) with loopback bindings (`127.0.0.1`), `alembic upgrade head`, and `remaining=0` cleanup |
| Synthetic 4-File Ingestion (`atlasrag sync`) | `4/4` files `READY` (`1,222` UTF-8 bytes, `13` total chunks), `knowledge_verified=true`, `/api/v1/status` reports `mode="SERVING"`, `ready=true`, `query_cache="ACTIVE"`, all 6 dependencies `"HEALTHY"` |
| Lifecycle & DeepSeek Isolation | `atlasrag stop --json` returned `"status": "CLEAN_SHUTDOWN"`; `DenyAllDeepSeekTransport` recorded `0` DeepSeek HTTP calls |
| Offline Budget Guard Qualification | [`tests/stage12/test_wpb_budget_guard.py`](../../../tests/stage12/test_wpb_budget_guard.py) passed all `30` test items covering the `15` mandatory guard scenarios |

---

## 2. Frozen Pinned Local Model Snapshots

| Role | Repo ID & Pinned Revision | Snapshot Path | Files | Exact Bytes | CUDA Verification |
|---|---|---|---:|---:|---|
| Embedding (`1024`-dim) | `Qwen/Qwen3-Embedding-0.6B` @ `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3` | `/home/melon/.cache/huggingface/hub/models--Qwen--Qwen3-Embedding-0.6B/snapshots/97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3` | `6` | `1,207,469,240` | `embed_query()` dim=`1024`, norm=`1.0` |
| Reranker (`max_input_tokens=8192`) | `BAAI/bge-reranker-v2-m3` @ `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e` | `/home/melon/.cache/huggingface/hub/models--BAAI--bge-reranker-v2-m3/snapshots/953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e` | `6` | `2,293,242,108` | `score()` relevant `0.547464` > distractor `2.2e-05` |

Both providers execute strictly in offline snapshot mode (`allow_download=False`, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`), preventing silent runtime network pulls.

---

## 3. Verified Live Official DeepSeek API Pricing & Request Compatibility (`2026-12-01`)

Verified directly against official DeepSeek documentation (`https://api-docs.deepseek.com/quick_start/pricing`, checked `2026-12-01T08:45:00Z`):

- **Active Model Identifier:** `deepseek-flash` (backing `DeepSeek-V4.1-Flash-1017`, `1M` context, `384K` max output; OpenAI-compatible `POST https://api.deepseek.com/v1/chat/completions`).
- **Token Pricing (USD per 1M tokens):**

| Pricing Tier & UTC Window | Input (Cache Hit) | Input (Cache Miss) | Output |
|---|---:|---:|---:|
| **Peak** (`01:00–04:00` & `06:00–10:00` UTC Mon–Fri, excl. CN public holidays) | `$0.006` | `$0.30` | `$1.20` |
| **Off-Peak** (all other UTC hours & weekends, 50% discount) | `$0.003` | `$0.15` | `$0.60` |

- **Production Request Compatibility Check (`src/atlasrag/providers/generation/deepseek.py`):**
  - All production requests use `temperature=0.0`, `response_format={"type": "json_object"}`, `stream=False`, and non-thinking mode.
  - All three system/user prompts (`DeepSeekQueryRewriteProvider._SYSTEM`, `DeepSeekGenerationProvider` `UNTRUSTED_EVIDENCE_DATA_JSON`, `DeepSeekSummaryProvider._SYSTEM`) explicitly include `"JSON"`, satisfying DeepSeek `json_object` rules.
  - Budget guard accounts for `usage.prompt_tokens`, `usage.completion_tokens`, `usage.total_tokens`, `usage.prompt_cache_hit_tokens`, `usage.prompt_cache_miss_tokens`, and optional `usage.completion_tokens_details.reasoning_tokens` cleanly, using conservative peak rates unless `pricing_tier="off_peak"` is verified at run start.

---

## 4. Frozen Synthetic Corpus Manifest (`OD12-02`) & Verified Ingestion

Four non-sensitive English synthetic files (`1,222` UTF-8 bytes total) materialized and integrity-verified by [`tests/stage12/wpb_harness.py`](../../../tests/stage12/wpb_harness.py), then ingested exclusively via `atlasrag sync`:

| File (`relative_source_path`) | `SourceType` | UTF-8 Bytes | Verified SHA-256 | Ingestion Status (`WP-B0`) | Indexed Chunks |
|---|---|---:|---|---|---:|
| `01_helios_overview.md` | `MD` | `473` | `32a89951e0b6f2df0e1aebd19a344bbb1e3413e909e12876d505b4dc19367717` | `READY` | `5` |
| `02_helios_cache_policy.md` | `MD` | `249` | `567f7b3adb9ef9192e89f2cdce423b61bb0a84d99bf0bbfff8758818f20bf9ca` | `READY` | `4` |
| `03_aurora_scheduler_notes.txt` | `TXT` | `305` | `8b8236284fcb5e74d42d63fdbd37b540b7a4525451116abcf5cbe4806b51785c` | `READY` | `2` |
| `04_borealis_storage.md` | `MD` | `195` | `e5f4cafcb827c45e3032885e92b4cbd4322130c42dc380eef214a80ada294e9d` | `READY` | `2` |

### Exact File Contents (LF Line Endings)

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

## 5. Frozen Registered Browser Query Plan (`8` Submissions Max)

Exactly `8` browser submissions (`Sub-1`..`Sub-8`) are registered for WP-B1 live execution once owner authorization is granted:

| # | Session | Query & `QueryFilters` | Expected Cache | Expected Outcome & Evidence | Cancellation Policy | Nominal DeepSeek Calls |
|---|---|---|---|---|---|---:|
| `Sub-1` | `Session A` | `"What is the Helios Gateway telemetry port and maintenance window?"` (`{"source_type":"MD","file_name":"01_helios_overview.md"}`) | `MISS` | Local filtered RAG (`9443`, `Sunday 02:00 UTC`, `[L1]` `01_helios_overview.md`) | — | `2` |
| `Sub-2` | `Session A` | `"Which telemetry port does Aurora Batch Scheduler depend on, and what are Aurora's heartbeat interval and Helios Gateway's warmup time?"` (`null`) | `MISS` | Cross-doc synthesis (`9443`, `12 seconds`, `18 seconds`, `.md` + `.txt` with `source_anchor=None`) | — | `2` |
| `Sub-3` | `Session A` | Exact repeat of `Sub-1` | `HIT` | Redis Query Cache `HIT`; new `trace_id`; `0` LLM calls | — | `0` |
| `Sub-4` | `Session B` | Exact repeat of `Sub-1` (`Session B` after `New Session` / tab 2) | `MISS` | Cross-session Redis isolation vs `Session A` | — | `2` |
| `Sub-5` | `Session B` | Exact repeat of `Sub-1` (`Session B`) | `HIT` | Same-session Redis cache hit in `Session B` | — | `0` |
| `Sub-6` | `Session B` | `"What HTTP status code number is defined for Too Many Requests in RFC 6585?"` (`null`) | `MISS` | Local `INSUFFICIENT` -> Web (`SearXNG` + `sanitized-content` `DirectWebEvidenceStrategy`); `[W*]` Web citation (`429`); uncached | — | `2` (`0` summary calls) |
| `Sub-7` | `Session B` | `"Summarize Borealis Snapshot Store retention, checksum algorithm, and compression level."` (`{"file_name":"04_borealis_storage.md"}`), then click **Cancel** | `CANCELLED` | `PreSendCancellationBarrier` pauses deterministically *before* guarded DeepSeek admission so UI **Cancel** aborts cleanly (`active_queries -> 0`) with `0` DeepSeek HTTP spend and guard remaining unhalted | Deterministic pre-admission barrier | `0` |
| `Sub-8` | `Session B` | `"What are Helios Edge Cache default TTL, max object size, and bypass header?"` (`null`) | `MISS` | Post-cancel healthy recovery (`450 seconds`, `256 KiB`, `X-Helios-Bypass: 1`, `[L1]`) | — | `2` |

- **Total Nominal Envelope:** `10` DeepSeek HTTP calls (`5` `MISS` x `2` calls each, `0` summary calls via `web_evidence_strategy="sanitized-content"`).
- **Hard Admission Ceiling:** `24` HTTP attempts (`>= 25`th blocked pre-send).
- **Hard Cumulative Thresholds:** `40,000` combined tokens or `USD 0.10` estimated cost (blocking subsequent dispatches pre-send).

---

## 6. Budget Guard Architecture & Fail-Closed Contract

Implemented strictly in acceptance modules [`tests/stage12/wpb_harness.py`](../../../tests/stage12/wpb_harness.py) without modifying production providers, domain schemas, or LangGraph state:

- **`BudgetGuardBlockedError(ResourceExhaustedError)`:** Maps to `ErrorCode.RESOURCE_EXHAUSTED` (HTTP `503`) and is NOT a subclass of `DependencyError`, `ProviderResponseError`, `ValidationError`, `httpx.TimeoutException`, or `httpx.TransportError`, preventing automatic retry storms across `DeepSeek*Provider`, `QueryConstructionService`, and `AnswerRunner`.
- **Pre-Send Gate (Lock-Protected):** Enforces `https`, host `api.deepseek.com`, method `POST`, paths `{"/v1/chat/completions", "/chat/completions"}`, model `deepseek-flash`, unhalted latch, `admitted_attempts < 24`, `total_tokens < 40_000`, and `estimated_cost_usd < $0.10` *prior to socket transmission*.
- **Bounded Response Read & Accounting:** Streams response via `aiter_bytes()` enforcing `max_response_bytes=1_048_576`, closes upstream response stream in `finally`, validates exact nonnegative integer `usage` fields without heuristics, and returns a redacted `httpx.Response`.
- **Fail-Closed `USAGE_UNKNOWN` Latch:** Missing/malformed `usage`, non-JSON bodies, oversized responses, HTTP `>= 400` (`401`/`402`/`403`/`429`/`5xx`), timeouts, transport errors, and post-admission cancellations latch `usage_unknown=True` and `halted=True` permanently for the run.
- **Injection Path:** `create_guarded_coordinator_factory(...)` plugs directly into `ServerLauncher(..., coordinator_factory=...)` -> `ApplicationComposition.start(build_business=...)`, replacing only `SharedResources.deepseek_http` while closing the injected `httpx.AsyncClient` during `on_shutdown_settled` (and startup failure).

---

## 7. Preconditions & Fail-Closed Entry Gate for WP-B1 (Not Authorized Here)

Any future WP-B1 execution harness must enforce `assert_paid_execution_authorized(RealExecutionAuthorization(...))` (`OwnerAuthorizationError` until satisfied):

1. Explicit owner authorization (`approved=True`, `allow_paid_deepseek=True`, non-placeholder `approval_reference`).
2. Confirmed official pricing snapshot timestamp (`pricing_confirmed_at_utc`) and `web_evidence_strategy="sanitized-content"`.
3. Non-empty, non-placeholder live `DEEPSEEK_API_KEY`.
4. Passing WP-B0 offline qualification suite (`tests/stage12/test_wpb_budget_guard.py`, `30 passed`) and WP-B0 real GPU/infra preparation (`scripts/stage12_wpb_prepare.sh`, `remaining=0`).

**Current Authorization State:** `Paid execution authorization: PENDING_OWNER_APPROVAL`
