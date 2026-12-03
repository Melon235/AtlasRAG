# AtlasRAG 技术深度面试指南 (`INTERVIEW_GUIDE` · 17 专题精讲)

> **适用对象：** 技术面试官提问准备 / 候选取证与架构复盘（简体中文主讲稿）
> **严格原则：** 本指南中提及的所有文件、类名、阈值、缓存键模式与实测数值均逐一对应代码与结项账本，面试回答可直接锚定源码路径，绝不虚构指标或掩盖已知限制。

---

## 专题 1：整体架构边界与领域驱动分层治理 (`AGENTS.md` 硬规则)

- **核心追问：** *你们如何防止 LangGraph / FastAPI 快速原型后期变成一团乱麻？如何保证“文档规则”真正落地成代码约束？*
- **核心回答点：**
  1. **五层边界隔离：** Domain（纯 Pydantic v2 `FrozenModel`）<- Repositories/Providers（纯技术实现）<- Services（无状态/有注入业务能力）<- Application & Graphs（LangGraph 状态机编排）<- Runtime & Server（生命周期与传输）。
  2. **静态与契约门禁强制拦截：** 我们在 `tests/test_import_boundaries.py`、`tests/contract/test_state_prohibitions.py` 及 `tests/contract/test_stage1_scope.py` 中用 `AST` 和导入校验在 `make verify` 里自动检查：**Graph State 不准存客户端/依赖对象、Nodes 里不准写 SQL/Redis/HTTP、Repositories 禁止 auto-commit（`PostgresUnitOfWork` 托管事务）、生产代码禁止反向依赖 `tests/` 或 `benchmarks/`**。
  3. **异常不吞错，技术/语义重试分离：** 下层技术连接重试（如启动重连 DB/Redis）留在 `ApplicationComposition` 之下；因检索不足触发的改写重试留给 `RagCoreSubgraph` 并严格受预算计数约束（Rule 9 & Rule 10）。

---

## 专题 2：为什么采用 PostgreSQL 17.8（不用 `pgvector`）+ Milvus v2.6.20 + Redis 8.2.10？

- **核心追问：** *现在 `pgvector` 很流行，为什么还要引入 Milvus（外加 `etcd` 和 `MinIO`）增加运维复杂度？*
- **核心回答点：**
  1. **职责正交清晰：** PostgreSQL `17.8` 只做**规范事实源（Canonical Source of Truth）**，存储文档版本号 `current_revision_id` / `building_revision_id`、全量解析 `StoredElement`、`StoredChunk`（含不入检索的 `TEXT_PARENT` 原文）以及全局 `RuntimeMetadata`（`query_cache_invalidation_required`）。**项目未使用 `pgvector`**。
  2. **双路混合索引性能与原生 BM25：** Milvus `v2.6.20` (`atlas_chunks`, `enable_dynamic_field=false`) 通过 `Function(FunctionType.BM25)` 原生把 `sparse_text` 自动转为 `sparse_vector`，在同一 Collection 内并行支持 `1024` 维 HNSW 稠密检索与 BM25 稀疏检索，并提供 JSON 标量字段硬过滤。
  3. **Redis 8.2.10 负责毫秒级读热点与分布式写入栅栏：** 将重复精确查询（`5.07 ms`）与 `TEXT_PARENT` 父上下文回表开销从 PG/GPU 主链路剥离。

---

## 专题 3：`One RAG Engine, One Runtime Owner` 与资源独占锁实现

- **核心追问：** *为什么不允许同时运行一个常驻 `serve` HTTP 进程和独立后台 `sync` Worker 进程？*
- **核心回答点：**
  1. 在消费级 `RTX 3070 8GB` GPU 上，`Qwen3-Embedding-0.6B` + `BAAI/bge-reranker-v2-m3` 共同加载就占用 `~4.6–4.9 GiB` VRAM；两个进程各自初始化模型会显著放大 `CUDA OOM`（显存耗尽）与资源竞争风险。此外，后台改版索引若与在线查询并发，会导致 Milvus 与 Redis 状态撕裂。
  2. 通过 [`RuntimeOwnershipLock`](../../src/atlasrag/runtime/ownership.py)（基于 `~/.local/state/atlasrag/runtime.lock` 的 Linux `FLOCK` + 读取 `/proc/<pid>/fdinfo` 核验内核锁归属，而不相信内存布尔标志）强制实现**同机器同 UID 单所有权**。
  3. 所有运维动作（`sync` / `recover` / `stop`）通过受 `0o600 control.token` 保护的本地 `/api/v1/control/*` 接入同一个 [`ApplicationCoordinator`](../../src/atlasrag/runtime/coordinator.py)，由 [`RuntimeGate`](../../src/atlasrag/runtime/gate.py) 先阻塞新查询、等待 `active_queries == 0` 排空后进入 `MaintenanceLease`；GPU 调用受 [`ResourceGuard`](../../src/atlasrag/runtime/resources.py) 信号量有界控制。

