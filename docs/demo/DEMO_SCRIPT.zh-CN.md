# AtlasRAG Web Demo 交互演示剧本 (`DEMO_SCRIPT`)

> **语言版本：** **简体中文** | [English](DEMO_SCRIPT.en.md)
> **前置部署指南：** 请先参照 [`docs/web-demo-launch.md`](../web-demo-launch.md) 启动 Docker 基础设施、同步知识目录并启动 `atlasrag serve`。

---

## 一、演示准备（Pre-Demo Checklist）

1. 在终端 1 确认服务已启动（监听 `http://127.0.0.1:8000/`），并提前完成知识库同步（以 `OD12-02` 4 篇合成运维文档为例：`01_helios_overview.md`、`02_helios_cache_policy.md`、`03_aurora_scheduler_notes.txt`、`04_borealis_storage.md`）。
2. 在终端 2 运行就绪确认（使用 `--no-sync` 保留已同步的可选 CUDA 依赖，**全程 0 付费开销**）：
   ```bash
   uv run --no-sync atlasrag health --ready
   uv run --no-sync atlasrag status --refresh
   ```
   确认返回 `mode=SERVING ready=True verified=True` 且 `postgres / milvus / redis / embedding / reranker` 均显示 `HEALTHY`。（注：在离线/无外网环境下 `searxng` 显示 `UNHEALTHY` 属于预期行为，不影响本地 RAG 就绪状态。）
3. 浏览器打开 **`http://127.0.0.1:8000/`**，核对顶部绿色状态胶囊显示 **`Ready`** 与 **`knowledge_verified=true`**。

---

## 二、7 步标准功能演示流程（对应 Run 3 Chromium 实证场景）

### 场景 1 · 元数据白名单过滤 + `TABLE` 精准引用 (`Sub-1`)
- **操作：**
  - 展开 **Optional Query Filters**：`file_name` 填入 `01_helios_overview.md`，`source_type` 选择 `MD`。
  - 输入问题：`What is the Helios Gateway telemetry port and maintenance window?`
  - 点击 **Submit Query**。
- **预期效果（对照截图 [`01_sub1_filtered_local_miss.png`](../assets/screenshots/01_sub1_filtered_local_miss.png)）：**
  - 状态栏实时滚动 10 条 SSE 事件（`1. ACCEPTED` -> `2. DENSE` -> `3. BM25` -> `4. FUSION` -> `5. RERANKER` -> `6. EVIDENCE` -> `7. SUFFICIENCY` -> `8. ROUTING` -> `9. ANSWER` -> `10. FINAL`）。
  - 显示 `Cache: MISS`；答案准确给出 `9443` 与 `Sunday 02:00 UTC`，Local Citations 展示 **`[L1] 01_helios_overview.md (Type: TABLE | Heading: Telemetry & Ports)`**。

### 场景 2 · 清空过滤 + 跨文档多来源综合 (`Sub-2`)
- **操作：** 点击 **Clear Filters**，输入跨文档问题：`Which telemetry port does Aurora Batch Scheduler depend on, and what are Aurora's heartbeat interval and Helios Gateway's warmup time?`，点击提交。
- **预期效果（对照截图 [`02_sub2_cross_doc_miss.png`](../assets/screenshots/02_sub2_cross_doc_miss.png)）：**
  - 答案综合 `9443`、`12 seconds`、`18 seconds`，并在 Citations 同时展示 `[L1]` (`03_aurora_scheduler_notes.txt`, `TEXT_PARENT`)、`[L2]` (`01_helios_overview.md`, `TEXT_PARENT`) 与 `[L3]` (`01_helios_overview.md`, `TABLE`)——注意 `TEXT_PARENT` 不伪造页码/行号。

### 场景 3 · 同会话 Redis Query Cache 毫秒级命中 (`Sub-3`)
- **操作：** 重新选回与场景 1 完全一致的过滤条件与问题，在**同一浏览页（Session A）**再次提交。
- **预期效果（对照截图 [`03_sub3_same_session_hit.png`](../assets/screenshots/03_sub3_same_session_hit.png)）：**
  - 仅出现 `1. ACCEPTED` 与 `2. FINAL: cache_status=HIT`，跳过检索与 DeepSeek 调用（`0` 付费 token），端到端耗时由秒级（Run 3 实测 `2,712.7 ms`）降至 **`~5–15 ms`**（Run 3 实测 `5.1 ms`）。

### 场景 4 & 5 · `New Session` 跨会话隔离 (`Sub-4` & `Sub-5`)
- **操作：**
  1. 点击顶部 **`New Session`** 按钮（观察 Session ID 切换为新的 `web_*` 标识，页面 Turn History 清空）。
  2. 再次提交与场景 1 相同的查询与过滤条件（`Sub-4`）。
  3. 再重发一遍相同查询（`Sub-5`）。
- **预期效果（对照 [`04_sub4_session_b_miss.png`](../assets/screenshots/04_sub4_session_b_miss.png) 与 [`05_sub5_session_b_hit.png`](../assets/screenshots/05_sub5_session_b_hit.png)）：**
  - `Sub-4` 严格触发 **`Cache: MISS`**（验证不同浏览器会话之间互不越权命中缓存，Run 3 实测 `1,388.8 ms`）。
  - `Sub-5` 在 Session B 内触发 **`Cache: HIT`**（生成全新 `trace_id`，耗时降为 `6.7 ms`）。

### 场景 6 · 运行中点击 `Cancel` 与断连结算 (`Sub-7`)
- **操作：** 提交一个新本地未命中问题（如 `Summarize Borealis Snapshot Store retention, checksum algorithm, and compression level.` 配合 `04_borealis_storage.md`），在 SSE 阶段立即点击红色 **`Cancel`** 按钮。
- **预期效果（对照 [`07_sub7_browser_cancelled.png`](../assets/screenshots/07_sub7_browser_cancelled.png)）：**
  - 浏览器 `AbortController` 立即中止 Fetch 流；UI 进入黄色 **`Cancelled`** 状态并诚实提示服务端断连监管与资源 settled 清理信息；此前历史轮次表保持完好不被覆盖。

### 场景 7 · 取消后下一轮健康恢复 (`Sub-8`) & CLI 优雅停机
- **操作：** 清空过滤器，提出未命中过的新问题：`What are Helios Edge Cache default TTL, max object size, and bypass header?`（未命中缓存的查询将调用托管 `DeepSeek` API）；完成后在终端 2 执行 `uv run --no-sync atlasrag stop`。
- **预期效果（对照 [`08_sub8_post_cancel_recovery.png`](../assets/screenshots/08_sub8_post_cancel_recovery.png)）：**
  - 系统未发生卡死或连接池泄漏，顺利回答 `450 seconds`、`256 KiB`、`X-Helios-Bypass: 1` 并标注 `[L1]`/`[L2]` `02_helios_cache_policy.md`。
  - `atlasrag stop` 输出 `Clean shutdown verified ...`，释放 `runtime.lock`。

---

> **边界提示：** 实时外网联网回退场景（`Sub-6` / `S12-11`）已在 `ADR-003` 中批准延期（`DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION`），不纳入本次本地优先交互演示步骤。
