# AtlasRAG — Reproducible Experimental Evidence Summary (Stage 12 Closeout)

This document consolidates the reproducible experimental evidence for **Stage 12 Local-First RAG Web Application Delivery (`WP-B1` / `local-first-7`)** alongside contextual **Stage 9 Benchmark & Partial DeepEval** measurements for repository closeout and WP-C packaging.

---

## 1. Runtime Topology, Hardware, & Pinned Model Identities

- **GPU Host Environment (Observed in Run 3 & Post-Fix Qualification):**
  - GPU: `NVIDIA GeForce RTX 3070 Laptop GPU` (`8,192 MiB` VRAM total)
  - Host RAM: `7,805 MiB` total (`2,048 MiB` swap)
  - Runtime Stack: PostgreSQL + pgvector, Redis, Milvus (`etcd` + `minio`), offline CUDA embedding/reranking (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `local_files_only=True`).
- **Pinned Local Models:**
  - **Embedding Model:** `Qwen/Qwen3-Embedding-0.6B` @ revision `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3` (`1024`-dim, L2 norm `1.0`, `cuda:0`)
  - **Reranker Model:** `BAAI/bge-reranker-v2-m3` @ revision `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e` (`float16`, `max_input_tokens=8192`, `cuda:0`)
- **Pinned Hosted LLM Configuration (`DeepSeek`):**
  - Model: `deepseek-flash` (non-thinking mode, `temperature=0.0`, `response_format={"type": "json_object"}`, `stream=False`)
  - Budgets / Limits: `rewrite_max_tokens=256`, `generation_max_tokens=1024`, `web_evidence_strategy="sanitized-content"` (`summary_provider_disabled=true`).
  - Run 3 Fingerprints:
    - `pipeline_fingerprint`: `895a2da78eec44e314e0e622244c7eb4f97e3b92beae4a10544edb54357f622c`
    - `runtime_fingerprint`: `ffe1cdab9f1cb4f1b18a8e2b93fd15364f92da2906eb59584278da6a40919f80`

---

## 2. Corpus & Chunking Configuration (`OD12-02` & Stage 12 Runtime)

- **Corpus (`OD12-02` Synthetic Fixture Set):** `4` deterministic UTF-8 files (`1,222` bytes total), materialized and verified via SHA-256 and ingested via `atlasrag sync`, reaching `4/4 READY` and `13` canonical chunks under `representation-v2`:

| File (`relative_source_path`) | `SourceType` | Bytes | SHA-256 | Canonical Chunks |
|---|---|---:|---|---:|
| `01_helios_overview.md` | `MD` | `473` | `32a89951e0b6f2df0e1aebd19a344bbb1e3413e909e12876d505b4dc19367717` | `5` |
| `02_helios_cache_policy.md` | `MD` | `249` | `567f7b3adb9ef9192e89f2cdce423b61bb0a84d99bf0bbfff8758818f20bf9ca` | `4` |
| `03_aurora_scheduler_notes.txt` | `TXT` | `305` | `8b8236284fcb5e74d42d63fdbd37b540b7a4525451116abcf5cbe4806b51785c` | `2` |
| `04_borealis_storage.md` | `MD` | `195` | `e5f4cafcb827c45e3032885e92b4cbd4322130c42dc380eef214a80ada294e9d` | `2` |

- **Representation (`representation-v2`):** Contextualizes child retrieval passages with canonical document/section context; preserves `TABLE` slices with `SourceAnchor` metadata (`01_helios_overview.md` `heading="Telemetry & Ports"`) and `TEXT_PARENT` context with `source_anchor=None` per [`ParentContextService`](../../../src/atlasrag/services/local_evidence/parent_context.py).

---

## 3. Live End-to-End Browser Acceptance Metrics (`wpb1-ee7f3c8848cd-63d92b35e08c`)

Executed live on `ee7f3c8848cd3929eb0e5e295c6c7e30949c9fd8` against real CUDA Qwen/BGE, PostgreSQL, Redis, Milvus, headless Chromium UI, SSE streaming, and DeepSeek `deepseek-flash`:

### 3.1 Scenario Outcomes, Latency, & Canonical Citations

