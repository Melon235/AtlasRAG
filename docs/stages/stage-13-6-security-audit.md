# Stage 13.6 共享运行时安全复审

在 `stage/13-enterprise-mcp` 工作树确认并修复 **9 项 High，0 项 Critical**。复审核对了候选索引写入、当前修订修复、全库投影核验、PG 授权事务、发布围栏、宿主版本加载，以及标准库与原生解析器的文件读取路径。

## 发现与回归

下表的回归用例均位于 [test_stage13_6_security_audit.py](../../tests/stage13/test_stage13_6_security_audit.py)。

| 编号 | 严重度 | 触发条件与影响 | 定向修复 | 回归用例 |
| --- | --- | --- | --- | --- |
| 01 | High | Milvus 返回的 v2 投影缺少域或密级时，兼容 v1 的模型会填入隔离默认值。如果 PG 期望值恰为该默认值，缺字段的观测也能通过发布核验，真实索引上的错域可能持续漏召回。 | v2 迭代器在模型转换前要求两个字段实际存在，失败时关闭迭代器。[milvus.py](../../src/atlasrag/providers/index/milvus.py) | `test_strong_v2_proof_requires_observed_security_scalars` |
| 02 | High | 对仍有文档授权的域重跑引导时，缺失的安全状态会被当成新域初始化，已撤销令牌可能因水位归零而重新获准。 | 在授权写事务中读取现有授权域并锁定其状态。缺一行即停止，保留发布围栏。[bootstrap.py](../../src/atlasrag/mcp/bootstrap.py) | `test_missing_established_epoch_cannot_be_reinitialized` |
| 03 | High | 共享维护直接删除有授权的文档时，既有删除触发器只递增 epoch。相同身份和授权重新发布后，删除前签发的令牌可能再次访问。 | 仓储从实际删除行取得旧域和授权状态，在同一调用方 UoW 内用数据库时钟单调推进水位。缺失状态使事务失败。[documents.py](../../src/atlasrag/repositories/postgres/documents.py) | `test_delete_revokes_active_grants_in_caller_transaction` |
| 04 | High | 若版本文件位于语料写入者可控制的目录，文件可被替换。宿主会采信其中的业务版本，引导还会用它确定撤权范围。仅检查路径字符串会漏掉目录 FD 别名。 | 固定输出父目录 FD，核对目录及祖先的设备号和 inode，拒绝语料树内输出。安装前复查父目录身份，并通过固定 FD 原子替换。宿主加载也检查存储边界。[bootstrap.py](../../src/atlasrag/mcp/bootstrap.py) · [app.py](../../src/atlasrag/server/app.py) | `test_versions_cannot_share_the_source_trust_boundary`、`test_output_directory_must_remain_the_pinned_directory` |
| 05 | High | 历史版本文件丢失或遗漏条目时，仅根据该文件和 pending 撤权，可能在 PG 仍有旧授权时清除围栏；挂载新版本表的查询也可能因缺少业务版本持续降级。 | 逐项验证 pending 中的规范文档 ID，并与 PG 实际授权清点核对。无法归属的授权阻断发布，恢复完整清单后可重跑并核验撤权投影。[bootstrap.py](../../src/atlasrag/mcp/bootstrap.py) | `test_withdrawal_requires_complete_grant_inventory`、`test_invalid_managed_inventory_keeps_fence` |
| 06 | High | 隐藏备份和隐藏目录中的支持格式会进入全库同步，即使未列入 MCP 清单也会进入普通检索索引。后续维护还会重新纳入这些文件。 | 引导和 v2 宿主使用相同的可发布路径范围，跳过隐藏组件。启动核验和缺失源处理采用同一规则，显式列入清单的隐藏文档会阻止引导。[directory_files.py](../../src/atlasrag/mcp/directory_files.py) · [scanner.py](../../src/atlasrag/services/sync/scanner.py) · [production.py](../../src/atlasrag/runtime/production.py) | `test_hidden_sources_excluded_from_bootstrap_and_host` |
| 07 | High | 共享维护的原生解析器按路径重新打开源文件。路径替换后再恢复可能使解析内容与已核验修订错配；普通文件扫描也接受硬链接。外部文件内容可能以已授权文档的身份入库。 | v2 原生解析路由从固定 FD 复制单链接常规文件到私有路径，逐块校验修订 SHA-256，再调用原解析器。快照保留到解析结清；标准库二进制适配器继续实施 8 MiB 上限。宿主扫描与启动检查拒绝可见的多链接源。[stdlib_parser.py](../../src/atlasrag/mcp/stdlib_parser.py) · [production.py](../../src/atlasrag/runtime/production.py) | `test_native_provider_reads_only_validated_revision_bytes`、`test_shared_maintenance_rejects_linked_source` |
| 08 | High | 最后一次输入比对原先早于 Milvus 全库核验。在核验期间撤回的清单授权可能仍按旧快照发布。 | 将最终输入比对移到 Strong 核验之后，在源扫描结束时从固定语料根读取授权清单。发现变化即保留围栏，重跑时执行撤权。[bootstrap.py](../../src/atlasrag/mcp/bootstrap.py) | `test_grant_withdrawn_during_strong_verification_keeps_fence` |
| 09 | High | PDF 表格识别会在连续 Unicode 空白的每个位置重复向后搜索管道符，单行的最坏工作量为平方级。列列表还可能在检查表格正文预算前膨胀，阻塞共享维护。 | 按实际管道符分段，再拆分列对齐空白，并在分配时限制列数。识别表区和生成规范表格使用同一个函数。[parsers.py](../../src/atlasrag/mcp/parsers.py) · [stdlib_parser.py](../../src/atlasrag/mcp/stdlib_parser.py) | `test_pdf_columns_preserve_whitespace_and_table_boundaries`、`test_pdf_column_allocation_is_bounded` |

