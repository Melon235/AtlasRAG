# AtlasRAG 开发演进史与完整分支归档清单 (`DEVELOPMENT_HISTORY.md`)

> 本文档记录 AtlasRAG 从 Stage 0 仓库奠基到 Stage 12 本地优先 Web 应用交付及 `v1.0.0` 发布打包的完整阶段演进脉络、全量已合并 PR 账本及**含完整 40 位十六进制 SHA 的历史分支归档清单**。

---

## 1. 架构治理与阶段演进脉络

AtlasRAG 遵循《[完整最终架构设计手册](../architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md)》及三份经项目 Owner 批准的架构决策记录（ADR），采用“**先冻结契约与边界、再增量实现并独立核验**”的阶段式交付模式：

| 演进期 | 核心阶段 | 架构演进与工程里程碑 | 终态核验结论 |
|---|---|---|---|
| **奠基与契约冻结** | Stage 0 – Stage 2 | 建立 `src/atlasrag/` 分层目录与静态边界守卫；冻结 Domain 不可变 Pydantic v2 契约、`Application`/`Graph` 禁直连 SQL/Redis/HTTP 规范；搭建 PostgreSQL `17.8`（不含 `pgvector`）、Milvus `v2.6.20` (`etcd` + `MinIO`)、Redis `8.2.10`、SearXNG 基础设施及 Alembic 迁移。 | `COMPLETE / ACCEPTED / MERGED` |
| **Part I 文档摄取与索引平面** | Stage 3 – Stage 5 | 实现多格式解析（Markdown/TXT 原生、Docling DOCX/XLSX、MinerU PDF + Docling 回退）、`chunker-v7` 结构分块（`TEXT_PARENT` / `TEXT_CHILD` / `TABLE`）、`Qwen/Qwen3-Embedding-0.6B` CUDA 向量化、PostgreSQL + Milvus 双写原子发布、`KnowledgeDirectoryScanner`、`pipeline_fingerprint` 对账、安全恢复与 `SAFE_TO_SERVE` 核验。 | `COMPLETE / ACCEPTED / MERGED` |
| **Part II RAG 检索与回答编排** | Stage 6 – Stage 8 | 实现 Milvus Dense HNSW + BM25 双路混合检索与 RRF (`rrf_k=60`) 融合、`BAAI/bge-reranker-v2-m3` 交叉重排、`ParentContextService` 父上下文恢复、确定性规则路由阈值（`>=0.50` / `<=0.20` / RRF `>=0.03`）、`LangGraph` 至多 1 轮本地重试 (`prepare_retry`) 与保留的 `WEB` 回退分支、`DeepSeek` 生成与 `[L*]`/`[W*]` 引用核验、`SessionQueryCache` 写栅栏与本地可信门禁。 | `COMPLETE / ACCEPTED / MERGED` |
| **Part III 实验评测基线** | Stage 9 | 在 `vectara/open_ragbench` `50` 篇真实 PDF（`DIAGNOSTIC_SUBCORPUS_50_FINAL`）与 `20` 题 `DeepEval 4.2.4` 面板完成实证评测；明确暴露诊断子集 Hit@1 饱和度问题，并基于硬预算上限取得 **`43/100` 评测覆盖进度**（`Faithfulness=0.9917`、`Answer Relevancy=0.9273`），严格禁止将未执行指标报 `0`。 | `PASS_UNDER_AMENDED_ACCEPTANCE_SCOPE` |
| **Part IV 运行时、服务化与 Web 交付** | ADR-001/002 + Stage 10 – Stage 12 + ADR-003 | 通过 `ADR-001` 确立“**One RAG Engine, One Runtime Owner**”并规划后续 MCP；经 `ADR-002` 将 Web Demo 与 MCP 里程碑解耦；Stage 10 实现 `ApplicationComposition` / `ApplicationCoordinator` / `RuntimeGate` / `RuntimeOwnershipLock` / `CacheFreshnessBarrier`；Stage 11 交付 loopback FastAPI 纯 ASGI 安全服务与 `atlasrag` 运维 CLI；Stage 12 交付同源零 `innerHTML` Web UI、验证 `representation-v2` 解决受测 `TABLE` 上下文丢失（`0.218503 -> 0.959762`），经 Live Run 3 (`PARTIAL_FAILURE`) + `F12-FINAL-02` + `7/7` 零付费实卡补充验收通过 `local-first-7`；`ADR-003` 正式冻结实时外网检索验收延期（`S12-11` / `Sub-6`）与企业 MCP **严格仅本地知识库**交接边界。 | Stage 10–11 `COMPLETE / ACCEPTED / MERGED`；Stage 12 `COMPLETE / ACCEPTED / MERGED UNDER AMENDED LOCAL-FIRST SCOPE` |

---

## 2. 全量已合并 Pull Requests 账本（PR #1 – PR #14）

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

## 3. 完整 40 位十六进制 SHA 历史分支归档与远端清理许可表

### 3.1 核验状态说明
- **当前 `origin/main`：** `2ab850701856564bbf2a06d1e7cc9a18cdd03539`（打包 PR #15 合入前基线）。
- **现存 Git 标签与 GitHub Release：** 均为空（无任何既有 tag 冲突）。
- **本地工作树与本地分支保护：** 本机 `14` 个工作树（原根目录 + `12` 个历史工作树 + 当前 `release-1.0.0-packaging`）及其绑定的本地分支 **绝对禁止未经 Owner 明确指令删除**；`5` 个 Stage 9 实验容器（`atlasrag-stage9-realpilot-*`）只读保留。