| Submission | Session | Cache | SSE Elapsed (ms) | DeepSeek Calls | Reviewed Answer Highlights & Grounded Citations | Outcome |
|---|---|---|---:|---:|---|---|
| `Sub-1` | `A` | `MISS` | `2712.7` | `2` | `9443`, `Sunday 02:00 UTC`; `[L1]` `01_helios_overview.md` (`TABLE`, `heading="Telemetry & Ports"`) | `PASSED` (Live Run 3) |
| `Sub-2` | `A` | `MISS` | `1472.9` | `2` | `9443`, `12 seconds`, `18 seconds`; `[L1]` `03_aurora_scheduler_notes.txt` (`TEXT_PARENT`, `null`), `[L2]` `01_helios_overview.md` (`TEXT_PARENT`, `null`), `[L3]` `01_helios_overview.md` (`TABLE`, `heading="Telemetry & Ports"`) | `PASSED` (Live Run 3) |
| `Sub-3` | `A` | `HIT` | `5.1` | `0` | Same-session Redis Query Cache `HIT`; identical reviewed answer & `[L1]` citation | `PASSED` (Live Run 3) |
| `Sub-4` | `B` | `MISS` | `1388.8` | `2` | Session isolation vs Session A; `9443`, `Sunday 02:00 UTC`; `[L1]` `01_helios_overview.md` (`TABLE`, `heading="Telemetry & Ports"`) | `PASSED` (Live Run 3) |
| `Sub-5` | `B` | `HIT` | `6.7` | `0` | Session B Redis Query Cache `HIT`; new `trace_id`; identical reviewed answer & `[L1]` | `PASSED` (Live Run 3) |
| `Sub-6` | `B` | — | — | `0` | Deferred per amended `local-first-7` profile (`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`); `0` unexpected Web calls across all 7 scenarios | `DEFERRED` |
| `Sub-7` | `B` | `—` | `—` | `0` | `Cancel` clicked during `PreSendCancellationBarrier`; UI state `Cancelled`; `barrier_entered=1`, `barrier_cancelled=1`; `0` DeepSeek HTTP calls; guard unhalted | `PASSED` (Live Run 3) |
| `Sub-8` | `B` | `MISS` | `1489.3` | `2` | `450 seconds`, `256 KiB`, `X-Helios-Bypass: 1`; `[L1]` & `[L2]` `02_helios_cache_policy.md` (`TEXT_PARENT`, `source_anchor=null`); `Dense=0.8689`, `BM25=10.3560`, `RRF=0.0328`, `BGE=0.998726`, `SUFFICIENT -> ANSWER -> SUCCESS` | Historical `FAILED` (`F12-FINAL-02` test assertion); **PASS** under [`WP_B1_AMENDED_ACCEPTANCE_AUDIT.md`](./WP_B1_AMENDED_ACCEPTANCE_AUDIT.md) + post-fix zero-paid qualification |

- **Cache Latency Comparison (`OD12` Local Corpus):**
  - Session A: `Sub-1` `MISS` (`2,712.7 ms`) vs `Sub-3` `HIT` (`5.07 ms`) -> `~535x` speedup.
  - Session B: `Sub-4` `MISS` (`1,388.8 ms`) vs `Sub-5` `HIT` (`6.75 ms`) -> `~206x` speedup.

### 3.2 Token Consumption, Cost Settlement, & Resource Footprint (Live Run 3)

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

## 4. Stage 9 Contextual Experimental Evidence (Preserved Read-Only)

Stage 9 evaluation artifacts remain intact (`12/12` `artifact_integrity.json` SHA-256 & byte-size check verified, `5/5` `atlasrag-stage9-realpilot-*` containers healthy):

- **Retrieval Diagnostic (`DIAGNOSTIC_SUBCORPUS_50_FINAL`, [`results_final_50.json`](../stage-09-diagnostic-50/results_final_50.json) / [`final_scorecard.json`](../stage-09-closeout/final_scorecard.json)):**
  - `50` real PDFs from `vectara/open_ragbench` (rev `63f6b052ff83508b08e242db42263ee708815c26`), `30` queries (`24` TEXT, `6` TEXT_TABLE), Web OFF, caches OFF.
  - Saturated at rank 1 (`Hit@1/5/10 = 1.0`, `Recall@5/10 = 1.0`, `MRR@10 = 1.0`, `nDCG@10 = 1.0`) across `Dense` (`73.79 ms` mean), `BM25` (`18.27 ms` mean), `Fusion` (`12.25 ms` mean), and `Reranker` (`349.72 ms` mean).
