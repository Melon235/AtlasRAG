# AtlasRAG — Reproducible Experimental Evidence Summary (Stage 12 Closeout)

This document consolidates the reproducible experimental evidence for **Stage 12 Local-First RAG Web Application Delivery (`WP-B1` / `local-first-7`)** alongside the controlled CUDA BGE A/B representation experiment, `representation-v1` -> `representation-v2` revision rebuild verification, and preserved **Stage 9 Benchmark & Partial DeepEval** measurements.

---

## 1. Verified Runtime Topology, Hardware, & Pinned Model Identities

- **GPU Host Environment (Observed in Run 3, BGE A/B Experiment, & Zero-Paid Qualification):**
  - GPU: `NVIDIA GeForce RTX 3070 Laptop GPU` (`8,192 MiB` VRAM total)
  - Host RAM: `7,805 MiB` total (`2,048 MiB` swap)
- **Verified Production Infrastructure & Stack (Verified Against `pyproject.toml` and `deploy/local/compose.yaml`):**
  - **Relational & Canonical Store:** PostgreSQL `17.8` (`postgres:17.8-alpine` via `psycopg`, Alembic migrations) storing document/revision metadata, canonical elements/chunks, and runtime state (**`pgvector` is not used**).
  - **Vector & Sparse Index:** Milvus `v2.6.20` (`milvusdb/milvus:v2.6.20` via `pymilvus`, backed by `etcd:v3.5.25` and `minio:RELEASE.2024-12-18T13-15-44Z`) storing dense embeddings and BM25 sparse indexes in collection `atlas_chunks`.
  - **Cache:** Redis `8.2.10` (`redis:8.2.10-alpine` via `redis.asyncio`) for session-scoped Query Cache and `TEXT_PARENT` Parent Context Cache.
  - **Web Search (Retained, Live Acceptance Deferred):** SearXNG (`docker.io/searxng/searxng:2026.9.25-12f8b6515`) retained in codebase (`SearxngSearchProvider`, `SafeHttpFetcher`, `WebPreparationService`, `WebEvidenceRunner`, `DirectWebEvidenceStrategy`); live external search (`Sub-6` / `S12-11`) deferred under `local-first-7`.
  - **Application & Orchestration:** Python `3.11`, LangGraph `1.2.15`, FastAPI + Uvicorn (single-process `atlasrag serve`, same-origin static HTML/CSS/JS UI), `httpx` `0.28.1`.
  - **Offline CUDA Embedding & Reranking (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `local_files_only=True`):**
    - **Embedding Model:** `Qwen/Qwen3-Embedding-0.6B` @ revision `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3` (`1024`-dim, L2 norm `1.0`, `cuda:0`)
    - **Reranker Model:** `BAAI/bge-reranker-v2-m3` @ revision `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e` (`float16`, `max_input_tokens=8192`, `cuda:0`)
- **Pinned Hosted LLM Configuration (`DeepSeek`):**
  - Model: `deepseek-flash` (non-thinking mode, `temperature=0.0`, `response_format={"type": "json_object"}`, `stream=False`)
  - Budgets / Limits: `rewrite_max_tokens=256`, `generation_max_tokens=1024`, `web_evidence_strategy="sanitized-content"` (`summary_provider_disabled=true`).
  - Run 3 Fingerprints:
    - `pipeline_fingerprint`: `895a2da78eec44e314e0e622244c7eb4f97e3b92beae4a10544edb54357f622c`
    - `runtime_fingerprint`: `ffe1cdab9f1cb4f1b18a8e2b93fd15364f92da2906eb59584278da6a40919f80`

---

## 2. Corpus & Chunking Configuration (`OD12-02` & `representation-v2`)

- **Corpus (`OD12-02` Synthetic Fixture Set):** `4` deterministic UTF-8 files (`1,222` bytes total), materialized and verified via SHA-256 and ingested via `atlasrag sync`, reaching `4/4 READY` and `13` canonical chunks (`3` `TEXT_PARENT`, `9` `TEXT_CHILD`, `1` `TABLE` -> `10` retrievable Milvus chunks) under `representation-v2`:

