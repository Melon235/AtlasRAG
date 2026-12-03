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
- **Why `representation-v2` Prefixes Only `TABLE`:** [`RepresentationBuilder`](../../src/atlasrag/services/indexing/representation.py) prepends `' > '.join(section_path)` exclusively to `TABLE` chunks (fixing `Sub-1` cross-encoder scoring from `0.218503` to `0.959762`) while preserving verbatim `TEXT_CHILD` text to prevent false-positive score inflation on distractors.

### 2.3 RAG Query Execution & Routing (`03_rag_query_execution_flow`)

![RAG Query Execution Flow](../assets/architecture/03_rag_query_execution_flow.png)

> Sources: [`03_rag_query_execution_flow.svg`](../assets/architecture/03_rag_query_execution_flow.svg) · [`03_rag_query_execution_flow.mmd`](../assets/architecture/03_rag_query_execution_flow.mmd)

- **Strict Cache Pollution Guard:** `SessionQueryCache` commits only when `web_invoked == False`, execution is non-degraded, and the active `QUERY_WRITE_FENCE_KEY` matches; Web-invoked or degraded paths are never cached.
- **Truthful Provenance:** `ParentContextService` expands `TEXT_CHILD` into `TEXT_PARENT` with explicit `source_anchor=None`, while preserving `SourceAnchor` on `TABLE` evidence; `CitationResolver` and the zero-`innerHTML` browser DOM renderer strictly prohibit fabricated anchors or `file://` URLs.

### 2.4 Single-Runtime Ownership & Loopback Server (`04_runtime_and_application_architecture`)

![Runtime and Application Architecture](../assets/architecture/04_runtime_and_application_architecture.png)

> Sources: [`04_runtime_and_application_architecture.svg`](../assets/architecture/04_runtime_and_application_architecture.svg) · [`04_runtime_and_application_architecture.mmd`](../assets/architecture/04_runtime_and_application_architecture.mmd)

- **Drain Before Maintenance & Verified Shutdown:** `MaintenanceLease` (`sync`/`recover`) blocks new query admissions and drains `active_queries` to `0` before mutating revisions; `atlasrag stop` verifies process exit and a written `CLEAN_SHUTDOWN` receipt.
- **Pure ASGI Middleware & Disconnect Supervision:** Avoids Starlette `BaseHTTPMiddleware` streaming side effects while enforcing loopback `Host`, `Origin`/`Referer`, and `X-AtlasRAG-Client` policies, paired with single-reader `_watch_http_disconnect` cancellation settlement.

### 2.5 Future External MCP Integration Boundary (`05_future_mcp_integration_boundary`)

![Future MCP Integration Boundary](../assets/architecture/05_future_mcp_integration_boundary.png)

> Sources: [`05_future_mcp_integration_boundary.svg`](../assets/architecture/05_future_mcp_integration_boundary.svg) · [`05_future_mcp_integration_boundary.mmd`](../assets/architecture/05_future_mcp_integration_boundary.mmd)

- **Mandatory Security Boundary (`ADR-003`):** Delegated to an external service provider for Stage 13, the enterprise data-platform MCP server must enforce zero-trust Domain ACL hard pre-filtering and Domain-Epoch-isolated Evidence Caching while remaining **strictly local-knowledge-only** (no `search_external_evidence`, no implicit SearXNG fallback, and zero outbound leakage of internal queries or chunks). Full specifications are in [`AtlasRAG_MCP开发技术交接文档.md`](../handover/AtlasRAG_MCP开发技术交接文档.md).
