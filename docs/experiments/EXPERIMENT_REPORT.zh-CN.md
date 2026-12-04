# AtlasRAG 实验评测与可复现研究报告 (`EXPERIMENT_REPORT`)

> **语言版本：** **简体中文** | [English](EXPERIMENT_REPORT.en.md)
> **原始证据归档：** [`EXPERIMENTAL_EVIDENCE_SUMMARY.md`](../stages/stage-12-closeout/EXPERIMENTAL_EVIDENCE_SUMMARY.md) · [`evidence_integrity.json`](../stages/stage-12-closeout/evidence_integrity.json) · [`Stage 9 Final Scorecard`](../stages/stage-09-closeout/FINAL_SCORECARD.md)
> **图表可复现脚本：** [`docs/assets/experiments/generate_charts.py`](../assets/experiments/generate_charts.py)

---

## 执行摘要

本报告系统汇总并交叉核对了 AtlasRAG 在 **Stage 9（多篇真实 PDF 诊断基准与 DeepEval 评测）** 与 **Stage 12（`representation-v2` CUDA BGE A/B 消融、Redis 会话缓存隔离、Live Run 3 浏览器端到端验收及 `7/7` 零付费实卡补充资格测试）** 中取得的全部实证结果。

所有数据均严格对应已保存的只读 JSON 报告与哈希完整性清单，对单次付费运行（`N=1`）、合成小语料规模、预算拦截导致的 `NOT_EXECUTED` 指标及延期外网搜索场景保持完全透明披露。

---

## 实验总览索引

| 实验编号 | 实验主题 | 数据集与模型配置 | 核心实证结论 |
|---|---|---|---|
| **E1** | Stage 9 真实 PDF 检索诊断 (`DIAGNOSTIC_SUBCORPUS_50_FINAL`) | `50` 篇 ArXiv PDF (`open_ragbench`) · `30` 查询 (`24 TEXT / 6 TEXT_TABLE`) · Web OFF · Cache OFF | 全部 `30/30` 命中 Rank-1（**`Hit@1/MRR/nDCG@10 = 1.0`**）；揭示小规模子集饱和度问题，并测定 Dense `73.79ms` / BM25 `18.27ms` / Fusion `12.25ms` / Rerank `349.72ms`。 |
| **E2** | Stage 9 `DeepEval 4.2.4` 生成质量局部评测 (`DEEPEVAL_PANEL_20_PARTIAL`) | `20` 题（`16 TEXT / 4 TEXT_TABLE`） · `deepseek-flash` Judge | 评测覆盖进度 **`43/100`** 项指标-用例（非质量得分百分比）：**Faithfulness `0.9917` (`20/20`)**、**Answer Relevancy `0.9273` (`20/20`)**、Contextual Relevancy `0.2587` (`3/20`)；Precision/Recall **`0/20 NOT_EXECUTED`**（硬预算上限拦截，非 `0`）。 |
| **E3** | 受控 CUDA BGE A/B 消融与 `v1 -> v2` 重建验证 | `OD12-02` (`4` 文件 / `13` 规范分块) + 外部对照 · `BAAI/bge-reranker-v2-m3` FP16 (`cuda:0`) · `3` 轮重复 | `representation-v2`（仅对 `TABLE` 拼接 `' > '.join(section_path)`）将 `Sub-1` 得分从 **`0.218503` 提升至 `0.959762`**（`+0.741259`）；`5` 组负向对照全部 `< 0.05`，**阈值为 `0.50 / 0.20` 零改动**。 |
| **E4** | Redis Query Cache 会话隔离与端到端延迟对比 | `OD12-02` · Session A vs Session B · 真实 DeepSeek + Redis `8.2.10` | Session A：**`2,712.66 -> 5.07 ms`（`~535x`）**；Session B：**`1,388.81 -> 6.75 ms`（`~206x`）**；Session B 对同一问题首查严格 `MISS`；缓存命中 `0` LLM 调用。 |
| **E5** | Stage 12 Live Run 3 + `F12-FINAL-02` 裁决 + `7/7` 零付费实卡验收 | Headless Chromium + CUDA Qwen3/BGE + PG/Milvus/Redis + `deepseek-flash` | Run 3 历史记录 **`PARTIAL_FAILURE`**；`F12-FINAL-02` 定位 `wpb1_runner.py` 误断言并回溯裁定 `Sub-8 PASS`；`7/7` 零付费实卡 **`PASS`**；**`local-first-7` `ACCEPTED`**（原 8 场景 `NOT PASSED`）。 |
| **E6** | Live Run 3 算力资源足迹与 Token 账本核算 | `RTX 3070 Laptop GPU (8,192 MiB)` · `7,805 MiB` WSL2 Host RAM | `8/8` 次 `deepseek-flash` 请求全数结算（`2,927` tokens / **`$0.001132236`**）；加载双离线模型并于查询结束后实测 VRAM **`4,923 MiB`**、Host RAM **`5,233 MiB`**。 |

