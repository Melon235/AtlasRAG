# Stage 13 M1–M6 重大漏洞专项复审

**结论：发现并修复 12 项重大缺陷，1 项 Critical、11 项 High。本轮要求的静态门禁和 Stage 13 离线测试全部通过。**

复审对象为 `stage/13-enterprise-mcp` 工作树。Critical 指后台写入能够恢复已撤销的规范授权，继而使五道门禁同时接受错误的授权事实。High 项涉及权限误授、撤权时序、证据完整性或可导致整个服务不可用的缺陷。行号指本轮修复后的工作树。编排器提供的 **3974 passed、0 failed** 是修复前原生基线。

## 审查范围与五个检查面

| 检查面 | 核查的边界 |
|---|---|
| JWT、作用域和 HTTP | `domain/mcp.py`、`mcp/{auth,config,server}.py`、`server/{app,launcher}.py`。核对算法允许列表、签名、issuer/audience、时间声明和 HS256 配置，重复 Authorization、并发 ContextVar 隔离、精确挂载、Host、浏览器 CSRF、控制令牌、JSON 重复键、大小限制和 SSE。 |
| PG 二次鉴权和 Milvus 检索 | `mcp/{revalidation,service}.py`、`repositories/postgres/{documents,domain_security,records,uow}.py`、两项 Stage 13 迁移、`services/local_evidence/{scope,retrieval}.py`、`providers/index/{milvus,models,projection,schema}.py` 及索引构建、修复、校验调用方。核对五道门禁、缺失 epoch、空 ACL、域交集、密级、版本 AND 收敛与双路 Top-K 前过滤。 |
| 缓存与并发 | `mcp/cache.py`、`providers/cache/{keys,redis}.py` 及服务调用点。核对六段规范键、独立命名空间、主体与角色隔离、Lua CAS、重新鉴权、缓存准入、单飞等待者与领导者取消。 |
| 目录、CLI 和单运行时 | `mcp/{local_runtime,directory_files}.py`、`cli/main.py`、`runtime/{coordinator,composition,production}.py`。核对目录 FD、文档身份、只读扫描、资源上界、刷新和发送期间的租约，以及目录模式的回环限制和企业挂载隔离。 |
| ADR-003 与仓储约束 | 核对 `src/atlasrag/mcp/` 全部模块实际依赖和 `scripts/check_import_boundaries.py`。唯一工具为 `search_domain_docs`。证据契约约束 `web_invoked=False` 和 `TEXT_PARENT.source_anchor=None`，TABLE 沿用真实锚点。仓储事务由调用方 UoW 提交，生产代码无跨仓依赖。 |

## 发现、处置与回归证据

回归用例位于 `tests/stage13/test_stage13_security_audit.py`。下表最后一列给出对应行号。五门禁已有的 M3/M4 测试继续覆盖版本、分类、在飞撤权和不允许缓存的返回状态。

