# AtlasRAG

**面向复杂文档的证据驱动型知识检索、问答与 MCP 服务系统**

简体中文 | [English](README.en.md)

[![v1.0.0](https://img.shields.io/badge/version-v1.0.0-225a9e)](https://github.com/Melon235/AtlasRAG/releases/tag/v1.0.0)
[![Python 3.11](https://img.shields.io/badge/Python-3.11-346796)](pyproject.toml)
[![MIT License](https://img.shields.io/badge/license-MIT-267567)](LICENSE)

**从多格式文档到可追溯、可验证的知识问答。**

![AtlasRAG 知识工作台中的已审阅回答、文档引用和检索轨迹](docs/assets/workbench/01-workbench-overview.png)

*真实工作台和 SSE 接口，使用合成知识库与确定性提供方进行零付费截图。* [截图与采集说明](docs/workbench.md)

## 项目概览

AtlasRAG 把文档正文和结构化表格构建为可检索的知识库，为独立问题提供已审阅的回答，并给出引用所对应的原始文件与可用锚点。在 Web 工作台或 CLI 中，可选择检索范围并检查执行结果。Local-First 覆盖本地存储、索引、检索、重排、缓存和运行治理。常规未命中查询可使用配置的托管 DeepSeek 完成查询构造与回答生成。

稳定版 v1.0.0 的知识工作台与 CLI 提供经审阅的问答。[企业级 MCP 服务分支](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp) 独立维护，通过 HTTP 提供带规范出处的本地检索证据。

**当前分支包含企业级 MCP 知识服务实现。** [集成指南](docs/mcp/README.zh-CN.md) · [工具契约](docs/mcp/tool-contract.md) · [功能验证](docs/mcp/verification.md)

## 工程挑战与设计目标

| 问题 | 设计目标 |
| --- | --- |
| 多格式文档结构不同，表格行脱离章节后容易失去语义 | 保存规范证据与锚点，并为检索构造独立表征 |
| 查到候选材料不一定足以回答问题 | 先判定证据充分性，再选择有限纠错或生成，并审阅输出 |
| 文档更新、缓存复用和并发维护可能产生过期回答 | 以发布修订为权威，校验索引集合并隔离会话缓存 |

## 系统架构

![AtlasRAG 应用、统一运行时、知识构建与问答管线](docs/assets/portfolio/architecture.svg)

工作台、CLI 与 API 共享同一运行时。知识构建发布可验证的修订，查询侧按当前修订检索。符合条件的精确会话缓存命中直接返回已审阅回答。[架构详解与四张专题图](docs/assets/portfolio/README.md)

## 六项技术贡献

### 1. 复杂文档知识构建

**问题。** PDF、Office 文档和纯文本的结构差异使统一切分容易丢失来源。

**设计与实现。** PDF 经 MinerU 解析，可由 Docling 兜底，DOCX/XLSX 由 Docling 处理，Markdown/TXT 原生解析。规范元素进一步构建父子文本块和带原始锚点的 `TableSlice`。PostgreSQL 保存权威记录，Milvus 保存派生索引。

**证据与取舍。** 验证语料覆盖文本与表块，展示了上下文和表格锚点各自的引用边界。[构建与索引](docs/assets/portfolio/README.md#知识构建)

### 2. 混合检索与表格上下文

**问题。** 表格只保留列名和单元格时，重排模型可能无法关联查询中的主题。

**设计与实现。** Qwen3 嵌入驱动 Milvus HNSW 稠密检索，与 BM25 稀疏检索经 RRF 融合，再由 BGE 交叉编码器重排。`representation-v2` 为检索表征加入章节路径。

**证据与取舍。** 受控 CUDA BGE A/B 中，指定表格查询的相关性得分由 **0.218503** 提高至 **0.959762**，保留原判定阈值。[实验条件与对照](docs/experiments/EXPERIMENT_REPORT.zh-CN.md)

### 3. 证据驱动的 RAG 编排

**问题。** 排名靠前的片段仍可能信息不足或存在歧义。

**设计与实现。** 构造查询后执行本地混合检索，回读规范父文本及表格证据，确定性判断充分性。可进行有限的补充检索。生成阶段根据证据组装输入，随后审阅回答并解析引用。

**证据与取舍。** 本地证据不足时路由受规则约束，详细设计记录可选 Web 证据分支和安全退出路径。[查询流程](docs/assets/portfolio/README.md#问答执行)

### 4. 知识一致性与会话缓存

**问题。** 索引重建和重复访问都必须遵循当前发布修订。

**设计与实现。** 修订管理、管线指纹与精确集合校验约束安全重建。Redis 分别负责父文本上下文和精确会话查询缓存。失效、写入栅栏和会话隔离限制可复用范围。

**证据与取舍。** 两组 SSE 配对观测分别为 **2712.66 → 5.07 ms**（约 **535×**）与 **1388.81 → 6.75 ms**（约 **206×**）。两次 HIT 均为零 LLM 调用。[缓存观测](docs/assets/portfolio/session-cache.svg)

### 5. 可靠运行时与知识工作台

**问题。** 查询和维护若各自加载模型、操作索引，容易发生资源竞争和状态漂移。

**设计与实现。** One RAG Engine, One Runtime Owner。`ApplicationComposition` 组装共享的本地 CUDA 模型，`ApplicationCoordinator` 结合 `RuntimeGate` 与 `ResourceGuard` 管理准入、维护和取消后的资源结算。FastAPI、CLI 与 SSE 提供统一入口。

**证据与取舍。** 工作台展示真实进度、引用和缓存状态。浏览器验证覆盖查询取消、后续恢复与跨会话隔离。[运行时](docs/assets/portfolio/README.md#统一运行时) · [工作台图集](docs/workbench.md)

### 6. 企业级 MCP 知识服务

**问题。** 调用方可进入某个业务域，却只获准读取其中部分文档。撤权后复用旧结果，可能泄露曾经可见的证据。

**设计与实现。** HTTP 工具 `search_domain_docs` 从已验证 JWT 得出有效域、密级上限和文档 ACL 主体。Dense 与 BM25 两路检索均前置过滤授权修订。PostgreSQL 在证据展开与发布前复验规范来源。共享运行时通过协调器准入，复用本地 Qwen3 与 BGE。

**证据与取舍。** Redis 证据缓存按权限隔离，键包含域纪元。命中仍须复验授权直至交付。独立目录模式使用发布清单、词法检索与进程内状态。[集成指南](https://github.com/Melon235/AtlasRAG/blob/stage/13-enterprise-mcp/docs/mcp/README.zh-CN.md)

## 选取的工程结果

| 测量 | 结果 | 对应范围 |
| --- | --- | --- |
| 表格上下文相关性 | 0.218503 → 0.959762 | 一个目标表格查询，受控 BGE A/B，重复 3 次 |
| 精确会话缓存 | 535× / 206× | 两个独立会话各一组 MISS/HIT SSE 配对 |
| DeepEval Faithfulness | 0.9917 | n=20 |
| DeepEval Answer Relevancy | 0.9273 | n=20 |

![表格上下文 A/B 相关性分数](docs/assets/portfolio/table-context.svg)

[缓存延迟图](docs/assets/portfolio/session-cache.svg) · [回答质量图](docs/assets/portfolio/answer-quality.svg) · [方法、样本、完整评测覆盖与限制](docs/experiments/EXPERIMENT_REPORT.zh-CN.md)

## 快速开始

在 Linux / WSL2 上准备 Python 3.11、uv、Docker Compose 和支持 CUDA 12.6 的 NVIDIA GPU。按照[启动指南](docs/web-demo-launch.md)配置本地基础设施、预置锁定模型并准备私有运行配置。运行配置包含知识目录和生成提供方凭据。

```bash
uv sync --frozen --group indexing-embedding
make infra-up
UV_NO_SYNC=1 make infra-wait migrate
uv run --no-sync atlasrag serve --config /path/to/atlasrag-runtime.json
# 在另一终端发布当前知识目录，再打开 http://127.0.0.1:8000/
uv run --no-sync atlasrag sync
uv run --no-sync atlasrag ask --stream "What does my knowledge base say about telemetry ports?"
```

使用 DOCX/XLSX 或 PDF 时，在依赖安装中加入指南列出的解析依赖组。

## 仓库与版本

| 路径 | 内容 |
| --- | --- |
| [src/atlasrag](src/atlasrag) | 文档构建、检索编排、运行时、CLI 和 Web 工作台 |
| [deploy/local](deploy/local) | 本地基础设施 |
| [tests](tests) · [benchmarks](benchmarks) | 工程验证与独立评测工具 |
| [docs](docs/README.md) | 启动、架构、实验、工作台和扩展说明 |

[**文档入口**](docs/README.md) · [v1.0.0说明](docs/releases/v1.0.0.zh-CN.md) · [变更日志](CHANGELOG.md) · [MIT 许可证](LICENSE)
