# AtlasRAG Knowledge Workbench

[简体中文](README.md) | English

AtlasRAG turns local PDFs, Office files, Markdown and text into a searchable knowledge base. Ask a question in the Workbench, then follow its citations to the supporting text or table.

## What you can do

| Entry point | Output |
| --- | --- |
| v1.0.0 Workbench and CLI | Ask scoped questions and inspect reviewed answers, citations and retrieval events. |
| Knowledge maintenance | Parse documents, publish verified revisions and rebuild the derived index. |
| [Enterprise MCP extension](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp) | Retrieve authorized, structured local evidence through the separately maintained HTTP tool. |

## System architecture

![System architecture](docs/assets/portfolio/architecture.svg)

Embedding and reranking run locally. On an ordinary Workbench cache miss, configured hosted DeepSeek can construct the query and generate the answer. The MCP extension retrieves local evidence. [Architecture guide](docs/assets/portfolio/README.en.md)

## Six engineering contributions

### 1. Build evidence from document structure

Parsed elements become parent and child text blocks or table slices. PostgreSQL retains canonical content and available anchors. Milvus indexes child blocks and tables by revision. [Source](src/atlasrag/services/ingestion)

### 2. Give table rows their section context

Column names can recur across sections. The indexer prefixes table search text with its section path for dense retrieval, BM25 and BGE reranking. Citations still point to the original table. [Source](src/atlasrag/services/indexing/representation.py)

### 3. Route questions by evidence sufficiency

After fusion, reranking and canonical evidence lookup, the router can retry local retrieval once with the constructed query. Web retrieval is a separate route. Generated answers pass through review and citation resolution. [Source](src/atlasrag/services/rag_core/routing.py)

![Route questions by evidence sufficiency](docs/assets/portfolio/query-flow.svg)

### 4. Tie cache reuse to the published knowledge state

Publication checks the indexed chunk set. Parent context is revision-scoped. Answer-cache keys isolate the session, runtime and exact request. A write fence protects the cache from results computed across a rebuild. [Source](src/atlasrag/services/cache)

### 5. Coordinate queries and maintenance in one runtime

The Workbench and CLI reuse local Qwen3 and BGE models. The coordinator admits queries and drains active work for maintenance. The Workbench exposes progress, citations and cache status over SSE. [Source](src/atlasrag/runtime/composition.py)

### 6. Deliver MCP evidence within the caller’s permissions

On the extension branch, the HTTP tool `search_domain_docs` resolves caller permissions from a verified JWT. Shared runtime mode filters both retrieval paths by authorized revision and rechecks cached evidence before delivery. Directory mode uses a manifest, lexical retrieval and an in-process cache. [Source](https://github.com/Melon235/AtlasRAG/blob/stage/13-enterprise-mcp/src/atlasrag/mcp/service.py)

![Deliver MCP evidence within the caller’s permissions](docs/assets/portfolio/mcp.svg)

## Selected Workbench and RAG results

| Measurement | Result | Scope |
| --- | --- | --- |
| Table context relevance | 0.218503 → 0.959762 | One target table query, controlled BGE A/B, three repetitions |
| Exact session cache | 535× / 206× | One paired SSE MISS/HIT observation per session |
| DeepEval Faithfulness | 0.9917 | 20 of 20 cases |
| DeepEval Answer Relevancy | 0.9273 | 20 of 20 cases |

![Controlled table context A/B relevance scores](docs/assets/portfolio/table-context.svg)

[Cache latency chart](docs/assets/portfolio/session-cache.svg) · [Answer quality chart](docs/assets/portfolio/answer-quality.svg) · [Methods, coverage, and limitations](docs/experiments/EXPERIMENT_REPORT.en.md)

The DeepEval run completed 43 of 100 planned metric–case evaluations. The two means above each cover all 20 questions for that metric.

## Inside the Workbench

![AtlasRAG Knowledge Workbench showing the reviewed answer, document citations, and retrieval trace](docs/assets/workbench/08-workbench-en.png)

*Actual workbench and SSE API, captured with a synthetic corpus and deterministic providers at zero paid inference cost.* [Gallery and capture provenance](docs/workbench.en.md)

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
