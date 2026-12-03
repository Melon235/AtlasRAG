# AtlasRAG

<p align="center">
  <a href="README.md">简体中文</a> | <strong>English</strong>
</p>

<p align="center">
  <img alt="Release v1.0.0" src="https://img.shields.io/badge/Release-v1.0.0_Local--First_RAG-0f766e" />
  <img alt="Python 3.11" src="https://img.shields.io/badge/Python-3.11-3776ab" />
  <img alt="License MIT" src="https://img.shields.io/badge/License-MIT-slate" />
  <img alt="Stage 12 Delivery" src="https://img.shields.io/badge/Stage_12-local--first--7_ACCEPTED-1d4ed8" />
  <img alt="Stage 13 MCP" src="https://img.shields.io/badge/Stage_13_MCP-External_Provider_Handover-b45309" />
</p>

> **An architecture-governed, single-runtime-owned Local-First Hybrid RAG System** — uniting offline CUDA embedding & cross-encoder reranking, canonical PostgreSQL 17.8 storage, Milvus v2.6.20 hybrid retrieval, Redis 8.2.10 session-isolated caching, LangGraph corrective routing, and a zero-`innerHTML` loopback Web Demo under reproducible experimental evidence. *(Note: "Local-First" keeps retrieval, reranking, caching, and runtime control local, whereas ordinary query construction and answer generation invoke the hosted DeepSeek API and may incur provider charges rather than being fully offline generation.)*

<p align="center">
  <img src="docs/assets/screenshots/01_sub1_filtered_local_miss.png" alt="AtlasRAG Web Demo — Real CUDA Retrieval & Grounded TABLE Citation" width="88%" />
</p>
<p align="center">
  <em>Actual Web Demo (Headless Chromium · Live Run 3): Real offline CUDA <code>Qwen3</code> + <code>BGE</code> retrieval over the deterministic <code>OD12-02</code> acceptance corpus with <code>file_name</code> / <code>source_type</code> filtering, hitting the <code>TABLE</code> chunk with grounded citation <code>[L1]</code>.</em>
</p>

---

## 1. Project Overview (STAR Engineering Narrative)

### 1.1 Situation
Production RAG applications across mixed document formats (Markdown, TXT, DOCX, XLSX spreadsheets, PDFs) routinely suffer along three seams:
1. **Table context fragmentation:** Standalone `TABLE` chunks lose section headings during cross-encoder reranking and get misclassified as `AMBIGUOUS`.
2. **Split runtime ownership & GPU resource competition:** Uncoordinated CLI indexing and serving processes compete for `8 GiB` consumer VRAM, risking stale index states, torn shutdowns, and inconsistent caches.
3. **Opaque evaluation claims:** Relying on saturated `Hit@1` diagnostics or reporting budget-blocked metrics as zeros conceals true retrieval and faithfulness behavior.

### 1.2 Task
Under the [`AtlasRAG Complete Final Architecture Design Manual`](docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md) and [`ADR-001`](docs/architecture/ADR-001-part-iv-web-mcp-architecture.md)–[`ADR-003`](docs/architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md), deliver a governed **Part I Ingestion -> Part II Hybrid Retrieval & Generation -> Part III Evaluation -> Part IV Single-Runtime Server, CLI & Web Demo** system verified on `RTX 3070 8GB`, while establishing an unambiguous handover baseline for external Stage 13 **strictly local-knowledge-only** enterprise MCP implementation.

### 1.3 Action
1. **Strict Layer Boundaries & `One RAG Engine, One Runtime Owner`:**
   - LangGraph orchestration contains zero SQL, Redis, or HTTP plumbing; shared pools and GPU providers reside inside [`ApplicationComposition`](src/atlasrag/runtime/composition.py) and [`ApplicationCoordinator`](src/atlasrag/runtime/coordinator.py).
   - Machine-local [`RuntimeOwnershipLock`](src/atlasrag/runtime/ownership.py) (Linux `FLOCK` + `/proc/<pid>` UID inspection), [`RuntimeGate`](src/atlasrag/runtime/gate.py) draining leases, and [`ResourceGuard`](src/atlasrag/runtime/resources.py) semaphores **reduce resource competition through single-runtime resource governance**.
