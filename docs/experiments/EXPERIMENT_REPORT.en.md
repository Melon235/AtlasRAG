# AtlasRAG Experimental Evaluation & Reproducibility Report (`EXPERIMENT_REPORT`)

> **Language:** [简体中文](EXPERIMENT_REPORT.zh-CN.md) | **English**
> **Primary Evidence Records:** [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](../stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md) · [`evidence_integrity.json`](../stages/stage-12-closeout/evidence_integrity.json) · [`Stage 9 Final Scorecard`](../stages/stage-09-closeout/FINAL_SCORECARD.md)
> **Reproducible Chart Script:** [`docs/assets/experiments/generate_charts.py`](../assets/experiments/generate_charts.py)

---

## Executive Summary

This report consolidates and reconciles all verified experimental evidence collected across **Stage 9** (real-PDF diagnostic retrieval and partial `DeepEval 4.2.4` evaluation) and **Stage 12** (controlled CUDA `BGE` `representation-v1` vs `representation-v2` A/B ablation, Redis session cache isolation, Live Chromium/DeepSeek Run 3 acceptance, `F12-FINAL-02` adjudication, and `7/7` zero-paid real-CUDA qualification).

Every reported number matches the preserved immutable JSON ledgers and integrity manifests verbatim, with full disclosure of corpus sizes, `N=1` live run boundaries, budget-capped `NOT_EXECUTED` metrics, and approved deferrals.

---

## Experiment Matrix

| ID | Study | Dataset & Stack | Key Verified Outcome |
|---|---|---|---|
| **E1** | Stage 9 Real-PDF Retrieval Diagnostic (`DIAGNOSTIC_SUBCORPUS_50_FINAL`) | `50` real ArXiv PDFs (`open_ragbench`) · `30` queries (`24 TEXT / 6 TEXT_TABLE`) · Web OFF · Caches OFF | All `30/30` queries hit Rank-1 (**`Hit@1/MRR/nDCG@10 = 1.0`**); exposes subset saturation while measuring Dense `73.79ms`, BM25 `18.27ms`, Fusion `12.25ms`, Rerank `349.72ms`. |
| **E2** | Stage 9 `DeepEval 4.2.4` Partial Generation Panel (`DEEPEVAL_PANEL_20_PARTIAL`) | `20` queries (`16 TEXT / 4 TEXT_TABLE`) · `deepseek-flash` Judge | **`43/100`** metric-case evaluation coverage (not a quality percentage): **Faithfulness `0.9917` (`20/20`)**, **Answer Relevancy `0.9273` (`20/20`)**, Contextual Relevancy `0.2587` (`3/20`); Precision/Recall **`0/20 NOT_EXECUTED`** (never zero). |
| **E3** | Controlled CUDA BGE `representation-v2` A/B & `v1 -> v2` Rebuild | `OD12-02` (`4` files / `13` canonical chunks) + external controls · `BAAI/bge-reranker-v2-m3` FP16 (`cuda:0`) · `3` repeats | Prefixing `TABLE` only with `' > '.join(section_path)` lifts `Sub-1` from **`0.218503` to `0.959762`** (`+0.741259`); all `5` negative controls `< 0.05`, thresholds `0.50 / 0.20` untouched. |
| **E4** | Redis Query Cache & Session A/B Isolation | `OD12-02` · Session A vs Session B · Real `deepseek-flash` + Redis `8.2.10` | Session A: **`2,712.66 -> 5.07 ms` (`~535x`)**; Session B: **`1,388.81 -> 6.75 ms` (`~206x`)**; cross-session `MISS` strictly enforced; `0` LLM calls on `HIT`. |
| **E5** | Stage 12 Live Run 3 + `F12-FINAL-02` + `7/7` Zero-Paid Qualification | Headless Chromium + CUDA Qwen3/BGE + PG/Milvus/Redis + `deepseek-flash` | Run 3 recorded **`PARTIAL_FAILURE`** (unfixed `Sub-8` test assertion); `F12-FINAL-02` retrospective PASS + **`7/7` zero-paid PASS**; **`local-first-7` `ACCEPTED`** (original 8-scenario **NOT PASSED**). |
| **E6** | Token Cost Accounting & RTX 3070 8GB Hardware Footprint | `RTX 3070 Laptop GPU (8,192 MiB)` · `7,805 MiB` WSL2 Host RAM | `8/8` settled DeepSeek requests (**`2,927` tokens / `$0.001132236`**); observed post-query VRAM **`4,923 MiB`**, post-query Host RAM **`5,233 MiB`**. |