---

## E1 · Stage 9 50 篇真实 PDF 检索诊断 (`DIAGNOSTIC_SUBCORPUS_50_FINAL`)

### 1.1 实验设置与样本替换透明说明
- **语料来源：** `vectara/open_ragbench`（Git Revision `63f6b052ff83508b08e242db42263ee708815c26`）。
- **解析故障与确定性替换：** 初选 `50` 篇中的 `5` 篇目标 PDF（`2408.07372v2`、`2410.08287v3`、`2412.03848v3`、`2412.05495v6`、`2408.14507v2`）在真实 MinerU 归一化及 Docling 回退阶段触发 `ProviderResponseError` 布局异常。按照既定预留面板规则（`replacement_seed=20261124`），在**执行任何检索之前**通过确定性算法补充替换了 `5` 个 TEXT 查询及对应 `qrel` 干扰文档，冻结为 **`DIAGNOSTIC_SUBCORPUS_50_FINAL`**（`30` 篇目标文档 + `20` 篇干扰文档 = `50` 篇唯一 PDF，`50/50 READY`，`SAFE_TO_SERVE`）。由替换引入的选择偏差已如实披露。
- **查询条件：** `30` 个查询（`24` `TEXT` + `6` `TEXT_TABLE`），直接调用生产 `LocalEvidenceRunner`，关闭 Web 搜索、Query Cache 与 Parent Cache，无付费 LLM 调用。

### 1.2 分阶段检索质量与延迟实测

| 检索阶段 | Hit@1 / Hit@5 / Hit@10 | Recall@5 / Recall@10 | MRR@10 | nDCG@10 | 平均耗时 (ms) |
|---|---:|---:|---:|---:|---:|
| **Dense (`Qwen3-Embedding-0.6B` + Milvus HNSW)** | `1.0 / 1.0 / 1.0` | `1.0 / 1.0` | `1.0` | `1.0` | `73.79` |
| **BM25 (`Milvus` Sparse)** | `1.0 / 1.0 / 1.0` | `1.0 / 1.0` | `1.0` | `1.0` | `18.27` |
| **Hybrid Fusion (`RRF k=60`)** | `1.0 / 1.0 / 1.0` | `1.0 / 1.0` | `1.0` | `1.0` | `12.25` |
| **Cross-Encoder Reranker (`BGE-v2-m3` CUDA)** | `1.0 / 1.0 / 1.0` | `1.0 / 1.0` | `1.0` | `1.0` | `349.72` |

- **方法学研判：** 在 `50` 篇文档粒度下，Reranker 相比 Fusion 呈现 `0 helpful / 0 hurt / 30 unchanged`（平均排名变化为 `0`），证明该规模已达到文档级检索饱和点，**不能用于区分检索策略优劣，亦不等同于生成质量或 chunk 级精度**。这也直接推动了后续 Stage 12 采用针对性 `TABLE` 消融实验（见 **E3**）。

---

## E2 · Stage 9 `DeepEval 4.2.4` 生成质量评测 (`DEEPEVAL_PANEL_20_PARTIAL`)

- **评测面板与模型：** 从上述语料抽取 `20` 题固定面板（`16` `TEXT` + `4` `TEXT_TABLE`），通过完整 `RetrievalRunner` / `RagCore` 产出 `20/20` 个生产回答（`0` 技术错误），采用官方 `deepeval==4.2.4` 与 `deepseek-flash`（关闭 thinking 模式）作为 Judge。
- **预算与覆盖率事实（依据最终合并账本 [`FINAL_SCORECARD.md`](../stages/stage-09-closeout/FINAL_SCORECARD.md)）：** 在保守账本上限（`$0.787038 / $0.80` 触发 `APPROVED_DEFERRED`）下，实测评测覆盖进度为 **`43/100`** 项指标-用例（即 5 项指标 × 20 用例的覆盖份额，并非质量得分百分比）：

