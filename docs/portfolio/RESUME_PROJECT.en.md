# AtlasRAG engineering portfolio

[简体中文](RESUME_PROJECT.zh-CN.md) | English

AtlasRAG builds a local knowledge base from complex documents and returns reviewed answers with citations. The v1.0.0 Workbench serves readers and CLI users. A separately maintained MCP extension serves applications that consume structured evidence.

## Project description

- Built revision-aware document ingestion and indexing. PostgreSQL retains canonical text and table anchors while Milvus indexes representations for dense and BM25 search. Adding a section path to a target table raised its CUDA BGE reranking score from 0.218503 to 0.959762 in a controlled comparison with three repetitions per condition.
- Routed questions according to the retrieved evidence. The Workbench can retry local retrieval once and resolves citations after generation. The runtime coordinates query admission, maintenance and cancellation around shared local models.
- Isolated cached answers by session and request, with a write fence across knowledge updates. Two recorded sessions each supplied one SSE miss/hit pair, measuring 2712.66 → 5.07 ms and 1388.81 → 6.75 ms.
- On the Enterprise MCP branch, the HTTP tool `search_domain_docs` restricts retrieval to authorized revisions and revalidates evidence on cache hits. It returns local evidence and canonical provenance to the authenticated caller.

[Architecture](../assets/portfolio/README.en.md) · [Measurement scope and controls](../experiments/EXPERIMENT_REPORT.en.md) · [Enterprise MCP source](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp/src/atlasrag/mcp)
