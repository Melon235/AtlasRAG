# AtlasRAG

<p align="center">
  <a href="README.md">简体中文</a> | <strong>English</strong>
</p>

<p align="center">
  <img alt="Target Release" src="https://img.shields.io/badge/Target_Release-v1.0.0_(Pre--Tag)-0f766e" />
  <img alt="Python 3.11" src="https://img.shields.io/badge/Python-3.11-3776ab" />
  <img alt="License MIT" src="https://img.shields.io/badge/License-MIT-slate" />
  <img alt="CI & Integration" src="https://img.shields.io/badge/CI_%26_Integration-36%2F36_Jobs_Passed-15803d" />
  <img alt="Stage 12 Delivery" src="https://img.shields.io/badge/Stage_12-local--first--7_ACCEPTED-1d4ed8" />
</p>

> **An architecture-governed, single-runtime-owned Local-First Hybrid RAG System** — combining offline CUDA dense embedding & cross-encoder reranking, canonical PostgreSQL 17.8 storage, Milvus v2.6.20 hybrid retrieval, Redis fenced session caching, LangGraph corrective orchestration, and a zero-`innerHTML` loopback Web Demo under reproducible experimental verification.

---

## 1. Project Overview (STAR Engineering Narrative)

### 1.1 Situation
Production enterprise RAG pipelines frequently break down along three operational seams:
1. **Structural table context loss:** Table chunks stripped of parent section headings lose semantic discriminability during cross-encoder reranking and are misclassified as `AMBIGUOUS` or `INSUFFICIENT`.
2. **Split runtime ownership & stale caches:** Separate CLI ingestion workers and serving processes compete for 8 GB consumer VRAM, risk serving stale Milvus revisions after indexing config changes, and leak partially executed tasks on client abort or shutdown.
3. **Opaque evaluation & ungrounded claims:** Reporting `Hit@1` without claim-level faithfulness diagnostics or treating budget-blocked metrics as zeros conceals real failure modes.

### 1.2 Task
Under the authoritative [`AtlasRAG Complete Final Architecture Design Manual`](docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md) and [`ADR-001`](docs/architecture/ADR-001-part-iv-web-mcp-architecture.md) / [`ADR-002`](docs/architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) / [`ADR-003`](docs/architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md), incrementally engineer and verify a complete **Ingestion (Part I) -> Hybrid Retrieval & Generation (Part II) -> Benchmark Harness (Part III) -> Single-Runtime Application Server, CLI & Web Demo (Part IV)** system running reliably on a single `RTX 3070 8GB` host, while establishing a clean, strictly local-knowledge-only handover baseline for external Stage 13 MCP implementation.

### 1.3 Action
1. **Strict Layer Boundaries & `One RAG Engine, One Runtime Owner`:**
   - LangGraph orchestration nodes contain zero SQL, Redis, or HTTP plumbing; shared pools and GPU providers live inside [`ApplicationComposition`](src/atlasrag/runtime/composition.py) and [`ApplicationCoordinator`](src/atlasrag/runtime/coordinator.py).
   - Machine-local [`RuntimeOwnershipLock`](src/atlasrag/runtime/ownership.py) (Linux `FLOCK` + `/proc/<pid>` UID verification), [`RuntimeGate`](src/atlasrag/runtime/gate.py) draining leases, and [`ResourceGuard`](src/atlasrag/runtime/resources.py) GPU concurrency semaphores prevent concurrent OOM or torn states.
2. **Hybrid Retrieval, Honest Provenance & Empirical `representation-v2`:**
   - **PostgreSQL `17.8` (no `pgvector`)** acts as the canonical store (`documents`, `elements`, `chunks`, `runtime_metadata`); **Milvus `v2.6.20` (`atlas_chunks`)** serves `Qwen/Qwen3-Embedding-0.6B` (`1024`-dim HNSW) + BM25 sparse search fused with RRF (`rrf_k=60`) and reranked locally by CUDA **`BAAI/bge-reranker-v2-m3`**.
   - A controlled CUDA BGE A/B ablation showed that prefixing only `TABLE` representations with `' > '.join(section_path)` breadcrumbs ([`representation-v2`](src/atlasrag/services/indexing/representation.py)) while keeping `TEXT_CHILD` verbatim lifts `Sub-1` rerank scores from `0.218503` to `0.959762` without relaxing `0.50 / 0.20` sufficiency thresholds.
   - [`ParentContextService`](src/atlasrag/services/local_evidence/parent_context.py) expands `TEXT_CHILD` back to `TEXT_PARENT` (preserving `source_anchor=None`) while retaining exact `SourceAnchor` metadata on `TABLE` evidence.