## 其他核对结果

- Dense 和 BM25 使用相同的 PG 授权文档／修订白名单、域和密级表达式，两路读取均使用 Strong 一致性。候选验证、修复和最终核验比较完整投影，包括 `structured_metadata.acl_principals`。PG 五道门禁继续校验调用方。
- 按“停宿主、引导、重启宿主”更新业务版本时，版本映射参与 Redis 缓存指纹。另测仅改变业务版本、保持修订及域 epoch 相同，确认新请求使用不同键并返回新版证据。更新期间仍需由发布方保持输入稳定，文件系统、PG 和 Milvus 各有自己的提交边界。
- 核对了标准库解析器的 FD、字节摘要、单元格预算与表格来源锚点，以及默认解析器的管线指纹。既有 ADR-003、`TEXT_PARENT.source_anchor=None`、`TABLE` 来源锚点和 `web_invoked=False` 契约继续纳入测试。CLI 引导错误仅输出固定消息与异常类型。
- 本轮仅处理上述安全问题，依赖清单、锁文件及冻结阈值均无修改。

## 离线验证

- 设置 `UV_OFFLINE=1` 后，`make format-check`、`make lint`、`make typecheck` 和 `make architecture-check` 全部通过。严格 mypy 检查了 465 个源文件。
- 联合回归覆盖 Stage 13、`tests/contract`、导入边界、Milvus 投影、Stage 5 同步、PG 仓储及生产组合测试，1,793 项通过，排除 1 项真实 TCP 回环。随后补测了输出父目录在发布中途被替换的情况，并重新运行了 Stage 13，188 项通过、1 项回环用例按计划排除，其中本次新增的 25 项全部通过。
- 沙箱测试使用工作树外的 pytest 插件，将空闲 epoll 等待限制为 5 毫秒，以支持线程任务唤醒。PG、Milvus 和 Redis 使用离线替身。宿主机完整 `UV_OFFLINE=1 make verify`、真实 TCP 回环和基础设施联调尚待原生复核。

VERIFY_STATUS: READY_FOR_NATIVE_VERIFY