| File (`relative_source_path`) | `SourceType` | Bytes | SHA-256 | Canonical Chunks |
|---|---|---:|---|---:|
| `01_helios_overview.md` | `MD` | `473` | `32a89951e0b6f2df0e1aebd19a344bbb1e3413e909e12876d505b4dc19367717` | `5` |
| `02_helios_cache_policy.md` | `MD` | `249` | `567f7b3adb9ef9192e89f2cdce423b61bb0a84d99bf0bbfff8758818f20bf9ca` | `4` |
| `03_aurora_scheduler_notes.txt` | `TXT` | `305` | `8b8236284fcb5e74d42d63fdbd37b540b7a4525451116abcf5cbe4806b51785c` | `2` |
| `04_borealis_storage.md` | `MD` | `195` | `e5f4cafcb827c45e3032885e92b4cbd4322130c42dc380eef214a80ada294e9d` | `2` |

- **Representation (`representation-v2`, Verified Against [`representation.py`](../../../src/atlasrag/services/indexing/representation.py)):**
  - `representation-v2` contextualizes **`TABLE`** retrieval representations with canonical `section_path` breadcrumb metadata (`contextualize_table_text(render_table_slice(table_slice), section_path)`, i.e., `"{' > '.join(section_path)}\n{table_text}"`).
  - It **does not** globally contextualize `TEXT_CHILD` passages: `TEXT_CHILD` retrieval representations remain verbatim `validated.raw_content`.
  - [`ParentContextService`](../../../src/atlasrag/services/local_evidence/parent_context.py) preserves `SourceAnchor` metadata on `EvidenceType.TABLE` (`01_helios_overview.md` `heading="Telemetry & Ports"`) and intentionally emits `source_anchor=None` on `EvidenceType.TEXT_PARENT` while retaining `section_path` on `LocalProvenance`.

---

## 3. Controlled CUDA BGE A/B Experiment & `v1 -> v2` Rebuild Verification

### 3.1 Controlled CUDA BGE Reranker A/B Experiment (`bge_ab_results.json`)

Executed against real `BAAI/bge-reranker-v2-m3` (`953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`, `cuda:0`, `float16`, `max_input_tokens=8192`, `3` repeats per query, observed `max_repeat_spread=0.0` across all variants and queries) with **original sufficiency thresholds unchanged** (`sufficient_rerank_score=0.5`, `ambiguous_rerank_score=0.2`, `minimum_rrf_score=0.03` in [`profile.py`](../../../src/atlasrag/services/local_evidence/profile.py)):

- **Variants Tested:**
  - `A_raw` (`representation-v1` raw Markdown table without section context)
  - `B1_breadcrumb_newline` (`representation-v2` adopted design: `' > '.join(section_path) + "\n" + table_text`)
  - `B2_headings_double_newline` (`'\n'.join(section_path) + "\n\n" + table_text`)
  - `B3_leaf_heading` (`section_path[-1] + "\n\n" + table_text`)

#### Primary `Sub-1` Table Contextualization Comparison (`helios_table`)