2. **Hybrid Retrieval, Honest Provenance & Tested `representation-v2` Table Resolution:**
   - **PostgreSQL `17.8` (no `pgvector`)** stores canonical metadata and chunks; **Milvus `v2.6.20` (`atlas_chunks`)** serves `Qwen/Qwen3-Embedding-0.6B` (`1024`-dim HNSW) + BM25 sparse search fused via RRF (`rrf_k=60`) and reranked locally by CUDA **`BAAI/bge-reranker-v2-m3`**.
   - Controlled CUDA BGE A/B tests verified that prefixing `TABLE` representations with `' > '.join(section_path)` breadcrumbs ([`representation-v2`](src/atlasrag/services/indexing/representation.py)) while preserving verbatim `TEXT_CHILD` **resolves the tested `TABLE` query/context-loss failure** (`0.218503 -> 0.959762`) without relaxing deterministic routing thresholds (`0.50 / 0.20`).
   - [`ParentContextService`](src/atlasrag/services/local_evidence/parent_context.py) preserves honest `source_anchor=None` on `TEXT_PARENT` while retaining `SourceAnchor` on `TABLE`. Current `QueryFilters` (`file_name`, `source_type`, `sheet_name`) provide user convenience filtering only — **no enterprise Domain ACL exists in this release**.
3. **Session-Isolated & Revision-Consistent Redis Caching:**
   - `SessionQueryCache` (`atlasrag:query:{session_id}:{runtime_fingerprint}:{request_hash}`) with [`CacheFreshnessBarrier`](src/atlasrag/runtime/cache_freshness.py) and `QUERY_WRITE_FENCE_KEY` provides **session isolation and revision consistency in the existing Web system**, caching strictly non-degraded local-only responses. `pipeline_fingerprint` changes trigger `BLOCKED` until `atlasrag recover` completes exact-set verification and cache eviction.
4. **Pure ASGI Loopback Server & Tested Safe Web Demo:**
   - Pure ASGI middleware enforces `Host`, `Origin`/`Referer`, and `X-AtlasRAG-Client` boundaries; `/api/v1/control/*` requires CLI-only `0o600 control.token` authentication.
   - Packaged static UI assets (`atlasrag/server/web/`) use incremental `Fetch` SSE parsing and `AbortController` disconnect settlement, with **tested safe zero-`innerHTML` DOM rendering and scheme validation** verified across Node and Chromium adversarial suites.

### 1.4 Result (Verified Evidence Only)

| Dimension | Verified Outcome | Reference |
|---|---|---|
| **Stage 12 Amended Scope (`local-first-7`)** | **`ACCEPTED` via combined evidence**: **`11 SATISFIED` + `2 ACCEPTED_COMBINED_EVIDENCE` + `1 DEFERRED_WITH_APPROVAL`**; historical Run 3 remains **`PARTIAL_FAILURE`** (reconciled via `F12-FINAL-02` + `7/7` zero-paid CUDA qualification); original 8-scenario acceptance **NOT PASSED** | [`ACCEPTANCE_AUDIT.md`](docs/stages/stage-12-closeout/ACCEPTANCE_AUDIT.md) |
| **Tested `TABLE` Representation Ablation** | `Sub-1` BGE rerank score lifted from `0.218503` (`AMBIGUOUS`) to **`0.959762`** (`SUFFICIENT`); all `5` negative controls `< 0.05` (`0.000080`–`0.043937`), `max_repeat_spread=0.0` | [`EXPERIMENT_REPORT.en.md`](docs/experiments/EXPERIMENT_REPORT.en.md) |
| **Redis Cache & Session Isolation** | Session A: `2,712.66 ms -> 5.07 ms` (**`~535x`**); Session B: `1,388.81 ms -> 6.75 ms` (**`~206x`**); cross-session `MISS` strictly enforced (`0` LLM calls on `HIT`) | [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](docs/stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md) |
| **Live Run 3 Cost & Hardware** | `8/8` settled `deepseek-flash` calls (`2,927` tokens / **`$0.001132236`**); **observed post-query VRAM `4,923 MiB / 8,192 MiB`** on `RTX 3070 Laptop GPU` | [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](docs/stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md) |
| **Preserved Stage 9 Evaluation** | Saturated diagnostic subset (`50` PDFs) `Hit@1=1.0` (Dense `73.79ms` / BM25 `18.27ms` / Rerank `349.72ms`); DeepEval `4.2.4` **evaluation coverage `43/100`** (`Faithfulness=0.9917` [`20/20`], `Answer Relevancy=0.9273` [`20/20`]) | [`FINAL_SCORECARD.md`](docs/stages/stage-09-closeout/FINAL_SCORECARD.md) |
| **Regression & Browser E2E** | `make verify` green; `tests/stage12` Chromium **`59/59 passed`** (`ATLASRAG_REQUIRE_BROWSER_E2E=1`); Node JS SSE/XSS suite **`11/11 passed`** | [`CLOSEOUT_REPORT.md`](docs/stages/stage-12-closeout/CLOSEOUT_REPORT.md) |

