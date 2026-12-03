#!/usr/bin/env python3
"""Reproducible architecture diagram generator for AtlasRAG (Mermaid .mmd + vector .svg).

Outputs clean `.mmd` Mermaid sources and bespoke `.svg` diagrams in this directory.
Optional `.png` rasterization can be run with headless Chromium + Playwright::

    python docs/assets/architecture/generate_diagrams.py --render-png \\
        --chromium-bin /path/to/chrome --font-dir /path/to/fonts
"""

from __future__ import annotations

import argparse
import html
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent
FONT_STACK = "'Microsoft YaHei', 'Noto Sans SC', 'PingFang SC', 'Segoe UI', 'DejaVu Sans', sans-serif"
MONO_STACK = "'Cascadia Code', 'Consolas', 'DejaVu Sans Mono', monospace"

MMD_FILES: dict[str, str] = {
    "01_overall_system_architecture": """flowchart TB
    subgraph Clients["客户端与接入边界 (Clients & Future Work Boundary)"]
        WEB["Web Demo Browser UI<br/>GET / · /static/app.css · /static/app.js (importlib.resources)<br/>页面内存会话 web_* · Incremental SSE · AbortController"]
        CLI["Operational CLI (atlasrag)<br/>serve · ask · health · status · sync · recover · stop<br/>控制面读取 0o600 control.token"]
        MCP["[Future Work — 外部服务商 Stage 13 · ADR-003]<br/>Enterprise MCP Server (mcp_* 独立会话)<br/>search_domain_docs · Trusted Auth -> Effective Scope -> Local Only"]
    end

    subgraph Runtime["单进程运行时所有权与安全传输边界 (One RAG Engine, One Runtime Owner)"]
        HTTP["FastAPI Loopback Server (127.0.0.1)<br/>Pure ASGI Security: Host / Origin / Referer / X-AtlasRAG-Client<br/>数据面 /api/v1/{sessions,query,query/stream,health/*,status}<br/>控制面 /api/v1/control/{sync,recover,operations,shutdown} Bearer Token"]
        COORD["ApplicationCoordinator & RuntimeGate<br/>RuntimeOwnershipLock (runtime.lock FLOCK) · ResourceGuard (gpu_concurrency)<br/>CacheFreshnessBarrier · InFlightTaskRegistry"]
    end

    subgraph Orchestration["核心 RAG 编排引擎 (LangGraph 1.2.15)"]
        RETGRAPH["retrieval_graph<br/>cache_lookup -> rag_core -> cache_write"]
        RAGCORE["RagCoreSubgraph<br/>construct_query (1x) -> local_evidence -> route_local_evidence<br/>RETRY_LOCAL: prepare_retry (max_retries=1) -> local_evidence<br/>WEB: web_evidence -> build_answer_input -> answer | safe_failure"]
        ANSWER["AnswerSubgraph & CitationResolver<br/>DeepSeek Generation + [L*] / [W*] Citation Verification"]
    end

    subgraph Models["混合检索与离线本地 CUDA 推理 (cuda:0)"]
        HYBRID["HybridRetrievalService<br/>PublishedRevision + RetrievalFilterCompiler (闭集白名单)<br/>Dense HNSW Top-20 + BM25 Top-20 -> RRF (k=60)"]
        QWEN["Qwen/Qwen3-Embedding-0.6B<br/>FP16 · 1024-dim · L2=1.0 · Offline"]
        BGE["BAAI/bge-reranker-v2-m3<br/>Cross-Encoder · Top-20 -> Top-5 · Offline"]
        PCTX["ParentContextService<br/>TEXT_PARENT (source_anchor=None) | TABLE (SourceAnchor)"]
    end

    subgraph Data["持久化存储与缓存层 (Persistence & Cache)"]
        PG["PostgreSQL 17.8 (不使用 pgvector)<br/>documents · elements · chunks · runtime_metadata"]
        MILVUS["Milvus v2.6.20 + etcd + MinIO<br/>atlas_chunks (Dense HNSW + BM25 sparse_vector + JSON)"]
        REDIS["Redis 8.2.10<br/>Session Query Cache (atlasrag:query:*) · Parent Cache · Write Fence"]
    end

    subgraph External["外部 LLM 与当前保留的 Web 回退链 (Live 验收已延期)"]
        DS["DeepSeek API (deepseek-flash)<br/>Query Rewrite (1x) & Answer Generation · Cache HIT 跳过"]
        SEARX["Retained Web Fallback Path<br/>SearxngSearchProvider -> SafeHttpFetcher -> Sanitized Web Evidence<br/>Stage 12 Live 验收 DEFERRED (ADR-003) · 未来 MCP 严禁接入"]
    end

    WEB --> HTTP
    CLI --> HTTP
    CLI --> COORD
    MCP -. "Future Work: Strict Local-Only Scope + Canonical Revalidation" .-> COORD
    HTTP --> COORD --> RETGRAPH
    RETGRAPH --> RAGCORE --> HYBRID
    RAGCORE --> ANSWER --> DS
    HYBRID --> QWEN
    HYBRID --> MILVUS
    HYBRID --> BGE --> PCTX --> PG
    RETGRAPH <--> REDIS
    PCTX <--> REDIS
    RAGCORE -. "WEB Route Active in Production (Live S12 Acceptance DEFERRED)" .-> SEARX
""",
    "02_ingestion_and_indexing_flow": """flowchart LR
    KD["本地知识目录<br/>knowledge_directory"] --> SCAN["KnowledgeDirectoryScanner<br/>UTF-8/二进制检查 · SHA-256 校验"]
    SCAN --> PLAN["SyncPlanner & StartupReconciliation<br/>校验 pipeline_fingerprint 与当前槽位<br/>失配则锁定 BLOCKED -> atlasrag recover"]
    PLAN --> PARSE["多格式文档解析<br/>.md / .txt 原生解析<br/>.docx / .xlsx (Docling)<br/>.pdf (MinerU + Docling 回退)"]
    PARSE --> CHUNK["Structural Chunker (chunker-v7)<br/>TEXT_PARENT · TEXT_CHILD · TABLE"]
    CHUNK --> REP["RepresentationBuilder (representation-v2)<br/>仅对 TABLE 拼接 ' > '.join(section_path) 面包屑前缀<br/>TEXT_CHILD 保持原文不拼接"]
    REP --> EMB["Qwen/Qwen3-Embedding-0.6B (CUDA)<br/>1024-dim L2=1.0 离线编码"]
    EMB --> TX["原子发布与版本槽位提交"]
    TX --> PG["PostgreSQL 17.8<br/>StoredDocument / StoredElement / StoredChunk<br/>更新 current_revision_id & pipeline_fingerprint"]
    TX --> MILVUS["Milvus v2.6.20 (atlas_chunks)<br/>Dense HNSW + BM25 sparse_text + structured_metadata"]
    PG & MILVUS --> VERIFY["GlobalKnowledgeVerificationService<br/>Exact-Set 校验 active chunk_id / revision_id<br/>置位 query_cache_invalidation_required 并触发清退"]
    VERIFY --> READY["RuntimeMode.SERVING<br/>SAFE_TO_SERVE (knowledge_verified=true)"]
""",
    "03_rag_query_execution_flow": """flowchart TD
    REQ["UserTurnRequest<br/>session_id · query · QueryFilters (file_name, source_type, sheet_name)"] --> C_LOOKUP["SessionQueryCache.lookup_with_status<br/>atlasrag:query:{session_id}:{runtime_fp}:{req_hash}"]
    C_LOOKUP -->|"Cache HIT (Fence 有效)"| FAST["跳过 RagCore 与 LLM<br/>SSE: ACCEPTED -> FINAL"]
    C_LOOKUP -->|"Cache MISS / BYPASSED"| QC["construct_query (仅首轮执行 1 次)<br/>DeepSeek Query Construction + QueryFilters<br/>产出 base_local_request 与 current_local_request"]
    QC --> SCOPE["local_evidence: Scope & Filter 编译<br/>PublishedRevisionSnapshot + RetrievalFilterCompiler<br/>仅检索已发布 current_revision_id 的 TEXT_CHILD 与 TABLE"]
    SCOPE --> HYBRID["Milvus Dense HNSW (Top-20) + BM25 (Top-20)<br/>RRF 融合 (rrf_k=60; 无重排时 fallback minimum_rrf_score>=0.03)"]
    HYBRID --> RERANK["BAAI/bge-reranker-v2-m3 (cuda:0 FP16) + ParentContextService<br/>Top-20 -> Top-5 · TEXT_PARENT source_anchor=None | TABLE 保留 SourceAnchor"]
    RERANK --> SUFF["DeterministicEvidenceSufficiency (规则路由阈值, 非校准概率)<br/>RERANKER: >=0.5 SUFFICIENT | 0.2<score<0.5 AMBIGUOUS | <=0.2 INSUFFICIENT<br/>RRF Fallback: fusion_score>=0.03 SUFFICIENT, 否则 INSUFFICIENT"]
    SUFF --> ROUTE{"CorrectiveRoutingService (max_retries=1)<br/>route_local_evidence"}
    ROUTE -->|"SUFFICIENT -> ANSWER"| BLD_ANS["build_answer_input<br/>汇总 local_evidence (+ 可选 web_evidence)"]
    ROUTE -->|"RETRY_LOCAL (至多 1 轮 · 不重写 Query)<br/>AMBIGUOUS/INSUFFICIENT -> prepare_retry"| RETRY["prepare_retry 更新 current_local_request<br/>保留 original_query; 若有 file_name 则置 None 软放宽<br/>AMBIGUOUS 恢复 base.original_query -> 返回 local_evidence"]
    RETRY --> SCOPE
    ROUTE -->|"WEB (生产代码保留; Stage 12 Live 验收 DEFERRED)"| WEB_NODE["web_evidence (WebEvidenceRunner)<br/>SearxngSearchProvider -> SafeHttpFetcher -> Sanitized Web Evidence"]
    WEB_NODE --> BLD_ANS
    BLD_ANS --> HAS_EV{"after_answer_input<br/>local_evidence 或 web_evidence 非空?"}
    HAS_EV -->|"Yes"| ANS["answer (DeepSeek Generation + CitationResolver [L*]/[W*])"]
    HAS_EV -->|"No (双路均无可用证据)"| SAFE_FAIL["safe_failure (degraded=True)<br/>固定安全拒答 + citations=()"]
    ANS & SAFE_FAIL --> FINALIZE["finalize_result (RagCoreResult)"]
    FINALIZE --> C_WRITE{"cache_write 条件检查<br/>web_invoked==False & 非降级 & Fence 匹配?"}
    C_WRITE -->|"Yes"| STORE["有界回写 Redis Session Query Cache"]
    C_WRITE -->|"No (Web 参与 / Safe Failure / 降级)"| SKIP["BYPASS (禁止污染缓存)"]
    STORE & SKIP --> OUT["SSE Final Event (FINAL)"]
""",
    "04_runtime_and_application_architecture": """flowchart TB
    LOCK["RuntimeOwnershipLock<br/>~/.local/state/atlasrag/runtime.lock (Linux FLOCK + /proc/<pid>/fdinfo)"] --> COMP["ApplicationComposition.start()<br/>加载离线 Qwen3+BGE · 连接 PG/Milvus/Redis · 校验 pipeline_fingerprint"]
    COMP --> RES["SharedResources & ResourceGuard<br/>GPU 信号量 (gpu_concurrency) 通过单运行时资源治理降低并发资源竞争"]
    RES --> GATE["ApplicationCoordinator & RuntimeGate 状态机<br/>STARTING -> SERVING <-> MAINTENANCE / BLOCKED -> SHUTTING_DOWN<br/>MaintenanceLease 前阻塞准入并等待 active_queries 排空"]
    GATE --> BARRIER["CacheFreshnessBarrier<br/>校验 runtime_metadata.query_cache_invalidation_required<br/>TRUSTED (轮换 QUERY_WRITE_FENCE_KEY) vs BYPASSED"]
    GATE --> SERVER["FastAPI Pure ASGI Server (127.0.0.1 Loopback)<br/>_LocalSecurityMiddleware (Host/Origin/CSRF) + _RequestBodyLimitMiddleware"]
    SERVER --> DATA_PL["数据面 (/api/v1/sessions, /query, /query/stream, /health/*, /status)<br/>Web UI 与 CLI 共享只读查询与 SSE"]
    SERVER --> CTRL_PL["控制面 (/api/v1/control/{sync,recover,operations,shutdown})<br/>严格要求 CLI 0o600 control.token Bearer 鉴权"]
    DATA_PL --> CANCEL["断开与取消监督<br/>AbortController -> _watch_http_disconnect -> DisconnectSignal<br/>InFlightTaskRegistry 等待任务彻底 settled 释放"]
    CTRL_PL --> STOP["atlasrag stop<br/>关闭服务 · 校验 CLEAN_SHUTDOWN 回执 · 释放 runtime.lock"]
""",
    "05_future_mcp_integration_boundary": """flowchart LR
    subgraph Caller["企业调用方 (Enterprise MCP Host)"]
        HOST["企业平台 / MCP Client<br/>传递平台身份令牌 (非自报会话/域参数鉴权)"]
    end

    subgraph Deliverable["[Future Work — 外部服务商 Stage 13 待实现层]"]
        AUTH["1. Trusted Authorization<br/>验签服务端 Principal Grants & Clearance Ceiling"]
        TOOL["2. MCP Tool Adapter (search_domain_docs)<br/>[Proposed Contract] mcp_* 独立会话 · 无外网工具"]
        SCOPE["3. Effective Scope Builder<br/>authorized_domains ∩ requested_domains (Fail-Closed)"]
        CACHE["4. Permission-Aware Evidence Cache<br/>acl_scope_hash + domain_epochs + 单飞/Bypass + 命中复验"]
        REVAL["5. Canonical PG Revalidation & Structured Publication<br/>二次核验 PG 规范 ACL 后发布不可变 Evidence 记录"]
    end

    subgraph Core["复用 AtlasRAG 现有内核 (与 RagCore 回答/Web 链物理隔离)"]
        RT["One Runtime Owner<br/>ApplicationCoordinator · RuntimeGate · ResourceGuard"]
        LOCAL["Strict Local Retrieval (LocalEvidenceRunner 核)<br/>Dense HNSW + BM25 (双路硬前置 ACL 过滤) -> RRF -> BGE"]
        STORAGE["PG 17.8 (ACL 扩展 + Alembic + domain_epochs)<br/>Milvus (新版 ACL Schema 迁移重建) · Redis 8.2.10"]
    end

    subgraph Forbidden["[FORBIDDEN BY ADR-003 SECURITY BOUNDARY]"]
        NO_WEB["X 不经由完整 RagCore Answer/Web 回退链<br/>X 严禁暴露/调用 SearXNG 与外部 HTTP Fetch<br/>X 严禁未授权模型或外网泄露查询与企业分块"]
    end

    HOST --> AUTH --> TOOL --> SCOPE --> LOCAL
    SCOPE <--> CACHE
    LOCAL --> REVAL
    CACHE -. "HIT 前必须经 PG Canonical Revalidation" .-> REVAL
    TOOL --> RT --> LOCAL --> STORAGE
    TOOL -. "绝对物理与契约隔离" .-x NO_WEB
""",
}


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def svg_header(
    width: int,
    height: int,
    title: str,
    subtitle: str,
    badge: str | None = None,
    badge_bg: str = "#0f766e",
) -> str:
    badge_svg = ""
    if badge:
        bw = max(180, len(badge) * 8 + 30)
        bx = width - bw - 36
        badge_svg = (
            f'<rect x="{bx}" y="22" width="{bw}" height="28" rx="14" fill="{badge_bg}"/>'
            f'<text x="{bx + bw / 2}" y="40" text-anchor="middle" fill="#ffffff" font-size="12" font-weight="700">{esc(badge)}</text>'
        )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <defs>
    <style>
      text {{ font-family: {FONT_STACK}; }}
      .mono {{ font-family: {MONO_STACK}; }}
    </style>
    <filter id="shadow" x="-3%" y="-3%" width="106%" height="108%">
      <feDropShadow dx="0" dy="2" stdDeviation="3" flood-color="#0f172a" flood-opacity="0.08"/>
    </filter>
    <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#334155"/>
    </marker>
    <marker id="arrow-teal" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#0f766e"/>
    </marker>
    <marker id="arrow-amber" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#b45309"/>
    </marker>
    <marker id="arrow-red" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M 0 1 L 10 5 L 0 9 z" fill="#b91c1c"/>
    </marker>
  </defs>
  <rect width="{width}" height="{height}" fill="#f8fafc"/>
  <rect x="0" y="0" width="{width}" height="74" fill="#0f172a"/>
  <text x="36" y="34" fill="#ffffff" font-size="20" font-weight="700">{esc(title)}</text>
  <text x="36" y="57" fill="#cbd5e1" font-size="12.5">{esc(subtitle)}</text>
  {badge_svg}