| Query ID & Scope | `A_raw` (`representation-v1`) | `B1_breadcrumb_newline` (`representation-v2`) | `B2_headings_double_newline` | `B3_leaf_heading` |
|---|---|---|---|---|
| `sub1_registered` (`01_helios_overview.md`) | `0.218503` (`AMBIGUOUS`) | **`0.959762` (`SUFFICIENT`)** | `0.951323` (`SUFFICIENT`) | `0.416381` (`AMBIGUOUS`) |
| `sub1_md_scope` (`MD` docs) | `0.218503` (`AMBIGUOUS`) | `0.959611` (`SUFFICIENT`) | `0.951414` (`SUFFICIENT`) | `0.416737` (`AMBIGUOUS`) |
| `sub1_unfiltered` (all 4 docs) | `0.579638` (`aurora` false rank-1; `helios_table` `0.218669` rank-2) | `0.959611` (`helios_table` rank-1, `SUFFICIENT`) | `0.951323` (`helios_table` rank-1, `SUFFICIENT`) | `0.580174` (`aurora` rank-1) |
| `diag_port_only` (`01_helios_overview.md`) | `0.427038` (`helios_arch`, `AMBIGUOUS`) | `0.952131` (`helios_table`, `SUFFICIENT`) | `0.936518` (`helios_table`, `SUFFICIENT`) | `0.427038` (`helios_arch`, `AMBIGUOUS`) |
| `diag_maint_only` (`01_helios_overview.md`) | `0.024657` (`helios_table`, `INSUFFICIENT`) | `0.727975` (`helios_table`, `SUFFICIENT`) | `0.662906` (`helios_table`, `SUFFICIENT`) | `0.016029` (`helios_table`, `INSUFFICIENT`) |

#### Positive & Negative Controls (`A_raw` vs `B1_breadcrumb_newline`, Thresholds Unchanged)

| Control Type & Query ID | Top Label | `A_raw` (`v1`) Score & Status | `B1_breadcrumb_newline` (`v2`) Score & Status | `max_repeat_spread` |
|---|---|---|---|---:|
| **Positive:** `ext_table_positive` (independent external table) | `ext_table` | `0.918040` (`SUFFICIENT`) | `0.995719` (`SUFFICIENT`) | `0.0` |
| **Positive:** `sub2_registered` (cross-doc Aurora + Helios) | `aurora` | `0.996364` (`SUFFICIENT`) | `0.996364` (`SUFFICIENT`) | `0.0` |
| **Positive:** `sub7_registered` (Borealis) | `borealis` | `0.990514` (`SUFFICIENT`) | `0.990514` (`SUFFICIENT`) | `0.0` |
| **Positive:** `sub8_registered` (Helios Edge Cache) | `cache_params` | `0.998726` (`SUFFICIENT`) | `0.998726` (`SUFFICIENT`) | `0.0` |
| **Negative:** `sub6_negative_registered` (`RFC 6585` / Web-only) | `helios_table` | `0.001383` (`INSUFFICIENT`) | `0.000649` (`INSUFFICIENT`) | `0.0` |
| **Negative:** `distractor_same_doc_ipv6` (missing Helios IPv6) | `helios_arch` | `0.027169` (`INSUFFICIENT`) | `0.027169` (`INSUFFICIENT`) | `0.0` |
| **Negative:** `distractor_same_doc_oncall` (missing Helios on-call) | `helios_arch` | `0.043937` (`INSUFFICIENT`) | `0.043937` (`INSUFFICIENT`) | `0.0` |
| **Negative:** `distractor_unrelated_prom` (Prometheus exporter) | `helios_table` | `0.001082` (`INSUFFICIENT`) | `0.000449` (`INSUFFICIENT`) | `0.0` |
| **Negative:** `ext_table_unrelated` (PostgreSQL autovacuum) | `ext_table` | `0.000191` (`INSUFFICIENT`) | `0.000080` (`INSUFFICIENT`) | `0.0` |

### 3.2 Full-Stack Zero-Paid CUDA + PG/Milvus/Redis Diagnostics (`wpb1_diagnostic.json`)

Executed via `tests/integration/test_stage12_wpb1_diagnostics.py::test_s12_wpb1_zero_paid_real_retrieval_and_web_diagnostics` (`paid_deepseek_admissions=0`, `DenyAllDeepSeekTransport`, `NVIDIA GeForce RTX 3070 Laptop GPU`, `13` canonical PG chunks under `representation-v2`):

