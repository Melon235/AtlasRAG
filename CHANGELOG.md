# Changelog

All notable milestones of **AtlasRAG** are documented in this file following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

---

## [1.0.0] - 2026-12-03

**Release Milestone:** First stable local-first distribution release of **AtlasRAG (`v1.0.0 — Local-First RAG`)**, concluding Stage 0 through Stage 12 under the Owner-approved amended delivery scope ([`ADR-003`](docs/architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)), with `pyproject.toml` and `uv.lock` distribution metadata updated to `1.0.0`.

### Added & Delivered
- **Architecture-Governed Core Pipeline (Stages 0–8):**
  - Frozen immutable Pydantic v2 domain contracts (`src/atlasrag/domain/`) and static import guards separating orchestration graphs/nodes from SQL, Redis, and HTTP plumbing.
  - Multi-format parsing (`.md`/`.txt` native, `.docx`/`.xlsx` via Docling, `.pdf` via MinerU with Docling fallback), `chunker-v7` structural chunking (`TEXT_PARENT`, `TEXT_CHILD`, `TABLE`), and `representation-v2` table contextualization (`' > '.join(section_path)` breadcrumb prefix).
  - Canonical PostgreSQL `17.8` storage (no `pgvector`) paired with Milvus `v2.6.20` (`atlas_chunks` Dense HNSW + BM25 sparse index), startup reconciliation, and `pipeline_fingerprint`-driven recovery (`SAFE_TO_SERVE`).
  - Dual-path local hybrid retrieval (`Dense Top-20 + BM25 Top-20` -> RRF `rrf_k=60`) with offline CUDA `Qwen/Qwen3-Embedding-0.6B` (`97b0c614...`, `1024`-dim) and `BAAI/bge-reranker-v2-m3` (`953dc6f6...`, FP16), deterministic routing (`>=0.50` `SUFFICIENT`, `0.20 < score < 0.50` `AMBIGUOUS`, `<=0.20` `INSUFFICIENT`, RRF fallback `>=0.03`), single bounded corrective local retry (`prepare_retry`), retained Web fallback branch (`SearXNG` + `SafeHttpFetcher`), `DeepSeek` generation, and verified `[L*]`/`[W*]` citation resolution.
- **Part III Evaluation & Experimental Evidence (Stage 9 & Stage 12):**
  - Stage 9 saturated `DIAGNOSTIC_SUBCORPUS_50_FINAL` (`50` real PDFs, `30` queries, `Hit@1=1.0`, latencies: Dense `73.79 ms`, BM25 `18.27 ms`, Fusion `12.25 ms`, Reranker `349.72 ms`) and `DEEPEVAL_PANEL_20_PARTIAL` (`43/100` metric-case evaluation coverage: Faithfulness `0.9917` [`20/20`], Answer Relevancy `0.9273` [`20/20`], Contextual Relevancy `0.2587` [`3/20` PARTIAL]).
  - Controlled CUDA BGE A/B ablation demonstrating resolution of the tested `TABLE` context-loss failure (`Sub-1`: `0.218503 -> 0.959762`) while keeping negative controls below `0.05` and routing thresholds untouched.
  - Live Run 3 (`2,927` tokens, `$0.001132236`, post-query `RTX 3070 8GB` VRAM `4,923 MiB`, Redis session speedups `~535x` Session A / `~206x` Session B) reconciled via `F12-FINAL-02` and `7/7` zero-paid real-CUDA Chromium qualification.
- **Single-Process Application Runtime, Server, CLI & Web Demo (Stages 10–12):**
  - `One RAG Engine, One Runtime Owner` (`RuntimeOwnershipLock`, `ApplicationComposition`, `ApplicationCoordinator`, `RuntimeGate`, `CacheFreshnessBarrier`, `ResourceGuard`) reducing GPU resource competition across serving and maintenance.
  - Loopback FastAPI pure ASGI security server (`Host`, `Origin`/`Referer`, `X-AtlasRAG-Client`, CLI-only `0o600 control.token`), operational CLI (`atlasrag serve|ask|health|status|sync|recover|stop`), incremental SSE streaming, tested zero-`innerHTML` Web UI, and browser `AbortController` disconnect settlement.
- **Release Packaging, Bilingual Portfolio Showcase & External MCP Technical Handover:**
  - Bilingual `README.md` / `README.en.md`, `docs/README.md`, 5 corrected architecture diagrams + generator (`docs/assets/architecture/`), verified Chromium screenshots (`docs/assets/screenshots/`), reproducible experiment reports and charts (`docs/experiments/`), demo scripts (`docs/demo/`), portfolio/interview materials (`docs/portfolio/`), full-40-hex branch archive inventory (`docs/archive/DEVELOPMENT_HISTORY.md`), release notes (`docs/releases/v1.0.0.{zh-CN,en}.md`), and external Stage 13 MCP Technical Handover (`docs/handover/AtlasRAG_MCP开发技术交接文档.{md,docx}`).

### Explicitly Deferred & Delegated Boundaries (Transparent Scope)
- **Live External Web Search (`S12-11` / `Sub-6`):** Production SearXNG/Web fallback code remains active and intact in `src/atlasrag/`, while live external search acceptance is explicitly deferred (`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`, `ADR-003`). Original 8-scenario WP-B1 is explicitly `NOT PASSED`; amended `local-first-7` delivery is `ACCEPTED`.
- **Stage 13 Enterprise MCP Server:** Delegated to an external service provider per `ADR-003` with a mandatory **strictly local-knowledge-only** security boundary (no `search_external_evidence`, no implicit Web fallback, zero external DeepSeek rewrite on retrieval, zero-trust Domain ACLs with canonical PG revalidation, and permission-aware Evidence Cache).
- **Stage 14 & Stage 9 Deferred Items:** Coordinated backup/restore (`§90–91`), RTX 3070 8GB OOM stress tests, MinerU subprocess cancellation settlement, dual Web+MCP concurrency validation, transferred Stage 9 obligations (`S9-17`, `S9-21`), and Stage 9 `S9-08`/`S9-19`/`S9-20`/`S9-22` remain deferred.
