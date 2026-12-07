# HTTP tool contract

Send JSON-RPC 2.0 via authenticated HTTP POST with uncompressed `application/json`. The default mount is `/mcp`. Initialize returns protocol version `2025-03-26`; the initialized notification receives HTTP 202. The discovery response publishes the complete input schema for the single tool. An exclusive `Accept: text/event-stream` requests a single SSE data frame.

| Argument | Meaning |
| --- | --- |
| `query` | Required nonblank string, up to 4096 characters |
| `requested_domains`, `requested_max_classification` | Optional narrowing within the verified scope, up to 32 requested domains |
| `document_version_constraints` | Intersection of optional document ID, business version and revision ID |
| `filters` | Optional file name, source type or sheet name |
| `max_evidence`, `bypass_cache` | 1–5 items (default 5), optional skip of cache I/O (default false) |
| `trace_correlation` | Optional correlation ID or MCP session ID, used for tracing |

Read `result.structuredContent.status`. OK has evidence; EMPTY, DENIED and DEGRADED have none. An invalid Bearer credential fails at HTTP authentication. A tool-level denial can arrive in a successful JSON-RPC result with `isError: false`. The text content contains the same serialized object. TEXT_PARENT has a null anchor. A table item carries the available canonical anchor. The content hash identifies the published source file. [Request and result models](../../src/atlasrag/domain/mcp.py)

## Captured loopback interaction

One local Markdown publication, a test-issued JWT and deterministic lexical scoring. The first object is the actual request. The second is the complete returned `result.structuredContent`. No credentials are included.

~~~json
{
  "id": 7,
  "jsonrpc": "2.0",
  "method": "tools/call",
  "params": {
    "name": "search_domain_docs",
    "arguments": {
      "query": "policy",
      "trace_correlation": {
        "correlation_id": "guide-001"
      },
      "requested_domains": [
        "finance"
      ]
    }
  }
}
~~~

~~~json
{
  "status": "OK",
  "reason_code": "AUTHORIZED_LOCAL_EVIDENCE",
  "trace_id": "guide-001",
  "cache_status": "MISS",
  "web_invoked": false,
  "boundary_notice": null,
  "evidence_items": [
    {
      "citation_id": "L1",
      "document_id": "doc_bb7f43120e163e098b8642937b3130f5ae9d7d938cee95d04ab5b6ddd37ca593",
      "asset_id": null,
      "document_version": "business-1",
      "revision_id": "rev_71467c4a0a63af1c71a67d8fc10954def5ce0e1cc4bd1b420f331b4232e9d315",
      "chunk_id": "child_rev_71467c4a0a63af1c71a67d8fc10954def5ce0e1cc4bd1b420f331b4232e9d315_0",
      "context_id": "parent_rev_71467c4a0a63af1c71a67d8fc10954def5ce0e1cc4bd1b420f331b4232e9d315_0",
      "domain_id": "finance",
      "classification": "INTERNAL",
      "file_name": "policy.md",
      "relative_source_path": "policy.md",
      "evidence_type": "TEXT_PARENT",
      "section_path": [],
      "source_anchor": null,
      "content": "Finance policy requires two reviewers.\n",
      "content_hash": "f8d68eef9e7b55ff9f9d07494d7d61b82bad60495b14c664ec77b93072bb08a2",
      "ranking_metadata": {
        "rank": 1,
        "dense_score": 0.4472135954999579,
        "bm25_score": 0.2876820724517809,
        "fusion_score": 0.03278688524590164,
        "rerank_score": 1.0
      }
    }
  ]
}
~~~

~~~text
POST /mcp without credentials: 401
initialize: 2025-03-26
tools/list: search_domain_docs
Repeat: HIT
Other domain: DENIED
After ACL removal: DENIED
~~~