| Diagnostic Case | Top File & Chunk Type | Dense | BM25 | RRF | BGE Rerank | Sufficiency & Routing |
|---|---|---:|---:|---:|---:|---|
| `sub1_attempt1_original` | `01_helios_overview.md` (`TABLE`) | `0.7789` | `6.4173` | `0.0328` | `0.959762` | `SUFFICIENT -> ANSWER` |
| `sub1_attempt2_retry_drop_filename` | `01_helios_overview.md` (`TABLE`) | `0.7789` | `6.4173` | `0.0328` | `0.959611` | `SUFFICIENT -> ANSWER` |
| `sub1_diag_variant_keywords` | `01_helios_overview.md` (`TABLE`) | `0.7698` | `6.4173` | `0.0328` | `0.959762` | `SUFFICIENT -> ANSWER` |
| `sub1_diag_variant_unfiltered` | `01_helios_overview.md` (`TABLE`) | `0.7789` | `6.4173` | `0.0328` | `0.959611` | `SUFFICIENT -> ANSWER` |
| `sub1_diag_variant_port_only` | `01_helios_overview.md` (`TABLE`) | `0.7581` | `2.6542` | `0.0328` | `0.952131` | `SUFFICIENT -> ANSWER` |
| `sub1_diag_variant_maint_only` | `01_helios_overview.md` (`TABLE`) | `0.6454` | `4.7595` | `0.0328` | `0.727975` | `SUFFICIENT -> ANSWER` |
| `control_sub2` | `03_aurora_scheduler_notes.txt` (`TEXT_CHILD`) | `0.8095` | `12.3952` | `0.0328` | `0.996364` | `SUFFICIENT -> ANSWER` |
| `control_sub6_negative` | `01_helios_overview.md` (`TABLE`) | `0.2402` | `None` | `0.0156` | `0.000649` | `INSUFFICIENT -> WEB` |
| `control_sub7_local_only` | `04_borealis_storage.md` (`TEXT_CHILD`) | `0.7786` | `10.2995` | `0.0328` | `0.990514` | `SUFFICIENT -> ANSWER` |
| `control_sub8` | `02_helios_cache_policy.md` (`TEXT_CHILD`) | `0.8851` | `10.7517` | `0.0328` | `0.998726` | `SUFFICIENT -> ANSWER` |

### 3.3 `representation-v1` -> `representation-v2` Revision Rebuild, Exact-Set Verification, & Cache Invalidation

Verified via `tests/integration/test_stage12_wpb1_diagnostics.py::test_s12_wpb1_option_b_v1_to_v2_rebuild_and_cache_invalidation` (`0` paid DeepSeek calls):

1. **Phase 1 (`representation-v1`):** Ingested `4/4` `OD12-02` files (`SAFE_TO_SERVE`, `fp_v1`), confirmed `Sub-1` top BGE rerank `< 0.5`, and seeded a fenced stale entry in Redis (`atlasrag:query:*`).
2. **Phase 2 (`representation-v2`):** Restarted with `representation-v2` (`fp_v2 != fp_v1`); `ApplicationComposition.start()` entered `RuntimeMode.BLOCKED`, and `coordinator.recover()` allocated new `current_revision_id` values (`revs_v2 != revs_v1` for all `4` documents), updated `current_pipeline_fingerprint = fp_v2`, and restored `RuntimeMode.SERVING` (`SAFE_TO_SERVE`).
3. **Exact-Set Milvus Verification:** Full `shared_v2.milvus.iter_all_projection()` confirmed `{r.chunk_id} == expected_active_ids` (`10` `v2` retrievable `TEXT_CHILD`/`TABLE` chunks) and `{r.revision_id} == set(revs_v2.values())` with **zero stale `v1` rows**; active unfiltered BM25 search returned only subsets of `expected_active_ids`.
4. **Redis Cache Invalidation:** `CacheFreshnessBarrier.enforce()` returned `CacheFreshnessState.TRUSTED`, evicted stale `atlasrag:query:*` keys (`remaining_keys == []`), cleared `runtime_metadata.query_cache_invalidation_required = False`, and `Sub-1` rerank passed `>= 0.5` (`SUFFICIENT`).

---

## 4. Live End-to-End Browser Acceptance Metrics (`wpb1-ee7f3c8848cd-63d92b35e08c`)

