# AtlasRAG 工程项目简历

简体中文 | [English](RESUME_PROJECT.en.md)

AtlasRAG 将复杂文档构建为本地知识库，为读者提供可追溯的问答。v1.0.0 工作台支持浏览器与命令行访问；独立维护的 MCP 扩展向应用提供结构化证据。

## 项目描述

- 构建按修订发布的文档摄取与索引流程。PostgreSQL 保存规范文本与表格锚点，Milvus 支持稠密和 BM25 检索。在指定表格查询的受控对比中，加入章节路径后，CUDA BGE 重排得分由 0.218503 升至 0.959762，每种条件重复三次。
- 按证据充分性编排问答。工作台最多进行一次本地补检，生成后审阅回答并解析引用。运行时围绕共享本地模型协调查询准入、维护与取消结算。
- 按会话和请求隔离回答缓存，通过写入栅栏控制知识更新期间的写入。两个已记录会话各有一组 SSE 未命中与命中配对，耗时分别为 2712.66 → 5.07 毫秒与 1388.81 → 6.75 毫秒。
- 企业级 MCP 分支提供 HTTP 工具 `search_domain_docs`，按授权修订限定检索范围，缓存命中时复验证据，再向通过身份验证的调用方返回本地证据及其规范来源。

[架构图解](../assets/portfolio/README.md) · [测量范围与实验对照](../experiments/EXPERIMENT_REPORT.zh-CN.md) · [企业级 MCP 源码](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp/src/atlasrag/mcp)
