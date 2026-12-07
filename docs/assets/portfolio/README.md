# AtlasRAG 架构 / AtlasRAG architecture

![Overall system architecture](architecture.svg)

知识工作台与 CLI 返回带引用的回答。扩展分支的 MCP 入口独立校验调用方，并通过共享运行时发布授权范围内的本地证据。

The Workbench and CLI return reviewed answers. The MCP entrypoint on the extension branch verifies its caller and shares the local runtime to publish scoped evidence.

[Mermaid source](architecture.mmd) · [Architecture manual](../../architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md)

## 知识构建

### Knowledge construction

![Canonical construction and revision-scoped index](ingestion.svg)

原始解析结构进入规范块。父文本和表格来源锚点由 PostgreSQL 保存，子文本和表格检索表征进入 Milvus。

Parsed structure becomes canonical evidence. PostgreSQL holds the parent text and canonical table anchors, while Milvus indexes child text and table retrieval representations.

[Mermaid](ingestion.mmd) · [Index publication](../../stages/stage-04-part-i-index-publish.md)

## 问答执行

### Query execution

![Cache fast path, local correction, optional Web, reviewed output and safe failure](query-flow.svg)

补充检索复用已构造的查询，只调整本地请求，最多一次。只有路由选择 Web 时才执行外部搜索与安全抓取。输出经过回答审阅和引用解析。缺少可用证据时走安全退出。

Correction reuses the constructed query and adjusts local retrieval at most once. Only the optional Web route executes search and safe fetching. The answer path reviews output and resolves citations. The graph can return a safe failure when evidence is unavailable.

[Mermaid](query-flow.mmd) · [RAG core](../../stages/stage-08-part-ii-rag-core-cache.md)

## 修订与缓存一致性

### Revision and cache consistency

![Authoritative publication, exact-set verification, freshness fences and session cache](consistency.svg)

延迟或并发的工作必须遵循发布修订和新鲜度检查。会话查询缓存与父文本上下文缓存拥有各自的键和职责。

Publication and freshness checks govern delayed and concurrent work. Exact session queries and parent context have separate cache keys and responsibilities.

[Mermaid](consistency.mmd) · [Reconciliation and maintenance](../../stages/stage-05-part-i-sync-recovery-maintenance.md)

## 统一运行时

### Unified runtime

![Applications and CLI maintenance share a single runtime owner](runtime.svg)

工作台经同源 FastAPI 访问，CLI 处理管理动作。单一运行时拥有准入、维护协调和取消结算。

The workbench uses same-origin FastAPI. The CLI handles privileged maintenance. The runtime owner coordinates admission, maintenance and cancellation settlement.

[Mermaid](runtime.mmd) · [Runtime ownership](../../stages/stage-10-part-iv-application-runtime.md)

## 企业级 MCP 知识服务 / Enterprise MCP Service

![Enterprise MCP authorization and evidence publication](mcp.svg)

共享运行时复用本地模型与索引。域权限和文档修订在进入重排、展开、缓存复用及最终交付时接受复验。

The extension publishes local evidence with canonical provenance. Cache hits re-enter authorization before delivery. [Editable Mermaid](mcp.mmd) · [Implementation branch](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp)
