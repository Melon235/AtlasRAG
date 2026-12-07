# AtlasRAG 知识工作台

简体中文 | [English](workbench.en.md) | [文档索引](README.md)

![AtlasRAG 知识工作台桌面视图](assets/workbench/01-workbench-overview.png)

## 使用工作台

1. 按[启动指南](web-demo-launch.md)启动本地服务并索引文档，在浏览器打开工作台。页眉显示运行就绪状态。
2. 输入问题，可按文件名、文件格式或工作表筛选。使用提交按钮或 `Ctrl/⌘+Enter`。执行期间可取消，随后可提交新问题。
3. 在回答中点选引用标记，跳转至实际返回的文档或网页引用。表格锚点来自规范证据。
4. 展开运行检查，查看本次查询的 SSE 轨迹、缓存状态、实际耗时和追踪 ID。运行环境与会话面板提供依赖状态、会话 ID 和刷新操作。
5. 通过新建会话切换缓存作用域。最近查询只在当前页面保留，每条查询独立执行。右上角可切换中英文界面。

## 图集

| 截图 | 内容 |
| --- | --- |
| [01 · 工作台概览](assets/workbench/01-workbench-overview.png) | 提问、审阅后的回答、引用证据和运行检查 |
| [02 · 证据问答](assets/workbench/02-grounded-answer.png) | 已审阅回答及行内文档引用 |
| [03 · 跨文档检索](assets/workbench/03-cross-document-retrieval.png) | Aurora TXT 与 Helios Markdown 的父文本证据 |
| [04 · 表格引用](assets/workbench/04-table-citations.png) | 文件筛选与 `Telemetry & Ports` 规范锚点 |
| [05 · 会话缓存](assets/workbench/05-session-cache.png) | 精确会话命中，从缓存返回已审阅回答 |
| [06 · 检索轨迹](assets/workbench/06-retrieval-trace.png) | 由实际 SSE 事件组成的执行记录 |
| [07 · 取消后恢复](assets/workbench/07-cancellation-recovery.png) | 取消后的下一次查询完成，页面历史保留取消记录 |
| [英文桌面](assets/workbench/08-workbench-en.png) · [中文移动端](assets/workbench/09-workbench-mobile.png) | 同一工作台的语言切换与堆叠布局 |

## 截图来源

2026-12-03 使用 Playwright 1.60.0 和 Chromium 148.0.7778.96 访问真实的同源 FastAPI 工作台。沿用 `OD12-02` 合成知识库与七个本地优先验证场景，使用独立 PostgreSQL、Milvus、Redis 和 CUDA 上的 Qwen3/BGE。查询构造与生成请求由确定性 MockTransport 在本地处理。截图中的查询、标识和时延属于这次验证，历史真实模型执行及其测量见[原始截图](assets/screenshots/PROVENANCE.md)和[实验报告](experiments/EXPERIMENT_REPORT.zh-CN.md)。

复用现有 [零付费 Chromium 资格测试](../tests/integration/test_stage12_wpb1_diagnostics.py)的 `test_s12_wpb1_zero_paid_production_chromium_qualification`。截图基于测试所提交的问题，在选定场景调整视口、展开检查区并切换语言。桌面主图为 1600×1000，常规桌面为 1280×800，移动端使用 390×844 视口与整页截图。另查验 1024×768 笔记本、768×1024 平板和 320×800 窄屏。[截图 SHA-256](assets/workbench/SHA256SUMS)
