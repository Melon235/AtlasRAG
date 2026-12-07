"""Stage 13 M2 tests: PG ACL migration, Milvus schema-v2-acl, and dual-path pre-filter."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from contextlib import aclosing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from providers.test_milvus_provider import FakeMilvusClient, FakeQueryIterator, provider
from psycopg.pq import TransactionStatus
from pydantic import SecretStr, ValidationError

from atlasrag.config.fingerprint import pipeline_fingerprint
from atlasrag.config.models import (
    AnswerConfig,
    CacheConfig,
    InfrastructureConfig,
    MaintenanceConfig,
    ModelConfig,
    ObservabilityConfig,
    PartIConfig,
    RetrievalConfig,
    RuntimeConfig,
)
from atlasrag.domain.enums import (
    ClassificationLevel,
    RetrievalBranch,
    RetrievalChunkType,
    SourceType,
)
from atlasrag.domain.errors import CanonicalDataError, InvariantViolationError
from atlasrag.domain.indexing.models import (
    EmbeddingModelIdentity,
    RepresentationProfileV2,
)
from atlasrag.domain.ingestion.chunks import RetrievalRole
from atlasrag.domain.ingestion.document import (
    DocumentContainer,
    DocumentMetadata,
    ParseInfo,
)
from atlasrag.domain.ingestion.enums import ElementType, ParseOutcome, ParseReliability
from atlasrag.domain.ingestion.source import (
    CanonicalSource,
    derive_document_id,
    derive_revision_id,
)
from atlasrag.domain.requests import (
    LocalRetrievalRequest,
    QueryFilters,
    ResolvedRetrievalScope,
)
from atlasrag.providers.embedding.qwen import (
    QWEN_DIMENSION,
    QWEN_MODEL_ID,
    QWEN_REVISION,
)
from atlasrag.providers.index.milvus import MilvusIndexProvider, _record_payload
from atlasrag.providers.index.models import MilvusSearchHit
from atlasrag.providers.index.projection import PROJECTION_FIELDS
from atlasrag.providers.index.schema import (
    MILVUS_SCHEMA_VERSION_V1,
    MILVUS_SCHEMA_VERSION_V2_ACL,
    build_collection_schema,
)
from atlasrag.providers.reranker.bge import (
    BGE_RERANKER_MODEL_ID,
    BGE_RERANKER_REVISION,
)
from atlasrag.repositories.postgres.records import (
    DomainSecurityState,
    IngestionStatus,
    StoredDocument,
)
from atlasrag.repositories.postgres.uow import PostgresUnitOfWork
from atlasrag.runtime.composition import validate_runtime_composition_config
from atlasrag.services.indexing.records import (
    build_expected_projection,
    build_retrieval_record,
    map_retrieval_record_to_milvus,
)
from atlasrag.services.indexing.representation import RepresentationBuilder
from atlasrag.services.ingestion.chunking import (
    DEFAULT_CHUNKER_BEHAVIOR_VERSION,
    build_chunks,
)
from atlasrag.services.ingestion.identity import build_element
from atlasrag.services.local_evidence.profile import LocalEvidenceProfile
from atlasrag.services.local_evidence.retrieval import (
    BM25Retriever,
    DenseRetriever,
    HybridRetrievalService,
)
from atlasrag.services.local_evidence.scope import (
    PublishedRevision,
    PublishedRevisionSet,
    PublishedRevisionSnapshotService,
    RetrievalFilterCompiler,
    RetrievalScopeBuilder,
)

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 3, tzinfo=UTC)
_PIPELINE_FP = "a" * 64


def _run_alembic_offline(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT,
        env={
            **os.environ,
            "ATLASRAG_POSTGRES_DSN": (
                "postgresql://offline:p%25ss@127.0.0.1:1/never_connect"
            ),
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_alembic_stage13_acl_migration_compiles_upgrade_and_downgrade_offline() -> None:
    upgrade_res = _run_alembic_offline(
        "upgrade", "20260928_0001:20261203_0002", "--sql"
    )
    assert upgrade_res.returncode == 0, upgrade_res.stderr + upgrade_res.stdout
    upgrade_sql = re.sub(r"\s+", " ", upgrade_res.stdout).strip()

    assert "ALTER TABLE documents" in upgrade_sql
    assert (
        "ADD COLUMN domain_id VARCHAR(64) NOT NULL DEFAULT 'default_restricted'"
        in upgrade_sql
    )
    assert "ADD COLUMN classification_rank SMALLINT NOT NULL DEFAULT 3" in upgrade_sql
    assert "ADD COLUMN acl_principals JSONB NOT NULL DEFAULT '[]'::jsonb" in upgrade_sql
    assert "ck_documents_domain_id_format" in upgrade_sql
    assert "ck_documents_classification_rank_range" in upgrade_sql
    assert "ck_documents_acl_principals_array" in upgrade_sql
    assert (
        "CREATE INDEX ix_documents_domain_classification ON documents (domain_id, classification_rank)"
        in upgrade_sql
    )
    assert "CREATE TABLE domain_security_state" in upgrade_sql
    assert "domain_epoch BIGINT NOT NULL DEFAULT 1" in upgrade_sql
    assert "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()" in upgrade_sql
    assert "UPDATE alembic_version SET version_num='20261203_0002'" in upgrade_sql

    downgrade_res = _run_alembic_offline(
        "downgrade", "20261203_0002:20260928_0001", "--sql"
    )
    assert downgrade_res.returncode == 0, downgrade_res.stderr + downgrade_res.stdout
    downgrade_sql = re.sub(r"\s+", " ", downgrade_res.stdout).strip()
    assert "DROP TABLE IF EXISTS domain_security_state" in downgrade_sql
    assert "DROP INDEX IF EXISTS ix_documents_domain_classification" in downgrade_sql
    assert "DROP COLUMN IF EXISTS domain_id" in downgrade_sql
    assert "DROP COLUMN IF EXISTS classification_rank" in downgrade_sql
    assert "DROP COLUMN IF EXISTS acl_principals" in downgrade_sql


class _FakeCursor:
    def __init__(self, rows: list[dict[str, Any]], rowcount: int) -> None:
        self._rows = rows
        self.rowcount = rowcount

    async def fetchall(self) -> list[dict[str, Any]]:
        return list(self._rows)

    async def fetchone(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _FakeInfo:
    transaction_status = TransactionStatus.INTRANS


class _FakeConnection:
    def __init__(self) -> None:
        self.info = _FakeInfo()
        self.queries: list[tuple[str, tuple[object, ...] | None]] = []
        self.queued_results: list[tuple[list[dict[str, Any]], int]] = []
        self.commits = 0
        self.rollbacks = 0

    def queue(self, rows: list[dict[str, Any]], *, rowcount: int | None = None) -> None:
        self.queued_results.append((rows, len(rows) if rowcount is None else rowcount))

    async def execute(
        self, query: str, params: tuple[object, ...] | None = None
    ) -> _FakeCursor:
        self.queries.append((re.sub(r"\s+", " ", query).strip(), params))
        if self.queued_results:
            rows, count = self.queued_results.pop(0)
            return _FakeCursor(rows, count)
        return _FakeCursor([], 0)

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def close(self) -> None:
        return None


class _FakePool:
    def __init__(self, connection: _FakeConnection) -> None:
        self._connection = connection

    async def getconn(self) -> _FakeConnection:
        return self._connection

    async def putconn(self, connection: _FakeConnection) -> None:
        assert connection is self._connection


@pytest.mark.asyncio
async def test_postgres_acl_defaults_and_domain_epoch_uow_without_autocommit() -> None:
    # Existing documents without explicit ACL default strictly to default_restricted / rank 3.
    doc_id = derive_document_id("legacy/report.pdf")
    legacy_doc = StoredDocument(
        document_id=doc_id,
        file_name="report.pdf",
        relative_source_path="legacy/report.pdf",
        source_type=SourceType.PDF,
        observed_content_hash="d" * 64,
        ingestion_status=IngestionStatus.RECEIVED,
        created_at=NOW,
        updated_at=NOW,
    )
    assert legacy_doc.domain_id == "default_restricted"
    assert (
        legacy_doc.classification_rank
        == ClassificationLevel.RESTRICTED.classification_rank()
        == 3
    )
    assert legacy_doc.acl_principals == ()

    conn = _FakeConnection()
    pool = _FakePool(conn)
    async with PostgresUnitOfWork(cast(Any, pool)) as uow:
        # Missing domain is NOT defaulted to 0 or 1.
        conn.queue(
            [
                {
                    "domain_id": "domain_a",
                    "min_token_iat": 0,
                    "domain_epoch": 4,
                    "updated_at": NOW,
                }
            ]
        )
        epochs = await uow.domain_security.get_epochs(
            ["domain_a", "domain_missing"], for_share=True
        )
        assert epochs == {"domain_a": 4}
        assert "FOR SHARE" in conn.queries[-1][0]
        assert conn.commits == 0

        # Atomic bump across two domains (cross-domain move) in one transaction.
        conn.queue(
            [
                {
                    "domain_id": "domain_a",
                    "min_token_iat": 0,
                    "domain_epoch": 5,
                    "updated_at": NOW,
                },
                {
                    "domain_id": "domain_b",
                    "min_token_iat": 0,
                    "domain_epoch": 2,
                    "updated_at": NOW,
                },
            ]
        )
        bumped = await uow.domain_security.bump_epochs(["domain_b", "domain_a"])
        assert bumped == {"domain_a": 5, "domain_b": 2}
        assert conn.queries[-1][1] == (["domain_a", "domain_b"],)
        assert conn.commits == 0

        # Missing domain during bump_epochs fails closed with CanonicalDataError.
        conn.queue(
            [
                {
                    "domain_id": "domain_a",
                    "min_token_iat": 0,
                    "domain_epoch": 6,
                    "updated_at": NOW,
                }
            ]
        )
        with pytest.raises(CanonicalDataError):
            await uow.domain_security.bump_epochs(["domain_a", "domain_missing"])

    # Rolled back because commit() was not called after error.
    assert conn.commits == 0
    assert conn.rollbacks == 1

    # Explicit UoW commit succeeds and updates security metadata without repo auto-commit.
    conn2 = _FakeConnection()
    pool2 = _FakePool(conn2)
    updated_row = {
        **legacy_doc.model_dump(mode="python"),
        "domain_id": "finance",
        "classification_rank": ClassificationLevel.CONFIDENTIAL.classification_rank(),
        "acl_principals": ["role-fin", "user-1"],
    }
    conn2.queue([updated_row])
    async with PostgresUnitOfWork(cast(Any, pool2)) as uow2:
        updated = await uow2.documents.update_security_metadata(
            doc_id,
            domain_id="finance",
            classification_rank=ClassificationLevel.CONFIDENTIAL.classification_rank(),
            acl_principals=["user-1", "role-fin", "user-1"],
            updated_at=NOW,
        )
        assert updated.domain_id == "finance"
        assert updated.classification_rank == 2
        assert updated.acl_principals == ("role-fin", "user-1")
        assert conn2.commits == 0
        await uow2.commit()
    assert conn2.commits == 1

    state = DomainSecurityState(
        domain_id="finance", domain_epoch=1, min_token_iat=0, updated_at=NOW
    )
    assert state.domain_epoch == 1


def _sample_runtime_config(*, milvus_schema_version: str) -> RuntimeConfig:
    return RuntimeConfig(
        infrastructure=InfrastructureConfig(
            knowledge_directory="/srv/atlasrag/knowledge",
            postgres_host="postgres",
            postgres_port=5432,
            postgres_database="atlasrag",
            postgres_user="atlasrag",
            postgres_password=SecretStr("postgres-secret"),
            redis_host="redis",
            redis_port=6379,
            milvus_host="milvus",
            milvus_port=19530,
            searxng_url="http://searxng:8080",
        ),
        models=ModelConfig(
            embedding_model_id=QWEN_MODEL_ID,
            embedding_model_revision=QWEN_REVISION,
            embedding_tokenizer_id=QWEN_MODEL_ID,
            embedding_tokenizer_revision=QWEN_REVISION,
            reranker_model_id=BGE_RERANKER_MODEL_ID,
            reranker_model_revision=BGE_RERANKER_REVISION,
            query_model_id="deepseek-query",
            query_model_revision="query-r1",
            generation_model_id="deepseek-generation",
            generation_model_revision="generation-r1",
            deepseek_api_key=SecretStr("deepseek-secret"),
            model_device="cpu",
        ),
        part_i=PartIConfig(
            loader_behavior_version="loader-v1",
            parser_behavior_version="parser-v1",
            chunker_behavior_version=DEFAULT_CHUNKER_BEHAVIOR_VERSION,
            representation_version="representation-v2",
            embedding_dimension=QWEN_DIMENSION,
            bm25_analyzer="standard",
            milvus_schema_version=milvus_schema_version,
            milvus_index_version="index-v1",
        ),
        retrieval=RetrievalConfig(
            query_construction_version="query-construction-v1",
            retrieval_semantics_version="retrieval-v1",
            sufficiency_strategy="evidence-coverage",
            sufficiency_version="sufficiency-v1",
            reranker_strategy="cross-encoder",
        ),
        answer=AnswerConfig(
            generation_prompt_version="generation-v1",
            web_evidence_strategy="sanitized-content",
            compression_strategy="lossless-v1",
            citation_policy_version="citation-v1",
            output_policy_version="output-v1",
        ),
        cache=CacheConfig(
            query_cache_enabled=True,
            parent_cache_enabled=True,
            query_ttl_seconds=600,
            parent_ttl_seconds=3600,
        ),
        maintenance=MaintenanceConfig(
            max_document_concurrency=2,
            drain_timeout_seconds=30.0,
            shutdown_timeout_seconds=10.0,
        ),
        observability=ObservabilityConfig(
            trace_sample_rate=0.25,
            log_level="INFO",
            log_directory="/var/log/atlasrag",
            log_queries=False,
        ),
    )


@pytest.mark.asyncio
async def test_milvus_schema_v2_acl_projection_and_fingerprint_alignment() -> None:
    schema = build_collection_schema(1024).to_dict()
    assert schema["enable_dynamic_field"] is False
    fields_by_name = {f["name"]: f for f in schema["fields"]}
    assert fields_by_name["domain_id"]["params"]["max_length"] == 64
    assert "classification_rank" in fields_by_name

    # Fingerprint & runtime composition support schema-v2-acl cleanly.
    v1_cfg = _sample_runtime_config(milvus_schema_version=MILVUS_SCHEMA_VERSION_V1)
    v2_acl_cfg = _sample_runtime_config(
        milvus_schema_version=MILVUS_SCHEMA_VERSION_V2_ACL
    )
    validate_runtime_composition_config(v1_cfg)
    validate_runtime_composition_config(v2_acl_cfg)
    assert pipeline_fingerprint(v1_cfg) != pipeline_fingerprint(v2_acl_cfg)

    # Indexing -> Milvus payload -> iter_all_projection preserves domain_id & classification_rank.
    rel_path = "finance/q4.md"
    doc_id = derive_document_id(rel_path)
    rev_id = derive_revision_id(doc_id, "e" * 64, _PIPELINE_FP)
    source = CanonicalSource(
        file_name="q4.md",
        relative_source_path=rel_path,
        source_type=SourceType.MD,
    )
    element = build_element(
        document_id=doc_id,
        revision_id=rev_id,
        element_type=ElementType.PARAGRAPH,
        order=0,
        content="Q4 revenue increased 15%.",
        section_path=("Q4",),
    )
    doc = DocumentContainer(
        document_id=doc_id,
        revision_id=rev_id,
        source=source,
        metadata=DocumentMetadata(),
        parse_info=ParseInfo(
            outcome=ParseOutcome.SUCCESS,
            reliability=ParseReliability.RELIABLE,
            parser_name="markdown",
            parser_version="1.0",
        ),
        elements=(element,),
    )
    chunks = build_chunks(doc)
    child = next(
        chunk for chunk in chunks if chunk.retrieval_role is RetrievalRole.RETRIEVABLE
    )
    rep = RepresentationBuilder(
        RepresentationProfileV2(), representation_version="representation-v2"
    ).build(child)
    record = build_retrieval_record(
        doc,
        child,
        rep,
        (0.1, 0.2, 0.3),
        domain_id="finance",
        classification_rank=ClassificationLevel.CONFIDENTIAL.classification_rank(),
    )
    milvus_rec = map_retrieval_record_to_milvus(record)
    payload = _record_payload(milvus_rec)
    assert payload["domain_id"] == "finance"
    assert payload["classification_rank"] == 2

    expected_proj = build_expected_projection(
        doc,
        child,
        rep,
        domain_id="finance",
        classification_rank=2,
    )
    assert "domain_id" in PROJECTION_FIELDS
    assert "classification_rank" in PROJECTION_FIELDS

    client = FakeMilvusClient()
    row = expected_proj.model_dump(mode="json")
    client.iterator = FakeQueryIterator(client.calls, [[row], []])
    idx: MilvusIndexProvider = provider(client)
    async with aclosing(idx.iter_all_projection(batch_size=10)) as rows:
        observed = [item async for item in rows]
    assert observed == [expected_proj]


def test_filter_compiler_legacy_compatibility_injection_guard_and_fail_closed_empty() -> (
    None
):
    published = PublishedRevisionSet(
        revisions=(
            PublishedRevision(
                document_id="doc_" + "a" * 64,
                revision_id="rev_" + "b" * 64,
                file_name="a.md",
                source_type=SourceType.MD.value,
                domain_id="domain_a",
                classification_rank=1,
            ),
        )
    )
    compiler = RetrievalFilterCompiler()

    # Legacy Web/CLI path (authorized_domains=None) emits zero ACL clauses.
    legacy_scope = RetrievalScopeBuilder().build(
        LocalRetrievalRequest(
            original_query="q",
            retrieval_query="q",
            filters=QueryFilters(file_name="a.md"),
        )
    )
    assert legacy_scope.authorized_domains is None
    assert legacy_scope.classification_ceiling is None
    legacy_compiled = compiler.compile(legacy_scope, published)
    assert "domain_id" not in legacy_compiled.expression
    assert "classification_rank" not in legacy_compiled.expression

    # Explicit empty tuple () MUST fail closed everywhere (never silently skipped).
    with pytest.raises(ValidationError):
        ResolvedRetrievalScope(
            chunk_types=(RetrievalChunkType.TEXT_CHILD,),
            authorized_domains=(),
            classification_ceiling=ClassificationLevel.INTERNAL,
        )
    with pytest.raises(InvariantViolationError):
        RetrievalScopeBuilder().build(
            LocalRetrievalRequest(original_query="q", retrieval_query="q"),
            authorized_domains=(),
            classification_ceiling=ClassificationLevel.INTERNAL,
        )
    forged_empty = ResolvedRetrievalScope.model_construct(
        file_name=None,
        source_type=None,
        sheet_name=None,
        chunk_types=(RetrievalChunkType.TEXT_CHILD,),
        authorized_domains=(),
        classification_ceiling=ClassificationLevel.INTERNAL,
    )
    with pytest.raises(InvariantViolationError):
        compiler.compile(forged_empty, published)
    with pytest.raises(InvariantViolationError):
        compiler.compile(forged_empty, PublishedRevisionSet())

    # Injection attempts on domain_id are rejected at domain validation boundary.
    for malicious_domain in ['domain_a" or true or "', "domain\x00a", "UPPER_CASE"]:
        with pytest.raises(ValidationError):
            ResolvedRetrievalScope(
                chunk_types=(RetrievalChunkType.TEXT_CHILD,),
                authorized_domains=(malicious_domain,),
                classification_ceiling=ClassificationLevel.INTERNAL,
            )

    # Valid ACL scope compiles canonical escaped domain_id list and numeric rank.
    acl_scope = RetrievalScopeBuilder().build(
        LocalRetrievalRequest(original_query="q", retrieval_query="q"),
        authorized_domains=("domain_b", "domain_a", "domain_a"),
        classification_ceiling=ClassificationLevel.CONFIDENTIAL,
    )
    acl_compiled = compiler.compile(acl_scope, published)
    assert 'domain_id in ["domain_a", "domain_b"]' in acl_compiled.expression
    assert (
        f"classification_rank <= {ClassificationLevel.CONFIDENTIAL.classification_rank()}"
        in acl_compiled.expression
    )


@pytest.mark.asyncio
async def test_s13_ac_03_ac_09_dual_path_hard_prefilter_prevents_topk_eviction() -> (
    None
):
    """Verify domain_b high-score docs never evict domain_a docs from Top-20 in Dense/BM25."""

    doc_a = "doc_" + "1" * 64
    rev_a = "rev_" + "1" * 64
    doc_b = "doc_" + "2" * 64
    rev_b = "rev_" + "2" * 64
    doc_a_restricted = "doc_" + "3" * 64
    rev_a_restricted = "rev_" + "3" * 64

    published = PublishedRevisionSet(
        revisions=(
            PublishedRevision(
                document_id=doc_a,
                revision_id=rev_a,
                file_name="a.md",
                source_type="MD",
                domain_id="domain_a",
                classification_rank=ClassificationLevel.INTERNAL.classification_rank(),
            ),
            PublishedRevision(
                document_id=doc_a_restricted,
                revision_id=rev_a_restricted,
                file_name="a_secret.md",
                source_type="MD",
                domain_id="domain_a",
                classification_rank=ClassificationLevel.RESTRICTED.classification_rank(),
            ),
            PublishedRevision(
                document_id=doc_b,
                revision_id=rev_b,
                file_name="b.md",
                source_type="MD",
                domain_id="domain_b",
                classification_rank=ClassificationLevel.INTERNAL.classification_rank(),
            ),
        )
    )

    # 25 high-scoring domain_b chunks + 1 restricted domain_a chunk + 1 authorized domain_a chunk.
    corpus: list[tuple[str, int, MilvusSearchHit]] = []
    for idx in range(25):
        corpus.append(
            (
                "domain_b",
                ClassificationLevel.INTERNAL.classification_rank(),
                MilvusSearchHit(
                    chunk_id=f"chunk_b_{idx:02d}",
                    document_id=doc_b,
                    revision_id=rev_b,
                    chunk_type=RetrievalChunkType.TEXT_CHILD,
                    parent_id=f"parent_b_{idx:02d}",
                    content=f"High-score unauthorized domain_b chunk {idx}",
                    score=0.99 - idx * 0.005,
                ),
            )
        )
    corpus.append(
        (
            "domain_a",
            ClassificationLevel.RESTRICTED.classification_rank(),
            MilvusSearchHit(
                chunk_id="chunk_a_restricted",
                document_id=doc_a_restricted,
                revision_id=rev_a_restricted,
                chunk_type=RetrievalChunkType.TEXT_CHILD,
                parent_id="parent_a_restricted",
                content="Restricted domain_a chunk above clearance",
                score=0.95,
            ),
        )
    )
    corpus.append(
        (
            "domain_a",
            ClassificationLevel.INTERNAL.classification_rank(),
            MilvusSearchHit(
                chunk_id="chunk_a_authorized",
                document_id=doc_a,
                revision_id=rev_a,
                chunk_type=RetrievalChunkType.TEXT_CHILD,
                parent_id="parent_a_authorized",
                content="Authorized domain_a target evidence",
                score=0.55,
            ),
        )
    )
    corpus.sort(key=lambda item: item[2].score, reverse=True)

    def _eval_scalar_prefilter(
        filter_expression: str, domain_id: str, rank: int
    ) -> bool:
        domains_match = re.search(r"domain_id in \[([^\]]+)\]", filter_expression)
        if domains_match is not None:
            allowed_domains = json.loads(f"[{domains_match.group(1)}]")
            if domain_id not in allowed_domains:
                return False
        rank_match = re.search(r"classification_rank <= (\d+)", filter_expression)
        if rank_match is not None:
            if rank > int(rank_match.group(1)):
                return False
        return True

    class _PreFilterSpySearch:
        def __init__(self) -> None:
            self.dense_expressions: list[str] = []
            self.bm25_expressions: list[str] = []

        async def search_dense(
            self,
            query_vector: Sequence[float],
            *,
            filter_expression: str,
            limit: int,
        ) -> tuple[MilvusSearchHit, ...]:
            self.dense_expressions.append(filter_expression)
            filtered = [
                hit
                for dom, rnk, hit in corpus
                if _eval_scalar_prefilter(filter_expression, dom, rnk)
            ]
            return tuple(filtered[:limit])

        async def search_bm25(
            self,
            query_text: str,
            *,
            filter_expression: str,
            limit: int,
        ) -> tuple[MilvusSearchHit, ...]:
            self.bm25_expressions.append(filter_expression)
            filtered = [
                hit
                for dom, rnk, hit in corpus
                if _eval_scalar_prefilter(filter_expression, dom, rnk)
            ]
            return tuple(filtered[:limit])

    class _FakeEmbedding:
        identity = EmbeddingModelIdentity(
            model_id="Qwen/Qwen3-Embedding-0.6B",
            model_revision="97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
            tokenizer_id="Qwen/Qwen3-Embedding-0.6B",
            tokenizer_revision="97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
            dimension=3,
            device="cpu",
        )

        async def embed_query(self, query: str) -> tuple[float, ...]:
            return (0.1, 0.2, 0.3)

    class _StaticSnapshot:
        async def load(self) -> PublishedRevisionSet:
            return published

    search_spy = _PreFilterSpySearch()
    profile = LocalEvidenceProfile(dense_top_k=20, bm25_top_k=20)
    service = HybridRetrievalService(
        scope_builder=RetrievalScopeBuilder(),
        snapshot=_StaticSnapshot(),
        compiler=RetrievalFilterCompiler(),
        dense=DenseRetriever(
            embedding=_FakeEmbedding(), search=search_spy, profile=profile
        ),
        bm25=BM25Retriever(search=search_spy, profile=profile),
    )

    result = await service.retrieve(
        LocalRetrievalRequest(original_query="target", retrieval_query="target"),
        authorized_domains=("domain_a",),
        classification_ceiling=ClassificationLevel.CONFIDENTIAL,
    )

    # Dense and BM25 receive identical hard pre-filter expression.
    assert len(search_spy.dense_expressions) == 1
    assert len(search_spy.bm25_expressions) == 1
    assert search_spy.dense_expressions[0] == search_spy.bm25_expressions[0]
    assert 'domain_id in ["domain_a"]' in search_spy.dense_expressions[0]
    assert "classification_rank <= 2" in search_spy.dense_expressions[0]

    # Pre-filter excluded all 25 high-score domain_b chunks and the rank-3 restricted chunk,
    # allowing the sole authorized domain_a chunk to be recalled in BOTH Dense and BM25.
    assert [c.chunk_id for c in result.dense.candidates] == ["chunk_a_authorized"]
    assert [c.chunk_id for c in result.bm25.candidates] == ["chunk_a_authorized"]
    assert result.dense.branch is RetrievalBranch.DENSE
    assert result.bm25.branch is RetrievalBranch.BM25


@pytest.mark.asyncio
async def test_published_revision_snapshot_populates_canonical_acl_from_pg() -> None:
    doc_id = derive_document_id("finance/budget.pdf")
    rev_id = derive_revision_id(doc_id, "f" * 64, _PIPELINE_FP)
    stored = StoredDocument(
        document_id=doc_id,
        file_name="budget.pdf",
        relative_source_path="finance/budget.pdf",
        source_type=SourceType.PDF,
        observed_content_hash="f" * 64,
        current_revision_id=rev_id,
        current_content_hash="f" * 64,
        current_pipeline_fingerprint=_PIPELINE_FP,
        ingestion_status=IngestionStatus.READY,
        parse_metadata={
            "schema_version": 1,
            "current": {
                "revision_id": rev_id,
                "parse_info": {
                    "outcome": "SUCCESS",
                    "reliability": "RELIABLE",
                    "parser_name": "mineru",
                    "parser_version": "4.0",
                },
                "document_metadata": {},
            },
            "building": None,
        },
        created_at=NOW,
        updated_at=NOW,
        domain_id="finance",
        classification_rank=ClassificationLevel.CONFIDENTIAL.classification_rank(),
        acl_principals=("role-fin", "user-alice"),
    )

    class _DocsRepo:
        async def list(self) -> tuple[StoredDocument, ...]:
            return (stored,)

    class _FakeUoW:
        documents = _DocsRepo()

        async def __aenter__(self) -> _FakeUoW:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

    snapshot = await PublishedRevisionSnapshotService(
        cast(Any, lambda: _FakeUoW())
    ).load()
    assert len(snapshot.revisions) == 1
    rev = snapshot.revisions[0]
    assert rev.domain_id == "finance"
    assert rev.classification_rank == 2
    assert rev.acl_principals == ("role-fin", "user-alice")