---

## 专题 4：文档解析（Docling / MinerU）与结构化父子分块 (`chunker-v7`)

- **核心回答点：**
  1. **按格式分层解析：** `.md`/`.txt` 走轻量确定性原生解析，`.docx`/`.xlsx` 走 `Docling`，`.pdf` 默认 `MinerU` 并在布局/归一化异常时安全回退 `Docling`（Stage 9 诊断中曾真实暴露 `5` 篇复杂 ArXiv PDF 触发 `ProviderResponseError` 并如实记录）。
  2. **三类分块定位：** `TEXT_PARENT`（保留完整段落语境，不进向量库，只存在 PostgreSQL 与 Redis Parent Cache）、`TEXT_CHILD`（关联 `parent_id`，进 Milvus 检索）、`TABLE`（独立结构化分块，直接进 Milvus 并在 PostgreSQL 保留 `SourceAnchor`）。

---

## 专题 5：表格检索 `representation-v2` 为什么从 `0.2185` 跃升至 `0.9598`？

- **核心回答点（极具含金量的实证故事）：**
  1. **问题定位：** 在真实运行 `OD12-02` 用例 `Sub-1`（询问 Helios Gateway 遥测端口与维护窗口）时，Markdown 表格 chunk 内容孤立，交叉编码器 `BGE-reranker-v2-m3` 打分仅 `0.218503`（`AMBIGUOUS`，未过 `0.50` 门槛），而在无过滤条件时甚至排在另一篇文档后（Rank-2）。
  2. **克制方案与消融对比：** 我们**拒绝靠调低阈值作弊**，而是在真机 CUDA `BGE-reranker-v2-m3` 上做了 4 方案 × 3 次重复（`spread=0.0`）消融：比较 `A_raw` (`v1`)、`B1_breadcrumb_newline` (`' > '.join(section_path) + "\n" + table_text`)、`B2_headings_double_newline` 和 `B3_leaf_heading`。结果仅用叶子标题（`B3`: `0.416381`）上下文仍不够，而完整祖先面包屑 **`B1`** 直接跃升到 **`0.959762`**（在极难单维度词查询 `diag_maint_only` 也从 `0.024657 -> 0.727975`）。
  3. **为何保持 `TEXT_CHILD` 原文：** 正负向对照组证明 `B1` 仅增强 `TABLE` 就足以激活受测表格表现，同时 `5` 组负向干扰（含同文档缺字段干扰与 Web 专属 `RFC 6585` 问题）全部稳定在 `0.000080`–`0.043937`，避免受测面板出现假阳性扩张。

---

## 专题 6：`pipeline_fingerprint` 与 `runtime_fingerprint` 的精妙拆分

- **核心回答点（[`fingerprint.py`](../../src/atlasrag/config/fingerprint.py)）：**
  1. **`pipeline_fingerprint`（知识构建指纹）：** 只哈希影响入库向量与规范块结果的字段（`embedding_model_id/revision`、`tokenizer`、`loader/parser/chunker/representation` 版本、`embedding_dimension`、`bm25_analyzer`、`milvus_schema/index_version`）。一旦变化，说明磁盘/向量库里的旧索引已与当前配置语义不一致，启动自动进入 **`RuntimeMode.BLOCKED`**，迫使执行 `atlasrag recover` 全量重算和 Exact-Set 替换。
  2. **`runtime_fingerprint`（推理语义指纹）：** 只哈希 `reranker`、`query_model`、`generation_model`、检索/充分性/路由/引用/输出策略版本。切换重排模型或 Prompt 版本**不需要重新入库 Milvus**，只需通过 Redis Key (`atlasrag:query:{session_id}:{runtime_fingerprint}:{request_hash}`) 自动隔离旧推理结果，实现零代价灰度/平滑切换！