"""


def zone(
    x: int,
    y: int,
    w: int,
    h: int,
    title: str,
    fill: str,
    stroke: str,
    title_color: str,
    dashed: bool = False,
) -> str:
    dash = ' stroke-dasharray="7 5"' if dashed else ""
    return (
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill}" stroke="{stroke}" stroke-width="1.6"{dash}/>'
        f'<text x="{x + 16}" y="{y + 24}" fill="{title_color}" font-size="13.5" font-weight="700">{esc(title)}</text>'
    )


def box(
    x: int,
    y: int,
    w: int,
    h: int,
    title: str,
    lines: list[str],
    fill: str = "#ffffff",
    stroke: str = "#94a3b8",
    title_color: str = "#0f172a",
    header_fill: str | None = None,
    dashed: bool = False,
    font_size: float = 11.4,
) -> str:
    dash = ' stroke-dasharray="6 4"' if dashed else ""
    parts = [
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="9" fill="{fill}" stroke="{stroke}" stroke-width="1.5"{dash} filter="url(#shadow)"/>'
    ]
    if header_fill:
        parts.append(
            f'<path d="M {x + 9} {y} H {x + w - 9} A 9 9 0 0 1 {x + w} {y + 9} V {y + 30} H {x} V {y + 9} A 9 9 0 0 1 {x + 9} {y} Z" fill="{header_fill}"/>'
        )
        parts.append(
            f'<text x="{x + w / 2}" y="{y + 20}" text-anchor="middle" fill="#ffffff" font-size="13" font-weight="700">{esc(title)}</text>'
        )
        start_y = y + 48
    else:
        parts.append(
            f'<text x="{x + w / 2}" y="{y + 23}" text-anchor="middle" fill="{title_color}" font-size="13.5" font-weight="700">{esc(title)}</text>'
        )
        start_y = y + 43
    for i, ln in enumerate(lines):
        parts.append(
            f'<text x="{x + w / 2}" y="{start_y + i * 17}" text-anchor="middle" fill="#334155" font-size="{font_size}">{esc(ln)}</text>'
        )
    return "\n  ".join(parts)


def line_arrow(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    label: str = "",
    color: str = "#334155",
    marker: str = "arrow",
    dashed: bool = False,
    lx: float | None = None,
    ly: float | None = None,
) -> str:
    dash = ' stroke-dasharray="6 4"' if dashed else ""
    out = [
        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" stroke-width="1.8"{dash} marker-end="url(#{marker})"/>'
    ]
    if label:
        tx = (x1 + x2) / 2 if lx is None else lx
        ty = (y1 + y2) / 2 - 6 if ly is None else ly
        bw = len(label) * 7.2 + 18
        out.append(
            f'<rect x="{tx - bw / 2}" y="{ty - 12}" width="{bw}" height="17" rx="4" fill="#f8fafc" fill-opacity="0.94"/>'
        )
        out.append(
            f'<text x="{tx}" y="{ty}" text-anchor="middle" fill="{color}" font-size="11" font-weight="600">{esc(label)}</text>'
        )
    return "\n  ".join(out)


def path_arrow(
    d: str,
    label: str = "",
    color: str = "#334155",
    marker: str = "arrow",
    dashed: bool = False,
    lx: float = 0,
    ly: float = 0,
) -> str:
    dash = ' stroke-dasharray="6 4"' if dashed else ""
    out = [
        f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.8"{dash} marker-end="url(#{marker})"/>'
    ]
    if label:
        bw = len(label) * 7.2 + 18
        out.append(
            f'<rect x="{lx - bw / 2}" y="{ly - 12}" width="{bw}" height="17" rx="4" fill="#f8fafc" fill-opacity="0.94"/>'
        )
        out.append(
            f'<text x="{lx}" y="{ly}" text-anchor="middle" fill="{color}" font-size="11" font-weight="600">{esc(label)}</text>'
        )
    return "\n  ".join(out)


def build_diagram_1() -> str:
    w, h = 1440, 890
    s = [
        svg_header(
            w,
            h,
            "01 · AtlasRAG 系统总体架构 (Overall System Architecture)",
            "v1.0.0 Local-First RAG Topology · One RAG Engine, One Runtime Owner (ADR-001 / ADR-002 / ADR-003)",
            "v1.0.0 Local-First",
        )
    ]
    s.append(
        zone(
            36,
            94,
            1368,
            128,
            "客户端与未来外部集成入口 (Clients & Future Work Boundary)",
            "#eff6ff",
            "#93c5fd",
            "#1e3a8a",
        )
    )
    s.append(
        box(
            60,
            128,
            410,
            80,
            "Web Demo (Same-Origin Static UI)",
            [
                "GET / · /static/app.css · /static/app.js (importlib.resources)",
                "页面内存会话 web_* · Incremental SSE · AbortController",
            ],
            stroke="#2563eb",
            header_fill="#1d4ed8",
        )
    )
    s.append(
        box(
            515,
            128,
            410,
            80,
            "Operational CLI (atlasrag)",
            [
                "serve · ask --stream · health --live/--ready · status --refresh",
                "sync · recover · stop (读取 0o600 control.token 控制面鉴权)",
            ],
            stroke="#0f766e",
            header_fill="#0f766e",
        )
    )
    s.append(
        box(
            970,
            128,
            410,
            80,
            "Future MCP Server [Future Work · Stage 13]",
            [
                "外部服务商待实现 (mcp_* 独立会话 · 虚线隔离边界)",
                "Trusted Auth -> Scope -> Local Retrieval -> Revalidation (无外网)",
            ],
            fill="#fffbeb",
            stroke="#d97706",
            header_fill="#b45309",
            dashed=True,
        )
    )

    s.append(
        zone(
            36,
            242,
            1368,
            132,
            "单进程运行时所有权与安全传输边界 (FastAPI Loopback + ApplicationCoordinator)",
            "#f0fdf4",
            "#86efac",
            "#14532d",
        )
    )
    s.append(
        box(
            60,
            276,
            635,
            84,
            "FastAPI Pure ASGI Security & Transport (127.0.0.1 Loopback)",
            [
                "_LocalSecurityMiddleware: Host / Origin / Referer / X-AtlasRAG-Client (web | cli)",
                "_RequestBodyLimitMiddleware · 数据面 /api/v1/{sessions,query,query/stream,health,status}",
                "控制面 /api/v1/control/{sync,recover,operations,shutdown} 严格要求 Bearer control.token",
            ],
            stroke="#16a34a",
            header_fill="#15803d",
        )
    )
    s.append(
        box(
            745,
            276,
            635,
            84,
            "Runtime Ownership & Lifecycle Control (One Runtime Owner)",
            [
                "RuntimeOwnershipLock (~/.local/state/atlasrag/runtime.lock · FLOCK + /proc UID)",
                "ApplicationCoordinator & RuntimeGate (STARTING / SERVING / MAINTENANCE / BLOCKED)",
                "ResourceGuard (gpu_concurrency) · CacheFreshnessBarrier · InFlightTaskRegistry",
            ],
            stroke="#16a34a",
            header_fill="#15803d",
        )
    )

    s.append(
        zone(
            36,
            394,
            880,
            232,
            "LangGraph 编排与本地混合检索 / CUDA 重排核心",
            "#f8fafc",
            "#cbd5e1",
            "#0f172a",
        )
    )
    s.append(
        box(
            58,
            428,
            260,
            180,
            "LangGraph 1.2.15 编排层",
            [
                "1. retrieval_graph",
                "   cache_lookup -> rag_core",
                "   -> cache_write (本地可信)",
                "2. RagCoreSubgraph",
                "   construct_query(1x) -> local",
                "   RETRY_LOCAL: prepare_retry",
                "   WEB: web_evidence -> answer",
                "3. AnswerSubgraph & SafeFail",
            ],
            stroke="#0f172a",
            header_fill="#334155",
        )
    )
    s.append(
        box(
            344,
            428,
            265,
            180,
            "本地证据检索与融合",
            [
                "PublishedRevisionSnapshot",
                "RetrievalFilterCompiler (闭集白名单)",
                "HybridRetrievalService:",
                "  Dense HNSW Top-20 + BM25 Top-20",
                "  -> RRF 融合 (rrf_k = 60)",
                "ParentContextService:",
                "  TEXT_PARENT (source_anchor=None)",
                "  TABLE 保留 SourceAnchor",
            ],
            stroke="#0284c7",
            header_fill="#0369a1",
        )
    )
    s.append(
        box(
            635,
            428,
            258,
            180,
            "离线 CUDA 模型推理 (cuda:0)",
            [
                "Embedding (Offline Pin):",
                "  Qwen/Qwen3-Embedding-0.6B",
                "  rev 97b0c61 · 1024-dim · L2=1.0",
                "Reranker (Offline Pin):",
                "  BAAI/bge-reranker-v2-m3",
                "  rev 953dc6f · FP16 · Max 8192 tok",
                "阈值: >=0.5 SUFFICIENT / <=0.2 INSUFF",
                "实测 Post-Query VRAM 4,923 MiB",
            ],
            stroke="#0f766e",
            header_fill="#0f766e",
        )
    )

    s.append(
        zone(
            936,
            394,
            468,
            232,
            "外部 LLM 与现行保留 Web 回退边界",
            "#fff7ed",
            "#fdba74",
            "#9a3412",
        )
    )
    s.append(
        box(
            958,
            428,
            424,
            80,
            "DeepSeek API (deepseek-flash · 按需调用)",
            [
                "Query Construction (1x) & Answer Generation (JSON Mode)",
                "Cache HIT 跳过 LLM · Run 3 8/8 请求结算 ($0.001132236)",
            ],
            stroke="#ea580c",
            header_fill="#c2410c",
        )
    )
    s.append(
        box(
            958,
            524,
            424,
            84,
            "Retained Web Fallback [Production Active · Live DEFERRED]",
            [
                "SearxngSearchProvider -> SafeHttpFetcher -> Sanitized Web Evidence",
                "现行生产 Web Demo 保留该分支 · Live 验收已延期 (ADR-003)",
                "未来企业 MCP 将物理切断外网回退，仅走严格本地路径",
            ],
            fill="#fffbeb",
            stroke="#d97706",
            header_fill="#b45309",
            dashed=True,
        )
    )

    s.append(
        zone(
            36,
            642,
            1368,
            198,
            "Docker Compose 持久化与缓存基础设施 (deploy/local/compose.yaml)",
            "#faf5ff",
            "#d8b4fe",
            "#581c87",
        )
    )
    s.append(
        box(
            60,
            680,
            426,
            138,
            "PostgreSQL 17.8 (postgres:17.8-alpine)",
            [
                "规范事实源 (Canonical Source of Truth) · 不使用 pgvector",
                "表结构: documents · elements · chunks · runtime_metadata",
                "保存 document_id / revision_id 槽位与 current_pipeline_fingerprint",
                "支持 TEXT_PARENT 全文存储与 TABLE representation-v2 面包屑",
                "Repositories 禁止自动提交，由 UoW 控制事务边界",
            ],
            stroke="#7e22ce",
            header_fill="#6b21a8",
        )
    )
    s.append(
        box(
            507,
            680,
            426,
            138,
            "Milvus v2.6.20 (+ etcd v3.5.25 + MinIO)",
            [
                "派生索引 Collection: atlas_chunks (enable_dynamic_field=false)",
                "标量字段: chunk_id · document_id · revision_id · file_name · source_type",
                "Vector 字段: dense_vector (HNSW 1024-dim) + sparse_vector (BM25)",
                "structured_metadata (JSON): sheet_name / section_path / provenance",
                "pipeline_fingerprint 变更后触发全量重建与 Exact-Set 核验",
            ],
            stroke="#2563eb",
            header_fill="#1d4ed8",
        )
    )
    s.append(
        box(
            954,
            680,
            426,
            138,
            "Redis 8.2.10 (redis:8.2.10-alpine)",
            [
                "Session Query Cache: atlasrag:query:{sid}:{rt_fp}:{req_hash}",
                "  -> 仅缓存非降级本地可信响应，实现会话隔离与修订一致性",
                "Parent Context Cache: atlasrag:parent:{revision_id}:{parent_id}",
                "写栅栏 QUERY_WRITE_FENCE_KEY + query_cache_invalidation_required",
                "Web 参与或 Safe Failure / 降级结果强制 BYPASS，永不污染缓存",
            ],
            stroke="#dc2626",
            header_fill="#b91c1c",
        )
    )

    s.append(
        '<text x="36" y="868" fill="#64748b" font-size="11.5">Verified against src/atlasrag/{server,runtime,graphs,services,providers,repositories}, deploy/local/compose.yaml, and ADR-003.</text>'
    )

    s.append(line_arrow(265, 208, 265, 276, "HTTP / SSE", "#1d4ed8"))
    s.append(line_arrow(630, 208, 630, 276, "HTTP / Control", "#0f766e"))
    s.append(line_arrow(820, 208, 820, 276, "Single Owner", "#0f766e"))
    s.append(
        line_arrow(
            1175,
            208,
            1175,
            276,
            "Future Stage 13 (Local Only)",
            "#b45309",
            "arrow-amber",
            True,
        )
    )
    s.append(line_arrow(695, 318, 745, 318, "", "#15803d"))
    s.append(line_arrow(188, 360, 188, 428, "Query Lease", "#0f172a"))
    s.append(line_arrow(318, 514, 344, 514, "", "#0369a1"))
    s.append(line_arrow(609, 514, 635, 514, "CUDA", "#0f766e"))
    s.append(line_arrow(893, 468, 958, 468, "HTTPS", "#c2410c"))
    s.append(
        line_arrow(
            893,
            566,
            958,
            566,
            "WEB",
            "#b45309",
            "arrow-amber",
            True,
        )
    )
    s.append(line_arrow(273, 608, 273, 680, "Canonical Read/Write", "#6b21a8"))
    s.append(
        line_arrow(476, 608, 690, 680, "Dense+BM25 Search", "#1d4ed8", lx=545, ly=634)
    )
    s.append(
        line_arrow(764, 608, 1120, 680, "Cache / Fence", "#b91c1c", lx=965, ly=634)
    )
    s.append("</svg>")
    return "\n".join(s)


def build_diagram_2() -> str:
    w, h = 1440, 680
    s = [
        svg_header(
            w,
            h,
            "02 · 文档摄取、representation-v2 构建与知识同步发布流程",
            "Part I Pipeline: Scanning · Parsing · chunker-v7 · representation-v2 · Qwen3 CUDA · PG/Milvus Atomic Publish & Recover",
            "Part I Sync Pipeline",
        )
    ]
    s.append(
        zone(
            36,
            94,
            1368,
            530,
            "同步与离线索引构建流水线 (IndexSyncApplication / DocumentBuild · pipeline_fingerprint 强绑定)",
            "#f8fafc",
            "#cbd5e1",
            "#0f172a",
        )
    )

    s.append(
        box(
            64,
            134,
            230,
            108,
            "1. 知识目录扫描",
            [
                "KnowledgeDirectoryScanner",
                "遍历 knowledge_directory",
                "计算内容 SHA-256 与相对路径",
                "校验单文件大小与编码安全",
            ],
            stroke="#475569",
            header_fill="#334155",
        )
    )
    s.append(
        box(
            334,
            134,
            240,
            108,
            "2. 同步规划与启动对账",
            [
                "SyncPlanner & Reconciliation",
                "比对 PG 槽位与指纹",
                "fp 变化时进入 BLOCKED 模式",
                "atlasrag sync / recover 驱动",
            ],
            stroke="#475569",
            header_fill="#334155",
        )
    )
    s.append(
        box(
            614,
            134,
            250,
            108,
            "3. 多格式解析与归一化",
            [
                ".md / .txt 原生解析器",
                ".docx / .xlsx -> Docling",
                ".pdf -> MinerU (+ Docling 回退)",
                "保留 section_path 与 SourceAnchor",
            ],
            stroke="#0284c7",
            header_fill="#0369a1",
        )
    )
    s.append(
        box(
            904,
            134,
            230,
            108,
            "4. 结构分块 (chunker-v7)",
            [
                "生成三类规范分块:",
                "- TEXT_PARENT (不入向量库)",
                "- TEXT_CHILD (关联 parent_id)",
                "- TABLE (独立结构化分块)",
            ],
            stroke="#0284c7",
            header_fill="#0369a1",
        )
    )
    s.append(
        box(
            1174,
            134,
            204,
            108,
            "5. 表示构造 (v2)",
            [
                "representation-v2:",
                "仅对 TABLE 拼接",
                "' > '.join(section_path)",
                "TEXT_CHILD 保持原文",
            ],
            stroke="#0f766e",
            header_fill="#0f766e",
        )
    )

    s.append(
        box(
            64,
            274,
            620,
            112,
            "representation-v2 工程设计验证 (Controlled CUDA BGE A/B 实证)",
            [
                "为何仅对 TABLE 拼接章节面包屑，保持 TEXT_CHILD 原文不变？",
                "· 在受测表格失效案例 Sub-1 中，原表块在 BGE 重排下仅得 0.218503 (AMBIGUOUS)",
                "· 拼接 section_path 面包屑前缀后跃升至 0.959762 (SUFFICIENT)，提升 +0.741259",
                "· 维持 TEXT_CHILD 原文且 5 组负向对照稳定 < 0.05，验证未引发假阳性膨胀",
            ],
            fill="#f0fdfa",
            stroke="#0f766e",
            title_color="#115e59",
        )
    )

    s.append(
        box(
            720,
            274,
            300,
            112,
            "6. 离线向量编码 (CUDA)",
            [
                "Qwen/Qwen3-Embedding-0.6B",
                "HF_HUB_OFFLINE=1 (cuda:0)",
                "1024-dim · L2 归一化 (norm=1.0)",
                "经 ResourceGuard GPU 信号量调度",
            ],
            stroke="#0f766e",
            header_fill="#0f766e",
        )
    )
    s.append(
        box(
            1056,
            274,
            322,
            112,
            "7. 双写持久化与发布门控",
            [
                "PG 17.8: 写入 elements/chunks 规范表",
                "Milvus atlas_chunks: 写入向量与 BM25 文本",
                "仅全部校验通过后提交 current_revision_id",
                "失败则清理残留构建块并标记 FAILED 阶段",
            ],
            stroke="#6b21a8",
            header_fill="#6b21a8",
        )
    )

    s.append(
        box(
            64,
            424,
            620,
            160,
            "8. 全局一致性核验 (GlobalKnowledgeVerificationService)",
            [
                "· Exact-Set 比对：确认 Milvus active chunk_id 与 PG current_revision_id 100% 集合一致",
                "· 零残留保证：确认旧版本 (如 v1->v2 重建) 与已删除文档向量 0 残留",
                "· 仅在核验通过后置位 serving_safety = SAFE_TO_SERVE",
                "· 更新 RuntimeMetadata.current_pipeline_fingerprint，解除 BLOCKED 状态",
            ],
            fill="#eff6ff",
            stroke="#2563eb",
            header_fill="#1d4ed8",
        )
    )
    s.append(
        box(
            720,
            424,
            658,
            160,
            "9. 缓存失效与服务恢复 (Cache Invalidation & RuntimeMode.SERVING)",
            [
                "· 若索引或配置变更：置位 PG runtime_metadata.query_cache_invalidation_required = true",
                "· CacheFreshnessBarrier 吊销旧 QUERY_WRITE_FENCE_KEY 并清理 Redis 过期 atlasrag:query:*",
                "· 轮换写入新写栅栏后清除数据库标志，Cache 状态恢复 TRUSTED",
                "· RuntimeGate 切换回 SERVING (knowledge_verified = true)，允许接收 Web / CLI 查询",
            ],
            fill="#fef2f2",
            stroke="#dc2626",
            header_fill="#b91c1c",
        )
    )

    s.append(line_arrow(294, 188, 334, 188))
    s.append(line_arrow(574, 188, 614, 188))
    s.append(line_arrow(864, 188, 904, 188))
    s.append(line_arrow(1134, 188, 1174, 188))
    s.append(path_arrow("M 1276 242 V 258 H 870 V 274", "", "#0f766e", "arrow-teal"))
    s.append(line_arrow(1020, 330, 1056, 330))
    s.append(
        path_arrow(
            "M 1217 386 V 404 H 374 V 424", "Revision Ready", "#1d4ed8", lx=780, ly=400
        )
    )
    s.append(line_arrow(684, 504, 720, 504, "Fence Rotate", "#b91c1c", "arrow-red"))
    s.append(
        '<text x="36" y="654" fill="#64748b" font-size="11.5">Verified against src/atlasrag/services/{ingestion,indexing,sync} and test_s12_wpb1_option_b_v1_to_v2_rebuild_and_cache_invalidation.</text>'
    )
    s.append("</svg>")
    return "\n".join(s)


def build_diagram_3() -> str:
    w, h = 1480, 1005
    s = [
        svg_header(
            w,
            h,
            "03 · RAG 检索、重排、确定性路由与完整回答生成流 (Verified RagCore + Web Branch)",
            "Exact Source Semantics: construct_query (1x) -> prepare_retry -> local_evidence (<=1 Retry) | Active WEB Branch (Live DEFERRED) -> Answer / Safe Failure",
            "Part II Query Flow",
        )
    ]
    s.append(
        zone(
            36,
            94,
            1408,
            856,
            "LangGraph retrieval_graph -> RagCoreSubgraph -> AnswerSubgraph 精确执行拓扑",
            "#f8fafc",
            "#cbd5e1",
            "#0f172a",
        )
    )

    # Row 1: Request -> Cache -> Initial Query Construction (1x)
    s.append(
        box(
            76,
            128,
            310,
            92,
            "1. 查询接入 (UserTurnRequest)",
            [
                "session_id (web_* | cli_*) · 原始 query",
                "QueryFilters: file_name / source_type / sheet_name",
                "SSE: ACCEPTED",
            ],
            stroke="#1d4ed8",
            header_fill="#1d4ed8",
        )
    )
    s.append(
        box(
            436,
            128,
            444,
            92,
            "2. Session Query Cache 精确查表",
            [
                "Key: atlasrag:query:{session_id}:{runtime_fp}:{req_hash}",
                "校验 CacheFreshnessBarrier=TRUSTED & Fence 一致性",
                "HIT: 直接返回已校验 FinalResponse (0 LLM 调用)",
            ],
            stroke="#b91c1c",
            header_fill="#b91c1c",
        )
    )
    s.append(
        box(
            932,
            128,
            480,
            92,
            "3. construct_query（仅首轮执行 1 次）",
            [
                "QueryConstructionService (DeepSeek Rewrite)",
                "产出 base_local_request 与 current_local_request",
                "注: 后续本地重试不再回到此节点触发二次改写",
            ],
            stroke="#0f172a",
            header_fill="#334155",
        )
    )

    # Row 2: local_evidence -> Rerank & ParentContext -> Sufficiency
    s.append(
        box(
            76,
            268,
            310,
            126,
            "4. Scope & Milvus 双路检索",
            [
                "PublishedRevisionSnapshot + FilterCompiler",
                "仅检索当前已发布 TEXT_CHILD 与 TABLE",
                "Dense HNSW (Top-20) + BM25 (Top-20)",
                "-> RRF 融合 (rrf_k=60)",
            ],
            stroke="#0284c7",
            header_fill="#0369a1",
        )
    )
    s.append(
        box(
            426,
            268,
            340,
            126,
            "5. 重排与父上下文恢复",
            [
                "BAAI/bge-reranker-v2-m3 (Top-20 -> Top-5)",
                "ParentContextService (Redis Parent Cache):",
                "  TEXT_CHILD -> TEXT_PARENT (source_anchor=None)",
                "  TABLE 保留完整 SourceAnchor 元数据",
            ],
            stroke="#0f766e",
            header_fill="#0f766e",
        )
    )
    s.append(
        box(
            806,
            268,
            606,
            134,
            "6. DeterministicEvidenceSufficiency（规则路由阈值）",
            [
                "· RERANKER 排序分支：score >= 0.50 -> SUFFICIENT",
                "  0.20 < score < 0.50 -> AMBIGUOUS  |  score <= 0.20 -> INSUFFICIENT",
                "· RRF Fallback（无重排打分）：fusion_score >= 0.03 -> SUFFICIENT",
                "· 说明：以上为确定性规则路由阈值，并非校准后的答案正确率概率",
            ],
            fill="#f0fdfa",
            stroke="#0f766e",
            header_fill="#0f766e",
            font_size=10.9,
        )
    )

    # Row 3: Routing Decision & Corrective Retry (prepare_retry) & Retained Web Fallback
    s.append(
        box(
            76,
            482,
            410,
            146,
            "7. CorrectiveRoutingService (route_local_evidence)",
            [
                "· SUFFICIENT -> ANSWER (直达 build_answer_input)",
                "· execution_status==UNAVAILABLE -> 直接 WEB",
                "· max_retries=1（至多 1 轮本地纠错重试）:",
                "  - AMBIGUOUS -> RETRY_LOCAL (清除 file_name 或恢复原词)",
                "  - INSUFFICIENT 且设了 file_name -> RETRY_LOCAL (清除 file_name)",
                "  - 其余不满足变化或耗尽重试 -> WEB",
            ],
            fill="#fffbeb",
            stroke="#d97706",
            header_fill="#b45309",
            font_size=10.9,
        )
    )

    s.append(
        box(
            526,
            482,
            420,
            146,
            "8A. prepare_retry（本地软放宽 · 零再次改写）",
            [
                "严格保留 original_query，不调用 LLM 重写查询！",
                "· 若 current.filters.file_name 非空 -> 置 None（保留",
                "  source_type 与 sheet_name）；attempt_index <= 1",
                "· AMBIGUOUS 时令 retrieval_query = base.original_query",
                "· 更新 current_local_request 后仅返回 local_evidence",
            ],
            fill="#eff6ff",
            stroke="#2563eb",
            header_fill="#1d4ed8",
            font_size=10.9,
        )
    )

    s.append(
        box(
            986,
            482,
            426,
            146,
            "8B. web_evidence（现行生产保留 · Live S12 延期）",
            [
                "WebEvidenceRunner 执行链（代码完好未禁用）:",
                "  SearxngSearchProvider -> SafeHttpFetcher",
                "  -> WebPreparationService (Sanitized Web Evidence)",
                "-> 汇入 build_answer_input",
                "[注: Stage 12 Live 验收 DEFERRED (ADR-003)]",
            ],
            fill="#fff7ed",
            stroke="#ea580c",
            header_fill="#c2410c",
            dashed=True,
            font_size=10.9,
        )
    )

    # Row 4: build_answer_input -> answer / safe_failure -> finalize_result
    s.append(
        box(
            76,
            676,
            380,
            112,
            "9. build_answer_input & after_answer_input",
            [
                "汇总 local_result 与可选 web_result",
                "· 若 local_evidence 与 web_evidence 任一非空 -> answer",
                "· 若双路均无可用证据 -> 转入 safe_failure",
            ],
            stroke="#0f172a",
            header_fill="#334155",
        )
    )

    s.append(
        box(
            496,
            676,
            450,
            112,
            "10A. answer (DeepSeek + CitationResolver)",
            [
                "AnswerRunner (deepseek-flash, JSON Mode)",
                "生成 FinalResponse + 验证 [L*] / [W*] 引用",
                "-> finalize_result",
            ],
            stroke="#15803d",
            header_fill="#15803d",
        )
    )

    s.append(
        box(
            986,
            676,
            426,
            112,
            "10B. safe_failure（无可用证据安全兜底）",
            [
                "degraded=True · citations=()",
                "返回固定兜底文本: Unable to answer from...",
                "-> finalize_result（强制跳过缓存）",
            ],
            fill="#fef2f2",
            stroke="#dc2626",
            header_fill="#b91c1c",
        )
    )

    # Row 5: Cache Write Gate & Final SSE Output
    s.append(
        box(
            76,
            840,
            620,
            92,
            "11. cache_write 严格本地可信门禁",
            [
                "仅当 web_invoked==False、未降级、非 safe_failure 且 Fence 一致时写入 Redis",
                "任何 Web 参与或降级结果强制 BYPASS（防止外部不稳定响应污染缓存）",
            ],
            fill="#fef2f2",
            stroke="#dc2626",
            header_fill="#b91c1c",
        )
    )

    s.append(
        box(
            736,
            840,
            676,
            92,
            "12. 最终 SSE 响应输出与前端安全DOM渲染",
            [
                "10. FINAL: cache_status=HIT|MISS|BYPASSED · 前端零 innerHTML DOM 渲染",
                "保留 page-local 内存会话，独立展示本地 [L*] 与外部 [W*] 引用卡片",
            ],
            fill="#f0fdf4",
            stroke="#16a34a",
            header_fill="#15803d",
        )
    )

    # Clean orthogonal connectors without any box crossing
    s.append(line_arrow(386, 174, 436, 174))
    s.append(line_arrow(880, 174, 932, 174, "MISS", "#b91c1c"))
    s.append(
        path_arrow(
            "M 658 220 V 244 H 54 V 942 H 1074 V 932",
            "Cache HIT Fast-Path (Skip RagCore & LLM)",
            "#b91c1c",
            "arrow-red",
            lx=215,
            ly=238,
        )
    )
    s.append(
        path_arrow(
            "M 1172 220 V 244 H 231 V 268",
            "base & current_local_request",
            "#334155",
            lx=740,
            ly=238,
        )
    )
    s.append(line_arrow(386, 333, 426, 333))
    s.append(line_arrow(766, 333, 806, 333))
    s.append(
        path_arrow(
            "M 1109 402 V 418 H 281 V 482",
            "after_route",
            "#b45309",
            "arrow-amber",
            lx=940,
            ly=414,
        )
    )
    s.append(line_arrow(486, 555, 526, 555, "RETRY_LOCAL", "#1d4ed8"))
    s.append(
        path_arrow(
            "M 736 482 V 458 H 231 V 394",
            "返回 local_evidence (<=1轮, 无二次改写)",
            "#1d4ed8",
            lx=550,
            ly=454,
        )
    )
    s.append(
        path_arrow(
            "M 340 482 V 438 H 1199 V 482",
            "WEB 分支 (耗尽重试 / 不可用)",
            "#c2410c",
            "arrow-amber",
            True,
            lx=1020,
            ly=434,
        )
    )
    s.append(path_arrow("M 281 628 V 676", "ANSWER", "#15803d", "arrow-teal"))
    s.append(
        path_arrow(
            "M 1199 628 V 652 H 266 V 676",
            "web_result",
            "#c2410c",
            "arrow-amber",
            True,
            lx=740,
            ly=646,
        )
    )
    s.append(line_arrow(456, 732, 496, 732, "有证据", "#15803d"))
    s.append(
        path_arrow(
            "M 266 788 V 808 H 1199 V 788",
            "双路均空 -> safe_failure",
            "#b91c1c",
            "arrow-red",
            lx=960,
            ly=804,
        )
    )
    s.append(
        path_arrow(
            "M 721 788 V 818 H 386 V 840", "finalize_result", "#334155", lx=555, ly=813
        )
    )
    s.append(path_arrow("M 1199 788 V 818 H 386 V 840", "", "#b91c1c"))
    s.append(line_arrow(696, 886, 736, 886, "FinalResponse", "#15803d"))

    s.append(
        '<text x="36" y="980" fill="#64748b" font-size="11.5">Verified line-by-line against src/atlasrag/graphs/rag_core/subgraph.py, services/rag_core/routing.py, and services/local_evidence/{profile,sufficiency}.py.</text>'
    )
    s.append("</svg>")
    return "\n".join(s)


def build_diagram_4() -> str:
    w, h = 1440, 780
    s = [
        svg_header(
            w,
            h,
            "04 · 单进程应用运行时与服务控制架构",
            "One RAG Engine, One Runtime Owner · RuntimeOwnershipLock · RuntimeGate · CacheFreshnessBarrier · ASGI Guards & Clean Shutdown",
            "Runtime & Server",
        )
    ]
    s.append(
        zone(
            36,
            94,
            640,
            636,
            "应用运行时所有权与并发控制 (atlasrag/runtime/)",
            "#f0fdf4",
            "#86efac",
            "#14532d",
        )
    )
    s.append(
        zone(
            706,
            94,
            698,
            636,
            "本地 HTTP 应用服务与取消监管 (atlasrag/server/)",
            "#eff6ff",
            "#93c5fd",
            "#1e3a8a",
        )
    )

    s.append(
        box(
            62,
            134,
            588,
            98,
            "RuntimeOwnershipLock (机器级单部署独占锁)",
            [
                "~/.local/state/atlasrag/runtime.lock (Linux FLOCK + /proc/<pid>/fdinfo 校验)",
                "阻止同主机多进程双持单库与本地 CUDA 模型，启动前写入 0o600 server.json / control.token",
            ],
            stroke="#15803d",
            header_fill="#15803d",
        )
    )
    s.append(
        box(
            62,
            254,
            588,
            114,
            "ApplicationComposition & SharedResources",
            [
                "单次启动加载离线 Qwen3 (cuda:0) + BGE-v2-m3 (cuda:0) + MinerU 封装",
                "ResourceGuard (gpu_concurrency 信号量) 通过单运行时资源治理降低并发资源竞争",
                "统一持有 PostgresPool · MilvusIndexProvider · RedisCacheProvider · httpx Clients",
            ],
            stroke="#0f766e",
            header_fill="#0f766e",
        )
    )
    s.append(
        box(
            62,
            390,
            588,
            128,
            "ApplicationCoordinator & RuntimeGate 状态机",
            [
                "状态流转: STARTING -> SERVING <-> MAINTENANCE / BLOCKED -> SHUTTING_DOWN",
                "MaintenanceLease (sync / recover): 获取前阻塞新查询并等待 active_queries == 0 排空",
                "启动对账发现 pipeline_fingerprint 变更或源库异常时自动锁定 BLOCKED，禁止带病服务",
            ],
            stroke="#0f172a",
            header_fill="#334155",
        )
    )
    s.append(
        box(
            62,
            540,
            588,
            156,
            "CacheFreshnessBarrier & InFlightTaskRegistry",
            [
                "· CacheFreshnessBarrier: 依据 PG runtime_metadata 判定 TRUSTED vs BYPASSED",
                "· 失效窗口期内自动吊销与轮换 Redis QUERY_WRITE_FENCE_KEY，杜绝在飞写回脏数据",
                "· InFlightTaskRegistry: 跟踪每个激活查询任务直至连接清理和释放彻底 settled",
            ],
            fill="#ffffff",
            stroke="#0284c7",
            header_fill="#0369a1",
        )
    )

    s.append(
        box(
            734,
            134,
            624,
            112,
            "Pure ASGI Loopback Middleware Stack (无 BaseHTTPMiddleware 缓冲副作用)",
            [
                "外层 _LocalSecurityMiddleware: 强校验 Host (loopback) 与 Origin/Referer 同源边界",
                "内层 _RequestBodyLimitMiddleware: 流式字节上限拦截 (413 PAYLOAD_TOO_LARGE)",
                "关闭 OpenAPI / Swagger UI (docs_url=None, openapi_url=None) 收敛暴露面",
            ],
            stroke="#1d4ed8",
            header_fill="#1d4ed8",
        )
    )
    s.append(
        box(
            734,
            268,
            298,
            132,
            "数据面路由 (/api/v1/*)",
            [
                "GET /, /static/app.{css,js} (strict CSP)",
                "POST/DEL /api/v1/sessions (web_*|cli_*)",
                "POST /api/v1/query & /query/stream (SSE)",
                "GET /api/v1/health/{live,ready}, /status",
                "强制 X-AtlasRAG-Client CSRF 头",
            ],
            stroke="#2563eb",
            header_fill="#1d4ed8",
        )
    )
    s.append(
        box(
            1060,
            268,
            298,
            132,
            "控制面路由 (/api/v1/control/*)",
            [
                "POST /control/sync",
                "POST /control/recover",
                "GET /control/operations/{id}",
                "POST /control/shutdown",
                "严格 Bearer control.token (Web 不可见)",
            ],
            stroke="#b45309",
            header_fill="#b45309",
        )
    )
    s.append(
        box(
            734,
            422,
            624,
            130,
            "浏览器断连检测与资源释放监管 (Sub-7 验证)",
            [
                "· 浏览器点击 Cancel -> AbortController 中断 Fetch ReadableStream",
                "· ASGI 单一消费协程 _watch_http_disconnect 监听 http.disconnect 触发 DisconnectSignal",
                "· 取消异步查询协程并等待 settled 释放 QueryLease 与 GPU 信号量，界面显示诚实状态提示",
            ],
            fill="#fffbeb",
            stroke="#d97706",
            header_fill="#b45309",
        )
    )
    s.append(
        box(
            734,
            574,
            624,
            122,
            "可控停机与 CLEAN_SHUTDOWN 回执验证 (atlasrag stop)",
            [
                "· CLI 发送 POST /control/shutdown -> RuntimeGate 拒绝新请求并排空在飞任务",
                "· 依次关闭 httpx、Redis、Milvus、PG 连接池并释放 runtime.lock",
                "· stop 命令核对 /proc/<pid> 退出与服务端写出的 CLEAN_SHUTDOWN 回执",
            ],
            fill="#f0fdf4",
            stroke="#15803d",
            header_fill="#15803d",
        )
    )

    s.append(line_arrow(356, 232, 356, 254))
    s.append(line_arrow(356, 368, 356, 390))
    s.append(line_arrow(356, 518, 356, 540))
    s.append(line_arrow(883, 246, 883, 268))
    s.append(line_arrow(1209, 246, 1209, 268))
    s.append(line_arrow(650, 444, 734, 334, "QueryLease", "#1d4ed8", lx=692, ly=370))
    s.append(line_arrow(650, 476, 734, 476, "Cancel Settle", "#b45309", "arrow-amber"))
    s.append(
        path_arrow(
            "M 1358 334 H 1388 V 635 H 1358",
            "Shutdown",
            "#15803d",
            "arrow-teal",
            lx=1364,
            ly=485,
        )
    )
    s.append(
        line_arrow(
            734,
            635,
            650,
            495,
            "Drain & Release",
            "#15803d",
            "arrow-teal",
            lx=692,
            ly=568,
        )
    )
    s.append(
        '<text x="36" y="756" fill="#64748b" font-size="11.5">Verified against src/atlasrag/runtime/{ownership,composition,coordinator,gate,cache_freshness,tasks}.py and src/atlasrag/server/{app,auth,service}.py.</text>'
    )
    s.append("</svg>")
    return "\n".join(s)


def build_diagram_5() -> str:
    w, h = 1480, 860
    s = [
        svg_header(
            w,
            h,
            "05 · 未来 MCP 集成与企业安全边界架构 (Stage 13 外部服务商交接蓝图)",
            "Future Work — External Provider Implementation Required · Trusted Auth -> Effective Scope -> Local Retrieval/Cache -> Canonical Revalidation -> Publication",
            "Future Work · ADR-003",
            "#b45309",
        )
    ]
    # Left: Caller
    s.append(
        zone(36, 96, 260, 516, "企业调用方 (MCP Host)", "#eff6ff", "#93c5fd", "#1e3a8a")
    )
    s.append(
        box(
            54,
            146,
            224,
            134,
            "企业 AI 平台 / MCP Client",
            [
                "发起 JSON-RPC 工具调用",
                "携带企业可信身份令牌",
                "注意: 客户端自报 session_id",
                "或域参数绝非鉴权凭据",
            ],
            stroke="#1d4ed8",
            header_fill="#1d4ed8",
        )
    )
    s.append(
        box(
            54,
            316,
            224,
            130,
            "独立会话与接口约束",
            [
                "拟定核心工具 (Proposed):",
                "  search_domain_docs",
                "独立 mcp_* 会话命名空间",
                "与 Web UI (web_*) 彻底解耦",
            ],
            fill="#ffffff",
            stroke="#475569",
            header_fill="#334155",
        )
    )
    s.append(
        box(
            54,
            480,
            224,
            108,
            "结构化本地证据交付",
            [
                "仅返回经二次核验的本地",
                "结构化证据 (doc/rev/chunk)",
                "不泄露无权文档存在与否",
            ],
            fill="#f0fdf4",
            stroke="#15803d",
        )
    )

    # Center: Dashed Future Work External Provider Deliverable
    s.append(
        zone(
            324,
            96,
            592,
            516,
            "Stage 13 外部服务商待实现层 [Future Work · 虚线隔离边界]",
            "#fffbeb",
            "#f59e0b",
            "#92400e",
            dashed=True,
        )
    )
    s.append(
        box(
            348,
            138,
            544,
            88,
            "1. Trusted Caller Authorization (零信任服务端鉴权)",
            [
                "校验企业身份凭据，解析真实 Principal / Groups / Clearance Ceiling",
                "缺省或失效凭据一律 Fail-Closed (DENIED)，严禁回退匿名公开域",
            ],
            stroke="#d97706",
            header_fill="#b45309",
        )
    )
    s.append(
        box(
            348,
            242,
            544,
            102,
            "2. Effective Scope Builder（服务端权限交集 + 前置过滤）",
            [
                "effective_domains = authorized_domains ∩ requested_domains",
                "effective_classification <= caller_clearance；为空则直接 DENIED/EMPTY",
                "将域/密级/Document ACL 下推为 Dense 与 BM25 等价硬前置过滤",
            ],
            stroke="#d97706",
            header_fill="#b45309",
        )
    )
    s.append(
        box(
            348,
            360,
            544,
            114,
            "3. 权限感知证据缓存 (Permission-Aware Evidence Cache)",
            [
                "Key: acl_scope_hash + domain_epochs_digest + runtime_fp + req_hash",
                "PostgreSQL 为 domain_epoch 唯一权威（缺失 epoch 严禁赋默认值，直接 BYPASS）",
                "仅依赖 Redis Epoch 摘要本身不足以防竞态 —— HIT 返回前与写入前均须复验",
            ],
            stroke="#d97706",
            header_fill="#b45309",
            font_size=10.8,
        )
    )
    s.append(
        box(
            348,
            490,
            544,
            102,
            "4. Canonical PG Revalidation & Publication（二次核验发布）",
            [
                "在重排前、父上下文展开前、Cache HIT 返回前与最终发布前复验规范 ACL",
                "禁止使用 Milvus 过期派生标签绕过鉴权；严格区分 OK / EMPTY / DENIED / DEGRADED",
                "不返回或缓存 DENIED / 降级 / 残缺 / 未对账状态的结果",
            ],
            fill="#f0fdf4",
            stroke="#15803d",
            header_fill="#15803d",
            font_size=10.8,
        )
    )

    # Right: Reused Core (Strictly separate from RagCore answer/Web chain)
    s.append(
        zone(
            944,
            96,
            500,
            516,
            "复用 AtlasRAG 本地检索核心与数据迁移底座",
            "#f0fdf4",
            "#86efac",
            "#14532d",
        )
    )
    s.append(
        box(
            968,
            138,
            452,
            98,
            "One Runtime Owner（共用单运行时与 GPU 资源）",
            [
                "共用 ApplicationCoordinator · RuntimeGate · ResourceGuard",
                "维护/停机排空协同生效，不重起第二套 Qwen/BGE 实例",
            ],
            stroke="#15803d",
            header_fill="#15803d",
        )
    )
    s.append(
        box(
            968,
            256,
            452,
            152,
            "授权本地检索执行核（不经过 RagCore 回答/Web 链）",
            [
                "直接复用 LocalEvidenceRunner 底层能力（Dense + BM25 + RRF + BGE）",
                "保持原始查询或显式批准的本地规则变换，禁止 DeepSeek 重写",
                "ParentContextService 维持 TEXT_PARENT source_anchor=None",
                "无托管 LLM 调用需求（search_domain_docs 仅发布已核验证据）",
            ],
            stroke="#0f766e",
            header_fill="#0f766e",
            font_size=10.9,
        )
    )
    s.append(
        box(
            968,
            428,
            452,
            164,
            "服务商须新增并验证的 ACL Schema 与重索引支持",
            [
                "注：现行 recover 尚不支持任意未来 ACL Milvus Schema！",
                "PG 17.8: 新增 ACL/域/密级列 + domain_security_state + Alembic 迁移",
                "Milvus atlas_chunks (dynamic=false): 升级 Schema + 全量重建与 Exact-Set 核验",
                "支持迁移回滚、未分类老文档 Fail-Closed 保护及缓存同步失效",
            ],
            stroke="#6b21a8",
            header_fill="#6b21a8",
            font_size=10.8,
        )
    )

    # Bottom Red Forbidden Zone
    s.append(
        zone(
            36,
            636,
            1408,
            174,
            "ADR-003 强制隔离红线：未来企业 MCP 彻底切断外网搜索、Web 回退与未授权模型调用",
            "#fef2f2",
            "#dc2626",
            "#991b1b",
            dashed=True,
        )
    )
    s.append(
        box(
            64,
            676,
            428,
            114,
            "X 切断完整 RagCore 生成与 Web 回退链",
            [
                "Future MCP 适配器物理独立于 RagCoreSubgraph",
                "的 Answer 生成与 Web 分支；本地 INSUFFICIENT 时",
                "返回显式有界状态，绝对不隐式转入 SearXNG",
            ],
            fill="#ffffff",
            stroke="#dc2626",
            title_color="#b91c1c",
        )
    )
    s.append(
        box(
            526,
            676,
            428,
            114,
            "X 严禁暴露外网工具或外部网页抓取",
            [
                "禁止暴露 search_external_evidence 或任何等效工具",
                "仓库保留的 SearXNG 与 SafeHttpFetcher 仅作历史代码",
                "留存；MCP 进程在网络层应保持 0 次外网请求",
            ],
            fill="#ffffff",
            stroke="#dc2626",
            title_color="#b91c1c",
        )
    )
    s.append(
        box(
            988,
            676,
            428,
            114,
            "X 严禁未授权 LLM 与内部查询外泄",
            [
                "search_domain_docs 检索不依赖外网 DeepSeek 重写",
                "内部查询文本、领域身份、ACL 元数据与规范分块",
                "绝对禁止发往任何未授权公网模型或第三方服务端点",
            ],
            fill="#ffffff",
            stroke="#dc2626",
            title_color="#b91c1c",
        )
    )

    s.append(line_arrow(278, 184, 348, 184, "MCP Request", "#1d4ed8"))
    s.append(line_arrow(620, 226, 620, 242, "", "#b45309", "arrow-amber"))
    s.append(line_arrow(620, 344, 620, 360, "", "#b45309", "arrow-amber"))
    s.append(line_arrow(620, 474, 620, 490, "", "#15803d", "arrow-teal"))
    s.append(
        path_arrow(
            "M 348 541 H 278",
            "Verified Evidence",
            "#15803d",
            "arrow-teal",
            lx=312,
            ly=525,
        )
    )
    s.append(line_arrow(892, 184, 968, 184, "Coordinator", "#15803d", "arrow-teal"))
    s.append(line_arrow(892, 294, 968, 294, "Hard Pre-Filter", "#0f766e", "arrow-teal"))
    s.append(
        line_arrow(892, 534, 968, 510, "Canonical ACL Check", "#6b21a8", lx=930, ly=495)
    )
    s.append(
        path_arrow(
            "M 620 592 V 636",
            "ZERO WEB / ZERO LEAK",
            "#b91c1c",
            "arrow-red",
            True,
            lx=718,
            ly=618,
        )
    )
    s.append(
        '<text x="36" y="838" fill="#64748b" font-size="11.5">Boundary Authority: ADR-003 (Strictly Local-Knowledge-Only) &amp; docs/handover/AtlasRAG_MCP开发技术交接文档.md.</text>'
    )
    s.append("</svg>")
    return "\n".join(s)


SVG_BUILDERS = {
    "01_overall_system_architecture": build_diagram_1,
    "02_ingestion_and_indexing_flow": build_diagram_2,
    "03_rag_query_execution_flow": build_diagram_3,
    "04_runtime_and_application_architecture": build_diagram_4,
    "05_future_mcp_integration_boundary": build_diagram_5,
}


def render_svgs_to_pngs(
    svg_paths: list[Path], *, chromium_bin: str, font_dir: Path | None
) -> None:
    """Rasterize SVGs at 2x scale using local Playwright Chromium when explicitly requested."""
    from playwright.sync_api import sync_playwright  # type: ignore[import-untyped]

    font_face_css = ""
    if font_dir is not None:
        reg = font_dir / "msyh.ttc"
        bold = font_dir / "msyhbd.ttc"
        if reg.is_file():
            font_face_css += f"@font-face {{ font-family: 'Microsoft YaHei'; src: url('{reg.as_uri()}'); font-weight: 400; }}\n"
        if bold.is_file():
            font_face_css += f"@font-face {{ font-family: 'Microsoft YaHei'; src: url('{bold.as_uri()}'); font-weight: 700; }}\n"

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=chromium_bin, headless=True)
        try:
            page = browser.new_page(device_scale_factor=2)
            for svg_path in svg_paths:
                svg_text = svg_path.read_text(encoding="utf-8")
                html_doc = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
{font_face_css}
* {{ margin: 0; padding: 0; box-sizing: border-box; }}
html, body {{ background: #ffffff; width: fit-content; height: fit-content; }}
svg {{ display: block; }}
</style>
</head>
<body>{svg_text}</body>
</html>"""
                tmp_html = svg_path.with_suffix(".render.tmp.html")
                tmp_html.write_text(html_doc, encoding="utf-8")
                try:
                    page.goto(tmp_html.as_uri(), wait_until="load")
                    svg_loc = page.locator("svg").first
                    box_rect = svg_loc.bounding_box()
                    assert box_rect is not None
                    page.set_viewport_size(
                        {
                            "width": int(box_rect["width"]),
                            "height": int(box_rect["height"]),
                        }
                    )
                    png_path = svg_path.with_suffix(".png")
                    svg_loc.screenshot(path=str(png_path))
                    print(
                        f"Rendered {png_path.name} ({int(box_rect['width'])}x{int(box_rect['height'])} @2x)"
                    )
                finally:
                    tmp_html.unlink(missing_ok=True)
        finally:
            browser.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--render-png",
        action="store_true",
        help="Rasterize generated SVGs to 2x PNG using Playwright + Chromium.",
    )
    parser.add_argument(
        "--chromium-bin",
        default="chromium",
        help="Path to Chromium executable used when --render-png is set.",
    )
    parser.add_argument(
        "--font-dir",
        type=Path,
        default=None,
        help="Optional directory containing Microsoft YaHei font files for CJK PNG rendering.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    svg_paths: list[Path] = []
    for name, mmd_content in MMD_FILES.items():
        (OUT_DIR / f"{name}.mmd").write_text(
            mmd_content.strip() + "\n", encoding="utf-8"
        )
        svg_path = OUT_DIR / f"{name}.svg"
        svg_path.write_text(SVG_BUILDERS[name]() + "\n", encoding="utf-8")
        svg_paths.append(svg_path)
    if args.render_png:
        render_svgs_to_pngs(
            svg_paths, chromium_bin=args.chromium_bin, font_dir=args.font_dir
        )


if __name__ == "__main__":
    main()
