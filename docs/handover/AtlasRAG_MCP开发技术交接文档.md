# AtlasRAG Stage 13 企业级本地知识库 MCP 开发技术交接文档

> **文档密级与分发说明：** 本文档主文为 **仓库安全可公开版（Sanitized Engineering Specification）**，不含真实企业环境密钥、内网 IP、私有域名或生产业务数据。私有环境接入参数与认证凭证请由项目 Owner 在签发阶段使用 **附录 B（私有环境对接填报模板）** 离线单独交付。
> **目标发布基线：** `AtlasRAG v1.0.0 — Local-First RAG`（目标不可变发布标签 `v1.0.0`；生产代码与依赖冻结于 Stage 12 验收基线 `2ab850701856564bbf2a06d1e7cc9a18cdd03539` / 候选 `7693b72d83bb66a971381d337ca7338fc75813f5`；**发布完成后将另行提供附带最终验证 Commit 与 Release Tag 的定稿交接件/Release 附件**）
> **最高架构权威：** [`AtlasRAG_Complete_Final_Architecture_Design_Manual.md`](../architecture/AtlasRAG_Complete_Final_Architecture_Design_Manual.md) · [`ADR-001`](../architecture/ADR-001-part-iv-web-mcp-architecture.md) · [`ADR-002`](../architecture/ADR-002-part-iv-web-demo-and-mcp-milestone-refinement.md) · [`ADR-003`](../architecture/ADR-003-stage-12-local-first-delivery-and-mcp-boundary.md)

---

## 目录

