"""Zero-paid real CUDA + isolated infrastructure diagnostics for Stage 12 WP-B1 Sub-1."""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import json
import os
from contextlib import aclosing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest
import uvicorn
from pydantic import SecretStr
from redis.asyncio import Redis as AsyncRedis
from stage12.wpb1_runner import (
    _SSE_CAPTURE_INIT_SCRIPT,
    EXPECTED_CHUNK_COUNTS,
    _apply_filters,
    _extract_sse_summary,
    _save_shot,
    _unused_port,
    _verify_canonical_local_citations,
    _verify_canonical_web_citations,
    assert_canonical_local_citation_contract,
    assert_no_unexpected_web_invocation,
    serialize_production_observation,
)
from stage12.wpb_harness import (
    PLACEHOLDER_API_KEY,
    WPB_CORPUS_TOTAL_BYTES,
    WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS,
    WPB_LOCAL_FIRST_PROFILE_ID,
    WPB_LOCAL_FIRST_SUBMISSIONS,
    WPB_REGISTERED_SUBMISSIONS,
    DenyAllDeepSeekTransport,
    PreSendCancellationBarrier,
    materialize_synthetic_corpus,
)

import atlasrag.runtime.ownership as ownership_module
from atlasrag.application.hashing import request_hash
from atlasrag.application.local_evidence import LocalEvidenceRunner
from atlasrag.config.fingerprint import pipeline_fingerprint
from atlasrag.domain.observation import (
    ProductionObservation,
    observation_attempt,
    observation_invocation,
)
from atlasrag.domain.requests import (
    LocalRetrievalRequest,
    QueryFilters,
    UserTurnRequest,
)
from atlasrag.domain.results import FinalResponse
from atlasrag.providers.cache.models import CachedQueryResult
from atlasrag.repositories.postgres.records import IngestionStatus
from atlasrag.repositories.postgres.uow import PostgresUnitOfWork
from atlasrag.runtime.cache_freshness import (
    CacheFreshnessBarrier,
    CacheFreshnessState,
)
from atlasrag.runtime.composition import (
    ApplicationComposition,
    BusinessBundle,
    SharedResources,
)
from atlasrag.runtime.modes import RuntimeMode
from atlasrag.runtime.production import build_default_business
from atlasrag.server.app import create_app
from atlasrag.server.config import ServerConfig
from atlasrag.server.events import InvocationEventBus
from atlasrag.services.local_evidence.fusion import fuse
from atlasrag.services.local_evidence.parent_context import ParentContextService
from atlasrag.services.local_evidence.profile import (
    DeterministicSufficiencyProfile,
    LocalEvidenceProfile,
)
from atlasrag.services.local_evidence.reranking import RerankerService
from atlasrag.services.local_evidence.retrieval import (
    BM25Retriever,
    DenseRetriever,
    HybridRetrievalService,
)
from atlasrag.services.local_evidence.scope import (
    PublishedRevisionSnapshotService,
    RetrievalFilterCompiler,
    RetrievalScopeBuilder,
)
from atlasrag.services.local_evidence.selection import UniqueEvidenceSelector
from atlasrag.services.local_evidence.service import LocalEvidenceServices
from atlasrag.services.local_evidence.sufficiency import (
    DeterministicEvidenceSufficiency,
)
from atlasrag.services.rag_core.boundary import AnswerInputBuilder
from atlasrag.services.rag_core.routing import CorrectiveRoutingService
from integration.stage10_helpers import (
    build_stage10_runtime_config,
    parse_stage10_endpoints,
    stage10_isolation_guard,
    verify_stage10_service_ownership,
)
from scripts.stage10_isolation import parse_env_file

pytestmark = pytest.mark.integration


def _require_wpb1_diagnostic() -> None:
    if os.environ.get("ATLASRAG_WPB1_DIAGNOSTIC") != "1":
        pytest.skip(
            "WP-B1 zero-paid diagnostics run only under ATLASRAG_WPB1_DIAGNOSTIC=1"
        )
    verify_stage10_service_ownership()


def _token_presence(text: str, tokens: tuple[str, ...]) -> dict[str, bool]:
    return {tok: (tok in text) for tok in tokens}


