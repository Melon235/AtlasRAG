# AtlasRAG

**An Evidence-driven Knowledge Retrieval, Question Answering and MCP Service System for Complex Documents**

[简体中文](README.md) | English

[![v1.0.0](https://img.shields.io/badge/version-v1.0.0-225a9e)](https://github.com/Melon235/AtlasRAG/releases/tag/v1.0.0)
[![Python 3.11](https://img.shields.io/badge/Python-3.11-346796)](pyproject.toml)
[![MIT License](https://img.shields.io/badge/license-MIT-267567)](LICENSE)

**From complex documents to grounded, traceable answers.**

![AtlasRAG Knowledge Workbench showing the reviewed answer, document citations, and retrieval trace](docs/assets/workbench/08-workbench-en.png)

*Actual workbench and SSE API, captured with a synthetic corpus and deterministic providers at zero paid inference cost.* [Gallery and capture provenance](docs/workbench.en.md)

## Overview

AtlasRAG builds a searchable knowledge base from structured documents and returns reviewed answers to independent questions. Citations identify the source file and any available canonical anchor. The Web workbench and CLI let readers scope retrieval and inspect results. Local-First covers storage, indexing, retrieval, reranking, caching, and runtime governance. Ordinary cache misses can use configured hosted DeepSeek for query construction and answer generation.

The stable v1.0.0 Workbench and CLI publish reviewed answers. The [Enterprise MCP extension](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp) publishes structured local evidence through HTTP and is maintained on its own branch.

**This checkout includes the Enterprise MCP Service.** [Quickstart](docs/mcp/quickstart.md) · [Tool contract](docs/mcp/tool-contract.md) · [Verification](docs/mcp/verification.md)

## Engineering challenges and goals

| Challenge | Design goal |
| --- | --- |
| Formats carry different structure, and isolated table rows lose context | Preserve canonical evidence and anchors while deriving search representations |
| High-ranking candidates can still fail to support an answer | Assess evidence before routing and review the resulting answer |
| Updates, reuse, and concurrent maintenance can surface stale answers | Keep published revisions authoritative and guard index consistency and session reuse |

## Architecture

![AtlasRAG application, unified runtime, knowledge construction, and question answering](docs/assets/portfolio/architecture.svg)

The Workbench, CLI and API share one runtime. Knowledge construction publishes verified revisions, and retrieval uses the current publication. Eligible exact session-cache hits return a previously reviewed answer directly. [Architecture and four focused diagrams](docs/assets/portfolio/README.md)

## Six technical contributions

### 1. Complex document knowledge construction

**Problem.** Uniform splitting can erase structure and provenance across PDFs, Office files, and plain text.

**Design and implementation.** MinerU handles PDF with a Docling fallback, Docling handles DOCX/XLSX, and native parsers handle Markdown and TXT. Canonical elements form parent–child text chunks and anchored `TableSlice` evidence. PostgreSQL is authoritative and Milvus is derived.

**Evidence and trade-offs.** The verified corpus exercises text and table chunks and demonstrates their distinct citation contracts. [Ingestion and indexing](docs/assets/portfolio/README.md#knowledge-construction)

### 2. Hybrid retrieval and table context

**Problem.** Standalone table headers and values can lose the topic the query refers to.

**Design and implementation.** Qwen3 embeddings drive Milvus dense HNSW retrieval. RRF combines that path with BM25, then a BGE cross-encoder reranks the candidates. TABLE `representation-v2` adds section breadcrumbs to retrieval text.

**Evidence and trade-offs.** A controlled CUDA BGE A/B lifted the tested table query’s relevance score from **0.218503** to **0.959762**, with the decision thresholds held fixed. [Conditions and controls](docs/experiments/EXPERIMENT_REPORT.en.md)

### 3. Evidence-driven RAG orchestration

**Problem.** Ranked fragments can be incomplete or ambiguous.

**Design and implementation.** Query construction precedes local hybrid retrieval. Canonical parent and table evidence are expanded and assessed for sufficiency, with bounded corrective retrieval. The system assembles evidence, generates and reviews the answer, then resolves citations.

**Evidence and trade-offs.** The detailed flow records routing constraints, the optional Web evidence branch, and the safe-failure path. [Query execution](docs/assets/portfolio/README.md#query-execution)

### 4. Knowledge consistency and session cache

**Problem.** Rebuilding indexes and serving repeated requests both have to respect the published revision.

**Design and implementation.** Revision management, pipeline fingerprints, and exact-set verification govern safe rebuilds. Redis holds parent context and an exact session query cache. Invalidation, write fences, and session isolation bound reuse.

**Evidence and trade-offs.** Two paired SSE observations went from **2712.66 to 5.07 ms** (about **535×**) and **1388.81 to 6.75 ms** (about **206×**). Both hits made zero LLM calls. [Cache measurements](docs/assets/portfolio/session-cache.svg)

### 5. Reliable runtime and Knowledge Workbench

**Problem.** Independent query and maintenance processes can compete for model memory and index access.

**Design and implementation.** One RAG Engine, One Runtime Owner. `ApplicationComposition` assembles shared local CUDA models. `ApplicationCoordinator`, `RuntimeGate`, and `ResourceGuard` coordinate admission, maintenance, and cancellation settlement. FastAPI, CLI, and SSE expose the supported application flows.

**Evidence and trade-offs.** The workbench displays live events, citations, and cache state. Browser verification covers cancellation, recovery, and isolation. [Runtime](docs/assets/portfolio/README.md#unified-runtime) · [Gallery](docs/workbench.en.md)

### 6. Enterprise MCP Knowledge Service

**Problem.** A caller may be able to search a domain while having access to only some documents in it. Reusing an earlier result after access changes can disclose revoked evidence.

**Design and implementation.** The HTTP tool `search_domain_docs` derives effective domains, classification ceiling and document ACL principals from verified JWT claims. Both dense and BM25 searches apply the authorized revision filter. PostgreSQL revalidates canonical provenance before expansion and publication. The shared runtime reuses local Qwen3 and BGE under coordinator admission.

**Evidence and trade-offs.** Permission-aware Redis keys include domain epochs. Cache hits still incur authorization checks through delivery. The separate Local Directory Mode uses a manifest, lexical retrieval and process-local state. [Integration guide](https://github.com/Melon235/AtlasRAG/blob/stage/13-enterprise-mcp/docs/mcp/README.en.md)

## Selected engineering results

| Measurement | Result | Scope |
| --- | --- | --- |
| Table context relevance | 0.218503 → 0.959762 | One target table query, controlled BGE A/B, three repetitions |
| Exact session cache | 535× / 206× | One paired SSE MISS/HIT observation per session |
| DeepEval Faithfulness | 0.9917 | n=20 |
| DeepEval Answer Relevancy | 0.9273 | n=20 |

![Controlled table context A/B relevance scores](docs/assets/portfolio/table-context.svg)

[Cache latency chart](docs/assets/portfolio/session-cache.svg) · [Answer quality chart](docs/assets/portfolio/answer-quality.svg) · [Methods, coverage, and limitations](docs/experiments/EXPERIMENT_REPORT.en.md)

## Quickstart

Use Linux or WSL2 with Python 3.11, uv, Docker Compose, and an NVIDIA GPU supporting CUDA 12.6. Follow the [launch guide](docs/web-demo-launch.md) to configure local services, stage the pinned models, and create a private runtime configuration with a knowledge directory and provider credentials.

```bash
uv sync --frozen --group indexing-embedding
make infra-up
UV_NO_SYNC=1 make infra-wait migrate
uv run --no-sync atlasrag serve --config /path/to/atlasrag-runtime.json
# In a second terminal, publish the knowledge directory, then open http://127.0.0.1:8000/
uv run --no-sync atlasrag sync
uv run --no-sync atlasrag ask --stream "What does my knowledge base say about telemetry ports?"
```

When indexing DOCX/XLSX or PDF, include the applicable parser dependency groups from the launch guide.

## Repository and release

| Path | Contents |
| --- | --- |
| [src/atlasrag](src/atlasrag) | Knowledge construction, retrieval, runtime, CLI, and workbench |
| [deploy/local](deploy/local) | Local services |
| [tests](tests) · [benchmarks](benchmarks) | Engineering verification and isolated evaluation tools |
| [docs](docs/README.en.md) | Launch, architecture, evidence, workbench, and extension guides |

[**Documentation**](docs/README.en.md) · [v1.0.0 release notes](docs/releases/v1.0.0.en.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)
