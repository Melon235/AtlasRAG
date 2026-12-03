# AtlasRAG v1.0.0 候选 · 作品集与发布评审

[PR #15](https://github.com/Melon235/AtlasRAG/pull/15) · [中文首页](../../README.md) · [English README](../../README.en.md) · [工作台图集](../workbench.md)

改版沿用已验收功能基线 `2ab850701856564bbf2a06d1e7cc9a18cdd03539`，继续自包装候选 `969c9b8ab2a55c267a07bb521faded007102a4c4`。目标版本为 `v1.0.0`，当前提交和门禁状态以 [PR 的提交与检查](https://github.com/Melon235/AtlasRAG/pull/15/checks)为准。本文件用于 Owner 的视觉与发布评审。

## 参考设计与 AtlasRAG 的取舍

参考 AtlasRuntime 的 `master` 提交 `64a7dc2d4a25078c1c56d19acd69486ac507550e`，核对了双语 README、真实工作台与回放实现、架构 SVG/Mermaid、八张截图的索引与来源、评测摘要、按读者问题组织的文档、历史归档和 v0.1.0 发布页。[AtlasRuntime 源码](https://github.com/Melon235/AtlasRuntime/tree/64a7dc2d4a25078c1c56d19acd69486ac507550e) · [v0.1.0 发布页](https://github.com/Melon235/AtlasRuntime/releases/tag/v0.1.0)

| AtlasRuntime 中采用的约定 | AtlasRAG 的实现 |
| --- | --- |
| 首屏为真实工作台，中文首页与英文入口、三个低饱和徽章、贡献条目和实验边界 | 两个首页分别展示中文与英文工作台。五项贡献写明问题、设计、证据和取舍。详细实验与历史报告下沉到文档索引 |
| 静态前端的深色画布、紧凑横栏、14 px 系统字体、细边框和紧凑按钮 | 深蓝 `#0B111C` 画布、`#111A29` 面板、10 px 圆角，`#2863B8` 为主操作，蓝灰承载元信息，`#78DCC5` 标示证据或成功 |
| 工作台与回放按任务和运行证据分组，技术标识采用等宽字体 | 围绕提问、审阅回答和证据组织主视图。紧凑侧栏收纳真实 SSE、缓存、耗时、追踪 ID、依赖和会话，移动端依次堆叠 |
| 深海军蓝 SVG、蓝灰定向路径、青绿色核心节点，附 Mermaid | 总体图显示共同运行时、知识构建与问答路径。专题图展开边界、可选分支、修订发布和资源结算 |
| 确定性展示与历史真实执行有独立来源说明 | 新截图来自真实 Chromium 和本地基础设施，查询构造与生成由确定性 MockTransport 提供。历史模型结果保持原记录 |

AtlasRuntime 的用户流程围绕 Agent 任务、沙箱操作、委派和补丁审查。AtlasRAG 的用户流程围绕独立知识查询、可追溯引用与请求取消。英文界面是 AtlasRAG 对参考项目中文标签与双语文档约定的扩展。

## 改版前后

旧界面的实时状态、交互和历史取自[原始验收截图](../assets/screenshots/PROVENANCE.md)。新版把操作放入紧凑查询区，把回答与证据置于主要阅读位置。

![改版前，历史验收界面](../assets/screenshots/02_sub2_cross_doc_miss.png)

![改版后，AtlasRAG 知识工作台](../assets/workbench/01-workbench-overview.png)

| 响应布局 | 预览 |
| --- | --- |
| 笔记本 1024×768 | [实际浏览器视图](../assets/workbench/workbench-laptop.png) |
| 平板 768×1024 | [实际浏览器视图](../assets/workbench/workbench-tablet.png) |
| 移动端 390×844 | [整页预览](../assets/workbench/09-workbench-mobile.png) |
| 主要交互状态 | [提交中](../assets/workbench/workbench-loading.png) · [输入错误](../assets/workbench/workbench-error.png) · [空白](../assets/workbench/workbench-empty.png) · [取消](../assets/workbench/workbench-cancelled.png) · [恢复](../assets/workbench/07-cancellation-recovery.png) · [缓存 HIT](../assets/workbench/05-session-cache.png) |

## 系统图与实验图

![AtlasRAG 主架构图，含精确缓存快速返回路径](../assets/portfolio/architecture.svg)

[四张专题图和 Mermaid](../assets/portfolio/README.md) · [表格 A/B](../assets/portfolio/table-context.svg) · [缓存延迟](../assets/portfolio/session-cache.svg) · [回答质量](../assets/portfolio/answer-quality.svg) · [实验范围及限制](../experiments/EXPERIMENT_REPORT.zh-CN.md)

## 服务商交付

[简体中文 Markdown](../handover/AtlasRAG_MCP开发技术交接文档.md) · [可编辑 DOCX](../handover/AtlasRAG_MCP开发技术交接文档.docx) · [MCP 边界 SVG](../handover/assets/mcp-boundary.svg) · [Mermaid](../handover/assets/mcp-boundary.mmd)

交付件沿用 [ADR-003](../architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md) 的严格本地知识边界，保留源码复用清单、提议接口、Domain ACL、规范授权复验、权限感知缓存、32 项服务商验收、并发撤权及恢复后缓存代次要求。MCP 图与规范描述服务商的规划接入。

## 范围、验证与制品

- 生产差异限定在 [HTML](../../src/atlasrag/server/web/index.html)、[CSS](../../src/atlasrag/server/web/app.css) 和 [JavaScript](../../src/atlasrag/server/web/app.js)。后端 API、验证与 SSE 契约、会话所有权和取消、就绪、检索、模型、路由、数据库和依赖解析沿用已验收功能基线。打包版本沿用原候选的 1.0.0 元数据。浏览器只请求公开同源接口。
- `make verify` 包含格式检查、lint、mypy、架构检查及 **3897 个通过、1 个跳过、129 个 deselected** 的测试。跳过项为可选 DeepEval 运行测试。`make test-stage12-js` **11 项通过**。
- 本地 Integration 包含真实服务 SSE/Redis 集成验证与现有零付费 Chromium 资格验证，**2 项通过**。后者覆盖七个本地优先场景，8 次预期模型请求全部由本地 MockTransport 处理，浏览器控制台错误为 0。必跑的离线 Chromium 测试覆盖 URL、安全 DOM、会话轮换和禁止浏览器访问控制端点。
- 离线重建 `atlasrag-1.0.0-py3-none-any.whl` 和 `atlasrag-1.0.0.tar.gz`，两个制品均包含新版 HTML、CSS、JS。[SHA-256](v1.0.0-candidate.SHA256SUMS)
- 实机视口检查验证键盘提交、焦点提示、长筛选值、可展开诊断和引用跳转，并检查加载、输入错误、取消及恢复。补充加载与错误截图来自离线 FastAPI 浏览器夹具。
- 校验 Stage 9 原始证据 **12/12**、Stage 12 历史 **27/27**、补充资格证据 **13/13**，七张旧截图与各自 SHA-256 一致。[旧截图来源](../assets/screenshots/PROVENANCE.md) · [开发归档](../archive/README.md)

完整文件清单见[相对于原包装候选的差异](https://github.com/Melon235/AtlasRAG/compare/969c9b8ab2a55c267a07bb521faded007102a4c4...release%2F1.0.0-packaging)。改动涉及三份生产前端文件、JavaScript 和 Chromium 测试适配、双语首页与文档索引、工作台图集、新架构及实验图、启动指南、交接件与发布校验清单。发布、合并与归档计划留待 Owner 评审。