3. **Fenced Redis Query & Parent Caching:**
   - `SessionQueryCache` (`atlasrag:query:{session_id}:{runtime_fingerprint}:{request_hash}`) paired with [`CacheFreshnessBarrier`](src/atlasrag/runtime/cache_freshness.py) and `QUERY_WRITE_FENCE_KEY` stores only non-degraded, local-only `FinalResponse` results. Any `pipeline_fingerprint` shift transitions the server to `BLOCKED` until `atlasrag recover` completes exact-set Milvus verification and cache invalidation.
4. **Pure ASGI Loopback Server & Same-Origin Static Web Demo:**
   - Pure ASGI middleware enforces `Host`, `Origin`/`Referer`, and `X-AtlasRAG-Client` checks; `/api/v1/control/*` routes require the CLI-only `0o600 control.token` Bearer secret.
   - The zero-`innerHTML` vanilla JS Web Demo is packaged directly inside `atlasrag/server/web/`, featuring incremental `Fetch ReadableStream` SSE parsing and `AbortController` disconnect settlement.

### 1.4 Result (Verified Evidence Only)

| Dimension | Verified Measurement | Reference |
|---|---|---|
| **Stage 12 Amended Scope (`local-first-7`)** | **`ACCEPTED`**: **`11 SATISFIED` + `2 ACCEPTED_COMBINED_EVIDENCE` + `1 DEFERRED_WITH_APPROVAL` (`0` unsatisfied)** | [`ACCEPTANCE_AUDIT.md`](docs/stages/stage-12-closeout/ACCEPTANCE_AUDIT.md) |
| **Table Representation Ablation (CUDA BGE)** | `Sub-1` improved from `0.218503` (`AMBIGUOUS`) to **`0.959762`** (`SUFFICIENT`); all `5` negative controls `< 0.05` (`0.000080`–`0.043937`), `max_repeat_spread=0.0` | [`EXPERIMENT_REPORT.en.md`](docs/experiments/EXPERIMENT_REPORT.en.md) |
| **Redis Cache & Session Isolation** | Session A: `2,712.66 ms -> 5.07 ms` (**`~535x`**); Session B: `1,388.81 ms -> 6.75 ms` (**`~206x`**); cross-session `MISS` isolation & `0` LLM calls on `HIT` | [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](docs/stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md) |
| **Live Run 3 Cost & Hardware Footprint** | `8/8` settled `deepseek-flash` calls (`2,927` tokens, **`$0.001132236`**); peak VRAM **`4,923 MiB / 8,192 MiB`** on `RTX 3070 Laptop GPU` | [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](docs/stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md) |
| **Preserved Stage 9 Evaluation** | `50`-PDF diagnostic `Hit@1=1.0` (Dense `73.79ms` / BM25 `18.27ms` / Rerank `349.72ms`); DeepEval `4.2.4` `43/100` (`Faithfulness=0.9917`, `Answer Relevancy=0.9273`) | [`FINAL_SCORECARD.md`](docs/stages/stage-09-closeout/FINAL_SCORECARD.md) |
| **Remote Workflows & Chromium E2E** | **`36/36` GitHub Jobs Success** (pre-merge + post-merge CI `1/1` & Integration `11/11`); `tests/stage12` **`59/59 passed`** (`ATLASRAG_REQUIRE_BROWSER_E2E=1`) | [`CLOSEOUT_REPORT.md`](docs/stages/stage-12-closeout/CLOSEOUT_REPORT.md) |

---

## 2. System Architecture

<p align="center">
  <img src="docs/assets/architecture/01_overall_system_architecture.png" alt="AtlasRAG Overall System Architecture" width="100%" />
</p>

