# Verification · Enterprise MCP Service

The integration baseline joins MCP commit `a5948e4` and the stable Workbench at `abe68e3` in merge `1630578`. The Workbench HTML, CSS, JavaScript and screenshot gallery match the stable commit byte for byte.

| Check | Local observation |
| --- | --- |
| Native loopback HTTP, Local Directory Mode | Actual CLI process on loopback, one published Markdown file and a test-issued JWT. Missing credentials returned 401. Initialize negotiated 2025-03-26. Discovery listed one tool. The authorized call returned one TEXT_PARENT, a null anchor and the source hash. A repeat hit cache. An ungranted domain and a repeat after ACL removal were denied. [Captured exchange](tool-contract.md) |
| Stage 12 + Stage 13 Python regression suites | 143 passed with three browser-dependent skips in the base environment. The dedicated Chromium/runner invocation completed all 16 tests with the browser dependency available. Stage 13 includes the native loopback readiness test. |
| Stage 12 application integration | The isolated Docker and browser integration test passed. PostgreSQL, Milvus and Redis were real. Model and hosted HTTP providers were test substitutes. The runner removed its five containers, four volumes and network. |
| Native component checks | In a separate disposable stack, Alembic upgraded through both Stage 13 migrations. A document insertion advanced the PG epoch. Removing its ACL advanced epoch and watermark inside a transaction; rollback restored both. Real Redis returned an entry only for its scoped key and rejected reuse after fence rotation. Real Milvus initialized and validated v1 and ACL v2 collections. |
| Public presentation | Headless Chromium rendered Chinese and English Workbench titles, headings and navigation, plus both new architecture diagrams. The root CLI help and all eight subcommand help screens passed the terminology scan. The Stage 12 JavaScript suite passed. |

## Reproduce the repository checks

```bash
uv sync --frozen
make verify
uv run --frozen pytest tests/stage12 tests/stage13
make test-stage12-js
make test-stage12-browser
make test-stage12-integration
```

The browser targets require Playwright, its Chromium binary and system libraries. The integration target creates and removes its own Compose project. See the [CI workflow](../../.github/workflows/ci.yml) and [Integration workflow](../../.github/workflows/integration.yml) for their distinct job sets. Integration contains Stage 2–12 jobs; there is no dedicated Stage 13 production deployment job.

## Evidence boundaries

The native directory exchange uses lexical scores. The shared-runtime tests exercise admission, cancellation, effective grants, revalidation before reranking and expansion, cache-hit revalidation, signed reuse, issuance watermarks, expiry and the final publication guard. The concurrency tests use controlled repositories and transport scheduling. Separate native component checks do not establish end-to-end behavior of a deployed control plane, real GPU retrieval under multi-user load, a production identity provider or coordinated disaster recovery.

Before enabling external clients, validate route isolation for the Workbench and CLI, exercise concurrent revocation and delivery against the intended database and gateway, and test restore-generation rollover. Record the models, corpus, index schema and token issuer for that deployment. [Security model](security-model.md)

The original [Stage 13 report](../stages/stage-13-report.md), [service and cache report](../stages/stage-13-m3-m4-report.md) and [security audit](../stages/stage-13-security-audit.md) retain the environments and limitations of their individual runs.
