# AtlasRAG architecture

[简体中文](README.md) | English

## System architecture

![System architecture](architecture.svg)

The Workbench and CLI return reviewed answers. The MCP entrypoint on the extension branch verifies its caller and shares the local runtime to publish scoped evidence.

[Flow source](architecture.mmd)

## Knowledge construction

![Knowledge construction](ingestion.svg)

Parsed structure becomes canonical evidence. PostgreSQL holds the parent text and canonical table anchors, while Milvus indexes child text and table retrieval representations.

[Flow source](ingestion.mmd)

## Query execution

![Query execution](query-flow.svg)

Correction reuses the constructed query and adjusts local retrieval at most once. Only the optional Web route executes search and safe fetching. The answer path reviews output and resolves citations. The graph can return a safe failure when evidence is unavailable.

[Flow source](query-flow.mmd)

## Revision and cache consistency

![Revision and cache consistency](consistency.svg)

Publication and freshness checks govern delayed and concurrent work. Exact session queries and parent context have separate cache keys and responsibilities.

[Flow source](consistency.mmd)

## Unified runtime

![Unified runtime](runtime.svg)

The workbench uses same-origin FastAPI. The CLI handles privileged maintenance. The runtime owner coordinates admission, maintenance and cancellation settlement.

[Flow source](runtime.mmd)

## Enterprise MCP service

![Enterprise MCP service](mcp.svg)

The extension publishes local evidence with canonical provenance. Cache hits re-enter authorization before delivery.

[Flow source](mcp.mmd)