---

## 专题 7：双路混合检索、RRF 融合与 `LocalEvidenceProfile`

- **核心回答点（[`profile.py`](../../src/atlasrag/services/local_evidence/profile.py) & [`scope.py`](../../src/atlasrag/services/local_evidence/scope.py)）：**
  1. 首先由 `PublishedRevisionSnapshotService` 从 PostgreSQL 读取所有有效的 `(document_id, current_revision_id)` 对，并用 `RetrievalFilterCompiler` 把用户输入白名单过滤（`file_name`、`source_type`、`sheet_name`）+ `chunk_type in ["TEXT_CHILD", "TABLE"]` 安全转义为 Milvus 表达式，防止未提交/构建中的 `building_revision_id` 脏块泄漏。
  2. 并行执行 Milvus Dense HNSW（`top_k=20`）和 Sparse BM25（`top_k=20`），采用 `rrf_k=60` 做倒数排名融合（`minimum_rrf_score=0.03`），取最多 `20` 候选送入 GPU `BGE-reranker-v2-m3`，截断 `max_evidence=5` 后由 `ParentContextService` 去重合并回 `TEXT_PARENT` 或保留 `TABLE`。

---

## 专题 8：确定性充分性门控与 LangGraph 纠错路由

- **核心回答点：**
  1. `DeterministicSufficiencyProfile` 对交叉编码器分数使用固定排序截断阈值：`>= 0.50` -> `SUFFICIENT`、`0.20 < score < 0.50` -> `AMBIGUOUS`、`<= 0.20` -> `INSUFFICIENT`；若退回纯 `RRF` 排序则按 `fusion_score >= 0.03` 判定（上述阈值均属非校准检索排序截断值，而非概率估计）。
  2. `RagCoreSubgraph` 中 `construct_query` 仅在入口运行一次；[`CorrectiveRoutingService`](../../src/atlasrag/services/rag_core/routing.py) 触发 `RETRY_LOCAL`（`max_retries=1`）时经 `prepare_retry -> local_evidence` 清除 `filters.file_name`（仅当原过滤非空时）并在 `AMBIGUOUS` 下恢复 `base.original_query`，**不会**重新调用 `QueryConstructionService` 进行二次重写；若仍不足则进入生产图中主动保留的 **`WEB`** 分支（实时外网验收已在 Stage 12 `local-first-7` 下批准延期，而在未来 Stage 13 企业 MCP 交付层中须按 `ADR-003` 物理/契约禁止）。

---

## 专题 9：Redis Session Query Cache 精确哈希、写栅栏与防污门禁

- **核心回答点（[`keys.py`](../../src/atlasrag/providers/cache/keys.py), [`session.py`](../../src/atlasrag/services/cache/session.py), [`cache_freshness.py`](../../src/atlasrag/runtime/cache_freshness.py)）：**
  1. **精确缓存 vs 语义缓存：** 当前采用严格防跨会话错答的精确哈希缓存 `atlasrag:query:{session_id}:{runtime_fingerprint}:{request_hash}`（含安全字符校验，禁冒号和控制字符）。实测将 Session A 端到端耗时从 `2,712.66 ms` 压至 `5.07 ms`（`~535x`），Session B `1,388.81 -> 6.75 ms`（`~206x`），跨会话首问严格 `MISS`。
  2. **并发重建期在飞写污染怎么防？** 借助 `QUERY_WRITE_FENCE_KEY` 与 PostgreSQL `runtime_metadata.query_cache_invalidation_required` 协同：知识库同步或恢复期间，Coordinator 先吊销（`revoke`）写栅栏、清退旧键并轮换新栅栏；先前拿到旧栅栏的在飞旧请求回写时发现校验不匹配即被自动丢弃。
  3. **本地可信门禁：** 当 `execution_facts["web_invoked"]` 为 `True` 或出现未知来源/降级时，`cache_write` 节点强制 Bypass，绝不让不确定的外部网页内容污染本地高置信缓存。

---

## 专题 10：为什么 `TEXT_PARENT` 必须保留 `source_anchor=None`？（`F12-FINAL-02` 复盘）

