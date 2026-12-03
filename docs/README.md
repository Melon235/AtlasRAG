# AtlasRAG 文档总览索引 (`Documentation Hub`)

> **适用版本：** `AtlasRAG v1.0.0 — Local-First RAG`（基于验收基线 `2ab850701856564bbf2a06d1e7cc9a18cdd03539`）
> **主入口：** [简体中文 README](../README.md) · [English README](../README.en.md)

---

## 1. 架构规范与架构决策记录 (`Architecture & ADRs`)

| 文档 | 语言 | 说明 |
|---|---|---|
| [`AtlasRAG_Complete_Final_Architecture_Design_Manual.md`](architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md) | 中文 / 规范 | 最高架构权威手册（Part I–IV 全约束） |
| [`ADR-001-part-iv-web-mcp-architecture.md`](architecture/ADR-001-part-iv-web-mcp-architecture.md) | English | 确立 `One RAG Engine, One Runtime Owner` 及 Part IV Web/MCP 共享运行时原则 |
| [`ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md`](architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) | English | 将轻量 Web Demo（Stage 12）与 Enterprise MCP（Stage 13）拆分为独立交付里程碑 |
| [`ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md`](architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md) | English | **终局交付边界裁决**：Stage 12 `local-first-7` 收敛、`Sub-6` 批准延期、Stage 13 MCP 严格仅本地知识库外包边界 |
| [`ARCHITECTURE_OVERVIEW.zh-CN.md`](architecture/ARCHITECTURE_OVERVIEW.zh-CN.md) / [`.en.md`](architecture/ARCHITECTURE_OVERVIEW.en.md) | 中文 / English | 集成 5 张矢量/光栅架构图与核心工程决策说明 |
| [`docs/assets/architecture/`](assets/architecture/) | `.mmd` / `.svg` / `.png` | 总体架构、摄取索引、RAG 查询流、单运行时控制、未来 MCP 边界全套图源与导出件 |

---

## 2. 运行部署与交互演示 (`Launch & Demo`)

| 文档 | 语言 | 说明 |
|---|---|---|
| [`web-demo-launch.md`](web-demo-launch.md) | English | 普通用户安装、`docker compose` 启动、离线模型预下载、`representation-v2` 配置模板、安全密钥注入与 `serve/sync/recover/stop` 全流程 |
| [`DEMO_SCRIPT.zh-CN.md`](demo/DEMO_SCRIPT.zh-CN.md) / [`.en.md`](demo/DEMO_SCRIPT.en.md) | 中文 / English | 基于 Run 3 实测验证的 7 场景可复现演示脚本（过滤查询、跨文档综合、Redis MISS/HIT 加速、Session A/B 隔离、AbortController 取消与恢复） |
| [`docs/assets/screenshots/PROVENANCE.md`](assets/screenshots/PROVENANCE.md) | English | Run 3 Chromium 原生 Web UI 截图清单、SHA-256 校验与脱敏核查结论 |

---

## 3. 实验评测与结项审计 (`Experiments & Acceptance Audits`)

| 文档 | 语言 | 说明 |
|---|---|---|
| [`EXPERIMENT_REPORT.zh-CN.md`](experiments/EXPERIMENT_REPORT.zh-CN.md) / [`.en.md`](experiments/EXPERIMENT_REPORT.en.md) | 中文 / English | 完整覆盖 Stage 9（50 PDF 诊断 + DeepEval 4.2.4 43/100）及 Stage 12（BGE A/B `v1->v2` 消融、Redis A/B、Live Run 3 + `7/7` 零付费、RTX 3070 资源与成本） |
| [`docs/assets/experiments/generate_charts.py`](assets/experiments/generate_charts.py) | Python | 3 组可复现实验图表（PNG/SVG）源码脚本 |
| [`stage-12-closeout/CLOSEOUT_REPORT.md`](stages/stage-12-closeout/CLOSEOUT_REPORT.md) | English | Stage 12 WP-C 结项报告、合入前后 `36/36` Jobs 远端验证记录 |
| [`stage-12-closeout/ACCEPTANCE_AUDIT.md`](stages/stage-12-closeout/ACCEPTANCE_AUDIT.md) | English | `S12-01..S12-14` 逐条裁决矩阵（`11 SATISFIED / 2 ACCEPTED_COMBINED_EVIDENCE / 1 DEFERRED_WITH_APPROVAL`） |
| [`stage-12-closeout/WP_B1_AMENDED_ACCEPTANCE_AUDIT.md`](stages/stage-12-closeout/WP_B1_AMENDED_ACCEPTANCE_AUDIT.md) | English | `F12-FINAL-02` 回溯裁决与 `local-first-7` 审批档案 |
| [`stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md`](stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md) | English | 原始指标与硬件足迹汇总账本 |
| [`stage-12-closeout/evidence_integrity.json`](stages/stage-12-closeout/evidence_integrity.json) | JSON | 历史 Run 1–3 (`27/27`) 与补充零付费 (`13/13`) 文件哈希完整性清单 |
| [`stage-09-closeout/`](stages/stage-09-closeout/) · [`stage-10-closeout/`](stages/stage-10-closeout/) · [`stage-11-closeout/`](stages/stage-11-closeout/) | English | Stage 9–11 只读结项报告与独立审计记录 |

---

## 4. 外部服务商技术交接 (`External MCP Technical Handover`)

| 文档 | 格式 | 说明 |
|---|---|---|
| [`AtlasRAG_MCP开发技术交接文档.md`](handover/AtlasRAG_MCP开发技术交接文档.md) | Markdown (简体中文) | 面向 Stage 13 外部服务商的完整技术交接规格：严格仅本地知识库（无外网搜索/无回退）、源码级精确复用清单、`search_domain_docs` 工具契约、Zero-Trust Domain ACL 硬前置过滤与 PG/Milvus Schema 迁移、Domain Epoch 权限感知缓存、单运行时集成规范、M1–M6 里程碑与强制验收矩阵 |
| [`AtlasRAG_MCP开发技术交接文档.docx`](handover/AtlasRAG_MCP开发技术交接文档.docx) | Word `.docx` (可编辑交付版) | 包含封面页、目录、嵌入式高清架构图（Diagrams 1 & 5）及结构化表格的专业排版交付文档 |

---

## 5. 求职作品集与发布归档 (`Portfolio, History & Release`)

| 文档 | 语言 | 说明 |
|---|---|---|
| [`RESUME_PROJECT.zh-CN.md`](portfolio/RESUME_PROJECT.zh-CN.md) / [`.en.md`](portfolio/RESUME_PROJECT.en.md) | 中文 / English | 面向大模型应用/RAG/AI 后端工程师岗位的 STAR 简历描述与量化亮点（100% 对齐实测数据） |
| [`INTERVIEW_GUIDE.zh-CN.md`](portfolio/INTERVIEW_GUIDE.zh-CN.md) | 简体中文 | 覆盖 17 个核心技术深挖专题（从表格 BGE A/B、RRF、父子分块到 FLOCK 单运行时与 MCP 安全隔离）的系统面试指南 |
| [`DEVELOPMENT_HISTORY.md`](archive/DEVELOPMENT_HISTORY.md) | 简体中文 | Stage 0–12 开发时间线、PR #1–#14 账本及历史分支 `archive/*` 归档清单 |
| [`CHANGELOG.md`](../CHANGELOG.md) | English | `v1.0.0 — Local-First RAG` 变更日志 |
| [`v1.0.0.zh-CN.md`](releases/v1.0.0.zh-CN.md) / [`v1.0.0.en.md`](releases/v1.0.0.en.md) | 中文 / English | GitHub Release 正式发布说明草稿 |
