# Stage 12 WP-B1 Amended Acceptance Audit (`F12-FINAL-02`)

**Decision Date:** `2026-12-03`  
**Branch:** `stage/12-web-demo-rag-acceptance`  
**Audit Scope:** Final evidence-based acceptance resolution for **WP-B1 (`local-first-7`)** via test-only contract alignment and supplemental zero-paid qualification, **without a 4th paid DeepSeek execution**.  
**Baseline Qualified Commit (Run 3):** `ee7f3c8848cd3929eb0e5e295c6c7e30949c9fd8`  
**Run 3 Execution ID / Manifest:** `wpb1-ee7f3c8848cd-63d92b35e08c` / `63d92b35e08c4b36e6f985b776045325ad47be6d416cde488c300d3e920828a0`  
**Run 3 Approval Reference:** `AtlasRAG-S12-WPB1-LIVE-OWNER-20261203-ee7f3c8-03`  
**Final Recommendation (Amended `local-first-7` Scope):** **PASS (Retrospective Evidence-Based Acceptance — Zero Post-Run-3 Paid Calls Executed)**

---

## 1. Historical Execution Integrity & Artifact Preservation

All three historical WP-B1 paid executions under `/home/melon/.local/state/atlasrag/stage12_wpb1/` remain **unmodified and preserved bit-for-bit**. No claim files were deleted, forged, or reissued, and no 4th live acceptance run or live DeepSeek HTTP request was executed.

### 1.1 Historical Claim Store (`/home/melon/.local/state/atlasrag/stage12_wpb1/live_claims/`)

| File | Bytes | SHA-256 |
|---|---:|---|
| `.store_namespace.json` | `28` | `f7912d5949f05401e9424ffa2f34e2ebbb4d6121dfaa3b2b30264454795334cc` |
| `auth_e125a5d5a1ddc4df06b05fdc1e081904e2ad113788d1101c070dbe0818d4b3f1.claim.json` | `589` | `a3459ee9abf3cf47791410e20f29817db5b645582c671ee2cc745677d527fa92` |
| `exec_wpb1-8ffad49e4f53-3440d94e7d35.claim.json` | `589` | `a3459ee9abf3cf47791410e20f29817db5b645582c671ee2cc745677d527fa92` |
| `manifest_3440d94e7d35cdecc49f0a016b5fd71ee8d731bcfe4a395d0e59b847db5ce8d0.claim.json` | `589` | `a3459ee9abf3cf47791410e20f29817db5b645582c671ee2cc745677d527fa92` |
| `ref_90aa8c4c061f98c684d87348f9387c72f611ef8576522bca2c13a3b6d555097d.claim.json` | `589` | `a3459ee9abf3cf47791410e20f29817db5b645582c671ee2cc745677d527fa92` |
| `auth_6955f9b9c7d6895b8b1d719a9ee8799cc581b2212ea6e3623c0e1cadc7029320.claim.json` | `591` | `2978df26a225c2839ce00285c83b89d40ca36f9532490f896fb2f4800f69c725` |
| `exec_wpb1-0928c33cfee0-c2b549e16ccd.claim.json` | `591` | `2978df26a225c2839ce00285c83b89d40ca36f9532490f896fb2f4800f69c725` |
| `manifest_c2b549e16ccd393a6c7829c988bddf25a41dc0cf37a0a8ce4530925aaa317621.claim.json` | `591` | `2978df26a225c2839ce00285c83b89d40ca36f9532490f896fb2f4800f69c725` |
| `ref_ab0ca111a07a2b9fcf4cc1455ed93b77cd6a7980e8eb9e0707c03c378a626e84.claim.json` | `591` | `2978df26a225c2839ce00285c83b89d40ca36f9532490f896fb2f4800f69c725` |
| `auth_64731aea8766069fd5d61e512b7b817852e9d1369e9e98e0c7e1466d8d3880fd.claim.json` | `593` | `ecf1fdd57013827b14a958e8e0fcc63ebeb6398834bd8104bfd3518ffbe9f18b` |
| `exec_wpb1-ee7f3c8848cd-63d92b35e08c.claim.json` | `593` | `ecf1fdd57013827b14a958e8e0fcc63ebeb6398834bd8104bfd3518ffbe9f18b` |
| `manifest_63d92b35e08c4b36e6f985b776045325ad47be6d416cde488c300d3e920828a0.claim.json` | `593` | `ecf1fdd57013827b14a958e8e0fcc63ebeb6398834bd8104bfd3518ffbe9f18b` |
| `ref_924c512b493636460f1a2dd5d5ffe5444e8f9e5af7d6c05895eee2e8633e358d.claim.json` | `593` | `ecf1fdd57013827b14a958e8e0fcc63ebeb6398834bd8104bfd3518ffbe9f18b` |