- **核心回答点：**
  1. Live Run 3 在 `Sub-8` 记录了 `PARTIAL_FAILURE`——不是后端出错，而是验收脚本 `wpb1_runner.py` 错要求所有本地 `[L*]` 引用都必须有非空 `source_anchor`。
  2. 架构设计中，[`ParentContextService`](../../src/atlasrag/services/local_evidence/parent_context.py) **故意且显式**将 `TEXT_PARENT` 的 `source_anchor` 设为 `None`（一个父章节可能横跨多页、多段，只有 `section_path` 是真实可靠的）；而 `TABLE` 精准保留 `SourceAnchor`（如 `heading="Telemetry & Ports"`）。**如果硬塞一个第一页锚点或凑一个页码，就属于架构级的虚假溯源**。因此我们在 `F12-FINAL-02` 选择修正测试断言而非篡改生产代码，再辅以 `7/7` 零付费实卡 Chromium 跑通全绿。

---

## 专题 11：FastAPI Pure ASGI 安全中间件 vs Starlette `BaseHTTPMiddleware`

- **核心回答点（[`server/app.py`](../../src/atlasrag/server/app.py)）：**
  1. `BaseHTTPMiddleware` 在处理流式响应（SSE）和大请求体异常时存在已知的内部缓冲、TaskGroup 异常包裹以及打断底层 `request.receive` 断连感知的隐患。
  2. 我们编写了纯 ASGI 中间件栈：外层 `_LocalSecurityMiddleware` 拦截非 Loopback `Host`、校验同源 `Origin`/`Referer` 并强制业务端携带 `X-AtlasRAG-Client`；内层 `_RequestBodyLimitMiddleware` 在收到流片段时即计数拦截超时/超大数据包（`413 PAYLOAD_TOO_LARGE`）。同时彻底关闭 `/docs`、`/redoc` 与 `/openapi.json`，并将控制面 `/api/v1/control/*` 单独收口至 `0o600` 文件 `control.token` 的 Bearer 鉴权下，浏览器侧零感知、零暴露。

---

## 专题 12：Browser `AbortController` 到服务端 GPU/DB 取消的完整结算链路

- **核心回答点：**
  1. 浏览器点击 `Cancel` 触发 `AbortController.abort()` 切断 `POST /api/v1/query/stream` 的 Fetch `ReadableStream`。
  2. 服务端不再使用多处竞争消费 `receive`，而是由单一权威协程 `_watch_http_disconnect` 监听 `http.disconnect` 并触发 `DisconnectSignal`。
  3. 关键底层调用（如 Milvus 同步客户端封装与写入步骤）通过 `asyncio.shield` 与 `InFlightTaskRegistry` 等待 **settled（物理善后完成后再释放租约与 GPU 信号量）**，既防止下一个请求遇到脏池/半残锁（实测 Run 3 `Sub-7` `barrier_cancelled=1` 后 `Sub-8` 次轮即健康返回），又在 UI 用显式黄色横幅如实告知“底层释放中/终止时刻未强保证数据库副作用即时完成”。

---

## 专题 13：Zero-`innerHTML` 原生安全前端设计与增量 SSE 解析

- **核心回答点（[`app.js`](../../src/atlasrag/server/web/app.js)）：**
  1. 为在前端 DOM 渲染路径上阻断 LLM 输出（含知识库间接提示注入内容）触发同源 XSS，前端**零使用 `innerHTML`**、无第三方重型前端框架，全部通过原生 `document.createElement` + `.textContent` 构建节点（经 Stage 12 Node/Chromium 对抗回归测试验证）。
  2. `[W*]` 外部引用链接严格限制协议白名单（仅允许规范 `http:`/`https:` 且附带 `rel="noopener noreferrer"`，拦截 `javascript:`、`data:`、`file://` 与内嵌 userinfo）。
  3. 增量 SSE 解析手动处理字节块边界下的致命 UTF-8 解码、`\r\n`/`\n`/`\r` 换行差异及服务端心跳，且直接打包进 Wheel 包 `package-data` (`importlib.resources`)。

---

## 专题 14：Stage 9 实验洞察——为什么 `Hit@1 = 1.0` 不代表 RAG 就行了？

