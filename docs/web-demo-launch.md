# AtlasRAG — Local Web Demo Launch & Operations Guide

This guide explains how a normal user installs, configures, starts, syncs, queries, and gracefully stops the **AtlasRAG Local-First Web Demo** using the supported `atlasrag` CLI and Docker Compose stack.

> **Scope Note:** This is the reproducible **normal-user Web Demo launch guide**. It is distinct from the one-shot gated Stage 12 paid acceptance harness (`scripts/stage12_wpb1_run.sh` / `tests/integration/test_stage12_wpb1_acceptance.py`), which enforces `RealExecutionAuthorization` and budget-guard latches for isolated acceptance runs.

---

## 1. Supported Environment & Hardware Requirements

- **Operating System:** Linux or Windows 11 with **WSL2 Ubuntu** (`x86_64`). Note that `atlasrag stop` and local control-plane identity verification require Linux `/proc` and `pidfd_open`.
- **Python & Tooling:** Python `3.11` (`>=3.11,<3.12`), [`uv`](https://docs.astral.sh/uv/), and Docker Engine with Docker Compose v2.
- **GPU / CUDA:** NVIDIA GPU with CUDA 12.6 runtime support (`torch==2.13.0` from `pytorch-cu126`). Both `Qwen/Qwen3-Embedding-0.6B` and `BAAI/bge-reranker-v2-m3` (`BgeRerankerProvider` requires `"cuda"` / `"cuda:0"`) run locally in FP16 on CUDA.
- **Measured Footprint & Limitations:**
  - **VRAM:** `~4.6–4.9 GiB` observed GPU memory used (`4,894 MiB` pre-query after model load, `4,923 MiB` post-query; `~2.2 GiB` PyTorch CUDA allocated) on an `8 GiB` NVIDIA GeForce RTX 3070 Laptop GPU when both Qwen and BGE are loaded.
  - **Host RAM:** `~5.2 GiB` RAM + `~1.6 GiB` swap observed on an `8 GiB` WSL2 VM alongside the Docker infrastructure stack. **`16 GiB+` system/WSL2 RAM is recommended** for comfortable day-to-day serving.
  - **Loopback & Single-User Demo Scope:** `atlasrag serve` binds strictly to loopback (`127.0.0.1`, `localhost`, or `::1`), keeps sessions in page-local browser memory (no login, no persistent chat history, no enterprise Domain ACL), and leaves maintenance operations (`sync`, `recover`, `stop`) CLI-only.
  - **Hosted LLM Charges:** Core retrieval and reranking run offline on local CUDA, but ordinary query construction and answer generation invoke the hosted `DeepSeek` API (`models.deepseek_api_key`) and **may incur provider charges** unless cached in Redis.
  - **External Web Search Status:** Production SearXNG and Web fallback code (`SearxngSearchProvider`, `SafeHttpFetcher`, `WebEvidenceRunner`) remains active and intact in `src/atlasrag/`, while live external Web fallback acceptance (`Sub-6` / `S12-11`) is explicitly deferred (`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`).

---

## 2. Locked Python Dependency Installation

From the repository root, run **one** upfront `uv sync --frozen` including every dependency group you need:

```bash
# Install core runtime + locked CUDA embedding & reranker dependencies (torch, transformers, huggingface-hub)
uv sync --frozen --group indexing-embedding
```

If your knowledge directory includes Office or PDF files (in addition to `.md` and `.txt`), include those parser groups in the **same** `uv sync` call:

```bash
# Optional: enable DOCX/XLSX (Docling) and PDF (MinerU) parsing
uv sync --frozen --group indexing-embedding --group parsing-docling --group parsing-mineru
```

> **Important Environment Rule:** After syncing `.venv`, use `uv run --no-sync ...` (or execute `.venv/bin/atlasrag` directly after activating `.venv`) for all subsequent commands. Running a plain `uv run --frozen ...` *without* re-specifying `--group indexing-embedding` (and any parser groups) can trigger `uv` to resynchronize `.venv` and uninstall your optional CUDA/parser dependencies.

---

## 3. Required Docker Infrastructure & Database Migration

Copy the checked-in template to the gitignored `deploy/local/.env` and replace every credential placeholder with your own local values:

```bash
cp deploy/local/.env.example deploy/local/.env
chmod 600 deploy/local/.env
```

Edit `deploy/local/.env` and set non-placeholder values for:
- `POSTGRES_PASSWORD` (and matching `ATLASRAG_POSTGRES_DSN` password)
- `MINIO_ROOT_USER` and `MINIO_ROOT_PASSWORD`
- `SEARXNG_SECRET` (at least 32 characters)

Start the local Docker Compose services (`postgres:17.8-alpine`, `redis:8.2.10-alpine`, `etcd:v3.5.25`, `minio`, `milvusdb/milvus:v2.6.20`, and `searxng`):

```bash
make infra-up
make infra-wait
make migrate
make infra-status
```

> **Technology Note:** AtlasRAG uses PostgreSQL `17.8` for relational document/revision metadata and canonical chunks (**`pgvector` is not used**), Milvus `v2.6.20` (backed by `etcd` and `minio`) for dense vector + BM25 sparse retrieval, and Redis `8.2.10` for session Query Cache and `TEXT_PARENT` Parent Context Cache.

---

## 4. Pre-Stage Pinned Local Models (Qwen + BGE)

At server startup, `ApplicationComposition.start()` loads both local models strictly offline (`allow_download=False` / `local_files_only=True`). Before starting `atlasrag serve` for the first time on a machine, download the exact pinned revisions into your HuggingFace cache (`~/.cache/huggingface/hub/`):

```bash
uv run --no-sync python -c '
from huggingface_hub import snapshot_download
from atlasrag.providers.embedding.qwen import QWEN_MODEL_ID, QWEN_REVISION, _ASSETS
from atlasrag.providers.reranker.bge import BGE_RERANKER_ASSETS, BGE_RERANKER_MODEL_ID, BGE_RERANKER_REVISION

qwen_path = snapshot_download(
    repo_id=QWEN_MODEL_ID,
    revision=QWEN_REVISION,
    allow_patterns=_ASSETS,
)
bge_path = snapshot_download(
    repo_id=BGE_RERANKER_MODEL_ID,
    revision=BGE_RERANKER_REVISION,
    allow_patterns=BGE_RERANKER_ASSETS,
)
print("Staged Qwen:", qwen_path)
print("Staged BGE:", bge_path)
'
```

---

## 5. Knowledge Directory Setup

Create a dedicated local directory for your source documents (kept outside Git):

```bash
mkdir -p /path/to/your/knowledge-base /path/to/your/atlasrag-logs
```

Supported file extensions depend on installed parser groups:
- Always available: `.md` (`MarkdownParser`), `.txt` (`TextParser`).
- With `--group parsing-docling`: `.docx`, `.xlsx`.
- With `--group parsing-mineru` (and Docling fallback): `.pdf`.

---

## 6. Caller-Supplied `RuntimeConfig` & Secure DeepSeek API Key Setup

`atlasrag serve` requires a validated `RuntimeConfig` JSON file via `--config <path>` (or `ATLASRAG_CONFIG=<path>`) plus optional `ATLASRAG_CONFIG_JSON` overrides (`src/atlasrag/runtime/config.py`). It does **not** automatically read `DEEPSEEK_API_KEY` from the environment—`models.deepseek_api_key` must be supplied through `RuntimeConfig` (file or `ATLASRAG_CONFIG_JSON`).

### 6.1 Explicit `representation-v2` Configuration

Set `"representation_version": "representation-v2"` under `"part_i"`. Under `representation-v2`, `TABLE` retrieval representations are prefixed with their canonical `section_path` breadcrumb (`' > '.join(section_path)\n...`), while `TEXT_CHILD` chunks remain verbatim.

Create a local config file **outside Git** (for example `/path/to/atlasrag-runtime.json`) with `chmod 600`:

```json
{
  "infrastructure": {
    "knowledge_directory": "/path/to/your/knowledge-base",
    "postgres_host": "127.0.0.1",
    "postgres_port": 5432,
    "postgres_database": "atlasrag",
    "postgres_user": "atlasrag",
    "postgres_password": "replace-with-local-postgres-password",
    "redis_host": "127.0.0.1",
    "redis_port": 6379,
    "milvus_host": "127.0.0.1",
    "milvus_port": 19530,
    "searxng_url": "http://127.0.0.1:8080/"
  },
  "models": {
    "embedding_model_id": "Qwen/Qwen3-Embedding-0.6B",
    "embedding_model_revision": "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
    "embedding_tokenizer_id": "Qwen/Qwen3-Embedding-0.6B",
    "embedding_tokenizer_revision": "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
    "reranker_model_id": "BAAI/bge-reranker-v2-m3",
    "reranker_model_revision": "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e",
    "query_model_id": "deepseek-flash",
    "query_model_revision": "deepseek-flash",
    "generation_model_id": "deepseek-flash",
    "generation_model_revision": "deepseek-flash",
    "deepseek_api_key": "PLACEHOLDER_OVERRIDE_VIA_ENV",
    "model_device": "cuda"
  },
  "part_i": {
    "loader_behavior_version": "loader-v1",
    "parser_behavior_version": "parser-v1",
    "chunker_behavior_version": "chunker-v7",
    "representation_version": "representation-v2",
    "embedding_dimension": 1024,
    "bm25_analyzer": "standard",
    "milvus_schema_version": "schema-v1",
    "milvus_index_version": "index-v1"
  },
  "retrieval": {
    "query_construction_version": "query-construction-v1",
    "retrieval_semantics_version": "retrieval-v1",
    "sufficiency_strategy": "evidence-coverage",
    "sufficiency_version": "sufficiency-v1",
    "reranker_strategy": "cross-encoder"
  },
  "answer": {
    "generation_prompt_version": "generation-v1",
    "web_evidence_strategy": "sanitized-content",
    "compression_strategy": "lossless-v1",
    "citation_policy_version": "citation-v1",
    "output_policy_version": "output-v1"
  },
  "cache": {
    "query_cache_enabled": true,
    "parent_cache_enabled": true,
    "query_ttl_seconds": 600,
    "parent_ttl_seconds": 3600
  },
  "maintenance": {
    "max_document_concurrency": 1,
    "drain_timeout_seconds": 30.0,
    "shutdown_timeout_seconds": 30.0
  },
  "observability": {
    "trace_sample_rate": 0.0,
    "log_level": "INFO",
    "log_directory": "/path/to/your/atlasrag-logs",
    "log_queries": false
  }
}
```

### 6.2 Supplying `deepseek_api_key` and `postgres_password` Without Storing Secrets in Files

Use `ATLASRAG_CONFIG_JSON` in your interactive shell to inject secrets at runtime while keeping your JSON file placeholder-only:

```bash
chmod 600 /path/to/atlasrag-runtime.json

# Prompt securely without echoing to shell history:
read -rsp "DeepSeek API key: " USER_DEEPSEEK_KEY && echo
read -rsp "Postgres password: " USER_PG_PASSWORD && echo

export ATLASRAG_CONFIG_JSON="$(PG_PASS="$USER_PG_PASSWORD" DS_KEY="$USER_DEEPSEEK_KEY" python3 -c '
import json, os
print(json.dumps({
    "infrastructure": {"postgres_password": os.environ["PG_PASS"]},
    "models": {"deepseek_api_key": os.environ["DS_KEY"]},
}))
')"
unset USER_DEEPSEEK_KEY USER_PG_PASSWORD

export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export LANGSMITH_TRACING=false
```

---

## 7. Starting the Server, Syncing Knowledge, & Verifying Health

### 7.1 Start `atlasrag serve`

In terminal 1 (using `--no-sync` or `.venv/bin/atlasrag` to preserve your synced optional dependency groups):

```bash
uv run --no-sync atlasrag serve \
  --config /path/to/atlasrag-runtime.json \
  --host 127.0.0.1 \
  --port 8000
```

Startup loads Qwen + BGE onto CUDA (`~10–40s`), acquires the per-UID lock (`~/.local/state/atlasrag/runtime.lock`), and writes `0o600` `server.json` and `control.token` under `~/.local/state/atlasrag` (override with `--state-dir` or `ATLASRAG_STATE_DIR`).

### 7.2 Health & Status Verification

In terminal 2 (after startup completes):

```bash
uv run --no-sync atlasrag health --live
uv run --no-sync atlasrag health --ready
uv run --no-sync atlasrag status --refresh
```

Expected output when healthy:
- `health --live`: `status=ALIVE mode=SERVING` (exit `0`)
- `health --ready`: `ready=True mode=SERVING` (exit `0`)
- `status --refresh`: `mode=SERVING ready=True verified=True`, `query_cache=ACTIVE`, and `postgres=HEALTHY milvus=HEALTHY redis=HEALTHY ... embedding=HEALTHY reranker=HEALTHY`.

### 7.3 Knowledge Synchronization & Recovery

When you add, modify, or remove files in `knowledge_directory` (or on initial ingestion):

```bash
uv run --no-sync atlasrag sync
```

Expected output: `status=SUCCEEDED sync_outcome=SUCCEEDED serving_safety=SAFE_TO_SERVE runtime_mode=SERVING` (exit `0`).

If the server starts in or enters `BLOCKED` mode (for example after offline file edits in `knowledge_directory` or after upgrading `part_i.representation_version` from `representation-v1` to `representation-v2`), run:

```bash
uv run --no-sync atlasrag recover
```

### 7.4 Optional CLI Query Check

You can query directly from the CLI (reusing `~/.local/state/atlasrag/cli_session.json` by default, or pass `--new-session`). Note that ordinary queries missing the Redis Query Cache invoke `DeepSeek` and may incur API charges:

```bash
uv run --no-sync atlasrag ask --stream "What does my knowledge base say about telemetry ports?"
```

Supported `ask` filter flags: `--file-name`, `--source-type` (`PDF`, `DOCX`, `XLSX`, `MD`, `TXT`), `--sheet-name`, `--session-id`, `--new-session`, `--json`, `--timeout`.

---

## 8. Browser Access & Web Demo Usage

1. Open **`http://127.0.0.1:8000/`** in your local browser.
2. Confirm the top status bar displays **`Ready`**, **`knowledge_verified: true`**, **`query_cache: ACTIVE`**, and `HEALTHY` dependency badges (`postgres`, `milvus`, `redis`, `embedding`, `reranker`).
   - *Note:* If SearXNG is unavailable or unreachable in a local-only environment, the `searxng` dependency badge may report `UNHEALTHY` while local RAG queries remain `Ready`.
3. Submit a question (and optional `QueryFilters` under **Optional QueryFilters**). Note that cache misses invoke the hosted `DeepSeek` API and may incur charges.
4. Observe live SSE progress (`accepted -> DENSE -> BM25 -> FUSION -> RERANKER -> EVIDENCE -> SUFFICIENCY -> ROUTING -> ANSWER -> final`), reviewed answer text, `[L*]` citation cards, `trace_id`, `cache_status` (`MISS` on first run, `HIT` on exact repeat in the same session), and `elapsed_ms`.
5. Use **`Cancel`** to abort an in-flight request or **`New Session`** to create an isolated `web_*` session (stored strictly in page-local JavaScript memory; reloading the tab also starts a fresh session).

---

## 9. Graceful Server Shutdown

Stop the running server cleanly from terminal 2:

```bash
uv run --no-sync atlasrag stop
```

Expected output: `Clean shutdown verified for pid=<pid> instance=<server_instance_id>.` (exit `0`, verifying the post-release `CLEAN_SHUTDOWN` receipt and releasing `runtime.lock`).

To stop the Docker infrastructure containers afterward while preserving database volumes:

```bash
make infra-down
```
