# Enterprise MCP Service

Use the HTTP tool `search_domain_docs` to retrieve authorized passages, canonical provenance and ranking metadata from published local documents. The [extension branch](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp) maintains the implementation separately from the v1.0.0 Knowledge Workbench and CLI release.

| Mode | Source of publication and permissions | Retrieval and cache |
| --- | --- | --- |
| Shared Runtime Mode · `atlasrag serve` | Current PostgreSQL revisions, ACLs and domain epochs, plus publisher-supplied business versions | Shared Qwen3 and BGE, dense and BM25 Milvus prefilters, permission-aware Redis evidence cache |
| Local Directory Mode · `atlasrag mcp-serve` | Publisher manifest and Markdown / TXT files refreshed per request | Term-frequency cosine and BM25, process-local epochs and cache |

[Quickstart](quickstart.md) · [HTTP contract and captured response](tool-contract.md) · [Security model](security-model.md) · [Verification](verification.md) · [简体中文](README.zh-CN.md)

![Shared runtime evidence publication](../assets/portfolio/mcp.svg)
