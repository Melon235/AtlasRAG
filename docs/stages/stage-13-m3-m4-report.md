# Stage 13 Phase A1 · M3 / M4 离线验收报告

工作树为 `.worktrees/stage-13-enterprise-mcp`，分支为 `stage/13-enterprise-mcp`。本次交付 `search_domain_docs` 核心服务、PG 规范复验、独立证据缓存与单元测试。HTTP 挂载、运行时租约和 CLI 接入属于 Phase A2。

## M3 授权与证据身份

`CanonicalAclRevalidator` 在调用方 UoW 中读取每个有效域的 epoch。缺行、非正整数、读取故障均使请求降级。PG 查询只读有效域的 published-current 行，候选复验还按文档 ID 收敛。复用 `PublishedRevisionSnapshotService.from_documents` 核对 current 槽位以及内容哈希、管线指纹派生的修订号。授权同时要求域匹配、密级合规、文档 ACL 与主体身份或角色有交集。空文档 ACL 无匹配。三个版本约束逐项取交集。

业务版本使用负责人确认的本地发布清单。注入的映射以 `(document_id, revision_id)` 为键。授权文档缺失可用版本时返回 `DEGRADED / INFRASTRUCTURE_OR_EPOCH_FAILURE`。响应的 `content_hash` 取 PG 当前发布源文档的 `current_content_hash`。

| 门禁 | 检查位置与效果 |
| --- | --- |
| 1 · 重排 | 对融合候选逐项比对当前授权修订。失权候选不会进入 reranker。 |
| 2 · 父上下文 | 对去重、截取后的 EvidenceRef 复验，生成规范版本与安全元数据，再调用 ParentContextService。 |
| 3 · 缓存命中 | 重新读取 PG epoch 与文档，核对证据修订、业务版本、域、密级、来源与内容哈希。失效文档触发重新检索，epoch 跳变使整单降级。 |
| 4 · 缓存回填 | 在 PG epoch 行的 `FOR SHARE` 锁持有期间复验证据与写栅栏，并用 Redis Lua 原子比较当前 fence 后带 TTL 写入。 |
| 5 · 发布 | 复验本次请求起点的 epoch 和所有输出项。缓存路径在最终 PG 检查期间再次读取 fence。单飞等待者独立通过发布门禁与身份有效期检查。 |

Dense 与 BM25 共用一条含授权文档及修订对的 Milvus 表达式。服务仅执行本地融合、重排、唯一证据选择与父上下文展开。重排最高分达到 0.50 才展开；不高于 0.20 为不足，中间为歧义。依赖部分失败返回空证据的降级响应。每个成功证据保留命中子块、展开上下文、规范出处与各阶段排名分数。TEXT_PARENT 保持空锚点，TABLE 传递真实锚点。每个调用者都收到自己的 trace ID。

## M4 缓存和一致性

完整键包含有效域与密级、主体与 ACL、排序后的 PG epoch、两类指纹、原始查询与过滤及版本约束摘要。Redis 适配器只在 `atlasrag:mcp:evidence:*` 读写证据，使用已有的 `QUERY_WRITE_FENCE_KEY`。缓存值绑定写入时的 fence。TTL 范围是 1 至 86400 秒。只有 OK 和 EMPTY 可以写入。关闭缓存或请求 bypass 时跳过缓存读写，继续执行 PG 复验。

单飞槽位按完整键隔离。领导者完成、取消或抛错时都会结清等待者并释放槽位。权限变化的事务必须同时递增相应域 epoch，跨域迁移涉及两个域。回填锁使先提交的撤权可见，也使已通过门禁的写入先于后续撤权提交。接入层须提供真实的本地发布清单、管线及检索指纹，以及宿主管理的 fence。

## 回归与验收

- M3、M4 新增 37 个离线用例，专项运行全部通过。覆盖 4 类状态、9 类原因码、冻结阈值边界、三道执行门禁上的 ACL / 密级 / 修订变更、缺失 epoch 和业务版本、纯本地导入限制、锚点与关联 ID。
- 32 个并发调用使用独立 trace ID，共享一次检索、重排和回填。另有独立主体、域、密级以及领导者异常和取消用例。
- 在重排阶段和回填门禁分别暂停请求，将测试 PG 的 epoch 从 1 提到 2，再放行。两处均返回 DEGRADED、零证据、零缓存写入。缓存命中测试分别改变文档 ACL、epoch 与 fence。
- 旧 Stage 2/3/4 的四项断言继续精确检查迁移文件集合、完整文档默认值和提交次数。Stage 1 清单精确登记三个新增 MCP 模块。Redis 驱动继续属于 provider 层。
- 此次验证使用离线替身。真实 PG 锁竞争、Redis 实例、Milvus 集群和模型权重均未参与本轮验证。

### 验证记录

| 检查 | 结果 |
| --- | --- |
| `make format`、格式复查、Ruff | 通过 |
| 严格 mypy | 451 个源文件通过 |
| 导入边界、禁入仓文件检查 | 通过 |
| M3/M4 专项 | 37 passed |
| 点名的四项旧阶段回归 | 4 passed |
| 全仓 `make verify` | 待原生事件循环验收 |

沙箱内全仓 pytest 收集 4093 项，其中离线选中 3964 项。沙箱拒绝向本机 `socketpair` 写入唤醒字节，既有 Milvus 替身测试停滞。已中止停滞运行；原生离线验收命令的两次自动审批均超时。