### 3.2 全量历史分支到 `archive/*` 附注标签完整映射表

| 原远端分支名 | 完整 40 位 Commit SHA | 已合并 PR | 拟定 Annotated Archive Tag | `origin/main` 祖先核验 | 独有未合入提交 | 本地 Worktree 绑定状态 | 远端分支删除资格（**待 Owner 终批**） |
|---|---|---:|---|---|---:|---|---|
| `stage/00-repository-foundation` | `f75519366f7888cd854bf21aee2a57d58f927ab0` | PR #1 | `archive/stage-00` | `ANCESTOR_OF_MAIN` | `0` | 无 worktree | **ELIGIBLE**（打标后可删远端） |
| `stage/01-contracts-shared-kernel` | `14d65668672d62aed039f135c671171126fc8b3b` | PR #2 | `archive/stage-01` | `ANCESTOR_OF_MAIN` | `0` | 无 worktree | **ELIGIBLE**（打标后可删远端） |
| `stage/02-infrastructure-persistence` | `e0ee8dc2822f274e1b6e74c3e4dafa29131ff60a` | PR #3 | `archive/stage-02` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/stage-02-infrastructure-persistence`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `stage/03-part-i-parse-canonical-build` | `415cbbd200b6f00adbb9e24f38fcae9ed6ff61aa` | PR #4 | `archive/stage-03` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/stage-03-part-i-parse-canonical-build`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `stage/04-part-i-index-publish` | `ebf57398214833654c780013620d6875d7934b0d` | PR #5 | `archive/stage-04` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/stage-04-part-i-index-publish`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `stage/05-part-i-sync-recovery-maintenance` | `7d64acc3e60a3bfc3813bec29b2b68e8eacb1621` | PR #6 | `archive/stage-05` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/stage-05-part-i-sync-recovery-maintenance`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `stage/06-part-ii-local-evidence` | `12a8a0c4ae6755c26cd09d64d09e0a6d5dbdc00f` | PR #7 | `archive/stage-06` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/stage-06-part-ii-local-evidence`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `stage/07-part-ii-web-evidence-answer` | `dfe45f8c7e693299118d486fe1e3051fc5a2253a` | PR #8 | `archive/stage-07` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/stage-07-part-ii-web-evidence-answer`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `stage/08-part-ii-rag-core-cache` | `286326947bf346471a06d8fa8f0c4a0fc579d250` | PR #9 | `archive/stage-08` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/stage-08-part-ii-rag-core-cache`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `stage/09-part-iii-benchmark` | `49bd8045561170cc6a48e686c2cc568c656ee640` | PR #10 | `archive/stage-09` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/stage-09-part-iii-benchmark`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `stage/10-part-iv-application-runtime` | `ad96d23fbe8a4539352fd70a83aac713a89d63b8` | PR #11 | `archive/stage-10` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/stage-10-part-iv-application-runtime`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `docs/part-iv-web-mcp-architecture` | `d13776a12000f951da84f62bd31b9ffd4d6e18a3` | PR #12 | `archive/docs-part-iv-web-mcp` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/docs-part-iv-web-mcp-architecture`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `stage/11-local-application-server` | `1838bf5b05d31e5547ad3abe3e2265a85ca01ecc` | PR #13 | `archive/stage-11` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/stage-11-local-application-server`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `stage/12-web-demo-rag-acceptance` | `f443a0edff2fd56972a2a1b7000fc064b846fb07` | PR #14 | `archive/stage-12` | `ANCESTOR_OF_MAIN` | `0` | `.worktrees/stage-12-web-demo-rag-acceptance`（本地保留） | **ELIGIBLE**（打标后仅删远端） |
| `release/1.0.0-packaging` | `*(指向 PR #15 最终已合入 HEAD)*` | PR #15 | `archive/release-1.0.0-packaging` | *(PR #15 合入后即成 `main` 祖先)* | *(PR #15 合并后为 `0`)* | `.worktrees/release-1.0.0-packaging`（本地保留） | **DEFERRED UNTIL PR #15 MERGE**（合入并打 `archive/release-1.0.0-packaging` 后才可删远端） |
| `main` | `2ab850701856564bbf2a06d1e7cc9a18cdd03539`（合入 PR #15 后推进） | — | — | **DEFAULT BRANCH** | — | 主分支（`.worktrees` 外根工作区，不复位） | **PROTECTED / RETAINED**（永不删除） |

### 3.3 最终待批远端分支删除许可清单（Explicit Remote Branch Deletion Allowlist）

当且仅当 **PR #15 合入 `main`、上述 `15` 个 `archive/*` 附注标签已全部推送至 `origin`、且 Owner 明确下达删枝批准指令** 后，远端清理范围严格限于以下 `15` 条分支，远端最终仅保留 `main`：
1. `stage/00-repository-foundation`
2. `stage/01-contracts-shared-kernel`
3. `stage/02-infrastructure-persistence`
4. `stage/03-part-i-parse-canonical-build`
5. `stage/04-part-i-index-publish`
6. `stage/05-part-i-sync-recovery-maintenance`
7. `stage/06-part-ii-local-evidence`
8. `stage/07-part-ii-web-evidence-answer`
9. `stage/08-part-ii-rag-core-cache`
10. `stage/09-part-iii-benchmark`
11. `stage/10-part-iv-application-runtime`
12. `docs/part-iv-web-mcp-architecture`
13. `stage/11-local-application-server`
14. `stage/12-web-demo-rag-acceptance`
15. `release/1.0.0-packaging` *(仅在 PR #15 合入并创建 `archive/release-1.0.0-packaging` 后可删)*
