# Stage 12 Implementation Plan — Lightweight Web Demo & Existing RAG Acceptance

- **Status:** `ACCEPTED_WITH_CLARIFICATIONS` (**`WP-A` `AUTHORIZED`**; **`WP-B` & `WP-C` `NOT_STARTED`** — do NOT run real GPU model loading, model downloads, real-model fixture ingestion, or paid API execution without separate explicit `WP-B` owner authorization)
- **Repository / Branch:** `Melon235/AtlasRAG` / `stage/12-web-demo-rag-acceptance`
- **Accepted `main` Baseline:** `d2b7e8cb6f0edd3cff032f1cca599773a5d4ed84` (`PR #13` merged)
- **Design Specification:** [`docs/stages/stage-12-web-demo-rag-acceptance.md`](../../stages/stage-12-web-demo-rag-acceptance.md)
- **Acceptance Matrix:** [`docs/stages/stage-12-acceptance.md`](../../stages/stage-12-acceptance.md)
- **Scope Refinement:** [`docs/architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md`](../../architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md)
- **Owner Decisions Closed:** `OD12-01 = APPROVED_WITH_CLARIFICATION` (page-local in-memory session ownership), `OD12-02 = FIXTURE_CONCEPT_ACCEPTED / REAL_EXECUTION_DEFERRED`, `OD12-03 = DEFERRED`, `OD12-04 = APPROVED_OPTION_A` (Node `v22.22.2` + ephemeral `playwright==1.60.0` + cached Chromium `1223`)

---

## 1. Execution Rules & Dependency Order

Implementation proceeds sequentially across three small, strictly bounded Work Packages (`WP-A` -> `WP-B` -> `WP-C`):

```text
[Owner Approval of Stage 12 Design (OD12-01..04)]
                    |
                    v
      [WP-A: Lightweight Web Demo]
      (Static HTML/CSS/JS, app.py static routes,
       SSE parser, safe Markdown/citations, offline + real-browser tests)
                    |
    [Separate Explicit Owner Gate for Paid API + Real GPU + Fixture Ingestion]
                    |
                    v
   [WP-B: Bounded Real RAG Acceptance]
   (Preflight, isolated 4-file fixture, atlasrag sync, Scenarios A-E,
    real Qwen/BGE/DeepSeek/SearXNG/PG/Milvus/Redis, resource obs, teardown)
                    |
                    v
     [WP-C: Final Review & Closeout]
     (Regression gates, Stage 9 12/12 integrity, independent review,
      closeout report, acceptance audit, Stage 13 handoff, PR prep)
```

**Global Stop Conditions (Apply to ALL Work Packages):**

1. Stop immediately if any requirement proposes React, Vite, Tailwind, shadcn, or a Node.js production build pipeline, or adds new production dependencies to `pyproject.toml`.
2. Stop immediately if any requirement modifies `UserTurnRequest`, `QueryFilters`, `FinalResponse`, `FinalCitation`, `SessionQueryCache` key/TTL/freshness/fencing, `ParentContextService`, or Part I/II RAG semantics.
3. Stop immediately if browser code could access `control.token`, `/api/v1/control/*`, `knowledge_directory`, or server discovery/secrets, or if `StaticFiles` / directory listing / arbitrary path serving is introduced.
4. Stop immediately if any Stage 13 MCP capability (tools, domain metadata/ACLs, Evidence Mode, Evidence Cache, Domain Epochs) or Stage 14 backup/restore is introduced.
5. Stop immediately before executing any real GPU model load, fixture ingestion, or paid DeepSeek API request unless explicit owner authorization for `WP-B` (`OD12-02`, `OD12-03`) has been granted.
6. Stop immediately during `WP-B` if DeepSeek HTTP calls reach `24`, total tokens reach `40,000`, conservative cost bound reaches `$0.10 USD`, or any `401/403/402` error occurs.
7. Keep `make verify` and `make architecture-check` green at the end of every work package.

---

## 2. Work Package A — Lightweight Web Demo (`WP-A`)

### Scope

- Create same-origin static Web Demo package under `src/atlasrag/server/web/`:
  - `__init__.py`
  - `index.html` (semantic single-page layout; zero inline `<script>`/`<style>`/`on*=` attributes)
  - `app.css` (simple responsive styles, clear status badges, citation cards)
  - `app.js` (vanilla ES module implementing: **page-local in-memory session ownership** + serialized `New Session`, bounded visible-tab `GET /api/v1/status` polling + cooldown-debounced manual refresh, raw `QueryRequest` + optional `QueryFilters` construction, `Fetch` + `ReadableStream` incremental SSE parser + invocation ownership counter + `AbortController` cancellation, 9-state UI state machine, zero-`innerHTML` safe Markdown renderer, Local `[L*]` and validated `http:`/`https:` Web `[W*]` citation cards, bounded in-memory turn summary).