| 编号 / 严重度 | 生产文件与行号 | 触发路径与实际影响 | 定向修复与离线证据 |
|---|---|---|---|
| 01 · Critical | `repositories/postgres/documents.py:62` | 入库、发布或恢复先读取文档，管理员随后收紧权限，后台再用旧快照执行冲突更新。旧域、密级和 ACL 会被写回 PG。后续查询会把已撤销权限视作当前规范事实。 | 常规 UPSERT 在已有行上只更新业务数据；已有文档的授权通过专用更新入口变更。第 53 行用本地 SQL 引擎执行实际冲突子句，验证入库状态更新成功且三个授权字段仍为管理员的新值。 |
| 02 · High | `repositories/postgres/documents.py:197` | 管理入口接受 `Sequence[str]`，裸字符串也满足序列迭代规则，曾把一个授权主体拆成多个单字符主体写进白名单，可能误授予其他身份。 | 写库前验证 ACL 容器。第 74 行断言不合法的容器在任何 SQL 调用前失败。 |
| 03 · High | `migrations/versions/20261207_0003_stage13_document_epoch.py:71` | 原有文档更新和删除可以在未推进 epoch 的情况下独立提交。查询所持域行共享锁无法约束这类写入；跨域迁移还会遗留一侧的旧缓存键。 | 新增后继迁移，用同一事务的行触发器覆盖文档写入和删除。不同的旧域、新域按固定顺序各推进一次，授权域缺失则终止变更。第 87 行验证 Alembic 实际输出的升级和回退 SQL，第 114 行验证调用方事务边界。 |
| 04 · High | `mcp/auth.py:313`、`mcp/revalidation.py:90`、`repositories/postgres/domain_security.py:135` | 仅旋转 epoch 会使缓存失效，但控制面撤销角色后，一个新的查询仍能使用签名有效的旧角色声明。缺少 iat 时也无法证明令牌的完整生命周期。 | 按负责人批准方案强制 JWT 携带 iat；查询入口及五道门禁同读 epoch 与 `min_token_iat`，严格要求 `iat > min_token_iat`。过水位失败返回 DENIED、零证据。第 114、135、157、186 行覆盖原子更新、签发时间、六个读取时机、缓存命中与重新签发。 |
| 05 · High | `mcp/server.py:194`、`mcp/revalidation.py:246` | Gate 5 读取结束后先归还 PG 连接和宿主查询租约，HTTP 层才发送数据。在交付等待期间，撤权可以提交，停机也可以认为该查询已结清。 | 由请求的 AsyncExitStack 持有最终 PG 共享锁和原 coordinator 租约至 ASGI 响应交付，发送等待上限 5 秒。领导者从回填 CAS 至响应交付持续持锁，等待者各自进入发布门禁。第 206 行在回填时排入撤权写者，暂停最终发送，验证写者须等到交付或取消后才可取得锁。此边界以 ASGI 交付为准。 |
| 06 · High | `mcp/cache.py:213`、`mcp/service.py:350` | 同一权限键的领导者仍在计算时，Redis 写栅栏发生轮换。原实现允许新栅栏的请求加入旧计算，再用自己的新栅栏验证旧计算结果。 | 单飞槽位同时绑定完整缓存键和捕获的写栅栏。第 413 行暂停旧计算，在新栅栏下完成独立查询，核对旧请求降级且只有一次有效回填。 |
| 07 · High | `mcp/cache.py:100`、`runtime/production.py:384` | Redis 中错放或被改写的响应可能保留正确的文档身份和文件哈希，却带有错误正文。PG 的文档级校验无法据此验证片段正文；原企业父展开也会信任 Web 父缓存正文。 | 使用进程私钥对完整权限键和缓存载荷做 HMAC，验证通过才使用正文。旧版无签名条目走规范重算。企业父展开直接读 PG，Web 父缓存保留原行为。第 465 行验证换键和载荷完整性；`tests/stage10/test_ar5_parent_cache.py:249` 验证 Web 命中后企业父展开仍读取规范完整块。 |
| 08 · High | `mcp/cache.py:156` | 目录进程只在再次读取同一键时删除过期条目。长期处理不重复的合法查询会永久滞留旧证据并耗尽内存。 | 写入时回收过期条目并限制最多 128 个键。第 292 行使用可控时钟验证容量、淘汰和一次性键过期回收。 |
| 09 · High | `mcp/directory_files.py:70`、`mcp/local_runtime.py:229` | O_NOFOLLOW 可以挡住符号链接，但普通文件仍可能有多个硬链接。清单路径因此可能读取另一名称下的内容，并按本地路径所绑定的权限发布。 | 文档和清单都验证已打开 inode 是单链接常规文件，并核对扫描前后身份。第 311 行同时验证目录运行器、同步回执和清单读取边界。 |
| 10 · High | `mcp/local_runtime.py:229`、`mcp/local_runtime.py:348` | 清单和文档曾经分次从路径重新打开。目录或清单被替换时可能组合出不同代的授权与正文。在飞请求还可能继续使用已经撤下的清单或修订。 | 同根清单和正文共享固定根 FD；刷新结束核对清单身份，门禁复核清单和选中文档的文件身份。失败的刷新使先前快照失效。第 328 行验证在飞文档替换、清单替换及刷新失败后拒绝旧状态。 |
| 11 · High | `mcp/directory_files.py:84`、`mcp/local_runtime.py:265` | 共享文件的正文、目录枚举和整批语料均无上限，取消调用还会提前释放刷新锁，留下仍在读取的线程。一个目录即可耗尽独立服务内存，多次取消会放大负载。 | 使用流式目录枚举、逐层 FD、条目和字节预算。取消要等待已经发出的读取结清。第 359、437 行通过小型测试预算和可控工作任务验证超限降级与取消结清。 |
| 12 · High | `runtime/composition.py:353`、`providers/index/schema.py:130` | 宿主仍接受 `schema-v1` 配置，实际创建、校验和读写却无条件使用 v2 ACL 字段。拥有原版 v1 集合的部署会在启动时确定性失败，影响整个共享运行时。 | 实际 schema、写入、投影和独立校验均按配置版本执行；基础设施就绪探针也传递版本。企业挂载继续要求 v2 ACL。第 381 行验证真实 v1 形状在 SDK 替身上可启动、写入和投影，并验证 v2 客户端拒绝该集合。 |

