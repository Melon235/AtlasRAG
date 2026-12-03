# AtlasRAG 开发演进史与分支归档规划 (`DEVELOPMENT_HISTORY.md`)

> 本文档记录 AtlasRAG 从 Stage 0 仓库奠基到 Stage 12 本地优先 Web 应用交付与 `v1.0.0` 发布准备的完整阶段演进脉络、全量已合并 PR 账本及历史分支归档方案。

---

## 1. 架构治理与阶段演进脉络

AtlasRAG 遵循《[完整最终架构设计手册](../architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md)》及三份经项目 Owner 批准的架构决策记录（ADR），采用“**先冻结契约与边界、再增量实现并独立核验**”的阶段式交付模式：

| 演进期 | 核心阶段 | 架构演进与工程里程碑 | 终态核验结论 |
|---|---|---|---|
| **奠基与契约冻结** | Stage 0 – Stage 2 | 建立 `src/atlasrag/` 分层目录与静态边界守卫；冻结 Domain 不可变 Pydantic v2 契约、`Application`/`Graph` 禁直连 SQL/Redis/HTTP 规范；搭建 PostgreSQL `17.8`（不含 `pgvector`）、Milvus `v2.6.20` (`etcd` + `MinIO`)、Redis `8.2.10`、SearXNG 基础设施及 Alembic 迁移。 | `COMPLETE / ACCEPTED / MERGED` |
| **Part I 文档摄取与索引平面** | Stage 3 – Stage 5 | 实现多格式解析（Markdown/TXT 原生、Docling DOCX/XLSX、MinerU PDF + Docling 回退）、`chunker-v7` 结构分块（`TEXT_PARENT` / `TEXT_CHILD` / `TABLE`）、`Qwen/Qwen3-Embedding-0.6B` CUDA 向量化、PostgreSQL + Milvus 双写原子发布、`KnowledgeDirectoryScanner`、`pipeline_fingerprint` 对账、安全恢复与 `SAFE_TO_SERVE` 核验。 | `COMPLETE / ACCEPTED / MERGED` |
| **Part II RAG 检索与回答编排** | Stage 6 – Stage 8 | 实现 Milvus Dense HNSW + BM25 双路混合检索与 RRF (`rrf_k=60`) 融合、`BAAI/bge-reranker-v2-m3` 交叉重排、`ParentContextService` 父上下文恢复、确定性充分性阈值门控（`>=0.50`）、`LangGraph` 纠错路由与语义重试、`DeepSeek` 回答生成与 `[L*]`/`[W*]` 引用核验、`SessionQueryCache` 写栅栏与本地可信门禁。 | `COMPLETE / ACCEPTED / MERGED` |
| **Part III 实验评测基线** | Stage 9 | 在 `vectara/open_ragbench` `50` 篇真实 PDF（`DIAGNOSTIC_SUBCORPUS_50_FINAL`）与 `20` 题 `DeepEval 4.2.4` 面板完成实证评测；明确暴露诊断子集 Hit@1 饱和度问题，并基于硬预算上限留存 `43/100` 指标-用例（`Faithfulness=0.9917`、`Answer Relevancy=0.9273`），严格禁止将未执行指标报 `0`。 | `PASS_UNDER_AMENDED_ACCEPTANCE_SCOPE` |
| **Part IV 运行时、服务化与 Web 交付** | ADR-001/002 + Stage 10 – Stage 12 + ADR-003 | 通过 `ADR-001` 确立“**One RAG Engine, One Runtime Owner**”并规划后续 MCP；经 `ADR-002` 将 Web Demo 与 MCP 里程碑解耦；Stage 10 实现 `ApplicationComposition` / `ApplicationCoordinator` / `RuntimeGate` / `RuntimeOwnershipLock` / `CacheFreshnessBarrier`；Stage 11 交付 loopback FastAPI 纯 ASGI 安全服务与 `atlasrag` 运维 CLI；Stage 12 交付同源零 `innerHTML` Web UI、定位并修复 `TABLE` 语义失context问题（`representation-v2`: `0.218503 -> 0.959762`），经 Live Run 3 + `F12-FINAL-02` + `7/7` 零付费实卡补充验收通过 `local-first-7`；`ADR-003` 正式冻结实时外网检索延期（`S12-11` / `Sub-6`）与企业 MCP **严格仅本地知识库**交接边界。 | Stage 10–11 `COMPLETE / ACCEPTED / MERGED`；Stage 12 `COMPLETE / ACCEPTED / MERGED UNDER AMENDED LOCAL-FIRST SCOPE` |

