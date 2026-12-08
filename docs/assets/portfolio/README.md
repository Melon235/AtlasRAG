# AtlasRAG 架构图解

简体中文 | [English](README.en.md)

## 系统架构

![系统架构](architecture.zh-CN.svg)

知识工作台与 CLI 返回带引用的回答。扩展分支的 MCP 入口独立校验调用方，并通过共享运行时发布授权范围内的本地证据。

[流程源文件](architecture.mmd)

## 知识构建

![知识构建](ingestion.zh-CN.svg)

原始解析结构进入规范块。父文本和表格来源锚点由 PostgreSQL 保存，子文本和表格检索表征进入 Milvus。

[流程源文件](ingestion.mmd)

## 问答执行

![问答执行](query-flow.zh-CN.svg)

补充检索复用已构造的查询，只调整本地请求，最多一次。只有路由选择 Web 时才执行外部搜索与安全抓取。输出经过回答审阅和引用解析。缺少可用证据时走安全退出。

[流程源文件](query-flow.mmd)

## 修订与缓存一致性

![修订与缓存一致性](consistency.zh-CN.svg)

延迟或并发的工作必须遵循发布修订和新鲜度检查。会话查询缓存与父文本上下文缓存拥有各自的键和职责。

[流程源文件](consistency.mmd)

## 统一运行时

![统一运行时](runtime.zh-CN.svg)

工作台经同源 FastAPI 访问，CLI 处理管理动作。单一运行时拥有准入、维护协调和取消结算。

[流程源文件](runtime.mmd)

## 企业级 MCP 知识服务

![企业级 MCP 知识服务](mcp.zh-CN.svg)

共享运行时复用本地模型与索引。域权限和文档修订在进入重排、展开、缓存复用及最终交付时接受复验。

[流程源文件](mcp.mmd)