@pytest.mark.asyncio
async def test_s12_wpb1_zero_paid_real_retrieval_and_web_diagnostics(
    postgres_dsn: str,
    milvus_uri: str,
    tmp_path: Path,
) -> None:
    """Reproduce Sub-1 + registered controls & Web route using real CUDA models with 0 LLM calls."""
    _require_wpb1_diagnostic()
    torch = importlib.import_module("torch")
    assert torch.cuda.is_available(), "CUDA required for real WP-B1 reproduction"

    _, (redis_host, redis_port), (milvus_host, milvus_port) = parse_stage10_endpoints()
    env_file = Path(os.environ["ATLASRAG_STAGE10B_ENV_FILE"])
    searxng_url = parse_env_file(env_file)["ATLASRAG_SEARXNG_URL"].rstrip("/")

    knowledge_dir = tmp_path / "kb"
    digests = materialize_synthetic_corpus(knowledge_dir)
    assert len(digests) == 4
    assert (
        sum((knowledge_dir / name).stat().st_size for name in digests)
        == WPB_CORPUS_TOTAL_BYTES
    )

    lock_file = tmp_path / "lock" / "runtime.lock"
    lock_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    orig_lock_fn = ownership_module.canonical_lock_path
    ownership_module.canonical_lock_path = lambda: lock_file

    deny_transport = DenyAllDeepSeekTransport()
    deny_client = httpx.AsyncClient(timeout=30.0, transport=deny_transport)
    captured: dict[str, Any] = {}
    observations: list[dict[str, Any]] = []

    class _DiagnosticObserver:
        def observe(self, obs: ProductionObservation) -> None:
            observations.append(serialize_production_observation(obs))

    diagnostic_observer = _DiagnosticObserver()

    try:
        base_cfg = build_stage10_runtime_config(
            postgres_dsn=postgres_dsn,
            knowledge_directory=knowledge_dir,
            redis_host=redis_host,
            redis_port=redis_port,
            milvus_host=milvus_host,
            milvus_port=milvus_port,
            model_device="cuda",
            part_i_overrides={"representation_version": "representation-v2"},
            maintenance_overrides={"max_document_concurrency": 1},
        )
        cfg = base_cfg.model_copy(
            update={
                "infrastructure": base_cfg.infrastructure.model_copy(
                    update={"searxng_url": searxng_url}
                ),
                "models": base_cfg.models.model_copy(
                    update={
                        "query_model_id": "deepseek-flash",
                        "generation_model_id": "deepseek-flash",
                        "deepseek_api_key": SecretStr(PLACEHOLDER_API_KEY),
                    }
                ),
                "answer": base_cfg.answer.model_copy(
                    update={"web_evidence_strategy": "sanitized-content"}
                ),
            }
        )

        async def _capture_and_build(shared: SharedResources) -> BusinessBundle:
            updated_shared = dataclasses.replace(shared, deepseek_http=deny_client)
            captured["shared"] = updated_shared
            return await build_default_business(updated_shared)

        async with stage10_isolation_guard(
            redis_host=redis_host, redis_port=redis_port, milvus_uri=milvus_uri
        ):
            coordinator = await ApplicationComposition(cfg).start(
                build_business=_capture_and_build,
                observer=diagnostic_observer,
            )
            try:
                sync_res = await coordinator.run_maintenance()
                assert sync_res.serving_safety.value == "SAFE_TO_SERVE", sync_res

                shared: SharedResources = captured["shared"]

                def uow_factory() -> PostgresUnitOfWork:
                    return PostgresUnitOfWork(shared.pool)

                # 1. Dump canonical PG documents and chunks across all 4 docs.
                docs_map: dict[str, dict[str, Any]] = {}
                chunks_by_id: dict[str, dict[str, Any]] = {}
                canonical_chunks: list[dict[str, Any]] = []
                async with uow_factory() as unit:
                    docs = sorted(
                        await unit.documents.list(),
                        key=lambda d: d.relative_source_path,
                    )
                    assert [d.relative_source_path for d in docs] == sorted(
                        digests.keys()
                    )
                    total_chunks = 0
                    for doc in docs:
                        assert doc.ingestion_status is IngestionStatus.READY
                        assert doc.current_revision_id is not None
                        doc_info = {
                            "document_id": doc.document_id,
                            "file_name": doc.file_name,
                            "relative_source_path": doc.relative_source_path,
                            "source_type": doc.source_type.value,
                            "revision_id": doc.current_revision_id,
                        }
                        docs_map[doc.document_id] = doc_info
                        rev_chunks = await unit.chunks.list_for_revision(
                            doc.document_id, doc.current_revision_id
                        )
                        assert (
                            len(rev_chunks)
                            == EXPECTED_CHUNK_COUNTS[doc.relative_source_path]
                        )
                        total_chunks += len(rev_chunks)
                        for ch in rev_chunks:
                            ch_json = ch.model_dump(mode="json")
                            rec = {
                                "chunk_id": ch.chunk_id,
                                "document_id": ch.document_id,
                                "file_name": doc.file_name,
                                "revision_id": ch.revision_id,
                                "chunk_type": ch.chunk_type.value,
                                "parent_id": ch.parent_id,
                                "section_path": list(ch.section_path),
                                "source_anchor": ch_json.get("source_anchor"),
                                "content": ch.content,
                                "metadata": ch_json.get("metadata"),
                                "strategy_metadata": ch_json.get("strategy_metadata"),
                            }
                            chunks_by_id[ch.chunk_id] = rec
                            canonical_chunks.append(rec)
                    assert total_chunks == 13, total_chunks

                # 2. Construct exact production local evidence services & runner.
                local_profile = LocalEvidenceProfile()
                suff_profile = DeterministicSufficiencyProfile()
                routing_svc = CorrectiveRoutingService(max_retries=1)
                answer_builder = AnswerInputBuilder()
                snapshot_svc = PublishedRevisionSnapshotService(uow_factory)
                hybrid_retrieval = HybridRetrievalService(
                    scope_builder=RetrievalScopeBuilder(),
                    snapshot=snapshot_svc,
                    compiler=RetrievalFilterCompiler(),
                    dense=DenseRetriever(
                        embedding=shared.embedding,
                        search=shared.milvus,
                        profile=local_profile,
                    ),
                    bm25=BM25Retriever(
                        search=shared.milvus,
                        profile=local_profile,
                    ),
                )
                assert shared.reranker is not None
                rerank_svc = RerankerService(
                    provider=shared.reranker,
                    profile=local_profile,
                )
                selector = UniqueEvidenceSelector(profile=local_profile)
                parent_ctx = ParentContextService(
                    uow_factory,
                    cache=shared.redis_provider,
                    cache_enabled=cfg.cache.parent_cache_enabled,
                    cache_ttl_seconds=cfg.cache.parent_ttl_seconds,
                )
                suff_svc = DeterministicEvidenceSufficiency(profile=suff_profile)
                local_runner = LocalEvidenceRunner(
                    LocalEvidenceServices(
                        retrieval=hybrid_retrieval,
                        reranker=rerank_svc,
                        selector=selector,
                        parent_context=parent_ctx,
                        sufficiency=suff_svc,
                        profile=local_profile,
                        observer=diagnostic_observer,
                    )
                )

                raw_emb = getattr(shared.embedding, "_provider", shared.embedding)
                raw_rerank = getattr(shared.reranker, "_provider", shared.reranker)
                model_identities = {
                    "embedding_class": type(raw_emb).__name__,
                    "embedding_identity": raw_emb.identity.model_dump(mode="json"),
                    "reranker_class": type(raw_rerank).__name__,
                    "reranker_identity": raw_rerank.identity.model_dump(mode="json"),
                }

                async def _inspect_local_case(
                    *,
                    case_id: str,
                    label: str,
                    original_query: str,
                    retrieval_query: str,
                    filters: dict[str, str] | None,
                    expected_tokens: tuple[str, ...],
                    attempt_index: int = 1,
                ) -> dict[str, Any]:
                    parsed_filters = (
                        QueryFilters.model_validate(filters) if filters else None
                    )
                    req = LocalRetrievalRequest(
                        original_query=original_query,
                        retrieval_query=retrieval_query,
                        filters=parsed_filters,
                    )

                    hybrid = await hybrid_retrieval.retrieve(req)
                    fused_pool = fuse(hybrid.dense, hybrid.bm25, profile=local_profile)
                    reranked_pool = await rerank_svc.rerank(
                        fused_pool, original_query=req.original_query
                    )
                    refs = selector.select(reranked_pool)
                    expanded = await parent_ctx.expand(refs)
                    suff_res = await suff_svc.assess(req, reranked_pool, expanded)
                    route_dec = routing_svc.decide(
                        base=req,
                        current=req,
                        result=suff_res,
                        attempt_index=attempt_index,
                    )
                    ans_in = answer_builder.build(
                        original_query=original_query,
                        local_result=suff_res,
                        web_result=None,
                    )

                    # Also verify real LocalEvidenceRunner + _DiagnosticObserver event capture.
                    obs_start = len(observations)
                    with (
                        observation_invocation(f"diag-{case_id}"),
                        observation_attempt(attempt_index),
                    ):
                        runner_res = await local_runner.run(req)
                    captured_obs = observations[obs_start:]
                    assert runner_res == suff_res

                    def _describe_cand(c: Any, idx: int) -> dict[str, Any]:
                        pg_rec = chunks_by_id.get(c.chunk_id, {})
                        doc_rec = docs_map.get(c.document_id, {})
                        return {
                            "rank": idx,
                            "chunk_id": c.chunk_id,
                            "document_id": c.document_id,
                            "file_name": doc_rec.get("file_name"),
                            "chunk_type": c.chunk_type.value,
                            "parent_id": c.parent_id,
                            "section_path": pg_rec.get("section_path"),
                            "dense_score": c.scores.dense_score,
                            "bm25_score": c.scores.bm25_score,
                            "fusion_score": c.scores.fusion_score,
                            "rerank_score": c.scores.rerank_score,
                            "retrieval_text": c.retrieval_text,
                            "token_presence": _token_presence(
                                c.retrieval_text, expected_tokens
                            ),
                        }

                    dense_rows = [
                        _describe_cand(c, i)
                        for i, c in enumerate(hybrid.dense.candidates, start=1)
                    ]
                    bm25_rows = [
                        _describe_cand(c, i)
                        for i, c in enumerate(hybrid.bm25.candidates, start=1)
                    ]
                    fused_rows = [
                        _describe_cand(c, i)
                        for i, c in enumerate(fused_pool.candidates, start=1)
                    ]
                    reranked_rows = [
                        _describe_cand(c, i)
                        for i, c in enumerate(reranked_pool.candidates, start=1)
                    ]

                    fused_rank_by_id = {r["chunk_id"]: r["rank"] for r in fused_rows}
                    for r in reranked_rows:
                        r["fusion_rank"] = fused_rank_by_id.get(r["chunk_id"])

                    expanded_rows = []
                    for i, ev in enumerate(expanded, start=1):
                        pg_rec = chunks_by_id.get(ev.context_id, {})
                        expanded_rows.append(
                            {
                                "rank": i,
                                "evidence_type": ev.evidence_type.value,
                                "context_id": ev.context_id,
                                "document_id": ev.document_id,
                                "file_name": ev.provenance.file_name,
                                "section_path": list(ev.provenance.section_path),
                                "source_anchor": (
                                    ev.provenance.source_anchor.model_dump(mode="json")
                                    if ev.provenance.source_anchor is not None
                                    else None
                                ),
                                "pg_resolved": bool(pg_rec),
                                "content": ev.content,
                                "token_presence": _token_presence(
                                    ev.content, expected_tokens
                                ),
                            }
                        )

                    # Resolve all observed candidate/selected identities against PG.
                    resolved_obs_identities: dict[str, dict[str, Any]] = {}
                    for obs_ev in captured_obs:
                        for cand in obs_ev.get("candidates", []):
                            cid = cand["identity"]
                            if (
                                cid not in resolved_obs_identities
                                and cid in chunks_by_id
                            ):
                                resolved_obs_identities[cid] = {
                                    "file_name": chunks_by_id[cid]["file_name"],
                                    "chunk_type": chunks_by_id[cid]["chunk_type"],
                                    "section_path": chunks_by_id[cid]["section_path"],
                                }
                        for sid in obs_ev.get("selected_identities", []):
                            if (
                                sid not in resolved_obs_identities
                                and sid in chunks_by_id
                            ):
                                resolved_obs_identities[sid] = {
                                    "file_name": chunks_by_id[sid]["file_name"],
                                    "chunk_type": chunks_by_id[sid]["chunk_type"],
                                    "section_path": chunks_by_id[sid]["section_path"],
                                }

                    return {
                        "case_id": case_id,
                        "label": label,
                        "original_query": original_query,
                        "retrieval_query": retrieval_query,
                        "filters": filters,
                        "attempt_index": attempt_index,
                        "expected_tokens": list(expected_tokens),
                        "applied_thresholds": {
                            "sufficient_rerank_score": suff_profile.sufficient_rerank_score,
                            "ambiguous_rerank_score": suff_profile.ambiguous_rerank_score,
                            "minimum_rrf_score": suff_profile.minimum_rrf_score,
                        },
                        "dense_status": hybrid.dense.status.value,
                        "bm25_status": hybrid.bm25.status.value,
                        "dense_candidates": dense_rows,
                        "bm25_candidates": bm25_rows,
                        "fused_candidates": fused_rows,
                        "reranked_candidates": reranked_rows,
                        "selected_refs": [
                            {
                                "evidence_type": r.evidence_type.value,
                                "context_id": r.context_id,
                                "document_id": r.document_id,
                                "file_name": chunks_by_id.get(r.context_id, {}).get(
                                    "file_name"
                                ),
                            }
                            for r in refs
                        ],
                        "expanded_evidence": expanded_rows,
                        "sufficiency": {
                            "execution_status": suff_res.execution_status.value,
                            "evidence_status": (
                                suff_res.evidence_status.value
                                if suff_res.evidence_status
                                else None
                            ),
                            "selected_context_ids": [
                                item.context_id for item in suff_res.selected_evidence
                            ],
                            "best_available_context_id": (
                                suff_res.best_available_evidence.context_id
                                if suff_res.best_available_evidence is not None
                                else None
                            ),
                        },
                        "routing_decision": {
                            "action": route_dec.action.value,
                            "next_retrieval_query": (
                                route_dec.request.retrieval_query
                                if route_dec.request is not None
                                else None
                            ),
                            "next_filters": (
                                route_dec.request.filters.model_dump(mode="json")
                                if route_dec.request is not None
                                and route_dec.request.filters is not None
                                else None
                            ),
                        },
                        "answer_input": {
                            "local_evidence_status": ans_in.local_evidence_status.value,
                            "local_evidence_count": len(ans_in.local_evidence),
                            "would_enter_safe_failure_without_web": (
                                not ans_in.local_evidence and not ans_in.web_evidence
                            ),
                        },
                        "observed_events": captured_obs,
                        "pg_resolved_identities": resolved_obs_identities,
                    }

                sub1 = WPB_REGISTERED_SUBMISSIONS[0]
                sub2 = WPB_REGISTERED_SUBMISSIONS[1]
                sub6 = WPB_REGISTERED_SUBMISSIONS[5]
                sub7 = WPB_REGISTERED_SUBMISSIONS[6]
                sub8 = WPB_REGISTERED_SUBMISSIONS[7]

                cases: list[dict[str, Any]] = []
                # Section 6 Case A: Sub-1 original query + original filters
                cases.append(
                    await _inspect_local_case(
                        case_id="sub1_attempt1_original",
                        label="Sub-1 Case A (Original Query + Original Filters)",
                        original_query=sub1.query,
                        retrieval_query=sub1.query,
                        filters=sub1.filters,
                        expected_tokens=sub1.expected_substrings,
                        attempt_index=1,
                    )
                )
                # Section 6 Case C: Sub-1 Attempt 2 corrective retry (drop file_name, keep source_type=MD)
                cases.append(
                    await _inspect_local_case(
                        case_id="sub1_attempt2_retry_drop_filename",
                        label="Sub-1 Case C (AMBIGUOUS Corrective Retry: source_type=MD only)",
                        original_query=sub1.query,
                        retrieval_query=sub1.query,
                        filters={"source_type": "MD"},
                        expected_tokens=sub1.expected_substrings,
                        attempt_index=2,
                    )
                )
                # Section 6 Case B diagnostic variants (NOT historical)
                cases.append(
                    await _inspect_local_case(
                        case_id="sub1_diag_variant_keywords",
                        label="[DIAGNOSTIC_VARIANT_NOT_HISTORICAL] Keyword rewrite + Original Filters",
                        original_query=sub1.query,
                        retrieval_query="Helios Gateway telemetry port maintenance window",
                        filters=sub1.filters,
                        expected_tokens=sub1.expected_substrings,
                        attempt_index=1,
                    )
                )
                cases.append(
                    await _inspect_local_case(
                        case_id="sub1_diag_variant_unfiltered",
                        label="[DIAGNOSTIC_VARIANT_NOT_HISTORICAL] Original Query Unfiltered",
                        original_query=sub1.query,
                        retrieval_query=sub1.query,
                        filters=None,
                        expected_tokens=sub1.expected_substrings,
                        attempt_index=1,
                    )
                )
                cases.append(
                    await _inspect_local_case(
                        case_id="sub1_diag_variant_port_only",
                        label="[DIAGNOSTIC_VARIANT_NOT_HISTORICAL] Telemetry port sub-question",
                        original_query="What is the Helios Gateway telemetry port?",
                        retrieval_query="What is the Helios Gateway telemetry port?",
                        filters=sub1.filters,
                        expected_tokens=("9443",),
                        attempt_index=1,
                    )
                )
                cases.append(
                    await _inspect_local_case(
                        case_id="sub1_diag_variant_maint_only",
                        label="[DIAGNOSTIC_VARIANT_NOT_HISTORICAL] Maintenance window sub-question",
                        original_query="What is the Helios Gateway maintenance window?",
                        retrieval_query="What is the Helios Gateway maintenance window?",
                        filters=sub1.filters,
                        expected_tokens=("Sunday 02:00 UTC",),
                        attempt_index=1,
                    )
                )

                # Section 8 Controls (original wording & filters)
                cases.append(
                    await _inspect_local_case(
                        case_id="control_sub2",
                        label="Registered Control Sub-2 (Cross-document Aurora + Helios)",
                        original_query=sub2.query,
                        retrieval_query=sub2.query,
                        filters=sub2.filters,
                        expected_tokens=sub2.expected_substrings,
                        attempt_index=1,
                    )
                )
                cases.append(
                    await _inspect_local_case(
                        case_id="control_sub6_negative",
                        label="Registered Negative Control Sub-6 (RFC 6585 / Web-only)",
                        original_query=sub6.query,
                        retrieval_query=sub6.query,
                        filters=sub6.filters,
                        expected_tokens=sub6.expected_substrings,
                        attempt_index=1,
                    )
                )
                cases.append(
                    await _inspect_local_case(
                        case_id="control_sub7_local_only",
                        label="Registered Control Sub-7 (Borealis local retrieval only)",
                        original_query=sub7.query,
                        retrieval_query=sub7.query,
                        filters=sub7.filters,
                        expected_tokens=("14 days", "BLAKE3-256", "zstd-level-3"),
                        attempt_index=1,
                    )
                )
                cases.append(
                    await _inspect_local_case(
                        case_id="control_sub8",
                        label="Registered Control Sub-8 (Helios Edge Cache)",
                        original_query=sub8.query,
                        retrieval_query=sub8.query,
                        filters=sub8.filters,
                        expected_tokens=sub8.expected_substrings,
                        attempt_index=1,
                    )
                )

                # 3. Amended Local-First Web Demo scope: live SearXNG qualification deferred
                web_diagnostics = {
                    "acceptance_profile": WPB_LOCAL_FIRST_PROFILE_ID,
                    "deferred_submissions": dict(WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS),
                    "live_external_search_executed": False,
                }
                for c in cases:
                    if c["case_id"] != "control_sub6_negative":
                        assert c["sufficiency"]["evidence_status"] == "SUFFICIENT", c
                        assert c["routing_decision"]["action"] == "ANSWER", c

                assert deny_transport.attempted_requests == 0, (
                    f"Expected 0 DeepSeek calls, got {deny_transport.attempted_requests}"
                )

                payload = {
                    "qualified_commit_baseline": "0928c33cfee0a4fc8fdc1baa812c05705460fd0b",
                    "acceptance_profile": WPB_LOCAL_FIRST_PROFILE_ID,
                    "paid_deepseek_admissions": 0,
                    "deny_all_attempted_requests": deny_transport.attempted_requests,
                    "cuda_device_name": str(torch.cuda.get_device_name(0)),
                    "model_identities": model_identities,
                    "canonical_chunks": canonical_chunks,
                    "cases": cases,
                    "web_diagnostics": web_diagnostics,
                }
                out_path = os.environ.get("ATLASRAG_WPB1_DIAGNOSTIC_OUT")
                if out_path:
                    Path(out_path).write_text(
                        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
                    )
                else:
                    (tmp_path / "wpb1_diagnostic.json").write_text(
                        json.dumps(payload, indent=2) + "\n", encoding="utf-8"
                    )
                print(
                    "WPB1_DIAGNOSTIC_SUMMARY="
                    + json.dumps(
                        {
                            "acceptance_profile": WPB_LOCAL_FIRST_PROFILE_ID,
                            "paid_deepseek_admissions": 0,
                            "total_canonical_chunks": len(canonical_chunks),
                            "case_outcomes": [
                                {
                                    "case_id": c["case_id"],
                                    "top_rerank": (
                                        c["reranked_candidates"][0]["rerank_score"]
                                        if c["reranked_candidates"]
                                        else None
                                    ),
                                    "top_chunk_type": (
                                        c["reranked_candidates"][0]["chunk_type"]
                                        if c["reranked_candidates"]
                                        else None
                                    ),
                                    "top_file": (
                                        c["reranked_candidates"][0]["file_name"]
                                        if c["reranked_candidates"]
                                        else None
                                    ),
                                    "status": c["sufficiency"]["evidence_status"],
                                    "routing": c["routing_decision"]["action"],
                                }
                                for c in cases
                            ],
                            "web_diagnostics": web_diagnostics,
                        }
                    )
                )
            finally:
                await coordinator.shutdown()
    finally:
        await deny_client.aclose()
        ownership_module.canonical_lock_path = orig_lock_fn