- **Generation Quality (`DEEPEVAL_PANEL_20_PARTIAL`, [`consolidated_results.json`](../stage-09-deepeval-run/consolidated_results.json), DeepEval `4.2.4` + `deepseek-flash`):**
  - `20`-query panel (`16` TEXT, `4` TEXT_TABLE); `citation_validation="MARKER_ONLY"` in Stage 9 captures (`20/20` completed, `0` technical failures).
  - **Faithfulness (`20/20`, `COMPLETE`):** mean `0.9917` (TEXT `0.9896`, TEXT_TABLE `1.0000`).
  - **Answer Relevancy (`20/20`, `COMPLETE`):** mean `0.9273` (TEXT `0.9180`, TEXT_TABLE `0.9643`).
  - **Contextual Relevancy (`3/20`, `PARTIAL`):** mean `0.2587` (`0.0822`, `0.2414`, `0.4524` across `3` TEXT queries; remaining `17` stopped at conservative ledger reserve cap).
  - **Contextual Precision / Recall (`0/20`, `NOT_EXECUTED`):** `BUDGET_BLOCKED` at cap; not fabricated or reported as zero.

---

## 5. Screenshot Provenance Inventory

- **Live Run 3 Canonical Chromium Screenshots (`/home/melon/.local/state/atlasrag/stage12_wpb1/live_runs/wpb1-ee7f3c8848cd-63d92b35e08c/screenshots/`):**
  - `01_sub1_filtered_local_miss.png` (`218,058` B, SHA-256 `5a9fb27e859dd462e96743d767977a17c767b2e1b2492e68caee4525e9dae77b`)
  - `02_sub2_cross_doc_miss.png` (`257,641` B, SHA-256 `2135fe816487528f9cb811643c5819b1c6354eb6c8d279e485e429c2ef87cbf2`)
  - `03_sub3_same_session_hit.png` (`215,664` B, SHA-256 `6b1034ef0807417a3d7e744a42a4556962a71c189e09538117e151b6275b0db9`)
  - `04_sub4_session_b_miss.png` (`217,844` B, SHA-256 `82585a478a7751552c44fc691acb190d6af4e5819e940f64d93d897484da171b`)
  - `05_sub5_session_b_hit.png` (`201,570` B, SHA-256 `0052202fd2349d3224bf8f30ed9d6066d929f7da1f5f007b6d58adf9b2b89b8e`)
  - `07_sub7_browser_cancelled.png` (`202,089` B, SHA-256 `70d4eba97a8d90911fccacd56bc3e10bd4d4eb1ac2d85288eb52e2777927f856`)
  - `08_sub8_post_cancel_recovery.png` (`267,340` B, SHA-256 `68dd501f10473b32cbf83cd3e2f5a9eeeb57f6dcfcc142617d8887c9f366e6be`)
- **Zero-Paid Post-Fix Qualification Screenshots (Ephemeral Scratch Directory):**
  - `Sub-1.png` .. `Sub-5.png`, `Sub-7.png`, `Sub-8.png` captured during `test_s12_wpb1_zero_paid_production_chromium_qualification` under `scratch/zero_paid_shots/` (excluded from Git per `AGENTS.md`).

---

## 6. Methodological Limitations & Scope Boundaries

1. **Corpus Scale:** Stage 12 WP-B1 uses a deterministic `4`-file, `13`-chunk synthetic corpus (`1,222` bytes) designed for end-to-end feature/citation/cache/cancel/budget verification rather than large-corpus ranking differentiation.
2. **External Web Retrieval (`Sub-6`):** Live SearXNG external web search/fetch remains `DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION` under `local-first-7` due to external host/proxy DNS constraints; existing Web fallback interfaces (`SearxngSearchProvider`, `SafeHttpFetcher`, `WebPreparationService`, `WebEvidenceRunner`, `DirectWebEvidenceStrategy`) remain intact and unit-tested.
3. **Sample Size & Single Live `local-first-7` Execution:** Live DeepSeek acceptance metrics represent `N=1` live local-first execution (`8` settled requests, `2,927` tokens) supplemented by zero-paid CUDA + PostgreSQL/Redis/Milvus + Chromium verification (`tests/stage12` + `test_stage12_wpb1_diagnostics.py`).
4. **Stage 9 Partial Evaluation Limits:** Stage 9 retrieval metrics are saturated (`1.0`) on the `50`-PDF subset after replacing `5` parser-failing PDFs; DeepEval scores are LLM-judged (`deepseek-flash`), with Contextual Relevancy at `3/20` and Contextual Precision/Recall at `0/20` due to hard budget caps.
5. **Deferred Stages:** Stage 13 (MCP integration) and Stage 14 are excluded from Stage 12 delivery.
