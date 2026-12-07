"""Canonical ACL gates. Each gate reads a fresh caller-owned PostgreSQL transaction."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, replace
from typing import Protocol

from atlasrag.domain.errors import AtlasRAGError, CanonicalDataError
from atlasrag.domain.evidence import EvidenceRef
from atlasrag.domain.mcp import (
    DocumentVersionConstraints,
    EffectiveAuthorizationScope,
    McpEvidenceItem,
    McpReasonCode,
    McpScopeDeniedError,
    SearchDomainDocsResponse,
)
from atlasrag.domain.retrieval import RetrievalCandidate
from atlasrag.mcp.cache import McpEvidenceCacheStore
from atlasrag.repositories.postgres.records import DomainSecurityState, StoredDocument
from atlasrag.services.local_evidence.scope import (
    PublishedRevisionSet,
    PublishedRevisionSnapshotService,
)


class McpEpochUnavailableError(Exception):
    """An authoritative, complete epoch vector could not be established."""


class McpEpochRevokedError(Exception):
    """The request's original security snapshot no longer authorizes publication."""


@dataclass(frozen=True)
class AuthorizedDocument:
    row: StoredDocument
    version: str


@dataclass(frozen=True)
class _Snapshot:
    published: PublishedRevisionSet
    documents: dict[str, AuthorizedDocument]

    def permits(self, item: RetrievalCandidate | EvidenceRef | McpEvidenceItem) -> bool:
        doc = self.documents.get(item.document_id)
        if doc is None or doc.row.current_revision_id != item.revision_id:
            return False
        if isinstance(item, McpEvidenceItem):
            return (
                item.document_version == doc.version
                and item.domain_id == doc.row.domain_id
                and item.classification.classification_rank()
                == doc.row.classification_rank
                and item.file_name == doc.row.file_name
                and item.relative_source_path == doc.row.relative_source_path
                and item.content_hash == doc.row.current_content_hash
            )
        return True

    def require(
        self, items: Sequence[RetrievalCandidate | EvidenceRef | McpEvidenceItem]
    ) -> None:
        if not all(self.permits(item) for item in items):
            raise McpEpochRevokedError


class EpochReader(Protocol):
    def get_states(
        self, domain_ids: Sequence[str], *, for_share: bool = False
    ) -> Awaitable[tuple[DomainSecurityState, ...]]: ...


class PublishedDocuments(Protocol):
    def list_published_in_domains(
        self, domains: Sequence[str], document_ids: Sequence[str] | None
    ) -> Awaitable[tuple[StoredDocument, ...]]: ...


class AclReadUnit(Protocol):
    @property
    def documents(self) -> PublishedDocuments: ...
    @property
    def domain_security(self) -> EpochReader: ...


async def _epochs(
    repo: EpochReader, domains: tuple[str, ...], issued_at: int | None, *, lock: bool
) -> dict[str, int]:
    states = await repo.get_states(domains, for_share=lock)
    epochs = {state.domain_id: state.domain_epoch for state in states}
    if epochs.keys() != set(domains):
        raise McpEpochUnavailableError
    if issued_at is None or any(issued_at <= state.min_token_iat for state in states):
        raise McpScopeDeniedError(
            McpReasonCode.AUTHORIZATION_DENIED, "Token grants require renewal."
        )
    return epochs


