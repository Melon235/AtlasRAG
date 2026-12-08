# 企业级 MCP 知识服务

调用方通过 HTTP 工具 `search_domain_docs` 检索已发布的本地文档，取得可引用的原文、业务版本、修订与排序信息。服务独立维护于 [stage/13-enterprise-mcp](https://github.com/Melon235/AtlasRAG/tree/stage/13-enterprise-mcp)。稳定版 v1.0.0 的知识工作台与 CLI 提供问答。

| 运行模式 | 数据与授权来源 | 检索与缓存 |
| --- | --- | --- |
| 共享运行时模式 · `atlasrag serve` | PostgreSQL 当前发布修订、域纪元、文档 ACL，发布清单提供业务版本 | 共享 Qwen3 / BGE，Milvus 双路前置过滤，Redis 权限隔离证据缓存 |
| 独立目录模式 · `atlasrag mcp-serve` | 本地发布清单与 PDF / DOCX / XLSX / MD / TXT 文件，按请求刷新 | 词频余弦与 BM25，进程内纪元与缓存 |

## 共享运行时发布

在 `runtime.json` 中设置 `infrastructure.knowledge_directory` 和 `part_i.milvus_schema_version="schema-v2-acl"`，完成 PG 迁移并准备本地模型权重。先停止同一 OS 用户的共享服务。使用具有发布权限的运维账号维护知识目录中的 `.atlasrag-mcp.json`，为每篇文档声明相对路径、域、密级、非空主体列表和业务版本。

```bash
export ATLASRAG_MCP_STDLIB_PARSERS=true
export ATLASRAG_MCP_PUBLICATION_MANIFEST_PATH=/srv/atlasrag/publication-versions.json
atlasrag mcp-bootstrap --config /srv/atlasrag/runtime.json \
  --manifest /srv/atlasrag/knowledge/.atlasrag-mcp.json \
  --output-versions "$ATLASRAG_MCP_PUBLICATION_MANIFEST_PATH" --json
atlasrag serve --config /srv/atlasrag/runtime.json
```

两个命令都支持 `--stdlib-parsers`。开启后 PDF 和 Office 采用标准库解析器，MD 和 TXT 沿用原生解析器。共享查询使用本地 Qwen3、Milvus Dense 与 BM25、RRF 和 BGE 重排。使用同一授权清单和输出路径重复引导，会重新核对已有修订与投影。从清单移除先前管理的文档会撤销其授权。更换内容、版本或权限后，重新引导并启动服务，使运行时加载新的业务版本。若发布中断，修正输入或依赖故障后用原目标重试。收紧权限后受影响域的令牌须满足 `iat > min_token_iat`。

[启动与接入](quickstart.md) · [工具契约与真实回执](tool-contract.md) · [安全模型](security-model.md) · [功能验证](verification.md) · [English](README.en.md)

![企业级 MCP 证据发布流程](../assets/portfolio/mcp.svg)
