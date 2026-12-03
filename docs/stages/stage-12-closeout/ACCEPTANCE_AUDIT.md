# Stage 12 Acceptance Audit (`S12-01` through `S12-14`)

- **Authoritative Acceptance Reference:** Reconciled 1:1 with [`docs/stages/stage-12-acceptance.md`](../stage-12-acceptance.md)
- **Design & Scope Authorities:**
  - [`docs/stages/stage-12-web-demo-rag-acceptance.md`](../stage-12-web-demo-rag-acceptance.md) (`OD12-01`–`OD12-04`)
  - [`docs/architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md`](../../architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md)
  - [`docs/architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md`](../../architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)
- **Supporting Evidence Records (Preserved):**
  - [`WP_B1_AMENDED_ACCEPTANCE_AUDIT.md`](./WP_B1_AMENDED_ACCEPTANCE_AUDIT.md) (`F12-FINAL-02`)
  - [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](./EXPERIMENTAL_EVIDENCE_SUMMARY.md)
  - [`evidence_integrity.json`](./evidence_integrity.json)
- **Accepted Candidate:** `7693b72d83bb66a971381d337ca7338fc75813f5` (manifest digest `bd060b31956cfec5a1473662dec74d112c0b1914136f511239f076f91fea631e`)
- **Independently Verified Remote Workflows on Candidate:** CI `47037500682` (`1/1 SUCCESS`), Integration `47037500345` (`11/11 SUCCESS`)

---

## 1. Explicit Acceptance Status Distinctions

| Dimension | Recorded Status | Explanation |
|---|---|---|
| **Historical Real Execution (Run 3)** | **`PARTIAL_FAILURE`** | Preserved verbatim in `/home/melon/.local/state/atlasrag/stage12_wpb1/live_runs/wpb1-ee7f3c8848cd-63d92b35e08c/report.json` (`Sub-1`–`Sub-5`, `Sub-7` passed; `Sub-8` aborted on `wpb1_runner.py` assertion). Runs 1 & 2 remain `FAILED`. |
| **Corrected Retrospective `Sub-8` Adjudication (`F12-FINAL-02`)** | **`PASS` (Retrospective Adjudication)** | `Sub-8` returned `450 seconds`, `256 KiB`, `X-Helios-Bypass: 1`, `[L1]`/`[L2]` `02_helios_cache_policy.md` (`TEXT_PARENT`, `source_anchor=null`), `ANSWER/SUCCESS`, and clean settlement; failure was solely a test-harness bug requiring non-null `source_anchor` on `TEXT_PARENT` (`ParentContextService` intentionally emits `None`). |
| **Supplemental Zero-Paid Qualification** | **`7/7 PASS`** | Post-fix `test_s12_wpb1_zero_paid_production_chromium_qualification` (real CUDA + PG/Milvus/Redis + Chromium, `0` paid calls) and `test_wpb1_full_runner_mock_transport_chromium_8_submissions` (`59/59` Stage 12 tests with Chromium). |
| **Amended `WP-B1` Delivery Acceptance (`local-first-7`)** | **`ACCEPTED`** | Owner-approved amended local-first delivery combining historical Run 3 live evidence, `F12-FINAL-02` adjudication, and `7/7` supplemental zero-paid qualification without a 4th paid execution. |
| **Original Full 8-Scenario `WP-B1` Acceptance** | **NOT PASSED** | Original 8-scenario acceptance was not achieved because `Sub-6` (live SearXNG Web fallback) was deferred and Run 3 `Sub-8` recorded historical `PARTIAL_FAILURE` under the unfixed harness assertion. |
| **`Sub-6` (Live External Web Search)** | **`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`** | Explicitly deferred under `ADR-003`; existing SearXNG/Web codebase interfaces remain retained and unit/contract tested. |

---

## 2. Reconciled Stage 12 Acceptance Matrix (`S12-01` through `S12-14`)

Classification legend:
- **`SATISFIED`:** Original Stage 12 requirement fully satisfied by direct verified evidence.
- **`ACCEPTED_COMBINED_EVIDENCE`:** Satisfied within Owner-approved `local-first-7` scope via combined historical Run 3 live evidence, `F12-FINAL-02` retrospective adjudication, and `7/7` supplemental zero-paid qualification.
- **`DEFERRED_WITH_APPROVAL`:** Explicitly deferred with Owner approval (`ADR-003`); **not** marked passed.

