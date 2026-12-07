"""Local-only, authorization-scoped implementation of search_domain_docs."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass
from time import time
from typing import Protocol
from uuid import uuid4

from pydantic import ValidationError

from atlasrag.domain.enums import ClassificationLevel, EvidenceType
from atlasrag.domain.errors import (
    AtlasRAGError,
    CanonicalDataError,
    DependencyUnavailableError,
    RuntimeNotReadyError,
)
from atlasrag.domain.evidence import EvidenceRef, LocalEvidence
from atlasrag.domain.mcp import (
    EffectiveAuthorizationScope,
    McpCacheStatus,
    McpEvidenceItem,
    McpRankingMetadata,
    McpReasonCode,
    McpResponseStatus,
    McpScopeDeniedError,
    PrincipalContext,
    SearchDomainDocsRequest,
    SearchDomainDocsResponse,
    resolve_effective_scope,
)
from atlasrag.domain.requests import LocalRetrievalRequest
from atlasrag.domain.retrieval import CandidatePool, RetrievalCandidate
from atlasrag.mcp.cache import (
    McpEvidenceCacheStore,
    ScopedMcpSingleFlight,
    evidence_key,
)
from atlasrag.mcp.config import McpConfig
from atlasrag.mcp.revalidation import (
    AuthorizedDocument,
    CanonicalAclRevalidator,
    McpEpochRevokedError,
    McpEpochUnavailableError,
)
from atlasrag.services.local_evidence.fusion import fuse
from atlasrag.services.local_evidence.profile import (
    DeterministicSufficiencyProfile,
    LocalEvidenceProfile,
)
from atlasrag.services.local_evidence.reranking import RerankerService
from atlasrag.services.local_evidence.retrieval import HybridRetrieval
from atlasrag.services.local_evidence.scope import PublishedRevisionSet
from atlasrag.services.local_evidence.selection import UniqueEvidenceSelector


class ScopedRetrieval(Protocol):
    async def retrieve(
        self,
        request: LocalRetrievalRequest,
        *,
        authorized_domains: tuple[str, ...],
        classification_ceiling: ClassificationLevel,
        published: PublishedRevisionSet,
    ) -> HybridRetrieval: ...


class ParentExpansion(Protocol):
    async def expand(
        self, refs: tuple[EvidenceRef, ...]
    ) -> tuple[LocalEvidence, ...]: ...


class LocalSearchComponents(Protocol):
    @property
    def profile(self) -> LocalEvidenceProfile: ...
    @property
    def reranker(self) -> RerankerService: ...
    @property
    def selector(self) -> UniqueEvidenceSelector: ...
    @property
    def retrieval(self) -> ScopedRetrieval: ...
    @property
    def parent_context(self) -> ParentExpansion: ...


_LOCAL_NOTICE = "仅检索当前授权的本地知识库，未触发外部搜索。"
_THRESHOLDS = DeterministicSufficiencyProfile()
_LEVELS = {level.classification_rank(): level for level in ClassificationLevel}


@dataclass(frozen=True)
class _Search:
    scope: EffectiveAuthorizationScope
    request: SearchDomainDocsRequest
    validator: CanonicalAclRevalidator
    epochs: dict[str, int]
    trace: str
    cache_status: McpCacheStatus

    def empty(self, reason: McpReasonCode) -> SearchDomainDocsResponse:
        return SearchDomainDocsResponse(
            status=McpResponseStatus.EMPTY,
            reason_code=reason,
            trace_id=self.trace,
            cache_status=self.cache_status,
            boundary_notice=_LOCAL_NOTICE,
        )


def _items(
    refs: tuple[EvidenceRef, ...],
    evidence: tuple[LocalEvidence, ...],
    pool: CandidatePool,
    documents: Mapping[str, AuthorizedDocument],
) -> tuple[McpEvidenceItem, ...]:
    # Select the highest-ranked child for each selected canonical parent/table.
    candidates: dict[tuple[str, str, str], RetrievalCandidate] = {}
    for candidate in pool.candidates:
        candidates.setdefault(
            (
                candidate.document_id,
                candidate.revision_id,
                candidate.parent_id or candidate.chunk_id,
            ),
            candidate,
        )
    result = []
    for rank, (ref, item) in enumerate(zip(refs, evidence, strict=True), 1):
        identity = (ref.document_id, ref.revision_id, ref.context_id)
        if (
            identity != (item.document_id, item.revision_id, item.context_id)
            or ref.evidence_type != item.evidence_type
        ):
            raise CanonicalDataError
        candidate = candidates[identity]
        doc = documents[ref.document_id]
        provenance = item.provenance
        if doc.row.current_content_hash is None or (
            item.evidence_type is EvidenceType.TABLE
            and provenance.source_anchor is None
        ):
            raise CanonicalDataError
        result.append(
            McpEvidenceItem(
                citation_id=f"L{rank}",
                document_id=item.document_id,
                revision_id=item.revision_id,
                document_version=doc.version,
                domain_id=doc.row.domain_id,
                classification=_LEVELS[doc.row.classification_rank],
                content_hash=doc.row.current_content_hash,
                chunk_id=candidate.chunk_id,
                context_id=item.context_id,
                file_name=provenance.file_name,
                relative_source_path=provenance.relative_source_path,
                section_path=provenance.section_path,
                source_anchor=provenance.source_anchor,
                content=item.content,
                evidence_type=item.evidence_type,
                ranking_metadata=McpRankingMetadata(
                    rank=rank, **candidate.scores.model_dump()
                ),
            )
        )
    return tuple(result)


class _PrincipalExpired(Exception):
    pass


class McpSearchDomainDocsService:
    directory_demo = False

    def __init__(
        self,
        *,
        config: McpConfig,
        revalidator: CanonicalAclRevalidator,
        local: LocalSearchComponents,
        cache: McpEvidenceCacheStore | None,
        pipeline_fp: str,
        retrieval_semantics_fp: str,
        ready: Callable[[], bool] = lambda: True,
        clock: Callable[[], float] = time,
    ) -> None:
        self._config = config
        self._revalidator = revalidator
        self._local = local
        self._cache = cache
        self._pipeline_fp = pipeline_fp
        self._retrieval_semantics_fp = retrieval_semantics_fp
        self._ready = ready
        self._clock = clock
        self._flight = ScopedMcpSingleFlight()

    async def search_domain_docs(
        self,
        *,
        principal: PrincipalContext,
        request: SearchDomainDocsRequest,
        publication: AsyncExitStack | None = None,
    ) -> SearchDomainDocsResponse:
        trace = f"mcp_trace_{uuid4().hex}"

        def failure(
            status: McpResponseStatus, reason: McpReasonCode
        ) -> SearchDomainDocsResponse:
            return SearchDomainDocsResponse(
                status=status,
                reason_code=reason,
                trace_id=trace,
                cache_status=McpCacheStatus.BYPASSED,
            )

        try:
            request = SearchDomainDocsRequest.model_validate(request)
        except ValidationError:
            return failure(
                McpResponseStatus.DENIED, McpReasonCode.INVALID_SCOPE_OR_VERSION
            )
        if request.trace_correlation and request.trace_correlation.correlation_id:
            trace = request.trace_correlation.correlation_id
        try:
            principal = PrincipalContext.model_validate(principal)
        except ValidationError:
            return failure(McpResponseStatus.DENIED, McpReasonCode.UNAUTHENTICATED)
        try:
            self._check_principal(principal)
            scope = resolve_effective_scope(
                principal,
                request,
                reject_unauthorized_domains=self._config.reject_unauthorized_domains,
            )
            if not self._config.enabled or not self._ready():
                raise RuntimeNotReadyError
            validator = self._revalidator.for_request(
                request.document_version_constraints,
                issued_at=principal.issued_at_epoch_seconds,
            )
            epochs = await validator.get_epochs(scope.effective_domains)
            caching = self._config.evidence_cache_enabled and not request.bypass_cache
            search = _Search(
                scope,
                request,
                validator,
                epochs,
                trace,
                McpCacheStatus.MISS if caching else McpCacheStatus.BYPASSED,
            )
            if caching:
                if self._cache is None:
                    raise DependencyUnavailableError
                response = await self._cached(
                    search, principal, self._cache, publication
                )
            else:
                response = await self._retrieve(search)
                await validator.revalidate_before_publication(
                    scope, response.evidence_items, epochs, publication=publication
                )
            self._check_principal(principal)
            return response.model_copy(update={"trace_id": trace})
        except _PrincipalExpired:
            return failure(McpResponseStatus.DENIED, McpReasonCode.UNAUTHENTICATED)
        except McpScopeDeniedError as exc:
            return failure(McpResponseStatus.DENIED, exc.reason_code)
        except RuntimeNotReadyError:
            return failure(
                McpResponseStatus.DEGRADED, McpReasonCode.RUNTIME_BLOCKED_OR_NOT_READY
            )
        except (
            AtlasRAGError,
            McpEpochUnavailableError,
            McpEpochRevokedError,
            OSError,
            ValueError,
        ):
            return failure(
                McpResponseStatus.DEGRADED,
                McpReasonCode.INFRASTRUCTURE_OR_EPOCH_FAILURE,
            )

    def _check_principal(self, principal: PrincipalContext) -> None:
        if principal.expires_at_epoch_seconds <= self._clock():
            raise _PrincipalExpired

    async def _cached(
        self,
        search: _Search,
        principal: PrincipalContext,
        cache: McpEvidenceCacheStore,
        publication: AsyncExitStack | None,
    ) -> SearchDomainDocsResponse:
        scope, epochs, validator = search.scope, search.epochs, search.validator
        fence = await cache.get_write_fence()
        if fence is None:
            raise McpEpochUnavailableError
        key = evidence_key(
            scope,
            epochs,
            self._pipeline_fp,
            self._retrieval_semantics_fp,
            search.request,
        )
        cached = await cache.get(key, fence)
        if cached is not None and await validator.revalidate_before_cache_hit(
            scope, cached, epochs
        ):
            await validator.revalidate_before_publication(
                scope,
                cached.evidence_items,
                epochs,
                cache=cache,
                write_fence=fence,
                publication=publication,
            )
            return cached.model_copy(update={"cache_status": McpCacheStatus.HIT})

        wrote_here = False
        async with AsyncExitStack() as local:
            delivery = publication if publication is not None else local

            async def compute() -> SearchDomainDocsResponse:
                nonlocal wrote_here
                response = await self._retrieve(search)
                await validator.revalidate_before_publication(
                    scope, response.evidence_items, epochs
                )
                # The final write gate repeats the complete publication checks.
                # Keep its shared locks across CAS and handoff without acquiring a
                # second PG connection behind an already queued revocation writer.
                await delivery.enter_async_context(
                    validator.revalidate_before_cache_write(
                        scope, response, epochs, fence, cache=cache
                    )
                )
                self._check_principal(principal)
                if not await cache.put(
                    key, response, fence, self._config.evidence_cache_ttl_seconds
                ):
                    raise McpEpochRevokedError
                wrote_here = True
                return response

            result = await self._flight.run(key, compute, write_fence=fence)
            if not wrote_here:
                await validator.revalidate_before_publication(
                    scope,
                    result.evidence_items,
                    epochs,
                    cache=cache,
                    write_fence=fence,
                    publication=delivery,
                )
            elif await cache.get_write_fence() != fence:
                raise McpEpochRevokedError
            return result

    async def _retrieve(self, search: _Search) -> SearchDomainDocsResponse:
        scope, epochs, request, validator = (
            search.scope,
            search.epochs,
            search.request,
            search.validator,
        )
        published = await validator.authorized_revisions(scope, epochs)
        if not published.revisions:
            return search.empty(McpReasonCode.AUTHORIZED_EMPTY_RETRIEVAL)
        local_request = LocalRetrievalRequest(
            original_query=request.query,
            retrieval_query=request.query,
            filters=request.filters,
        )
        branches = await self._local.retrieval.retrieve(
            local_request,
            authorized_domains=scope.effective_domains,
            classification_ceiling=scope.classification_ceiling,
            published=published,
        )
        pool = fuse(branches.dense, branches.bm25, profile=self._local.profile)
        if pool.degraded:
            raise DependencyUnavailableError
        await validator.revalidate_before_rerank(scope, pool.candidates, epochs)
        if not pool.candidates:
            return search.empty(McpReasonCode.AUTHORIZED_EMPTY_RETRIEVAL)
        pool = await self._local.reranker.rerank(pool, original_query=request.query)
        if pool.degraded:
            raise DependencyUnavailableError
        refs = self._local.selector.select(pool)[: request.max_evidence]
        score = pool.candidates[0].scores.rerank_score
        if score is None:
            raise CanonicalDataError
        if score <= _THRESHOLDS.ambiguous_rerank_score:
            return search.empty(McpReasonCode.INSUFFICIENT_LOCAL_EVIDENCE)
        if score < _THRESHOLDS.sufficient_rerank_score:
            return search.empty(McpReasonCode.AMBIGUOUS_LOCAL_EVIDENCE)
        documents = await validator.revalidate_before_parent_expansion(
            scope, refs, epochs
        )
        expanded = await self._local.parent_context.expand(refs)
        items = _items(refs, expanded, pool, documents)
        return SearchDomainDocsResponse(
            status=McpResponseStatus.OK,
            reason_code=McpReasonCode.AUTHORIZED_LOCAL_EVIDENCE,
            evidence_items=items,
            trace_id=search.trace,
            cache_status=search.cache_status,
        )