---

## 2. 全量已合并 Pull Requests 账本（PR #1 – PR #14）

所有已合并至 `main` 的核心开发 PR 已通过远端核验，当前仓库无未关闭开发 PR：

| PR | 源分支 (`headRefName`) | 标题 / 交付摘要 | 合并时间 (UTC) |
|---:|---|---|---|
| [#1](https://github.com/Melon235/AtlasRAG/pull/1) | `stage/00-repository-foundation` | Stage 0: establish repository foundation | `2026-09-24T07:38:56Z` |
| [#2](https://github.com/Melon235/AtlasRAG/pull/2) | `stage/01-contracts-shared-kernel` | Stage 1: Contracts & Shared Kernel | `2026-09-28T09:05:31Z` |
| [#3](https://github.com/Melon235/AtlasRAG/pull/3) | `stage/02-infrastructure-persistence` | Stage 2: Infrastructure & Persistence | `2026-10-09T03:22:50Z` |
| [#4](https://github.com/Melon235/AtlasRAG/pull/4) | `stage/03-part-i-parse-canonical-build` | Stage 3: Parse & Canonical Build | `2026-10-15T08:15:00Z` |
| [#5](https://github.com/Melon235/AtlasRAG/pull/5) | `stage/04-part-i-index-publish` | Stage 4: Index & Publish | `2026-11-10T10:01:55Z` |
| [#6](https://github.com/Melon235/AtlasRAG/pull/6) | `stage/05-part-i-sync-recovery-maintenance` | Stage 5: Sync / Recovery / Maintenance | `2026-11-11T10:14:04Z` |
| [#7](https://github.com/Melon235/AtlasRAG/pull/7) | `stage/06-part-ii-local-evidence` | Stage 6: Local Evidence | `2026-11-12T10:57:50Z` |
| [#8](https://github.com/Melon235/AtlasRAG/pull/8) | `stage/07-part-ii-web-evidence-answer` | Stage 7: Web Evidence & Answer | `2026-11-13T11:58:51Z` |
| [#9](https://github.com/Melon235/AtlasRAG/pull/9) | `stage/08-part-ii-rag-core-cache` | Stage 8: RagCore / Cache | `2026-11-16T12:18:26Z` |
| [#10](https://github.com/Melon235/AtlasRAG/pull/10) | `stage/09-part-iii-benchmark` | Stage 9 — Part III: Benchmark Harness | `2026-11-25T03:29:28Z` |
| [#11](https://github.com/Melon235/AtlasRAG/pull/11) | `stage/10-part-iv-application-runtime` | Stage 10 — Part IV: Application Runtime Foundation | `2026-11-27T04:21:47Z` |
| [#12](https://github.com/Melon235/AtlasRAG/pull/12) | `docs/part-iv-web-mcp-architecture` | docs(architecture): amend Part IV for Web application and MCP server | `2026-11-27T08:39:48Z` |
| [#13](https://github.com/Melon235/AtlasRAG/pull/13) | `stage/11-local-application-server` | Stage 11: Local Application Server & Operational CLI | `2026-11-30T08:03:44Z` |
| [#14](https://github.com/Melon235/AtlasRAG/pull/14) | `stage/12-web-demo-rag-acceptance` | Stage 12: Local-First Web Demo, Experimental Evidence, and Closeout (`2ab850701856564bbf2a06d1e7cc9a18cdd03539`) | `2026-12-03T05:58:51Z` |

---

## 3. 历史分支盘点与归档保护策略 (`archive/*`)

### 3.1 审计基准状态（发布打包前核验）

- **默认分支：** `main`（远端 `origin/main` 验收基线 `2ab850701856564bbf2a06d1e7cc9a18cdd03539`）。
- **现有 Git 标签 / Release：** 均为空（尚未创建 `v1.0.0` 或历史标签）。
- **本地工作树隔离规则：** 本机仍挂载 13 个历史 Stage/Docs Git Worktree 及 5 个只读保留的 Stage 9 容器（`atlasrag-stage9-realpilot-*`）。根据发布治理约束，**严禁重置根工作目录，严禁未经 Owner 明确批准删除任何本地工作树绑定分支或远端分支**。

### 3.2 建议的 Annotated Archive Tags 与待审批远端清理清单

为在合并 `v1.0.0` 发布打包分支后保持主仓库整洁且 100% 可回溯每一阶段的最终提交，设计如下 `archive/*` 附注标签（Annotated Tags）映射表。**实际打标签、推送标签与远端分支删除均须在 Owner 批准本发布打包 PR 并合并后执行**：

| 原远端 / 本地分支 | 最终提交 SHA（7 位） | 已合并 PR | 拟定 Annotated Archive Tag | 远端分支处理建议 | 本地工作树状态 |
|---|---|---:|---|---|---|
| `stage/00-repository-foundation` | `f755193` | PR #1 | `archive/stage-00` | 待 Owner 批准后可删除远端 | 无关联 worktree（本地分支待确认后可删） |
| `stage/01-contracts-shared-kernel` | `14d6566` | PR #2 | `archive/stage-01` | 待 Owner 批准后可删除远端 | 无关联 worktree（本地分支待确认后可删） |
| `stage/02-infrastructure-persistence` | `e0ee8dc` | PR #3 | `archive/stage-02` | 待 Owner 批准后可删除远端 | `.worktrees/stage-02-infrastructure-persistence`（保留，不删本地分支） |
| `stage/03-part-i-parse-canonical-build` | `415cbbd` | PR #4 | `archive/stage-03` | 待 Owner 批准后可删除远端 | `.worktrees/stage-03-part-i-parse-canonical-build`（保留） |
| `stage/04-part-i-index-publish` | `ebf5739` | PR #5 | `archive/stage-04` | 待 Owner 批准后可删除远端 | `.worktrees/stage-04-part-i-index-publish`（保留） |
| `stage/05-part-i-sync-recovery-maintenance` | `7d64acc` | PR #6 | `archive/stage-05` | 待 Owner 批准后可删除远端 | `.worktrees/stage-05-part-i-sync-recovery-maintenance`（保留） |
| `stage/06-part-ii-local-evidence` | `12a8a0c` | PR #7 | `archive/stage-06` | 待 Owner 批准后可删除远端 | `.worktrees/stage-06-part-ii-local-evidence`（保留） |
| `stage/07-part-ii-web-evidence-answer` | `dfe45f8` | PR #8 | `archive/stage-07` | 待 Owner 批准后可删除远端 | `.worktrees/stage-07-part-ii-web-evidence-answer`（保留） |
| `stage/08-part-ii-rag-core-cache` | `2863269` | PR #9 | `archive/stage-08` | 待 Owner 批准后可删除远端 | `.worktrees/stage-08-part-ii-rag-core-cache`（保留） |
| `stage/09-part-iii-benchmark` | `49bd804` | PR #10 | `archive/stage-09` | 待 Owner 批准后可删除远端 | `.worktrees/stage-09-part-iii-benchmark`（保留；对应 `5` 个 Stage 9 实证容器） |
| `stage/10-part-iv-application-runtime` | `ad96d23` | PR #11 | `archive/stage-10` | 待 Owner 批准后可删除远端 | `.worktrees/stage-10-part-iv-application-runtime`（保留） |
| `docs/part-iv-web-mcp-architecture` | `d13776a` | PR #12 | `archive/docs-part-iv-web-mcp` | 待 Owner 批准后可删除远端 | `.worktrees/docs-part-iv-web-mcp-architecture`（保留） |
| `stage/11-local-application-server` | `1838bf5` | PR #13 | `archive/stage-11` | 待 Owner 批准后可删除远端 | `.worktrees/stage-11-local-application-server`（保留） |
| `stage/12-web-demo-rag-acceptance` | `f443a0e` | PR #14 | `archive/stage-12` | 待 Owner 批准后可删除远端 | `.worktrees/stage-12-web-demo-rag-acceptance`（保留；对应 Stage 12 历史工作树） |
| `release/1.0.0-packaging` | *(待 PR 合入)* | *(当前打包 PR)* | — *(随 `v1.0.0` 合入后由 Owner 决定清理)* | 本次打包 PR 合入前保持活跃 | `.worktrees/release-1.0.0-packaging` |

> **重要声明：** 根据“历史实证只读保护”原则，所有 `archive/*` 标签在打标前必须先经 Owner 审批本打包 PR；任何涉及 `git push origin --delete` 清理上述已归档远端分支的操作，必须在确认 `archive/*` 标签已成功推送至远端且取得 Owner 明确删枝授权后分步执行。
