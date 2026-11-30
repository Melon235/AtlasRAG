# Stage 12 Detailed Design — Lightweight Web Demo & Existing RAG Acceptance

- **Status:** `ACCEPTED_WITH_CLARIFICATIONS` (`OD12-01` `APPROVED_WITH_CLARIFICATION`, `OD12-02` `FIXTURE_CONCEPT_ACCEPTED / REAL_EXECUTION_DEFERRED`, `OD12-03` `DEFERRED`, `OD12-04` `APPROVED_OPTION_A`; **`WP-A` `AUTHORIZED`**; `WP-B`..`WP-C` `NOT_STARTED`; Real GPU execution `NOT_STARTED`; Paid API execution `NOT_AUTHORIZED`; Real fixture ingestion `NOT_STARTED`)
- **Repository / Branch:** `Melon235/AtlasRAG` / `stage/12-web-demo-rag-acceptance`
- **Worktree:** `/home/melon/projects/AtlasRAG/.worktrees/stage-12-web-demo-rag-acceptance` (root checkout preserved at `bda75fefb70fb1dc61a527d988e3b362bd329d01`)
- **Accepted `main` Baseline:** `d2b7e8cb6f0edd3cff032f1cca599773a5d4ed84` (`PR #13` merged; Stage 11 implementation `1838bf5b05d31e5547ad3abe3e2265a85ca01ecc`; post-merge CI `46378517237` `1/1 PASS`, Integration `46378517202` `10/10 PASS`; Stage 11 acceptance `26/26 SATISFIED`; Stage 9 integrity `12/12 PASS`)
- **Governing Authorities:**
  - [`docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md`](../architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md) (`§1`–`§102`, specifically `§75`–`§76.5`, `§84`–`§89`, `§92`–`§94`, `§97`, `§99`–`§102`)
  - [`docs/architecture/ADR-001-part-iv-web-mcp-architecture.md`](../architecture/ADR-001-part-iv-web-mcp-architecture.md)
  - [`docs/architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md`](../architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md)
  - [`docs/stages/stage-11-local-application-server.md`](stage-11-local-application-server.md) (`D11-02-AMENDMENT-01`, `D11-03`–`D11-12`)
  - [`docs/stages/stage-11-closeout/STAGE_12_HANDOFF.md`](stage-11-closeout/STAGE_12_HANDOFF.md)

> **Authority Distinction Notice:** Requirements inherited from the Architecture Manual, `ADR-001`, `ADR-002`, and Stage 1–11 are marked **`[ACCEPTED_CONTRACT]`**. Owner-closed Stage 12 `WP-A` choices are marked **`[OWNER_APPROVED_FOR_WP_A]`**. Deferred `WP-B` fixture, model, and budget items remain **`[PROPOSED_DECISION — NOT_AUTHORIZED]`** until separate `WP-B` authorization.

---

## 1. Product Scope & Milestone Boundaries (`ADR-002`, `§76.2`)

AtlasRAG's primary long-term product purpose is a **domain-aware MCP retrieval module** for a future multi-domain data platform (`Stage 13`). Within Milestone 1 (`Stages 11–12`), the Web application is strictly a **lightweight same-origin demonstration** of the existing complete Part I/II RAG pipeline, not a general conversational product or knowledge-management console.

### 1.1 Required Stage 12 Demonstrations `[ACCEPTED_CONTRACT]`

Stage 12 must demonstrate, end-to-end through a real browser and the existing Stage 11 server:

1. Browser-based question submission (with optional `QueryFilters`).
2. Existing local canonical knowledge retrieval (`TEXT_PARENT` / `TABLE`).
3. Existing hybrid dense (`Qwen3-Embedding-0.6B`) / BM25 (`Milvus`) retrieval, RRF fusion, and cross-encoder reranking (`BGE-reranker-v2-m3`).
4. Existing corrective local sufficiency assessment (`DeterministicEvidenceSufficiency`) and Web fallback (`SearXNG` + `SafeHttpFetcher`) when local evidence is absent/insufficient.
5. Real grounded answer generation (`DeepSeek`) and deterministic `OutputReviewService` + `CitationResolver`.
6. Reviewed Local (`[L*]`) and Web (`[W*]`) citation display.
7. Existing session-scoped Redis Query Cache (`MISS -> HIT` and cross-session isolation).
8. Safe SSE stage/status progress reporting (`accepted`, `progress`, `final`, `error`, `: heartbeat`).
9. Basic runtime health, readiness, and hardware/runtime resource observation.

### 1.2 Explicit Non-Goals `[ACCEPTED_CONTRACT]`

Stage 12 must **not** introduce:

- React, Vite, Tailwind, shadcn/ui, or any Node.js production build pipeline.
- User accounts, login flows, or multi-tenant RBAC.
- Persistent browser or database chat history.
- History-aware retrieval or automatic multi-turn transcript injection into `UserTurnRequest`.
- A Web knowledge-management dashboard, file upload UI, or browser-triggered maintenance controls (`/api/v1/control/*` remains CLI-only).
- Rich administrative telemetry dashboards or GPU stress benchmarking.
- New RAG algorithms, sufficiency models, or cache eligibility/key changes.
- Stage 13 MCP tools, domain ACLs, Evidence Mode, Evidence Cache, or Domain Epochs.
- Public or LAN hosting (loopback `127.0.0.1` / `localhost` / `::1` only).

---

## 2. Same-Origin System Architecture `[ACCEPTED_CONTRACT]`

Stage 12 introduces zero new processes, runtime owners, pools, or caches. Static browser assets are served directly by the single `atlasrag serve` FastAPI/Uvicorn process (`workers=1`, `reload=False`) and talk exclusively over same-origin HTTP/SSE to `/api/v1/*`:

```text
Browser (Single-Page Static HTML / CSS / JavaScript)
    |  GET / , GET /static/app.css , GET /static/app.js
    |  Fetch API + ReadableStream (POST SSE) + AbortController
    v
Existing FastAPI / Uvicorn Server (`atlasrag serve`, 127.0.0.1:<port>)
    |  _LocalSecurityMiddleware (Host + Origin/Referer)
    |  _RequestBodyLimitMiddleware (64 KiB)
    |  require_knowledge_client (X-AtlasRAG-Client: web)
    v
Existing ApplicationServerService (src/atlasrag/server/service.py)
    |  SessionRegistry (web_<hex>) | QuerySupervisor | InvocationEventBus
    v
Existing ApplicationCoordinator & Sole ApplicationComposition
    |  RuntimeOwnershipLock | RuntimeGate | InFlightTaskRegistry | ResourceGuard
    v
Existing Part I / Part II RAG Pipeline
    |  SessionQueryCache -> QueryConstruction -> Hybrid Retrieval + BGE Reranker
    |  -> CorrectiveRouting -> SearXNG Web Evidence -> Answer + Review + Citations
    v
PostgreSQL / Milvus / Redis / Qwen3-Embedding-0.6B / BGE-reranker-v2-m3 / DeepSeek / SearXNG
```

Prohibited architectural deviations:

- No second HTTP server or separate frontend dev server.
- No second `ApplicationComposition`, second model-loading process, duplicate connection pool, or separate cache.
- No browser-to-DeepSeek, browser-to-SearXNG, or browser-to-DB direct connections.
- Per-UID canonical `RuntimeOwnershipLock` (`~/.local/state/atlasrag/runtime.lock`) and `D11-02-AMENDMENT-01` post-release shutdown receipt remain untouched.

---

## 3. Static Asset Serving & Packaging (`D12-01`) `[OWNER_APPROVED_FOR_WP_A]`

### 3.1 Proposed Package Layout

```text
src/atlasrag/server/web/
    __init__.py      # Empty package marker enabling importlib.resources.files("atlasrag.server.web")
    index.html       # Single-page Web Demo shell (no inline <script> or <style>)
    app.css          # Simple responsive CSS layout and status/citation styles
    app.js           # Strict vanilla ES module: session, status polling, SSE parser, safe Markdown/citations
```

### 3.2 Allowlisted Routes & Content Types

Static delivery in `src/atlasrag/server/app.py` (`create_app`) uses an explicit three-entry allowlist loaded via `importlib.resources.files("atlasrag.server.web")`—**never** `StaticFiles(directory=...)`, **never** path-parameter filesystem reads, and **never** mounting `knowledge_directory`:

