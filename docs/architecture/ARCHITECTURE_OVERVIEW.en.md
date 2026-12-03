# AtlasRAG Architecture Overview & Engineering Tradeoffs (`ARCHITECTURE_OVERVIEW`)

> **Language:** [简体中文](ARCHITECTURE_OVERVIEW.zh-CN.md) | **English**
> **Authoritative Reference:** [`AtlasRAG_Complete_Final_Architecture_Design_Manual.md`](AtlasRAG_Complete_Final_Architecture_Design_Manual.md) · Amendments: [`ADR-001`](ADR-001-part-iv-web-mcp-architecture.md) · [`ADR-002`](ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) · [`ADR-003`](ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)

---

## 1. Core Architectural Invariants

1. **Strict Layer Isolation (`AGENTS.md`):**
   - Domain contracts (`src/atlasrag/domain/`) are immutable Pydantic v2 `FrozenModel` types.
   - LangGraph orchestration graphs and nodes (`src/atlasrag/graphs/`) contain zero SQL, Redis, or HTTP plumbing and hold zero runtime dependencies inside Graph State.
   - PostgreSQL repositories (`src/atlasrag/repositories/postgres/`) never auto-commit; transaction boundaries belong strictly to explicit Units of Work (UoW).
2. **`One RAG Engine, One Runtime Owner` (`ADR-001`):**
   - Because offline CUDA Qwen3 + BGE models consume `~4.6–4.9 GiB` VRAM, running separate serving and indexing processes risks OOM and torn Milvus/cache states. Machine-level mutual exclusion is enforced by [`RuntimeOwnershipLock`](../../src/atlasrag/runtime/ownership.py) (Linux `FLOCK` + `/proc/<pid>/fdinfo` inspection), while [`ApplicationCoordinator`](../../src/atlasrag/runtime/coordinator.py) and [`RuntimeGate`](../../src/atlasrag/runtime/gate.py) coordinate draining, synchronization, recovery, and shutdown.
3. **Retry Separation (`AGENTS.md` Rule 10):**
   - Transient infrastructure connection retries live below orchestration; semantic query-rewrite retries live strictly inside `RagCoreSubgraph` under explicit budgets.

---

## 2. Five Architectural Views

### 2.1 Overall System Architecture (`01_overall_system_architecture`)

![AtlasRAG Overall System Architecture](../assets/architecture/01_overall_system_architecture.png)

> Sources: [`01_overall_system_architecture.svg`](../assets/architecture/01_overall_system_architecture.svg) · [`01_overall_system_architecture.mmd`](../assets/architecture/01_overall_system_architecture.mmd)

- **Clean Client Boundaries:** Stage 12 ships the same-origin Web Demo (`web_*` page-local memory sessions) and operational CLI (`/api/v1/control/*` protected by `0o600 control.token`); Stage 13 Enterprise MCP (`mcp_*`) is cleanly decoupled as future external-provider work under `ADR-003`.
- **Focused Data Plane Roles:** PostgreSQL `17.8` (**no `pgvector`**) stores canonical metadata and chunks; Milvus `v2.6.20` (`atlas_chunks`, `enable_dynamic_field=false`) handles Dense HNSW + BM25 sparse search; Redis `8.2.10` stores fenced exact-request Query Cache and revision-scoped Parent Context Cache.

### 2.2 Document Ingestion, `representation-v2`, & Sync Flow (`02_ingestion_and_indexing_flow`)

![Ingestion and Indexing Flow](../assets/architecture/02_ingestion_and_indexing_flow.png)

> Sources: [`02_ingestion_and_indexing_flow.svg`](../assets/architecture/02_ingestion_and_indexing_flow.svg) · [`02_ingestion_and_indexing_flow.mmd`](../assets/architecture/02_ingestion_and_indexing_flow.mmd)

- **Fingerprint-Guarded Rebuild & Recovery:** `pipeline_fingerprint` hashes model revisions, parser/chunker (`chunker-v7`), representation (`representation-v2`), and Milvus schema identities. Any drift forces `RuntimeMode.BLOCKED` until `atlasrag recover` performs full revision rebuild, exact-set Milvus verification, and stale-cache eviction.
- **Why `representation-v2` Prefixes Only `TABLE`:** [`RepresentationBuilder`](../../src/atlasrag/services/indexing/representation.py) prepends `' > '.join(section_path)` exclusively to `TABLE` chunks—demonstrating clean resolution of the tested `Sub-1` `TABLE` context-loss failure (`0.218503 -> 0.959762`)—while preserving verbatim `TEXT_CHILD` text so negative controls stay suppressed (`< 0.05`).

### 2.3 RAG Query Execution, Deterministic Routing, & Retained Web Path (`03_rag_query_execution_flow`)