---

## 2. System Architecture

<p align="center">
  <img src="docs/assets/architecture/01_overall_system_architecture.png" alt="AtlasRAG Overall System Architecture" width="100%" />
</p>

> See **[`docs/architecture/ARCHITECTURE_OVERVIEW.en.md`](docs/architecture/ARCHITECTURE_OVERVIEW.en.md)** for all five vector/raster diagrams (including verified `RagCore` + retained Web branch semantics and the future external MCP boundary).

---

## 3. Additional Web Demo Screenshots (Run 3 Headless Chromium)

See [`PROVENANCE.md`](docs/assets/screenshots/PROVENANCE.md) for all seven verified Run 3 captures and SHA-256 digests:

| Cross-Document Synthesis (`Sub-2` · `1,472.9 ms`) | Same-Session Cache HIT (`Sub-3` · `5.1 ms`) |
|---|---|
| ![Sub-2 Cross-Document MISS](docs/assets/screenshots/02_sub2_cross_doc_miss.png) | ![Sub-3 Cache HIT](docs/assets/screenshots/03_sub3_same_session_hit.png) |
| Combines `03_aurora_scheduler_notes.txt` (`TEXT_PARENT`, `source_anchor=null`) & `01_helios_overview.md` (`TABLE`). | Skips retrieval & DeepSeek (`ACCEPTED -> FINAL`), dropping latency to **`5.1 ms`**. |

| In-Flight Abort & Settlement (`Sub-7` Cancelled) | Post-Cancel Recovery (`Sub-8` · `1,489.3 ms`) |
|---|---|
| ![Sub-7 Browser Cancelled](docs/assets/screenshots/07_sub7_browser_cancelled.png) | ![Sub-8 Post-Cancel Recovery](docs/assets/screenshots/08_sub8_post_cancel_recovery.png) |
| `AbortController` triggers server disconnect supervision (`0` DeepSeek charges). | Next turn succeeds cleanly with `450 seconds`, `256 KiB`, `X-Helios-Bypass: 1`, `[L1]`/`[L2]`. |

---

## 4. Key Experimental Results

<p align="center">
  <img src="docs/assets/experiments/bge_ab_representation_comparison.png" alt="CUDA BGE A/B Representation Experiment" width="100%" />
</p>

<p align="center">
  <img src="docs/assets/experiments/redis_cache_and_latency_breakdown.png" alt="Redis Session Cache and Pipeline Latency" width="100%" />
</p>

- Full quantitative tables, controls, and methodological limits: **[`docs/experiments/EXPERIMENT_REPORT.en.md`](docs/experiments/EXPERIMENT_REPORT.en.md)** (reproducible script: [`generate_charts.py`](docs/assets/experiments/generate_charts.py)).

---

## 5. Quickstart

> Full config schema, `representation-v2` template, and secure `ATLASRAG_CONFIG_JSON` secret injection live in **[`docs/web-demo-launch.md`](docs/web-demo-launch.md)**; interactive walkthrough in **[`docs/demo/DEMO_SCRIPT.en.md`](docs/demo/DEMO_SCRIPT.en.md)**.

> **Environment Consistency Note:** Always sync optional groups once (`--group indexing-embedding`, plus parser groups if needed), and invoke CLI tools using `uv run --no-sync` (or directly via `.venv/bin/atlasrag`) so `uv` does not resynchronize `.venv` and strip CUDA `torch`/`transformers`. Note that ordinary `ask` or Web queries invoke the configured DeepSeek API and may incur provider charges.

