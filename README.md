# AtlasRAG

AtlasRAG is an architecture-governed retrieval-augmented generation system built
incrementally through independently verified implementation stages.

The authoritative design is
[`docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md`](docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md),
as amended by:
- [`docs/architecture/ADR-001-part-iv-web-mcp-architecture.md`](docs/architecture/ADR-001-part-iv-web-mcp-architecture.md) (`One RAG Engine, One Runtime Owner`)
- [`docs/architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md`](docs/architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) (Web Demo vs. MCP milestone separation)
- [`docs/architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md`](docs/architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md) (Stage 12 `local-first-7` delivery scope & strictly local-knowledge-only Stage 13 external MCP boundary)

**Accepted `main` baseline prior to Stage 12 PR: `d2b7e8cb6f0edd3cff032f1cca599773a5d4ed84` (`PR #13` MERGED)**

**Status: Stage 12 (`Web Demo and Existing RAG Acceptance`) is `ACCEPTED` under the Owner-approved amended `local-first-7` scope (`7693b72d...`; `Sub-6` live SearXNG deferred per `ADR-003`; Stage 13 MCP delegated to an external service provider; Stage 14 deferred).**

## Project Delivery & Stage Records

- **Stage 12 Closeout & Evidence:**
  - [`docs/stages/stage-12-closeout/CLOSEOUT_REPORT.md`](docs/stages/stage-12-closeout/CLOSEOUT_REPORT.md)
  - [`docs/stages/stage-12-closeout/ACCEPTANCE_AUDIT.md`](docs/stages/stage-12-closeout/ACCEPTANCE_AUDIT.md)
  - [`docs/stages/stage-12-closeout/WP_B1_AMENDED_ACCEPTANCE_AUDIT.md`](docs/stages/stage-12-closeout/WP_B1_AMENDED_ACCEPTANCE_AUDIT.md)
  - [`docs/stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md`](docs/stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md)
  - [`docs/stages/stage-12-closeout/evidence_integrity.json`](docs/stages/stage-12-closeout/evidence_integrity.json)
- **Stage 11 (`COMPLETE / ACCEPTED / MERGED`):**
  [`docs/stages/stage-11-closeout/CLOSEOUT_REPORT.md`](docs/stages/stage-11-closeout/CLOSEOUT_REPORT.md),
  [`docs/stages/stage-11-closeout/ACCEPTANCE_AUDIT.md`](docs/stages/stage-11-closeout/ACCEPTANCE_AUDIT.md)
- **Stage 10 (`COMPLETE / ACCEPTED / MERGED`):**
  [`docs/stages/stage-10-closeout/CLOSEOUT_REPORT.md`](docs/stages/stage-10-closeout/CLOSEOUT_REPORT.md),
  [`docs/stages/stage-10-closeout/ACCEPTANCE_AUDIT.md`](docs/stages/stage-10-closeout/ACCEPTANCE_AUDIT.md)
- **Stage 9 (`PASS_UNDER_AMENDED_ACCEPTANCE_SCOPE`, `12/12` preserved raw artifacts):**
  [`docs/stages/stage-09-closeout/CLOSEOUT_REPORT.md`](docs/stages/stage-09-closeout/CLOSEOUT_REPORT.md),
  [`docs/stages/stage-09-closeout/OWNER_ACCEPTANCE_DECISION.md`](docs/stages/stage-09-closeout/OWNER_ACCEPTANCE_DECISION.md)

## Quickstart: Running the Local Web Demo

For full step-by-step setup, model staging, `RuntimeConfig` (`representation-v2`) templates, secure API key injection, sync/recovery workflows, and hardware notes, see **[`docs/web-demo-launch.md`](docs/web-demo-launch.md)**.

### 1. Environment & Dependencies

