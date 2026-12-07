# AtlasRAG 知识工作台

简体中文 | [English](README.en.md)

AtlasRAG 把本地 PDF、Office 文档、Markdown 和文本构建成可检索的知识库。读者可以在工作台提问，再沿回答中的引用定位支撑结论的正文或表格。

## 功能总览

| 入口 | 能做什么 |
| --- | --- |
| v1.0.0 工作台与命令行 | 按文件等条件提问，查看经审阅的回答、引用和检索轨迹。 |
| 知识库维护 | 解析文档、发布通过校验的修订，并重建派生索引。 |
| [企业级 MCP 扩展](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp) | 通过独立分支维护的 HTTP 工具，读取权限范围内的结构化本地证据。 |

## 系统架构

![系统架构](docs/assets/portfolio/architecture.zh-CN.svg)

嵌入与重排在本地运行。工作台常规缓存未命中时，可调用已配置的托管 DeepSeek 构造查询与生成回答。MCP 扩展的检索限于本地知识库。[架构与执行流程](docs/assets/portfolio/README.md)

## 六项技术贡献

### 1. 按文档结构构建证据

规范元素进入父子文本块或表格切片。PostgreSQL 保存原文及可用锚点，Milvus 按修订索引子块和表格。 [实现源码](src/atlasrag/services/ingestion)

### 2. 让表格行带上章节语境

同一列名可能出现在不同章节。构建表格检索文本时，系统在表格前加入章节路径，供稠密检索、BM25 和 BGE 重排使用。引用仍指向原始表格。 [实现源码](src/atlasrag/services/indexing/representation.py)

### 3. 用证据充分性决定下一步

系统融合候选、重排并回读规范证据。证据有歧义时可复用原查询进行一次本地补检；可选外网分支独立路由。生成后的回答经过审阅和引用解析。 [实现源码](src/atlasrag/services/rag_core/routing.py)

![用证据充分性决定下一步](docs/assets/portfolio/query-flow.zh-CN.svg)

### 4. 把缓存复用限定在有效修订内

发布前核对索引块集合。父文本缓存按修订复用，回答缓存按会话、运行时和精确请求隔离，写入前检查栅栏，防止重建期间的旧结果进入缓存。 [实现源码](src/atlasrag/services/cache)

### 5. 让查询与维护共用一个运行时

工作台和 CLI 复用本地 Qwen3 与 BGE。协调器控制查询准入并在维护前排空活动任务；工作台通过 SSE 展示进度、引用和缓存状态。 [实现源码](src/atlasrag/runtime/composition.py)

### 6. 按调用方权限交付 MCP 证据

扩展分支的 HTTP 工具 `search_domain_docs` 从已验证 JWT 确定调用方权限。共享运行时按授权修订过滤两路检索，并在交付缓存证据前复验权限与来源。独立目录模式使用清单、词法检索和进程内缓存。 [实现源码](https://github.com/Melon235/AtlasRAG/blob/stage/13-enterprise-mcp/src/atlasrag/mcp/service.py)

![按调用方权限交付 MCP 证据](docs/assets/portfolio/mcp.zh-CN.svg)

## 工作台与 RAG 工程结果

| 测量 | 结果 | 对应范围 |
| --- | --- | --- |
| 表格上下文相关性 | 0.218503 → 0.959762 | 一个目标表格查询，受控 BGE A/B，重复 3 次 |
| 精确会话缓存 | 535× / 206× | 两个独立会话各一组 MISS/HIT SSE 配对 |
| DeepEval Faithfulness | 0.9917 | 20 个用例均完成 |
| DeepEval Answer Relevancy | 0.9273 | 20 个用例均完成 |

![表格上下文 A/B 相关性分数](docs/assets/portfolio/table-context.zh-CN.svg)

[缓存延迟图](docs/assets/portfolio/session-cache.zh-CN.svg) · [回答质量图](docs/assets/portfolio/answer-quality.zh-CN.svg) · [方法、样本、完整评测覆盖与限制](docs/experiments/EXPERIMENT_REPORT.zh-CN.md)

DeepEval 共完成计划中 100 个指标与用例组合的 43 个。表中两项均值各覆盖该指标的全部 20 个问题。

## 工作台实景

![AtlasRAG 知识工作台中的已审阅回答、文档引用和检索轨迹](docs/assets/workbench/01-workbench-overview.png)

*真实工作台和 SSE 接口，使用合成知识库与确定性提供方进行零付费截图。* [截图与采集说明](docs/workbench.md)

## 快速开始

在 Linux / WSL2 上准备 Python 3.11、uv、Docker Compose 和支持 CUDA 12.6 的 NVIDIA GPU。按照[启动指南](docs/web-demo-launch.md)配置本地基础设施、预置锁定模型并准备私有运行配置。运行配置包含知识目录和生成提供方凭据。

```bash
uv sync --frozen --group indexing-embedding
make infra-up
UV_NO_SYNC=1 make infra-wait migrate
uv run --no-sync atlasrag serve --config /path/to/atlasrag-runtime.json
# 在另一终端发布当前知识目录，再打开 http://127.0.0.1:8000/
uv run --no-sync atlasrag sync
uv run --no-sync atlasrag ask --stream "知识库中如何描述遥测端口？"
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