- Update `pyproject.toml` `[tool.setuptools.package-data]` to include `atlasrag.server.web` static assets (zero new dependencies).
- Update `src/atlasrag/server/app.py` (`create_app`) to register explicit allowlisted static routes (`GET /`, `GET /static/app.css`, `GET /static/app.js`) loaded via `importlib.resources.files("atlasrag.server.web")`, returning strict CSP, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store`.
- Add offline deterministic tests (`tests/stage12/`), JS unit tests (`tests/stage12/web_client.test.mjs`), real-browser offline/isolated-infra tests, and isolated real-PG/Milvus/Redis E2E tests (`tests/integration/test_stage12_web_demo_e2e.py`).

### Dependencies

- Accepted Stage 11 `origin/main` (`d2b7e8cb`) and explicit owner approval of Stage 12 Design (`OD12-01`, `OD12-04`).

### Expected Files / Modules

- New production files:
  - `src/atlasrag/server/web/__init__.py`
  - `src/atlasrag/server/web/index.html`
  - `src/atlasrag/server/web/app.css`
  - `src/atlasrag/server/web/app.js`
- Updated production files:
  - `src/atlasrag/server/app.py` (3 allowlisted static GET routes + security headers only)
  - `pyproject.toml` (`[tool.setuptools.package-data]` only; zero new production or dev dependencies)
- New / updated test & verification files:
  - `tests/stage12/__init__.py`
  - `tests/stage12/test_web_assets_and_security.py`
  - `tests/stage12/web_client.test.mjs`
  - `tests/stage12/test_web_browser_e2e.py` (real headless Chromium `148.0.7778.96` via pinned `playwright==1.60.0` per `OD12-04`)
  - `tests/integration/test_stage12_web_demo_e2e.py` (isolated real PG/Milvus/Redis + `GET /` + `/api/v1/*`)
  - `Makefile`, `scripts/stage10_isolation.py` (`stage1[012]` prefix), `scripts/stage12_verify.sh`, `.github/workflows/integration.yml` (additive `stage12-web-demo` job), `tests/test_ci_workflow.py` (preserving all Stage 2–11 assertions).

### Allowed Production Changes

- Strictly `src/atlasrag/server/web/*`, minimal static-asset route additions in `src/atlasrag/server/app.py`, and `pyproject.toml` `package-data`. Zero changes to `src/atlasrag/server/{auth,config,errors,events,launcher,operations,schemas,service,sessions}.py`, `src/atlasrag/cli/*`, or `src/atlasrag/runtime/*`/`services/*`/`graphs/*`.

### Verification & Acceptance Criteria (`WP-A`)

- `make verify` (`ruff format --check .`, `ruff check .`, `mypy src/atlasrag scripts tests`, `make architecture-check`, `pytest` including `tests/stage11/` and `tests/stage12/`) passes cleanly.
- Built wheel verification confirms static assets resolve via `importlib.resources` and serve `200` **outside** the source checkout.
- `node --test tests/stage12/web_client.test.mjs` (`Node v22.22.2`) and real headless Chromium (`playwright==1.60.0`, `148.0.7778.96`) verify all 9 UI states, Fetch SSE parsing, `AbortController` cancel & stale-callback races, ordinary/duplicated-tab/reload page-local session isolation (`Session A` vs `Session B`), XSS neutralization, unsafe URL rejection, and `0` console/CSP errors against offline/isolated backend (mandatory browser evidence never waived).
- Covers `S12-01` through `S12-09` (offline/fake-provider) and `S12-12` (isolated real Redis).

### Stop Conditions

- Any CSP violation, inline script/style, `innerHTML` usage, path traversal, or `tests/stage11/` regression stops `WP-A` immediately.

---

## 3. Work Package B — Bounded Real RAG Acceptance (`WP-B`)

### Authorization Gate (Mandatory)

`WP-B` **must not start** until the owner explicitly approves a finalized `WP-B` execution plan resolving:
1. Exact 4-file fixture contents, SHA-256 hashes, and isolated ingestion target (`OD12-02`).
2. Confirmed `DEEPSEEK_MODEL_ID`, `web_evidence_strategy`, `uv sync --frozen --group indexing-embedding`, HF snapshot pre-staging for Qwen/BGE, exact registered submission sequence (reconciling scenario counts), pre-request provider HTTP admission accounting (including retries/regenerations), truthful unknown-usage handling, explicit overshoot treatment, and verified current pricing (`OD12-03`).

### Scope

- **Step B.1 — Read-Only & Environment Preflight:**
  - Verify RTX 3070 free VRAM (`>= 3,500 MiB`), WSL2 free RAM (`>= 3,500 MiB`), Docker services (`postgres`, `redis`, `etcd`, `minio`, `milvus`, `searxng`), `indexing-embedding` packages, `DEEPSEEK_API_KEY` presence, and pre-staged pinned HF snapshots (`Qwen/Qwen3-Embedding-0.6B` rev `97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`, `BAAI/bge-reranker-v2-m3` rev `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`).
- **Step B.2 — Isolated Demo Fixture Creation & Ingestion:**
  - Create the 4 approved `.md`/`.txt` files in an isolated temporary KB directory (never touching production KB or Stage 9 data), record exact byte sizes and SHA-256 digests in the Stage 12 closeout manifest.
  - Start isolated/local Postgres, Redis, Milvus, and SearXNG (`deploy/local` or dedicated `stage12` isolation project without touching existing dev data).
  - Start `atlasrag serve` with real Qwen, BGE, DeepSeek, SearXNG, PG, Milvus, and Redis; run CLI `atlasrag sync` if needed and confirm `SERVING` + `ready=true` + `query_cache="ACTIVE"`.
- **Step B.3 — Real Browser Execution (Scenarios A–E):**
  - Capture pre-query VRAM/RAM/startup duration.
  - Execute Scenarios `A1`, `A2`, `B` (`Session A: MISS -> HIT`, `Session B: MISS -> HIT`), `C` (Web fallback), `D1`/`D2` (safety & real cancel), and `E` (health/readiness, CLI sync, `atlasrag stop` clean receipt `exit 0`) via real browser UI against the running `atlasrag serve` instance, tracking every DeepSeek `usage` record strictly against hard caps.
  - Verify Redis keys (`atlasrag:query:*`) and `0` extra DeepSeek calls on `HIT`.
- **Step B.4 — Observation Capture & Clean Teardown:**
  - Persist redacted runtime/hardware/provider observation evidence (`stage12_runtime_observations.json` — zero API keys/passwords/DSNs) and clean up temporary KB directory and isolated containers/volumes (`remaining=0`).

### Allowed Production Changes

- **None** unless a real-execution defect inside Stage 12 Web Demo static assets (`src/atlasrag/server/web/*`) or packaging is discovered (any discovered Part I/II/Stage 11 conflict triggers Architecture Conflict Stop Rule #17).

### Acceptance Criteria

- Satisfies `S12-10`, `S12-11`, `S12-12`, and `S12-13` with real Qwen, BGE, DeepSeek, SearXNG, PostgreSQL, Milvus, and Redis within approved caps.

---

## 4. Work Package C — Final Review and Closeout (`WP-C`)

### Scope

- Complete Stage 12 acceptance audit mapping `S12-01` through `S12-14` (`docs/stages/stage-12-closeout/ACCEPTANCE_AUDIT.md`).
- Execute all mandatory regression gates:
  - `make verify` (`format-check`, `lint`, `typecheck`, `architecture-check`, `pytest`)
  - `make test-stage11`
  - Stage 12 offline, real-browser, and isolated integration verification (`make test-stage12`, `make test-stage12-integration` if added cleanly alongside existing `Makefile` targets)
  - Stage 9 historical artifact integrity check (`12/12` SHA-256 & byte-size match against `docs/stages/stage-09-closeout/artifact_integrity.json`)
  - `scripts/check_forbidden_tracked_files.py` (confirming zero `.env`, model weights, logs, traces, runtime data, or benchmark datasets staged/tracked)
- Conduct independent adversarial review covering Web security/CSP/XSS, SSE/cancellation correctness, session/cache truth, real-execution evidence honesty, and Stage 13/14 deferral preservation.
- Publish Stage 12 closeout report (`docs/stages/stage-12-closeout/CLOSEOUT_REPORT.md`) and Stage 13 handoff (`docs/stages/stage-12-closeout/STAGE_13_HANDOFF.md`), update `docs/stages/README.md`, commit, push branch `stage/12-web-demo-rag-acceptance` (never force-push, never auto-merge), and verify remote CI/Integration workflows.

### Acceptance Criteria

- `14/14` Stage 12 acceptance requirements (`S12-01`–`S12-14`) **SATISFIED**, independent review **PASS**, `12/12` Stage 9 integrity intact, remote CI/Integration green, and Stage 13 MCP + Stage 14 deferrals preserved untouched.