### 1.2 Historical Live Runs (`/home/melon/.local/state/atlasrag/stage12_wpb1/live_runs/`)

- **Run 1 (`wpb1-8ffad49e4f53-3440d94e7d35`, `FAILED`):**
  - `journal.ndjson`: `5,948` bytes, SHA-256 `abfa05fad452c4512c2c3c04f0131d37b45925d217921e7de5c9521086e12905`
  - `report.json`: `16,727` bytes, SHA-256 `a44980b58cdc83598cdceb7662aa52ee8e40c48420524f4f36c74d7f754859b0`
- **Run 2 (`wpb1-0928c33cfee0-c2b549e16ccd`, `FAILED`):**
  - `journal.ndjson`: `17,539` bytes, SHA-256 `777807a13d04e2f881a01fb7513d9a769869e1cb57a11c557fbd4f0fdc501289`
  - `report.json`: `36,223` bytes, SHA-256 `2d0cd563c8131955feeed3702cb43447f411d1e2ecfd8f925d160563cbacf878`
  - `screenshots/01_sub1_filtered_local_miss.png`: `219,446` bytes, SHA-256 `bf2913d7c1ba1490fe65cea28a814dbb7078481fea98f2bce25ef72ab281c0ab`
- **Run 3 (`wpb1-ee7f3c8848cd-63d92b35e08c`, historical `PARTIAL_FAILURE`):**
  - `journal.ndjson`: `33,145` bytes, SHA-256 `d6a59d8599e99d5073a7052f6884eebd4c7fa6e18586ede4525f342cbd1cfdc0` (`33` events, `0` corrupt tail lines, `0` duplicate settlements, `0` unresolved admissions)
  - `report.json`: `97,116` bytes, SHA-256 `c09c50959739972aac183e5d3367ca09571de515ff5f33efcc16290b2ecaddf2`
  - `screenshots/01_sub1_filtered_local_miss.png`: `218,058` bytes, SHA-256 `5a9fb27e859dd462e96743d767977a17c767b2e1b2492e68caee4525e9dae77b`
  - `screenshots/02_sub2_cross_doc_miss.png`: `257,641` bytes, SHA-256 `2135fe816487528f9cb811643c5819b1c6354eb6c8d279e485e429c2ef87cbf2`
  - `screenshots/03_sub3_same_session_hit.png`: `215,664` bytes, SHA-256 `6b1034ef0807417a3d7e744a42a4556962a71c189e09538117e151b6275b0db9`
  - `screenshots/04_sub4_session_b_miss.png`: `217,844` bytes, SHA-256 `82585a478a7751552c44fc691acb190d6af4e5819e940f64d93d897484da171b`
  - `screenshots/05_sub5_session_b_hit.png`: `201,570` bytes, SHA-256 `0052202fd2349d3224bf8f30ed9d6066d929f7da1f5f007b6d58adf9b2b89b8e`
  - `screenshots/07_sub7_browser_cancelled.png`: `202,089` bytes, SHA-256 `70d4eba97a8d90911fccacd56bc3e10bd4d4eb1ac2d85288eb52e2777927f856`
  - `screenshots/08_sub8_post_cancel_recovery.png`: `267,340` bytes, SHA-256 `68dd501f10473b32cbf83cd3e2f5a9eeeb57f6dcfcc142617d8887c9f366e6be`

The historical classification of `wpb1-ee7f3c8848cd-63d92b35e08c` in `report.json` (`run_finished.status = "PARTIAL_FAILURE"`) is **preserved verbatim** as historical fact.

---

## 2. Finding `F12-FINAL-02` Root Cause & Minimal Test-Only Fix

### 2.1 Authoritative Production Contract

