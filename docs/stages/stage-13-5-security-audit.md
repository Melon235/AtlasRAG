# Stage 13.5 五格式目录检索安全复审

审查结论为 **0 项 Critical，9 项 High**。下表按根因计数。审查覆盖本地同步与查询共用的五格式解析器、目录快照、检索分支、证据缓存和五道授权门禁。所有修复均在目录运行时或其解析器内，依赖与冻结的领域契约保持原样。

## 发现与修复

生产文件位于 `src/atlasrag/mcp/`。对应回归均在 [专项测试](../../tests/stage13/test_stage13_5_security_audit.py) 中。

| 编号 | 严重度 | 根因、影响及修复位置 | 对应回归 |
| --- | --- | --- | --- |
| H01 | High | 同一文件系统时间片内的等长覆写可保持 stat 元组相同，旧快照会继续发布被替换的正文或沿用旧清单。读取起点距 ctime/mtime 两秒以内时保留已核验字节。在下一次读取及发布门禁中复核内容，跨出窗口后也须先完成一次内容核验才能只用 stat。文档检查结束时再次核对清单。见 `directory_files.py` 的 `scan_files_at`、`snapshot_matches` 及 `local_runtime.py` 的 `_document`、`_verify_manifest`。 | `test_racy_content_is_rechecked_at_gates_and_after_tick`、`test_same_tick_manifest_change_blocks_in_flight_publication`、`test_manifest_rechecked_after_document_read` |
| H02 | High | 可访问文档撤下时只升纪元，重新发布相同角色可让撤销前的 JWT 再次取得证据。现在删除、移出清单及授权收紧在同一把快照锁内更新纪元、水位、修订映射，并清除含受影响域证据的缓存项。父块展开时发现文档已移除会触发类型化撤权错误。见 `local_runtime.py` 的 `_refresh_once`、`expand` 及 `cache.py` 的 `discard_evidence_in`。 | `test_withdrawal_invalidates_token_and_in_flight_cache` 的五种撤销交错 |
| H03 | High | ZIP 预检限制的是普通中央目录。Python 3.11 的 `ZipFile` 还能依据 ZIP64 定位记录选用另一套目录参数，并在应用复核数量之前分配成员对象。现在在构造 `ZipFile` 前拒绝这种目录切换。见 `parsers.py` 的 `_check_directory`。 | `test_alternate_zip_directory_rejected_before_opening_members` |
| H04 | High | XML 的原始字节数和节点数没有约束命名空间展开后的名称总量，短前缀可导致构树阶段分配大量长名称。现在先以未展开的名称检查深度、节点数和命名空间开销，按 32 Mi 个字符的保守上界准入，再构树。见 `parsers.py` 的 `_check_expanded_names`。 | `test_qualified_names_charged_before_tree_allocation` |
| H05 | High | Excel 共享字符串在空白判断之后才计量。重复的空白引用可以持续消耗 CPU 而不产生证据。现在每次解引用在扫描字符串之前计量，整个工作簿共用 8 Mi 个字符的额度。见 `parsers.py` 的 `_SharedStrings.lookup`。 | `test_shared_string_budget_includes_skipped_cells_across_sheets` |
| H06 | High | PDF 只按最终解码结果扣减预算，中间过滤结果、逐字节预测器及逐字形映射可占住所有查询共用的刷新任务。现在逐级扣减解码预算，预测器输入与映射字节分别按整份文档限额 1 MiB，并为重复流引用计量。见 `_pdf.py` 的 `Document.stream`、`_predictor`、`_lines`。 | `test_decoded_intermediate_stages_consume_document_budget`、`test_predictor_budget_is_shared_by_pages`、`test_glyph_budget_covers_all_text_objects` |
| H07 | High | 压缩对象流中每个内嵌对象各自重新获得解析额度，而已解析对象全部保留在同一文档内，可造成进程级内存放大。普通对象与内嵌对象现在共用 300,000 个语法项的额度。十六进制串也不再为每个空白分段创建临时对象。见 `_pdf.py` 的 `Reader`、`Document.unpack`。 | `test_object_streams_share_retained_token_budget` |
| H08 | High | PDF 在文本对象外设置字体或恢复图形状态时，旧实现可能静默使用错误编码。回归中文本映射明确指定数字 1，旧路径会返回 9。现在保存、恢复字体状态，并在子页未声明字体类别时沿页树取父级字体。见 `_pdf.py` 的 `_lines`、`pdf_pages`。 | `test_pdf_uses_font_state_for_numeric_evidence` |
| H09 | High | 词项极少的块基本不占索引账面预算，宽匹配查询又为全部命中构造两路候选，再截断 Top‑K。两者叠加可耗尽共享进程内存或长时间占用事件循环。现在逐块计入保留对象成本，按词项交集计算文档频率，每个分支仅为排入 Top‑K 的命中构造候选。分数和同分排序键保持原样。见 `local_runtime.py` 的 `_index`、`retrieve`。 | `test_empty_term_blocks_consume_retained_index_budget`、`test_wide_match_builds_only_branch_top_k` |