@pytest.mark.asyncio
async def test_s12_wpb1_option_b_v1_to_v2_rebuild_and_cache_invalidation(
    postgres_dsn: str,
    milvus_uri: str,
    tmp_path: Path,
) -> None:
    """Verify Option B v1->v2 rebuild allocates new revisions, replaces active Milvus set, and invalidates Redis query cache."""
    _require_wpb1_diagnostic()
    torch = importlib.import_module("torch")
    assert torch.cuda.is_available(), "CUDA required"

    _, (redis_host, redis_port), (milvus_host, milvus_port) = parse_stage10_endpoints()
    env_file = Path(os.environ["ATLASRAG_STAGE10B_ENV_FILE"])
    searxng_url = parse_env_file(env_file)["ATLASRAG_SEARXNG_URL"].rstrip("/")

    knowledge_dir = tmp_path / "kb"
    digests = materialize_synthetic_corpus(knowledge_dir)
    assert len(digests) == 4

    lock_file = tmp_path / "lock" / "runtime.lock"
    lock_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    orig_lock_fn = ownership_module.canonical_lock_path
    ownership_module.canonical_lock_path = lambda: lock_file

    deny_transport = DenyAllDeepSeekTransport()
    deny_client = httpx.AsyncClient(timeout=30.0, transport=deny_transport)
    sub1 = WPB_REGISTERED_SUBMISSIONS[0]

    def _make_cfg(rep_ver: str) -> Any:
        base_cfg = build_stage10_runtime_config(
            postgres_dsn=postgres_dsn,
            knowledge_directory=knowledge_dir,
            redis_host=redis_host,
            redis_port=redis_port,
            milvus_host=milvus_host,
            milvus_port=milvus_port,
            model_device="cuda",
            part_i_overrides={"representation_version": rep_ver},
            maintenance_overrides={"max_document_concurrency": 1},
        )
        return base_cfg.model_copy(
            update={
                "infrastructure": base_cfg.infrastructure.model_copy(
                    update={"searxng_url": searxng_url}
                ),
                "models": base_cfg.models.model_copy(
                    update={
                        "query_model_id": "deepseek-flash",
                        "generation_model_id": "deepseek-flash",
                        "deepseek_api_key": SecretStr(PLACEHOLDER_API_KEY),
                    }
                ),
            }
        )

    try:
        async with stage10_isolation_guard(
            redis_host=redis_host, redis_port=redis_port, milvus_uri=milvus_uri
        ):
            # Phase 1: Ingest under representation-v1 and seed a Redis query cache entry.
            cfg_v1 = _make_cfg("representation-v1")
            fp_v1 = pipeline_fingerprint(cfg_v1)
            captured_v1: dict[str, Any] = {}

            async def _build_v1(shared: SharedResources) -> BusinessBundle:
                updated = dataclasses.replace(shared, deepseek_http=deny_client)
                captured_v1["shared"] = updated
                return await build_default_business(updated)

            coord_v1 = await ApplicationComposition(cfg_v1).start(
                build_business=_build_v1
            )
            try:
                res_v1 = await coord_v1.run_maintenance()
                assert res_v1.serving_safety.value == "SAFE_TO_SERVE", res_v1
                shared_v1: SharedResources = captured_v1["shared"]
                async with PostgresUnitOfWork(shared_v1.pool) as unit:
                    docs_v1 = sorted(
                        await unit.documents.list(),
                        key=lambda d: d.relative_source_path,
                    )
                    revs_v1 = {
                        d.relative_source_path: d.current_revision_id for d in docs_v1
                    }
                    assert all(d.current_pipeline_fingerprint == fp_v1 for d in docs_v1)

                # Confirm Sub-1 fails threshold under v1 before Option B.
                sub1_req = LocalRetrievalRequest(
                    original_query=sub1.query,
                    retrieval_query=sub1.query,
                    filters=QueryFilters.model_validate(sub1.filters),
                )
                local_profile = LocalEvidenceProfile()
                assert shared_v1.reranker is not None
                rerank_v1 = RerankerService(
                    provider=shared_v1.reranker,
                    profile=local_profile,
                )
                hybrid_v1 = await HybridRetrievalService(
                    scope_builder=RetrievalScopeBuilder(),
                    snapshot=PublishedRevisionSnapshotService(
                        lambda: PostgresUnitOfWork(shared_v1.pool)
                    ),
                    compiler=RetrievalFilterCompiler(),
                    dense=DenseRetriever(
                        embedding=shared_v1.embedding,
                        search=shared_v1.milvus,
                        profile=local_profile,
                    ),
                    bm25=BM25Retriever(search=shared_v1.milvus, profile=local_profile),
                ).retrieve(sub1_req)
                fused_v1 = fuse(hybrid_v1.dense, hybrid_v1.bm25, profile=local_profile)
                reranked_v1 = await rerank_v1.rerank(
                    fused_v1, original_query=sub1_req.original_query
                )
                top_score_v1 = reranked_v1.candidates[0].scores.rerank_score
                assert top_score_v1 is not None and top_score_v1 < 0.5

                # Seed stale query cache entry in Redis.
                req_turn = UserTurnRequest(
                    session_id="sess-rebuild-test",
                    query=sub1.query,
                    filters=QueryFilters.model_validate(sub1.filters),
                )
                req_h = request_hash(req_turn)
                stale_fence = await shared_v1.redis_provider.ensure_query_write_fence()
                stored_stale = await shared_v1.redis_provider.put_fenced_query(
                    "sess-rebuild-test",
                    fp_v1,
                    req_h,
                    CachedQueryResult(
                        created_at=datetime.now(UTC),
                        final_response=FinalResponse(
                            answer_text="stale-v1", citations=()
                        ),
                    ),
                    ttl_seconds=300,
                    write_fence=stale_fence,
                )
                assert stored_stale is True
                _, cached_v1 = await shared_v1.redis_provider.get_fenced_query(
                    "sess-rebuild-test", fp_v1, req_h
                )
                assert cached_v1 is not None
            finally:
                await coord_v1.shutdown()

            # Phase 2: Switch to representation-v2, rebuild revisions & check Milvus + cache invalidation.
            cfg_v2 = _make_cfg("representation-v2")
            fp_v2 = pipeline_fingerprint(cfg_v2)
            assert fp_v2 != fp_v1
            captured_v2: dict[str, Any] = {}

            async def _build_v2(shared: SharedResources) -> BusinessBundle:
                updated = dataclasses.replace(shared, deepseek_http=deny_client)
                captured_v2["shared"] = updated
                return await build_default_business(updated)

            coord_v2 = await ApplicationComposition(cfg_v2).start(
                build_business=_build_v2
            )
            try:
                mode_before_recover = coord_v2.gate.mode
                assert mode_before_recover is RuntimeMode.BLOCKED
                res_v2 = await coord_v2.recover()
                assert res_v2.serving_safety.value == "SAFE_TO_SERVE", res_v2
                mode_after_recover = coord_v2.gate.mode
                assert mode_after_recover is RuntimeMode.SERVING
                shared_v2: SharedResources = captured_v2["shared"]

                expected_active_ids: set[str] = set()
                revs_v2: dict[str, str] = {}
                async with PostgresUnitOfWork(shared_v2.pool) as unit:
                    docs_v2 = sorted(
                        await unit.documents.list(),
                        key=lambda d: d.relative_source_path,
                    )
                    for doc in docs_v2:
                        assert doc.ingestion_status is IngestionStatus.READY
                        assert doc.current_revision_id is not None
                        assert (
                            doc.current_revision_id != revs_v1[doc.relative_source_path]
                        )
                        assert doc.current_pipeline_fingerprint == fp_v2
                        revs_v2[doc.relative_source_path] = doc.current_revision_id
                        rev_chunks = await unit.chunks.list_for_revision(
                            doc.document_id, doc.current_revision_id
                        )
                        for ch in rev_chunks:
                            if ch.chunk_type.value in {"TEXT_CHILD", "TABLE", "LIST"}:
                                expected_active_ids.add(ch.chunk_id)

                # Verify CacheFreshnessBarrier clears stale query entries & clears flag.
                barrier = CacheFreshnessBarrier(
                    redis=shared_v2.redis_provider,
                    uow_factory=lambda: PostgresUnitOfWork(shared_v2.pool),
                )
                barrier_state = await barrier.enforce()
                assert barrier_state is CacheFreshnessState.TRUSTED
                _, cached_after = await shared_v2.redis_provider.get_fenced_query(
                    "sess-rebuild-test", fp_v1, req_h
                )
                assert cached_after is None
                rcli = AsyncRedis(host=redis_host, port=redis_port, db=0)
                try:
                    remaining_keys = [
                        k async for k in rcli.scan_iter("atlasrag:query:*")
                    ]
                    assert remaining_keys == [], remaining_keys
                finally:
                    await rcli.aclose()
                async with PostgresUnitOfWork(shared_v2.pool) as unit:
                    meta_after = await unit.runtime_metadata.get()
                    assert meta_after.query_cache_invalidation_required is False

                # Verify Milvus active filter & complete index projection match exact v2 set (zero stale v1 rows).
                all_milvus_rows: list[Any] = []
                async with aclosing(
                    shared_v2.milvus.iter_all_projection(batch_size=1_000)
                ) as rows:
                    async for row in rows:
                        all_milvus_rows.append(row)
                assert {r.chunk_id for r in all_milvus_rows} == expected_active_ids
                assert {r.revision_id for r in all_milvus_rows} == set(revs_v2.values())

                sub1_req_v2 = LocalRetrievalRequest(
                    original_query=sub1.query,
                    retrieval_query=sub1.query,
                    filters=QueryFilters.model_validate(sub1.filters),
                )
                snapshot_v2 = await PublishedRevisionSnapshotService(
                    lambda: PostgresUnitOfWork(shared_v2.pool)
                ).load()
                unfiltered_expr = (
                    RetrievalFilterCompiler()
                    .compile(
                        RetrievalScopeBuilder().build(
                            LocalRetrievalRequest(
                                original_query="q", retrieval_query="q", filters=None
                            )
                        ),
                        snapshot_v2,
                    )
                    .expression
                )
                active_bm25 = await shared_v2.milvus.search_bm25(
                    "Helios Aurora Borealis telemetry retention TTL",
                    filter_expression=unfiltered_expr,
                    limit=50,
                )
                assert {h.chunk_id for h in active_bm25}.issubset(expected_active_ids)
                assert len({h.chunk_id for h in active_bm25}) >= 4

                # Verify Sub-1 achieves >= 0.5 SUFFICIENT under Option B.
                local_profile = LocalEvidenceProfile()
                assert shared_v2.reranker is not None
                rerank_v2 = RerankerService(
                    provider=shared_v2.reranker,
                    profile=local_profile,
                )
                hybrid_v2 = await HybridRetrievalService(
                    scope_builder=RetrievalScopeBuilder(),
                    snapshot=PublishedRevisionSnapshotService(
                        lambda: PostgresUnitOfWork(shared_v2.pool)
                    ),
                    compiler=RetrievalFilterCompiler(),
                    dense=DenseRetriever(
                        embedding=shared_v2.embedding,
                        search=shared_v2.milvus,
                        profile=local_profile,
                    ),
                    bm25=BM25Retriever(search=shared_v2.milvus, profile=local_profile),
                ).retrieve(sub1_req_v2)
                fused_v2 = fuse(hybrid_v2.dense, hybrid_v2.bm25, profile=local_profile)
                reranked_v2 = await rerank_v2.rerank(
                    fused_v2, original_query=sub1_req_v2.original_query
                )
                top_score_v2 = reranked_v2.candidates[0].scores.rerank_score
                assert top_score_v2 is not None and top_score_v2 >= 0.5
                expanded_v2 = await ParentContextService(
                    lambda: PostgresUnitOfWork(shared_v2.pool),
                    cache=shared_v2.redis_provider,
                    cache_enabled=True,
                    cache_ttl_seconds=300,
                ).expand(
                    UniqueEvidenceSelector(profile=local_profile).select(reranked_v2)
                )
                suff_v2 = await DeterministicEvidenceSufficiency(
                    profile=DeterministicSufficiencyProfile()
                ).assess(sub1_req_v2, reranked_v2, expanded_v2)
                assert suff_v2.evidence_status is not None
                assert suff_v2.evidence_status.value == "SUFFICIENT"
            finally:
                await coord_v2.shutdown()
            assert deny_transport.attempted_requests == 0
    finally:
        await deny_client.aclose()
        ownership_module.canonical_lock_path = orig_lock_fn