1. [`ParentContextService`](../../../src/atlasrag/services/local_evidence/parent_context.py) intentionally constructs `LocalProvenance.source_anchor=None` for `EvidenceType.TEXT_PARENT` on both PostgreSQL parent-chunk expansion and Redis parent-cache hits, while preserving `section_path` on `LocalProvenance`. For `EvidenceType.TABLE`, it copies `chunk.table_slice.source_anchor` (a non-null `SourceAnchor`).
2. [`CitationResolver.resolve`](../../../src/atlasrag/services/answer/citations.py) maps `LocalEvidence` directly into [`FinalLocalCitation`](../../../src/atlasrag/domain/results.py), whose wire fields are strictly:
   `citation_id`, `source_kind` (`"LOCAL"`), `file_name`, `relative_source_path`, `evidence_type`, and `source_anchor: SourceAnchor | None`.
3. Consequently, valid production `TEXT_PARENT` citations (such as `Sub-8` citing `02_helios_cache_policy.md` and `Sub-2` citing `03_aurora_scheduler_notes.txt`) **always** serialize with `source_anchor: null`.

### 2.2 Defect in Stage 12 Acceptance Test Harness Only

1. `tests/stage12/wpb1_runner.py` (`Sub-8` assertion) required `c.get("source_anchor")` on `02_helios_cache_policy.md`, contradicting the authoritative `TEXT_PARENT` contract.
2. `_mock_retrieval` in `tests/stage12/wpb1_runner.py` hid this bug during offline mock runs by fabricating `SourceAnchor(...)` on `TEXT_PARENT` evidence (`Sub-8` `"Bypass Rules"`, `Sub-2` `L1` `"Telemetry & Ports"`) and typing `Sub-1`/`Sub-4` mock evidence as `TEXT_PARENT` instead of `TABLE`.

### 2.3 Minimal Test-Only Correction (Zero Production Code Changes)

No production code, schemas, `ParentContextService`, `CitationResolver`, retrieval parameters, sufficiency thresholds, prompts, cache semantics, or web UI assets were altered:

1. [`tests/stage12/wpb1_runner.py`](../../../tests/stage12/wpb1_runner.py):
   - Added `assert_canonical_local_citation_contract(...)`, enforcing `FinalLocalCitation.model_validate(...)`, `L[1-9][0-9]*` citation ID format, strict `TEXT_PARENT => source_anchor is None` invariant, strict `TABLE => non-null dict source_anchor` invariant, expected `file_name` / canonical `relative_source_path`, and `evidence_type`.
   - Updated `Sub-8` assertions to require `evidence_type="TEXT_PARENT"` and `source_anchor=None` on `02_helios_cache_policy.md` (and verify no fabricated `"Page "` or `"Heading:"` suffix in `#local-citations-list`), while maintaining strict non-null `TABLE` anchor enforcement on `Sub-1` and `Sub-4` (`heading="Telemetry & Ports"`).
   - Fixed `_mock_retrieval` so `Sub-8` and `Sub-2` `TEXT_PARENT` items use `source_anchor=None` and `Sub-1`/`Sub-4` table items use `EvidenceType.TABLE` with `SourceAnchor(heading="Telemetry & Ports")`.
2. [`tests/stage12/test_wpb1_runner.py`](../../../tests/stage12/test_wpb1_runner.py):
   - Added `test_f12_final_02_canonical_local_citation_contract_validation` proving acceptance of canonical `TEXT_PARENT` (`source_anchor=None`) and `TABLE` (`source_anchor` present), and fail-closed rejection of fabricated `TEXT_PARENT` anchors, wrong `file_name` / `relative_source_path`, invalid `evidence_type`, fabricated fields, and missing `TABLE` anchors.
   - Extended `test_wpb1_full_runner_mock_transport_chromium_8_submissions` to assert persisted `Sub-1` (`TABLE` + heading) and `Sub-8` (`TEXT_PARENT` + `source_anchor=None`) report citations alongside post-Sub-8 `network_urls`, `console_errors`, `CLEAN_SHUTDOWN`, and `verify_final_journal_for_pass`.
