# AtlasRAG 求职作品集与简历工程总结 (`RESUME_PROJECT`)

> **语言版本：** **简体中文** | [English](RESUME_PROJECT.en.md)
> **适用岗位：** AI 应用架构师 / RAG 系统工程师 / 大模型后端工程师 / AI 基础设施研发工程师
> **数据口径说明：** 下文所有指标、模型修订版本、缓存耗时与显存数据均来自仓库实证日志与闭环审计文档，未经任何夸大或外推。

---

## 一、项目一句话定位（One-Liner）

**AtlasRAG（`v1.0.0 — Local-First RAG`）** 是一套架构强约束、单进程运行时受控的本地优先（Local-First，本地嵌入与重排全离线运行，查询重写与生成按需调用受预算保护的 `DeepSeek` API，并在生产图中保留 SearXNG 实时外网回退分支而于 Stage 12 延期外网验收）混合检索增强生成系统：融合 PostgreSQL `17.8` 规范存储、Milvus `v2.6.20` Dense HNSW + BM25 混合索引、离线 CUDA `Qwen3-Embedding-0.6B` / `BAAI/bge-reranker-v2-m3`、Redis `8.2.10` 会话隔离与写栅栏双缓存、LangGraph 纠错路由与零 `innerHTML` 同源知识工作台，通过受控可复现实验改善受测结构化表格检索表现，并提供带规范出处的回答。

---

## 二、标准简历项目描述（STAR 写法 · 中长版 & 精简版）

### 版本 A：标准 AI/RAG 核心研发简历条目（可直接排版入简历）

> **AtlasRAG · 本地优先混合检索增强生成（RAG）系统架构与全栈工程交付**（独立核心设计 / Stage 0–12，Python 3.11 + FastAPI + LangGraph + PostgreSQL + Milvus + Redis + CUDA）
>
> - **系统架构与单运行时治理（Situation & Task）：** 针对消费级 GPU（`RTX 3070 8GB`）下离线模型并发竞争、版本重建缓存污染、表格分块语义断裂等工程痛点，制定分层硬约束契约（Graph 节点零 SQL/HTTP 依赖，Repository 禁自动提交）与 `One RAG Engine, One Runtime Owner` 单进程控制架构，串联摄取解析（Docling / MinerU）、混合检索、重排生成、CLI 运维及知识工作台（当前版本面向受控本地运行，不实现 Domain ACL）。
> - **混合检索与表格表示 A/B 实证优化（Action）：** 构建 PostgreSQL `17.8`（规范事实源，非 `pgvector`）+ Milvus `v2.6.20`（`Qwen3-Embedding-0.6B` `1024` 维 HNSW + BM25 -> RRF `rrf_k=60`）+ CUDA `BAAI/bge-reranker-v2-m3` 管线与父上下文精确回溯（`TEXT_PARENT` 保留 `source_anchor=None`、`TABLE` 保留 `SourceAnchor`）。针对受测表格脱离标题导致重排误判的问题，设计受控 CUDA A/B 实验确立 **`representation-v2`**（仅对 `TABLE` 拼接 `' > '.join(section_path)` 面包屑），在不调整充分性阈值（`0.50 / 0.20`）的前提下，将 `Sub-1` 表格重排得分从 `0.218503`（`AMBIGUOUS`）提升至 **`0.959762`（`SUFFICIENT`）**，且 5 组负向对照全部保持 `< 0.05`（受测面板未出现假阳性扩张）。
> - **栅栏隔离缓存、安全服务与断连结算（Action）：** 实现 `SessionQueryCache`（`atlasrag:query:{session_id}:{runtime_fp}:{request_hash}`）与 `CacheFreshnessBarrier` 写栅栏防污机制（仅缓存本地可信无降级响应，配置变动自动 `BLOCKED` 至 `atlasrag recover` 重建核验）；基于纯 ASGI 中间件实现 loopback Host/Origin 校验、CLI 控制面 `0o600 control.token` Bearer 隔离、零 `innerHTML` DOM 安全渲染及 `AbortController` + `_watch_http_disconnect` 取消 settled 清理。
> - **可量化工程交付与质量结果（Result）：** 在真机 `RTX 3070 8GB` 上完成 Live Chromium + `deepseek-flash` 全链路验收（Live Run 3 历史记录为 `PARTIAL_FAILURE`，经 `F12-FINAL-02` 裁决及 `7/7` 零付费实卡验收通过；查询结束后实测 VRAM **`4,923 MiB`**，8 次付费请求全额结算共 `2,927` tokens / `$0.001132236`），Redis 同会话缓存实现 **`~535x`（`2,712.66 -> 5.07 ms`）** 与 **`~206x`（`1,388.81 -> 6.75 ms`）** 端到端加速并严格通过跨会话隔离验证；Stage 9 `50` 篇 ArXiv PDF + `DeepEval 4.2.4` 面板（评测覆盖进度 `43/100` 项指标-用例，预算触顶停机）取得 **Faithfulness `0.9917`（`20/20`）、Answer Relevancy `0.9273`（`20/20`）**；合并前后远端 CI & Integration 累计 **`36/36` Jobs 全部通过**，Stage 12 浏览器 E2E **`59/59 passed`**（`local-first-7` 范围经审计通过，原 8 场景及实时联网 `Sub-6` 透明标注环境延期并沉淀企业纯本地 MCP 技术交接手册）。

