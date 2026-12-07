# Stage 13 M5/M6 · 企业 MCP HTTP 与目录联调验收

工作树为 `.worktrees/stage-13-enterprise-mcp`，分支为 `stage/13-enterprise-mcp`。负责人提供的 Phase A1 原生验收基线为 3961 passed、0 failed。下文记录本轮 M5/M6 实现与验证。

## 两种运行方式

| 入口 | 权威授权与检索 | 生命周期 |
| --- | --- | --- |
| `atlasrag serve` 中启用 MCP | PG 的规范文档与 domain epoch、ACL 版 Milvus 双路过滤、宿主已加载的本地 embedding / reranker、Redis 证据缓存。业务版本来自按文档和修订绑定的发布清单。 | Web 和 MCP 共用 ApplicationCoordinator、查询门控、TaskKind.QUERY 登记与 CacheFreshnessBarrier。恢复、维护和停机期间按同一 RuntimeGate 拒绝新查询。已有任务持有租约至结清。 |
| `atlasrag mcp-serve` | 经负责人明确批准的独立目录演示模式。使用本地授权清单、进程内 epoch、词频余弦与 BM25、词项覆盖率重排，以及进程内证据缓存。 | 单 worker，仅回环监听，同时检查连接来源与 Host。企业挂载拒绝目录服务。epoch 和缓存仅对这一进程有效，重启后二者一起重建。 |

两种入口均经过真实 JWT 中间件、规范复验器、M3 服务和 M4 的权限键与单飞。MCP 查询使用本地证据链。共享模式的运行时已经启动时，MCP 准入只读取共享门控并执行缓存新鲜度检查，避免在 MCP 查询路径触发 Web 健康探测。

## 启动配置

配置优先级从低到高为配置文件、`ATLASRAG_MCP_CONFIG_JSON`、逐字段 `ATLASRAG_MCP_*` 环境变量。示例控制面配置如下。启动环境须另行注入强随机 `ATLASRAG_MCP_HS256_SECRET`。

```sh
export ATLASRAG_MCP_ENABLED=true
export ATLASRAG_MCP_AUTH_MODE=HS256_SHARED_SECRET
export ATLASRAG_MCP_ISSUER=atlas-control-plane
export ATLASRAG_MCP_AUDIENCE=atlas-rag-mcp
export ATLASRAG_MCP_DOMAINS_CLAIM=authorized_domains
export ATLASRAG_MCP_CLEARANCE_CLAIM=clearance
export ATLASRAG_MCP_ROLES_CLAIM=roles
export ATLASRAG_MCP_PRINCIPAL_ID_CLAIM=principal_id
export ATLASRAG_MCP_MAX_TOKEN_TTL_SECONDS=300
atlasrag mcp-serve --host 127.0.0.1 --port 8102 --knowledge-dir /srv/knowledge
```

目录默认读取根下的 `.atlasrag-mcp.json`。也可用 `--manifest` 指定由发布方管理的清单。以下记录授权角色 `sales-reader` 访问一个 Markdown 文档。可选的 `document_id` 必须匹配规范相对路径派生的身份。

```json
{"documents":[{"path":"policy.md","domain_id":"sales","classification":"INTERNAL","acl_principals":["sales-reader"],"document_version":"2026.12"}]}
```

每次目录查询先重扫发布清单和文件。新增、删除、授权、业务版本或文件内容变化会递增受影响域的 epoch。跨域迁移涉及新旧两个域。只有清单声明的 Markdown 和纯文本文档参与检索。长文档分为有界的正文上下文，返回 `TEXT_PARENT` 与空 source anchor。

企业宿主使用 `atlasrag serve` 的既有 RuntimeConfig，要求 `schema-v2-acl` 和已初始化的 PG 域记录。设置 `ATLASRAG_MCP_PUBLICATION_MANIFEST_PATH` 指向企业业务版本清单。其顶层是 `documents` 数组，每项包含 `document_id`、`revision_id`、`document_version`；ACL 与域归属取自 PG。默认工厂在宿主启动时加载这份映射，更新映射后需要重启宿主，或在程序化挂载时注入维护版本映射的 M3 服务。缺少授权修订的业务版本时返回 DEGRADED。OIDC 模式保留验签器注入接口，独立目录 CLI 使用 HS256。

## HTTP 和运维协议

