# AtlasRAG

<p align="center">
  <strong>简体中文</strong> | <a href="README.en.md">English</a>
</p>

<p align="center">
  <img alt="Target Release" src="https://img.shields.io/badge/Target_Release-v1.0.0_(Pre--Tag)-0f766e" />
  <img alt="Python 3.11" src="https://img.shields.io/badge/Python-3.11-3776ab" />
  <img alt="License MIT" src="https://img.shields.io/badge/License-MIT-slate" />
  <img alt="CI & Integration" src="https://img.shields.io/badge/CI_%26_Integration-36%2F36_Jobs_Passed-15803d" />
  <img alt="Stage 12 Delivery" src="https://img.shields.io/badge/Stage_12-local--first--7_ACCEPTED-1d4ed8" />
</p>

> **架构强约束、单进程运行时受控的本地优先（Local-First）混合检索增强生成（RAG）系统** —— 将离线 CUDA 向量编码与交叉重排、PostgreSQL 规范存储、Milvus 混合索引、Redis 栅栏隔离缓存、LangGraph 纠错路由与极简零 `innerHTML` 原生 Web Demo 收敛为可审计、可复现的工程交付基线。

---

## 一、项目概览（STAR 工程叙事）

### 1.1 Situation · 背景与痛点
多格式企业知识文档（Markdown、TXT、DOCX、XLSX 表格、多版式 PDF）在实际检索问答中普遍面临三类典型工程脆弱点：
1. **结构化表格检索断裂：** 表格分块脱离所属章节标题后，语义表达碎片化，极易在交叉重排阶段被误判为“上下文不充分”。
2. **运行时状态撕裂与并发风险：** 若文档构建/重建进程与在线查询进程各自持有独立数据库和 CUDA 模型实例，易引发 8GB 消费级显存 OOM、脏缓存跨版本污染、孤儿任务残留与停机不一致。
3. **原型系统黑盒化与评测失真：** 检索与生成缺乏确定性阈值、引用溯源与诚实拒答边界，且评测指标常出现“未运行项记零”或仅凭 Hit@1 掩盖生成失真的问题。

### 1.2 Task · 核心目标
在严谨的[《完整最终架构设计手册》](docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md)及 `ADR-001` / `ADR-002` / `ADR-003` 约束下，增量构建一套涵盖 **文档解析与索引（Part I） -> 混合检索与生成编排（Part II） -> 实验基准测试（Part III） -> 单运行时控制面、CLI 与 Web 应用（Part IV）** 的完整本地优先 RAG 系统，达到单机 `RTX 3070 8GB` 可验证运行，并为后续外部服务商交付 **严格仅本地知识库（Strictly Local-Knowledge-Only）** 的企业级 MCP 集成确立冻结基线。

### 1.3 Action · 关键架构与工程决策
1. **契约与分层硬边界（`One RAG Engine, One Runtime Owner`）：**
   - Graph/Node 层严禁出现 SQL、Redis 或 HTTP plumbing 代码；依赖生命周期收敛至 [`ApplicationComposition`](src/atlasrag/runtime/composition.py) 与 [`ApplicationCoordinator`](src/atlasrag/runtime/coordinator.py)。
   - 通过 [`RuntimeOwnershipLock`](src/atlasrag/runtime/ownership.py)（Linux `FLOCK` + `/proc/<pid>` UID 校验）、[`RuntimeGate`](src/atlasrag/runtime/gate.py) 维护排空门控与 [`ResourceGuard`](src/atlasrag/runtime/resources.py) GPU 信号量，保障单机单进程控制。
