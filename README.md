# AtlasRAG

<p align="center">
  <strong>简体中文</strong> | <a href="README.en.md">English</a>
</p>

<p align="center">
  <img alt="Release v1.0.0" src="https://img.shields.io/badge/Release-v1.0.0_Local--First_RAG-0f766e" />
  <img alt="Python 3.11" src="https://img.shields.io/badge/Python-3.11-3776ab" />
  <img alt="License MIT" src="https://img.shields.io/badge/License-MIT-slate" />
  <img alt="Stage 12 Delivery" src="https://img.shields.io/badge/Stage_12-local--first--7_ACCEPTED-1d4ed8" />
  <img alt="Stage 13 MCP" src="https://img.shields.io/badge/Stage_13_MCP-External_Provider_Handover-b45309" />
</p>

> **架构强约束、单进程运行时受控的本地优先（Local-First）混合检索增强生成（RAG）系统** —— 将离线 CUDA 向量编码与交叉重排、PostgreSQL 17.8 规范存储、Milvus v2.6.20 混合检索、Redis 8.2.10 会话隔离缓存、LangGraph 纠错路由与零 `innerHTML` 同源 Web Demo 收敛为可审计、可复现的工程基线。（注：*Local-First 指核心检索、重排、缓存与运行时控制面均在本地受控运行，普通查询生成默认调用托管 DeepSeek API 并可能产生调用费用，而非全链路离线生成。*）

<p align="center">
  <img src="docs/assets/screenshots/01_sub1_filtered_local_miss.png" alt="AtlasRAG Web Demo — Real CUDA Retrieval & Grounded TABLE Citation" width="88%" />
</p>
<p align="center">
  <em>实测 Web Demo（Headless Chromium · Live Run 3）：基于真实离线 CUDA <code>Qwen3</code> + <code>BGE</code> 检索 <code>OD12-02</code> 合成验收语料，在 <code>file_name</code> / <code>source_type</code> 元数据过滤下命中 <code>TABLE</code> 分块并返回带锚点引用 <code>[L1]</code>。</em>
</p>

---

## 一、项目概览（STAR 工程叙事）

### 1.1 Situation · 背景与痛点
多格式企业知识文档（Markdown、TXT、DOCX、XLSX 表格、多版式 PDF）在实际检索问答中普遍面临三类工程痛点：
1. **结构化表格检索断裂：** 表格分块脱离所属章节标题后语义碎片化，易在交叉重排阶段得分偏低而被判为 `AMBIGUOUS`。
2. **运行时状态撕裂与显存竞争：** 若文档构建进程与在线查询进程各自持有独立数据库和 CUDA 模型实例，在 `8 GiB` 消费级显存环境下极易产生资源竞争，引发脏缓存跨版本残留、孤儿任务泄漏或停机不一致。
3. **原型黑盒与评测指标失真：** 检索与生成缺乏确定性路由门槛、诚实出处契约与费用账本，且评测中易出现“Hit@1 饱和掩盖上下文噪声”或将未执行指标误报为零的问题。

### 1.2 Task · 核心目标
在《[完整最终架构设计手册](docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md)》及 `ADR-001` / `ADR-002` / `ADR-003` 约束下，增量构建一套涵盖 **文档解析与索引（Part I） -> 混合检索与纠错生成编排（Part II） -> 实验评测（Part III） -> 单运行时控制面、CLI 与 Web 应用（Part IV）** 的完整本地优先 RAG 系统，实现单机 `RTX 3070 8GB` 可验证运行，并为后续外部服务商实施 **严格仅本地知识库（Strictly Local-Knowledge-Only）** 的企业级 MCP 集成建立规范交接边界。

### 1.3 Action · 关键架构与工程决策
1. **契约与分层硬边界（`One RAG Engine, One Runtime Owner`）：**
   - Graph/Node 层严禁出现 SQL、Redis 或 HTTP plumbing 代码；共享连接与模型实例收口至 [`ApplicationComposition`](src/atlasrag/runtime/composition.py) 与 [`ApplicationCoordinator`](src/atlasrag/runtime/coordinator.py)。
   - 通过 [`RuntimeOwnershipLock`](src/atlasrag/runtime/ownership.py)（Linux `FLOCK` + `/proc/<pid>` UID 校验）、[`RuntimeGate`](src/atlasrag/runtime/gate.py) 排空门控与 [`ResourceGuard`](src/atlasrag/runtime/resources.py) GPU 信号量，通过**单运行时资源治理降低并发资源竞争**。