| Method & Path | Asset Key | Media Type | Security & Cache Headers |
|---|---|---|---|
| `GET /` | `index.html` | `text/html; charset=utf-8` | `CSP` (strict), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` |
| `GET /static/app.css` | `app.css` | `text/css; charset=utf-8` | `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` |
| `GET /static/app.js` | `app.js` | `application/javascript; charset=utf-8` | `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` |

- **No directory listing, path-traversal surface, or local document download endpoint:** Any other path (e.g., `/static/../config.py`, `/static/unknown.js`, `/files/...`) falls through to FastAPI's existing `404` `ApiErrorResponse` JSON handler.
- **No `knowledge_directory` exposure:** Local source documents remain accessible solely to the server runtime via `InfrastructureConfig.knowledge_directory`.

### 3.3 Packaging & Distribution Compatibility

Inspected `pyproject.toml` (`[build-system]` uses `setuptools.build_meta` with `[tool.setuptools.packages.find] where = ["src"]`). Without package-data configuration, `.html`/`.css`/`.js` files are omitted from built wheels.

- **Proposed `pyproject.toml` update (in `WP-A` only, zero new dependencies):**
  ```toml
  [tool.setuptools.package-data]
  "atlasrag.server.web" = ["index.html", "app.css", "app.js"]
  ```
- **Source-tree & installed-package parity:** Loading assets via `importlib.resources.files("atlasrag.server.web").joinpath(name).read_bytes()` at `create_app()` startup works identically whether running from an editable checkout (`uv run atlasrag serve`) or an installed wheel. Missing packaged assets fail fast at `create_app()` initialization. `WP-A` tests must build a real wheel and verify resource loading and HTTP delivery **outside** the source checkout (never relying solely on editable-install path resolution).

### 3.4 Compatibility with Stage 11 Security Middleware

Inspected `src/atlasrag/server/app.py` (`_LocalSecurityMiddleware`, `_RequestBodyLimitMiddleware`) and `src/atlasrag/server/auth.py`:

- `_LocalSecurityMiddleware` checks `validate_host_header(headers.get("host"), allowed_hosts)` on **every** HTTP request, including `GET /` and `GET /static/*`, blocking DNS rebinding (`403 FORBIDDEN`).
- `validate_origin_and_referer` skips `GET` requests (per `_STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}`), allowing normal browser page navigation (`GET /`) and `<link>`/`<script>` asset fetches (`GET /static/*`), while enforcing same-origin `Origin`/`Referer` on all `POST`/`DELETE` API calls.
- Static routes and `/api/v1/health/*` / `/api/v1/status` do **not** require `X-AtlasRAG-Client` (browsers cannot attach custom headers on document navigation or `<script>` tags). All browser-initiated mutating/query `fetch()` calls attach `X-AtlasRAG-Client: web` and use relative same-origin paths (`./api/v1/...`).
- **Response size check:** Static assets (`index.html`, `app.css`, `app.js`) are tiny (`< 64 KiB` combined) and served with explicit `Response(content=..., media_type=..., headers=...)`.

---

## 4. Existing HTTP Contract Integration `[ACCEPTED_CONTRACT]`

Inspected directly from `src/atlasrag/server/app.py`, `src/atlasrag/server/schemas.py`, `src/atlasrag/server/service.py`, `src/atlasrag/server/errors.py`, and `src/atlasrag/domain/results.py`. Stage 12 adds **zero** new fields or endpoints to `/api/v1/*`.

### 4.1 Reused Endpoints

| Endpoint | Browser Usage | Required Headers | Request / Query | Success Response | Relevant Error Statuses |
|---|---|---|---|---|---|
| `POST /api/v1/sessions` | Initial load & `New Session` | `X-AtlasRAG-Client: web`, `Content-Type: application/json` | `{"client_kind": "web"}` | `201` `SessionResponse` | `403`, `422`, `503` (`RESOURCE_EXHAUSTED` / `RUNTIME_SHUTTING_DOWN`) |
| `DELETE /api/v1/sessions/{session_id}` | `New Session` cleanup | `X-AtlasRAG-Client: web` | Path `session_id` | `204 No Content` | `403`, `404` (`SESSION_NOT_FOUND`), `503` |
| `POST /api/v1/query/stream` | Primary browser query path | `X-AtlasRAG-Client: web`, `Content-Type: application/json`, `Accept: text/event-stream` | `QueryRequest` (`<= 64 KiB`) | `200 text/event-stream` (`accepted`, `progress`, `final`, `error`) | Pre-admission JSON: `400`, `403`, `404`, `413`, `422`, `503` |
| `POST /api/v1/query` | Non-streaming JSON API (preserved; optional diagnostic fallback) | `X-AtlasRAG-Client: web`, `Content-Type: application/json` | `QueryRequest` (`<= 64 KiB`) | `200` `QueryResponse` | `400`, `403`, `404`, `413`, `422`, `500`, `502`, `503`, `504` |
| `GET /api/v1/health/live` | Fast reachability probe | Same-origin `Host` | None | `200` `LivenessResponse` | `403` |
| `GET /api/v1/health/ready` | Readiness check | Same-origin `Host` | None | `200` or `503` `ReadinessResponse` | `403` |
| `GET /api/v1/status` | Status bar (`?refresh=false` poll; `?refresh=true` manual click) | Same-origin `Host` | `refresh: bool = false` | `200` `RuntimeStatusResponse` | `403`, `503` (`RUNTIME_SHUTTING_DOWN`) |

### 4.2 Verified Payload Schemas & Examples (From Accepted Source)

**Create Session (`POST /api/v1/sessions`):**

```json
// Request
{"client_kind": "web"}

// 201 Response (SessionResponse)
{
  "session_id": "web_4f9b7c2a1d8e4031b8c6e2f90a12d4e8",
  "client_kind": "web",
  "created_at": "2026-11-30T08:30:00Z",
  "expires_at": "2026-11-30T09:30:00Z"
}
```

**Stream Query (`POST /api/v1/query/stream`):**

- `QueryRequest` (`FrozenModel`, `extra="forbid"`):
  - `session_id`: non-blank `1..128` chars (`web_<32 hex>`)
  - `query`: non-blank Unicode scalar text, `1..8192` chars — **sent verbatim** (no client-side trimming/lowercasing/rewriting so `request_hash` preserves exact raw identity)
  - `filters`: `null` (or omitted) when all UI filter inputs are empty; otherwise `QueryFilters` (`extra="forbid"`) with only non-empty fields from `{file_name, source_type, sheet_name}`, where `source_type` is one of `"PDF" | "DOCX" | "XLSX" | "MD" | "TXT"`.
- Body limit: `65,536` bytes (`64 KiB`) in the default `ServerConfig`; the browser enforces sensible client-side defaults (`<= 8,192` chars and UTF-8 body check against default `64 KiB`) as pre-flight UX only, without presenting browser defaults as authoritative for every possible `ServerConfig` override. The server remains authoritative (`413 PAYLOAD_TOO_LARGE` / `422 INVALID_REQUEST`).

```json
// Request with optional filters
{
  "session_id": "web_4f9b7c2a1d8e4031b8c6e2f90a12d4e8",
  "query": "What is the Helios Gateway telemetry port?",
  "filters": {
    "source_type": "MD"
  }
}
```

**SSE Wire Frames (`200 text/event-stream`):**

```text
event: accepted
data: {"trace_id":"9a1b2c3d4e5f60718293a4b5c6d7e8f9","session_id":"web_4f9b7c2a1d8e4031b8c6e2f90a12d4e8"}

event: progress
data: {"trace_id":"9a1b2c3d4e5f60718293a4b5c6d7e8f9","stage":"DENSE","status":"OK","attempt":1,"degraded":false}

: heartbeat

event: final
data: {"trace_id":"9a1b2c3d4e5f60718293a4b5c6d7e8f9","session_id":"web_4f9b7c2a1d8e4031b8c6e2f90a12d4e8","cache_status":"MISS","elapsed_ms":1420.5,"response":{"answer_text":"Helios Gateway uses telemetry port 9443 [L1].","citations":[{"citation_id":"L1","source_kind":"LOCAL","file_name":"01_helios_overview.md","relative_source_path":"01_helios_overview.md","evidence_type":"TEXT_PARENT","source_anchor":{"page_number":null,"heading":"Telemetry & Ports","sheet_name":null,"cell_range":null}}]}}
```

Allowlisted `progress` `(stage, status)` pairs (`src/atlasrag/server/events.py`):
- `DENSE`: `OK`, `EMPTY`, `UNAVAILABLE`
- `BM25`: `OK`, `EMPTY`, `UNAVAILABLE`
- `FUSION`: `OK`, `EMPTY`
- `RERANKER`: `OK`, `DEGRADED`
- `EVIDENCE`: `OK`
- `SUFFICIENCY`: `SUFFICIENT`, `INSUFFICIENT`, `AMBIGUOUS`, `UNAVAILABLE`
- `ROUTING`: `ANSWER`, `RETRY_LOCAL`, `WEB`
- `ANSWER`: `SUCCESS`, `SAFE_FAILURE`

**Runtime Status (`GET /api/v1/status`):**

```json
{
  "mode": "SERVING",
  "ready": true,
  "knowledge_verified": true,
  "active_queries": 0,
  "dependencies": {
    "postgres": "HEALTHY",
    "milvus": "HEALTHY",
    "redis": "HEALTHY",
    "searxng": "HEALTHY",
    "embedding": "HEALTHY",
    "reranker": "HEALTHY"
  },
  "query_cache": "ACTIVE",
  "pipeline_fingerprint": "<sha256-hex>",
  "runtime_fingerprint": "<sha256-hex>",
  "checked_at": "2026-11-30T08:30:05Z"
}
```

**Pre-Admission HTTP JSON Error (`ApiErrorResponse`) vs Post-Admission SSE Error (`SseErrorEvent`):**

```json
// Pre-admission HTTP JSON error (ApiErrorResponse: includes `details`)
{
  "error_code": "RUNTIME_NOT_READY",
  "message": "Runtime is not ready to serve queries.",
  "trace_id": null,
  "details": []
}
```

```text
// Post-admission SSE terminal error (SseErrorEvent: `error_code`, `message`, `trace_id` only; no `details`)
event: error
data: {"trace_id":"9a1b2c3d4e5f60718293a4b5c6d7e8f9","error_code":"DEPENDENCY_TIMEOUT","message":"Dependency request timed out."}
```

---

## 5. Browser UI Layout, States, and Interaction Flow (`D12-02`) `[OWNER_APPROVED_FOR_WP_A]`

### 5.1 Current-Answer-Oriented Single-Page Structure

The page uses a clean, readable, responsive CSS layout (max-width `1080px`, single-column on narrow viewports, two-column answer + citations split on desktop) with five explicit sections:

1. **Header & Runtime Readiness Bar:**
   - Product badge: `AtlasRAG — Existing RAG Pipeline Demo` (with non-conversational notice: *"Each query runs independently; displayed turns are not sent as chat context."*).
   - Runtime state pill (`Ready`, `Blocked`, `Maintenance`, `Shutting down`, `Disconnected`) mapped strictly from `/api/v1/status` / `/api/v1/health/live` / network reachability.
   - Compact dependency pills (`postgres`, `milvus`, `redis`, `searxng`, `embedding`, `reranker`), `query_cache` (`ACTIVE` / `BYPASSED` / `DISABLED`), `knowledge_verified`, and `active_queries`.
   - Active `session_id` readout (`web_...` or `none`), `New Session` button, and `Refresh Status` button (debounced >= `1.5s`).
2. **Query & Optional Filter Form:**
   - Raw query `<textarea>` (`maxlength` advisory + UTF-8 byte counter against `64 KiB` body limit; preserves exact user whitespace/newlines except preventing blank-only submission).
   - Collapsible `<details>` **Optional QueryFilters**: `file_name` text input, `source_type` `<select>` (`Any`, `MD`, `TXT`, `PDF`, `DOCX`, `XLSX`), `sheet_name` text input, plus `Clear Filters` button.
   - Action row: `Submit Query` (primary) and `Cancel` (secondary, enabled only during an active invocation).
3. **Invocation Progress & State Banner:**
   - Explicit terminal/in-flight state banner (`Idle`, `Query in progress`, `Completed`, `Cancelled`, `Failed`).
   - Authoritative server `trace_id` (populated only after `accepted` or pre-admission error `trace_id`).
   - Chronological list of received SSE stage pills (`accepted`, `DENSE: OK`, `BM25: OK`, `FUSION: OK`, `RERANKER: OK`, `EVIDENCE: OK`, `SUFFICIENCY: ...`, `ROUTING: ...`, `ANSWER: ...`). On cache `HIT`, displays `accepted -> final (cache_status=HIT)` with an explicit note that retrieval/generation stages were skipped by Redis Query Cache.
4. **Reviewed Final Answer & Metadata Strip:**
   - Metadata strip above/below answer: `trace_id`, `session_id`, `cache_status` (`HIT` / `MISS` / `BYPASSED` / `UNKNOWN`), `elapsed_ms`.
   - Clear caption on `MISS`: *"Lookup MISS — executed RAG pipeline (cache write occurs only for eligible local-only answers)."*
   - Safely rendered Markdown body (`FinalResponse.answer_text`) with interactive inline `[L*]` / `[W*]` citation links.
   - **Strict non-completion invariant:** If state is `Cancelled` or `Failed`, the previous answer (if kept visible) or empty answer panel is **never** badged `Completed`; the active invocation shows a clear `Cancelled` / `Failed` status card with safe error code/message.
5. **Citations Panel + Bounded Demo Turn Log:**
   - **Local Citations (`[L*]`):** Card per `FinalLocalCitation` showing `citation_id`, `file_name`, `relative_source_path`, `evidence_type`, and present `source_anchor` fields (`page_number`, `heading`, `sheet_name`, `cell_range`).
   - **Web Citations (`[W*]`):** Card per `FinalWebCitation` showing `citation_id`, `title`, `domain`, and validated `http:`/`https:` link.
   - **Bounded In-Memory Recent Turns Strip (max 8 entries, page-local memory only):** Compact table of `{time, query_preview, trace_id, cache_status, elapsed_ms, outcome}` purely so an evaluator can visually compare `Session A: MISS -> HIT` vs `Session B: MISS -> HIT`. Never persisted across reloads (`sessionStorage`/`localStorage`/DB unused) and never sent in `QueryRequest`.

### 5.2 Complete Runtime & Query UI State Matrix

| Dimension | UI State Label | Trigger / Authoritative Source | Query Submit Allowed? | User Guidance Shown |
|---|---|---|---|---|
| **Runtime** | `Ready` | `/api/v1/status` `mode === "SERVING" && ready === true` | Yes | Normal serving ready (`query_cache` state shown; soft-degraded `redis`/`searxng`/`reranker` noted without blocking). |
| **Runtime** | `Blocked` | `mode === "BLOCKED"` (or `ready === false` with `SERVING` unsafe) | No (disabled; backend also enforces `503`) | `"Runtime is BLOCKED due to unsafe knowledge state. Use CLI 'atlasrag recover' to inspect and recover."` |
| **Runtime** | `Maintenance` | `mode === "DRAINING" || mode === "MAINTENANCE"` | No | `"Runtime is in maintenance/draining mode via CLI. Queries resume automatically when serving returns."` |
| **Runtime** | `Shutting down` | `mode === "SHUTTING_DOWN"` or `503 RUNTIME_SHUTTING_DOWN` | No | `"Server is shutting down. Start 'atlasrag serve' again before querying."` |
| **Runtime** | `Disconnected` | `fetch()` network error / timeout / server unreachable | No (re-enabled when poll reconnects) | `"Disconnected from local AtlasRAG server. Polling for reconnection..."` |
| **Query** | `Query in progress` | `POST /api/v1/query/stream` active (pre-admission or streaming) | Disabled while in-flight (`Cancel` enabled) | Live `trace_id` + received SSE stages; never fabricated. |
| **Query** | `Completed` | SSE `event: final` parsed & validated | Yes (if Runtime `Ready`) | Reviewed answer, citations, `cache_status`, `trace_id`, `elapsed_ms`. |
| **Query** | `Cancelled` | User clicked `Cancel` (`AbortController.abort()`) | Yes (if Runtime `Ready`) | `"Cancelled in browser. Server disconnect supervision is cancelling and settling protected runtime resources."` |
| **Query** | `Failed` | Pre-admission HTTP error (`4xx`/`5xx`), SSE `event: error`, malformed frame, or truncated stream | Yes (if Runtime `Ready`) | Safe `error_code`, safe `message`, `trace_id` (if any), and explicit `Incomplete / Failed` badge. |

---

## 6. SSE Browser Client, Request Ownership & Cancellation (`D12-03`) `[OWNER_APPROVED_FOR_WP_A]`

### 6.1 `Fetch` + `ReadableStream` Transport

Browser `EventSource` supports only `GET` without custom request bodies or `X-AtlasRAG-Client: web` headers. Therefore `app.js` uses `fetch("./api/v1/query/stream", { method: "POST", headers: { "Content-Type": "application/json", "Accept": "text/event-stream", "X-AtlasRAG-Client": "web" }, body, signal: abortController.signal })` and guarantees releasing `reader.releaseLock()` / `reader.cancel()` on every exit path.

### 6.2 Incremental SSE Parser & Strict Event Validation

The parser (`parseSseStream`) maintains explicit bounded state across `reader.read()` chunks:

1. **Incremental UTF-8 decoding:** `const decoder = new TextDecoder("utf-8", { fatal: true });` calling `decoder.decode(chunk, { stream: true })` for every `Uint8Array` chunk and `decoder.decode()` (`stream: false`) on EOF, rejecting invalid UTF-8 sequences cleanly instead of silently corrupting responses.
2. **Newline normalization & chunk/event boundary splitting:**
   - Handles `\r\n`, `\n`, and standalone `\r` consistently, including `\r\n` split across chunk boundaries (chunk `N` ending with `\r` and chunk `N+1` starting with `\n`).
   - Processes line-by-line; accumulates `eventName` and `dataLines[]`; ignores comment lines starting with `:` (such as `: heartbeat`) without resetting `eventName`/`dataLines`; ignores unknown nonessential SSE fields (`id:`, `retry:`, etc.) cleanly; dispatches an event only on a blank line.
   - Supports multiple events in a single chunk and single events split across arbitrarily small chunks (even 1-byte chunks).
3. **Bounded buffers & presentation:**
   - Rejects and aborts stream if a single accumulated SSE line/event buffer exceeds `4,300,000` bytes (`4 MiB` `max_response_bytes` + framing margin).
   - Caps rendered progress timeline entries in DOM/memory at `64` items (matching `ServerConfig.sse_queue_maxsize = 64`), retaining an accurate dropped count if overflow occurs.
4. **Pre-admission vs Post-admission contract separation & validation:**
   - **Pre-admission (`!response.ok` or unexpected `Content-Type`):** If `!response.ok` or `content-type` does not start with `text/event-stream`, read bounded JSON (`ApiErrorResponse`: `{error_code, message, trace_id, details}`), surface safe error fields, and transition to `Failed` (clearing stale in-memory session state on `404 SESSION_NOT_FOUND` without auto-replaying).
   - **Post-admission (`200 text/event-stream`):**
     - **Strict event allowlist:** Only `accepted`, `progress`, `final`, and `error` are accepted; unknown event names or malformed JSON abort cleanly into `Failed`.
     - **Accepted-first & non-duplicate ordering:** `accepted` must arrive first (`{trace_id, session_id}` matching active `session_id`); duplicate `accepted`, `progress` before `accepted`, `progress` after terminal, or duplicate terminal (`final`/`error`) events fail closed.
     - **Invocation & payload validation:** Every `progress` event must match `trace_id` and `ALLOWED_PROGRESS_STATUSES` (`stage`, `status`, integer `attempt >= 1`, boolean `degraded`); `final` must match `trace_id`, `session_id`, `cache_status` in `{HIT, MISS, BYPASSED, UNKNOWN}`, finite non-negative `elapsed_ms`, and valid `FinalResponse` + `citations` shape; `error` (`SseErrorEvent`: `{error_code, message, trace_id}` — no `details`) must match `trace_id` when non-null.
     - **Cache-HIT non-fabrication:** On `HIT`, `accepted -> final` (with zero retrieval/generation progress events) is a valid complete sequence; never synthesize fake stage progress.
     - **Truncated stream:** EOF without a terminal `final` or `error` event transitions explicitly to `Failed` (`STREAM_INTERRUPTED`), never `Completed`.

### 6.3 Request Ownership & Cancellation Semantics (`AbortController`)

- **Invocation generation counter (page-local ownership token):** Every query submission increments a monotonic `invocationSeq` (and every session replacement increments `sessionEpoch`). All async callbacks (`fetch`, `reader.read()`, SSE event dispatch, error handlers, `finally` cleanup, and concurrent `status` polling) verify ownership (`mySeq === currentInvocationSeq` and `myEpoch === currentSessionEpoch`) before mutating UI state.
  - Delayed terminal responses, delayed errors, or late `finally` cleanups from a cancelled or superseded invocation **cannot** overwrite the active query's progress, answer, or session identity.
  - Background health/status polling updates only the runtime status bar and never mutates active query state.
- **Cancellation (`AbortController`):**
  - Clicking `Cancel` increments ownership/marks the invocation cancelled, calls `activeAbortController.abort()`, and transitions UI immediately to `Cancelled`.
  - Closing the HTTP/SSE socket triggers the server's single authoritative `_watch_http_disconnect` + `SseStreamResponse` + `QuerySupervisor` settlement loop (`src/atlasrag/server/app.py` / `service.py`).
  - **Truthful settlement wording:** The browser UI explicitly states *"Cancelled in browser; server-side disconnect supervision is cancelling and settling protected runtime resources (GPU/database work is not confirmed settled at abort time)."*
  - **No automatic replay:** Any cancelled, timed-out, or ambiguously truncated query is never automatically retried or re-submitted by the browser.

---

## 7. Browser Session Lifecycle & Cache Behavior (`D12-04`) `[OWNER_APPROVED_FOR_WP_A]`

### 7.1 Page-Local In-Memory Session Ownership (`OD12-01` Clarification)

- **Approved strategy (`OD12-01`):** Pure **page-local in-memory session ownership** inside `app.js` (zero `sessionStorage`, zero `localStorage`, zero cookies, zero cross-tab sharing).
- **Rationale:** Browsers may clone `sessionStorage` when duplicating tabs or opening a new browsing context with an opener, which would break strict per-page independent server-issued session identity. Page-local JavaScript memory guarantees:
  - Initial document load obtains a fresh server-issued `web_*` session via `POST /api/v1/sessions`.
  - Repeated queries on the same page reuse that `session_id`.
  - Independent tabs and duplicated tabs receive independently issued `web_*` sessions.
  - Reloading the page creates a new session (server-side `session_ttl_seconds` and `max_sessions` pruning remain authoritative; the UI does **not** rely on browser `unload` handlers to delete closed-tab sessions).
  - Zero answer transcripts, queries, or citations are persisted across reloads.

### 7.2 Serialized Lifecycle Transitions

Session creation and replacement are serialized via an internal promise queue/epoch guard so concurrent initialization or rapid `New Session` clicks cannot produce duplicate or stale session state:

1. **Initial Session Creation:** On page load, probe `/api/v1/status` (or `/health/live`); if reachable and not `SHUTTING_DOWN`, acquire a server-issued `web_*` `session_id` via serialized `ensureSession()`.
2. **Repeated Query Reuse:** Subsequent queries on the same page reuse the active `web_*` `session_id`, sending the raw query string unmodified so `SessionQueryCache` keys (`atlasrag:query:{session_id}:{runtime_fingerprint}:{request_hash}`) match on exact `(query, filters)` repeats.
3. **`New Session` Action:**
   - Cancel any active browser invocation via `abortController.abort()` and advance the invocation ownership counter.
   - Best-effort `DELETE /api/v1/sessions/{old_session_id}` (ignoring `404` if already expired/restarted; `DELETE` closes the session in `SessionRegistry` without touching Redis).
   - Request `POST /api/v1/sessions` for a fresh `web_*` `session_id` under the serialized session lock, update the page-local memory state, and reset current invocation presentation.
4. **Session Expiration (`404 SESSION_NOT_FOUND`) & Server Restart:**
   - Server restarts wipe process-local `SessionRegistry`, and idle TTL (`3600s` default) expires old sessions.
   - When `POST /api/v1/query/stream` returns `404 SESSION_NOT_FOUND`, `app.js` clears the invalidated in-memory `session_id`, surfaces the failure clearly in `Failed` state, and acquires a fresh `web_*` session for a **subsequent** user submission—never silently replaying the failed query.

### 7.3 Expected Redis Cache Demonstration & Eligibility Distinction

```text
Session A + exact Query Q (local-only, eligible) -> cache_status: "MISS" (stored in Redis)
Session A + exact Query Q (local-only, eligible) -> cache_status: "HIT"  (0 LLM/GPU calls)

Session B + exact Query Q (local-only, eligible) -> cache_status: "MISS" (isolated namespace)
Session B + exact Query Q (local-only, eligible) -> cache_status: "HIT"  (0 LLM/GPU calls)
```

As verified in `src/atlasrag/services/cache/session.py` and `policy.py`:
- `cache_status` on `QueryResponse` reports **lookup outcome only**.
- Responses with `web_invoked=True` (`WEB_INVOKED`), `SAFE_FAILURE`, `DEGRADED_SUCCESS`, `NO_CITATIONS`, time-sensitive keywords (`today`, `latest`, `2026`, `今天`, etc.), or oversized entries (`> 262,144` bytes) are intentionally **not cached** by `QueryCachePolicy` and therefore report `MISS` (or `BYPASSED` for time-sensitive/Redis-down) on repeat. The UI explains this clearly without altering Redis keys, TTLs, `CacheFreshnessBarrier`, or Lua write fencing.

---

## 8. Safe Answer & Citation Rendering + CSP (`D12-05`) `[OWNER_APPROVED_FOR_WP_A]`

### 8.1 Zero-`innerHTML` Minimal Safe Markdown Renderer

All rendering in `app.js` builds DOM nodes strictly via `document.createElement(...)`, `document.createTextNode(...)`, and `el.textContent = ...`. `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval`, and `new Function` are strictly prohibited.

Supported constructs in `FinalResponse.answer_text`:

- **Blocks:**
  - Fenced code blocks (` ```lang ... ``` `) -> `<pre><code>` (text-only content; optional safe alphanumeric language class).
  - Headings (`# ` .. `###### `) -> `<h2>` .. `<h6>` (scaled safely inside the answer card).
  - Unordered lists (`- ` / `* `) -> `<ul><li>...</li></ul>`.
  - Ordered lists (`1. `) -> `<ol><li>...</li></ol>`.
  - Paragraphs -> `<p>...</p>`.
- **Inline (via safe single-pass scanner on text segments):**
  - Inline code (`` `code` ``) -> `<code>`.
  - Bold (`**text**`) -> `<strong>`, Italic (`*text*`) -> `<em>`.
  - Citation markers (`[L1]`, `[W1]`, etc.): converted to an in-page citation jump link (`<a href="#cite-L1" class="cite-chip">`) **only if** `citation_id` exists in `response.citations`; unrecognized markers like `[L99]` render as plain text.
- **Untrusted data treatment:** Any raw HTML (`<script>`, `<img onerror=...>`, `<svg>`, `<iframe>`), Markdown link injection (`[click](javascript:alert(1))` — raw Markdown links in `answer_text` are NOT converted into clickable `<a>` tags, rendering safely as literal text so only verified `FinalWebCitation` objects produce external links!), or control characters render as inert visible text.

### 8.2 Local & Web Citation Rendering

- **Local citations (`source_kind === "LOCAL"`):**
  - Render `citation_id`, `file_name`, `relative_source_path`, `evidence_type`, and non-null `source_anchor` properties (`Page <n>`, `Heading: <h>`, `Sheet: <s>`, `Range: <r>`).
  - Missing `source_anchor` fields are omitted (never fabricated).
  - **Never** generate `file://` hyperlinks.
- **Web citations (`source_kind === "WEB"`):**
  - Render `citation_id`, `title`, and `domain` via `textContent`.
  - Validate `citation.url` via `new URL(citation.url)`: render an `<a target="_blank" rel="noopener noreferrer">` link **only** when `(parsed.protocol === "http:" || parsed.protocol === "https:") && !parsed.username && !parsed.password`. Reject `javascript:`, `data:`, `vbscript:`, `file:`, `blob:`, userinfo-bearing URLs, and unparseable strings (rendering inert text + `[unsafe URL blocked]`).

### 8.3 Minimal Content Security Policy & Security Headers

Served on `GET /` (and `X-Content-Type-Options` / `Cache-Control` / `Referrer-Policy` on all static routes):

```text
Content-Security-Policy: default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'none'; font-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
X-Content-Type-Options: nosniff
Referrer-Policy: no-referrer
Cache-Control: no-store
```

---

## 9. Control Plane Security & Bounded Health Polling (`D12-06`) `[ACCEPTED_CONTRACT + OWNER_APPROVED_FOR_WP_A]`

- **Zero Control-Plane Exposure (`[ACCEPTED_CONTRACT]`):** Browser code has no access to `~/.local/state/atlasrag/control.token`, `server.json`, DeepSeek keys, database DSNs/passwords, process IDs, or Redis internal keys. No UI controls or JS calls exist for `/api/v1/control/sync`, `/recover`, `/shutdown`, or `/operations/*`.
- **Bounded Health Polling (`[OWNER_APPROVED_FOR_WP_A]`):**
  - Poll `GET /api/v1/status` (defaults to `refresh=false` -> server-side `HealthRegistry.refresh_if_stale()`) every `5,000 ms` using `setTimeout` chained **after** the previous poll settles (zero overlapping polls, `3,000 ms` `AbortSignal.timeout`).
  - Handle the full `RuntimeMode` vocabulary (`STARTING`, `SERVING`, `DRAINING`, `MAINTENANCE`, `BLOCKED`, `SHUTTING_DOWN`) and never equate `mode === "SERVING"` alone with `ready === true`.
  - Pause polling when `document.visibilityState === "hidden"`, and trigger one immediate bounded poll when returning to `"visible"` or after a query finishes/fails.
  - Manual `Refresh Status` button calls `GET /api/v1/status?refresh=true` with a `1.5s` client-side cooldown matching `ServerConfig.min_manual_refresh_interval_seconds = 1.0`.
  - Never executes paid DeepSeek probes.

---

## 10. Mandatory Real RAG Acceptance Design (`ADR-002`, `D11-12`)

Fake-model transport tests alone cannot satisfy Stage 12 acceptance. Below is the complete real-execution plan (`WP-B`), strictly gated on separate explicit owner approval.

### 10.1 Read-Only Environment Preflight Findings & Checklist

Inspected read-only at design time (`2026-11-30`):

| Check Item | Observed State at Design Time | WP-B Pre-Execution Requirement |
|---|---|---|
| GPU Hardware | `NVIDIA GeForce RTX 3070 Laptop GPU`, `8,192 MiB` total, `3,422 MiB` used, **`4,599 MiB` free** | Verify `>= 3,500 MiB` free VRAM before starting `atlasrag serve`; close extra GPU apps if tight. |
| System RAM (WSL2) | `7.6 GiB` total (`4.4 GiB` available, `2.0 GiB` swap) | Verify `>= 3.5 GiB` available WSL2 RAM + check Docker container memory usage. |
| Python / `.venv` | Python `3.11.16`; `fastapi`/`uvicorn` present; **`torch`/`transformers`/`huggingface_hub` = `False`** | Owner must authorize `uv sync --frozen --group indexing-embedding` before WP-B startup. |
| HuggingFace Local Cache | `~/.cache/huggingface/hub/` lacks `Qwen/Qwen3-Embedding-0.6B` (`97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3`) and `BAAI/bge-reranker-v2-m3` (`953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`) | `ApplicationComposition.start()` passes `allow_download=False`! Must pre-download exact pinned revisions once with `allow_download=True` before `atlasrag serve`. |
| Docker Infrastructure | `deploy/local/compose.yaml` defines `postgres:17.8-alpine`, `redis:8.2.10-alpine`, `etcd:v3.5.25`, `minio`, `milvusdb/milvus:v2.6.20`, `searxng:2026.9.25-12f8b6515` | Preflight verifies running isolated/local containers & SearXNG JSON reachability (`format=json` enabled in `deploy/local/searxng/settings.yml`). |
| DeepSeek Credentials & Model | `ModelConfig` requires `query_model_id` & `generation_model_id`; Stage 9 pilot used `deepseek-flash` | Owner confirms `DEEPSEEK_MODEL_ID` (e.g., `deepseek-flash`) and supplies `DEEPSEEK_API_KEY` via local env (never logged or committed). |

### 10.2 Inspected Production Provider & Model Configuration

Verified directly from `src/atlasrag/providers/embedding/qwen.py`, `src/atlasrag/providers/reranker/bge.py`, `src/atlasrag/runtime/composition.py`, and `src/atlasrag/runtime/production.py`:

- **Embedding (`QwenEmbeddingProvider`):** `QWEN_MODEL_ID = "Qwen/Qwen3-Embedding-0.6B"`, `QWEN_REVISION = "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3"`, `QWEN_DIMENSION = 1024`, `model_device = "cuda"` (or `"cuda:0"`), `FP16`.
- **Reranker (`BgeRerankerProvider`):** `BGE_RERANKER_MODEL_ID = "BAAI/bge-reranker-v2-m3"`, `BGE_RERANKER_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"`, `model_device = "cuda"` (or `"cuda:0"`), `FP16`.
- **Retrieval & Sufficiency (`LocalEvidenceProfile` / `DeterministicSufficiencyProfile`):** `dense_top_k=20`, `bm25_top_k=20`, `rrf_k=60`, `max_rerank_candidates=20`, `max_evidence=5`, `sufficient_rerank_score=0.5`, `ambiguous_rerank_score=0.2`.
- **Web Evidence (`WebEvidenceProfile` + `answer.web_evidence_strategy`):** Proposed `"sanitized-content"` (`DirectWebEvidenceStrategy`, `top_k=5`, `fetch_timeout_seconds=5.0`, `total_content_chars=12000`) -> **0** extra DeepSeek summarization calls.
- **Query Rewrite & Generation (`DeepSeekQueryRewriteProvider` + `DeepSeekGenerationProvider`):** `temperature=0.0`, `response_format={"type":"json_object"}`, rewrite `max_tokens=256` (`max_retries=1`), generation `max_tokens=1024` (`max_retries=2`), `AnswerProfile(max_regenerations=1)`.

### 10.3 Proposed Bounded Demonstration Corpus (`OD12-02: FIXTURE_CONCEPT_ACCEPTED / REAL_EXECUTION_DEFERRED`)

Four tiny synthetic, non-sensitive English technical-manual documents (`< 2 KiB` each, `< 5 KiB` total) using native `MarkdownParser` (`.md`) and `TextParser` (`.txt`):

- **Why native `.md` / `.txt` instead of PDF/DOCX/XLSX:**
  1. Parsed deterministically by `MarkdownParser` and `TextParser` with zero MinerU/Docling startup latency or GPU VRAM overhead (`4,599 MiB` free VRAM must accommodate Qwen + BGE cleanly).
  2. `MarkdownParser` natively emits `SourceAnchor(heading=...)`, `ElementType.HEADING`, `ElementType.LIST`, `ElementType.PARAGRAPH`, and `ElementType.TABLE` (`EvidenceType.TABLE` + `TEXT_PARENT`), while `TextParser` covers `SourceType.TXT` for `QueryFilters` validation.
  3. Stage 3 and Stage 9 already validated MinerU/Docling PDF ingestion; Stage 14 retains real MinerU subprocess cancellation settlement.

**Proposed Fixture Manifest (Exact SHA-256 & byte sizes recorded at WP-B fixture creation before ingestion):**

| File Identity (`relative_source_path`) | `SourceType` | Planned Size (Est.) | Planned SHA-256 | Intended Factual Content & Structure | Expected Evidence Location / `SourceAnchor` |
|---|---|---|---|---|---|
| `01_helios_overview.md` | `MD` | ~650 B | `TBD_AT_WPB_CREATION` | **Helios Gateway v2.4**: Section `# Architecture` (warmup `18 seconds`, coordinator node `helios-core-01`), Section `## Telemetry & Ports` + Markdown table (`Port 9443` gRPC telemetry, `Port 8443` health probe, maintenance window `Sunday 02:00 UTC`). | `TEXT_PARENT` + `TABLE`; `SourceAnchor(heading="Telemetry & Ports")` |
| `02_helios_cache_policy.md` | `MD` | ~520 B | `TBD_AT_WPB_CREATION` | **Helios Edge Cache Policy**: Section `# Cache Parameters` (default TTL `450 seconds`, max object size `256 KiB`), Section `## Bypass Rules` (header `X-Helios-Bypass: 1` skips read/write). | `TEXT_PARENT`; `SourceAnchor(heading="Cache Parameters")` / `Bypass Rules` |
| `03_aurora_scheduler_notes.txt` | `TXT` | ~420 B | `TBD_AT_WPB_CREATION` | **Aurora Batch Scheduler Notes**: Plain text paragraphs specifying heartbeat interval `12 seconds`, max retry backoff `90 seconds`, escalation alias `ops-aurora-oncall`, and dependency on Helios Gateway telemetry port `9443`. | `TEXT_PARENT`; `source_anchor=None` (testing anchor-free `.txt` rendering!) |
| `04_borealis_storage.md` | `MD` | ~420 B | `TBD_AT_WPB_CREATION` | **Borealis Snapshot Store**: Section `# Retention & Integrity` (retention `14 days`, checksum `BLAKE3-256`, compression `zstd-level-3`). Distractor + `file_name` filter target. | `TEXT_PARENT`; `SourceAnchor(heading="Retention & Integrity")` |

**Isolation & Teardown Policy:**

- **Never** ingest into production KB or modify Stage 9 artifacts (`12/12` preserved).
- Host the 4 files in a dedicated temporary Stage 12 demo KB directory (e.g. `/tmp/atlasrag-stage12-demo-kb`) pointed to by an isolated Stage 12 runtime config (`stage12_isolation` / dedicated Compose project & ports or isolated DB/Milvus collection/Redis DB, matching `scripts/stage10_isolation.py` non-interference guarantees so `deploy/local/.env` dev data is untouched).
- Ingest solely through existing supported paths (`atlasrag serve` startup reconciliation + `atlasrag sync`), never bypassing `IndexSyncApplication`.
- Tear down isolated containers/volumes and temp KB directory cleanly after capturing WP-B evidence.

### 10.4 Real-Execution Acceptance Scenario Matrix

| Scenario | Browser Action & Input | Expected Pipeline Path | Expected Browser Result & Evidence |
|---|---|---|---|
| **A1 — Local RAG (Filtered)** | Session A: submit `"What is the Helios Gateway telemetry port and maintenance window?"` with `filters={"source_type": "MD", "file_name": "01_helios_overview.md"}`. | `MISS` -> Query Rewrite -> Hybrid Dense (Qwen) + BM25 + BGE Reranker -> `SUFFICIENT` -> `ANSWER` -> DeepSeek -> Review + Resolver | Answer states `9443` and `Sunday 02:00 UTC`; `[L1]` cites `01_helios_overview.md` with `heading="Telemetry & Ports"`; SSE `accepted -> progress -> final`. Preserves `QueryFilters` and `CorrectiveRoutingService` soft-fallback semantics (`file_name` is a retrieval filter, never a hard-authorization constraint). |
| **A2 — Local RAG (Multi-Doc)** | Session A: submit `"Which telemetry port does Aurora Batch Scheduler depend on, and what are Aurora's heartbeat interval and Helios Gateway's warmup time?"` (`filters=null`). | `MISS` -> Hybrid retrieval across `01_helios_overview.md` + `03_aurora_scheduler_notes.txt` -> BGE -> DeepSeek | Synthesizes `9443`, `12 seconds`, and `18 seconds` with distinct `[L1]`, `[L2]` citations across both `.md` and `.txt` files. |
| **B — Redis Cache & Isolation** | 1) Session A repeats exact A1 query (`Q1`); 2) Click `New Session` (`Session B`); 3) Session B submits exact `Q1`; 4) Session B repeats exact `Q1`. | 1) `HIT` (0 LLM/GPU calls); 2) `DELETE A` + `POST` B; 3) `MISS`; 4) `HIT` (0 LLM/GPU calls) | `Session A: MISS -> HIT`, `Session B: MISS -> HIT`; distinct `trace_id`s on every response; SSE on `HIT` shows `accepted -> final` without fabricated retrieval stages; Redis key verified. |
| **C — Web Fallback** | Session B: submit non-sensitive out-of-KB query `"What HTTP status code number is defined for Too Many Requests in RFC 6585?"` (`filters=null`). | `MISS` -> Local retrieval (`INSUFFICIENT`) -> `ROUTING: WEB` -> `SearXNG` + `SafeHttpFetcher` + `DirectWebEvidenceStrategy` -> DeepSeek | Answer states `429` with valid `[W*]` Web citation(s) (`title`, `domain`, `https://` link); `cache_status="MISS"` (ineligible due to `WEB_INVOKED`; not cached). |
| **D — Browser Safety & Cancellation** | **D1 (Offline):** Render adversarial payload (`<script>`, `<img onerror>`, `[x](javascript:alert(1))`, unsafe Web citation URL `javascript:alert(1)`). **D2 (Real Browser):** Submit query, click `Cancel` mid-stream, then submit a fresh valid query. | D1 offline mock; D2 `AbortController.abort()` -> TCP close -> server `DisconnectMonitor` + `QuerySupervisor` settlement | D1 renders raw text safely with 0 script execution & blocked unsafe URL; D2 shows `Cancelled` + non-settled notice (`active_queries` returns to `0`), subsequent query succeeds cleanly. |
| **E — Operational Readiness** | Start `atlasrag serve`, inspect UI status bar (`SERVING`, `ready=true`, `query_cache="ACTIVE"`), run CLI `atlasrag sync` after adding/updating fixture, run `atlasrag stop`. | Standard Stage 11 lifecycle + CLI-only maintenance | Health/readiness accurate in UI; CLI `sync` succeeds `SAFE_TO_SERVE`; `atlasrag stop` verifies post-release `CLEAN_SHUTDOWN` receipt (`exit 0`). |

---

## 11. Proposed Real API Budget & Authorization Gate `[PROPOSED_DECISION — PAID_EXECUTION_NOT_AUTHORIZED]`

> **Authorization Gate:** Paid DeepSeek execution is **`NOT_AUTHORIZED`** during this design phase. Zero paid API calls, canary calls, or GPU model loads may run until the owner explicitly approves the exact model ID, fixture corpus, scenario matrix, and spending cap below.

### 11.1 Complete Enumeration of Potential Paid Provider Calls

Inspected `src/atlasrag/runtime/production.py` (`build_default_business`) and `src/atlasrag/providers/generation/deepseek.py`:

| Pipeline Stage | Provider / Implementation | Normal Calls per Cache-MISS Query | Worst-Case Bounded HTTP Calls per Cache-MISS Query | Token Bounds |
|---|---|---|---|---|
| **Query Construction** | `DeepSeekQueryRewriteProvider` (`model_id=config.models.query_model_id`) | `1` | `3` `QueryConstructionService` attempts x `(1 + max_retries=1)` = `6` | `max_tokens=256` output; ~150–250 prompt tokens |
| **Local Sufficiency** | `DeterministicEvidenceSufficiency` | `0` | `0` | N/A (local score/rule) |
| **Corrective Retry (`RETRY_LOCAL`)** | `CorrectiveRoutingService` | `0` | `0` (`construct_query` is NOT re-run) | N/A |
| **Web Evidence Summary** | `DirectWebEvidenceStrategy` (`web_evidence_strategy="sanitized-content"`) | **`0`** | **`0`** (`DeepSeekSummaryProvider` NOT constructed unless `"summary"`) | N/A |
| **Final Answer + Review Regen** | `DeepSeekGenerationProvider` (`model_id=config.models.generation_model_id`) | `1` | `(1 + max_regenerations=1)` x `(1 + max_retries=2)` = `6` | `max_tokens=1024` output; ~600–2500 prompt tokens |
| **Cache HIT** | `SessionQueryCache` | **`0`** | **`0`** | N/A |

### 11.2 Proposed Execution Budget & Caps

- **Confirmed Model Configuration Requirement:** Owner must confirm `DEEPSEEK_MODEL_ID` (recommended: `deepseek-flash` matching Stage 9 pilot `stage-09-pilot-run`, with `answer.web_evidence_strategy = "sanitized-content"`).
- **Registered Queries & Scenario-Count Resolution Requirement (`WP-B`):**
  - The current design lists `6` core acceptance queries (`A1` MISS, `A2` MISS, `B-A` HIT, `B-B1` MISS, `B-B2` HIT, `C` Web MISS) plus `1` cancellation exercise (`D2`, `0–2` calls depending on abort timing) and `1` recovery slot (`8` total max submissions). Before `WP-B` real-execution authorization, `WP-B` planning must freeze the exact registered submission sequence (reconciling `6` vs `7` vs `8` submissions cleanly) and implement pre-request call admission without modifying production provider contracts during `WP-A`.
  - Nominal estimate: `4–5` LLM-invoking misses -> `8–10` nominal DeepSeek HTTP calls (~8,000–14,000 combined tokens).
- **Proposed Stopping Thresholds (Non-Authoritative Proposals — `OD12-03: DEFERRED`):**
  - Proposed maximum registered browser submissions: **8** (exact registered list to be frozen in `WP-B` planning).
  - Proposed DeepSeek HTTP admission limit (including retries/regenerations): **24 calls**.
  - Proposed combined input + output token stopping threshold: **40,000 tokens**.
  - Pricing reference: Historical repo record `https://api-docs.deepseek.com/quick_start/pricing` (fetched `2026-11-20` in `docs/stages/stage-09-pilot-preflight.md`: `deepseek-flash` peak cache-miss input `$0.30 / 1M`, output `$1.20 / 1M`; verify current pricing at `WP-B` authorization).
  - **Nominal estimated cost** (at Stage 9 `deepseek-flash` rates): **~$0.006 USD** (`< $0.02 USD` even with `D2`).
  - **Proposed estimated-cost stopping threshold:** **`$0.10 USD`** (client-side stopping threshold only).
- **Valid Paid-Execution Plan Requirements (`WP-B` Planning Gate):**
  - A valid `WP-B` paid-execution plan must specify: (1) an exact frozen registered submission sequence, (2) pre-request call admission before every provider HTTP attempt, (3) accounting for **all** actual provider HTTP attempts (including query rewrite retries, answer regenerations, and transient HTTP retries), (4) truthful handling when `usage` is missing or partial (flagging `USAGE_UNKNOWN` and stopping before further dispatches rather than claiming `byte-length/3` as a guaranteed token upper bound), and (5) explicit treatment of any possible token or cost overshoot (noting that client stopping thresholds cannot guarantee an absolute provider bill once an in-flight HTTP request is dispatched).
- **Stop Conditions & Failure Policy:**
  - Abort immediately on `401/403` (`ConfigurationError`), `402`/billing failure, reaching the pre-request admission cap, or hitting the token/estimated-cost stopping threshold.
  - Never silently rerun failed paid queries or add unapproved paid smoke tests, and never modify production providers to implement budget accounting during `WP-A`.

---

## 12. Basic Hardware & Runtime Observation Plan (`D12-07`) `[PROPOSED_DECISION — AWAITING_OWNER_APPROVAL]`

During `WP-B`, record a compact JSON/Markdown observation log (`stage12_runtime_observations.json` + summary in closeout report) capturing:

1. **Model & Configuration Identity:** `embedding_model_id` + revision, `reranker_model_id` + revision, `query_model_id`, `generation_model_id`, `web_evidence_strategy`, `pipeline_fingerprint`, `runtime_fingerprint`.
2. **CUDA & Memory Snapshot:** `torch.cuda.is_available()`, GPU name, `nvidia-smi` VRAM (`total`, `used` pre-init, `used` post-init, `used` during query), and WSL2 system RAM (`free -m` pre-init and during demo).
3. **Timing & Cache Observations:** `atlasrag serve` startup duration, per-scenario `elapsed_ms` (Local MISS vs Redis HIT vs Web fallback), `cache_status`, and distinct `trace_id`s.
4. **Provider Accounting:** Actual DeepSeek request counts (`rewrite` vs `generate`) and reported `prompt_tokens`/`completion_tokens`/`total_tokens`.
5. **Lifecycle & Shutdown:** `/api/v1/status` dependency states during serving and verified `shutdown-<server_instance_id>.json` (`CLEAN_SHUTDOWN`) on `atlasrag stop`.

Explicit boundary: Stage 12 does **not** run multi-session GPU VRAM/OOM stress testing or concurrency throughput claims (deferred to Stage 14).

---

## 13. Browser & Automated Verification Strategy (`D12-08`) `[OWNER_APPROVED_FOR_WP_A]`

### 13.1 Offline Deterministic Tests (`tests/stage12/`, part of `make verify`)

1. **Static Asset & Packaging Security Tests (`test_web_assets_and_security.py`):**
   - `GET /`, `GET /static/app.css`, `GET /static/app.js` return `200`, exact media types, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and strict `Content-Security-Policy` on `GET /`.
   - Path traversal (`/static/../app.py`), unknown static paths, and `knowledge_directory` filenames return `404` JSON.
   - `_LocalSecurityMiddleware` rejects invalid `Host` (`403`) on `GET /` and `GET /static/*`, and rejects cross-origin `Origin` on `POST /api/v1/sessions` / `POST /api/v1/query/stream`.
   - **Installed-wheel verification:** Builds an actual wheel from the repository and verifies in an isolated non-repo directory (`outside source checkout`) that `atlasrag.server.web` resources load via `importlib.resources` and serve `200` over `create_app()`.
   - `index.html` contains zero inline `<script>`/`<style>`/`on*=` attributes; `app.js` contains zero `innerHTML`/`outerHTML`/`insertAdjacentHTML`/`eval`/`control.token` references.
   - `scripts/check_import_boundaries.py` passes (`make architecture-check`).
2. **JS Client Unit Tests (`tests/stage12/web_client.test.mjs` — zero npm packages, Node `v22.22.2` built-in `node:test`):**
   - Incremental SSE parser: multi-byte UTF-8 split across chunks, invalid UTF-8 rejection, event boundaries split across chunks, multiple events in one chunk, `\r\n` / `\n` / `\r` (including split `\r`+`\n`), `: heartbeat` comments, unknown nonessential SSE fields, `accepted`-first enforcement, trace/session consistency, duplicate `accepted`/terminal rejection, progress-after-terminal rejection, `elapsed_ms` finite non-negative validation, `ApiErrorResponse` vs `SseErrorEvent` handling, cache-`HIT` non-fabrication, malformed JSON & truncated stream failures, bounded buffer limits.
   - Request ownership & session serialization: invocation generation counter discarding delayed callbacks after cancel + immediate resubmit or `New Session`, serialized session initialization/replacement, `AbortController` cancel state wording, no auto-replay on failure/cancel.
   - Safe Markdown & Citation renderer: raw `<script>` / `<img onerror>` / `<iframe>` rendered via `textContent`, `[L1]`/`[W1]` matched only against current `citations`, arbitrary Markdown URLs never turned into clickable links, `javascript:` / `data:` / userinfo URLs blocked, missing `source_anchor` fields not fabricated, zero `file://` links, exact raw query preservation, optional `QueryFilters` serialization.

### 13.2 Real-Browser & Isolated Infrastructure Verification

- **Real-Browser Offline E2E (`tests/stage12/test_web_browser_e2e.py` — `OD12-04: APPROVED_OPTION_A`):**
  - Uses pinned `playwright==1.60.0` (matching cached `chromium-1223` / `chromium_headless_shell-1223`, `Google Chrome for Testing 148.0.7778.96`) in an ephemeral/test-only environment without modifying `pyproject.toml` or `uv.lock`.
  - Runs against live `atlasrag serve` / Uvicorn loopback transport with offline business substitutes, exercising real DOM rendering, Fetch `ReadableStream` SSE parsing, page-local in-memory session isolation across ordinary tabs, duplicated tabs, and page reloads, cancel + immediate resubmit/New Session ownership races, adversarial XSS & unsafe URL fixtures, bounded visible-tab polling & manual refresh cooldown, and screenshot/DOM/console capture (`0` CSP/JS errors). Mandatory browser evidence is executed and never waived via optional skips.
- **Real-Infra Integration (`tests/integration/test_stage12_web_demo_e2e.py`):** Reuses `scripts/stage10_isolation.py` isolation against real PostgreSQL, Milvus, and Redis with deterministic offline model substitutes, verifying `GET /` + `/static/*` + `/api/v1/*`, `Session A (MISS -> HIT)`, `Session B (MISS -> HIT)`, distinct `trace_id`s, `0` extra generation calls on `HIT`, truthful browser `cache_status`, and complete teardown (`remaining=0`).
- **Owner-Authorized Bounded Real-Model E2E (`WP-B` — `NOT_AUTHORIZED`):** Executes Scenarios A–E against real Qwen + BGE + DeepSeek + SearXNG + PG + Milvus + Redis only after separate `WP-B` authorization.
- **Preserved Regression Gates:** `make verify`, `make architecture-check`, `make test-stage11`, `make test-stage10`, Stage 8 cache regressions, and `12/12` Stage 9 artifact integrity remain mandatory.

---

## 14. Owner Decision Closure (`OD12-01`..`OD12-04`)

| Decision ID | Disposition | Summary |
|---|---|---|
| `OD12-01` | **`APPROVED_WITH_CLARIFICATION`** | Approved static HTML/CSS/JS under `src/atlasrag/server/web/`, explicit 3-route static allowlist, `importlib.resources`, setuptools `package-data`, and zero new production dependencies. **Clarification:** replaced `sessionStorage` with **page-local in-memory session ownership** so duplicated tabs/openers never inherit another page's session ID and reloads obtain a fresh session without `unload` handler reliance. |
| `OD12-02` | **`FIXTURE_CONCEPT_ACCEPTED / REAL_EXECUTION_DEFERRED`** | 4-file synthetic `.md`/`.txt` fixture concept accepted; exact contents, SHA-256 hashes, registered queries, and real ingestion remain gated on `WP-B`. `WP-A` uses temporary synthetic offline/fake-model fixtures only. |
| `OD12-03` | **`DEFERRED`** | Proposed `deepseek-flash`, `sanitized-content` strategy, HF model staging, and stopping thresholds (`$0.10 USD`, `24` HTTP calls, `40,000` tokens, `8` submissions) remain unapproved proposals; zero paid calls or production budget-accounting changes in `WP-A`. |
| `OD12-04` | **`APPROVED_OPTION_A`** | Test-only vanilla JS (`node --test`, `Node v22.22.2`) + ephemeral pinned `playwright==1.60.0` against cached Chromium `1223` (`148.0.7778.96`) with zero changes to `pyproject.toml` dependencies or `uv.lock`; mandatory browser evidence required and never waived. |

---

## 15. Explicit Stage 13 & Stage 14 Deferrals `[ACCEPTED_CONTRACT]`

- **Stage 13 — Domain-Aware RAG MCP Server (`DEFERRED`):**
  - `search_domain_docs`, `search_external_evidence`, `atlasrag_ask` / `search` / `list_sources` / `status`, independently verified authorization context, domain & security-level hard pre-filtering, canonical evidence validation, structured evidence responses, permission-aware Evidence Cache, authoritative domain freshness & Domain Epochs, and Web+MCP session isolation. Zero preliminary MCP metadata migrations, cache classes, tool schemas, or ACL changes are permitted in Stage 12.
- **Stage 14 — Deployment & Final Integration (`NOT_STARTED`):**
  - Coordinated backup/restore (`§90–91`), final deployment validation, full RTX 3070 8GB VRAM/OOM stress testing, real MinerU subprocess cancellation settlement, dual Web+MCP concurrency/isolation, transferred Stage 9 mandatory obligations `S9-17` and `S9-21`, and Final Part IV Acceptance (`§94`).
- **Stage 9 Preserved Deferrals (`APPROVED_DEFERRED`):**
  - `S9-08`, `S9-19`, `S9-20`, and `S9-22` remain `APPROVED_DEFERRED` under their existing Stage 9 disposition.