2. **双路混合检索、精确父子归位与 `representation-v2` 表格增强：**
   - **PostgreSQL `17.8`（不使用 `pgvector`）** 保存 `documents`/`elements`/`chunks`/`runtime_metadata` 规范事实源；**Milvus `v2.6.20` (`atlas_chunks`)** 承担 `Qwen/Qwen3-Embedding-0.6B`（`1024` 维 HNSW）+ BM25 稀疏双路检索与 RRF (`rrf_k=60`) 融合，再经离线 CUDA **`BAAI/bge-reranker-v2-m3`** 重排。
   - 通过受控 CUDA A/B 实验证明，仅对 `TABLE` 拼接 `' > '.join(section_path)` 面包屑上下文（[`representation-v2`](src/atlasrag/services/indexing/representation.py)），而 `TEXT_CHILD` 维持原文，即可彻底修复表格语义断层，无需放宽 `0.50 / 0.20` 充分性阈值。
   - [`ParentContextService`](src/atlasrag/services/local_evidence/parent_context.py) 回溯 `TEXT_PARENT` 完整段落并诚实保留 `source_anchor=None`，`TABLE` 则保留精确 `SourceAnchor`（如 `heading="Telemetry & Ports"`）。
3. **权限/版本安全的 Redis 双缓存与写栅栏：**
   - `SessionQueryCache`（`atlasrag:query:{session_id}:{runtime_fingerprint}:{request_hash}`）配合 [`CacheFreshnessBarrier`](src/atlasrag/runtime/cache_freshness.py) 与 `QUERY_WRITE_FENCE_KEY`，仅缓存未触发外网且未降级的本地可信 `FinalResponse`；`pipeline_fingerprint` 变更触发 `BLOCKED` 与 `atlasrag recover` 全量核验重建及老版本键清退。
4. **Pure ASGI Loopback 安全服务与同源静态 Web Demo：**
   - 基于纯 ASGI 中间件校验 `Host` / `Origin` / `Referer` / `X-AtlasRAG-Client`，控制面 `/api/v1/control/*` 严格由本机 `0o600 control.token` 隔离保护。
   - Web 前端打包在 Python Wheel `atlasrag/server/web/` 内（zero-`innerHTML` 原生 DOM Markdown 渲染 + `Fetch ReadableStream` 渐进 SSE + `AbortController` 断连清理），杜绝 XSS 与伪造引用链接。

### 1.4 Result · 实证交付成果（均取自已核验记录）

| 核心维度 | 实证结果与指标 | 权威依据 |
|---|---|---|
| **Stage 12 验收范围 (`local-first-7`)** | **`ACCEPTED`**：14 项需求中 **`11 SATISFIED` + `2 ACCEPTED_COMBINED_EVIDENCE` + `1 DEFERRED_WITH_APPROVAL` (`0` 未满足)** | [`ACCEPTANCE_AUDIT.md`](docs/stages/stage-12-closeout/ACCEPTANCE_AUDIT.md) |
| **表格表示改进（实卡 CUDA BGE A/B）** | `Sub-1` 主查询从 `0.218503`（`AMBIGUOUS`）提升至 **`0.959762`**（`SUFFICIENT`）；`5` 组负向对照全部 `< 0.05` (`0.000080`–`0.043937`)，`max_repeat_spread=0.0` | [`EXPERIMENT_REPORT.zh-CN.md`](docs/experiments/EXPERIMENT_REPORT.zh-CN.md) |
| **Redis 会话缓存与隔离实证** | Session A：`2,712.66 ms -> 5.07 ms`（**`~535x`**）；Session B：`1,388.81 ms -> 6.75 ms`（**`~206x`**）；跨会话严格 `MISS` 隔离，`HIT` `0` 次 LLM 调用 | [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](docs/stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md) |
| **端到端资源与成本账本 (Run 3)** | `8/8` 次 `deepseek-flash` 调用全部结算（`2,927` tokens，共 **`$0.001132236`**）；`RTX 3070 8GB` 峰值 VRAM **`4,923 MiB / 8,192 MiB`** | [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](docs/stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md) |
| **Stage 9 上下文实验保留** | `50` 篇真实 PDF 诊断 `Hit@1=1.0`（Dense `73.79ms` / BM25 `18.27ms` / Rerank `349.72ms`）；DeepEval 4.2.4 `43/100` 完成：**Faithfulness `0.9917` (`20/20`)，Answer Relevancy `0.9273` (`20/20`)** | [`FINAL_SCORECARD.md`](docs/stages/stage-09-closeout/FINAL_SCORECARD.md) |
| **工程回归与远端 CI/Integration** | 合并前后累计 **`36/36` Jobs Success**（CI `1/1` + Integration `11/11`）；Stage 12 浏览器 E2E **`59/59 passed`**（`ATLASRAG_REQUIRE_BROWSER_E2E=1`） | [`CLOSEOUT_REPORT.md`](docs/stages/stage-12-closeout/CLOSEOUT_REPORT.md) |