| ID | Requirement Summary | Original Scope Target | Verified Evidence | Classification | Notes & Deferred Obligations |
|---|---|---|---|---|---|
| `S12-01` | Same-origin lightweight page (`GET /`, `/static/app.css`, `/static/app.js`), `importlib.resources` + `package-data`, strict headers/CSP, no `knowledge_directory` leak | Layer A, B, E | `test_web_assets_and_security.py` (incl. non-repo built-wheel test), `test_web_browser_e2e.py`, `src/atlasrag/server/app.py` | **`SATISFIED`** | Dual Web+MCP routing remains deferred to Stage 14 (`ADR-001` / `ADR-002`). |
| `S12-02` | Exclusive reuse of `/api/v1/{sessions,query,query/stream,health/*,status}`, `X-AtlasRAG-Client: web`, raw verbatim `query`, valid `QueryFilters`, unmodified `FinalResponse` | Layer A, B, E | `web_client.test.mjs`, `test_web_assets_and_security.py`, `src/atlasrag/server/schemas.py` unchanged | **`SATISFIED`** | Stage 13 MCP schemas delegated to external service provider (`ADR-003`). |
| `S12-03` | Page-local in-memory `web_*` session lifecycle (`OD12-01`), ordinary/duplicated-tab & reload isolation, serialized `New Session`, `404` safe fail, zero transcript persistence | Layer A, B, C | `web_client.test.mjs`, `test_web_browser_e2e.py`, `test_stage12_web_demo_e2e.py` | **`SATISFIED`** | Web+MCP session isolation deferred to Stage 13/14. |
| `S12-04` | Incremental `Fetch` + `ReadableStream` SSE parser, fatal UTF-8, `\r\n`/`\n`/`\r`, heartbeats, strict ordering/schema checks, non-fabricated `HIT`, resource release | Layer A, B | `web_client.test.mjs` (`11/11`), `test_web_browser_e2e.py` | **`SATISFIED`** | Uncommitted token streaming remains out of v1 scope. |
| `S12-05` | Request ownership counter (`AbortController`), 9 UI states (`Ready`..`Failed`), truthful cancellation settlement notice, no stale callbacks or auto-replay | Layer A, B, D | `web_client.test.mjs`, `test_web_browser_e2e.py`, Run 3 `Sub-7` (`barrier_entered=1`, `barrier_cancelled=1`), zero-paid `Sub-7` | **`SATISFIED`** | Real MinerU subprocess cancellation settlement deferred to Stage 14. |
| `S12-06` | Safe zero-`innerHTML` vanilla JS Markdown renderer (`textContent` / DOM nodes only, XSS & `javascript:` neutralization) | Layer A, B | `web_client.test.mjs`, `test_web_browser_e2e.py` adversarial XSS suite (`0` console/CSP errors) | **`SATISFIED`** | None. |
| `S12-07` | `FinalLocalCitation` (`[L*]`) rendering without fabricating missing `source_anchor` (`TEXT_PARENT` `null`) and zero `file://` links | Layer A, B, D | `web_client.test.mjs`, `test_wpb1_runner.py` (`F12-FINAL-02`), Run 3 `Sub-1`/`Sub-2`/`Sub-8`, zero-paid Chromium | **`SATISFIED`** | Authoritative `TEXT_PARENT` `source_anchor=None` contract verified across `ParentContextService`, `CitationResolver`, and UI. |
| `S12-08` | `FinalWebCitation` (`[W*]`) safe `http:`/`https:` link rendering (`noopener noreferrer`) and unsafe scheme/userinfo blocking | Layer A, B, D (with live Web deferred) | `web_client.test.mjs`, `test_web_browser_e2e.py` adversarial URL suite, `wpb1_runner.py` citation unit checks | **`SATISFIED`** | Offline/browser-transport validation satisfied; live external `[W*]` capture deferred with `S12-11` (`Sub-6`). |
| `S12-09` | Zero `control.token` / `/api/v1/control/*` browser exposure, `Host`/`Origin`/`X-AtlasRAG-Client` checks, bounded status polling & manual cooldown | Layer A, B, C, E | `test_web_assets_and_security.py`, `test_web_browser_e2e.py`, Stage 11 auth tests, Run 3 `network_urls` + zero-paid runner | **`SATISFIED`** | Stage 13 zero-trust domain ACLs delegated to external MCP provider (`ADR-003`). |
| `S12-10` | Real-model local RAG execution (`Qwen3-Embedding-0.6B`, `BAAI/bge-reranker-v2-m3`, `DeepSeek`, PG, Milvus) over `OD12-02` corpus via browser UI | Layer D (full local-first suite) | Run 3 live `Sub-1` (`2,712.66 ms`), `Sub-2` (`1,472.89 ms`), `Sub-4` (`1,388.81 ms`), `Sub-8` (`1,489.32 ms`, `F12-FINAL-02` retrospective adjudication) + `7/7` zero-paid real-CUDA Chromium + BGE A/B (`0.218503` -> `0.959762`) | **`ACCEPTED_COMBINED_EVIDENCE`** | Run 3 `Sub-8` failed only the unfixed test assertion; combined Run 3 + `F12-FINAL-02` + `7/7` zero-paid CUDA Chromium satisfies local-first acceptance without a 4th paid run. |
| `S12-11` | Real SearXNG corrective Web fallback (`Sub-6`, `RFC 6585` HTTP `429`, `[W*]` citation, uncached `MISS`) | Layer D (live Web search) | Negative control verified locally (`control_sub6_negative`: `0.000649`, `INSUFFICIENT -> WEB`); existing Web interfaces retained intact & unit-tested (`tests/stage7`, `tests/stage8`); live `Sub-6` excluded in `local-first-7` | **`DEFERRED_WITH_APPROVAL`** | **`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`** (`ADR-003`). Original 8-scenario WP-B1 is **not passed**; future Stage 13 MCP is strictly local-knowledge-only (no Web fallback). |
| `S12-12` | Real Redis repeated-query caching & cross-session isolation (`Session A: MISS -> HIT`, `Session B: MISS -> HIT`, distinct `trace_id`s, `0` LLM calls on `HIT`) | Layer C, D | Run 3 `Sub-1 -> Sub-3` (`2,712.66 -> 5.07 ms`), `Sub-4 -> Sub-5` (`1,388.81 -> 6.75 ms`), `0` DeepSeek calls on `HIT`; `test_stage12_web_demo_e2e.py`; zero-paid CUDA Chromium | **`SATISFIED`** | Stage 13 Evidence Cache & Domain Epochs remain deferred to external MCP provider. |
| `S12-13` | Hardware/runtime observations, pre-send DeepSeek admission & settlement accounting, `/api/v1/status`, and `CLEAN_SHUTDOWN` receipt | Layer D | Run 3 `report.json` (`8/8` settled, `2,927` tok, `$0.001132236`, VRAM `2,120->4,894->4,923 MiB`, RAM `2,601->5,157->5,233 MiB`, `CLEAN_SHUTDOWN`) + post-fix WP-B0 & `test_wpb1_full_runner_mock_transport_chromium_8_submissions` | **`ACCEPTED_COMBINED_EVIDENCE`** | Run 3 aborted before runner tail check lines; tail checks (`network_urls`, `console_errors`, `verify_final_journal_for_pass`, `CLEAN_SHUTDOWN`) verified cleanly in post-fix Chromium & WP-B0 qualification. |
| `S12-14` | Regression gates (`make verify`, `make architecture-check`, Stage 1–11 suites), Stage 9 `12/12` integrity, clean teardown (`remaining=0`), deferrals intact | Layer A, C, E | `make verify`, `make test-stage12-browser` (`59/59`), CI `47037500682` (`1/1`), Integration `47037500345` (`11/11`), Stage 9 `12/12` hashes, Stage 9 `5/5` containers intact | **`SATISFIED`** | Stage 13 MCP (external provider) & Stage 14 (`§90–91` backup/restore, RTX 3070 OOM, MinerU, `S9-17`, `S9-21`) + Stage 9 `S9-08`, `S9-19`, `S9-20`, `S9-22` remain deferred. |

---

## 3. Reconciled Disposition Counts (`14/14` Requirements Accounted For)

```text
SATISFIED:                  11  (S12-01..S12-09, S12-12, S12-14)
ACCEPTED_COMBINED_EVIDENCE:  2  (S12-10, S12-13)
DEFERRED_WITH_APPROVAL:      1  (S12-11 / Sub-6: DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION)
UNSATISFIED / BLOCKED:       0
TOTAL:                      14 / 14
```

- **Local-First-7 Amended Delivery Verdict:** **`ACCEPTED`** (`13/13` in-scope local-first requirements satisfied or accepted via combined verified evidence; `1/1` external Web search requirement `S12-11` explicitly deferred with Owner approval under `ADR-003`).
- **Original Full 8-Scenario Acceptance Verdict:** **NOT PASSED** (preserved honestly without masking `S12-11` deferral or Run 3's historical `PARTIAL_FAILURE`).
