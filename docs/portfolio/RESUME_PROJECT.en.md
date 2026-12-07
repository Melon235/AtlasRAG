# AtlasRAG Portfolio Summary & Resume Bullets (`RESUME_PROJECT`)

> **Language:** [简体中文](RESUME_PROJECT.zh-CN.md) | **English**
> **Target Roles:** AI Application Architect · RAG Systems Engineer · Senior LLM Backend Engineer · Applied AI Infrastructure Engineer
> **Verification Guarantee:** Every metric, model revision, latency figure, and hardware measurement below comes directly from preserved Stage 9 and Stage 12 execution logs and audit records.

---

## 1. One-Sentence Elevator Pitch

**AtlasRAG (`v1.0.0 — Local-First RAG`)** is an architecture-governed, single-runtime-owned Hybrid RAG system (offline local embeddings/reranking paired with budget-guarded `DeepSeek` query construction/generation and an active retained SearXNG web fallback whose live acceptance is deferred in Stage 12) uniting canonical PostgreSQL `17.8` storage, Milvus `v2.6.20` Dense HNSW + BM25 hybrid retrieval, offline CUDA `Qwen/Qwen3-Embedding-0.6B` & `BAAI/bge-reranker-v2-m3`, Redis `8.2.10` fenced session-isolated caching, LangGraph corrective orchestration, a zero-`innerHTML` loopback Knowledge Workbench (no Domain ACL in `v1.0.0`), and reproducible A/B table-context ablations.

---

## 2. STAR Resume Entries

### Option A — Full Senior AI/RAG Engineering Entry

> **AtlasRAG · Architecture-Governed Local-First Hybrid RAG System** (*Sole Architect & Core Implementer · Stages 0–12 · Python 3.11, FastAPI, LangGraph, PostgreSQL 17.8, Milvus v2.6.20, Redis 8.2.10, CUDA*)
>
> - **Situation & Task:** Designed and incrementally delivered an end-to-end local-first RAG system under strict architectural boundaries (`One RAG Engine, One Runtime Owner`, SQL/Redis/HTTP-free LangGraph nodes, non-auto-committing repositories) capable of running reliably inside an `8 GiB` consumer GPU (`RTX 3070`) while reducing GPU concurrency contention and addressing tested table context loss, stale cross-version caches, and torn shutdown/cancellation states.
> - **Action — Hybrid Retrieval & Empirical `representation-v2` Fix:** Built canonical PostgreSQL `17.8` storage (no `pgvector`) + Milvus `v2.6.20` (`atlas_chunks` Dense HNSW + BM25 -> RRF `k=60`) + offline CUDA `Qwen3-Embedding-0.6B` / `BGE-reranker-v2-m3` with `ParentContextService` (`TEXT_PARENT` `source_anchor=None`, `TABLE` `SourceAnchor`). Diagnosed `Sub-1` table scoring failure (`0.218503`, `AMBIGUOUS`) via controlled CUDA BGE A/B experiments and shipped **`representation-v2`** (prepending `' > '.join(section_path)` exclusively to `TABLE` chunks while preserving verbatim `TEXT_CHILD`), lifting `Sub-1` to **`0.959762` (`SUFFICIENT`)** with frozen thresholds (`0.50 / 0.20`) and `< 0.05` across all `5` tested negative controls.
> - **Action — Fenced Redis Caching, Pure ASGI Security & Knowledge Workbench:** Built `SessionQueryCache` (`atlasrag:query:{sid}:{runtime_fp}:{req_hash}`) with `CacheFreshnessBarrier` write fencing (storing strictly local-only, non-degraded responses; auto-blocking on `pipeline_fingerprint` drift until `atlasrag recover` exact-set rebuild & cache eviction). Delivered pure ASGI loopback security (`Host`/`Origin`/`X-AtlasRAG-Client`, `0o600 control.token` isolation), packaged zero-`innerHTML` Web assets inside Python wheel data, incremental `Fetch` SSE streaming, and `AbortController` disconnect settlement.
> - **Result:** Passed live Chromium + `deepseek-flash` + real CUDA validation under amended `local-first-7` scope (Run 3 historical status `PARTIAL_FAILURE`, resolved by `F12-FINAL-02` + `7/7` zero-paid qualification; `RTX 3070` observed post-query VRAM **`4,923 MiB`**, `8/8` settled requests = `2,927` tokens / `$0.001132236`), achieving **`~535x`** (`2,712.66 -> 5.07 ms`) and **`~206x`** (`1,388.81 -> 6.75 ms`) Redis speedups with strict session isolation; Stage 9 real-PDF + `DeepEval 4.2.4` partial panel (`43/100` metric-case evaluation coverage under budget cap) measured **Faithfulness `0.9917` (`20/20`)** and **Answer Relevancy `0.9273` (`20/20`)**; achieved **`36/36` passing GitHub CI/Integration jobs** and **`59/59` Chromium E2E tests** while authoring the external Stage 13 strictly local-knowledge-only MCP technical handover.

### Option B — Compact 4-Bullet Resume Format

1. **Single-Runtime RAG Architecture:** Architected a contract-first Local-First RAG platform (`LangGraph`, `FastAPI`, PG `17.8`, Milvus `v2.6.20`, Redis `8.2.10`) with Linux `FLOCK` single-process ownership, `RuntimeGate` drain leases, and `ResourceGuard` GPU concurrency semaphores (`4,923 MiB` observed post-query VRAM on `RTX 3070 8GB`).
2. **Data-Driven `representation-v2` Table Optimization:** Ran controlled CUDA `BAAI/bge-reranker-v2-m3` A/B ablations (`3` repeats, `0.0` spread) to resolve tested `TABLE` heading loss (`0.218503 -> 0.959762`) without relaxing thresholds (`0.50 / 0.20`) or inflating tested negative controls (`< 0.05`), backed by exact-set index rebuild & cache invalidation.
3. **Fenced Caching & Loopback Browser Security:** Implemented write-fenced Redis session-isolated caching delivering **`~535x` / `~206x`** latency reductions with strict session isolation, pure ASGI `Host`/`Origin`/Bearer security, zero-`innerHTML` DOM Markdown rendering, and server-side disconnect settlement (`59/59` Chromium E2E).
4. **Rigorous Evaluation & Enterprise Handover:** Executed `50`-PDF diagnostic + `DeepEval 4.2.4` partial panel (`43/100` coverage; `Faithfulness 0.9917`, `Answer Relevancy 0.9273`), maintained **`36/36` green CI/Integration jobs**, and produced an external-provider Stage 13 MCP technical handover enforcing zero-trust Domain ACLs and strictly local-knowledge boundaries (`ADR-003`).

## Enterprise MCP Knowledge Service

The stable v1.0.0 Workbench and CLI publish reviewed answers. The [Enterprise MCP extension](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp) publishes structured local evidence through HTTP and is maintained on its own branch.

The HTTP tool `search_domain_docs` derives effective domains, classification ceiling and document ACL principals from verified JWT claims. Both dense and BM25 searches apply the authorized revision filter. PostgreSQL revalidates canonical provenance before expansion and publication. The shared runtime reuses local Qwen3 and BGE under coordinator admission.
