# AtlasRAG 系统架构全景与设计权衡说明 (`ARCHITECTURE_OVERVIEW`)

> **语言版本：** **简体中文** | [English](ARCHITECTURE_OVERVIEW.en.md)
> **架构最高权威：** [`AtlasRAG_Complete_Final_Architecture_Design_Manual.md`](AtlasRAG_Complete_Final_Architecture_Design_Manual.md) · 修订记录：[`ADR-001`](ADR-001-part-iv-web-mcp-architecture.md) · [`ADR-002`](ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) · [`ADR-003`](ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)

---

## 一、核心架构设计原则

1. **严格分层与依赖倒置（`AGENTS.md` 硬约束）：**
   - 领域契约（`src/atlasrag/domain/`）基于不可变 Pydantic v2 `FrozenModel` 定义。
   - LangGraph 编排图与节点（`src/atlasrag/graphs/`）严禁持有依赖实例或编写 SQL、Redis、HTTP 通信代码；所有基础设施和模型能力均通过 `Application`/`Service` 注入。
   - 仓储层（`src/atlasrag/repositories/postgres/`）禁止自动提交事务（auto-commit），所有写操作原子性由单元工作（UoW）统一控制。
2. **`One RAG Engine, One Runtime Owner`（`ADR-001`）：**
   - 离线本地向量/重排模型占用 `~4.6–4.9 GiB` 显存，不允许多个 CLI/HTTP 进程并存双持。机器级互斥通过 [`RuntimeOwnershipLock`](../../src/atlasrag/runtime/ownership.py)（Linux `FLOCK` + `/proc/<pid>/fdinfo`）实现，服务生命周期与排队控制统一收口于 [`ApplicationCoordinator`](../../src/atlasrag/runtime/coordinator.py) 与 [`RuntimeGate`](../../src/atlasrag/runtime/gate.py)。
3. **技术重试下沉、语义重试留图（`AGENTS.md` Rule 10）：**
   - 网络瞬断或启动期连接重试归属下层 Provider / Runtime；因证据不充分引起的 Query Rewrite 重试归属 `RagCoreSubgraph` 状态机与预算门禁控制。

---

## 二、五大架构视图与源码对应关系

### 2.1 系统总体架构 (`01_overall_system_architecture`)

![AtlasRAG Overall System Architecture](../assets/architecture/01_overall_system_architecture.png)

> 矢量源件：[`01_overall_system_architecture.svg`](../assets/architecture/01_overall_system_architecture.svg) · Mermaid 源码：[`01_overall_system_architecture.mmd`](../assets/architecture/01_overall_system_architecture.mmd)

- **接入面隔离：** 当前版本交付同源静态 Web Demo（`web_*` 页面内存会话）与运维 CLI（`/api/v1/control/*` Bearer 鉴权）；未来企业级 MCP（`mcp_*`）定位为独立外部服务商交付层（Stage 13 `Future Work`）。
- **数据平面三件套明确分工：** PostgreSQL `17.8`（**不使用 `pgvector`**）仅承担结构化规范事实源与版本槽位；Milvus `v2.6.20` (`atlas_chunks`, `enable_dynamic_field=false`) 专职 Dense HNSW + BM25 稀疏混合检索引擎；Redis `8.2.10` 承担精确请求级 Query Cache 与 `TEXT_PARENT` Parent Context Cache。

### 2.2 文档摄取、`representation-v2` 构建与同步发布流 (`02_ingestion_and_indexing_flow`)

![Ingestion and Indexing Flow](../assets/architecture/02_ingestion_and_indexing_flow.png)

> 矢量源件：[`02_ingestion_and_indexing_flow.svg`](../assets/architecture/02_ingestion_and_indexing_flow.svg) · Mermaid 源码：[`02_ingestion_and_indexing_flow.mmd`](../assets/architecture/02_ingestion_and_indexing_flow.mmd)

- **版本槽位与指纹驱动恢复：** `pipeline_fingerprint` 对嵌入模型版本、解析/分块版本（`chunker-v7`）、表示版本（`representation-v2`）与 Milvus Schema 做规范 SHA-256 摘要。启动发现库内与配置指纹不一致时，自动阻断服务（`RuntimeMode.BLOCKED`），直至 `atlasrag recover` 完成新修订重算、Exact-Set 比对与旧向量零残留清除。
- **为什么仅对 `TABLE` 做 `representation-v2`：** [`RepresentationBuilder`](../../src/atlasrag/services/indexing/representation.py) 仅在表格渲染字符串前拼接 `' > '.join(section_path)` 面包屑，使 `BGE-reranker-v2-m3` 对表格归属章节具备明确上下文识别能力（受测 `Sub-1`: `0.218503 -> 0.959762`），同时保留 `TEXT_CHILD` 原文以防无谓的负样本误召回。

### 2.3 RAG 查询执行、重排与安全路由 (`03_rag_query_execution_flow`)

![RAG Query Execution Flow](../assets/architecture/03_rag_query_execution_flow.png)

> 矢量源件：[`03_rag_query_execution_flow.svg`](../assets/architecture/03_rag_query_execution_flow.svg) · Mermaid 源码：[`03_rag_query_execution_flow.mmd`](../assets/architecture/03_rag_query_execution_flow.mmd)