---

## E1 — Stage 9 Real-PDF Retrieval Diagnostic (`DIAGNOSTIC_SUBCORPUS_50_FINAL`)

- **Corpus & Replacement Disclosure:** Selected from `vectara/open_ragbench` (rev `63f6b052ff83508b08e242db42263ee708815c26`). Five initial PDFs (`2408.07372v2`, `2410.08287v3`, `2412.03848v3`, `2412.05495v6`, `2408.14507v2`) failed real MinerU layout normalization and Docling fallback (`ProviderResponseError`). Five replacement TEXT queries and distractors were deterministically drawn from a pre-frozen reserve pool (`replacement_seed=20261124`) before any retrieval ran, producing `DIAGNOSTIC_SUBCORPUS_50_FINAL` (`30` target PDFs + `20` qrel distractors = `50/50 READY`, `SAFE_TO_SERVE`). Selection bias from replacing parser-failing PDFs is explicitly disclosed.
- **Stage Latency & Ranking Measurements (`30` Queries: `24 TEXT`, `6 TEXT_TABLE`, Web OFF, Caches OFF):**

| Pipeline Stage | Hit@1 / Hit@5 / Hit@10 | Recall@5 / Recall@10 | MRR@10 | nDCG@10 | Mean Latency (ms) |
|---|---:|---:|---:|---:|---:|
| **Dense (`Qwen3-Embedding-0.6B` + Milvus HNSW)** | `1.0 / 1.0 / 1.0` | `1.0 / 1.0` | `1.0` | `1.0` | `73.79` |
| **BM25 (`Milvus` Sparse)** | `1.0 / 1.0 / 1.0` | `1.0 / 1.0` | `1.0` | `1.0` | `18.27` |
| **Hybrid Fusion (`RRF k=60`)** | `1.0 / 1.0 / 1.0` | `1.0 / 1.0` | `1.0` | `1.0` | `12.25` |
| **Cross-Encoder Reranker (`BGE-v2-m3` CUDA)** | `1.0 / 1.0 / 1.0` | `1.0 / 1.0` | `1.0` | `1.0` | `349.72` |

- **Interpretation:** Reranking yielded `0 helpful / 0 hurt / 30 unchanged` rank deltas at document level. The `50`-PDF subset is saturated and therefore cannot differentiate retrieval architectures by accuracy alone.

---

## E2 — Stage 9 Partial `DeepEval 4.2.4` Evaluation (`DEEPEVAL_PANEL_20_PARTIAL`)

Evaluated across `20` frozen queries (`16 TEXT`, `4 TEXT_TABLE`) captured cleanly (`20/20`, `0` technical errors) using `deepeval==4.2.4` and `deepseek-flash` (non-thinking). Under the conservative ledger budget ceiling (`$0.787038 / $0.80`, triggering `APPROVED_DEFERRED`), **`43/100`** metric-case evaluations completed (evaluation coverage across 5 metrics × 20 queries, not a quality percentage) ([`FINAL_SCORECARD.md`](../stages/stage-09-closeout/FINAL_SCORECARD.md)):