3. [`tests/integration/test_stage12_wpb1_diagnostics.py`](../../../tests/integration/test_stage12_wpb1_diagnostics.py):
   - Wired `assert_canonical_local_citation_contract(...)`, `#local-citations-list` text checks, and `observed_events` `ANSWER`/`SUCCESS` checks into the real CUDA + PostgreSQL/Redis/Milvus zero-paid Chromium 7-scenario test (`test_s12_wpb1_zero_paid_production_chromium_qualification`).

---

## 3. Scenario-by-Scenario Retrospective Adjudication (`local-first-7`)

The table below strictly separates **directly observed historical Run 3 live evidence (`wpb1-ee7f3c8848cd-63d92b35e08c`)** from **supplemental post-fix zero-paid qualification**:

| Scenario | Historical Run 3 Status | Run 3 Directly Observed Execution Evidence (`report.json`) | Amended Scope Verdict | Supplemental Zero-Paid Verification (Post-Fix) |
|---|---|---|---|---|
| `Sub-1` | `PASSED` | Local filtered RAG `MISS` (`2712.7 ms`, `2` DeepSeek calls, `644` tok, `$0.0002634`); answered `9443` and `Sunday 02:00 UTC`; `[L1]` `01_helios_overview.md` (`TABLE`, `heading="Telemetry & Ports"`) | **PASS** (Direct Run 3) | Verified via mock Chromium E2E & real CUDA Chromium (`assert_canonical_local_citation_contract`) |
| `Sub-2` | `PASSED` | Cross-doc synthesis `MISS` (`1472.9 ms`, `2` calls, `859` tok, `$0.0003585`); answered `9443`, `12 seconds`, `18 seconds`; cited `03_aurora_scheduler_notes.txt` (`[L1] TEXT_PARENT`, `source_anchor=null`), `01_helios_overview.md` (`[L2] TEXT_PARENT` `null`, `[L3] TABLE` `heading="Telemetry & Ports"`) | **PASS** (Direct Run 3) | Verified via mock Chromium E2E & real CUDA Chromium |
| `Sub-3` | `PASSED` | Same-session Redis Query Cache `HIT` (`5.1 ms`, `0` calls, `$0`) on Session A; preserved `[L1]` `01_helios_overview.md` | **PASS** (Direct Run 3) | Verified via mock Chromium E2E & real CUDA Chromium |
| `Sub-4` | `PASSED` | Cross-session Session B `MISS` (`1388.8 ms`, `2` calls, `645` tok, `$0.000189336`, `256` cached input tokens); isolated from Session A; `[L1]` `TABLE` `01_helios_overview.md` | **PASS** (Direct Run 3) | Verified via mock Chromium E2E & real CUDA Chromium |
| `Sub-5` | `PASSED` | Same-session Session B Redis Cache `HIT` (`6.7 ms`, `0` calls, `$0`) | **PASS** (Direct Run 3) | Verified via mock Chromium E2E & real CUDA Chromium |
| `Sub-6` | Not executed | Explicitly excluded in `local-first-7` manifest | **DEFERRED** (`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`) | Confirmed unexecuted; `0` unexpected Web invocations across all 7 runs |
| `Sub-7` | `PASSED` | UI `Cancel` click during `PreSendCancellationBarrier`; `Cancelled` state; `0` DeepSeek HTTP calls (`barrier_entered=1`, `barrier_cancelled=1`); guard unhalted | **PASS** (Direct Run 3) | Verified via mock Chromium E2E & real CUDA Chromium |
| `Sub-8` | Historical `FAILED` (`F12-FINAL-02` assertion bug) | Real retrieval on `02_helios_cache_policy.md` (`Dense=0.8689`, `BM25=10.3560`, `RRF=0.0328`, `BGE=0.998726`, `SUFFICIENT`, `ANSWER`); `MISS` (`1489.3 ms`, `2` calls, `779` tok, `$0.0003210`); answered `450 seconds`, `256 KiB`, `X-Helios-Bypass: 1`; `[L1]` & `[L2]` `02_helios_cache_policy.md` (`TEXT_PARENT`, `source_anchor=null`); `ANSWER/SUCCESS`; settled cleanly | **PASS (Retrospective Evidence Adjudication)** | Corrected assertion & mock alignment pass cleanly under both `tests/stage12` Chromium E2E (`59 passed`) and real CUDA + PG/Redis/Milvus Chromium E2E (`3 passed`, `0` paid calls) |