class _EvidenceReadingMockTransport(httpx.AsyncBaseTransport):
    """Test-only DeepSeek MockTransport reading UNTRUSTED_EVIDENCE_DATA_JSON literally."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.deepseek.com", request.url
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "deepseek-flash"
        assert body["thinking"] == {"type": "disabled"}
        user_msg = body["messages"][-1]["content"]

        if "UNTRUSTED_EVIDENCE_DATA_JSON\n" in user_msg:
            raw_json = user_msg.split("UNTRUSTED_EVIDENCE_DATA_JSON\n", 1)[1]
            ev_payload = json.loads(raw_json)
            local_items = ev_payload.get("local_knowledge") or []
            web_items = ev_payload.get("web_search") or []

            parts: list[str] = []
            cites: list[str] = []

            def _add_cite(cid: str) -> None:
                if cid not in cites:
                    cites.append(cid)

            port_cid = next(
                (i["citation_id"] for i in local_items if "9443" in i["content"]),
                None,
            )
            maint_cid = next(
                (
                    i["citation_id"]
                    for i in local_items
                    if "Sunday 02:00 UTC" in i["content"]
                ),
                None,
            )
            aurora_cid = next(
                (i["citation_id"] for i in local_items if "12 seconds" in i["content"]),
                None,
            )
            warmup_cid = next(
                (i["citation_id"] for i in local_items if "18 seconds" in i["content"]),
                None,
            )
            cache_cid = next(
                (
                    i["citation_id"]
                    for i in local_items
                    if "450 seconds" in i["content"] and "256 KiB" in i["content"]
                ),
                None,
            )
            bypass_cid = next(
                (
                    i["citation_id"]
                    for i in local_items
                    if "X-Helios-Bypass: 1" in i["content"]
                ),
                None,
            )
            rfc_web_cid = next(
                (i["citation_id"] for i in web_items if "429" in i["content"]),
                None,
            )

            orig_q = ev_payload.get("original_query", "")
            if "RFC 6585" in orig_q:
                if rfc_web_cid is not None:
                    parts.append(
                        f"RFC 6585 defines HTTP status code 429 for Too Many Requests [{rfc_web_cid}]."
                    )
                    _add_cite(rfc_web_cid)
                else:
                    parts.append("Insufficient verified evidence to answer.")
            elif (
                "Aurora Batch Scheduler" in orig_q
                and aurora_cid is not None
                and warmup_cid is not None
                and port_cid is not None
            ):
                parts.append(
                    f"Aurora Batch Scheduler depends on Helios Gateway port 9443 [{port_cid}], "
                    f"emits heartbeats every 12 seconds [{aurora_cid}], and Helios completes "
                    f"warmup in 18 seconds [{warmup_cid}]."
                )
                _add_cite(port_cid)
                _add_cite(aurora_cid)
                _add_cite(warmup_cid)
            elif (
                "Helios Edge Cache" in orig_q
                and cache_cid is not None
                and bypass_cid is not None
            ):
                parts.append(
                    f"Helios Edge Cache enforces a default TTL of 450 seconds and max object "
                    f"size of 256 KiB [{cache_cid}], with bypass header X-Helios-Bypass: 1 [{bypass_cid}]."
                )
                _add_cite(cache_cid)
                _add_cite(bypass_cid)
            elif (
                "telemetry port" in orig_q
                and port_cid is not None
                and maint_cid is not None
            ):
                parts.append(
                    f"Helios Gateway uses gRPC telemetry port 9443 [{port_cid}] and its "
                    f"maintenance window is Sunday 02:00 UTC [{maint_cid}]."
                )
                _add_cite(port_cid)
                _add_cite(maint_cid)
            else:
                parts.append("Insufficient verified evidence to answer.")

            content = json.dumps(
                {"answer_text": " ".join(parts), "used_citation_ids": cites}
            )
            self.calls.append({"purpose": "GENERATION", "cites": cites})
            return httpx.Response(
                200,
                json={
                    "id": "mock-gen",
                    "model": "deepseek-flash",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": content},
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 80,
                        "completion_tokens": 25,
                        "total_tokens": 105,
                    },
                },
            )

        q_payload = json.loads(user_msg)
        self.calls.append({"purpose": "QUERY_REWRITE", "query": q_payload["query"]})
        content = json.dumps({"retrieval_query": q_payload["query"]})
        return httpx.Response(
            200,
            json={
                "id": "mock-rw",
                "model": "deepseek-flash",
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": content}}
                ],
                "usage": {
                    "prompt_tokens": 30,
                    "completion_tokens": 15,
                    "total_tokens": 45,
                },
            },
        )


@pytest.mark.asyncio
async def test_s12_wpb1_zero_paid_production_chromium_qualification(
    postgres_dsn: str,
    milvus_uri: str,
    tmp_path: Path,
) -> None:
    """Section 9: Zero-paid 7-scenario local-first Chromium E2E with real PG/Milvus/Redis/CUDA."""
    _require_wpb1_diagnostic()
    sync_playwright = importlib.import_module("playwright.sync_api").sync_playwright
    torch = importlib.import_module("torch")
    assert torch.cuda.is_available(), "CUDA required"

    _, (redis_host, redis_port), (milvus_host, milvus_port) = parse_stage10_endpoints()
    env_file = Path(os.environ["ATLASRAG_STAGE10B_ENV_FILE"])
    searxng_url = parse_env_file(env_file)["ATLASRAG_SEARXNG_URL"].rstrip("/")

    knowledge_dir = tmp_path / "kb"
    materialize_synthetic_corpus(knowledge_dir)
    lock_file = tmp_path / "lock" / "runtime.lock"
    lock_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    orig_lock_fn = ownership_module.canonical_lock_path
    ownership_module.canonical_lock_path = lambda: lock_file

    mock_transport = _EvidenceReadingMockTransport()
    barrier = PreSendCancellationBarrier(mock_transport)
    deepseek_client = httpx.AsyncClient(
        timeout=30.0,
        transport=barrier,
        follow_redirects=False,
        trust_env=False,
    )
    event_bus = InvocationEventBus()
    observed_events: list[dict[str, Any]] = []

    class _CapturingObserver:
        def observe(self, event: ProductionObservation) -> None:
            observed_events.append(serialize_production_observation(event))
            event_bus.observe(event)

    capturing_observer = _CapturingObserver()

    try:
        base_cfg = build_stage10_runtime_config(
            postgres_dsn=postgres_dsn,
            knowledge_directory=knowledge_dir,
            redis_host=redis_host,
            redis_port=redis_port,
            milvus_host=milvus_host,
            milvus_port=milvus_port,
            model_device="cuda",
            part_i_overrides={"representation_version": "representation-v2"},
            maintenance_overrides={"max_document_concurrency": 1},
        )
        cfg = base_cfg.model_copy(
            update={
                "infrastructure": base_cfg.infrastructure.model_copy(
                    update={"searxng_url": searxng_url}
                ),
                "models": base_cfg.models.model_copy(
                    update={
                        "query_model_id": "deepseek-flash",
                        "generation_model_id": "deepseek-flash",
                        "deepseek_api_key": SecretStr(PLACEHOLDER_API_KEY),
                    }
                ),
                "answer": base_cfg.answer.model_copy(
                    update={"web_evidence_strategy": "sanitized-content"}
                ),
            }
        )

        async def _mock_business(shared: SharedResources) -> BusinessBundle:
            updated = dataclasses.replace(shared, deepseek_http=deepseek_client)
            return await build_default_business(updated)

        port = _unused_port()
        state_dir = tmp_path / "server_state"
        server_cfg = ServerConfig(
            host="127.0.0.1",
            port=port,
            state_directory=str(state_dir),
            min_manual_refresh_interval_seconds=0.0,
        )

        async with stage10_isolation_guard(
            redis_host=redis_host, redis_port=redis_port, milvus_uri=milvus_uri
        ):
            coordinator = await ApplicationComposition(cfg).start(
                build_business=_mock_business,
                observer=capturing_observer,
            )
            try:
                sync_res = await coordinator.run_maintenance()
                assert sync_res.serving_safety.value == "SAFE_TO_SERVE", sync_res

                app = create_app(
                    runtime_config=cfg,
                    server_config=server_cfg,
                    coordinator=coordinator,
                    event_bus=event_bus,
                )
                uv_config = uvicorn.Config(
                    app,
                    host="127.0.0.1",
                    port=port,
                    log_level="warning",
                )
                uv_server = uvicorn.Server(uv_config)
                setattr(uv_server, "install_signal_handlers", lambda: None)

                async def _serve_loop() -> None:
                    await uv_server.serve()

                server_task = asyncio.create_task(_serve_loop())
                try:
                    base_url = f"http://127.0.0.1:{port}"
                    async with httpx.AsyncClient(
                        base_url=base_url, trust_env=False, timeout=10.0
                    ) as probe:
                        for _ in range(100):
                            if uv_server.started:
                                resp = await probe.get("/api/v1/status")
                                if resp.status_code == 200 and resp.json()["ready"]:
                                    break
                            await asyncio.sleep(0.05)

                    loop = asyncio.get_running_loop()
                    shot_dir_env = os.environ.get(
                        "ATLASRAG_WPB1_CHROMIUM_SHOT_DIR", ""
                    ).strip()
                    shot_dir = (
                        Path(shot_dir_env) if shot_dir_env else (tmp_path / "shots")
                    )

                    def _run_chromium() -> dict[str, Any]:
                        results: dict[str, Any] = {}
                        with sync_playwright() as p:
                            browser = p.chromium.launch(headless=True)
                            context = browser.new_context(
                                viewport={"width": 1280, "height": 900}
                            )
                            context.add_init_script(_SSE_CAPTURE_INIT_SCRIPT)
                            console_errors: list[str] = []
                            try:
                                local_specs = {
                                    spec.submission_id: spec
                                    for spec in WPB_LOCAL_FIRST_SUBMISSIONS
                                }

                                def _attach_page_errors(page: Any) -> None:
                                    page.on(
                                        "pageerror",
                                        lambda exc: console_errors.append(
                                            f"pageerror: {exc}"
                                        ),
                                    )
                                    page.on(
                                        "console",
                                        lambda msg: (
                                            console_errors.append(msg.text)
                                            if msg.type == "error"
                                            else None
                                        ),
                                    )

                                page_a = context.new_page()
                                _attach_page_errors(page_a)
                                page_a.goto(base_url, wait_until="networkidle")
                                page_a.wait_for_function(
                                    "() => document.getElementById('session-id-display').textContent.startsWith('web_') "
                                    "&& document.getElementById('runtime-badge').dataset.state === 'ready'",
                                    timeout=15_000,
                                )
                                session_a = (
                                    page_a.locator("#session-id-display").text_content()
                                    or ""
                                ).strip()
                                assert session_a.startswith("web_")

                                def _run_sub(
                                    page: Any,
                                    submission_id: str,
                                    prev_trace: str | None,
                                ) -> tuple[dict[str, Any], str]:
                                    spec = local_specs[submission_id]
                                    prior_n = len(
                                        page.evaluate(
                                            "() => window.__atlasragSseCaptures || []"
                                        )
                                    )
                                    calls_before = len(mock_transport.calls)
                                    _apply_filters(page, spec.filters)
                                    page.fill("#query-input", spec.query)
                                    page.click("#submit-btn")
                                    page.wait_for_function(
                                        f"() => {{ const t = (document.getElementById('trace-id-display').textContent || '').trim(); "
                                        f"return Boolean(t) && t !== '—' && t !== {json.dumps(prev_trace)} "
                                        "&& ['Completed', 'Failed'].includes(document.getElementById('query-state-badge').dataset.state); }",
                                        timeout=60_000,
                                    )
                                    trace_id = (
                                        page.locator("#trace-id-display").text_content()
                                        or ""
                                    ).strip()
                                    captures = page.evaluate(
                                        "() => window.__atlasragSseCaptures || []"
                                    )
                                    latest_cap = (
                                        dict(captures[-1])
                                        if len(captures) >= prior_n + 1
                                        else None
                                    )
                                    sse = _extract_sse_summary(latest_cap)
                                    ans = (
                                        page.locator("#answer-body").text_content()
                                        or ""
                                    ).strip()
                                    c_stat = (
                                        page.locator(
                                            "#cache-status-display"
                                        ).text_content()
                                        or ""
                                    ).strip()
                                    loc_cites = _verify_canonical_local_citations(
                                        sse["final"]
                                    )
                                    loc_items = [
                                        t.strip()
                                        for t in page.locator(
                                            "#local-citations-list li"
                                        ).all_text_contents()
                                    ]
                                    web_cites = _verify_canonical_web_citations(
                                        sse["final"]
                                    )
                                    shot = _save_shot(
                                        page, shot_dir, spec.submission_id
                                    )
                                    rec: dict[str, Any] = {
                                        "submission_id": spec.submission_id,
                                        "trace_id": trace_id,
                                        "runtime_state": (
                                            page.locator(
                                                "#query-state-badge"
                                            ).get_attribute("data-state")
                                            or ""
                                        ).strip(),
                                        "cache_status": c_stat,
                                        "answer_text": ans,
                                        "mock_calls_delta": len(mock_transport.calls)
                                        - calls_before,
                                        "local_citations": loc_items,
                                        "canonical_local_citations": loc_cites,
                                        "local_citation_files": [
                                            c.get("file_name") for c in loc_cites
                                        ],
                                        "web_citations": web_cites,
                                        "canonical_web_citations": web_cites,
                                        "web_citation_urls": [
                                            c.get("url") for c in web_cites
                                        ],
                                        "raw_sse_summary": sse,
                                        "screenshot": shot,
                                    }
                                    assert_no_unexpected_web_invocation(
                                        rec,
                                        observed_events=observed_events,
                                    )
                                    return rec, trace_id

                                # Sub-1, Sub-2, Sub-3 on Session A
                                r1, t1 = _run_sub(page_a, "Sub-1", None)
                                assert r1["runtime_state"] == "Completed"
                                assert r1["cache_status"] == "MISS"
                                assert (
                                    "9443" in r1["answer_text"]
                                    and "Sunday 02:00 UTC" in r1["answer_text"]
                                )
                                assert_canonical_local_citation_contract(
                                    r1["canonical_local_citations"],
                                    expected_file_name="01_helios_overview.md",
                                    expected_evidence_type="TABLE",
                                    expect_non_null_source_anchor=True,
                                    expected_anchor_heading="Telemetry & Ports",
                                )

                                r2, t2 = _run_sub(page_a, "Sub-2", t1)
                                assert r2["runtime_state"] == "Completed"
                                assert r2["cache_status"] == "MISS"
                                for tok in ("9443", "12 seconds", "18 seconds"):
                                    assert tok in r2["answer_text"], (tok, r2)
                                assert (
                                    "01_helios_overview.md"
                                    in r2["local_citation_files"]
                                )
                                assert_canonical_local_citation_contract(
                                    r2["canonical_local_citations"],
                                    expected_file_name="03_aurora_scheduler_notes.txt",
                                    expected_evidence_type="TEXT_PARENT",
                                    expect_non_null_source_anchor=False,
                                )

                                r3, _t3 = _run_sub(page_a, "Sub-3", t2)
                                assert r3["cache_status"] == "HIT"
                                assert r3["mock_calls_delta"] == 0

                                # Session B (independent context/tab): Sub-4, Sub-5, Sub-7, Sub-8 (Sub-6 deferred)
                                page_b = context.new_page()
                                _attach_page_errors(page_b)
                                page_b.goto(base_url, wait_until="networkidle")
                                page_b.wait_for_function(
                                    "() => document.getElementById('session-id-display').textContent.startsWith('web_') "
                                    "&& document.getElementById('runtime-badge').dataset.state === 'ready'",
                                    timeout=15_000,
                                )
                                r4, t4 = _run_sub(page_b, "Sub-4", None)
                                assert r4["cache_status"] == "MISS"
                                assert (
                                    "9443" in r4["answer_text"]
                                    and "Sunday 02:00 UTC" in r4["answer_text"]
                                )
                                assert_canonical_local_citation_contract(
                                    r4["canonical_local_citations"],
                                    expected_file_name="01_helios_overview.md",
                                    expected_evidence_type="TABLE",
                                    expect_non_null_source_anchor=True,
                                    expected_anchor_heading="Telemetry & Ports",
                                )

                                r5, t5 = _run_sub(page_b, "Sub-5", t4)
                                assert r5["cache_status"] == "HIT"
                                assert r5["mock_calls_delta"] == 0

                                # Sub-7: Browser cancellation at PreSendCancellationBarrier
                                spec7 = local_specs["Sub-7"]
                                prior_n_7 = len(
                                    page_b.evaluate(
                                        "() => window.__atlasragSseCaptures || []"
                                    )
                                )
                                fut_arm = asyncio.run_coroutine_threadsafe(
                                    asyncio.sleep(0), loop
                                )
                                fut_arm.result(timeout=5.0)
                                loop.call_soon_threadsafe(barrier.arm_next_request)
                                _apply_filters(page_b, spec7.filters)
                                page_b.fill("#query-input", spec7.query)
                                calls_before_7 = len(mock_transport.calls)
                                page_b.click("#submit-btn")
                                page_b.wait_for_function(
                                    f"() => {{ const t = (document.getElementById('trace-id-display').textContent || '').trim(); "
                                    f"return Boolean(t) && t !== '—' && t !== {json.dumps(t5)} "
                                    "&& document.getElementById('query-state-badge').dataset.state === 'Query in progress'; }",
                                    timeout=30_000,
                                )
                                asyncio.run_coroutine_threadsafe(
                                    barrier.arrived.wait(), loop
                                ).result(timeout=15.0)
                                t7 = (
                                    page_b.locator("#trace-id-display").text_content()
                                    or ""
                                ).strip()
                                page_b.click("#cancel-btn")
                                page_b.wait_for_function(
                                    "() => document.getElementById('query-state-badge').dataset.state === 'Cancelled'",
                                    timeout=10_000,
                                )
                                captures_7 = page_b.evaluate(
                                    "() => window.__atlasragSseCaptures || []"
                                )
                                latest_cap_7 = (
                                    dict(captures_7[-1])
                                    if len(captures_7) >= prior_n_7 + 1
                                    else None
                                )
                                sse_7 = _extract_sse_summary(latest_cap_7)
                                shot7 = _save_shot(page_b, shot_dir, "Sub-7")
                                r7: dict[str, Any] = {
                                    "submission_id": "Sub-7",
                                    "trace_id": t7,
                                    "runtime_state": (
                                        page_b.locator(
                                            "#query-state-badge"
                                        ).get_attribute("data-state")
                                        or ""
                                    ).strip(),
                                    "mock_calls_delta": len(mock_transport.calls)
                                    - calls_before_7,
                                    "barrier_entered": barrier.entered_count,
                                    "barrier_cancelled": barrier.cancelled_count,
                                    "raw_sse_summary": sse_7,
                                    "screenshot": shot7,
                                }
                                assert r7["runtime_state"] == "Cancelled"
                                assert r7["mock_calls_delta"] == 0
                                assert barrier.entered_count == 1
                                assert barrier.cancelled_count == 1
                                assert_no_unexpected_web_invocation(
                                    r7,
                                    observed_events=observed_events,
                                )

                                # Sub-8: Recovery after Sub-7 cancel
                                r8, t8 = _run_sub(page_b, "Sub-8", t7)
                                assert r8["runtime_state"] == "Completed"
                                assert r8["cache_status"] == "MISS"
                                for tok in (
                                    "450 seconds",
                                    "256 KiB",
                                    "X-Helios-Bypass: 1",
                                ):
                                    assert tok in r8["answer_text"], (tok, r8)
                                assert_canonical_local_citation_contract(
                                    r8["canonical_local_citations"],
                                    expected_file_name="02_helios_cache_policy.md",
                                    expected_evidence_type="TEXT_PARENT",
                                    expect_non_null_source_anchor=False,
                                )
                                for item_text in r8["local_citations"]:
                                    if "02_helios_cache_policy.md" in item_text:
                                        assert all(
                                            marker not in item_text
                                            for marker in (
                                                "Page ",
                                                "Heading:",
                                                " 页",
                                                "标题:",
                                            )
                                        ), item_text
                                sub8_events = [
                                    ev
                                    for ev in observed_events
                                    if ev.get("invocation_id") == t8
                                ]
                                assert any(
                                    ev.get("stage") == "ANSWER"
                                    and ev.get("status") == "SUCCESS"
                                    for ev in sub8_events
                                ), sub8_events

                                assert len(mock_transport.calls) == 8, (
                                    mock_transport.calls
                                )
                                assert console_errors == [], console_errors
                                results = {
                                    "acceptance_profile": WPB_LOCAL_FIRST_PROFILE_ID,
                                    "deferred_submissions": dict(
                                        WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS
                                    ),
                                    "total_mock_deepseek_calls": len(
                                        mock_transport.calls
                                    ),
                                    "submissions": [r1, r2, r3, r4, r5, r7, r8],
                                    "console_errors": console_errors,
                                }
                                return results
                            finally:
                                context.close()
                                browser.close()

                    chromium_res = await anyio.to_thread.run_sync(_run_chromium)
                    out_file = os.environ.get("ATLASRAG_WPB1_CHROMIUM_OUT", "").strip()
                    if out_file:
                        Path(out_file).write_text(
                            json.dumps(chromium_res, indent=2) + "\n",
                            encoding="utf-8",
                        )
                finally:
                    uv_server.should_exit = True
                    await server_task
            finally:
                await coordinator.shutdown()
    finally:
        await deepseek_client.aclose()
        ownership_module.canonical_lock_path = orig_lock_fn
