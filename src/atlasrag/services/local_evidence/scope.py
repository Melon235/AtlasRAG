"""Shared retrieval scope and safe Milvus filter compilation."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Annotated, Self

from pydantic import (
    BeforeValidator,
    Field,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from atlasrag.domain.base import (
    DEFAULT_RESTRICTED_DOMAIN,
    FrozenModel,
    validate_domain_id,
    validate_ordered_collection_input,
)
from atlasrag.domain.enums import (
    DEFAULT_CLASSIFICATION_RANK,
    ClassificationLevel,
    RetrievalChunkType,
)
from atlasrag.domain.errors import CanonicalDataError, InvariantViolationError
from atlasrag.domain.ingestion.source import (
    derive_revision_id,
    validate_document_id,
    validate_revision_id,
)
from atlasrag.domain.requests import (
    LocalRetrievalRequest,
    ResolvedRetrievalScope,
    StrataScopeFilter,
)
from atlasrag.repositories.postgres.records import StoredDocument
from atlasrag.services.ingestion.mapping import load_document_parse_metadata_envelope
from atlasrag.services.local_evidence.ports import LocalEvidenceUnitOfWorkFactory


class PublishedRevision(FrozenModel):
    """One validated published-current document/revision pair."""

    document_id: StrictStr
    revision_id: StrictStr
    file_name: StrictStr
    source_type: StrictStr
    domain_id: StrictStr = DEFAULT_RESTRICTED_DOMAIN
    classification_rank: Annotated[StrictInt, Field(ge=0, le=3)] = (
        DEFAULT_CLASSIFICATION_RANK
    )
    acl_principals: Annotated[
        tuple[StrictStr, ...],
        BeforeValidator(validate_ordered_collection_input),
    ] = ()

    _document_id = field_validator("document_id")(validate_document_id)
    _revision_id = field_validator("revision_id")(validate_revision_id)
    _domain_id = field_validator("domain_id")(validate_domain_id)


class PublishedRevisionSet(FrozenModel):
    revisions: tuple[PublishedRevision, ...] = ()

    @field_validator("revisions")
    @classmethod
    def _canonical(
        cls, value: tuple[PublishedRevision, ...]
    ) -> tuple[PublishedRevision, ...]:
        ordered = tuple(sorted(value, key=lambda item: item.document_id))
        if len({item.document_id for item in ordered}) != len(ordered):
            raise ValueError("published revision documents must be unique")
        return ordered

    @property
    def pairs(self) -> tuple[tuple[str, str], ...]:
        return tuple((item.document_id, item.revision_id) for item in self.revisions)

    @model_validator(mode="after")
    def _unique_revisions(self) -> Self:
        if len({item.revision_id for item in self.revisions}) != len(self.revisions):
            raise ValueError("published revisions must be unique")
        return self

    def contains(self, document_id: str, revision_id: str) -> bool:
        return (document_id, revision_id) in set(self.pairs)


class PublishedRevisionSnapshotService:
    """Read the published-current revision manifest from canonical PostgreSQL."""

    def __init__(self, uow_factory: LocalEvidenceUnitOfWorkFactory) -> None:
        self._uow_factory = uow_factory

    async def load(self) -> PublishedRevisionSet:
        async with self._uow_factory() as unit:
            documents = await unit.documents.list()
        return self.from_documents(documents)

    @staticmethod
    def from_documents(documents: tuple[StoredDocument, ...]) -> PublishedRevisionSet:
        """Validate documents already read inside a caller-owned snapshot."""
        revisions: list[PublishedRevision] = []
        for stored in documents:
            document = StoredDocument.model_validate(stored)
            if document.current_revision_id is None:
                continue
            try:
                envelope = load_document_parse_metadata_envelope(document)
                slot = envelope.current
                if (
                    slot is None
                    or document.current_revision_id != slot.revision_id
                    or document.current_content_hash is None
                    or document.current_pipeline_fingerprint is None
                    or derive_revision_id(
                        document.document_id,
                        document.current_content_hash,
                        document.current_pipeline_fingerprint,
                    )
                    != document.current_revision_id
                ):
                    raise CanonicalDataError
                revisions.append(
                    PublishedRevision(
                        document_id=document.document_id,
                        revision_id=document.current_revision_id,
                        file_name=document.file_name,
                        source_type=document.source_type.value,
                        domain_id=document.domain_id,
                        classification_rank=document.classification_rank,
                        acl_principals=document.acl_principals,
                    )
                )
            except (CanonicalDataError, ValueError):
                raise CanonicalDataError from None
        return PublishedRevisionSet(revisions=tuple(revisions))


class RetrievalScopeBuilder:
    """Build the one deterministic scope shared by Dense and BM25."""

    def build(
        self,
        request: LocalRetrievalRequest,
        *,
        authorized_domains: tuple[str, ...] | None = None,
        classification_ceiling: ClassificationLevel | None = None,
    ) -> ResolvedRetrievalScope:
        request = LocalRetrievalRequest.model_validate(request)
        if authorized_domains is not None and not authorized_domains:
            raise InvariantViolationError
        if (authorized_domains is None) != (classification_ceiling is None):
            raise InvariantViolationError
        filters = request.filters
        return ResolvedRetrievalScope(
            file_name=None if filters is None else filters.file_name,
            source_type=None if filters is None else filters.source_type,
            sheet_name=None if filters is None else filters.sheet_name,
            chunk_types=(
                RetrievalChunkType.TEXT_CHILD,
                RetrievalChunkType.TABLE,
            ),
            authorized_domains=authorized_domains,
            classification_ceiling=classification_ceiling,
        )

    def build_strata_scope(
        self,
        strata_filter: StrataScopeFilter,
        *,
        authorized_domains: tuple[str, ...],
        classification_ceiling: ClassificationLevel,
    ) -> ResolvedRetrievalScope:
        if strata_filter is None:
            raise InvariantViolationError
        try:
            return ResolvedRetrievalScope(
                strata_filter=strata_filter,
                authorized_domains=authorized_domains,
                classification_ceiling=classification_ceiling,
                chunk_types=(RetrievalChunkType.TEXT_CHILD,),
            )
        except ValueError:
            raise InvariantViolationError from None


@dataclass(frozen=True)
class CompiledRetrievalFilter:
    expression: str
    empty: bool
    published_revisions: int


def _literal(value: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("filter value must be nonempty text without NUL")
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class RetrievalFilterCompiler:
    """Compile only the closed allowlist into a safe Milvus expression."""

    def compile(
        self,
        scope: ResolvedRetrievalScope,
        published: PublishedRevisionSet,
    ) -> CompiledRetrievalFilter:
        if scope.authorized_domains is not None and not scope.authorized_domains:
            raise InvariantViolationError
        if (scope.authorized_domains is None) != (scope.classification_ceiling is None):
            raise InvariantViolationError
        scope = ResolvedRetrievalScope.model_validate(scope)
        published = PublishedRevisionSet.model_validate(published)
        if not published.revisions:
            return CompiledRetrievalFilter("", True, 0)
        clauses: list[str] = []
        if scope.file_name is not None:
            clauses.append(f"file_name == {_literal(scope.file_name)}")
        if scope.source_type is not None:
            clauses.append(f"source_type == {_literal(scope.source_type.value)}")
        if scope.sheet_name is not None:
            clauses.append(
                'structured_metadata["provenance"]["sheet_name"] == '
                f"{_literal(scope.sheet_name)}"
            )
        if (
            scope.authorized_domains is not None
            and scope.classification_ceiling is not None
        ):
            domains = ", ".join(
                _literal(domain_id) for domain_id in scope.authorized_domains
            )
            clauses.append(f"domain_id in [{domains}]")
            clauses.append(
                f"classification_rank <= {scope.classification_ceiling.classification_rank()}"
            )
        chunk_types = ", ".join(_literal(item.value) for item in scope.chunk_types)
        clauses.append(f"chunk_type in [{chunk_types}]")
        published_clause = " or ".join(
            "(document_id == "
            f"{_literal(document_id)} and revision_id == {_literal(revision_id)})"
            for document_id, revision_id in published.pairs
        )
        clauses.append(f"({published_clause})")
        strata = scope.strata_filter
        if strata is not None:
            constraints = (
                ("section_role", strata.section_roles),
                ("doc_id", strata.logical_doc_ids),
                ("kep_status", strata.kep_statuses),
            )
            if any(values == () for _, values in constraints):
                return CompiledRetrievalFilter("", True, 0)
            prefix = 'structured_metadata["strata"]'
            ts = strata.target_commit_ts
            clauses.extend(
                (
                    f'{prefix}["valid_from_ts"] <= {ts}',
                    f'{prefix}["valid_to_ts"] > {ts}',
                )
            )
            for field, values in constraints:
                if values is not None:
                    literals = ", ".join(_literal(value) for value in values)
                    clauses.append(f'{prefix}["{field}"] in [{literals}]')
        return CompiledRetrievalFilter(
            " and ".join(clauses), False, len(published.revisions)
        )
