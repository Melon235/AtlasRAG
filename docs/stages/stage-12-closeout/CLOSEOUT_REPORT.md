# Stage 12 Closeout Report — Local-First Web Demo & Existing RAG Acceptance

```text
Stage 12 WP-A (Lightweight Web Demo): COMPLETE / PASS
Stage 12 WP-B0 (CUDA & Isolated Infra Readiness): COMPLETE / PASS (0 paid calls)
Stage 12 WP-B1 Historical Run 3 (wpb1-ee7f3c8848cd-63d92b35e08c): PARTIAL_FAILURE (preserved verbatim)
F12-FINAL-02 (TEXT_PARENT Citation Contract Resolution): ACCEPTED & CLOSED
Supplemental Zero-Paid Qualification: 7/7 PASS (0 paid calls)
Stage 12 WP-B1 Amended Delivery (local-first-7): ACCEPTED
Original Full 8-Scenario WP-B1 Acceptance: NOT PASSED (Sub-6 deferred; Run 3 Sub-8 historical PARTIAL_FAILURE)
Sub-6 (Live External Web Search / S12-11): DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION
Accepted Candidate Commit: 7693b72d83bb66a971381d337ca7338fc75813f5
Manifest Digest: bd060b31956cfec5a1473662dec74d112c0b1914136f511239f076f91fea631e
Remote Candidate Verification: CI 47037500682 (1/1 SUCCESS) | Integration 47037500345 (11/11 SUCCESS)
Stage 9 Artifact Integrity: 12/12 PASS (5/5 atlasrag-stage9-realpilot-* containers intact)
Stage 13 MCP: DELEGATED TO EXTERNAL SERVICE PROVIDER (Strictly Local-Knowledge-Only per ADR-003)
Stage 14: DEFERRED
```

- **Repository / Branch:** `Melon235/AtlasRAG` / `stage/12-web-demo-rag-acceptance`
- **Accepted `main` Baseline:** `d2b7e8cb6f0edd3cff032f1cca599773a5d4ed84` (`PR #13` merged)
- **Architecture Authorities:**
  - [`AtlasRAG_Complete_Final_Architecture_Design_Manual.md`](../../architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md) (preserved unmodified)
  - [`ADR-001-part-iv-web-mcp-architecture.md`](../../architecture/ADR-001-part-iv-web-mcp-architecture.md) (preserved unmodified)
  - [`ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md`](../../architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) (preserved unmodified)
  - [`ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md`](../../architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md) (final `local-first-7` delivery scope & external MCP boundary)
- **Closeout & Audit Records:**
  - [`ACCEPTANCE_AUDIT.md`](./ACCEPTANCE_AUDIT.md)
  - [`WP_B1_AMENDED_ACCEPTANCE_AUDIT.md`](./WP_B1_AMENDED_ACCEPTANCE_AUDIT.md) (preserved)
  - [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](./EXPERIMENTAL_EVIDENCE_SUMMARY.md)
  - [`evidence_integrity.json`](./evidence_integrity.json)
  - [`WP_B_HANDOFF.md`](./WP_B_HANDOFF.md) (historical WP-B0 readiness record, preserved)

---

## 1. Final Project Delivery Scope Decision

Under [`ADR-003`](../../architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md), AtlasRAG's current implementation project concludes with:

1. **Functional local-first RAG Web application:** Single-process `atlasrag serve` hosting same-origin static HTML/CSS/JS (`src/atlasrag/server/web/`), `/api/v1/*` HTTP/SSE streaming, page-local in-memory session isolation, safe zero-`innerHTML` Markdown & citation rendering, request-ownership cancellation, and operational CLI (`atlasrag ask|health|status|sync|recover|stop`).
2. **Real CUDA retrieval and reranking:** Pinned offline `Qwen/Qwen3-Embedding-0.6B` (`97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`) and `BAAI/bge-reranker-v2-m3` (`953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`) over PostgreSQL `17.8`, Milvus `v2.6.20` (`etcd` + `minio`), and Redis `8.2.10`, using `representation-v2` contextualized `TABLE` indexing.
3. **Real DeepSeek RAG execution evidence:** Preserved Run 3 (`wpb1-ee7f3c8848cd-63d92b35e08c`, `deepseek-flash`, `8/8` settled requests, `2,927` tokens, `$0.001132236` estimated cost) reconciled via `F12-FINAL-02` and `7/7` supplemental zero-paid real-CUDA Chromium qualification (`0` post-Run-3 paid calls).
4. **Experimental evaluation and reproducibility documentation:** Controlled CUDA BGE A/B experiment (`0.218503` -> `0.959762`), `v1 -> v2` revision rebuild + exact-set Milvus + Redis cache invalidation verification, preserved Stage 9 contextual scorecard (`12/12` artifacts intact), and normal-user launch documentation ([`README.md`](../../../README.md) & [`docs/web-demo-launch.md`](../../web-demo-launch.md)).
5. **Final repository closeout and PR merge review:** Verified closeout commit, push to `stage/12-web-demo-rag-acceptance`, and open Stage 12 PR against `main` (stop before merge).
6. **Subsequent post-merge activities (outside Stage 12 PR):** Project packaging and MCP technical handover documentation for the external Stage 13 MCP service provider.

Production retrieval, indexing, generation, runtime, caching, security, and Web UI code remain **frozen and unchanged** during `WP-C` (`7693b72d...` production behavior preserved identically).

---

## 2. Summary of Stage 12 Acceptance & Evidence Reconciliation

Full per-requirement reconciliation (`14/14` rows) is documented in [`ACCEPTANCE_AUDIT.md`](./ACCEPTANCE_AUDIT.md):

- **In-Scope `local-first-7` Requirements (`13/13`):**
  - `11` directly **`SATISFIED`** (`S12-01`–`S12-09`, `S12-12`, `S12-14`).
  - `2` **`ACCEPTED_COMBINED_EVIDENCE`** (`S12-10` local RAG execution including `F12-FINAL-02` `Sub-8` retrospective adjudication + `7/7` zero-paid qualification; `S12-13` runtime resource/accounting + post-fix runner tail checks & `CLEAN_SHUTDOWN`).
- **Explicitly Deferred Requirement (`1/1`):**
  - `S12-11` (`Sub-6` live SearXNG fallback): **`DEFERRED_WITH_APPROVAL`** (`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`). Existing SearXNG/Web implementations (`SearxngSearchProvider`, `SafeHttpFetcher`, `WebPreparationService`, `WebEvidenceRunner`, `DirectWebEvidenceStrategy`) remain intact in `src/atlasrag/` and covered by offline/local-transport tests; no live Web experiments were performed.