| DeepEval 指标 | 完成度 | 执行状态 | 总均值 | `TEXT` 分片 | `TEXT_TABLE` 分片 | 说明 |
|---|---:|---|---:|---:|---:|---|
| **Faithfulness** | **`20/20`** | `COMPLETE` | **`0.9917`** | `0.9896` | `1.0000` | 高度忠实于召回上下文，但非全 1.0 |
| **Answer Relevancy** | **`20/20`** | `COMPLETE` | **`0.9273`** | `0.9180` | `0.9643` | 紧扣问答意图，高于局部片段冗余扰动 |
| **Contextual Relevancy** | `3/20` | `PARTIAL` | `0.2587` | — | — | 仅 3 个 TEXT 样本（`0.0822`、`0.2414`、`0.4524`），达预算上限停机，**不可外推全量** |
| **Contextual Precision** | `0/20` | `NOT_EXECUTED` | `null` | `null` | `null` | 因 `BudgetExceededError` 阻断，**严禁记为 `0.0`** |
| **Contextual Recall** | `0/20` | `NOT_EXECUTED` | `null` | `null` | `null` | 因 `BudgetExceededError` 阻断，**严禁记为 `0.0`** |

- **引用检查边界提示：** Stage 9 捕获阶段对回答的引用检查分类为 **`MARKER_ONLY`**（`20/20` 包含非空且匹配答案中的引用标记），尚未执行声明级蕴含验证。

---

## E3 · 受控 CUDA BGE 表格表征 A/B 消融与 `v1 -> v2` 重建验证

### 3.1 问题发现与实验假设
在 Stage 12 真实语料测试中，针对 `01_helios_overview.md` 中的参数表查询 `Sub-1`（*“What is the Helios Gateway telemetry port and maintenance window?”*），系统在 `representation-v1` 下被 `BGE-reranker-v2-m3` 判定为 **`0.218503` (`AMBIGUOUS`)**，未能一步进入 `ANSWER`。原因是表块原文只含 Markdown 表头与行值，脱离了文档标题与 `Telemetry & Ports` 章节语义。

为在不破坏原有充分性阈值（`sufficient_rerank_score=0.5`, `ambiguous_rerank_score=0.2`）的前提下根治该问题，我们在真实 **`BAAI/bge-reranker-v2-m3`**（`953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`, `cuda:0`, `float16`, 每个查询独立运行 `3` 次，观测 **`max_repeat_spread=0.0`**）上对比 4 种表格渲染变体与 9 组正/负对照：

![CUDA BGE A/B Representation Experiment](../assets/experiments/bge_ab_representation_comparison.png)

### 3.2 主消融结果（`Sub-1` `helios_table`）

| 查询与作用域 | `A_raw` (`representation-v1`) | `B1_breadcrumb_newline` (`representation-v2` 采纳方案) | `B2_headings_double_newline` | `B3_leaf_heading` |
|---|---|---|---|---|
| `sub1_registered` (`01_helios_overview.md`) | `0.218503` (`AMBIGUOUS`) | **`0.959762` (`SUFFICIENT`)** | `0.951323` (`SUFFICIENT`) | `0.416381` (`AMBIGUOUS`) |
| `sub1_md_scope` (`MD`) | `0.218503` (`AMBIGUOUS`) | **`0.959611` (`SUFFICIENT`)** | `0.951414` (`SUFFICIENT`) | `0.416737` (`AMBIGUOUS`) |
| `sub1_unfiltered`（全 4 篇） | `0.579638`（误把 `aurora` 排第 1；`helios_table` 仅 `0.218669` 排第 2） | **`0.959611`**（`helios_table` 跃升第 1） | `0.951323`（第 1） | `0.580174`（仍把 `aurora` 排第 1） |
| `diag_port_only` | `0.427038` (`helios_arch`, `AMBIGUOUS`) | **`0.952131`** (`helios_table`, `SUFFICIENT`) | `0.936518` | `0.427038` |
| `diag_maint_only` | `0.024657` (`INSUFFICIENT`) | **`0.727975`** (`SUFFICIENT`) | `0.662906` | `0.016029` |

### 3.3 正向与负向对照验证（无假阳性扩张）