![RAG Query Execution Flow](../assets/architecture/03_rag_query_execution_flow.png)

> Sources: [`03_rag_query_execution_flow.svg`](../assets/architecture/03_rag_query_execution_flow.svg) · [`03_rag_query_execution_flow.mmd`](../assets/architecture/03_rag_query_execution_flow.mmd)

- **Verified Corrective Local Retry Semantics ([`subgraph.py`](../../src/atlasrag/graphs/rag_core/subgraph.py) & [`routing.py`](../../src/atlasrag/services/rag_core/routing.py)):**
  - `construct_query` runs **once** on graph entry. When `route_local_evidence` selects `RETRY_LOCAL`, control flows to **`prepare_retry -> local_evidence`** and **never** re-invokes `QueryConstructionService` or an extra DeepSeek rewrite.
  - At most **1** corrective local retry is permitted (`max_retries=1`), preserving `original_query` and applying only bounded relaxation (dropping `filters.file_name` to `None` while retaining `source_type`/`sheet_name`, and restoring `base.original_query` on `AMBIGUOUS`).
- **Deterministic Routing Thresholds ([`sufficiency.py`](../../src/atlasrag/services/local_evidence/sufficiency.py)):**
  - Reranker branch: **`score >= 0.50`** -> `SUFFICIENT`, **`0.20 < score < 0.50`** -> `AMBIGUOUS`, **`score <= 0.20`** -> `INSUFFICIENT`.
  - Fallback RRF branch (`CandidateOrdering.RRF`): `fusion_score >= 0.03` (`minimum_rrf_score`) -> `SUFFICIENT`, else `INSUFFICIENT`.
  - *Clarification: These are deterministic rule-based routing thresholds, **not calibrated probabilities of answer correctness**.*
- **Retained Production Web Fallback & Cache Gate:**
  - The current Web Demo **retains its active production Web fallback branch** (`web_evidence`: `SearxngSearchProvider -> SafeHttpFetcher -> WebPreparationService -> build_answer_input -> answer | safe_failure`). Live external search acceptance is `DEFERRED` (`ADR-003`), not replaced by an unconditional refusal in production code. If both `local_evidence` and `web_evidence` are empty, `after_answer_input` routes to `safe_failure` (`degraded=True`).
  - `SessionQueryCache` commits only when `web_invoked == False`, execution is non-degraded, and `QUERY_WRITE_FENCE_KEY` matches; Web-invoked or degraded paths bypass cache persistence.

### 2.4 Single-Runtime Ownership & Loopback Server (`04_runtime_and_application_architecture`)

![Runtime and Application Architecture](../assets/architecture/04_runtime_and_application_architecture.png)

> Sources: [`04_runtime_and_application_architecture.svg`](../assets/architecture/04_runtime_and_application_architecture.svg) · [`04_runtime_and_application_architecture.mmd`](../assets/architecture/04_runtime_and_application_architecture.mmd)

- **Resource Governance & Safe Draining:** `RuntimeOwnershipLock` and `ResourceGuard` (`gpu_concurrency` semaphore) **reduce GPU and connection resource competition** via single-runtime coordination; `MaintenanceLease` (`sync`/`recover`) drains `active_queries` to `0` before mutating revisions, and `atlasrag stop` verifies process exit and `CLEAN_SHUTDOWN`.
- **Pure ASGI Security Middleware:** Avoids Starlette `BaseHTTPMiddleware` streaming side effects while enforcing loopback `Host`, `Origin`/`Referer`, and `X-AtlasRAG-Client` checks alongside tested zero-`innerHTML` DOM rendering and single-reader `_watch_http_disconnect` settlement.

### 2.5 Future External MCP Security Boundary (`05_future_mcp_integration_boundary`)

![Future MCP Integration Boundary](../assets/architecture/05_future_mcp_integration_boundary.png)

> Sources: [`05_future_mcp_integration_boundary.svg`](../assets/architecture/05_future_mcp_integration_boundary.svg) · [`05_future_mcp_integration_boundary.mmd`](../assets/architecture/05_future_mcp_integration_boundary.mmd)

- **Mandatory `ADR-003` Boundary:** Separated visually under a dashed `Future Work` boundary from full `RagCore` generation and Web fallback, the external Stage 13 MCP adapter executes **`Trusted Caller Authorization -> Effective Scope & Pre-Filter -> Authorized Local Retrieval/Cache -> Canonical PG Revalidation -> Structured Evidence Publication`** with zero outbound Web search and zero unauthorized model calls. See [`AtlasRAG_MCP开发技术交接文档.md`](../handover/AtlasRAG_MCP开发技术交接文档.md).