### 版本 B：紧凑精简版（适合一页纸高密度简历 4 条要点）

1. **架构与运行时治理：** 基于领域驱动契约、`LangGraph 1.2.15` 与 Linux `FLOCK` 单运行时锁构建端到端 Local-First RAG 系统，实现 PG `17.8`（规范存储）+ Milvus `v2.6.20`（HNSW+BM25）+ Redis `8.2.10` 统一编排与 `ResourceGuard` GPU 并发资源治理（`RTX 3070` 查询后实测显存 `4,923 MiB`）。
2. **表格检索表征消融优化：** 通过真实 CUDA `BGE-reranker-v2-m3` A/B 实验定位受测表格缺失章节语义盲区，落地 `representation-v2`（`TABLE` 拼接章节面包屑、`TEXT_CHILD` 保持原文），冻结阈值下将 `Sub-1` 重排得分从 `0.218503` 提升至 **`0.959762`**，并完成 `v1 -> v2` 精确集合核验重建与陈旧缓存自动失效。
3. **高可靠缓存与安全传输：** 设计带写栅栏与局部可信门禁的 Redis 会话隔离 Query/Parent Cache，实测实现 **`~535x` / `~206x`** 端到端延迟压缩与严格会话隔离；基于纯 ASGI 安全中间件、零 `innerHTML` 原生 SSE 客户端与断连清理监管保障 `59/59` Chromium 安全交互测试通过。
4. **严格实证评测与工程交接：** 主导 Stage 9（`50` 篇 PDF + DeepEval 局部面板 `43/100` 覆盖，`Faithfulness 0.9917` / `Answer Relevancy 0.9273`）及 Stage 12 实盘（Live Run 3 `PARTIAL_FAILURE` -> `F12-FINAL-02` 裁决 + `7/7` 零付费实卡验收，累计 **`36/36`** 远端 CI/Integration 绿灯），并输出面向外部服务商的企业级纯本地知识库 MCP 技术交接规格。

---

## 三、技术能力词云映射

- **LLM / RAG 核心技术：** Hybrid Retrieval（Dense HNSW + BM25）、Reciprocal Rank Fusion (`RRF`)、Cross-Encoder Reranking (`BAAI/bge-reranker-v2-m3`)、Embedding (`Qwen3-Embedding-0.6B`)、Parent-Child Chunking (`chunker-v7`)、Table Contextualization (`representation-v2`)、Sufficiency Gating & Corrective Routing、Citation Grounding (`[L*]/[W*]`)、DeepEval (`Faithfulness` / `Answer Relevancy`)。
- **后端、运行时与工程质量：** Python `3.11`（`asyncio`, Pydantic v2 strict `FrozenModel`）、FastAPI / Pure ASGI Security Middleware、Incremental SSE (`ReadableStream`)、Linux `FLOCK` + `/proc` Process Supervision、`AbortController` Disconnect Settlement、PostgreSQL `17.8` + Alembic、Milvus `v2.6.20`、`Redis` Cache Fencing、`mypy --strict`、`ruff`、Playwright Chromium E2E、GitHub Actions CI/Integration。

## 企业级 MCP 知识服务

稳定版 v1.0.0 的知识工作台与 CLI 提供经审阅的问答。[企业级 MCP 服务分支](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp) 独立维护，通过 HTTP 提供带规范出处的本地检索证据。

HTTP 工具 `search_domain_docs` 从已验证 JWT 得出有效域、密级上限和文档 ACL 主体。Dense 与 BM25 两路检索均前置过滤授权修订。PostgreSQL 在证据展开与发布前复验规范来源。共享运行时通过协调器准入，复用本地 Qwen3 与 BGE。
