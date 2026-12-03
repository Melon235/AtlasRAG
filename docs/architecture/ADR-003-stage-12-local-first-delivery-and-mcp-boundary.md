# ADR-003: Stage 12 Local-First Delivery Scope & Stage 13 External-Provider MCP Boundary

- **Status:** `OWNER_APPROVED` (`Stage 12 local-first-7 ACCEPTED`; Stage 13 MCP delegated to external service provider; Stage 14 `DEFERRED`)
- **Date:** `2026-12-03`
- **Branch / Candidate Commit:** `stage/12-web-demo-rag-acceptance` / `7693b72d83bb66a971381d337ca7338fc75813f5`
- **Manifest Digest:** `bd060b31956cfec5a1473662dec74d112c0b1914136f511239f076f91fea631e`
- **Amends / Scopes:** [`ADR-001-part-iv-web-mcp-architecture.md`](ADR-001-part-iv-web-mcp-architecture.md) and [`ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md`](ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) (narrowly scoped delivery & Stage 13 MCP handover boundary amendment; historical Stage 1–11 and Stage 9 decisions remain unmodified)
- **Primary Architecture Authority:** [`AtlasRAG_Complete_Final_Architecture_Design_Manual.md`](AtlasRAG_Complete_Final_Architecture_Design_Manual.md)

---

## 1. Context & Owner-Approved Final Project Delivery Scope

Following completion of Stage 12 `WP-A` (same-origin lightweight Web Demo), `WP-B0` (real CUDA & isolated infrastructure readiness), three historical `WP-B1` paid DeepSeek executions, and Owner acceptance of `F12-FINAL-02` (`WP_B1_AMENDED_ACCEPTANCE_AUDIT.md`), the Owner approved concluding the current AtlasRAG implementation project under the amended **`local-first-7`** delivery scope without executing a fourth paid DeepSeek run:

1. **Functional local-first RAG Web application:** Single-process loopback server (`atlasrag serve`) with same-origin static HTML/CSS/JS UI (`GET /`, `GET /static/app.css`, `GET /static/app.js`), SSE streaming, page-local session isolation, cancellation, safe Markdown/citation rendering, and operational CLI (`atlasrag ask|health|status|sync|recover|stop`).
2. **Real CUDA retrieval and reranking:** Offline-pinned `Qwen/Qwen3-Embedding-0.6B` (`97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`) and `BAAI/bge-reranker-v2-m3` (`953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`) over PostgreSQL `17.8`, Milvus `v2.6.20` (with `etcd` + `minio`), and Redis `8.2.10`.
3. **Real DeepSeek RAG execution evidence:** Preserved live Run 3 (`wpb1-ee7f3c8848cd-63d92b35e08c`, `deepseek-flash`, `8/8` settled requests, `2,927` total tokens, `$0.001132236` confirmed estimated cost) combined with `F12-FINAL-02` retrospective `Sub-8` adjudication and `7/7` supplemental zero-paid real-CUDA + PostgreSQL/Redis/Milvus + Chromium qualification.
4. **Experimental evaluation and reproducibility documentation:** Stage 12 closeout audit, experimental evidence summary (including the controlled CUDA BGE A/B experiment and preserved Stage 9 contextual diagnostics), and reproducible normal-user launch documentation.
5. **Final repository closeout and PR merge review:** Commit, push, remote CI/Integration verification, and Stage 12 PR against `main`.
6. **Subsequent post-merge deliverables (out of Stage 12 PR scope):**
   - Project packaging (prepared separately after Stage 12 merge and verification).
   - Technical handover documentation for the external Stage 13 MCP service provider (prepared separately after Stage 12 merge and verification).

---

## 2. Live External Search Deferral & Retained Codebase Interfaces

- **Deferred Acceptance Requirement:** `Sub-6` (`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`) / Stage 12 requirement `S12-11` (live SearXNG Web fallback acceptance) is **explicitly deferred with Owner approval** due to external host/proxy networking constraints.
- **Honest Status Distinction:**
  - Amended Stage 12 `WP-B1` (`local-first-7`) is **ACCEPTED**.
  - Original full eight-scenario `WP-B1` acceptance (which included live `Sub-6` SearXNG execution) is explicitly recorded as **NOT PASSED**.
- **Retained Production Code:** Existing SearXNG and Web retrieval modules (`SearxngSearchProvider`, `SafeHttpFetcher`, `WebPreparationService`, `WebEvidenceRunner`, `DirectWebEvidenceStrategy`, `BatchSummaryWebEvidenceStrategy`) remain **intact and unchanged** in `src/atlasrag/`, covered by offline and local-transport unit/contract tests (`tests/stage7/`, `tests/stage8/`).
- **Operational Freeze:** No live Web experiments or networking troubleshooting are performed in Stage 12 `WP-C`, and production retrieval/routing/Web code is frozen.

---

## 3. Stage 13 MCP Handover Boundary Amendment (Strictly Local-Knowledge-Only)

Stage 13 MCP implementation is **delegated to an external service provider** rather than implemented in this repository phase. To align with enterprise data-platform security requirements, this ADR narrows the future Stage 13 MCP boundary previously sketched in `ADR-001` (`§76.3`, `§76.4`) and `ADR-002` (`search_external_evidence`):

1. **Strictly Local-Knowledge-Only MCP Surface:** The future enterprise data-platform MCP server must retrieve and publish evidence **strictly from the authorized local knowledge base / canonical enterprise corpus**.
2. **No External Web Search Tool:** Do **not** expose `search_external_evidence` or any outbound SearXNG/HTTP search or fetch tool in the enterprise MCP interface.
3. **No Implicit Web Fallback:** When local evidence is `INSUFFICIENT` or `AMBIGUOUS`, MCP invocations must **never** implicitly fall back to SearXNG or external HTTP fetching; they must return a bounded, explicit local-insufficiency or safe-failure outcome under the Evidence Publication Boundary.
4. **No Unauthorized External Disclosure:** Internal user queries, domain metadata, ACL context, canonical chunks, or retrieved evidence must **never** be transmitted to unauthorized external search engines or external third-party endpoints.
5. **Preserved Runtime & Security Invariants:** The external provider's Stage 13 MCP implementation must continue to respect `One RAG Engine, One Runtime Owner` (`ApplicationComposition`, `ApplicationCoordinator`, `RuntimeGate`), zero-trust domain/security-level hard pre-filtering, disjoint Web vs MCP session identity, and permission-aware Evidence Cache isolation without modifying frozen Part I–III contracts.

---

## 4. Preserved Deferrals & Non-Mutation of Historical Records

- **Stage 14 (`DEFERRED`):** Coordinated backup/restore (`§90–91`), full RTX 3070 8GB VRAM/OOM stress testing, real MinerU subprocess cancellation settlement, dual Web+MCP concurrency/isolation validation, transferred Stage 9 performance obligations (`S9-17`, `S9-21`), and Final Part IV Acceptance (`§94`) remain deferred.
- **Stage 9 Preserved Decisions (`APPROVED_DEFERRED`):** `S9-08` (remainder of DeepEval panel), `S9-19` (`FULL_CORPUS`), `S9-20` (`NEGATIVE_ONLY`), and `S9-22` (ablations) remain intact under [`OWNER_ACCEPTANCE_DECISION.md`](../stages/stage-09-closeout/OWNER_ACCEPTANCE_DECISION.md).
- **Historical Records Unmodified:** `ADR-001`, `ADR-002`, Stage 1–11 closeout audits, and historical Stage 12 Run 1–3 ledgers/reports remain unaltered.