Executed live on `ee7f3c8848cd3929eb0e5e295c6c7e30949c9fd8` against real CUDA Qwen/BGE, PostgreSQL, Redis, Milvus, headless Chromium UI, SSE streaming, and DeepSeek `deepseek-flash`:

### 4.1 Scenario Outcomes, Latency, & Canonical Citations

Exact SSE server-reported durations (`raw_sse_summary.final.elapsed_ms`) from Run 3 `report.json` rounded uniformly to two decimal places:

| Submission | Session | Cache | SSE Elapsed (ms) | DeepSeek Calls | Reviewed Answer Highlights & Grounded Citations | Outcome |
|---|---|---|---:|---:|---|---|
| `Sub-1` | `A` | `MISS` | `2,712.66` | `2` | `9443`, `Sunday 02:00 UTC`; `[L1]` `01_helios_overview.md` (`TABLE`, `heading="Telemetry & Ports"`) | `PASSED` (Live Run 3) |
| `Sub-2` | `A` | `MISS` | `1,472.89` | `2` | `9443`, `12 seconds`, `18 seconds`; `[L1]` `03_aurora_scheduler_notes.txt` (`TEXT_PARENT`, `null`), `[L2]` `01_helios_overview.md` (`TEXT_PARENT`, `null`), `[L3]` `01_helios_overview.md` (`TABLE`, `heading="Telemetry & Ports"`) | `PASSED` (Live Run 3) |
| `Sub-3` | `A` | `HIT` | `5.07` | `0` | Same-session Redis Query Cache `HIT`; identical reviewed answer & `[L1]` citation | `PASSED` (Live Run 3) |
| `Sub-4` | `B` | `MISS` | `1,388.81` | `2` | Session isolation vs Session A; `9443`, `Sunday 02:00 UTC`; `[L1]` `01_helios_overview.md` (`TABLE`, `heading="Telemetry & Ports"`) | `PASSED` (Live Run 3) |
| `Sub-5` | `B` | `HIT` | `6.75` | `0` | Session B Redis Query Cache `HIT`; new `trace_id`; identical reviewed answer & `[L1]` | `PASSED` (Live Run 3) |
| `Sub-6` | `B` | `—` | `—` | `0` | Deferred per amended `local-first-7` profile (`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`); `0` unexpected Web calls across all 7 scenarios | `DEFERRED` |
| `Sub-7` | `B` | `—` | `—` | `0` | `Cancel` clicked during `PreSendCancellationBarrier`; UI state `Cancelled`; `barrier_entered=1`, `barrier_cancelled=1`; `0` DeepSeek HTTP calls; guard unhalted | `PASSED` (Live Run 3) |
| `Sub-8` | `B` | `MISS` | `1,489.32` | `2` | `450 seconds`, `256 KiB`, `X-Helios-Bypass: 1`; `[L1]` & `[L2]` `02_helios_cache_policy.md` (`TEXT_PARENT`, `source_anchor=null`); `Dense=0.8689`, `BM25=10.3560`, `RRF=0.0328`, `BGE=0.998726`, `SUFFICIENT -> ANSWER -> SUCCESS` | Historical `FAILED` (`F12-FINAL-02` test assertion); **PASS** under [`WP_B1_AMENDED_ACCEPTANCE_AUDIT.md`](./WP_B1_AMENDED_ACCEPTANCE_AUDIT.md) + `7/7` zero-paid qualification |

- **Cache Latency Comparison (`OD12` Local Corpus):**
  - Session A: `Sub-1` `MISS` (`2,712.66 ms`) vs `Sub-3` `HIT` (`5.07 ms`) -> `~535x` speedup.
  - Session B: `Sub-4` `MISS` (`1,388.81 ms`) vs `Sub-5` `HIT` (`6.75 ms`) -> `~206x` speedup.