```bash
# 1. One-time install with locked CUDA embedding & reranking groups (add --group parsing-docling --group parsing-mineru for Office/PDF)
uv sync --frozen --group indexing-embedding

# 2. Configure local credentials in gitignored deploy/local/.env and start Compose infrastructure
cp deploy/local/.env.example deploy/local/.env && chmod 600 deploy/local/.env
make infra-up && make infra-wait && make migrate

# 3. Pre-stage pinned offline HuggingFace models (using --no-sync to preserve synced groups)
uv run --no-sync python -c '
from huggingface_hub import snapshot_download
from atlasrag.providers.embedding.qwen import QWEN_MODEL_ID, QWEN_REVISION, _ASSETS
from atlasrag.providers.reranker.bge import BGE_RERANKER_ASSETS, BGE_RERANKER_MODEL_ID, BGE_RERANKER_REVISION
snapshot_download(repo_id=QWEN_MODEL_ID, revision=QWEN_REVISION, allow_patterns=_ASSETS)
snapshot_download(repo_id=BGE_RERANKER_MODEL_ID, revision=BGE_RERANKER_REVISION, allow_patterns=BGE_RERANKER_ASSETS)
'

# 4. Terminal 1: Start local server + Web Demo (see docs/web-demo-launch.md for config & secrets)
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 LANGSMITH_TRACING=false \
uv run --no-sync atlasrag serve --config /path/to/atlasrag-runtime.json --host 127.0.0.1 --port 8000

# 5. Terminal 2: Verify health, sync, query (may incur DeepSeek charges), and shut down cleanly
uv run --no-sync atlasrag health --ready
uv run --no-sync atlasrag sync
uv run --no-sync atlasrag ask --stream "What is the Helios Gateway telemetry port?"
uv run --no-sync atlasrag stop
```

---

## 6. Offline Verification

```bash
make verify                 # ruff format/lint + mypy strict + import/architecture guards + CPU contract/unit suites
make architecture-check     # Architecture layer and forbidden-tracked-file checks
make test-stage12-js        # Vanilla JS SSE parser and safe DOM/URL validation suite
```

---

## 7. Documentation & External MCP Handover

- **Master Documentation Hub:** [`docs/README.md`](docs/README.md)
- **Architecture & ADRs:** [`ARCHITECTURE_OVERVIEW.en.md`](docs/architecture/ARCHITECTURE_OVERVIEW.en.md) · [`Design Manual`](docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md) · [`ADR-001`](docs/architecture/ADR-001-part-iv-web-mcp-architecture.md) · [`ADR-002`](docs/architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) · [`ADR-003`](docs/architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)
- **Experiments & Audits:** [`EXPERIMENT_REPORT.en.md`](docs/experiments/EXPERIMENT_REPORT.en.md) · [`CLOSEOUT_REPORT.md`](docs/stages/stage-12-closeout/CLOSEOUT_REPORT.md) · [`ACCEPTANCE_AUDIT.md`](docs/stages/stage-12-closeout/ACCEPTANCE_AUDIT.md)
- **Portfolio & Interview Prep:** [`RESUME_PROJECT.en.md`](docs/portfolio/RESUME_PROJECT.en.md) · [`INTERVIEW_GUIDE.zh-CN.md`](docs/portfolio/INTERVIEW_GUIDE.zh-CN.md)
- **External Provider Stage 13 MCP Technical Handover (Simplified Chinese):** [`AtlasRAG_MCP开发技术交接文档.md`](docs/handover/AtlasRAG_MCP开发技术交接文档.md) | [`Word (.docx)`](docs/handover/AtlasRAG_MCP开发技术交接文档.docx)
- **Changelog & History:** [`CHANGELOG.md`](CHANGELOG.md) · [`DEVELOPMENT_HISTORY.md`](docs/archive/DEVELOPMENT_HISTORY.md) · [`v1.0.0.en.md`](docs/releases/v1.0.0.en.md)

---

## 8. Transparent Limitations & Deferred Boundaries

1. **Retained Production Web Fallback vs Deferred Live Search (`S12-11` / `Sub-6`):** Current Web Demo code **retains active SearXNG and `SafeHttpFetcher` fallback logic**, while live external search acceptance is explicitly deferred (`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`, `ADR-003`). Original 8-scenario WP-B1 acceptance is explicitly **NOT PASSED**; amended `local-first-7` is `ACCEPTED`.
2. **No Enterprise Domain ACL in v1.0.0:** Current `QueryFilters` (`file_name`, `source_type`, `sheet_name`) provide user filtering only and do not implement enterprise multi-tenant access control.
3. **Future Enterprise MCP Boundary (`ADR-003`):** Delegated to an external service provider for Stage 13, future enterprise MCP must enforce **strictly local-knowledge-only** execution (zero `search_external_evidence`, zero implicit Web fallback, zero DeepSeek external query rewrite, and zero-trust Domain ACLs with canonical PG revalidation).
4. **Deferred Stage 14 & Stage 9 Obligations:** Coordinated backup/restore (`§90–91`), RTX 3070 OOM stress testing, MinerU cancellation settlement, dual Web+MCP concurrency validation, and Stage 9 `S9-08`/`17`/`19`/`20`/`21`/`22` remain deferred.