---

## 二、系统架构全景

<p align="center">
  <img src="docs/assets/architecture/01_overall_system_architecture.png" alt="AtlasRAG Overall System Architecture" width="100%" />
</p>

> 完整 5 张高分辨率架构图（总体架构、摄取与索引、查询执行流、单运行时控制面、未来企业 MCP 隔离边界）与工程权衡解析请见 **[`docs/architecture/ARCHITECTURE_OVERVIEW.zh-CN.md`](docs/architecture/ARCHITECTURE_OVERVIEW.zh-CN.md)**。

---

## 三、Web Demo 真实界面展示与交互验证（Run 3 Headless Chromium 原生截图）

以下截图全部直接采集自 **Stage 12 Live Acceptance Run 3（`wpb1-ee7f3c8848cd-63d92b35e08c`）**，仅展示确定性 `OD12-02` 合成测试语料（无任何密钥或真实敏感数据，详见 [截图溯源清单](docs/assets/screenshots/PROVENANCE.md)）：

| 1. 过滤本地检索与表格引用 (`Sub-1` MISS · `2,712.7 ms`) | 2. 跨文档推理与双类型引用 (`Sub-2` MISS · `1,472.9 ms`) |
|---|---|
| ![Sub-1 Filtered Local MISS](docs/assets/screenshots/01_sub1_filtered_local_miss.png) | ![Sub-2 Cross-Document MISS](docs/assets/screenshots/02_sub2_cross_doc_miss.png) |
| **验证点：** `file_name` + `source_type=MD` 过滤器精确命中 `TABLE` 分块并附带 `Heading: Telemetry & Ports`；SSE 全 10 阶段事件完整展示。 | **验证点：** 自动跨文档聚合 `03_aurora_scheduler_notes.txt`（`TEXT_PARENT`）与 `01_helios_overview.md`（`TABLE` + `TEXT_PARENT`）。 |

| 3. 同会话 Redis Cache HIT (`Sub-3` HIT · `5.1 ms`) | 4. 进行中取消与资源安全结算 (`Sub-7` Cancelled) | 5. 取消后下一轮健康恢复 (`Sub-8` MISS · `1,489.3 ms`) |
|---|---|---|
| ![Sub-3 Cache HIT](docs/assets/screenshots/03_sub3_same_session_hit.png) | ![Sub-7 Browser Cancelled](docs/assets/screenshots/07_sub7_browser_cancelled.png) | ![Sub-8 Post-Cancel Recovery](docs/assets/screenshots/08_sub8_post_cancel_recovery.png) |
| **验证点：** 跳过检索与 LLM 生成（`ACCEPTED -> FINAL`），延迟由 `2,712.7 ms` 降至 **`5.1 ms`**。 | **验证点：** `AbortController` 触发服务器断连监督，诚实展示结算提示且无 LLM 计费。 | **验证点：** 取消未损坏运行时状态，次轮 `02_helios_cache_policy.md` 正常检索并解答 `450 seconds` / `256 KiB` / `X-Helios-Bypass: 1`。 |

---

## 四、关键实验结论与可视化图表

<p align="center">
  <img src="docs/assets/experiments/bge_ab_representation_comparison.png" alt="CUDA BGE A/B Representation Experiment" width="100%" />
</p>

<p align="center">
  <img src="docs/assets/experiments/redis_cache_and_latency_breakdown.png" alt="Redis Session Cache and Pipeline Latency" width="100%" />
</p>