- **Supplemental Zero-Paid Real-CUDA Chromium Qualification (`wpb1_zero_paid_chromium.json`, `0` paid calls):**
  - `7/7` scenarios passed under `test_s12_wpb1_zero_paid_production_chromium_qualification`: `Sub-1` `316.16 ms` (`MISS`), `Sub-2` `188.69 ms` (`MISS`), `Sub-3` `12.41 ms` (`HIT`), `Sub-4` `118.19 ms` (`MISS`), `Sub-5` `6.50 ms` (`HIT`), `Sub-7` `Cancelled` (`barrier_entered=1`, `barrier_cancelled=1`), `Sub-8` `177.49 ms` (`MISS`, `TEXT_PARENT`, `source_anchor=None`), `console_errors=[]`.

### 4.2 Token Consumption, Cost Settlement, & Resource Footprint (Live Run 3)

- **Admission & Settlement Ledger (`8/8` settled, `0` unresolved, `0` blocked, `halted=false`, `usage_unknown=false`):**

| Submission | Purpose | Prompt (Cached / Uncached) | Output | Total | Estimated Cost (USD) |
|---|---|---|---:|---:|---:|
| `Sub-1` | `QUERY_REWRITE` | `139` (`0` / `139`) | `16` | `155` | `$0.000060900` |
| `Sub-1` | `ANSWER_GENERATION` | `427` (`0` / `427`) | `62` | `489` | `$0.000202500` |
| `Sub-2` | `QUERY_REWRITE` | `154` (`0` / `154`) | `28` | `182` | `$0.000079800` |
| `Sub-2` | `ANSWER_GENERATION` | `593` (`0` / `593`) | `84` | `677` | `$0.000278700` |
| `Sub-4` | `QUERY_REWRITE` | `139` (`0` / `139`) | `16` | `155` | `$0.000060900` |
| `Sub-4` | `ANSWER_GENERATION` | `427` (`256` / `171`) | `63` | `490` | `$0.000128436` |
| `Sub-8` | `QUERY_REWRITE` | `144` (`0` / `144`) | `20` | `164` | `$0.000067200` |
| `Sub-8` | `ANSWER_GENERATION` | `538` (`0` / `538`) | `77` | `615` | `$0.000253800` |
| **Total** | **8 Requests** | **`2,561` (`256` / `2,305`)** | **`366`** | **`2,927`** | **`$0.001132236`** |

- **GPU VRAM & Host RAM (Observed in Live Run 3):**
  - Baseline -> Pre-Query (models loaded) -> Post-Query VRAM: `2,120 -> 4,894 -> 4,923 MiB` (`/ 8,192 MiB`); `torch_cuda_allocated_mib=2,219.4`, `torch_cuda_reserved_mib=2,228.0`, `model_init_elapsed_seconds=38.415`.
  - Baseline -> Pre-Query -> Post-Query Host RAM: `2,601 -> 5,157 -> 5,233 MiB` (`/ 7,805 MiB`); swap used `1,303 -> 1,586 -> 1,658 MiB` (`/ 2,048 MiB`).
  - Supplemental post-fix WP-B0 startup (`scripts/stage12_wpb_prepare.sh`, `DenyAllDeepSeekTransport`): baseline VRAM `2,186 MiB` -> post-load `4,609 MiB`, `model_init_elapsed_seconds=9.846`, `paid_admissions=0`, `CLEAN_SHUTDOWN`.

---

## 5. Stage 9 Contextual Experimental Evidence (Preserved Read-Only)

Original Stage 9 scope (`PASS_UNDER_AMENDED_ACCEPTANCE_SCOPE`) and all `12/12` historical raw artifacts in [`artifact_integrity.json`](../stage-09-closeout/artifact_integrity.json) remain untouched and verified (`5/5` `atlasrag-stage9-realpilot-*` containers healthy):