| 对照类型与用例 | 头部命中对象 | `A_raw` (`v1`) | `B1_breadcrumb` (`v2`) | 阈值校验 |
|---|---|---:|---:|---|
| 正控：`ext_table_positive` | 外部表格 | `0.918040` (`SUFFICIENT`) | **`0.995719`** (`SUFFICIENT`) | 通过 |
| 正控：`sub2_registered` / `sub7` / `sub8` | 跨文档 / 存储 / 缓存 | `0.996364` / `0.990514` / `0.998726` | **`0.996364` / `0.990514` / `0.998726`** | 通过 |
| 负控：`sub6_negative_registered` (`RFC 6585` 仅外网) | `helios_table` | `0.001383` (`INSUFFICIENT`) | **`0.000649`** (`INSUFFICIENT`) | 严格拒答 |
| 负控：`distractor_same_doc_ipv6` / `oncall` | `helios_arch` | `0.027169` / `0.043937` | `0.027169` / `0.043937` | 严格低于 `0.20` |
| 负控：`distractor_unrelated_prom` / `ext_table_unrelated` | 干扰表 | `0.001082` / `0.000191` | `0.000449` / `0.000080` | 无任何膨胀 |

### 3.4 `v1 -> v2` 全链路索引重建与缓存失效验证
经 `test_s12_wpb1_option_b_v1_to_v2_rebuild_and_cache_invalidation`（`0` 付费调用）验证：配置从 `representation-v1` 切换至 `representation-v2` 时，启动阶段自动识别指纹失配进入 `RuntimeMode.BLOCKED`；运行 `coordinator.recover()` 后重算全部 `4` 篇文档 `current_revision_id`，通过 `Milvus.iter_all_projection()` 核实 `10` 条活跃可检索块集合精确对齐（**旧 `v1` 向量 0 残留**），同时 `CacheFreshnessBarrier.enforce()` 自动清退 Redis 陈旧 `atlasrag:query:*` 键并恢复 `TRUSTED`。

---

## E4 & E5 · Redis 会话缓存隔离、Live Run 3 与 `7/7` 零付费实卡补充验收

![Redis Session Cache and Pipeline Latency](../assets/experiments/redis_cache_and_latency_breakdown.png)

### 4.1 端到端 Chrome Web UI 实测耗时与场景矩阵（`OD12-02` 语料）

| 场景 | 会话 | 缓存状态 | Live Run 3 SSE 耗时 (ms) | Zero-Paid CUDA 耗时 (ms) | DeepSeek 调用 (Run 3) | 客观验收定性 |
|---|---|---|---:|---:|---:|---|
| `Sub-1` | `A` | `MISS` | `2,712.66` | `316.16` | `2`（重写+生成） | `PASSED`（精准 `[L1]` `TABLE` 引用） |
| `Sub-2` | `A` | `MISS` | `1,472.89` | `188.69` | `2` | `PASSED`（跨文档综合 `[L1..L3]`） |
| `Sub-3` | `A` | **`HIT`** | **`5.07` (`~535x`)** | `12.41` | **`0`** | `PASSED`（同会话复用） |
| `Sub-4` | `B` | **`MISS`** | **`1,388.81`** | `118.19` | `2` | `PASSED`（严格跨会话隔离） |
| `Sub-5` | `B` | **`HIT`** | **`6.75` (`~206x`)** | `6.50` | **`0`** | `PASSED`（新 `trace_id`） |
| `Sub-6` | `B` | `—` | `—` | `—`（诊断负控 `0.000649 -> WEB`） | `0` | **`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`** |
| `Sub-7` | `B` | `—` | `Cancelled` | `Cancelled` | **`0`** | `PASSED`（`barrier_entered=1`, `barrier_cancelled=1`） |
| `Sub-8` | `B` | `MISS` | `1,489.32` | `177.49` | `2` | 历史 Run 3 误判失败 -> **`F12-FINAL-02` 回溯通过 + 7/7 补充通过** |

### 4.2 状态定性严格区分（绝不混同）
- **Historical Run 1 & 2：** `FAILED`。
- **Historical Run 3 (`wpb1-ee7f3c8848cd-63d92b35e08c`)：** **`PARTIAL_FAILURE`**（原样不可篡改保留；仅在结尾 `Sub-8` 被旧测试断言 `source_anchor != None` 误判中断，实质 `Sub-8` 服务端已正确返回 `450 seconds`、`256 KiB`、`X-Helios-Bypass: 1` 及 `[L1]/[L2] TEXT_PARENT`）。
- **`F12-FINAL-02` 独立裁决：** 仅修复测试断言使其符合 `ParentContextService` 设计契约后，结合 **7/7 零付费全栈（CUDA Qwen/BGE + PG/Milvus/Redis + Chromium）资格通过** 与 `59/59` Stage 12 浏览器套件全绿，Owner 批准免除第 4 次付费运行并裁定 **`local-first-7` `ACCEPTED`**。
- **原 8 场景全量 `WP-B1` 验收：** 明确记录为 **未通过（NOT PASSED）**（因 `Sub-6` 延期且历史 Run 3 录得 `PARTIAL_FAILURE`）。