| DeepEval Metric | Coverage | Status | Overall Mean | `TEXT` Slice | `TEXT_TABLE` Slice | Boundary Notes |
|---|---:|---|---:|---:|---:|---|
| **Faithfulness** | **`20/20`** | `COMPLETE` | **`0.9917`** | `0.9896` | `1.0000` | Near-uniform grounding against `GenerationInput.local_knowledge` |
| **Answer Relevancy** | **`20/20`** | `COMPLETE` | **`0.9273`** | `0.9180` | `0.9643` | Strong alignment despite partial context verbosity |
| **Contextual Relevancy** | `3/20` | `PARTIAL` | `0.2587` | — | — | Only 3 TEXT samples (`0.0822`, `0.2414`, `0.4524`) before budget stop |
| **Contextual Precision** | `0/20` | `NOT_EXECUTED` | `null` | `null` | `null` | Halted by `BudgetExceededError`; **never reported as `0.0`** |
| **Contextual Recall** | `0/20` | `NOT_EXECUTED` | `null` | `null` | `null` | Halted by `BudgetExceededError`; **never reported as `0.0`** |

- Citation validation in Stage 9 captures is strictly `MARKER_ONLY` (`20/20` answers contain matching non-empty citation markers), not formal NLI claim entailment.

---

## E3 — Controlled CUDA BGE `representation-v2` A/B Ablation & Index Rebuild

Under `representation-v1`, standalone Markdown `TABLE` chunks lacked heading context, causing `BAAI/bge-reranker-v2-m3` to score `Sub-1` (`01_helios_overview.md`) at **`0.218503`** (`AMBIGUOUS`). Rather than lowering production thresholds (`sufficient_rerank_score=0.5`, `ambiguous_rerank_score=0.2`), we conducted a controlled ablation on real CUDA **`BAAI/bge-reranker-v2-m3`** (`cuda:0`, `float16`, `3` repeats per query, observed `max_repeat_spread=0.0`):

![CUDA BGE A/B Representation Experiment](../assets/experiments/bge_ab_representation_comparison.png)

| Query / Control Case | `A_raw` (`v1`) | `B1_breadcrumb` (`v2` Adopted) | `B2_headings_newline` | `B3_leaf_heading` |
|---|---|---|---|---|
| `sub1_registered` (`01_helios_overview.md`) | `0.218503` (`AMBIGUOUS`) | **`0.959762` (`SUFFICIENT`)** | `0.951323` (`SUFFICIENT`) | `0.416381` (`AMBIGUOUS`) |
| `sub1_md_scope` (`MD` docs) | `0.218503` (`AMBIGUOUS`) | **`0.959611` (`SUFFICIENT`)** | `0.951414` (`SUFFICIENT`) | `0.416737` (`AMBIGUOUS`) |
| `sub1_unfiltered` (all 4 docs) | `0.579638` (`aurora` rank-1) | **`0.959611`** (`helios_table` rank-1) | `0.951323` (rank-1) | `0.580174` (`aurora` rank-1) |
| `diag_port_only` / `diag_maint_only` | `0.427038` / `0.024657` | **`0.952131`** / **`0.727975`** | `0.936518` / `0.662906` | `0.427038` / `0.016029` |
| Positive Controls (`ext_table`, `sub2`, `sub7`, `sub8`) | `0.918040` .. `0.998726` | **`0.995719` .. `0.998726`** | — | — |
| Negative Controls (`sub6`, `ipv6`, `oncall`, `prom`, `ext_unrelated`) | `0.000191` .. `0.043937` | **`0.000080` .. `0.043937`** (`INSUFFICIENT`) | — | — |

- **Full-Stack `v1 -> v2` Rebuild Verification (`test_s12_wpb1_option_b_v1_to_v2_rebuild_and_cache_invalidation`):** Switching config to `representation-v2` triggered `RuntimeMode.BLOCKED`; running `coordinator.recover()` regenerated all `4` `current_revision_id`s, verified exact-set equality across all `10` active Milvus chunks (`0` stale `v1` rows), and evicted stale Redis `atlasrag:query:*` entries via `CacheFreshnessBarrier.enforce()`.

---

## E4 & E5 — Redis Session Cache Isolation, Live Run 3, & Zero-Paid Qualification

![Redis Session Cache and Pipeline Latency](../assets/experiments/redis_cache_and_latency_breakdown.png)