@dataclass(frozen=True)
class CanonicalAclRevalidator:
    uow_factory: Callable[[], AbstractAsyncContextManager[AclReadUnit]]
    # Trusted local publication manifest, keyed by both logical and build identity.
    versions: Mapping[tuple[str, str], str]
    constraints: DocumentVersionConstraints | None = None

    issued_at: int | None = None

    def for_request(
        self, constraints: DocumentVersionConstraints | None, *, issued_at: int
    ) -> CanonicalAclRevalidator:
        return replace(self, constraints=constraints, issued_at=issued_at)

    async def get_epochs(self, domains: tuple[str, ...]) -> dict[str, int]:
        try:
            async with self.uow_factory() as unit:
                return await _epochs(
                    unit.domain_security, domains, self.issued_at, lock=False
                )
        except (AtlasRAGError, OSError) as exc:
            raise McpEpochUnavailableError from exc

    def _authorized(
        self, scope: EffectiveAuthorizationScope, rows: tuple[StoredDocument, ...]
    ) -> _Snapshot:
        ceiling = scope.classification_ceiling.classification_rank()
        acl = set(scope.acl_principals)
        constraints = self.constraints or DocumentVersionConstraints()
        documents: dict[str, AuthorizedDocument] = {}
        for row in rows:
            revision = row.current_revision_id
            if (
                revision is None
                or row.domain_id not in scope.effective_domains
                or row.classification_rank > ceiling
                or acl.isdisjoint(row.acl_principals)
                or constraints.document_id not in (None, row.document_id)
                or constraints.revision_id not in (None, revision)
            ):
                continue
            version = self.versions.get((row.document_id, revision))
            if not isinstance(version, str) or not version.strip():
                raise CanonicalDataError
            if constraints.document_version in (None, version):
                documents[row.document_id] = AuthorizedDocument(row, version)
        published = PublishedRevisionSnapshotService.from_documents(
            tuple(doc.row for doc in documents.values())
        )
        return _Snapshot(published, documents)

    @asynccontextmanager
    async def _snapshot(
        self,
        scope: EffectiveAuthorizationScope,
        expected_epochs: Mapping[str, int],
        items: Sequence[RetrievalCandidate | EvidenceRef | McpEvidenceItem]
        | None = None,
    ) -> AsyncIterator[_Snapshot]:
        async with AsyncExitStack() as transaction:
            try:
                unit = await transaction.enter_async_context(self.uow_factory())
                current = await _epochs(
                    unit.domain_security,
                    scope.effective_domains,
                    self.issued_at,
                    lock=True,
                )
            except (AtlasRAGError, OSError) as exc:
                raise McpEpochUnavailableError from exc
            if current != expected_epochs:
                raise McpEpochRevokedError
            document_ids = (
                None if items is None else sorted({item.document_id for item in items})
            )
            rows = await unit.documents.list_published_in_domains(
                scope.effective_domains, document_ids
            )
            yield self._authorized(scope, rows)

    async def authorized_revisions(
        self, scope: EffectiveAuthorizationScope, expected_epochs: Mapping[str, int]
    ) -> PublishedRevisionSet:
        async with self._snapshot(scope, expected_epochs) as snapshot:
            return snapshot.published

    async def revalidate_before_rerank(
        self,
        scope: EffectiveAuthorizationScope,
        candidates: Sequence[RetrievalCandidate],
        expected_epochs: Mapping[str, int],
    ) -> None:
        async with self._snapshot(scope, expected_epochs, candidates) as snapshot:
            snapshot.require(candidates)

    async def revalidate_before_parent_expansion(
        self,
        scope: EffectiveAuthorizationScope,
        selected_candidates: Sequence[EvidenceRef],
        expected_epochs: Mapping[str, int],
    ) -> dict[str, AuthorizedDocument]:
        async with self._snapshot(
            scope, expected_epochs, selected_candidates
        ) as snapshot:
            snapshot.require(selected_candidates)
            return {
                ref.document_id: snapshot.documents[ref.document_id]
                for ref in selected_candidates
            }

    async def revalidate_before_cache_hit(
        self,
        scope: EffectiveAuthorizationScope,
        cached_response: SearchDomainDocsResponse,
        expected_epochs: Mapping[str, int],
    ) -> bool:
        async with self._snapshot(
            scope, expected_epochs, cached_response.evidence_items
        ) as snapshot:
            return all(
                snapshot.permits(item) for item in cached_response.evidence_items
            )

    @asynccontextmanager
    async def revalidate_before_cache_write(
        self,
        scope: EffectiveAuthorizationScope,
        response: SearchDomainDocsResponse,
        expected_epochs: Mapping[str, int],
        write_fence: str,
        *,
        cache: McpEvidenceCacheStore,
    ) -> AsyncIterator[None]:
        # Keep FOR SHARE held through the Redis CAS. An epoch bump cannot commit in between.
        async with self._snapshot(
            scope, expected_epochs, response.evidence_items
        ) as snapshot:
            snapshot.require(response.evidence_items)
            if await cache.get_write_fence() != write_fence:
                raise McpEpochRevokedError
            yield

    async def revalidate_before_publication(
        self,
        scope: EffectiveAuthorizationScope,
        items: Sequence[McpEvidenceItem],
        expected_epochs: Mapping[str, int],
        *,
        cache: McpEvidenceCacheStore | None = None,
        write_fence: str | None = None,
        publication: AsyncExitStack | None = None,
    ) -> None:
        @asynccontextmanager
        async def guard() -> AsyncIterator[None]:
            async with self._snapshot(scope, expected_epochs, items) as snapshot:
                snapshot.require(items)
                if cache is not None and (
                    write_fence is None or await cache.get_write_fence() != write_fence
                ):
                    raise McpEpochRevokedError
                yield

        if publication is not None:
            await publication.enter_async_context(guard())
        else:
            async with guard():
                pass
