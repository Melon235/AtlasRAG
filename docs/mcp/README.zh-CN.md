# 企业级 MCP 知识服务

调用方通过 HTTP 工具 `search_domain_docs` 检索已发布的本地文档，取得可引用的原文、业务版本、修订与排序信息。服务独立维护于 [stage/13-enterprise-mcp](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp)。稳定版 v1.0.0 的知识工作台与 CLI 提供问答。

| 运行模式 | 数据与授权来源 | 检索与缓存 |
| --- | --- | --- |
| 共享运行时模式 · `atlasrag serve` | PostgreSQL 当前发布修订、域纪元、文档 ACL，发布清单提供业务版本 | 共享 Qwen3 / BGE，Milvus 双路前置过滤，Redis 权限隔离证据缓存 |
| 独立目录模式 · `atlasrag mcp-serve` | 本地发布清单与 Markdown / TXT 文件，按请求刷新 | 词频余弦与 BM25，进程内纪元与缓存 |

[启动与接入](quickstart.md) · [工具契约与真实回执](tool-contract.md) · [安全模型](security-model.md) · [功能验证](verification.md) · [English](README.en.md)

![企业级 MCP 证据发布流程](../assets/portfolio/mcp.svg)