| Scenario | Session | Cache | Live Run 3 SSE (ms) | Zero-Paid CUDA (ms) | DeepSeek Calls (Run 3) | Status Classification |
|---|---|---|---:|---:|---:|---|
| `Sub-1` | `A` | `MISS` | `2,712.66` | `316.16` | `2` | `PASSED` (`TABLE` citation `[L1]`) |
| `Sub-2` | `A` | `MISS` | `1,472.89` | `188.69` | `2` | `PASSED` (cross-doc `[L1..L3]`) |
| `Sub-3` | `A` | **`HIT`** | **`5.07` (`~535x`)** | `12.41` | **`0`** | `PASSED` (same-session cache hit) |
| `Sub-4` | `B` | **`MISS`** | **`1,388.81`** | `118.19` | `2` | `PASSED` (cross-session isolation) |
| `Sub-5` | `B` | **`HIT`** | **`6.75` (`~206x`)** | `6.50` | **`0`** | `PASSED` (Session B repeat hit) |
| `Sub-6` | `B` | `—` | `—` | `—` (diag negative `0.000649 -> WEB`) | `0` | **`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`** |
| `Sub-7` | `B` | `—` | `Cancelled` | `Cancelled` | **`0`** | `PASSED` (`barrier_entered=1`, `barrier_cancelled=1`) |
| `Sub-8` | `B` | `MISS` | `1,489.32` | `177.49` | `2` | Run 3 `FAILED` (test assertion) -> **`F12-FINAL-02` Retrospective PASS + 7/7 Zero-Paid PASS** |

- **Honest Status Separation:** Historical Runs 1–2 remain `FAILED`; Live Run 3 remains **`PARTIAL_FAILURE`**; original 8-scenario WP-B1 acceptance is explicitly **NOT PASSED**; combined Run 3 + `F12-FINAL-02` + `7/7` zero-paid CUDA Chromium (`59/59` Stage 12 Chromium suite) establishes **`local-first-7` `ACCEPTED`** under `ADR-003`.

---

## E6 — Cost Ledger & Hardware Footprint (Live Run 3)

![Hardware Footprint and DeepEval Summary](../assets/experiments/resource_footprint_and_deepeval_summary.png)

- **DeepSeek Token & Cost Accounting (`8/8` Settled, `0` Unresolved):**
  - `Sub-1`: `155` (`$0.000060900`) + `489` (`$0.000202500`)
  - `Sub-2`: `182` (`$0.000079800`) + `677` (`$0.000278700`)
  - `Sub-4`: `155` (`$0.000060900`) + `490` (`$0.000128436`, `256` cached prompt tokens)
  - `Sub-8`: `164` (`$0.000067200`) + `615` (`$0.000253800`)
  - **Total:** `2,561` prompt (`256` cached / `2,305` uncached) + `366` output = **`2,927` total tokens**, **`$0.001132236`** total estimated cost.
- **RTX 3070 8GB & WSL2 Host Memory Curve:**
  - **GPU VRAM (`/ 8,192 MiB`):** `2,120` (Baseline) -> `4,894` (Models Loaded; PyTorch `allocated=2,219.4 MiB`, `reserved=2,228.0 MiB`) -> **`4,923 MiB`** (observed Post-Query reading).
  - **Host RAM (`/ 7,805 MiB`):** `2,601 -> 5,157 -> 5,233 MiB` (Swap `1,303 -> 1,586 -> 1,658 MiB` / `2,048 MiB`). `16 GiB+` system RAM is recommended for smooth parallel container + model operation.

---

## Methodological Limitations

1. `OD12-02` (`4` files / `1,222` bytes / `13` chunks) is a deterministic functional/regression corpus rather than a large-scale IR benchmark.
2. Live DeepSeek browser execution represents `N=1` live local-first run (`8` requests), bolstered by zero-paid CUDA + Chromium verification (`7/7` + `59/59`).
3. Stage 9 DeepEval scores rely on LLM-as-a-Judge (`deepseek-flash`), with `Contextual Relevancy` (`3/20`) and `Precision/Recall` (`0/20`) capped by strict budget protection.
4. `Sub-6` / `S12-11` (live SearXNG) and Stages 13–14 remain explicitly deferred (`ADR-003`).