> See **[`docs/architecture/ARCHITECTURE_OVERVIEW.en.md`](docs/architecture/ARCHITECTURE_OVERVIEW.en.md)** for all five vector/raster diagrams (Overall System, Ingestion & Indexing, RAG Query Execution, Single-Runtime Ownership, and Future External MCP Security Boundary).

---

## 3. Verified Web Demo Screenshots (Run 3 Headless Chromium)

All screenshots below were captured live in headless Chromium during **Stage 12 Run 3 (`wpb1-ee7f3c8848cd-63d92b35e08c`)** against the deterministic `OD12-02` synthetic corpus (see [`PROVENANCE.md`](docs/assets/screenshots/PROVENANCE.md) for SHA-256 verification and audit status):

| 1. Filtered Local Query & Table Citation (`Sub-1` MISS · `2,712.7 ms`) | 2. Cross-Document Synthesis (`Sub-2` MISS · `1,472.9 ms`) |
|---|---|
| ![Sub-1 Filtered Local MISS](docs/assets/screenshots/01_sub1_filtered_local_miss.png) | ![Sub-2 Cross-Document MISS](docs/assets/screenshots/02_sub2_cross_doc_miss.png) |
| `file_name` + `source_type=MD` filters pinpoint the contextualized `TABLE` chunk with `Heading: Telemetry & Ports` across all 10 SSE events. | Synthesizes evidence across `03_aurora_scheduler_notes.txt` (`TEXT_PARENT`) and `01_helios_overview.md` (`TABLE` + `TEXT_PARENT`). |

| 3. Same-Session Cache HIT (`Sub-3` HIT · `5.1 ms`) | 4. In-Flight Abort & Settlement (`Sub-7` Cancelled) | 5. Post-Cancel Clean Recovery (`Sub-8` MISS · `1,489.3 ms`) |
|---|---|---|
| ![Sub-3 Cache HIT](docs/assets/screenshots/03_sub3_same_session_hit.png) | ![Sub-7 Browser Cancelled](docs/assets/screenshots/07_sub7_browser_cancelled.png) | ![Sub-8 Post-Cancel Recovery](docs/assets/screenshots/08_sub8_post_cancel_recovery.png) |
| Skips retrieval & DeepSeek (`ACCEPTED -> FINAL`), dropping latency from `2,712.7 ms` to **`5.1 ms`**. | `AbortController` triggers server disconnect supervision with honest settlement status and `0` DeepSeek calls. | Next query (`02_helios_cache_policy.md`) succeeds cleanly with `450 seconds`, `256 KiB`, and `X-Helios-Bypass: 1`. |

---

## 4. Key Experimental Results

<p align="center">
  <img src="docs/assets/experiments/bge_ab_representation_comparison.png" alt="CUDA BGE A/B Representation Experiment" width="100%" />
</p>

<p align="center">
  <img src="docs/assets/experiments/redis_cache_and_latency_breakdown.png" alt="Redis Session Cache and Pipeline Latency" width="100%" />
</p>

- Full quantitative tables, experimental controls, reproducibility commands, and methodological limitations: **[`docs/experiments/EXPERIMENT_REPORT.en.md`](docs/experiments/EXPERIMENT_REPORT.en.md)** (reproducible chart generator: [`generate_charts.py`](docs/assets/experiments/generate_charts.py)).

---

## 5. Quickstart

> Full configuration schema, `representation-v2` template, and secure `ATLASRAG_CONFIG_JSON` secret injection live in **[`docs/web-demo-launch.md`](docs/web-demo-launch.md)**; interactive walkthrough in **[`docs/demo/DEMO_SCRIPT.en.md`](docs/demo/DEMO_SCRIPT.en.md)**.