2. **双路混合检索、诚实锚点与 `representation-v2` 表格增强：**
   - **PostgreSQL `17.8`（不使用 `pgvector`）** 保存 `documents`/`elements`/`chunks`/`runtime_metadata` 规范事实源；**Milvus `v2.6.20` (`atlas_chunks`)** 承担 `Qwen/Qwen3-Embedding-0.6B`（`1024` 维 HNSW）+ BM25 稀疏双路检索与 RRF (`rrf_k=60`) 融合，再经离线 CUDA **`BAAI/bge-reranker-v2-m3`** 重排。
   - 经受控 CUDA A/B 实验验证，仅对 `TABLE` 拼接 `' > '.join(section_path)` 面包屑（[`representation-v2`](src/atlasrag/services/indexing/representation.py)）并保留 `TEXT_CHILD` 原文，即成功解决了受测 `TABLE` 查询上下文丢失问题，同时保持 `0.50 / 0.20` 确定性规则阈值不变。
   - [`ParentContextService`](src/atlasrag/services/local_evidence/parent_context.py) 展开 `TEXT_PARENT` 时诚实保留 `source_anchor=None`（不伪造页码），`TABLE` 则保留真实 `SourceAnchor`；现有 Web Demo 的 `file_name`/`source_type`/`sheet_name` 仅为用户提供范围过滤便利，**本版本未实现企业多租户 Domain ACL**。
3. **会话隔离与修订一致性的 Redis 双缓存：**
   - `SessionQueryCache`（`atlasrag:query:{session_id}:{runtime_fingerprint}:{request_hash}`）配合 [`CacheFreshnessBarrier`](src/atlasrag/runtime/cache_freshness.py) 与 `QUERY_WRITE_FENCE_KEY`，实现**现有 Web/CLI 系统内的会话级隔离与版本修订一致性**，仅缓存本地可信未降级响应。`pipeline_fingerprint` 变动触发 `BLOCKED`，须经 `atlasrag recover` 核验重建并清理旧缓存。
4. **Pure ASGI Loopback 安全服务与可复现 Web Demo：**
   - 纯 ASGI 中间件校验 `Host` / `Origin` / `Referer` / `X-AtlasRAG-Client`，`/api/v1/control/*` 仅由 `0o600 control.token` 鉴权。
   - Web 前端静态资源随 `atlasrag/server/web/` 打包分发；Node/Chromium 对抗测试验证了零 `innerHTML` 原生 DOM 渲染对 XSS/危险 URI 的防护能力、增量 `Fetch` SSE 流及 `AbortController` 断连清理。

### 1.4 Result · 实证交付成果（均取自已核验记录）