- **Retrieval Diagnostic (`DIAGNOSTIC_SUBCORPUS_50_FINAL`, [`results_final_50.json`](../stage-09-diagnostic-50/results_final_50.json) / [`final_scorecard.json`](../stage-09-closeout/final_scorecard.json)):**
  - `50` real PDFs from `vectara/open_ragbench` (rev `63f6b052ff83508b08e242db42263ee708815c26`), `30` queries (`24` TEXT, `6` TEXT_TABLE), Web OFF, caches OFF.
  - Saturated at document rank 1 (`Hit@1/5/10 = 1.0`, `Recall@5/10 = 1.0`, `MRR@10 = 1.0`, `nDCG@10 = 1.0`) across `Dense` (`73.79 ms` mean), `BM25` (`18.27 ms` mean), `Fusion` (`12.25 ms` mean), and `Reranker` (`349.72 ms` mean).
- **Generation Quality (`DEEPEVAL_PANEL_20_PARTIAL`, [`consolidated_results.json`](../stage-09-deepeval-run/consolidated_results.json), DeepEval `4.2.4` + `deepseek-flash`, `43/100` total evaluations):**
  - `20`-query panel (`16` TEXT, `4` TEXT_TABLE); `citation_validation="MARKER_ONLY"` in Stage 9 captures (`20/20` completed, `0` technical failures).
  - **Completed Metrics:**
    - `Faithfulness` (`20/20`, `COMPLETE`): mean `0.9917` (TEXT `0.9896`, TEXT_TABLE `1.0000`).
    - `Answer Relevancy` (`20/20`, `COMPLETE`): mean `0.9273` (TEXT `0.9180`, TEXT_TABLE `0.9643`).
  - **Partial Metric:**
    - `Contextual Relevancy` (`3/20`, `PARTIAL`): mean `0.2587` (`0.0822`, `0.2414`, `0.4524` across `3` TEXT queries; remaining `17` stopped at conservative ledger reserve cap `$0.787038 / $0.80` -> `APPROVED_DEFERRED`).
  - **Unexecuted Metrics (Never Reported as Zero):**
    - `Contextual Precision` (`0/20`, `NOT_EXECUTED` / `mean=null`): `BUDGET_BLOCKED` / `APPROVED_DEFERRED`.
    - `Contextual Recall` (`0/20`, `NOT_EXECUTED` / `mean=null`): `BUDGET_BLOCKED` / `APPROVED_DEFERRED`.

---

## 6. Artifact Locations, Integrity Hashes, & Test Count Precision

- **Preserved Historical WP-B1 Evidence (Bit-for-Bit Unmodified under `/home/melon/.local/state/atlasrag/stage12_wpb1/`):**
  - `live_claims/`: `13` immutable claim files covering Runs 1–3 (`27` total historical files verified against [`WP_B1_AMENDED_ACCEPTANCE_AUDIT.md`](./WP_B1_AMENDED_ACCEPTANCE_AUDIT.md) and [`evidence_integrity.json`](./evidence_integrity.json)).
  - **Run 3 Canonical Chromium Screenshots (`wpb1-ee7f3c8848cd-63d92b35e08c/screenshots/`):**
    - `01_sub1_filtered_local_miss.png` (`218,058` B, SHA-256 `5a9fb27e859dd462e96743d767977a17c767b2e1b2492e68caee4525e9dae77b`)
    - `02_sub2_cross_doc_miss.png` (`257,641` B, SHA-256 `2135fe816487528f9cb811643c5819b1c6354eb6c8d279e485e429c2ef87cbf2`)
    - `03_sub3_same_session_hit.png` (`215,664` B, SHA-256 `6b1034ef0807417a3d7e744a42a4556962a71c189e09538117e151b6275b0db9`)
    - `04_sub4_session_b_miss.png` (`217,844` B, SHA-256 `82585a478a7751552c44fc691acb190d6af4e5819e940f64d93d897484da171b`)
    - `05_sub5_session_b_hit.png` (`201,570` B, SHA-256 `0052202fd2349d3224bf8f30ed9d6066d929f7da1f5f007b6d58adf9b2b89b8e`)
    - `07_sub7_browser_cancelled.png` (`202,089` B, SHA-256 `70d4eba97a8d90911fccacd56bc3e10bd4d4eb1ac2d85288eb52e2777927f856`)
    - `08_sub8_post_cancel_recovery.png` (`267,340` B, SHA-256 `68dd501f10473b32cbf83cd3e2f5a9eeeb57f6dcfcc142617d8887c9f366e6be`)