```bash
# 1. Install locked Python + CUDA dependencies (add --group parsing-docling --group parsing-mineru for Office/PDF)
uv sync --frozen --group indexing-embedding

# 2. Configure credentials in gitignored deploy/local/.env and start local Compose stack
cp deploy/local/.env.example deploy/local/.env && chmod 600 deploy/local/.env
make infra-up && make infra-wait && make migrate

# 3. Pre-stage pinned offline HuggingFace models (Qwen3-Embedding-0.6B + BGE-Reranker-v2-m3)
uv run --frozen --group indexing-embedding python -c '
from huggingface_hub import snapshot_download
from atlasrag.providers.embedding.qwen import QWEN_MODEL_ID, QWEN_REVISION, _ASSETS
from atlasrag.providers.reranker.bge import BGE_RERANKER_ASSETS, BGE_RERANKER_MODEL_ID, BGE_RERANKER_REVISION
snapshot_download(repo_id=QWEN_MODEL_ID, revision=QWEN_REVISION, allow_patterns=_ASSETS)
snapshot_download(repo_id=BGE_RERANKER_MODEL_ID, revision=BGE_RERANKER_REVISION, allow_patterns=BGE_RERANKER_ASSETS)
'

# 4. Serve, sync, query, and gracefully shut down (see docs/web-demo-launch.md for atlasrag-runtime.json)
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 LANGSMITH_TRACING=false \
uv run --frozen --group indexing-embedding atlasrag serve --config /path/to/atlasrag-runtime.json --host 127.0.0.1 --port 8000

uv run --frozen atlasrag health --ready
uv run --frozen atlasrag sync
uv run --frozen atlasrag ask --stream "What is the Helios Gateway telemetry port?"
uv run --frozen atlasrag stop
```

---

## 6. Offline Verification

```bash
make verify                 # ruff check/format + mypy + import/architecture guards + CPU contract/unit suites
make architecture-check     # Architecture layer and forbidden-tracked-file checks
make test-stage12-js        # Vanilla JS SSE parser and zero-innerHTML XSS security test suite
```

---

## 7. Documentation Hub & External MCP Handover

- **Master Documentation Index:** [`docs/README.md`](docs/README.md)
- **Architecture & ADRs:** [`ARCHITECTURE_OVERVIEW.en.md`](docs/architecture/ARCHITECTURE_OVERVIEW.en.md) · [`Design Manual`](docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md) · [`ADR-001`](docs/architecture/ADR-001-part-iv-web-mcp-architecture.md) · [`ADR-002`](docs/architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) · [`ADR-003`](docs/architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)
- **Experiments & Audits:** [`EXPERIMENT_REPORT.en.md`](docs/experiments/EXPERIMENT_REPORT.en.md) · [`CLOSEOUT_REPORT.md`](docs/stages/stage-12-closeout/CLOSEOUT_REPORT.md) · [`ACCEPTANCE_AUDIT.md`](docs/stages/stage-12-closeout/ACCEPTANCE_AUDIT.md)
- **Portfolio & Interview Prep:** [`RESUME_PROJECT.en.md`](docs/portfolio/RESUME_PROJECT.en.md) · [`INTERVIEW_GUIDE.zh-CN.md`](docs/portfolio/INTERVIEW_GUIDE.zh-CN.md)
- **External Provider Stage 13 MCP Technical Handover (Simplified Chinese):** [`AtlasRAG_MCP开发技术交接文档.md`](docs/handover/AtlasRAG_MCP开发技术交接文档.md) | [`Word (.docx)`](docs/handover/AtlasRAG_MCP开发技术交接文档.docx)
- **Changelog & History:** [`CHANGELOG.md`](CHANGELOG.md) · [`DEVELOPMENT_HISTORY.md`](docs/archive/DEVELOPMENT_HISTORY.md) · [`v1.0.0.en.md`](docs/releases/v1.0.0.en.md)

---

## 8. Transparent Limitations & Deferred Scope

1. **Live External Web Search (`S12-11` / `Sub-6`):** Explicitly deferred as `DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION` under `ADR-003`. Existing SearXNG/Web modules remain intact and unit-tested, while original full 8-scenario acceptance is recorded as **NOT PASSED** (amended `local-first-7` is `ACCEPTED`).
2. **External Stage 13 Enterprise MCP Boundary (`ADR-003`):** Delegated to an external service provider and strictly constrained to **local-knowledge-only** operation (no `search_external_evidence`, no implicit Web fallback on local insufficiency, zero unauthorized outbound disclosure of internal queries or chunks).
3. **Deferred Stage 14 & Stage 9 Obligations:** Backup/restore (`§90–91`), RTX 3070 OOM stress testing, MinerU cancellation settlement, dual Web+MCP concurrency validation, and Stage 9 `S9-08`/`17`/`19`/`20`/`21`/`22` remain deferred.