---

## E6 · Token 成本核算与 RTX 3070 8GB 硬件资源足迹

![Hardware Footprint and DeepEval Summary](../assets/experiments/resource_footprint_and_deepeval_summary.png)

1. **Live Run 3 付费 Token 精确账本（`8/8` 结算完成，无悬空预扣）：**
   - `Sub-1`：`QUERY_REWRITE` `155` tok (`$0.000060900`) + `ANSWER` `489` tok (`$0.000202500`)
   - `Sub-2`：`QUERY_REWRITE` `182` tok (`$0.000079800`) + `ANSWER` `677` tok (`$0.000278700`)
   - `Sub-4`：`QUERY_REWRITE` `155` tok (`$0.000060900`) + `ANSWER` `490` tok (`$0.000128436`，命中 `256` Prompt Cache tokens)
   - `Sub-8`：`QUERY_REWRITE` `164` tok (`$0.000067200`) + `ANSWER` `615` tok (`$0.000253800`)
   - **全流程总计：** Prompt `2,561` (`256` 缓存 / `2,305` 未缓存) + Output `366` = **`2,927` 总 Tokens**，全部估算费率 **`$0.001132236`**。
2. **RTX 3070 8GB 显存与 WSL2 主机内存曲线：**
   - **GPU VRAM (`8,192 MiB` 上限)：** `2,120 MiB`（Baseline）-> `4,894 MiB`（Pre-Query 加载双本地模型，`PyTorch CUDA allocated = 2,219.4 MiB`, `reserved = 2,228.0 MiB`）-> **`4,923 MiB`**（Post-Query 查询结束后实测值，剩余 `>3.2 GiB` 余量）。
   - **Host RAM (`7,805 MiB` WSL2 上限)：** `2,601 -> 5,157 -> 5,233 MiB`（同时 Swap 由 `1,303 -> 1,658 MiB`）。因此在用户手册中推荐日常生产/测试环境配置 `16 GiB+` 系统内存以留出充裕 Docker 缓冲。

---

## 五、可复现指南与方法论边界限制

### 5.1 零付费全栈与图表复现命令

```bash
# 1. 重跑图表生成脚本（依赖 matplotlib 与系统/Windows CJK 字体）
python docs/assets/experiments/generate_charts.py

# 2. 复现全量 Stage 12 浏览器端到端套件（需启用隔离 Chromium 环境；0 付费 API 调用）
LD_LIBRARY_PATH="/home/melon/miniconda3/envs/agent/lib" \
PYTHONPATH="$PWD/src:$PWD/tests:$PWD:/home/melon/.cache/atlasrag-pw-site" \
ATLASRAG_REQUIRE_BROWSER_E2E=1 \
.venv/bin/python -m pytest tests/stage12 -v
```

### 5.2 方法论局限性披露
1. **Stage 12 语料规模局限：** `OD12-02`（`4` 文件 / `1,222` 字节 / `13` 分块）用于验证端到端全链路、表格上下文修复、缓存隔离、取消和核算账本；大规模长文检索需参照 Stage 9（`50` 篇真实 PDF）诊断基线并做更大规模评测。
2. **单次实盘采样（`N=1`）与零付费组合：** Live DeepSeek 浏览器实盘为经审计认可的 `N=1` 运行记录（`8` 次结算请求），稳定性补充由 `7/7` 零付费实卡全链路测试与 `59/59` Chromium 套件共同保障。
3. **DeepEval LLM-Judge 局限：** Stage 9 生成指标基于 `deepseek-flash` LLM-as-a-Judge，不等价于人工医学/工程精标真值；`Contextual Relevancy (3/20)`、`Precision/Recall (0/20)` 受预算保护停机影响保持部分/未执行态。
4. **外网检索与企业扩展延期：** `Sub-6` / `S12-11`（实时 SearXNG）、Stage 13（外包给外部服务商的仅本地 MCP）与 Stage 14 性能压力测试保留明确延期与交接边界。