- **核心回答点：**
  1. Stage 9 `50` 篇真实 ArXiv PDF 诊断上，Dense / BM25 / Fusion / Reranker 全部取得了 `Hit@1 = 1.0`（耗时分别是 `73.79 / 18.27 / 12.25 / 349.72 ms`）。这说明中小体量、强区分度的文档集在**文档级命中**上极易“满分饱和”，无法作为评估优化的尺子。
  2. 转入 `DeepEval 4.2.4` `20` 题生成评估后，虽然 `Faithfulness=0.9917`（`20/20`）、`Answer Relevancy=0.9273`（`20/20`），但已测 3 例 `Contextual Relevancy` 却仅 `0.2587`（最低 `0.0822`），揭示“找对了文档，但塞给 LLM 的上下文窗口仍含大量冗余信息”。同时我们坚守预算护栏（达 `$0.787 / $0.80` 止损），将未测的 Precision/Recall 如实标 `NOT_EXECUTED (null)` 而非伪造低分/零分。

---

## 专题 15：成本账本防失控与 RTX 3070 8GB 实机硬件预算管理

- **核心回答点：**
  1. 针对外部计费 API（`DeepSeek`），Stage 9 与 Stage 12 WP-B 均设计了“**预扣准入 + 原子结算（Pre-send Admission & Settlement）**”，拒绝盲发无上限并发，Run 3 共消耗 `2,927` tokens、仅 **`$0.001132236`**，做到每分钱与每条请求状态可对齐。
  2. `RTX 3070 8GB` 实测单跑加载双模型占 `4,894 MiB`、查询结束后实测 VRAM 为 `4,923 MiB`（剩 `>3 GiB` 缓冲），但在 `8 GiB` WSL2 主机上 Docker 栈 + 模型叠加 RAM 达 `5,233 MiB` 并动用了 `1,658 MiB` Swap，因此文档工程规范里诚实推荐用户使用 `16 GiB+` 主机内存。

---

## 专题 16：为什么延期 `Sub-6` 实时联网搜索，并将企业 MCP 限定为“严格仅本地知识库”？

- **核心回答点（[`ADR-003`](../architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)）：**
  1. **实事求是的技术收敛：** 测试环境中外部网络与代理对公网/SearXNG 存在环境性阻断；我们保留并单测覆盖了 `SearxngSearchProvider`、`SafeHttpFetcher`、`WebEvidenceRunner` 等现有组件，同时透明申报 `Sub-6` (`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`)，不拿脆弱的偶发通断伪造全通，亦诚实标明原 8 场景 `NOT PASSED`、批准 `local-first-7`。
  2. **企业数据安全合规必然：** 在将 Stage 13 企业数据平台 MCP 委外开发时，任何企业内网内部知识库若在本地 `INSUFFICIENT` 时自动把用户内网提问透传到公网 SearXNG，都将构成严重数据泄露（Shadow Exfiltration）。因此 `ADR-003` 明文封死：**外部 MCP 禁止暴露外网搜索工具、禁止本地不足隐式联网回退、禁止查询与证据外传**。

---

## 专题 17：如果外部团队接手做 Stage 13 Enterprise MCP，最核心的架构改动是什么？

- **核心回答点：**
  1. **工具收敛：** 只暴露受控本地工具 `search_domain_docs`，入参受服务端 Zero-Trust Token 解析后的 `allowed_domains` 与 `classification` 约束，禁止相信调用方透传的未鉴权范围。
  2. **硬前置过滤（Hard Pre-Filter）与 Schema 迁移：** 当前 Milvus `atlas_chunks` 设了 `enable_dynamic_field=false`，且 `RetrievalFilterCompiler` 只有 `file_name` / `source_type` / `sheet_name`。外部团队必须新增 PG 字段与 Alembic 迁移，并按新 `milvus_schema_version` 重建索引，在 Dense/BM25 搜索执行**之前**强制下推 ACL 标量过滤（绝不能先检索再后过滤）。
  3. **Domain Epoch 权限感知缓存与会话隔离：** `mcp_*` 会话命名空间完全独立于 `web_*`；Evidence Cache 键必须包含主体权限范围哈希与动态 `domain_epoch`，一旦某部门文档权限回收，立即拨动 epoch 作废旧缓存，并配合 PostgreSQL 规范二次核验防止越权缓存串读。