### 3.1 Post-Sub-8 Runner Checks & Durable Accounting Verification

- In Run 3, `Sub-8` aborted inside the runner's per-scenario assertion block before reaching the tail lines (`wpb1_runner.py` post-Sub-8 `network_urls`, `console_errors`, and `verify_final_journal_for_pass`), although the run did execute server shutdown (`stop_receipt.status="CLEAN_SHUTDOWN"`) and recorded all `33` journal events cleanly:
  - Durable accounting in Run 3: `8/8` DeepSeek HTTP requests admitted and settled (`4 QUERY_REWRITE`, `4 ANSWER_GENERATION`), `2,927` total tokens, `$0.001132236` confirmed estimated cost, `halted=False`, `usage_unknown=False`, `blocked_pre_send_attempts=[]`, `corrupt_tail_lines=[]`, `duplicate_settlements=[]`, `unresolved_admissions=[]`.
  - Supplemental post-fix execution of the full post-Sub-8 Chromium path (`network_urls` free of `/api/v1/control`, `console_errors=[]`, `verify_final_journal_for_pass`, `CLEAN_SHUTDOWN`) passed cleanly in `test_wpb1_full_runner_mock_transport_chromium_8_submissions`, and real CUDA/PG/Redis/Milvus Chromium execution of all 7 scenarios with clean `Sub-8` post-cancel checks passed in `test_s12_wpb1_zero_paid_production_chromium_qualification` (`console_errors=[]`).

---

## 4. Supplemental Post-Fix Verification Ledger (Zero Paid Calls)

| Check | Outcome | Notes |
|---|---|---|
| `ruff format --check .` | **PASS** | `547` files formatted |
| `ruff check .` | **PASS** | All checks passed |
| `mypy src/atlasrag scripts tests` | **PASS** | No issues in `438` source files |
| `scripts/check_import_boundaries.py` & `check_forbidden_tracked_files.py` | **PASS** | Clean |
| `node --check src/atlasrag/server/web/app.js && node --test tests/stage12/web_client.test.mjs` | **PASS** | `11/11` JS tests passed |
| `pytest -q tests/stage4 tests/stage5 tests/stage6 tests/stage7` (plus non-browser `tests/stage12`) | **PASS** | `865` passed prior to Stage 12 browser isolation |
| `ATLASRAG_REQUIRE_BROWSER_E2E=1 pytest -q tests/stage12` (Chromium enabled) | **PASS** | `59 passed` in `26.90s` (`0` skipped) |
| Real CUDA + Isolated Docker (`tests/integration/test_stage12_wpb1_diagnostics.py`) | **PASS** | `3 passed` in `659.66s`; `paid_deepseek_admissions=0`; `remaining=0` Docker cleanup |
| WP-B0 Preparation (`scripts/stage12_wpb_prepare.sh`, `DenyAllDeepSeekTransport`) | **PASS** | `2 passed` in `276.89s`; `paid_admissions=0`; `CLEAN_SHUTDOWN`; `remaining=0` cleanup |
| Stage 9 Integrity & Container Isolation Check | **PASS** | `12/12` `artifact_integrity.json` verified; only the `5` healthy `atlasrag-stage9-realpilot-*` containers active |

---

## 5. Final Audit Disposition

1. Historical Run 3 (`wpb1-ee7f3c8848cd-63d92b35e08c`) remains accurately classified as historical `PARTIAL_FAILURE` in its immutable persisted artifacts.
2. Under the Owner-authorized `F12-FINAL-02` resolution, the `Sub-8` failure is conclusively demonstrated to be a test-harness contract error rather than a runtime, retrieval, generation, citation, cache, cancellation, or billing-guard defect.
3. Combining the directly verified Run 3 live evidence (`Sub-1..Sub-5`, `Sub-7`, and `Sub-8`'s actual live response, citations, retrieval trace, settlement, and clean shutdown) with the supplemental zero-paid verification of the corrected harness (`59/59` Stage 12 tests and `3/3` real CUDA + isolated infrastructure + Chromium tests), Stage 12 **WP-B1 (`local-first-7`) is recommended `PASS` for local-first delivery without any 4th paid DeepSeek run**.
4. `Sub-6` remains `DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`; Stage 13 MCP and Stage 14 remain out of Stage 12 scope.
