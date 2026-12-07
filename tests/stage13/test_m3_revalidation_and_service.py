"""Offline service admission, canonical gates and local-only publication."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from stage6.test_retrieval import FakeEmbedding, FakeSearch, service

from atlasrag.domain.enums import (
    EvidenceType,
    RetrievalChunkType,
    SourceType,
)
from atlasrag.domain.evidence import (
    EvidenceRef,
    LocalEvidence,
    LocalProvenance,
    SourceAnchor,
)
from atlasrag.domain.ingestion.source import derive_document_id, derive_revision_id
from atlasrag.domain.mcp import (
    DocumentVersionConstraints,
    McpCacheStatus,
    McpReasonCode,
    McpResponseStatus,
    PrincipalContext,
    SearchDomainDocsRequest,
    SearchDomainDocsResponse,
)
from atlasrag.mcp.cache import InMemoryMcpEvidenceCache
from atlasrag.mcp.config import McpConfig
from atlasrag.mcp.revalidation import CanonicalAclRevalidator, McpEpochUnavailableError
from atlasrag.mcp.service import McpSearchDomainDocsService
from atlasrag.providers.index.models import MilvusSearchHit
from atlasrag.repositories.postgres.records import (
    DomainSecurityState,
    IngestionStatus,
    StoredDocument,
)
from atlasrag.services.local_evidence.profile import LocalEvidenceProfile
from atlasrag.services.local_evidence.reranking import RerankerService
from atlasrag.services.local_evidence.scope import PublishedRevisionSet
from atlasrag.services.local_evidence.selection import UniqueEvidenceSelector
from atlasrag.services.local_evidence.service import LocalEvidenceServices
from scripts.check_import_boundaries import scan_file

DOC = derive_document_id("finance/report.pdf")
REV = derive_revision_id(DOC, "a" * 64, "b" * 64)
ANCHOR = SourceAnchor(page_number=3)
NOW = datetime(2026, 12, 7, tzinfo=UTC)


def document() -> StoredDocument:
    return StoredDocument(
        document_id=DOC,
        current_revision_id=REV,
        current_content_hash="a" * 64,
        observed_content_hash="a" * 64,
        current_pipeline_fingerprint="b" * 64,
        file_name="report.pdf",
        relative_source_path="finance/report.pdf",
        source_type=SourceType.PDF,
        ingestion_status=IngestionStatus.READY,
        created_at=NOW,
        updated_at=NOW,
        domain_id="finance",
        classification_rank=1,
        acl_principals=("analyst",),
        parse_metadata={
            "schema_version": 1,
            "building": None,
            "current": {
                "revision_id": REV,
                "parse_info": {
                    "outcome": "SUCCESS",
                    "reliability": "RELIABLE",
                    "parser_name": "fixture",
                    "parser_version": "1",
                },
                "document_metadata": {},
            },
        },
    )


def principal(**updates: object) -> PrincipalContext:
    return PrincipalContext.model_validate(
        dict(
            principal_id="alice",
            issuer="local",
            subject="alice",
            authorized_domains=["finance"],
            principal_roles=["analyst"],
            classification_ceiling="INTERNAL",
            issued_at_epoch_seconds=900,
            expires_at_epoch_seconds=5000,
            auth_method="test",
        )
        | updates
    )


class Harness:
    def __init__(self) -> None:
        self.watermark = 0
        self.epochs = {"finance": 1}
        self.row = document()
        self.versions = {(DOC, REV): "v2.7"}
        self.ready = True
        self.score = 0.8
        self.index = FakeSearch()
        self.embedding = FakeEmbedding()
        self.index.dense_hits = self.index.bm25_hits = tuple(  # type: ignore[assignment]
            MilvusSearchHit(
                document_id=DOC,
                revision_id=REV,
                chunk_id=f"chunk_{i:064x}",
                chunk_type=RetrievalChunkType.TABLE
                if i == 1
                else RetrievalChunkType.TEXT_CHILD,
                parent_id=None if i == 1 else f"parent-{i}",
                content=f"retrieved {i}",
                score=0.9,
            )
            for i in range(5)
        )
        self.cache = InMemoryMcpEvidenceCache()
        self.reads = AsyncMock(wraps=self.cache.get)
        self.writes = AsyncMock(wraps=self.cache.put)
        self.cache.get = self.reads  # type: ignore[method-assign]
        self.cache.put = self.writes  # type: ignore[method-assign]
        self.validator = CanonicalAclRevalidator(cast(Any, self.uow), self.versions)
        profile = LocalEvidenceProfile()
        self.rank = AsyncMock(side_effect=self.scores)
        self.expand = AsyncMock(side_effect=self.expanded)
        self.local = LocalEvidenceServices(
            retrieval=service(self.embedding, self.index, PublishedRevisionSet()),
            reranker=RerankerService(
                provider=cast(Any, SimpleNamespace(score=self.rank)), profile=profile
            ),
            selector=UniqueEvidenceSelector(profile=profile),
            parent_context=cast(Any, SimpleNamespace(expand=self.expand)),
            sufficiency=cast(Any, None),
            profile=profile,
        )
        self.service = McpSearchDomainDocsService(
            config=McpConfig(
                enabled=True,
                issuer="local",
                audience="mcp",
                jwks_uri="https://issuer.invalid/jwks",
            ),
            local=self.local,
            revalidator=self.validator,
            cache=self.cache,
            pipeline_fp="part-i",
            retrieval_semantics_fp="local-v1",
            clock=lambda: 1000,
            ready=lambda: self.ready,
        )

    @asynccontextmanager
    async def uow(self) -> AsyncIterator[object]:
        yield SimpleNamespace(domain_security=self, documents=self)

    async def get_states(
        self, domains: tuple[str, ...], *, for_share: bool
    ) -> tuple[DomainSecurityState, ...]:
        epochs = await self.get_epochs(domains, for_share=for_share)
        return tuple(
            DomainSecurityState(
                domain_id=d,
                domain_epoch=v,
                min_token_iat=self.watermark,
                updated_at=NOW,
            )
            for d, v in epochs.items()
        )

    async def get_epochs(
        self, domains: tuple[str, ...], *, for_share: bool
    ) -> dict[str, int]:
        return {
            domain: self.epochs[domain] for domain in domains if domain in self.epochs
        }

    async def list_published_in_domains(
        self, domains: tuple[str, ...], document_ids: list[str] | None
    ) -> tuple[StoredDocument, ...]:
        if self.row.domain_id in domains and (
            document_ids is None or self.row.document_id in document_ids
        ):
            return (self.row,)
        return ()

    async def scores(self, query: str, texts: tuple[str, ...]) -> tuple[float, ...]:
        return (self.score,) * len(texts)

    async def expanded(
        self, refs: tuple[EvidenceRef, ...]
    ) -> tuple[LocalEvidence, ...]:
        return tuple(
            LocalEvidence(
                **ref.model_dump(),
                content=f"canonical {ref.context_id}",
                provenance=LocalProvenance(
                    file_name=self.row.file_name,
                    relative_source_path=self.row.relative_source_path,
                    source_anchor=ANCHOR
                    if ref.evidence_type is EvidenceType.TABLE
                    else None,
                ),
            )
            for ref in refs
        )

    async def search(
        self, caller: PrincipalContext | None = None, **changes: object
    ) -> SearchDomainDocsResponse:
        req = SearchDomainDocsRequest.model_validate(
            {"query": "local policy"} | changes
        )
        return await self.service.search_domain_docs(
            principal=caller or principal(), request=req
        )


@pytest.mark.asyncio
async def test_local_identity_ranking_and_dual_filter() -> None:
    h = Harness()
    res = await h.search(trace_correlation={"correlation_id": " exact trace "})
    assert (res.status, res.reason_code, res.trace_id, res.web_invoked) == (
        McpResponseStatus.OK,
        McpReasonCode.AUTHORIZED_LOCAL_EVIDENCE,
        " exact trace ",
        False,
    )
    assert len(h.index.filters) == 2 and h.index.filters[0] == h.index.filters[1]
    for term in ["finance", "classification_rank <= 1", DOC, REV]:
        assert term in h.index.filters[0]
    assert [i.citation_id for i in res.evidence_items] == ["L1", "L2", "L3", "L4", "L5"]
    for rank, item in enumerate(res.evidence_items, 1):
        assert (
            item.document_id,
            item.document_version,
            item.revision_id,
            item.content_hash,
        ) == (DOC, "v2.7", REV, "a" * 64)
        assert (
            item.ranking_metadata.rank == rank
            and item.ranking_metadata.rerank_score == 0.8
        )
        assert (
            item.ranking_metadata.dense_score == item.ranking_metadata.bm25_score == 0.9
        )
        assert item.source_anchor == (
            ANCHOR if item.evidence_type is EvidenceType.TABLE else None
        )
        assert (
            item.chunk_id == item.context_id
            if item.evidence_type is EvidenceType.TABLE
            else item.chunk_id != item.context_id
        )
    assert {item.evidence_type for item in res.evidence_items} == {
        EvidenceType.TEXT_PARENT,
        EvidenceType.TABLE,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "score,reason",
    [
        (0.5, McpReasonCode.AUTHORIZED_LOCAL_EVIDENCE),
        (0.2, McpReasonCode.INSUFFICIENT_LOCAL_EVIDENCE),
        (0.49, McpReasonCode.AMBIGUOUS_LOCAL_EVIDENCE),
    ],
)
async def test_frozen_thresholds(score: float, reason: McpReasonCode) -> None:
    h = Harness()
    h.score = score
    res = await h.search()
    assert res.reason_code == reason and not res.web_invoked
    if score < 0.5:
        assert (
            res.status is McpResponseStatus.EMPTY
            and not res.evidence_items
            and res.boundary_notice
        )
        h.expand.assert_not_awaited()


@pytest.mark.asyncio
async def test_admission_and_authoritative_failures() -> None:
    h = Harness()
    denied = await h.search(principal(expires_at_epoch_seconds=1000))
    assert denied.reason_code is McpReasonCode.UNAUTHENTICATED
    invalid = await h.service.search_domain_docs(
        principal=principal(), request=cast(Any, {"query": "q", "max_evidence": 0})
    )
    assert invalid.reason_code is McpReasonCode.INVALID_SCOPE_OR_VERSION
    scope = await h.search(requested_domains=["hr"])
    assert scope.reason_code is McpReasonCode.AUTHORIZATION_DENIED
    for res in (denied, invalid, scope):
        assert (
            res.status is McpResponseStatus.DENIED
            and res.cache_status is McpCacheStatus.BYPASSED
        )
    h.ready = False
    assert (await h.search()).reason_code is McpReasonCode.RUNTIME_BLOCKED_OR_NOT_READY
    h.ready = True
    h.epochs.clear()
    with pytest.raises(McpEpochUnavailableError):
        await h.validator.get_epochs(("finance",))
    unavailable = await h.search()
    h.epochs["finance"] = 1
    h.versions.clear()
    missing_version = await h.search()
    for res in (unavailable, missing_version):
        assert (
            res.status is McpResponseStatus.DEGRADED
            and res.reason_code is McpReasonCode.INFRASTRUCTURE_OR_EPOCH_FAILURE
            and not res.evidence_items
        )
    assert not h.index.filters
    h.writes.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "restriction", ["domain", "classification", "empty_acl", "other_role", "version"]
)
async def test_version_constraints_only_narrow(restriction: str) -> None:
    h = Harness()
    updates: dict[str, dict[str, object]] = {
        "domain": {"domain_id": "hr"},
        "classification": {"classification_rank": 3},
        "empty_acl": {"acl_principals": ()},
        "other_role": {"acl_principals": ("bob",)},
        "version": {},
    }
    h.row = h.row.model_copy(update=updates[restriction])
    res = await h.search(
        document_version_constraints=DocumentVersionConstraints(
            document_id=DOC,
            revision_id=REV,
            document_version="v1" if restriction == "version" else "v2.7",
        )
    )
    assert (
        res.status is McpResponseStatus.EMPTY
        and res.reason_code is McpReasonCode.AUTHORIZED_EMPTY_RETRIEVAL
    )
    assert not h.index.filters and not res.evidence_items


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", [1, 2, 5])
@pytest.mark.parametrize("change", ["acl", "classification", "revision"])
async def test_revocation_stops_next_consumer(gate: int, change: str) -> None:
    h = Harness()

    def revoke() -> None:
        updates: dict[str, dict[str, object]] = {
            "acl": {"acl_principals": ()},
            "classification": {"classification_rank": 3},
            "revision": {
                "current_revision_id": None,
                "current_content_hash": None,
                "current_pipeline_fingerprint": None,
            },
        }
        h.row = h.row.model_copy(update=updates[change])

    async def after(
        call: Callable[..., Awaitable[Any]], *args: Any, **kwargs: Any
    ) -> Any:
        value = await call(*args, **kwargs)
        revoke()
        return value

    if gate == 1:
        original = h.index.search_bm25

        async def bm25(*args: Any, **kwargs: Any) -> Any:
            return await after(original, *args, **kwargs)

        h.index.search_bm25 = bm25  # type: ignore[method-assign]
    elif gate == 2:

        async def scores(*args: Any) -> Any:
            return await after(h.scores, *args)

        h.rank.side_effect = scores
    else:

        async def expand(*args: Any) -> Any:
            return await after(h.expanded, *args)

        h.expand.side_effect = expand
    res = await h.search(bypass_cache=True)
    assert res.status is McpResponseStatus.DEGRADED and not res.evidence_items
    assert not res.web_invoked and res.cache_status is McpCacheStatus.BYPASSED
    if gate == 1:
        h.rank.assert_not_awaited()
    if gate != 5:
        h.expand.assert_not_awaited()
    h.reads.assert_not_awaited()
    h.writes.assert_not_awaited()


@pytest.mark.parametrize(
    "statement",
    [
        "from ...providers import web",
        "import atlasrag.services.web_evidence",
        "from atlasrag.graphs import web_evidence",
        "from atlasrag.providers.generation import deepseek",
        "import atlasrag.graphs.rag_core.subgraph as core",
        "import importlib\nimportlib.import_module('atlasrag.providers.web')",
    ],
)
def test_nested_mcp_import_boundary(tmp_path: Path, statement: str) -> None:
    path = tmp_path / "src/atlasrag/mcp/nested/service.py"
    path.parent.mkdir(parents=True)
    path.write_text(statement)
    assert any(
        "mcp module may not import" in diagnostic.message
        for diagnostic in scan_file(path, tmp_path)
    )