## 边界复核

- **OOXML**。核对当前 Python 3.11 的本地头签名、文件名及成员终点检查，以及应用的解压上限、实际长度和 CRC 校验。成员仅在内存按精确路径取用，没有文件提取或递归打开嵌套包。部分前缀、大小写近似名称及冗余数据描述符不是独立的授权来源，本次未查实其造成越权。UTF‑16 声明、DTD、实体、NUL、缺失部件、非法行号、超宽稀疏表和空白 Sheet 名均有拒绝路径。
- **PDF**。复核 Flate、ASCII85、CMap 范围及重复键、递归深度和页树重复节点。奇数字节或非法 UTF‑16 目标会拒绝解析。冻结文本契约允许部分控制字符，HTTP 结果通过 JSON 编码。用普通 64 KiB 行数据测量，Paeth 修复前耗用约 36–38 毫秒 CPU，修复后约 17–22 毫秒；整份文档的保护由累计额度执行，不依赖机器耗时。
- **发布与隔离**。路径校验保留原始 POSIX 拼写，视觉相同而 Unicode 编码不同的两个文件各使用自己的 ACL。缓存命中仍经过最新域纪元、签发水位及证据复验。所有格式验证了 `L1…Ln`、`web_invoked=false`、正文空锚点和表格非空锚点。快照锁协调本进程发布及缓存交付；独立文件写入者不持有这把锁，两秒策略面向同机时钟的本地文件系统。测试覆盖最终核验前的变化，不把核验后的独立磁盘写入视为同一事务。

## 离线验证

专项回归 **32 项通过**。资源限额测试使用小型样本和缩小的配额，同时间片测试模拟内核返回相同 stat；撤权测试在查询暂停期间真实修改临时文件并刷新。验证使用 `UV_OFFLINE=1`，沙箱异步测试沿用工作树外的 epoll 等待上限。原生全仓 `make verify` 和真实 TCP 监听由编排器验收。

| 离线门禁 | 结果 |
| --- | --- |
| `ruff format --check .`、`ruff check .` | 615 个文件格式通过，lint 通过 |
| `mypy --strict src/atlasrag scripts tests` | 461 个源文件通过 |
| `make architecture-check`、`git diff --check` | 导入边界、禁止跟踪文件检查及差异检查通过 |
| `pytest tests/stage13 -k 'not test_mcp_serve_real_loopback'` | 140 通过，1 项暂缓 |
| 同次运行 Stage 13、全部 `tests/contract` 和 `tests/test_import_boundaries.py`，使用相同筛选 | **1,543 通过，1 项暂缓**，耗时 218.36 秒 |

VERIFY_STATUS: READY_FOR_NATIVE_VERIFY