Requires Linux or Windows WSL2 Ubuntu (`x86_64`), Python `3.11`, [`uv`](https://docs.astral.sh/uv/), Docker Compose v2, and an NVIDIA CUDA 12.6 GPU (`8 GiB+` VRAM; `16 GiB+` system/WSL2 RAM recommended):

```bash
# Core + local CUDA Qwen/BGE embedding & reranker stack
uv sync --frozen --group indexing-embedding

# Optional parser groups if ingesting DOCX/XLSX or PDF files
uv sync --frozen --group indexing-embedding --group parsing-docling --group parsing-mineru
```

### 2. Infrastructure & Pre-Staged Offline Models

```bash
cp deploy/local/.env.example deploy/local/.env
chmod 600 deploy/local/.env
# Edit deploy/local/.env to replace POSTGRES_PASSWORD, MINIO_ROOT_USER, MINIO_ROOT_PASSWORD, and SEARXNG_SECRET

make infra-up
make infra-wait
make migrate
```

Pre-download the pinned local HuggingFace revisions once (`ApplicationComposition.start()` runs with `allow_download=False`):

```bash
uv run --frozen --group indexing-embedding python -c '
from huggingface_hub import snapshot_download
from atlasrag.providers.embedding.qwen import QWEN_MODEL_ID, QWEN_REVISION, _ASSETS
from atlasrag.providers.reranker.bge import BGE_RERANKER_ASSETS, BGE_RERANKER_MODEL_ID, BGE_RERANKER_REVISION

snapshot_download(repo_id=QWEN_MODEL_ID, revision=QWEN_REVISION, allow_patterns=_ASSETS)
snapshot_download(repo_id=BGE_RERANKER_MODEL_ID, revision=BGE_RERANKER_REVISION, allow_patterns=BGE_RERANKER_ASSETS)
'
```

### 3. Launch, Sync, Query, & Shutdown

Supply a local `RuntimeConfig` JSON file outside Git with `"representation_version": "representation-v2"` under `"part_i"` (see [`docs/web-demo-launch.md`](docs/web-demo-launch.md) for the complete schema and `ATLASRAG_CONFIG_JSON` secret injection):

```bash
# Terminal 1: start the loopback application server + same-origin Web Demo
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 LANGSMITH_TRACING=false \
uv run --frozen --group indexing-embedding atlasrag serve \
  --config /path/to/atlasrag-runtime.json \
  --host 127.0.0.1 \
  --port 8000

# Terminal 2: verify health, sync knowledge directory, query via CLI, and shut down cleanly
uv run --frozen atlasrag health --ready
uv run --frozen atlasrag status --refresh
uv run --frozen atlasrag sync
uv run --frozen atlasrag ask --stream "Summarize the telemetry port configuration."
# Open http://127.0.0.1:8000/ in your browser for the Web Demo UI

# Graceful shutdown (verifies CLEAN_SHUTDOWN receipt)
uv run --frozen atlasrag stop
```

## Setup (Offline Development & Verification)

CPU-only offline verification uses the locked default environment without GPU or parser SDKs:

```bash
uv sync --frozen
```

## Validation

```bash
make verify
```

`make verify` is secret-free, CPU-only, and service-free (`ruff format --check .`, `ruff check .`, `mypy src/atlasrag scripts tests`, `scripts/check_import_boundaries.py`, `scripts/check_forbidden_tracked_files.py`, and offline `pytest`).

### Stage Verification Targets

- **Stage 2:** `make stage2-verify` (copy `deploy/local/.env.example` to `deploy/local/.env` first)
- **Stage 3:** `make test-stage3`, `make test-stage3-integration`, `make stage3-verify`, `make stage3-parser-smoke`
- **Stage 4:** `make test-stage4`, `make test-stage4-integration`, `make stage4-verify`, `make stage4-model-smoke`
- **Stage 5:** `make test-stage5`, `make test-stage5-integration`, `make stage5-verify`
- **Stage 6:** `make test-stage6`, `make test-stage6-integration`, `make stage6-verify`, `make stage6-model-smoke`
- **Stage 7:** `make test-stage7`, `make test-stage7-integration`, `make stage7-verify`, `make stage7-provider-smoke`
- **Stage 8:** `make test-stage8`, `make test-stage8-integration`, `make stage8-verify`, `make stage8-provider-smoke`
- **Stage 9:** `make test-stage9`, `make stage9-verify`
- **Stage 10:** `make test-stage10`, `make test-stage10-integration`, `make stage10-verify`
- **Stage 11:** `make test-stage11`, `make test-stage11-integration`, `make stage11-verify`
- **Stage 12:** `make test-stage12-js`, `make test-stage12`, `make test-stage12-browser`, `make test-stage12-integration`, `make stage12-verify`

Ordinary `make verify` remains network-free, Docker-free, parser-SDK-free,
model-free, and independent of PostgreSQL, Redis, Milvus, and SearXNG.

## Stage-based development

Each stage is developed on its own branch, stays within its declared scope, and
must pass the repository verification gate before publication. See
[`docs/stages/README.md`](docs/stages/README.md) for the workflow.