| 核心维度 | 实证结果与指标 | 权威依据 |
|---|---|---|
| **Stage 12 验收范围 (`local-first-7`)** | **`ACCEPTED`（合并实证验收）**：14 项需求中 **`11 SATISFIED` + `2 ACCEPTED_COMBINED_EVIDENCE` + `1 DEFERRED_WITH_APPROVAL`**；Live Run 3 历史记录保留 **`PARTIAL_FAILURE`**，`F12-FINAL-02` + `7/7` 零付费实卡补充验收通过；原 8 场景全量 **NOT PASSED** | [`ACCEPTANCE_AUDIT.md`](docs/stages/stage-12-closeout/ACCEPTANCE_AUDIT.md) |
| **受测 TABLE 表格表示 A/B 实证** | `Sub-1` 主查询重排得分从 `0.218503`（`AMBIGUOUS`）提升至 **`0.959762`**（`SUFFICIENT`）；`5` 组负向对照全部 `< 0.05` (`0.000080`–`0.043937`)，`max_repeat_spread=0.0` | [`EXPERIMENT_REPORT.zh-CN.md`](docs/experiments/EXPERIMENT_REPORT.zh-CN.md) |
| **Redis 会话缓存与隔离实证** | Session A：`2,712.66 ms -> 5.07 ms`（**`~535x`**）；Session B：`1,388.81 ms -> 6.75 ms`（**`~206x`**）；Session B 首查严格 `MISS`，`HIT` `0` 次 LLM 调用 | [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](docs/stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md) |
| **Run 3 成本与硬件实测** | `8/8` 次 `deepseek-flash` 调用全部结算（`2,927` tokens / **`$0.001132236`**）；`RTX 3070 8GB` 查询后实测显存 **`4,923 MiB / 8,192 MiB`** | [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](docs/stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md) |
| **Stage 9 诊断评测保留** | 饱和诊断集 (`50` 篇真实 PDF) `Hit@1=1.0`（Dense `73.79ms` / BM25 `18.27ms` / Rerank `349.72ms`）；DeepEval 4.2.4 **评测覆盖进度 `43/100` 项**（Faithfulness `0.9917` [`20/20`]，Answer Relevancy `0.9273` [`20/20`]） | [`FINAL_SCORECARD.md`](docs/stages/stage-09-closeout/FINAL_SCORECARD.md) |
| **工程回归与浏览器测试** | `make verify` 全绿；`tests/stage12` Chromium 端到端 **`59/59 passed`**（`ATLASRAG_REQUIRE_BROWSER_E2E=1`）；JS 安全与 SSE **`11/11 passed`** | [`CLOSEOUT_REPORT.md`](docs/stages/stage-12-closeout/CLOSEOUT_REPORT.md) |

---

## 二、系统架构全景

<p align="center">
  <img src="docs/assets/architecture/01_overall_system_architecture.png" alt="AtlasRAG Overall System Architecture" width="100%" />
</p>

> 完整 5 张高分辨率架构图（总体架构、摄取与索引、`RagCore` 与现行 Web 回退链精确执行流、单运行时控制面、未来企业 MCP 隔离边界）与源码说明见 **[`docs/architecture/ARCHITECTURE_OVERVIEW.zh-CN.md`](docs/architecture/ARCHITECTURE_OVERVIEW.zh-CN.md)**。

---

## 三、其余 Web Demo 交互实证截图（Run 3 Headless Chromium）

以下补充展示跨文档、缓存命中、取消结算与恢复截图（完整 7 张图谱与 SHA-256 核验清单见 [`PROVENANCE.md`](docs/assets/screenshots/PROVENANCE.md)）：

| 跨文档综合与多源引用 (`Sub-2` · `1,472.9 ms`) | 同会话缓存命中 (`Sub-3` HIT · `5.1 ms`) |
|---|---|
| ![Sub-2 Cross-Document MISS](docs/assets/screenshots/02_sub2_cross_doc_miss.png) | ![Sub-3 Cache HIT](docs/assets/screenshots/03_sub3_same_session_hit.png) |
| 综合 `03_aurora_scheduler_notes.txt` (`TEXT_PARENT`, `source_anchor=null`) 与 `01_helios_overview.md` (`TABLE`)。 | 跳过检索与 LLM（`ACCEPTED -> FINAL`），耗时降至 **`5.1 ms`**。 |

| 进行中点击 `Cancel` 取消 (`Sub-7` Cancelled) | 取消后下一轮正常恢复 (`Sub-8` · `1,489.3 ms`) |
|---|---|
| ![Sub-7 Browser Cancelled](docs/assets/screenshots/07_sub7_browser_cancelled.png) | ![Sub-8 Post-Cancel Recovery](docs/assets/screenshots/08_sub8_post_cancel_recovery.png) |
| `AbortController` 触发服务器断连监督与结算提示，0 DeepSeek 费用产生。 | 运行时连接与信号量完整归还，下一轮查询正常应答并标注 `[L1]`/`[L2]`。 |

---

## 四、关键实验结论与可视化图表

<p align="center">
  <img src="docs/assets/experiments/bge_ab_representation_comparison.png" alt="CUDA BGE A/B Representation Experiment" width="100%" />