- **Durable Supplemental Zero-Paid & BGE A/B Evidence (`/home/melon/.local/state/atlasrag/stage12_wpb1/supplemental_zero_paid/`, recorded in [`evidence_integrity.json`](./evidence_integrity.json)):**
  - `bge_ab_experiment.py` (`8,112` B, SHA-256 `98e11482ff8cd45f29d3a39e94938ac5678dadd76cc1663ced81b02a08e28372`)
  - `bge_ab_results.json` (`87,134` B, SHA-256 `3ed9ec533bc4786842179600827380170fcc67d3b657781ae3e92cac9051c40f`)
  - `wpb0_prep_evidence.json` (`2,703` B, SHA-256 `926c9aa1332abd5da0f228945e0dcc8c0ae84e1e7c3bc8f1c9fa0a136a2b34a7`)
  - `wpb1_diagnostic.json` (`363,509` B, SHA-256 `4643451ccd85e4bdd248997e0b56e9acf7ab949078080085ce7ed64d9c086a17`)
  - `wpb1_zero_paid_chromium.json` (`24,435` B, SHA-256 `8760f04950e33b15f2180e877a4b071341c856d9ad4abab0e4c73a34dc548051`)
  - `zero_paid_shots/Sub-1.png` .. `Sub-5.png`, `Sub-7.png`, `Sub-8.png` (`7` screenshots, hashes in [`evidence_integrity.json`](./evidence_integrity.json), excluded from Git per `AGENTS.md`).
- **Test Count Precision Note:**
  - `tests/stage12` runs `56 passed, 3 skipped` when `playwright` is absent from the default locked `.venv`, and **`59 passed`** (`0` skipped) when `ATLASRAG_REQUIRE_BROWSER_E2E=1` is executed with isolated `playwright==1.60.0`.
  - Combined `tests/stage4 tests/stage5 tests/stage6 tests/stage7 tests/stage12` runs **`865 passed, 3 skipped`** without Playwright (`868` total items including the `3` Chromium E2E tests).

---

## 7. Methodological Limitations & Scope Boundaries

1. **Corpus Scale:** Stage 12 WP-B1 uses a deterministic `4`-file, `13`-chunk synthetic corpus (`1,222` bytes) designed for end-to-end feature/citation/cache/cancel/budget verification rather than large-corpus ranking differentiation.
2. **External Web Retrieval (`Sub-6` / `S12-11`):** Live SearXNG external web search/fetch remains `DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION` under `local-first-7` due to external host/proxy constraints; existing Web fallback interfaces (`SearxngSearchProvider`, `SafeHttpFetcher`, `WebPreparationService`, `WebEvidenceRunner`, `DirectWebEvidenceStrategy`) remain intact and unit-tested.
3. **Sample Size & Single Live `local-first-7` Execution:** Live DeepSeek acceptance metrics represent `N=1` live local-first execution (`8` settled requests, `2,927` tokens) supplemented by zero-paid CUDA + PostgreSQL/Redis/Milvus + Chromium verification (`tests/stage12` + `test_stage12_wpb1_diagnostics.py`).
4. **Stage 9 Partial Evaluation Limits:** Stage 9 retrieval metrics are saturated (`1.0`) on the `50`-PDF subset after replacing `5` parser-failing PDFs; DeepEval scores are LLM-judged (`deepseek-flash`), with Contextual Relevancy at `3/20` and Contextual Precision/Recall at `0/20` (`NOT_EXECUTED`) due to hard budget caps.
5. **Deferred Stages & External MCP Handover:** Stage 13 (MCP integration, delegated to an external service provider and constrained to strictly local-knowledge-only per [`ADR-003`](../../architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)) and Stage 14 (backup/restore, RTX 3070 OOM stress, MinerU cancellation settlement, `S9-17`/`S9-21`) are excluded from Stage 12 delivery.