- 完整 6 组实验设计、数据表、可复现脚本与方法论局限剖析请阅读：**[`docs/experiments/EXPERIMENT_REPORT.zh-CN.md`](docs/experiments/EXPERIMENT_REPORT.zh-CN.md)**（可复现画图脚本：[`generate_charts.py`](docs/assets/experiments/generate_charts.py)）。

---

## 五、快速启动与本地部署指南

> 完整参数说明、`RuntimeConfig` (`representation-v2`) 完整模板与 `ATLASRAG_CONFIG_JSON` 密钥安全注入方式见 **[`docs/web-demo-launch.md`](docs/web-demo-launch.md)**；交互演示剧本见 **[`docs/demo/DEMO_SCRIPT.zh-CN.md`](docs/demo/DEMO_SCRIPT.zh-CN.md)**。

### 环境要求
- **操作系统：** Linux 或 Windows 11 **WSL2 Ubuntu** (`x86_64`)（控制面鉴权与停机依赖 Linux `/proc` 与 `pidfd_open`）。
- **工具链：** Python `3.11` (`>=3.11,<3.12`)、[`uv`](https://docs.astral.sh/uv/)、Docker Engine + Docker Compose v2。
- **GPU 硬件：** 支持 CUDA 12.6 的 NVIDIA GPU（实测 `RTX 3070 Laptop 8GB` 在双本地模型加载后占用 `~4.6–4.9 GiB` VRAM；建议系统/WSL2 内存 `16 GiB+`）。

### 三步运行本地 Web Demo

```bash
# 1. 安装锁定依赖（若需解析 PDF/DOCX/XLSX，请追加 --group parsing-docling --group parsing-mineru）
uv sync --frozen --group indexing-embedding

# 2. 配置本地基础设施环境变量并启动 PG + Milvus(etcd/MinIO) + Redis + SearXNG
cp deploy/local/.env.example deploy/local/.env
chmod 600 deploy/local/.env
# 请编辑 deploy/local/.env，将占位密码与 SEARXNG_SECRET 替换为本地有效值
make infra-up && make infra-wait && make migrate

# 3. 离线预拉取精确修订版本的 Qwen3-Embedding-0.6B 与 BGE-Reranker-v2-m3
uv run --frozen --group indexing-embedding python -c '
from huggingface_hub import snapshot_download
from atlasrag.providers.embedding.qwen import QWEN_MODEL_ID, QWEN_REVISION, _ASSETS
from atlasrag.providers.reranker.bge import BGE_RERANKER_ASSETS, BGE_RERANKER_MODEL_ID, BGE_RERANKER_REVISION
snapshot_download(repo_id=QWEN_MODEL_ID, revision=QWEN_REVISION, allow_patterns=_ASSETS)
snapshot_download(repo_id=BGE_RERANKER_MODEL_ID, revision=BGE_RERANKER_REVISION, allow_patterns=BGE_RERANKER_ASSETS)
'
```

随后按 [`docs/web-demo-launch.md`](docs/web-demo-launch.md) 准备 git 仓库外的 `atlasrag-runtime.json` 与 `ATLASRAG_CONFIG_JSON`：

```bash
# 终端 1：启动单进程本地应用服务与 Web Demo（http://127.0.0.1:8000/）
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 LANGSMITH_TRACING=false \
uv run --frozen --group indexing-embedding atlasrag serve \
  --config /path/to/atlasrag-runtime.json --host 127.0.0.1 --port 8000

# 终端 2：就绪检查、同步知识库、CLI 测试与优雅停机
uv run --frozen atlasrag health --ready
uv run --frozen atlasrag sync
uv run --frozen atlasrag ask --stream "What is the Helios Gateway telemetry port?"
uv run --frozen atlasrag stop
```

---

## 六、离线开发验证与测试门禁

本仓库在无 Docker、无 GPU、无付费 API 的纯 CPU 环境下即可通过完整契约、静态架构与前端安全检查：

```bash
make verify                 # ruff format/lint + mypy strict + 静态边界校验 + 离线单测/契约测试
make architecture-check     # 专有架构分层与禁直连检查 + 敏感追踪文件拦截
make test-stage12-js        # Node.js 原生 Web SSE 与无 innerHTML XSS 安全测试
```

---

## 七、文档导航与外部 MCP 技术交接

- **全站文档索引：** [`docs/README.md`](docs/README.md)
- **架构与设计文档：**
  - [`ARCHITECTURE_OVERVIEW.zh-CN.md`](docs/architecture/ARCHITECTURE_OVERVIEW.zh-CN.md) | [`English`](docs/architecture/ARCHITECTURE_OVERVIEW.en.md)
  - [`AtlasRAG_Complete_Final_Architecture_Design_Manual.md`](docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md)（最高架构权威）
  - [`ADR-001`](docs/architecture/ADR-001-part-iv-web-mcp-architecture.md) · [`ADR-002`](docs/architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) · [`ADR-003`](docs/architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)
- **实验评测与验收审计：**
  - [`EXPERIMENT_REPORT.zh-CN.md`](docs/experiments/EXPERIMENT_REPORT.zh-CN.md) | [`English`](docs/experiments/EXPERIMENT_REPORT.en.md)
  - Stage 12 结项台账：[`CLOSEOUT_REPORT.md`](docs/stages/stage-12-closeout/CLOSEOUT_REPORT.md) · [`ACCEPTANCE_AUDIT.md`](docs/stages/stage-12-closeout/ACCEPTANCE_AUDIT.md) · [`WP_B1_AMENDED_ACCEPTANCE_AUDIT.md`](docs/stages/stage-12-closeout/WP_B1_AMENDED_ACCEPTANCE_AUDIT.md)
- **求职展示与技术复盘：**
  - [`RESUME_PROJECT.zh-CN.md`](docs/portfolio/RESUME_PROJECT.zh-CN.md) | [`English`](docs/portfolio/RESUME_PROJECT.en.md)
  - [`INTERVIEW_GUIDE.zh-CN.md`](docs/portfolio/INTERVIEW_GUIDE.zh-CN.md)（17 个深度工程面试专题解析）
- **外部 MCP 服务商技术交接（Stage 13）：**
  - [`AtlasRAG_MCP开发技术交接文档.md`](docs/handover/AtlasRAG_MCP开发技术交接文档.md)（可编辑 Word 交付版：[`AtlasRAG_MCP开发技术交接文档.docx`](docs/handover/AtlasRAG_MCP开发技术交接文档.docx)）
- **开发演进史、变更日志与发布说明：**
  - [`CHANGELOG.md`](CHANGELOG.md) · [`DEVELOPMENT_HISTORY.md`](docs/archive/DEVELOPMENT_HISTORY.md) · [`v1.0.0.zh-CN.md`](docs/releases/v1.0.0.zh-CN.md)

---

## 八、已知局限性与延期边界（透明披露）

1. **实时外网 SearXNG 检索（`S12-11` / `Sub-6`）：** 受外部网络与代理环境限制，经 Owner 批准明确延期（`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`）。源码中的 SearXNG 与 Web 回退接口完整保留并通过离线单元/契约测试，但**原 8 场景全量 `WP-B1` 验收未通过（`NOT PASSED`）**，本项目以修订后的 **`local-first-7`** 范围验收通过。
2. **Stage 13 企业 MCP 服务外包边界（`ADR-003`）：** 未来由外部服务商实施的企业级 MCP 服务必须保持**严格仅本地知识库（Strictly Local-Knowledge-Only）**：不暴露外网搜索工具、不在本地不足时隐式联网回退、不向外网泄露企业查询与证据。
3. **Stage 14 及 Stage 9 遗留延期项：** 协同备份恢复（`§90–91`）、RTX 3070 OOM 极限压测、MinerU 子进程取消结算、双端并发隔离验证以及 Stage 9 部分扩展评测指标（`S9-08/17/19/20/21/22`）均显式保持延期状态，未作伪造通过。