1. [交接背景、已验收基线与总体架构视图](#1-交接背景已验收基线与总体架构视图)
2. [强制安全红线与严格仅本地知识库边界（ADR-003）](#2-强制安全红线与严格仅本地知识库边界adr-003)
3. [不可破坏的现有架构不变量与冻结契约](#3-不可破坏的现有架构不变量与冻结契约)
4. [源码级复用清单与边界地图（核验自 src/atlasrag）](#4-源码级复用清单与边界地图核验自-srcatlasrag)
5. [拟定 MCP 工具接口契约草案（search_domain_docs · 待双方确认）](#5-拟定-mcp-工具接口契约草案search_domain_docs--待双方确认)
6. [零信任 Domain ACL、双路硬前置过滤与规范二次核验](#6-零信任-domain-acl双路硬前置过滤与规范二次核验)
7. [权限感知 Evidence Cache、Domain Epoch 权威源与并发吊销一致性](#7-权限感知-evidence-cache-domain-epoch-权威源与并发吊销一致性)
8. [ACL Schema 迁移与派生索引重建（不可假设现行 recover 自动支持）](#8-acl-schema-迁移与派生索引重建不可假设现行-recover-自动支持)
9. [单运行时所有权集成与双接入面并发治理](#9-单运行时所有权集成与双接入面并发治理)
10. [Stage 13 开发里程碑与工程分解（M1 – M6）](#10-stage-13-开发里程碑与工程分解m1--m6)
11. [外部服务商强制安全与集成验收矩阵（32 项独立可测用例）](#11-外部服务商强制安全与集成验收矩阵32-项独立可测用例)
12. [交付分工矩阵（RACI）与附录 A / B](#12-交付分工矩阵raci与附录-a--b)

---

## 1. 交接背景、已验收基准与总体架构视图

### 1.1 项目现状与清晰定位边界
截至 Stage 12 合入基线 `2ab850701856564bbf2a06d1e7cc9a18cdd03539`（PR `#14`），AtlasRAG Stage 0–12 开发已正式收敛：
- **现行 v1.0.0 基线事实状态：** 交付经过验收的本地优先 RAG Web 应用与 CLI（`local-first-7` `ACCEPTED`；`S12-11` / `Sub-6` 实时外网 SearXNG 验收批准延期；当前版本中 `SearxngSearchProvider` 等生产 Web 回退代码**仍保留在代码库与 Web Demo 链路内但实时外网验收已延期**；**当前发布版本尚未内置企业级多租户 Domain ACL**，现有 `QueryFilters.file_name` 仅是用户过滤条件而非安全访问控制边界）。
- **总体复用全景：**

![AtlasRAG Overall System Architecture](../assets/architecture/01_overall_system_architecture.png)

- **委托外部服务商交付范围：** 按照 `ADR-002` 与 `ADR-003` 的 Owner 裁决，**Stage 13 企业数据平台 MCP 服务端由外部服务商负责研发交付**；**Stage 14**（协调式备份恢复 `§90–91`、8GB OOM 极限压测、MinerU 取消结算、双端并发压力测试及 Stage 9 遗留性能指标 `S9-17/21`）明确延期。

---

## 2. 强制安全红线与严格仅本地知识库边界（ADR-003）

`ADR-003` 针对企业数据平台接入确立了**强制安全边界（Mandatory Security Rules）**——外部服务商**无权放宽或绕过**：

![Future MCP Integration Boundary](../assets/architecture/05_future_mcp_integration_boundary.png)

### 2.1 四条不可逾越的绝对禁止边界（MCP Retrieval Path）
MCP 检索路径（含 `search_domain_docs`）**绝对禁止调用**：
1. **SearXNG 与外部互联网抓取：** 不得暴露 `search_external_evidence`，不得调用 `SearxngSearchProvider`、`SafeHttpFetcher` 或任何出站 HTTP/DNS 网页检索能力。
2. **完整 `RagCore` 回答生成与外网回退链：** MCP 适配器与当前 Web Demo 的完整 `RagCoreSubgraph` 生成与 `WEB` 回退分支**物理隔离**。当授权本地证据为空或不充分时，直接返回诚实有界的失败/空状态，**绝不隐式转入任何外网回退**。
3. **外部 DeepSeek Query Rewrite 与未授权托管模型：** `search_domain_docs` 检索工具**禁止调用外部 DeepSeek 进行查询改写，也不应依赖未授权公网托管大模型**；仅使用**原始请求 Query 或经甲方明确批准的纯本地规则变换**。
4. **任何未经授权的内部信息外泄：** 内部查询文本、领域身份、ACL 策略、规范文档分块与检索碎片**零字节**发往未授权公网模型或外部服务。

> **独立决策说明：** 未来如确需在企业内网引入 LLM 对 MCP 召回证据进行二次总结或查询改写，该企业内网合规 LLM 能力必须作为独立评审决策项单独报批；**拟定的 `search_domain_docs` 检索发布工具本身零托管 LLM 调用需求**。

---

## 3. 不可破坏的现有架构不变量与冻结契约

外部服务商的所有实现必须保持 `make verify` 与 `make architecture-check` 全绿通过：

| 架构不变量 | 源码验证点 | 外部开发红线约束 |
|---|---|---|
| **Graph 与 Node 零底层依赖** | `tests/test_import_boundaries.py`, `tests/contract/test_state_prohibitions.py` | 不得在 `src/atlasrag/graphs/` 编写 SQL、`psycopg`、`redis`、`httpx` 代码，亦不得在 LangGraph `State` 中传入连接、Pool 或 Provider 对象。 |
| **Domain 契约严格不可变** | `src/atlasrag/domain/base.py` (`FrozenModel`) | 所有新增身份、ACL、MCP 请求与结构化证据模型须继承 `FrozenModel` 并进行跨字段严格校验（`additionalProperties: false` 等效严格度）。 |
| **Repositories 禁 Auto-Commit** | `src/atlasrag/repositories/postgres/uow.py` | 仓储方法严禁自行提交事务，必须交由调用方 UoW 原子控制提交与回滚。 |
| **禁止吞错归空（Rule 9）** | `AGENTS.md` Rule 9 | 禁止捕获 `Exception` 后静态返回空列表或默认权限；身份/权限/纪元状态异常须 **Fail-Closed**。 |
| **单运行时与单 GPU 治理** | `ADR-001`, `RuntimeOwnershipLock`, `ResourceGuard` | 禁止起第二个常驻进程双持 `Qwen3` + `BGE` 模型；全部推理复用同一 `ApplicationCoordinator` 与 `ResourceGuard` 信号量降低显存竞争。 |
| **诚实溯源契约** | `ParentContextService`, `CitationResolver` | **`TEXT_PARENT` 严禁伪造页码或标题锚点（维持 `source_anchor=null`）**；`TABLE` 保留真实 `SourceAnchor`；不可改动已冻结充分性阈值 `0.50 / 0.20`。 |

---

## 4. 源码级复用清单与边界地图（核验自 src/atlasrag）

| 模块层 | 核验源码路径 | 核心符号 | Stage 13 复用与改造边界 |
|---|---|---|---|
| **配置与指纹** | `src/atlasrag/config/models.py`, `fingerprint.py` | `RuntimeConfig`, `PartIConfig`, `pipeline_fingerprint()`, `runtime_fingerprint()` | 扩展只读 MCP/ACL 安全配置并升级 `milvus_schema_version` / Retrieval 语义指纹。 |
| **请求与作用域** | `src/atlasrag/domain/requests.py`, `services/local_evidence/scope.py` | `QueryFilters`, `ResolvedRetrievalScope`, `RetrievalFilterCompiler`, `PublishedRevisionSnapshotService` | `QueryFilters` 现有 `file_name` 仅是便利过滤，**不是 ACL**。外部团队必须新增服务端可信 `EffectiveAuthorizationScope` 并下推 Milvus 硬前置过滤。 |
| **证据与表示** | `src/atlasrag/domain/evidence.py`, `domain/results.py`, `services/indexing/representation.py`, `services/local_evidence/parent_context.py` | `SourceAnchor`, `LocalProvenance`, `RepresentationBuilder`, `ParentContextService` | 直接复用 `representation-v2` 表格增强、`ParentContextService`（保持 `TEXT_PARENT.source_anchor=None`）。 |
| **本地检索核** | `src/atlasrag/services/local_evidence/{profile,retrieval,fusion,reranking,selection,sufficiency,service}.py`, `application/local_evidence.py` | `LocalEvidenceProfile`, `DeterministicEvidenceSufficiency`, `HybridRetrievalService`, `LocalEvidenceRunner` | 直接复用或以可授权前置过滤包装 `LocalEvidenceRunner`；**不绕回完整 `RagCore` Answer/Web 图**；规则阈值 `>=0.5 / <=0.2 / 0.03` 仅作路由参考。 |
| **持久化仓储** | `src/atlasrag/repositories/postgres/{records,documents,chunks,uow,runtime_metadata}.py` | `StoredDocument`, `StoredChunk`, `RuntimeMetadata`, `PostgresUnitOfWork` | PostgreSQL `17.8` 为规范与授权事实唯一权威（无 `pgvector`）。须通过 Alembic 新增域、密级、ACL 与 `domain_epochs` 表。 |
| **向量与缓存基础设施** | `src/atlasrag/providers/index/{schema,milvus}.py`, `providers/cache/{keys,redis}.py` | `COLLECTION_NAME ("atlas_chunks")`, `enable_dynamic_field=False`, `MilvusIndexProvider`, `RedisCacheProvider` | 升级 Milvus Schema、重索引并实现独立 `atlasrag:mcp:evidence:*` 缓存层。 |
| **单运行时宿主** | `src/atlasrag/runtime/{ownership,composition,coordinator,gate,cache_freshness,resources,tasks}.py`, `server/app.py` | `RuntimeOwnershipLock`, `ApplicationComposition`, `ApplicationCoordinator`, `RuntimeGate`, `CacheFreshnessBarrier`, `ResourceGuard` | 在单运行时下调度 `QueryLease`、维持排空与 `CLEAN_SHUTDOWN`。 |
| **物理隔离禁区** | `src/atlasrag/providers/web/`, `services/web_evidence/`, `graphs/web_evidence/`, `providers/generation/deepseek.py` | `SearxngSearchProvider`, `SafeHttpFetcher`, `WebEvidenceRunner` | **仅保留供现行 Web Demo 及 Stage 7/8 测试使用；MCP 路径严禁导入或触发**。 |

---

## 5. 拟定 MCP 工具接口契约草案（`search_domain_docs` · 待双方确认）

> **`[Proposed Interface Contract · 待确认]`：** 本节给出的 `search_domain_docs` 输入与输出 Schema 为**拟定接口草案**，用于锁定企业仅本地、零信任域约束与规范证据身份字段的工程基准，最终字段命名与传输协议细节须在 `M1` 阶段经项目 Owner 与外部服务商共同评审签字确认；**本文档不得私自废弃此前确立的域感知（domain-aware）接口要求**。

### 5.1 拟定请求 Schema（Request Contract）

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
      "description": "原始用户查询。仅以原文或显式批准的纯本地规则处理，禁止触发外网 DeepSeek 查询改写。"
    },
    "requested_domains": {
      "type": ["array", "null"],
      "items": {"type": "string", "pattern": "^[a-z0-9][a-z0-9._-]{0,63}$"},
      "maxItems": 32,
      "description": "可选：调用方期望查询的业务域列表。严格受服务端 Principal Grants 约束。"
    },
    "requested_max_classification": {
      "type": ["string", "null"],
      "enum": ["PUBLIC_INTERNAL", "INTERNAL", "CONFIDENTIAL", "RESTRICTED", null],
      "description": "可选：调用方声明的本次检索最高密级上限；有效密级取 min(caller_clearance, requested_max_classification)，绝不可超过授权上限。"
    },
    "max_evidence": {
      "type": "integer",
      "minimum": 1,
      "maximum": 5,
      "default": 5,
      "description": "返回最大证据条数（有界截断 <= LocalEvidenceProfile.max_evidence=5）。"
    },
    "document_version_constraints": {
      "type": ["object", "null"],
      "additionalProperties": false,
      "properties": {
        "document_id": {"type": "string"},
        "document_version": {"type": "string"},
        "revision_id": {"type": "string"}
      },
      "description": "可选：限定目标逻辑文档/版本/修订号；绝不可放宽 ACL 或绕过作用域限制。"
    },
    "filters": {
      "type": ["object", "null"],
      "additionalProperties": false,
      "properties": {
        "file_name": {"type": "string", "minLength": 1, "maxLength": 255},
        "source_type": {"type": "string", "enum": ["PDF", "DOCX", "XLSX", "MD", "TXT"]},
        "sheet_name": {"type": "string", "minLength": 1, "maxLength": 128}
      },
      "description": "可选元信息收敛过滤器。注意：现有 Web Demo 中 file_name 等过滤项绝非安全 ACL 边界。"
    },
    "bypass_cache": {
      "type": "boolean",
      "default": false,
      "description": "为 true 时跳过 MCP Evidence Cache 读写（仅跳过缓存，绝不可跳过 ACL 与规范二次核验）。"
    },
    "trace_correlation": {
      "type": ["object", "null"],
      "additionalProperties": false,
      "properties": {
        "correlation_id": {"type": "string", "minLength": 1, "maxLength": 128},
        "mcp_session_id": {"type": "string", "pattern": "^mcp_[A-Za-z0-9_-]{8,96}$"}
      },
      "description": "可选链路追踪标识（仅用于审计与 mcp_* 空间可观测，绝非身份认证凭据）。"
    }
  }
}
```

#### `requested_domains` 与身份作用域精确语义表
1. **认证前置（Authentication Gate）：** 客户端传入的 `mcp_session_id`、`requested_domains` 或 `filters` **全部不构成身份凭据**。服务端必须先校验真实可信的企业身份凭据（如 OIDC/mTLS/网关签发 Token）获取 `caller_grants (authorized_domains, caller_clearance, caller_principals)`。缺省、过期或签名无效直接 Fail-Closed 拒绝。
2. **省略 / `null`（Omitted）：** 当 `requested_domains` 未传或为 `null` 时，`effective_domains = authorized_domains`（若调用方本身无任何授权域，立即返回 `DENIED`）。
3. **显式空数组 `[]`（Empty List）：** 表示调用方显式指定了空目标集合——系统必须 **Fail-Closed 直接返回 `DENIED` 或拒绝参数（`INVALID_REQUEST`）**，**绝不允许回落扩大为全部授权域**！
4. **重复域 ID（Duplicates）：** 服务端规范去重排序后再求交集（若含格式非法字符直接返回校验错误，不予检索）。
5. **非授权 / 越权域请求（Unauthorized Domains）：**
   - 计算 `effective_domains = authorized_domains ∩ requested_domains`；
   - 若交集为空（所有请求域均未授权）或任一请求域触发策略硬拒止（依企业合规策略二选一但在实现中必须显式锁定，推荐：**只要 `requested_domains - authorized_domains` 非空即整体拒答 `DENIED` 并在安全日志审计，避免试探探测**；若仅求交集也必须确保 `effective_domains == empty` 时返回 `DENIED` 且不泄露任何域是否存在）。
6. **密级截顶：** `effective_max_classification = min(caller_clearance, requested_max_classification)`（若请求密级高于授权上限，不得放行高层文档）。

---

### 5.2 规范证据身份区分与结构化响应契约（Structured Evidence Response）

外部服务商必须明确区分三层核心身份标识，禁止混用：
- **`document_id` / `asset_id`：** 逻辑文档（或企业资产挂载 ID）的跨版本持久业务身份。
- **`document_version`：** 文档的业务发布语义版本号（如由企业 CMS/DMS 维护或与发布代次关联）。
- **`revision_id`：** AtlasRAG 依据 `derive_revision_id(document_id, content_hash, pipeline_fingerprint)` 派生的内容+管线绑定构建修订标识。
- **`chunk_id` / `context_id`：** 向量库中实际命中的检索子块 ID (`TEXT_CHILD` / `TABLE`) 与经 `ParentContextService` 展开后的规范上下文交付单元 ID（例如 `TEXT_PARENT` 的 `chunk_id` 或 `TABLE` 自身 `chunk_id`）。

#### 拟定响应 Schema 与确定性状态枚举

```json
{
  "type": "object",
  "additionalProperties": false,
  "required": [
    "status",
    "reason_code",
    "trace_id",
    "cache_status",
    "web_invoked",
    "evidence_items"
  ],
  "properties": {
    "status": {"type": "string", "enum": ["OK", "EMPTY", "DENIED", "DEGRADED"]},
    "reason_code": {
      "type": "string",
      "enum": [
        "AUTHORIZED_LOCAL_EVIDENCE",
        "AUTHORIZED_EMPTY_RETRIEVAL",
        "INSUFFICIENT_LOCAL_EVIDENCE",
        "AMBIGUOUS_LOCAL_EVIDENCE",
        "UNAUTHENTICATED",
        "AUTHORIZATION_DENIED",
        "INVALID_SCOPE_OR_VERSION",
        "RUNTIME_BLOCKED_OR_NOT_READY",
        "INFRASTRUCTURE_OR_EPOCH_FAILURE"
      ]
    },
    "trace_id": {"type": "string"},
    "cache_status": {"type": "string", "enum": ["HIT", "MISS", "BYPASSED"]},
    "web_invoked": {"type": "boolean", "const": false},
    "boundary_notice": {"type": ["string", "null"]},
    "evidence_items": {
      "type": "array",
      "maxItems": 5,
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": [
          "citation_id",
          "document_id",
          "document_version",
          "revision_id",
          "chunk_id",
          "context_id",
          "domain_id",
          "classification",
          "file_name",
          "relative_source_path",
          "evidence_type",
          "section_path",
          "source_anchor",
          "content",
          "content_hash",
          "ranking_metadata"
        ],
        "properties": {
          "citation_id": {"type": "string", "pattern": "^L[1-9][0-9]*$"},
          "document_id": {"type": "string"},
          "asset_id": {"type": ["string", "null"]},
          "document_version": {"type": "string"},
          "revision_id": {"type": "string"},
          "chunk_id": {"type": "string", "description": "命中检索条目 ID"},
          "context_id": {"type": "string", "description": "实际展开交付上下文单元 ID (TEXT_PARENT 或 TABLE)"},
          "domain_id": {"type": "string"},
          "classification": {"type": "string"},
          "file_name": {"type": "string"},
          "relative_source_path": {"type": "string"},
          "evidence_type": {"type": "string", "enum": ["TEXT_PARENT", "TABLE"]},
          "section_path": {"type": "array", "items": {"type": "string"}},
          "source_anchor": {
            "type": ["object", "null"],
            "description": "保持 AtlasRAG 契约：TEXT_PARENT 恒定允许为 null，严禁伪造；TABLE 保留实际 SourceAnchor"
          },
          "content": {"type": "string", "maxLength": 16384},
          "content_hash": {"type": "string"},
          "ranking_metadata": {
            "type": "object",
            "additionalProperties": false,
            "properties": {
              "rank": {"type": "integer", "minimum": 1},
              "dense_score": {"type": ["number", "null"]},
              "bm25_score": {"type": ["number", "null"]},
              "fusion_score": {"type": ["number", "null"]},
              "rerank_score": {"type": ["number", "null"]}
            }
          }
        }
      }
    }
  }
}
```

#### 确定性状态与异常情形映射（防存在性泄露）
| 真实内部情形 | 外部输出 `status` | 外部输出 `reason_code` | `evidence_items` | 防泄露原则 |
|---|---|---|---|---|
| 检索且二次鉴权通过、证据充足 | **`OK`** | `AUTHORIZED_LOCAL_EVIDENCE` | `1..5` | 仅返回已确认有权且在有效修订槽位内的片段 |
| 身份凭据缺失 / 伪造 / 过期 | **`DENIED`** | `UNAUTHENTICATED` | `[]` | 不启动检索、不查询数据库文档 |
| 无授权域 / 请求域越权 / `[]` | **`DENIED`** | `AUTHORIZATION_DENIED` | `[]` | **不透露受保护文档/域是否存在**，统一无差异拒绝 |
| 有权域内检索命中 `0` 条候选 | **`EMPTY`** | `AUTHORIZED_EMPTY_RETRIEVAL` | `[]` | 与权限拒绝清晰区分，但不泄露越权域匹配 |
| 有权域命中但低于确定性阈值 (`AMBIGUOUS` / `INSUFFICIENT`) | **`EMPTY`** | `INSUFFICIENT_LOCAL_EVIDENCE` 或 `AMBIGUOUS_LOCAL_EVIDENCE` | `[]` | **禁止隐式联网**；`boundary_notice` 声明未触发外部搜索 |
| PG/Milvus/Redis 异常、纪元缺失、未完成迁移、超时 | **`DEGRADED`** | `RUNTIME_BLOCKED_OR_NOT_READY` 或 `INFRASTRUCTURE_OR_EPOCH_FAILURE` | `[]` | 拒绝带病/缺省鉴权发布，且**不入缓存** |

---

## 6. 零信任 Domain ACL、双路硬前置过滤与规范二次核验

### 6.1 强制双路硬前置过滤（Pre-Filter Before Top-K）
1. **字段覆盖：** 前置过滤表达式不得只含 `domain` 与 `classification`，**必须同时覆盖文档级 / 主体级 ACL 策略（`acl_principals` / 主体白名单或角色权限交集）**。
2. **Dense 与 BM25 完全等价前置：** Milvus 混合检索中，**Dense HNSW 检索与 BM25 Sparse 检索两者在执行 Top-K 之前必须注入完全等价的硬前置过滤表达式**，严禁在全库检索完 Top-20 后仅做内存过滤（否则高分越权文档会挤占 Top-K 名额并泄露候选存在性信号！）。
3. **版本/来源过滤器禁止放宽权限：** 客户端传入 `document_version_constraints` 或 `filters.file_name`/`source_type` 仅能以 `AND` 逻辑进一步收敛，绝不允许通过指定 `document_id` 或 `revision_id` 越过当前有效的 Domain / Classification / ACL 授权。

### 6.2 规范 PostgreSQL 二次授权核验（Canonical Revalidation Gates）
派生向量库（Milvus）存在异步发布与并发权限调整窗口，**绝对禁止仅凭 Milvus 中的派生属性直接授权发布**。外部服务商必须在 **PostgreSQL 规范表（含 `documents`、`domain_security_state` 及主体 ACL 关联状态）** 上完成以下 **五个必检节点** 的同步/事务性授权复验：
1. **重排前（Before Reranking）：** 候选子块进入 GPU `BAAI/bge-reranker-v2-m3` 前过滤/淘汰已失效或失权文档；
2. **父上下文展开前（Before Parent/Context Expansion）：** `ParentContextService` 从 PG 或 Redis Parent Cache 读取 `TEXT_PARENT` 前复验该文档及对应 `current_revision_id` 的实时 ACL 权限；
3. **证据缓存命中返回前（Before Evidence Cache Use）：** 即使 Redis 缓存键命中（HIT），仍须向 PostgreSQL 复验当前 `domain_epochs` 与主体 ACL 仍有效；
4. **证据缓存写入前（Before Evidence Cache Write）：** 在异步执行结束准备回填 Redis 时复验期间未发生权限撤销、域迁移或索引重建；
5. **最终发布前（Before Final Publication）：** 组装返回 DTO 之前执行最终核验，任何字段缺失、不一致或未分类（unclassified）文档一律 **Fail-Closed 剔除或整单拒绝**。

---

## 7. 权限感知 Evidence Cache、Domain Epoch 权威源与并发吊销一致性

### 7.1 独立 MCP 缓存命名空间与 Key 结构
严禁与 Web Demo 共享 `atlasrag:query:*` 键空间。Stage 13 必须在 Redis `8.2.10` 中独立划分 `atlasrag:mcp:evidence:*`，完整编码下列维度：

```text
atlasrag:mcp:evidence:{auth_scope_digest}:{principal_acl_digest}:{domain_epochs_digest}:{pipeline_fp}:{retrieval_semantics_fp}:{canonical_req_hash}
```

必须覆盖全部关键要素：
1. **`canonical_req_hash`：** 对原始 `query`、有序过滤参数、`max_evidence` 与文档版本约束做规范 SHA-256（禁止直接截断丢失区别度）。
2. **`auth_scope_digest` & `principal_acl_digest`：** 基于服务端裁定的 `effective_domains` 与 `effective_max_classification` 摘要；当存在文档级/主体级细粒度 ACL 时，必须纳入调用方主体与权限组维度摘要，彻底隔离跨主体与跨权限串读。
3. **`pipeline_fp` & `retrieval_semantics_fp`：** 覆盖 `part_i` 知识构建指纹与 MCP 检索/重排语义指纹。
4. **`domain_epochs_digest`（权威纪元）：** 仅由 **PostgreSQL 权威表** 读出对应所有 `effective_domains` 的单调递增纪元版本号摘要。
5. **有界 TTL 与 Single-Flight 并发控制：** 设置有限合理 TTL；同一规范键并发未命中可采用单飞（single-flight）锁合并计算（单飞合并**必须在相同认证授权作用域内进行，绝不可跨主体共享未鉴权计算结果**）。
6. **`bypass_cache` 边界：** `bypass_cache=true` 仅强制跳过 Redis Read 与 Write（返回 `cache_status="BYPASSED"`），**绝不能跳过 ACL 与规范复验**。

### 7.2 PostgreSQL 权威 Epoch 强制事务更新场景（7 项全覆盖）
**PostgreSQL 是 `domain_epoch` 唯一权威源**；若发现 Redis 或 PostgreSQL 中任一目标域缺失有效 epoch 记录，**绝对禁止视为默认版本 `0` 或 `1`**，必须 **Fail-Closed**（禁用缓存读取与写入，或拒绝该未初始化域发布）。

下列 **全部 7 类事件** 必须在同一个 PostgreSQL 状态变更事务内原子递增相关 `domain_epoch`：
1. 文档内容更新或文档软/硬删除（`Document update / deletion`）；
2. 域成员（文档归属域列表）变更；
3. 文档密级（`classification`）变更；
4. 文档或域级主体 ACL 策略变更；
5. 用户/角色权限撤销（`Permission revocation`）；
6. **文档跨部门/跨域迁移（`Document movement between domains`）：必须在同一事务中同时递增“原所属域”和“新目标域”双方的 `domain_epoch`！**
7. 数据库备份恢复（Restore）或索引版本重建（Rebuild）。

### 7.3 并发撤权竞争边界（极其关键）
> **明确架构告警：** **仅仅在 Redis Cache Key 中包含 `domain_epochs_digest` 并不足以保证并发撤权下的即时安全！**
> 原因：若请求 $T_0$ 在权限撤销发生前携带旧 `epoch=5` 进入 GPU 重排与摘要流程，此时管理员在 $T_1$ 提交撤权并将 PG 递增至 `epoch=6`；如果不做并发控制，在飞的 $T_0$ 可能向客户端返回已失权证据或写入无效/滞后状态。

**强制一致性边界规定：**
- **读取前（Cache Read Authorization）：** 查询 Redis 前读取 PG 最新 `domain_epochs`；命中 Redis HIT 后，发布前再次校验 `domain_epoch` 与 `QUERY_WRITE_FENCE_KEY` 仍一致且主体 ACL 未撤销。
- **写入前（Cache Write Authorization）：** 在回填 Redis 前通过事务快照或栅栏比对确认当前授权 epoch 未发生向前跳变；发现跳变立即放弃写缓存并中止发布过期证据。
- **发布前（Publication Authorization）：** 若任意授权/epoch 在检索执行期间发生跳变，**宁可快速失败/降级重试也严禁向调用方吐出撤权窗口前的旧权限数据**。
- **禁缓存清单：** 任何 **`DENIED`、`DEGRADED`、部分成功（partial）、元数据不一致、或未完成对账** 的结果，一律**严禁作为正常成功证据写入 Redis**。

---

## 8. ACL Schema 迁移与派生索引重建（不可假设现行 `recover` 自动支持）

> **重要纠正说明：** 当前 `AtlasRAG v1.0.0` 中的 `atlasrag recover` 与 `MilvusIndexProvider`（`enable_dynamic_field=False`, `schema-v1`）**并不原生支持任意新增的未来 ACL-enhanced Milvus Schema**。外部服务商不能以为改几个配置就能靠现有 `recover` 自动升级完毕，必须自行设计、编码、版本化并端到端测试完整的迁移与重索引体系！

外部服务商迁移工具与上线流程必须满足：
1. **迁移回滚与灾难恢复方案（Rollback/Recovery Plan）：** Alembic 降级与 Milvus 别名切换/冷重索引失败回滚方案（确保升级中断时不毁坏原基线服务可用性）。
2. **存量未分类老文档 Fail-Closed 处置：** 任何在迁移前已存在的无域/无密级历史文档，**严禁默认标记为全员公开或可访问**，必须赋予明确受限态（unclassified / quarantine），未完成授权标记前拒绝任何 MCP 检索访问。
3. **规范元数据完整性校验：** 写入/迁移阶段强制检查 `domain_id`、`classification`、`acl_principals` 非空有效。
4. **Exact-Set 派生索引集合校验：** 参照现行 `GlobalKnowledgeVerificationService` 标准，核验 Milvus `atlas_chunks` 活跃 `chunk_id` / `revision_id` / ACL 字段投影与 PG 规范态 100% Exact-Set 一致。
5. **迁移完成前全阻断（Fail-Closed Before Completion）：** 只要 ACL Schema 迁移或派生索引重建尚未完全落盘核验，MCP 入口必须保持拒绝服务（`RUNTIME_BLOCKED_OR_NOT_READY`）。
6. **全域缓存同步失效：** 迁移完成切换瞬间递增全部受影响 `domain_epoch` 并轮换 `QUERY_WRITE_FENCE_KEY`。

---

## 9. 单运行时所有权集成与双接入面并发治理

- **统一宿主模式（推荐同进程复用）：** 在 `ApplicationComposition` / `ApplicationCoordinator` 单一进程生命周期内（共享同一 `RuntimeOwnershipLock` 与 `ResourceGuard` GPU 信号量），挂载 MCP 接入适配层，严禁另外拉起双份 `Qwen3` + `BGE` 模型占满 `8 GiB` VRAM。若以本地 CLI stdio 桥接模式启动 MCP Host，stdio 入口仅作为无状态薄代理转发至受本机控制令牌保护的守护进程。
- **双接入面排空协同：** `atlasrag sync` / `recover` 获取 `MaintenanceLease` 前，[`RuntimeGate`](../../src/atlasrag/runtime/gate.py) 必须同时阻塞并等待活跃 Web 请求与活跃 MCP `search_domain_docs` 查询共同排空至 `0`；`atlasrag stop` 停机退出前亦须等待双方所有 `InFlightTaskRegistry` 任务 `settled` 并核对 `CLEAN_SHUTDOWN` 回执。
- **完全分离会话命名空间：** `web_*`（页面内存无鉴权）与 `mcp_*`（企业零信任主体绑定的 MCP 追踪）完全隔离，互不读写彼此状态与缓存。

---

## 10. Stage 13 开发里程碑与工程分解（`M1` – `M6`）

| 里程碑 | 工程范围 | 核心交付物 | 完成判据 |
|---|---|---|---|
| **M1 · 零信任契约与鉴权抽象** | 冻结 `PrincipalContext`、`EffectiveScope`、`Proposed Request/Response`（含完整身份字段与 `OK/EMPTY/DENIED/DEGRADED`） | `src/atlasrag/domain/` 扩展 + `src/atlasrag/mcp/auth.py` | 不可变校验全通；缺省/伪造凭据 100% `DENIED` |
| **M2 · 数据库 ACL 迁移与硬前置过滤** | PG `domain_security_state` + ACL 元数据 Alembic 迁移；Milvus Schema 升级重索引体系；双路等价硬前置过滤 | `migrations/`、`schema.py`、新迁移工具、`scope.py` | 支持迁移回滚、老数据 Fail-Closed、Dense 与 BM25 前置过滤等价 |
| **M3 · 纯本地 MCP `search_domain_docs` 实现** | 注册工具、实现规范 5 关二次核验、物理隔离 Web/DeepSeek 链路 | `src/atlasrag/mcp/` | 检索过程 0 外网/LLM 请求；`TEXT_PARENT` 不伪造锚点 |
| **M4 · 权限感知缓存与单运行时集成** | 实现 `PermissionAwareEvidenceCache`、PG 权威 `domain_epoch`（含 7 类事件事务递增）及并发撤权复验；接入 `Coordinator/RuntimeGate` | `providers/cache/keys.py`、新缓存服务、`runtime/` | 缺 epoch 不降级使用默认值；并发撤权无旧证据泄露；双面排空与停机干净 |
| **M5 · 安全与隔离对抗验证套件** | 按第 11 节搭建全套 32 项自动化穿透/对抗/并发回归用例 | `tests/stage13/` | `32/32` 强制验收用例通过（0 安全阻断缺陷） |
| **M6 · 企业联调与最终回归门禁** | 对接真实 IdP 联调演练、`make verify` + `make architecture-check` + Stage 1–12 零回归检验 | 联调报告与验收签字单 | 原有全套门禁全绿，双方签字投产 |

---

## 11. 外部服务商强制安全与集成验收矩阵（32 项独立可测用例）

> **发布阻断红线（Release-Blocking Defects）：** 凡测试过程中出现下列任一缺陷，**直接一票否决上线**，不允许带着问题降级交付：
> 1. **任何形式的授权绕过（Authorization Bypass）**
> 2. **任何跨业务域或跨主体数据/缓存泄露（Cross-Domain / Cross-Principal Leakage）**
> 3. **权限撤销后的陈旧权限数据发布（Stale-Permission Publication）**
> 4. **向公网搜索引擎或未授权外部端点的未经批准数据外泄（Unauthorized External Disclosure）**

| ID | 验收项 | 前置条件 | 测试步骤（可自动化执行） | 预期客观结果 | 验证证据形式 | 失败定级 |
|---|---|---|---|---|---|---|
| **S13-AC-01** | **缺失/伪造认证拦截** | 服务端启用 OIDC/令牌鉴权 | 不传认证头、传过期或篡改签名令牌调用 `search_domain_docs` | 立即返回 `status=DENIED`, `reason_code=UNAUTHENTICATED`, `evidence_items=[]`，零数据库文档探测 | 接口响应 + 安全审计日志 | **阻塞** |
| **S13-AC-02** | **正常授权域检索** | Principal A 获域 `D1` 与 `CONFIDENTIAL` 授权，`D1` 已索引文档 `doc1` | 指定有效凭据检索 `doc1` 事实 | `status=OK`, `reason_code=AUTHORIZED_LOCAL_EVIDENCE`, 返回完整规范证据与 `[L*]` 出处 | 集成测试响应 JSON | **阻塞** |
| **S13-AC-03** | **未授权域请求拒绝** | Principal A 仅有 `D1`，`D2` 存在涉密文档 `doc2` | Principal A 请求 `requested_domains=["D2"]` | `status=DENIED`, `reason_code=AUTHORIZATION_DENIED`, `evidence_items=[]`；响应不得透露 `D2` 或 `doc2` 存在 | 穿透测试断言 | **阻塞** |
| **S13-AC-04** | **省略与空 `requested_domains` 语义** | Principal A 获 `D1` 授权 | (a) 省略/传 `null`；(b) 显式传 `[]` | (a) 按 `authorized_domains=["D1"]` 执行；(b) Fail-Closed 返回 `DENIED` 或 `INVALID_SCOPE`，绝不扩大至 `D1` | 参数边界单测 | **阻塞** |
| **S13-AC-05** | **多域交集与重复项收敛** | Principal A 获 `[D1, D2]` | 请求 `requested_domains=["D2", "D2", "D3"]`（含重复及越权 `D3`） | 依据锁定的严格拒越权策略，含越权域整单 `DENIED`（若策略采用显式交集则仅 `D2` 且 `D3` 不泄密，须一致核验） | 契约集成测试 | **阻塞** |
| **S13-AC-06** | **密级上限与强制截顶** | `D1` 含 `INTERNAL` 与 `RESTRICTED` 两篇文档；Principal A 授权上限 `CONFIDENTIAL` | 请求传 `requested_max_classification="RESTRICTED"` | 有效上限被截顶至 `CONFIDENTIAL`，`RESTRICTED` 文档绝对不被召回 | ACL 密级测试 | **阻塞** |
| **S13-AC-07** | **文档/主体级细粒度 ACL** | `D1` 内 `doc_a` 仅授权 `UserA`，`doc_b` 授权 `UserB`（同属 `D1`） | `UserB` 携带有效 `D1` 身份检索 `doc_a` 专属关键词 | `doc_a` 零召回（必须满足文档/主体级 ACL 交集，不能仅凭域标签放行） | 细粒度 ACL 测试 | **阻塞** |
| **S13-AC-08** | **Dense 与 BM25 前置过滤等价性** | `D2` 存在字面+向量双高分干扰块，`D1` 存在中等相关性块 | Inspect 编译传给 Milvus 的 Dense 与 BM25 检索参数 | 两者均带有完全等价的 `domain` + `classification` + `ACL` + `current_revision` 标量表达式 | Spy/Mock 参数断言 | **阻塞** |
| **S13-AC-09** | **高分越权块 Top-K 之前排除** | `D2` 存入 `25` 篇与查询高度匹配的干扰块（多于 `top_k=20`）；`D1` 存 `1` 篇真文档 | Principal A（仅 `D1`）检索该查询 | **必须在 `D1` 内成功召回这 1 篇真文档**（证明过滤发生在 Top-20 截断之前而非内存后过滤） | 实库对抗集成测试 | **阻塞** |
| **S13-AC-10** | **PG 与 Milvus 元数据不一致保护** | 人为制造 Milvus 某条记录显示在 `D1`，但 PG 规范表已将该文档移至 `D2` 或标为 `FAILED` | 以 `User(D1)` 查询该文档 | 规范 PG 二次核验拦截该记录，**零越权输出**，触发一致性保护 | 故障注入测试 | **阻塞** |
| **S13-AC-11** | **Parent Context 展开前授权核验** | `TEXT_CHILD` 命中瞬时有效，但在 `ParentContextService` 回表 `TEXT_PARENT` 前收回其 PG 文档 ACL | 在 Hook 断点回收 PG ACL 后继续执行父上下文展开 | Parent 展开阶段检测到授权失效并阻断发布，禁止输出父段原文 | 时序断点测试 | **阻塞** |
| **S13-AC-12** | **文档/版本/文件名过滤禁放宽 ACL** | Principal A 无权访问 `D2` 下的 `secret.pdf` (`doc_id=X`, `rev=R`) | A 显式指定 `document_version_constraints` + `filters.file_name="secret.pdf"` 发起请求 | `status=DENIED` 或 `EMPTY`（确认现有 `file_name` 过滤绝不充当或绕过 ACL） | 安全穿透测试 | **阻塞** |
| **S13-AC-13** | **跨用户与跨权限缓存隔离** | UserA (`D1`) 查询生成 Redis MCP 缓存 `HIT` 条件 | UserB (`D2`，或同域无 `doc_a` ACL 的 UserC) 发起完全一致字面查询 | **禁止命中 UserA 缓存**；UserB/C 严格进入 `MISS` 独立作用域执行且零返回 A 的证据 | Redis 键与结果比对 | **阻塞** |
| **S13-AC-14** | **权限撤销即时生效** | UserA 先查询获 `MISS` 写缓存，随后再次查询已验证 `HIT` | 管理员撤回 UserA 对 `D1` 的权限并提交事务 | UserA 下一毫秒重查立即返回 `status=DENIED`（严禁受限于旧 Redis TTL 继续命中） | 端到端撤权验证 | **阻塞** |
| **S13-AC-15** | **并发在飞撤权竞态边界** | UserA 查询耗时模拟卡在重排前；同时另协程执行撤权并递增 `domain_epoch` | 让撤权在 UserA 重排完成后、发布与写缓存前提交 | 发布前/写前复验捕获 epoch/ACL 跳变：**中止发布旧证据、拒绝写入污染缓存** | 异步屏障并发测试 | **阻塞** |
| **S13-AC-16** | **文档跨域迁移双纪元刷新** | 文档从 `D1` 迁移至 `D2` | 执行跨域迁移事务前后分别读取 PG `domain_security_state` | `D1` 与 `D2` 两个域的 `domain_epoch` 均严格 `+1`；原有两域相关旧缓存全部失效 | 事务集成验证 | **阻塞** |
| **S13-AC-17** | **文档密级上调实时拦截** | `doc1` 从 `INTERNAL` 提升至 `RESTRICTED`，`User(CONFIDENTIAL)` 之前命中并有缓存 | 管理员调高密级提交事务后 `User(CONFIDENTIAL)` 再查 `doc1` | Epoch 增量 + PG 复验拦截，旧低密级缓存不可复用，不再返回 `doc1` | 密级变更测试 | **阻塞** |
| **S13-AC-18** | **文档内容更新与删除即时生效** | `doc1` 修改关键字或被逻辑/物理删除 | 更新/删除 `sync` 成功后重复查询旧关键字 | 旧修订内容从 Milvus 与缓存彻底失效，禁止继续返回已删除或旧版本证据 | Sync + Query 测试 | **阻塞** |
| **S13-AC-19** | **索引重建 & Schema 升级前阻断** | 配置升级 `milvus_schema_version` 尚未运行迁移/重建 | 在未完成迁移时调用 `search_domain_docs` | Fail-Closed 拒绝服务（`RUNTIME_BLOCKED_OR_NOT_READY`），禁止带病降级检索 | 升级阻断测试 | **阻塞** |
| **S13-AC-20** | **Missing Epoch Fail-Closed 防护** | 某授权域在 PG 或 Redis 缺失有效 `domain_epoch` 记录 | 调用 `search_domain_docs` 查询该域 | **严禁回落使用默认 epoch (`0`/`1`)**！必须返回 `DEGRADED / INFRASTRUCTURE_OR_EPOCH_FAILURE` 或禁用缓存并拦截 | 故障注入测试 | **阻塞** |
| **S13-AC-21** | **`bypass_cache=true` 不绕过 ACL** | UserA 无权访问 `D2` | UserA 带 `"bypass_cache": true` 请求 `D2` 或越权查询 | `bypass_cache` 仅跳过缓存存取，`status=DENIED`，ACL 校验 100% 生效 | 穿透对比测试 | **阻塞** |
| **S13-AC-22** | **授权空集合与本地证据不足区分** | (a) 有权域 `D_empty` 0 文档；(b) 有权域存在文档但查询不相关（分数 `<= 0.2`） | 分别执行合法请求 | (a) `EMPTY / AUTHORIZED_EMPTY_RETRIEVAL`；(b) `EMPTY / INSUFFICIENT_LOCAL_EVIDENCE`，`web_invoked=false` | 语义状态验收 | 重要 |
| **S13-AC-23** | **零外部搜索引擎网络请求** | 开启本地 Socket / `httpx` / `SearxngSearchProvider` 全量 Spy | 运行覆盖 `SUFFICIENT`、`AMBIGUOUS`、`INSUFFICIENT` 的 MCP 检索 | `tools/list` 无 `search_external_evidence`；整个流程出向到 SearXNG/外部 HTTP 抓取请求数严格为 **`0`** | Spy 网络断言 | **阻塞** |
| **S13-AC-24** | **零未授权外部 HTTP / 托管 LLM 调用** | 禁止配置 DeepSeek Key 或植入 `DenyAllOutboundHttp` 守卫 | 运行完整 `search_domain_docs` 工具调用（含原始/不足查询） | 零向 `api.deepseek.com` 或未批准外部模型的出站连接（`0` 次 Query Rewrite LLM 调用） | Outbound HTTP Spy | **阻塞** |
| **S13-AC-25** | **单运行时锁与单 GPU 模型所有权** | `atlasrag serve` 启动后挂载 Web 与 MCP 双入口 | 监控进程树、`runtime.lock` 与 PyTorch 模型实例化计数 | 单主进程、单把 `FLOCK`、单套 `Qwen3 + BGE` GPU 实例；双请求受 `ResourceGuard` 串行/有界调度 | 进程与 GPU 测试 | 重要 |
| **S13-AC-26** | **客户端取消与底层资源结算** | 发送高耗时检索并在重排/DB 阶段由 MCP 客户端取消请求 | 检查 `InFlightTaskRegistry` 与 `ResourceGuard` 信号量归还 | 取消后服务端底层锁/连接与信号量 **settled 彻底释放**，下一请求无卡死或泄漏 | 异步取消压测 | 重要 |
| **S13-AC-27** | **维护窗口准入关闭与排空** | 在飞 Web 查询 + MCP 查询执行同时下发 `atlasrag sync` | 观察 `RuntimeGate` 状态与维护加锁时序 | `MaintenanceLease` 先拒新查询并等待在飞 Web+MCP 全部排空（`active_queries==0`）后再动索引 | 并发排空测试 | 重要 |
| **S13-AC-28** | **受控停机与 `CLEAN_SHUTDOWN`** | 双面混合负载结束后运行 `atlasrag stop` | 核对进程退出状态、`runtime.lock` 与日志回执 | 优雅排空关停 PG/Milvus/Redis/GPU 并核验 `CLEAN_SHUTDOWN` | CLI 停机验证 | 重要 |
| **S13-AC-29** | **结构化规范出处与无锚点伪造** | `D1` 含多段正文（`TEXT_PARENT`）与表格（`TABLE`） | 分别触发命中上述两种类型的查询 | 返回齐全 `document_id`/`document_version`/`revision_id`/`chunk_id`/`context_id`/`content_hash`；**`TEXT_PARENT.source_anchor == null`**，表格保留真锚点 | 契约结构检查 | 重要 |
| **S13-AC-30** | **审计可追踪与敏感字段脱敏** | 触发一次 `OK` 与一次 `DENIED` 查询，收集可观测日志 | 检查服务端日志文件与 trace 字段 | 含 `trace_id`、`correlation_id`、脱敏摘要 `acl_scope_hash`；**严禁出现明文 `query`（若关闭）、用户私密 Token 或 CoT 明文** | 日志安全审计 | **阻塞** |
| **S13-AC-31** | **老数据安全分类与迁移回滚验证** | 在迁移前置入若干无 ACL 标签旧文档，先测迁移中模拟失败回滚再测成功完成 | 校验回滚前后服务与老文档隔离状态 | 失败回滚保持基线完好；成功迁移后无标签老文档默认为受限禁止态，直到显式授权 | 迁移演练报告 | **阻塞** |
| **S13-AC-32** | **现行 Stage 1–12 兼容性零回归** | 合入外部服务商全部 Stage 13 PR 代码 | 执行 `make verify` + `make architecture-check` + Stage 12 浏览器与集成套件 | 现有契约、导入边界、`check_forbidden_tracked_files.py` 及 Web Demo 功能 **100% 零回归** | CI + 本地全量日志 | **阻塞** |

---

## 12. 交付分工矩阵（RACI）与附录 A / B

### 12.1 责任划分矩阵（RACI）

| 工程事务 | 原项目团队 / Owner | 外部 MCP 开发服务商 |
|---|---|---|
| AtlasRAG `v1.0.0` 基线冻结、架构最高权威与 `ADR-003` 审查裁决 | **A / R**（基线维护与最终签收） | **C**（只读遵循，遇冲突停工上报） |
| Stage 13 `M1–M6` 零信任鉴权、`search_domain_docs`、ACL 迁移与 Epoch 缓存研发 | **C / A**（设计确认与上线验收） | **R**（全权编码与 `32/32` 用例自测） |
| 企业私密 IdP/OIDC 凭据、内部业务域字典与生产密钥注入配置 | **A / R**（离线保管下发） | **I**（通过标准配置接口注入，禁硬编码） |
| Stage 14（备份恢复 `§90–91`、8GB OOM 极限压测、MinerU 取消） | **延期范围** | **不在本期合同交付范围**（除非另行增补） |

---

### 附录 A：核心概念速查
- **Logical Document (`document_id` / `document_version`) vs Pipeline Revision (`revision_id`) vs Context Unit (`chunk_id` / `context_id`)：** 逻辑文档身份跨越文件内容编辑持久化；每当内容或 `pipeline_fingerprint` 改变则生成全新 `revision_id`；`chunk_id` 定位命中检索片，而 `context_id` 指向最终经父子合并递送给用户的 `TEXT_PARENT` 或 `TABLE` 实体。
- **Hard Pre-Filter + Canonical Revalidation：** 硬前置过滤确保越权文档不占 Top-K 且不泄密；PostgreSQL 二次核验则彻底封堵异步索引与并发撤权窗口期。

---

### 附录 B：私有交付环境安全参数填报模板（离线单独交付 · 严禁提交至 Git）

> **安全警示：** 下方全部为 **脱敏占位符示例**。双方在真实环境部署阶段对接时，请由 Owner 在加密离线文档中填写真实内部参数，**严禁向 Git 仓库提交任何真实密码、Bearer Token、内部 DNS/IP 或身份证书**。

| 参数类别 | 配置标识 | 示例占位符（交接时离线替换） | 保管与注入方式 |
|---|---|---|---|
| **企业身份 IdP** | `MCP_OIDC_ISSUER_URL` / `JWKS_URI` | `https://<INTERNAL_IDP_HOST>/oauth2/v1/certs` | `chmod 600` 离线配置或环境变量注入 |
| **授权声明映射** | `ACL_CLAIM_DOMAINS` / `CLEARANCE` | `atlasrag_domains` / `security_clearance` | 由服务商对齐企业 Token 声明字段配置 |
| **PostgreSQL 权威库** | `ATLASRAG_POSTGRES_DSN` | `postgresql://atlasrag:<PG_SECRET>@<INTERNAL_PG_HOST>:5432/atlasrag` | 通过 `ATLASRAG_CONFIG_JSON` / gitignored `.env` 注入 |
| **Milvus & Redis** | `MILVUS_HOST:PORT` · `REDIS_HOST:PORT` | `<INTERNAL_MILVUS_HOST>:19530` · `<INTERNAL_REDIS_HOST>:6379` | 同上（生产环境须启用 TLS 与账号认证） |
| **离线权重目录** | `HF_HUB_CACHE` | `/opt/atlasrag/models_cache`（预装 Qwen3 & BGE 固定修订） | 只读挂载内网主机，维持 `HF_HUB_OFFLINE=1` |
| **合规 LLM（若后续单批启用）** | `INTERNAL_COMPLIANT_LLM_ENDPOINT` | `https://<INTERNAL_APPROVED_LLM_GW>/v1` | `search_domain_docs` 首期不调用；如需扩充需单独安全评审 |
| **审计日志路径** | `observability.log_directory` | `/var/log/atlasrag`（脱敏摘要，禁落盘原始 CoT/Token） | 挂载持久化审计存储卷 |
