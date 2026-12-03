# AtlasRAG Stage 13 企业级本地知识库 MCP 开发技术交接文档

> **文档密级与分发说明：** 本文档主文为 **仓库安全可公开版（Sanitized Engineering Specification）**，不含真实环境密钥、内网 IP、域名或真实企业数据。私有环境参数与认证凭证对接请由项目 Owner 使用文末 **附录 B（私有部署对接模板）** 离线单独填报交付。
> **目标基准版本：** `AtlasRAG v1.0.0 — Local-First RAG`（当前处于 `v1.0.0` 预打标打包阶段，基于已通过验收的 `main` 基准提交 `2ab850701856564bbf2a06d1e7cc9a18cdd03539` / 候选 `7693b72d83bb66a971381d337ca7338fc75813f5`）
> **最高架构权威：** [`docs/architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md`](../architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md) · [`ADR-001`](../architecture/ADR-001-part-iv-web-mcp-architecture.md) · [`ADR-002`](../architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) · [`ADR-003`](../architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)

---

## 目录

1. [交接背景、已验收基准与总体架构视图](#1-交接背景已验收基准与总体架构视图)
2. [强制安全红线与严格仅本地知识库边界（ADR-003）](#2-强制安全红线与严格仅本地知识库边界adr-003)
3. [不可破坏的现有架构不变量与冻结契约](#3-不可破坏的现有架构不变量与冻结契约)
4. [源码级复用清单与边界地图（核验自 src/atlasrag）](#4-源码级复用清单与边界地图核验自-srcatlasrag)
5. [Stage 13 MCP 工具接口规格（search_domain_docs）](#5-stage-13-mcp-工具接口规格search_domain_docs)
6. [零信任 Domain ACL、硬前置过滤与数据模型迁移](#6-零信任-domain-acl硬前置过滤与数据模型迁移)
7. [权限感知 Evidence Cache 与 Domain Epoch 隔离机制](#7-权限感知-evidence-cache-与-domain-epoch-隔离机制)
8. [单运行时所有权集成与双接入面并发治理](#8-单运行时所有权集成与双接入面并发治理)
9. [Stage 13 开发里程碑与工程分解（M1 – M6）](#9-stage-13-开发里程碑与工程分解m1--m6)
10. [外部服务商强制验收矩阵与测试规范](#10-外部服务商强制验收矩阵与测试规范)
11. [交付分工矩阵（RACI 与职责边界）](#11-交付分工矩阵raci-与职责边界)
12. [附录 A & B：术语表与私有环境安全参数填报模板](#12-附录-a--b术语表与私有环境安全参数填报模板)

---

## 1. 交接背景、已验收基准与总体架构视图

### 1.1 项目现状与交接定位
截至 `main` 基线提交 `2ab850701856564bbf2a06d1e7cc9a18cdd03539`（PR `#14` 已合入），AtlasRAG 的 Stage 0 至 Stage 12 开发已正式收敛：
- **已完成并验收交付（`local-first-7`）：** 完整文档摄取与多格式解析、PostgreSQL `17.8` 规范存储、Milvus `v2.6.20` 混合索引与 `representation-v2` 表格增强、离线 CUDA `Qwen/Qwen3-Embedding-0.6B` + `BAAI/bge-reranker-v2-m3` 检索重排、`SessionQueryCache` 写栅栏加速、`One RAG Engine, One Runtime Owner` 单运行时底座、loopback FastAPI 纯 ASGI 安全服务、运维 CLI 与零 `innerHTML` 原生 Web Demo。
- **核心架构总图（复用底座概览）：**

![AtlasRAG Overall System Architecture](../assets/architecture/01_overall_system_architecture.png)

- **委托外部服务商交付范围：** 按照 `ADR-002` 与 `ADR-003` 的 Owner 最终决定，**Stage 13（企业数据平台 MCP 集成）全权委托外部服务商在当前冻结内核基础上实现**；而 **Stage 14**（跨组件备份恢复 `§90–91`、8GB OOM 极限压测、MinerU 取消结算、双端并发压力测试及 Stage 9 遗留性能指标 `S9-17/21`）明确延期，不要求包含在本次 MCP 首期交付除非另行签单补充。

---

## 2. 强制安全红线与严格仅本地知识库边界（ADR-003）

`ADR-003` 明确修正了早期 `ADR-001 (§76.3–76.4)` 与 `ADR-002` 对 MCP 联网能力的草案描述，针对企业数据平台场景确立了不可妥协的**纯本地知识库安全边界（Strictly Local-Knowledge-Only）**：

![Future MCP Integration Boundary](../assets/architecture/05_future_mcp_integration_boundary.png)

### 2.1 三条不可逾越的绝对红线
1. **红线 1 — 严禁暴露外网搜索工具：** 外部服务商构建的企业 MCP 服务端**不得**暴露 `search_external_evidence` 或任何等价的外部搜索引擎检索工具、通用 URL 抓取工具或互联网代理工具。唯一核心知识检索工具应收敛为受控本地工具 **`search_domain_docs`**。
2. **红线 2 — 严禁在本地证据不足时隐式联网回退：** 当 `DeterministicSufficiencyProfile` 判定本地证据为 `INSUFFICIENT`（`< 0.20`）或 `AMBIGUOUS`（`0.20–0.50`）时，MCP 调用链路**绝对禁止**转入 `CorrectiveAction` 的 Web 分支或调用 `WebEvidenceRunner` / `SearxngSearchProvider`。系统必须依据 **Evidence Publication Boundary** 直接返回诚实、有界的 `INSUFFICIENT_LOCAL_EVIDENCE` / `AMBIGUOUS_LOCAL_EVIDENCE` 响应。
3. **红线 3 — 严禁企业内部数据向未授权外网泄露：** 企业用户的提问文本、安全域标签（`domain`）、ACL 主体身份、PostgreSQL 规范分块与 Milvus 检索片段**绝不能**离开内部受控环境发送至公网 SearXNG 或未授权第三方接口。（*注：若项目未来在企业内网运行生成环节，LLM 推理端点亦应指向企业授权的内网合规模型端点，并在交接阶段由甲方安全评审确认。*）

### 2.2 仓库中既有 SearXNG / Web 代码的处理规定
- 当前仓库 `src/atlasrag/` 中保留了 `SearxngSearchProvider`、`SafeHttpFetcher`、`WebPreparationService` 与 `WebEvidenceRunner` 源码及其 Stage 7/8 离线单测（以满足已验收历史阶段契约一致性）。
- **外部服务商职责：** 不得删除破坏现有 Stage 7/8 单元测试，但**必须在 MCP 入口编排层使用严格纯本地管线**（例如仅挂载 `LocalEvidenceRunner` + 专属 MCP Evidence Builder，或为 MCP 构建不注入任何 Web Runner 的独立策略对象并设置硬件级外网拦截护栏测试），确保 **MCP 请求在物理网络与代码调用链上对 SearXNG/HTTP Fetch 保持 0 到达路径**。

---

## 3. 不可破坏的现有架构不变量与冻结契约

外部服务商的所有新增与扩展代码必须继续通过仓库既有门禁 `make verify` 与 `make architecture-check`，具体必须遵守：

| 架构不变量 | 源码实现与测试检查点 | 外部开发禁止事项 |
|---|---|---|
| **Graph 与 Node 零底层依赖** | `tests/test_import_boundaries.py`, `tests/contract/test_state_prohibitions.py` | 不得在 `src/atlasrag/graphs/` 编写 SQL、`psycopg`、`redis`、`httpx` 代码，亦不得在 LangGraph `State` 中传入数据库连接或模型实例。 |
| **Domain 模型严格不可变** | `src/atlasrag/domain/base.py` (`FrozenModel`) | 所有新增请求、证据、ACL 契约模型必须继承 `FrozenModel`，输入严格校验，禁止宽松 `dict[str, Any]` 裸传。 |
| **Repositories 禁止 Auto-Commit** | `src/atlasrag/repositories/postgres/uow.py` | 新增持久化方法不得在仓储内部提交事务，必须经由 UoW 提交或回滚。 |
| **异常处理不吞错（Rule 9）** | `AGENTS.md` Rule 9 | 严禁宽泛 `except Exception: return [] / None`，除非存在明确架构容错降级路径；权限校验失败必须 Fail-Closed 抛出显式领域错误。 |
| **单运行时与单 GPU 保护** | `ADR-001`, `RuntimeOwnershipLock`, `ResourceGuard` | 禁止绕过 `ApplicationCoordinator` 直接在 MCP 进程中再初始化第二套 `Qwen3` + `BGE` 模型或自建 Milvus 连接池。 |
| **`representation-v2` 与诚实锚点** | `RepresentationBuilder`, `ParentContextService` | 不得伪造 `TEXT_PARENT.source_anchor`（维持 `None`），不得改动已冻结的 `0.50 / 0.20` 充分性阈值与 `chunker-v7` 分块约定。 |
| **双指纹隔离语义** | `src/atlasrag/config/fingerprint.py` | 新增影响入库向量的 Schema/ACL 字段必须纳入 `pipeline_fingerprint`；新增影响在线检索/过滤/权限计算的参数必须纳入 `runtime_fingerprint` 或 Cache 键前缀。 |

---

## 4. 源码级复用清单与边界地图（核验自 src/atlasrag）

下表列出经过本仓库代码直接核验的可复用模块、职责与面向 Stage 13 MCP 的建议扩展方式：

| 层次 | 真实文件路径 | 核心类 / 符号 | Stage 13 MCP 复用 / 扩展策略 |
|---|---|---|---|
| **配置与指纹** | `src/atlasrag/config/models.py` | `RuntimeConfig`, `PartIConfig`, `RetrievalConfig`, `CacheConfig` | **扩展**：可增设安全只读的 `McpConfig` 子配置节（不干扰现有 `RuntimeConfig` 默认构造，需同步协调 `test_stage1_scope` 若触及冻结范围）。 |
| | `src/atlasrag/config/fingerprint.py` | `pipeline_fingerprint()`, `runtime_fingerprint()` | **扩展**：若 Milvus 新增域/ACL标量字段，`part_i.milvus_schema_version` 需升级版本触发安全重索引。 |
| **领域契约** | `src/atlasrag/domain/requests.py` | `QueryFilters`, `UserTurnRequest`, `LocalRetrievalRequest`, `ResolvedRetrievalScope` | **核心扩展点**：在内部/MCP 作用域 `ResolvedRetrievalScope` 增加不可伪造的服务端授权域集合 `authorized_domains` / `classification_ceiling`（**禁止复用无鉴权的客户端输入覆盖服务端 ACL**）。 |
| | `src/atlasrag/domain/evidence.py` | `SourceAnchor`, `LocalProvenance` | **直接复用**：保留规范本地出处结构，新增面向 MCP 返回 DTO 的域标签投影。 |
| | `src/atlasrag/domain/results.py` | `FinalLocalCitation`, `FinalResponse`, `RagCoreResult` | **复用与适配**：参考 `FinalLocalCitation` 构建 MCP 工具结构化证据列表（禁止包含 Web 引用类 `FinalWebCitation`）。 |
| **存储与索引** | `src/atlasrag/repositories/postgres/records.py` | `StoredDocument`, `StoredElement`, `StoredChunk`, `RuntimeMetadata` | **迁移扩展**：为 `StoredDocument`（及可选同步投影至 `StoredChunk`）扩展文档域归属与密级/ACL元数据列，并增加 Alembic 迁移文件。 |
| | `src/atlasrag/providers/index/schema.py` | `COLLECTION_NAME ("atlas_chunks")`, `build_collection_schema()` | **迁移扩展（重点）**：当前 `enable_dynamic_field=False`！必须显式增设标量/JSON ACL 字段并升级 `milvus_schema_version` 后重建索引。 |
| | `src/atlasrag/providers/index/milvus.py` | `MilvusIndexProvider` | **直接复用**：复用 Dense + BM25 底层检索及全量投影校验接口 `iter_all_projection()`。 |
| | `src/atlasrag/providers/cache/keys.py` | `QUERY_WRITE_FENCE_KEY`, `parent_cache_key()`, `query_cache_key()` | **扩展**：在 `providers/cache/keys.py` 新增独立的 MCP 权限感知证据缓存键与域纪元（Domain Epoch）键命名空间（如 `atlasrag:mcp:*`）。 |
| **本地检索服务** | `src/atlasrag/services/local_evidence/scope.py` | `PublishedRevisionSnapshotService`, `RetrievalScopeBuilder`, `RetrievalFilterCompiler` | **核心复用与加固**：由 `RetrievalFilterCompiler` 在编译 Milvus 表达式时注入**硬前置 ACL 过滤子句**。 |
| | `src/atlasrag/services/local_evidence/profile.py` | `LocalEvidenceProfile` (`top_k=20`, `rrf_k=60`, `max_evidence=5`), `DeterministicSufficiencyProfile` (`0.5 / 0.2 / 0.03`) | **直接复用**：保持原汁原味的检索配比与确定性充分性门控参数不变。 |
| | `src/atlasrag/services/local_evidence/parent_context.py` | `ParentContextService` | **直接复用**：安全展开 `TEXT_CHILD -> TEXT_PARENT` 并严格维持 `source_anchor=None`。 |
| | `src/atlasrag/application/local_evidence.py` | `LocalEvidenceRunner` | **直接复用**：Stage 13 MCP 执行检索的唯一直接引擎边界（无需经由带 Web 路由的图）。 |
| **表示与缓存** | `src/atlasrag/services/indexing/representation.py` | `RepresentationBuilder`, `contextualize_table_text()` | **直接复用**：保留 `representation-v2` 对 `TABLE` 的面包屑增强逻辑。 |
| | `src/atlasrag/services/cache/session.py` | `SessionQueryCache`, `QueryCacheStatus` | **参考扩展**：参照其写栅栏机制与字节安全组件验证，实现新的 `PermissionAwareEvidenceCache`。 |
| **运行时底座** | `src/atlasrag/runtime/ownership.py` | `RuntimeOwnershipLock` | **严格复用**：维持单机单所有权，禁止另起旁路常驻模型进程。 |
| | `src/atlasrag/runtime/composition.py` | `ApplicationComposition`, `SharedResources` | **复用与挂载**：在同一 `ApplicationComposition` 生命周期内共享 PG/Milvus/Redis/CUDA 模型。 |
| | `src/atlasrag/runtime/coordinator.py` & `gate.py` | `ApplicationCoordinator`, `RuntimeGate` | **严格复用**：MCP 检索请求亦须获取 `QueryLease` 并受维护排空 (`MAINTENANCE`/`BLOCKED`) 约束。 |
| | `src/atlasrag/runtime/cache_freshness.py` | `CacheFreshnessBarrier` | **复用扩展**：确保库级重建或域权限纪元切换都能统一联动刷新。 |
| **HTTP 与运维** | `src/atlasrag/server/app.py` | `create_app()`, `_LocalSecurityMiddleware` | **参考 / 可选挂载**：在单运行时进程内挂载兼容 MCP Streamable HTTP / SSE 路由或复用纯 ASGI 中间件安全标准。 |
| **禁止 MCP 调用** | `src/atlasrag/providers/web/`, `services/web_evidence/`, `graphs/web_evidence/` | `SearxngSearchProvider`, `SafeHttpFetcher`, `WebEvidenceRunner` | **物理冻结屏蔽**：仅留给既有历史阶段单测通过，Stage 13 MCP 代码路径禁止 `import` 或运行时实例化。 |

---

## 5. Stage 13 MCP 工具接口规格（`search_domain_docs`）

### 5.1 唯一暴露工具清单与协议原则
- **协议形态：** 兼容标准 Model Context Protocol（JSON-RPC 2.0 over stdio / Streamable HTTP），仅面向经过企业平台鉴权的调用方开放。
- **工具集收敛：** 首期仅暴露唯一核心检索发布工具 **`search_domain_docs`**（与只读元信息查询如已授权域列表（如业务需要），严禁提供外网工具）。
- **定位区分：** `search_domain_docs` 面向下游 AI Agent / 数据平台提供**经过 ACL 硬过滤、高置信度重排、带严格出处锚点的本地结构化证据包**（不同于面向人类用户的长篇 `FinalResponse`，Agent 消费证据后由 MCP Host 自主或按策略安全合成回答，极大降低中间环节幻觉风险并保留完整证据审计）。

### 5.2 `search_domain_docs` 输入 Schema 规范

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": ["query"],
  "properties": {
    "query": {
      "type": "string",
      "minLength": 1,
      "maxLength": 4096,
      "description": "待检索的企业本地知识查询问题（禁止包含跨会话伪造注入指令）"
    },
    "requested_domains": {
      "type": "array",
      "items": {"type": "string", "pattern": "^[a-z0-9][a-z0-9._-]{0,63}$"},
      "maxItems": 16,
      "description": "可选：调用方期望进一步收窄的业务域白名单。服务端仅可在此与 Principal 实际授权域取交集，严禁越权扩大！"
    },
    "filters": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "file_name": {"type": "string", "minLength": 1, "maxLength": 255},
        "source_type": {"type": "string", "enum": ["PDF", "DOCX", "XLSX", "MD", "TXT"]},
        "sheet_name": {"type": "string", "minLength": 1, "maxLength": 128}
      }
    },
    "max_evidence": {
      "type": "integer",
      "minimum": 1,
      "maximum": 5,
      "default": 5,
      "description": "上限不得超过内核约束 LocalEvidenceProfile.max_evidence (5)"
    },
    "session_id": {
      "type": "string",
      "pattern": "^mcp_[A-Za-z0-9_-]{8,96}$",
      "description": "可选：独立于 Web Demo (web_*) 的 MCP 追踪会话 ID，用于关联单次链路可观测性与权限隔离缓存"
    }
  }
}
```

### 5.3 `search_domain_docs` 输出结构与边界状态契约

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "trace_id",
    "evidence_status",
    "sufficiency",
    "cache_status",
    "web_invoked",
    "evidence_items"
  ],
  "properties": {
    "trace_id": {"type": "string"},
    "evidence_status": {
      "type": "string",
      "enum": [
        "PUBLISHED_LOCAL_ONLY",
        "INSUFFICIENT_LOCAL_EVIDENCE",
        "AMBIGUOUS_LOCAL_EVIDENCE",
        "ACL_DENIED_OR_EMPTY_SCOPE"
      ]
    },
    "sufficiency": {
      "type": "string",
      "enum": ["SUFFICIENT", "AMBIGUOUS", "INSUFFICIENT"]
    },
    "cache_status": {"type": "string", "enum": ["HIT", "MISS", "BYPASSED"]},
    "web_invoked": {"type": "boolean", "const": false},
    "boundary_notice": {
      "type": ["string", "null"],
      "description": "当不足、歧义或无权限时返回的显式诚实拒绝/提示，明确声明未发生外网搜索或回退"
    },
    "evidence_items": {
      "type": "array",
      "maxItems": 5,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["citation_id", "domain_id", "file_name", "relative_source_path", "evidence_type", "revision_id", "content"],
        "properties": {
          "citation_id": {"type": "string", "pattern": "^L[1-9][0-9]*$"},
          "domain_id": {"type": "string"},
          "file_name": {"type": "string"},
          "relative_source_path": {"type": "string"},
          "evidence_type": {"type": "string", "enum": ["TEXT_PARENT", "TABLE"]},
          "revision_id": {"type": "string"},
          "rerank_score": {"type": "number"},
          "section_path": {"type": "array", "items": {"type": "string"}},
          "source_anchor": {
            "type": ["object", "null"],
            "description": "遵循 AtlasRAG 契约：TEXT_PARENT 恒为 null，TABLE 保留精确页面/标题/Sheet/单元格锚点"
          },
          "content": {"type": "string"}
        }
      }
    }
  }
}
```

### 5.4 确定性错误分类（Fail-Closed）
- `MCP_UNAUTHENTICATED` / `MCP_ACL_CONTEXT_INVALID`：缺省或畸形身份上下文，拒绝接入（不回退公开/默认匿名域）。
- `MCP_DOMAIN_FORBIDDEN`：`requested_domains` 全集与主体授权域交集为空时显式拒答（不可漏出某私有域文档存在与否）。
- `RUNTIME_NOT_READY` / `RUNTIME_BLOCKED`：当系统处于同步维护排空或 `pipeline_fingerprint` 失配锁定时立刻快速失败拒绝服务。
- `EXTERNAL_WEB_FORBIDDEN_INVARIANT`：内部自检防御若检测到任何非预期 Web 调起尝试立即熔断报错（`web_invoked` 恒定 `false`）。

---

## 6. 零信任 Domain ACL、硬前置过滤与数据模型迁移

### 6.1 现状缺口说明
当前已验收代码 (`v1.0.0`) 为单机个人/演示知识库设计：
1. `QueryFilters` 仅包含 `file_name`、`source_type`、`sheet_name`。
2. Milvus 集合 `atlas_chunks` 设置了 `enable_dynamic_field=False`，不存在动态扩展字段。
3. PostgreSQL `StoredDocument` 与 `StoredChunk` 无多租户与安全密级/业务域字段。

因此，**外部服务商不可依赖 Prompt 提示词约束或“检索后再内存过滤”**（检索后过滤不仅泄露候选计数，还会在 Top-20 被高分越权文档挤占后导致有权文档全部漏召回！），**必须落实数据库 + 向量库硬前置过滤（Hard Pre-Filter）**。

### 6.2 PostgreSQL Schema 扩充与 Alembic 迁移方案
建议在 `migrations/versions/` 新增独立 Alembic 迁移，为文档与块表补充规范授权元数据：
- 在 `documents` 表新增非空（带安全默认受限迁移值）字段：
  - `domain_id` (`VARCHAR(64)`，如 `hr_policy`、`eng_platform`)
  - `classification_level` (`SMALLINT` / `VARCHAR(32)`，有序密级，如 `PUBLIC_INTERNAL < CONFIDENTIAL < RESTRICTED`)
  - `acl_principals` (`JSONB` 或关联规范权限表，存储授权用户组/角色 ID 列表)
- 新增 `domain_security_state` 表（或类似轻量表），记录每个 `domain_id` 的 **`domain_epoch BIGINT NOT NULL DEFAULT 1`** 与更新时间，支持秒级权限撤销与缓存同步失能。
- 安全迁移要求：存量已入库无标签文档迁移时，**严禁默认设为全员可见（public）**，必须显式迁移至受限隔离域（如 `default_restricted`）并等待管理员绑定权限后激活。

### 6.3 Milvus `atlas_chunks` Schema 演进与硬前置过滤表达式
- 更新 [`src/atlasrag/providers/index/schema.py`](../../src/atlasrag/providers/index/schema.py)：
  - 将 `domain_id` (`VARCHAR(64)`) 与 `classification_rank` (`INT16`) 及可选的 `acl_groups`（数组字段 `ARRAY<VARCHAR>`，`max_capacity` 按企业规模定，或规范化角色交集标签）加入 `atlas_chunks` Schema。
  - 将配置中 `PartIConfig.milvus_schema_version` 从 `schema-v1` 升级（如 `schema-v2-acl`），促使 `ApplicationComposition` 自动进入 `BLOCKED` 并通过现有 `atlasrag recover` 安全机制重建全量 Milvus 集合，确保 `0` 条遗留无 ACL 向量留存。
- 更新 `RetrievalScopeBuilder` 与 `RetrievalFilterCompiler`：
  - 从经服务端验签的 `PrincipalContext` 推导 `effective_domains = authorized_domains ∩ requested_domains`（交集为空直接 Fail-Closed 短路）。
  - 在 Milvus Dense HNSW 与 Sparse BM25 查询执行**之前**强制下推标量过滤表达式：
    ```text
    domain_id in ["domain_a", "domain_b"]
    and classification_rank <= <principal_clearance>
    and (document_id == ... and revision_id == ...)
    and chunk_type in ["TEXT_CHILD", "TABLE"]
    ```
  - 严禁允许任何字符串未经 JSON `_literal()` 转义直接拼入表达式。

---

## 7. 权限感知 Evidence Cache 与 Domain Epoch 隔离机制

### 7.1 为什么原有 Query Cache 不可直接复用于 MCP？
现行 `query_cache_key` 为 `atlasrag:query:{session_id}:{runtime_fingerprint}:{request_hash}`：
- 它假设同一服务的所有本地文档权限全局一致；
- 如果两个权限不同的主体共用相同的 `session_id`、或文档权属调整/某员工离职回收域权限时 `pipeline_fingerprint` 没变，直接复用会引发**越权缓存信息泄露**！

### 7.2 权限感知缓存键设计与 Epoch 原子失效
外部服务商须在 Redis `8.2.10` 中构建完全独立的前缀空间 `atlasrag:mcp:evidence:*`：

```text
atlasrag:mcp:evidence:{acl_scope_hash}:{domain_epochs_digest}:{pipeline_fp}:{runtime_fp}:{request_hash}
```

其中关键安全要素如下：
1. **`acl_scope_hash`（256 位规范摘要）：** 基于服务端最终裁定的排好序的 `effective_domains` + `classification_ceiling` + `acl_groups` 摘要，而非信任客户端透传参数。不同权限集合命中率各自隔离，**绝不跨权限串读**。
2. **`domain_epochs_digest`（域纪元版本号摘要）：** 针对本次检索涵盖的授权域，读取对应的 `domain_epoch` 列表生成摘要。一旦某域执行了权限回收、文档下架或文档重索引，`PostgreSQL` 事务递增该域的 `domain_epoch`（并保持现有 `CacheFreshnessBarrier` 写栅栏机制），此前的所有该域缓存键立即在逻辑上天然失效（O(1) 瞬时生效，无需昂贵的 `SCAN/KEYS` 全库扫描删除），等待 TTL 自动回收即可。
3. **写栅栏保护（复用防竞态模式）：** 在写入 Redis 前同样核对 `QUERY_WRITE_FENCE_KEY` 及请求期内 `domain_epoch` 未发生向前跳变，避免授权回收瞬间在飞请求把旧证据回填写入新缓存。
4. **日志脱敏规范：** 禁止将明文 `query`、用户个人标识或 `acl_principals` 列表明文打印进日志，仅记录不可逆摘要（`trace_id`、`acl_scope_hash` 前 12 位及 `cache_status`）。

---

## 8. 单运行时所有权集成与双接入面并发治理

### 8.1 共用单个 `ApplicationCoordinator` 的两种部署选型
由于一台搭载 `RTX 3070 8GB` 的主机无法承受两份并行的 `Qwen3-Embedding-0.6B` + `BAAI/bge-reranker-v2-m3` 实例，外部服务商必须维持 [`ADR-001`](../architecture/ADR-001-part-iv-web-mcp-architecture.md) 确立的单运行时架构：

- **选型 A（推荐 · 同进程多传输端点模式）：**
  - 在现有的 `atlasrag serve` 单进程事件循环内（通过配置显式开关控制）同步启动 MCP HTTP/Streamable 端点或桥接路由，直接共享同一套 `ApplicationComposition` -> `SharedResources` -> `ApplicationCoordinator` / `RuntimeGate` / `ResourceGuard`。
  - **优点：** 无额外进程间序列化开销，原生态共享 `MaintenanceLease`（`atlasrag sync` / `recover` 时自动阻塞并排空 Web 与 MCP 两种在飞查询）、`ResourceGuard` GPU 信号量与 `atlasrag stop` 停机校验。
- **选型 B（若必须通过 stdio 协议被本地客户端拉起 · 薄代理客户端模式）：**
  - Stdio MCP 启动脚本**绝对不允许**加载模型或抢占 `RuntimeOwnershipLock`；它仅作为一个无状态的本地轻量桥接客户端，通过受本地安全令牌鉴权的 Loopback/UDS 通道把调用请求转发至唯一运行的 `atlasrag serve` 核心守护进程内部端口。
  - **严格禁令：** 无论选型 A 或 B，Web 前端均绝对不可访问管理/控制端口，MCP 仅走企业鉴权网关。

### 8.2 会话命名空间物理隔离
- **Web Demo：** 维持无认证页面内存会话，Session ID 强制以 `web_` 开头（如 `web_7053...`）。
- **Operational CLI：** 维持 `~/.local/state/atlasrag/cli_session.json`，使用 `cli_` 前缀。
- **Enterprise MCP：** 必须强制使用 `mcp_` 命名空间并绑定已验证调用主体；任何使用 `web_*` 标识试图调用 MCP 接口或反之的行为均须在校验层 400/403 拒收。

---

## 9. Stage 13 开发里程碑与工程分解（`M1` – `M6`）

| 里程碑 | 工程目标 | 核心改造文件 / 范畴 | 完成与验收标志 |
|---|---|---|---|
| **M1 · 安全契约与鉴权抽象** | 定义 `PrincipalContext`、`McpSearchRequest/Response`（`FrozenModel`）及 Zero-Trust 认证解码接口 | `src/atlasrag/domain/`、新增 `src/atlasrag/mcp/auth.py` | 100% Pydantic v2 不可变模型覆盖；伪造/缺省认证 100% Fail-Closed 单测通过 |
| **M2 · 数据库 ACL 迁移与前置过滤** | 扩充 PG `documents`/`domain_security_state` 表 + Alembic；升级 Milvus `atlas_chunks` Schema 并改造 `RetrievalFilterCompiler` | `migrations/`、`records.py`、`schema.py`、`scope.py` | `milvus_schema_version` 升级触发自动安全重建；硬前置过滤无逃逸且越权测试 0 漏出 |
| **M3 · 纯本地 MCP 服务端与 `search_domain_docs`** | 实现 MCP 工具注册、纯本地 `LocalEvidenceRunner` 直连编排、切断所有外网链路 | 新增 `src/atlasrag/mcp/` | `search_domain_docs` 可独立运转；代码扫描与运行时阻断确认 Web 搜索/回退可达路径数为 `0` |
| **M4 · Domain Epoch 缓存与单运行时对接** | 实现 `PermissionAwareEvidenceCache` 写栅栏与 epoch 失效；接入 `ApplicationCoordinator` & `RuntimeGate` | `providers/cache/keys.py`、新增缓存服务、`server/app.py` | 与现有 `sync`/`recover`/`stop` 全周期无锁冲突；切换 epoch 缓存瞬间失效 |
| **M5 · 渗透与隔离对抗测试套件** | 覆盖跨租户缓存投毒测试、ACL 降级逃逸测试、表达式注入测试、并发取消释放与无外泄测试 | `tests/stage13/`（含网络拦截模拟与真库集成） | 所有对抗和安全红线用例 100% 通过 |
| **M6 · 联调演练、文档更新与门禁验收** | 联合企业 MCP Host 端到端联调、更新操作文档并跑全量仓库门禁 | `make verify` + `make architecture-check` + Stage 12–13 联调报告 | 原 Stage 1–12 离线 + 集成门禁 0 回归，双方签字结项 |

---

## 10. 外部服务商强制验收矩阵与测试规范

外部服务商交付验收时，下列强制检查项必须全部 **PASS**（任何一项不通过均视为验收阻塞）：

| 编号 | 强制验收项 | 客观验证方法 | 通过标准 |
|---|---|---|---|
| **S13-AC-01** | **零外网工具暴露** | 枚举 MCP `tools/list` 返回列表及源码扫描 | 不存在 `search_external_evidence` 或任何通用 URL fetch / Web search 工具，仅暴露受控本地工具。 |
| **S13-AC-02** | **本地不足零隐式回退** | 输入仅公网存在的查询（如 `RFC 6585`），在打开 DNS/HTTP Socket Spy 下调用 `search_domain_docs` | 必须返回 `INSUFFICIENT_LOCAL_EVIDENCE`，且出向到 SearXNG/外部网页接口请求数严格为 `0`。 |
| **S13-AC-03** | **Zero-Trust 硬前置过滤（非后过滤）** | 在 `domain_b` 放置极高分测试文档、在 `domain_a` 放置中分文档，以仅授权 `domain_a` 身份检索 | 不仅不得返回 `domain_b` 内容，且 `domain_a` 文档不得因 `Top-20` 被 `domain_b` 挤占而漏召回（证明过滤下推至 Milvus 搜索前）。 |
| **S13-AC-04** | **权限感知缓存防串读 & Epoch 即时失效** | Principal A 先查询触发 `MISS` 写缓存 -> 主体 B（无域 A 权限）发起完全同字面查询；再撤销主体 A 域权限递增 `domain_epoch` 后重查 | 主体 B 绝不能命中 `HIT` 拿到 A 的缓存；A 在被撤权并递增 `domain_epoch` 后，同秒重查立刻拒答或 `MISS` 失效。 |
| **S13-AC-05** | **真实锚点与无伪造引用** | 检索同时命中 `TEXT_PARENT` 与 `TABLE` | `TABLE` 携带有效 `SourceAnchor`；`TEXT_PARENT` 保持 `source_anchor=null`，严禁伪造页码。 |
| **S13-AC-06** | **单运行时并发与维护排空** | 在单机 `8GB VRAM` 环境下同时运行 Web Demo 查询、`search_domain_docs` 及 `atlasrag sync` / `stop` | 全程单一 `RuntimeOwnershipLock`；`sync` 前等待两类请求全部排空；`stop` 正常释放锁与 `CLEAN_SHUTDOWN`，无 CUDA OOM。 |
| **S13-AC-07** | **冻结核心兼容性与门禁全绿** | 运行现有全套验证指令 `make verify` + `make architecture-check` + Stage 12 回归 | `0` 新增架构越界告警、`0` 禁用跟踪文件、原有测试零破坏。 |

---

## 11. 交付分工矩阵（RACI 与职责边界）

| 工程与运维事务 | 原项目团队 / Owner | 外部 MCP 开发服务商 |
|---|---|---|
| AtlasRAG `v1.0.0` 内核冻结基线与历史文档/架构权威维护 | **R / A**（提供交接基线） | **C**（只读遵循，遇架构冲突须停工上报） |
| Stage 13 MCP 认证鉴权中间件、MCP 协议服务与 `search_domain_docs` 实现 | **A**（安全合规验收） | **R**（全权研发交付） |
| PostgreSQL ACL 元数据表 + Alembic 迁移 + Milvus Schema 升级方案执行 | **C**（审核字段与指纹影响） | **R**（编码、迁移脚本与重建测试） |
| Permission-Aware Cache & `domain_epoch` 逻辑实现 | **C**（核对写栅栏一致性） | **R**（实现与对抗测试） |
| 企业内网私有部署配置、实际 IAM/OIDC 密钥与内部域清单注入 | **R / A**（Owner 私有保管与下发） | **I**（仅按抽象接口对接，代码中禁止硬编码） |
| Stage 14（备份恢复 `§90–91`、8GB OOM 极限压测、MinerU 取消） | **延期保留（不在本期 MCP 合同内）** | **不在交付范围**（除非另有合同增补） |

*(注：`R = Responsible 负责执行`, `A = Accountable 最终拍板验收`, `C = Consulted 咨询审核`, `I = Informed 知会`)*

---

## 12. 附录 A & B：术语表与私有环境安全参数填报模板

### 附录 A：关键术语对照
- **Canonical Store（规范事实源）：** PostgreSQL `17.8` 数据库（无 `pgvector`），保存文档真实版本与全部分块文本。
- **Derived Index（派生索引）：** Milvus `v2.6.20` `atlas_chunks` 集合，可随时依据 PostgreSQL 与配置指纹通过 `atlasrag recover` 完全重建。
- **Hard Pre-Filter（硬前置过滤）：** 在向量 ANN 与 BM25 评分计算前即生效的标量过滤条件，区别于不安全的内存后过滤。
- **Domain Epoch（域纪元）：** 与业务域绑定的单调递增整数版本号，用于在 ACL 权限变动时使 Redis 中关联权限缓存 O(1) 逻辑作废。

---

### 附录 B：私有交付环境安全参数填报模板（离线单独交付 · 严禁提交至 Git）

> **安全提示：** 下方全部为 **占位符示例**。双方实际对接生产/预发环境时，请由 Owner 复制本附录至加密离线文档填报真实值，**绝对禁止将真实密码、Token、内网地址或证书写入代码仓库**。

| 参数类别 | 配置项名称 | 示例占位符（交接时替换） | 保管与注入方式建议 |
|---|---|---|---|
| **企业身份认证** | `MCP_OIDC_ISSUER_URL` / `JWKS_URI` | `https://<INTERNAL_IDP_HOST>/oauth2/v1/certs` | 环境变量或独立 `chmod 600` Secret 文件注入 |
| **身份权限声明映射** | `ACL_CLAIM_DOMAINS_KEY` / `CLEARANCE_KEY` | `atlasrag_domains` / `security_clearance` | 由服务商按企业 IdP Token 结构映射配置 |
| **内部数据库连接** | `ATLASRAG_POSTGRES_DSN` | `postgresql://atlasrag:<SECRET_PG_PASS>@<PG_HOST>:5432/atlasrag` | 通过现有 `ATLASRAG_CONFIG_JSON` / `.env`（gitignored）注入 |
| **内部 Milvus / Redis** | `MILVUS_HOST:PORT` · `REDIS_HOST:PORT` | `<INTERNAL_MILVUS_HOST>:19530` · `<INTERNAL_REDIS_HOST>:6379` | 同上（生产环境建议开启 TLS 与认证） |
| **离线 HuggingFace 权重路径** | `HF_HUB_CACHE` | `/opt/atlasrag/models_cache`（预留 pinned Qwen3 & BGE） | 只读挂载至内网无网服务主机，保持 `HF_HUB_OFFLINE=1` |
| **授权 LLM 推理端点** | `INTERNAL_LLM_BASE_URL` & Key Ref | `https://<INTERNAL_COMPLIANT_LLM_GATEWAY>/v1` | 须为企业内部合规模型或甲方批准通道；严禁直连未批准外网 |
| **审计与日志存储路径** | `observability.log_directory` | `/var/log/atlasrag`（`log_queries=false` 默认脱敏） | 挂载宿主机持久化盘，确保零敏感 PII 与 CoT 明文落盘 |