</p>

<p align="center">
  <img src="docs/assets/experiments/redis_cache_and_latency_breakdown.png" alt="Redis Session Cache and Pipeline Latency" width="100%" />
</p>

- 完整实验数据表、可复现脚本及数据集范围边界剖析请阅读：**[`docs/experiments/EXPERIMENT_REPORT.zh-CN.md`](docs/experiments/EXPERIMENT_REPORT.zh-CN.md)**（画图脚本：[`generate_charts.py`](docs/assets/experiments/generate_charts.py)）。

---

## 五、快速启动与本地部署指南

> 完整配置 Schema、`representation-v2` 模板与密钥安全注入见 **[`docs/web-demo-launch.md`](docs/web-demo-launch.md)**；交互演示剧本见 **[`docs/demo/DEMO_SCRIPT.zh-CN.md`](docs/demo/DEMO_SCRIPT.zh-CN.md)**。

### 环境要求
- **操作系统：** Linux 或 Windows 11 **WSL2 Ubuntu** (`x86_64`)（控制面鉴权与优雅停机依赖 Linux `/proc` 与 `pidfd_open`）。
- **工具链：** Python `3.11` (`>=3.11,<3.12`)、[`uv`](https://docs.astral.sh/uv/)、Docker Engine + Docker Compose v2。
- **GPU 硬件：** 支持 CUDA 12.6 的 NVIDIA GPU（`RTX 3070 Laptop 8GB` 在运行 8 次请求后实测占用 `4,923 MiB` VRAM；WSL2 环境下系统内存实测 `5,233 MiB` + Swap `1,658 MiB`，推荐 `16 GiB+` 主机内存）。

### 稳定运行命令（注意锁定已安装依赖组）

> **环境一致性提醒：** 请先一次性完成包含 `--group indexing-embedding`（及可选文档解析组）的 `uv sync`。后续在 `.venv` 中直接调用 `.venv/bin/atlasrag` 或使用 `uv run --no-sync`——**避免在不带可选 group 的情况下运行裸 `uv run --frozen`，以免触发重新同步并卸载已安装的 CUDA `torch` / `transformers`！** 此外，普通 `atlasrag ask` 或 Web 提问会按实际配置调用托管 DeepSeek API 并产生服务商费用。

```bash
# 1. 一次性安装核心与本地 CUDA 依赖（若需解析 DOCX/XLSX/PDF，请追加 --group parsing-docling --group parsing-mineru）
uv sync --frozen --group indexing-embedding

# 2. 初始化基础设施凭据并启动 PG + Milvus(etcd/MinIO) + Redis + SearXNG
cp deploy/local/.env.example deploy/local/.env && chmod 600 deploy/local/.env
# 编辑 deploy/local/.env 设置本地 POSTGRES_PASSWORD / MINIO_ROOT_* / SEARXNG_SECRET
make infra-up && make infra-wait && make migrate

# 3. 离线预拉取精确版本的本地模型（使用 --no-sync 保持已同步的 CUDA 依赖）
uv run --no-sync python -c '
from huggingface_hub import snapshot_download
from atlasrag.providers.embedding.qwen import QWEN_MODEL_ID, QWEN_REVISION, _ASSETS
from atlasrag.providers.reranker.bge import BGE_RERANKER_ASSETS, BGE_RERANKER_MODEL_ID, BGE_RERANKER_REVISION
snapshot_download(repo_id=QWEN_MODEL_ID, revision=QWEN_REVISION, allow_patterns=_ASSETS)
snapshot_download(repo_id=BGE_RERANKER_MODEL_ID, revision=BGE_RERANKER_REVISION, allow_patterns=BGE_RERANKER_ASSETS)
'

# 4. 终端 1：启动本地服务与 Web Demo（请先按 docs/web-demo-launch.md 准备配置与 ATLASRAG_CONFIG_JSON）
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 LANGSMITH_TRACING=false \
uv run --no-sync atlasrag serve --config /path/to/atlasrag-runtime.json --host 127.0.0.1 --port 8000

# 5. 终端 2：就绪检查、同步知识库、查询（会调用 DeepSeek API 计费）及优雅停机
uv run --no-sync atlasrag health --ready
uv run --no-sync atlasrag sync
uv run --no-sync atlasrag ask --stream "What is the Helios Gateway telemetry port?"
uv run --no-sync atlasrag stop
```

---

## 六、离线开发验证与测试门禁

```bash
make verify                 # ruff format/lint + mypy strict + 静态边界校验 + 离线单测/契约测试
make architecture-check     # 专有架构分层与禁直连检查 + 敏感追踪文件拦截
make test-stage12-js        # Node.js 原生 Web SSE 与无 innerHTML XSS 安全测试
```

---

## 七、文档导航与外部 MCP 技术交接

- **全站文档索引：** [`docs/README.md`](docs/README.md)
- **架构与设计文档：** [`ARCHITECTURE_OVERVIEW.zh-CN.md`](docs/architecture/ARCHITECTURE_OVERVIEW.zh-CN.md) · [`设计手册`](docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md) · [`ADR-001`](docs/architecture/ADR-001-part-iv-web-mcp-architecture.md) · [`ADR-002`](docs/architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) · [`ADR-003`](docs/architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)
- **实验评测与结项审计：** [`EXPERIMENT_REPORT.zh-CN.md`](docs/experiments/EXPERIMENT_REPORT.zh-CN.md) · [`CLOSEOUT_REPORT.md`](docs/stages/stage-12-closeout/CLOSEOUT_REPORT.md) · [`ACCEPTANCE_AUDIT.md`](docs/stages/stage-12-closeout/ACCEPTANCE_AUDIT.md)
- **求职展示与面试指南：** [`RESUME_PROJECT.zh-CN.md`](docs/portfolio/RESUME_PROJECT.zh-CN.md) · [`INTERVIEW_GUIDE.zh-CN.md`](docs/portfolio/INTERVIEW_GUIDE.zh-CN.md)
- **外部 MCP 服务商技术交接（Stage 13）：** [`AtlasRAG_MCP开发技术交接文档.md`](docs/handover/AtlasRAG_MCP开发技术交接文档.md) | [`Word (.docx)`](docs/handover/AtlasRAG_MCP开发技术交接文档.docx)
- **开发演进与版本发布：** [`CHANGELOG.md`](CHANGELOG.md) · [`DEVELOPMENT_HISTORY.md`](docs/archive/DEVELOPMENT_HISTORY.md) · [`v1.0.0.zh-CN.md`](docs/releases/v1.0.0.zh-CN.md)

---

## 八、已知局限性与明确边界（透明披露）

1. **实时外网 Web 搜索与当前代码现状：** 仓库当前生产 Web Demo 链路中**仍保留并启用了 `SearxngSearchProvider` / `SafeHttpFetcher` 回退代码**；但实时外网检索验收（`S12-11` / `Sub-6`）因网络代理限制经批准延期（`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`）。**原 8 场景全量 `WP-B1` 验收明确记为未通过（`NOT PASSED`）**，本项目以修订后 **`local-first-7`** 验收通过。
2. **当前版本无企业 Domain ACL：** 当前 `v1.0.0` 主要为单机/演示场景打造，尚无多租户企业 Domain ACL（现有 `QueryFilters.file_name` 等过滤项不构成访问控制边界）。
3. **未来外部 MCP 严格纯本地边界（`ADR-003`）：** 委托外部服务商实施的 Stage 13 企业级 MCP 必须构建**零信任 Domain ACL（PG + Milvus 硬前置过滤）与 `domain_epoch` 权限感知缓存**，并从物理和契约层面保持**严格仅本地知识库**（不暴露外网工具、不隐式联网回退、不依赖外网 DeepSeek 查询改写、不向外网泄露数据）。
4. **Stage 14 及 Stage 9 遗留延期项：** 协同备份恢复（`§90–91`）、RTX 3070 极限压测、MinerU 取消结算、双端并发压力测试及 Stage 9 `S9-08/17/19/20/21/22` 显式保持延期状态。