- 对配置路径精确注册纯 ASGI 端点，默认 `POST /mcp`。校验 Host、Bearer JWT、Content-Type、请求编码、实际读取字节数、JSON-RPC 结构与重复 JSON 成员。每个请求绑定经验证主体，结束时复原上下文。
- `initialize` 返回协议版本 `2025-03-26`，接受初始化通知。`tools/list` 仅公布 `search_domain_docs` 及 M1 输入 schema。`tools/call` 同时返回等价的文本 JSON 和 structuredContent，单独请求 SSE 时以一个 data 帧返回。响应带 no-store 和 nosniff，超限回包转为安全错误。
- 共享入口保留 Host 和传输大小限制。服务调用仅需 Bearer 身份。浏览器 API 的 Origin / Referer、客户端分类与维护令牌继续由 Web 路由执行。
- `atlasrag sync --knowledge-dir <dir> --domain sales --trace-id trace_cli_01 --json` 执行只读目录扫描。支持继承的 `/proc/self/fd/N`。按目录描述符打开文件，拒绝链接和扫描中变动的内容，忽略隐藏文件。选择 mtime 最新的支持文档，同一时间按相对路径确定结果。成功回执是至多 64 KiB 的单行 JSON，包含 sync_id、revision_id、字节级 SHA-256、domain_id 和排序后的 synced_files。该回执描述扫描结果，目录服务在下次查询重扫；企业索引维护仍走既有 `sync --wait/--no-wait` 控制流程。

## 验证记录

- `make format`、`make format-check`、`make lint`、`make typecheck`、`make architecture-check` 全部通过。Ruff 检查 594 个文件，严格 mypy 检查 456 个源文件。
- Stage 13 单独运行通过 62 项，剔除 1 项需要真实回环监听的用例。覆盖独立 ASGI 和共享挂载、协议协商与 SSE、鉴权、请求/响应大小、门控和停机排空、企业默认工厂、版本清单、文件更新、缓存失效、普通目录和继承 FD 的真实 CLI 子进程。
- 本轮沙箱拒绝本地 socketpair 写入及 TCP 监听。沙箱 pytest 使用临时插件为 epoll 等待设置 50 ms 上限，以使线程池完成通知能被事件循环处理。该插件位于工作树之外，保留测试断言与网络系统调用。
- 真实数据库、权重与第三方客户端未参与本轮离线测试。目录进程真实监听和 2 秒启动目标须以原生套接字测试计时。

指定的 pytest 集合实测为 **325 passed，11 failed**。11 项的错误均为 `PermissionError: [Errno 1] Operation not permitted`，涉及一个 M6 真实回环进程测试和十个既有 Stage 11 CLI 测试。最终一次 Stage 13 定向复测通过 62 项，只剔除真实 TCP 监听用例。复测覆盖鉴权先于目录重扫，以及新增文档经真实 sync 子进程返回的哈希和修订号与随后的 MCP 检索结果完全一致。

另行实测 `atlasrag mcp-serve --port 8102` 子进程，启动后 1.278 秒报告 ASGI lifespan startup complete，随后 Uvicorn 在绑定 `127.0.0.1:8102` 时失败。此耗时只覆盖应用初始化，真实监听就绪时间待原生复核。原生 pytest 和全仓验收命令的自动权限审核超时，命令未获启动。


全仓 `make verify` 的 pytest 阶段耗时 295.66 秒，结果为 **3938 passed，36 failed，4 skipped，129 deselected**，make 退出码为 2。

| 失败项 | 本轮证据 |
| --- | --- |
| 35 项涉及回环套接字或隔离端口分配 | Stage 10 隔离 2 项、Stage 11 CLI 和服务传输 30 项、Stage 13 真监听 1 项、CI 隔离脚本 2 项。沙箱拒绝创建 TCP socket。Stage 10 有 1 项因尚未运行到模拟 Docker 调用，表现为调用日志为空。 |
| 1 项 Stage 12 wheel 打包与宿主外启动检查 | 首轮离线临时 uv 缓存缺少 setuptools 83。使用宿主已有的 83.0.0 本地缓存复核后，wheel 构建和静态资源解包成功，随后的子进程 TestClient 探测在 50 秒上限内未完成。 |

最终静态验收全部通过。真实回环启动用例从创建子进程开始，要求 2 秒内收到健康检查成功响应，并使用真实 JWT 调用工具。该项及上述系统级失败仍待原生环境复核。

**VERIFY_STATUS: BLOCKED**
