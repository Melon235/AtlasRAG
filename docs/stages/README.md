# Stage workflow

AtlasRAG is implemented as a sequence of explicitly scoped stages. Each stage:

1. starts from the repository's default branch on a dedicated `stage/*` branch;
2. follows the Architecture Manual and changes only its declared scope;
3. adds tests and an evidence-bearing stage report;
4. runs the stable repository verification gate;
5. is committed and published without force-pushing; and
6. is reviewed independently before any merge into the default branch.

Local implementation does not make a stage complete. Completion additionally
requires its report, commit, successful GitHub publication, and—when available—a
green remote CI result.

## Current stage & Part IV roadmap

- **Accepted `main` Baseline:** `d2b7e8cb6f0edd3cff032f1cca599773a5d4ed84` (`PR #11`, `PR #12`, and `PR #13` **MERGED**)
- **Part IV Architecture Authority:** [AtlasRAG_Complete_Final_Architecture_Design_Manual.md](../architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md), [ADR-001-part-iv-web-mcp-architecture.md](../architecture/ADR-001-part-iv-web-mcp-architecture.md), [ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md](../architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md), and [ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md](../architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)
- **Stage 10 Closeout & Acceptance Records:**
  - [stage-10-part-iv-application-runtime.md](stage-10-part-iv-application-runtime.md)
  - [stage-10a-completion.md](stage-10a-completion.md)
  - [stage-10a-verification-ledger.md](stage-10a-verification-ledger.md)
  - [stage-10b-completion.md](stage-10b-completion.md)
  - [stage-10-acceptance.md](stage-10-acceptance.md)
  - [stage-10-review/STAGE_10_C3_R1_REVIEW.md](stage-10-review/STAGE_10_C3_R1_REVIEW.md)
  - [stage-10-review/REVIEW_SUMMARY.md](stage-10-review/REVIEW_SUMMARY.md)
  - [stage-10-closeout/CLOSEOUT_REPORT.md](stage-10-closeout/CLOSEOUT_REPORT.md)
  - [stage-10-closeout/ACCEPTANCE_AUDIT.md](stage-10-closeout/ACCEPTANCE_AUDIT.md)
  - [stage-10-closeout/STAGE_11_HANDOFF.md](stage-10-closeout/STAGE_11_HANDOFF.md)
- **Stage 11 Closeout & Acceptance Records (`COMPLETE / ACCEPTED / MERGED`):**
  - [stage-11-local-application-server.md](stage-11-local-application-server.md)
  - [stage-11-acceptance.md](stage-11-acceptance.md)
  - [2026-11-27-stage-11-local-application-server.md](../superpowers/plans/2026-11-27-stage-11-local-application-server.md)
  - [stage-11-closeout/CLOSEOUT_REPORT.md](stage-11-closeout/CLOSEOUT_REPORT.md)
  - [stage-11-closeout/ACCEPTANCE_AUDIT.md](stage-11-closeout/ACCEPTANCE_AUDIT.md)
  - [stage-11-closeout/STAGE_12_HANDOFF.md](stage-11-closeout/STAGE_12_HANDOFF.md)
- **Stage 12 Closeout & Acceptance Records (`ACCEPTED` under Amended `local-first-7` Scope / `PR_READY`):**
  - [stage-12-web-demo-rag-acceptance.md](stage-12-web-demo-rag-acceptance.md)
  - [stage-12-acceptance.md](stage-12-acceptance.md)
  - [2026-11-30-stage-12-web-demo-rag-acceptance.md](../superpowers/plans/2026-11-30-stage-12-web-demo-rag-acceptance.md)
  - [stage-12-closeout/CLOSEOUT_REPORT.md](stage-12-closeout/CLOSEOUT_REPORT.md)
  - [stage-12-closeout/ACCEPTANCE_AUDIT.md](stage-12-closeout/ACCEPTANCE_AUDIT.md)
  - [stage-12-closeout/WP_B1_AMENDED_ACCEPTANCE_AUDIT.md](stage-12-closeout/WP_B1_AMENDED_ACCEPTANCE_AUDIT.md)
  - [stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md](stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md)
  - [stage-12-closeout/evidence_integrity.json](stage-12-closeout/evidence_integrity.json)

### Revised Stage 10–14 Allocation (Refined via ADR-002 & ADR-003)

| Stage | Title | Status | Scope Summary |
|---|---|---|---|
| `10` | Application Runtime Foundation | **COMPLETE / ACCEPTED / MERGED** | In-process `ApplicationComposition`, `ApplicationCoordinator`, ownership lock, gate, freshness barrier, caches (`PR #11` merged at `833d1150`) |
| `11` | Local Application Server | **COMPLETE / ACCEPTED / MERGED** | Long-lived loopback runtime-owning FastAPI + Uvicorn server (`atlasrag serve`), `/api/v1/*` HTTP/SSE contract, process-local sessions & operations, local transport auth, thin operational CLI, `D11-02-AMENDMENT-01` post-release instance receipts (`PR #13` merged at `d2b7e8cb`) |
| `12` | Web Demo and Existing RAG Acceptance | **ACCEPTED (`local-first-7`) / PR READY** | Lightweight same-origin Web Demo (`GET /`, `/static/app.{css,js}`), real CUDA `Qwen3-Embedding-0.6B` + `BAAI/bge-reranker-v2-m3`, `representation-v2` `TABLE` indexing, real DeepSeek `deepseek-flash` evidence + `7/7` zero-paid qualification; live SearXNG (`Sub-6` / `S12-11`) explicitly deferred (`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`) per `ADR-003` |
| `13` | Domain-Aware RAG MCP Server | **DELEGATED (`EXTERNAL_PROVIDER`)** | Delegated to an external service provider per `ADR-003`: strictly local-knowledge-only enterprise data-platform MCP (no external Web search, no implicit Web fallback, no unauthorized external disclosure), zero-trust domain/security-level ACLs, Evidence Publication Boundary, Evidence Cache, Domain Epochs |
| `14` | Deployment and Final Integration | `DEFERRED` | Coordinated backup/restore (`§90–91`), full RTX 3070 8GB VRAM/OOM validation, real MinerU subprocess settlement, dual-entrypoint Web+MCP concurrency/isolation, transferred Stage 9 `S9-17`/`S9-21` performance, Final Part IV Acceptance (`§94`) |

Operational CLI remains a thin control/user client, never a third independent runtime. Stage 9 remains closed under its amended acceptance scope (`12/12` raw artifacts preserved and verified), and Stages 13–14 remain deferred from Stage 12 implementation.