- **单次查询构造与无重复重写的本地重试（`subgraph.py` / `routing.py`）：** `construct_query` 仅在入口执行一次（生成 `base_local_request`）；当 `route_local_evidence` 返回 `RETRY_LOCAL`（`max_retries = 1`）时，路由进入 **`prepare_retry -> local_evidence`**：仅在存在 `filters.file_name` 时放宽 `file_name` 过滤并针对 `AMBIGUOUS` 恢复 `base.original_query`，**不会回跳 `QueryConstructionService` 触发二次付费 LLM 重写**。
- **确定性充分性门控（`DeterministicSufficiencyProfile`）：** 交叉编码器（`BGE-reranker-v2-m3`）分支按固定排序截断阈值判定：`top_score >= 0.50` -> `SUFFICIENT`、`0.20 < top_score < 0.50` -> `AMBIGUOUS`、`top_score <= 0.20` -> `INSUFFICIENT`（纯 `RRF` 回退排序按 `fusion_score >= 0.03` 判定）。**这些边界是经实验标定的检索排序阈值，而非校准后的概率值。**
- **本地优先与主动保留的 Web 分支：** 生产图中仍保留完整活跃的 `WEB` 回退分支（`SearxngSearchProvider` -> `SafeHttpFetcher` -> Cleaned Web Evidence -> `build_answer_input` -> `answer` / `safe_failure`），仅**实时外网搜索验收**依据 `ADR-003` 明确延期（`DEFERRED`）。
- **严格本地防线与精确缓存：** 仅当 `execution_facts.web_invoked == False`、无降级且写栅栏 token 有效时，`SessionQueryCache` 才将已校验 `FinalResponse` 回写 Redis；一旦涉及 Web 检索或降级回答，强制保持不缓存。
- **诚实溯源协议：** `TEXT_PARENT` 原生不具有单一子锚点，`ParentContextService` 严格输出 `source_anchor=None`；`TABLE` 保留 `heading`、`sheet_name`、`page_number`、`cell_range` 等结构定位；前端 `CitationResolver` 与零 `innerHTML` DOM 渲染严格对齐，绝不伪造锚点或 `file://` 超链接。

### 2.4 单进程运行时所有权与 HTTP 服务控制 (`04_runtime_and_application_architecture`)

![Runtime and Application Architecture](../assets/architecture/04_runtime_and_application_architecture.png)

> 矢量源件：[`04_runtime_and_application_architecture.svg`](../assets/architecture/04_runtime_and_application_architecture.svg) · Mermaid 源码：[`04_runtime_and_application_architecture.mmd`](../assets/architecture/04_runtime_and_application_architecture.mmd)

- **维护锁、并发控制与排空机制：** 任何 `sync` / `recover` 运维操作进入 `MaintenanceLease` 前，先阻塞新查询准入并等待 `active_queries == 0`；[`ResourceGuard`](../../src/atlasrag/runtime/resources.py) 通过单运行时并发信号量降低同卡 GPU 并发资源竞争；停机时 `atlasrag stop` 向 `/api/v1/control/shutdown` 鉴权请求后，仍会结合 `/proc/<pid>` 与落盘回执核验 `CLEAN_SHUTDOWN`。
- **Pure ASGI 安全边界：** 未使用存在请求体流式干扰风险的 Starlette `BaseHTTPMiddleware`，而是以纯粹 ASGI 外壳校验 Loopback `Host` / `Origin` / `Referer` 与 `X-AtlasRAG-Client`，并由单一协程 `_watch_http_disconnect` 监听客户端 `AbortController` 断连并等待服务端资源 settled 释放。

### 2.5 未来企业级 MCP 安全集成边界 (`05_future_mcp_integration_boundary`)

![Future MCP Integration Boundary](../assets/architecture/05_future_mcp_integration_boundary.png)

> 矢量源件：[`05_future_mcp_integration_boundary.svg`](../assets/architecture/05_future_mcp_integration_boundary.svg) · Mermaid 源码：[`05_future_mcp_integration_boundary.mmd`](../assets/architecture/05_future_mcp_integration_boundary.mmd)

- **面向 `ADR-003` 的外部交付约束（`Future Work` 虚线隔离边界）：** Stage 13 企业级 MCP 交付已全权交由外部服务商实施，必须在与 `v1.0.0` 已交付核心物理/逻辑区分的未来边界内，按序补齐 **Trusted Authorization -> Effective Scope -> Authorized Retrieval/Cache（Dense + BM25 等价硬前置过滤与 `domain_epoch` 缓存）-> Canonical PG Revalidation -> Structured Evidence Publication**（含 `Domain ACL` 与全量 `Milvus Schema` 迁移动作），同时**物理及契约层面彻底切断外网搜索（禁止 `search_external_evidence`、禁止本地不足隐式回退 SearXNG、禁止内部查询外泄、禁止查询重写或托管生成）**。完整交付要求见 [`AtlasRAG_MCP开发技术交接文档.md`](../handover/AtlasRAG_MCP开发技术交接文档.md)。