## 生效条件

- 企业 PG 应用迁移 `20261207_0003`，它接在 `20261203_0002` 之后。控制面提交域级角色撤销时，在自己的 UoW 中调用 `bump_epochs(affected_domains, min_token_iat=cutoff)`；同一条 SQL 递增 epoch 并以 GREATEST 单调推进水位。签发方必须在撤权后刷新授权声明并签发 iat **严格大于**水位的新令牌。同秒签发仍拒绝。
- 已有文档的 ACL 移除、域迁出及密级上调会由 PG 触发器更新原域水位。普通内容更新只推进 epoch。文档写入由触发器负责推进纪元；管理方对同一事件另行调用 bump 将造成额外递增。历史隔离域中空 ACL 文档可以在域未初始化时继续维护，任何对未初始化域的 MCP 查询仍会降级。
- 独立目录演示的预算为单篇发布文本 4 MiB、单次语料 16 MiB、最多 8192 个目录条目、64 层目录。普通 CLI 文档哈希按块计算。真实 FD 根目录仍受同样的只读边界。就绪探针通过 `ATLASRAG_MILVUS_SCHEMA_VERSION` 选择物理版本，默认沿用 v1，企业部署须与 RuntimeConfig 的 `schema-v2-acl` 一致。

## 验证记录

| 验证 | 结果 |
|---|---|
| `make format`、`make format-check`、`make lint` | PASS，597 个文件格式通过，Ruff 零错。 |
| `make typecheck`、`make architecture-check` | PASS，严格 mypy 检查 457 个源文件。导入边界和禁止入仓文件检查通过。 |
| `uv run --frozen pytest tests/stage13 -k "not test_mcp_serve_real_loopback"` | **86 passed，1 deselected**，含本次审计文件的 24 项用例和继承 FD 的真实 CLI 子进程。 |
| 持久化、Milvus provider/schema、旧阶段迁移契约、基础设施探针和导入边界 | **636 passed**。 |
| Stage 10 父缓存与生产装配回归 | **53 passed**。 |

沙箱禁止本地 socketpair 唤醒写入。本次离线 pytest 使用工作树外的 epoll 等待上限插件（50 ms），保留测试断言与系统调用。PG 行锁和 Redis 竞争在本轮通过离线 SQL、仓储替身及可暂停的并发交付测试验证。真实 PG 执行与锁调度、Redis/Milvus 服务实例、TCP 监听及修复后的全仓原生验收留给编排器复核。

本次仅处置表列重大问题，未开展低危优化、代码风格整治或无关重构。

CRITICAL_HIGH_FOUND: 12  
VERIFY_STATUS: PASS