- **Controlled CUDA BGE A/B & `v1 -> v2` Rebuild Summary ([`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](./EXPERIMENTAL_EVIDENCE_SUMMARY.md)):**
  - `representation-v1` raw `TABLE` score on `Sub-1`: `0.218503` (`AMBIGUOUS`, `< 0.5`).
  - `representation-v2` `section_path`-contextualized `TABLE` score on `Sub-1`: `0.959762` (`SUFFICIENT`, `>= 0.5`), with `TEXT_CHILD` passages left verbatim and original sufficiency thresholds (`0.5` / `0.2` / `0.03`) strictly unchanged.
  - Full positive and negative controls passed with `0.0` repeat spread; `v1 -> v2` rebuild verified new revisions, exact-set Milvus projection/BM25 isolation, and `CacheFreshnessBarrier` Redis invalidation.

---

## 3. Evidence Preservation & Integrity Verification

All historical and supplemental artifacts are inventoried with exact byte sizes and SHA-256 digests in [`evidence_integrity.json`](./evidence_integrity.json):

- **Historical WP-B1 Executions (`/home/melon/.local/state/atlasrag/stage12_wpb1/`):**
  - `13` immutable claim files (`live_claims/`) + `Run 1` (`2` files, `FAILED`) + `Run 2` (`3` files, `FAILED`) + `Run 3` (`9` files, `PARTIAL_FAILURE`, incl. all `7` real browser screenshots) — **27/27 files verified bit-for-bit unmodified**.
- **Supplemental Zero-Paid & Experiment Evidence (`/home/melon/.local/state/atlasrag/stage12_wpb1/supplemental_zero_paid/`):**
  - `12` durable artifact files (`bge_ab_experiment.py`, `bge_ab_results.json`, `wpb0_prep_evidence.json`, `wpb1_diagnostic.json`, `wpb1_zero_paid_chromium.json`, and `7` `zero_paid_shots/Sub-*.png`) + `PROVENANCE.json` (**13/13 files verified**; excluded from Git per `AGENTS.md`).
- **Historical Stage 9 Artifacts (`docs/stages/stage-09-closeout/artifact_integrity.json`):**
  - **`12/12` SHA-256 and byte-size matches**; all `5` `atlasrag-stage9-realpilot-*` Docker containers and historical worktrees preserved intact.

---

## 4. Known Limitations, Deferred Requirements, & MCP Handover Boundary

### 4.1 Known Limitations & Residual Risks
1. **Bounded Synthetic Corpus:** Stage 12 `WP-B1` (`OD12-02`) validates end-to-end mechanics over `4` files (`13` chunks, `1,222` B) rather than large-corpus ranking differentiation.
2. **Single Live Run (`N=1`) + Deferred Web (`Sub-6`):** Paid DeepSeek execution reflects `N=1` live `local-first-7` run (`8` requests, `2,927` tokens) supplemented by zero-paid CUDA/Chromium runs; live external SearXNG search (`S12-11`) remains unverified in the target host network environment.
3. **Host Memory Footprint:** Loading `Qwen3-Embedding-0.6B` + `BgeRerankerProvider` (`FP16`) alongside the Docker stack consumes `~4.9 GiB / 8,192 MiB` GPU VRAM and `~5.2 GiB / 7,805 MiB` host RAM (`~1.66 GiB` swap on an `8 GiB` WSL2 host); `16 GiB+` system RAM is recommended for comfortable local usage.
4. **Stage 9 Partial Evaluation Scope:** Stage 9 DeepEval remains `DEEPEVAL_PANEL_20_PARTIAL` (`Faithfulness` `20/20 = 0.9917`, `Answer Relevancy` `20/20 = 0.9273`, `Contextual Relevancy` `3/20 = 0.2587`, `Contextual Precision/Recall` `0/20` `NOT_EXECUTED`).

### 4.2 Deferred Requirements
- **Stage 12 (`S12-11` / `Sub-6`):** Live SearXNG external Web search acceptance (`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`).
- **Stage 13 (External Provider):** Domain-aware MCP server (`ADR-003`).
- **Stage 14 (`DEFERRED`):** Coordinated backup/restore (`§90–91`), full RTX 3070 8GB OOM stress testing, real MinerU subprocess cancellation settlement, combined Web+MCP validation, transferred Stage 9 obligations (`S9-17`, `S9-21`), and Final Part IV Acceptance (`§94`).
- **Stage 9 (`APPROVED_DEFERRED`):** `S9-08` remainder, `S9-19` (`FULL_CORPUS`), `S9-20` (`NEGATIVE_ONLY`), and `S9-22` (ablations).

### 4.3 Stage 13 MCP Technical Handover Boundary Summary
Per [`ADR-003`](../../architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md), Stage 13 MCP implementation is delegated to an external service provider and governed by the following non-negotiable security and architectural boundaries:
1. **Strictly Local-Knowledge-Only:** Must query and return evidence solely from the authorized local knowledge base / enterprise data platform.
2. **No External Web Search & No Implicit Web Fallback:** Must **not** expose `search_external_evidence` or silently fall back to SearXNG / outbound HTTP fetch when local evidence is insufficient.
3. **No Unauthorized External Disclosure:** Must never transmit internal queries, domain metadata, ACLs, or evidence to unauthorized external endpoints.
4. **Single-Runtime & Zero-Trust Invariants:** Must integrate under one `ApplicationComposition` / `ApplicationCoordinator` / `RuntimeGate` with domain & security-level hard pre-filtering, disjoint Web vs MCP sessions, and permission-aware Evidence Cache isolation.

*(Detailed project packaging and the external MCP technical handover package will be prepared separately after Stage 12 PR merge and verification.)*
