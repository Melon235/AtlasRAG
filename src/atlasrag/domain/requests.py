"""Typed request and retrieval-scope contracts."""

from __future__ import annotations

from typing import Annotated, Self

from pydantic import (
    BeforeValidator,
    Field,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from atlasrag._canonical import validate_unicode_scalar_text
from atlasrag.domain.base import (
    FrozenModel,
    validate_domain_id,
    validate_ordered_collection_input,
    validate_string_enum_input,
)
from atlasrag.domain.enums import (
    ClassificationLevel,
    RetrievalChunkType,
    SourceType,
)
from atlasrag.domain.indexing.models import StrataSectionRole

_SourceTypeInput = Annotated[SourceType, BeforeValidator(validate_string_enum_input)]
_RetrievalChunkTypeInput = Annotated[
    RetrievalChunkType, BeforeValidator(validate_string_enum_input)
]
_ClassificationLevelInput = Annotated[
    ClassificationLevel, BeforeValidator(validate_string_enum_input)
]


def _validate_nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return validate_unicode_scalar_text(value)


def _validate_optional_nonblank(value: str | None) -> str | None:
    if value is not None:
        _validate_nonblank(value)
    return value


def _validate_chunk_types(
    value: tuple[RetrievalChunkType, ...],
) -> tuple[RetrievalChunkType, ...]:
    if not value:
        raise ValueError("chunk_types must not be empty")
    if len(value) != len(set(value)):
        raise ValueError("chunk_types must not contain duplicates")
    return value


class QueryFilters(FrozenModel):
    """Explicit user-facing metadata filter allowlist."""

    file_name: StrictStr | None = None
    source_type: _SourceTypeInput | None = None
    sheet_name: StrictStr | None = None

    _nonblank_optional_strings = field_validator("file_name", "sheet_name")(
        _validate_optional_nonblank
    )


class UserTurnRequest(FrozenModel):
    """Raw immutable request admitted at the user/session boundary."""

    session_id: StrictStr
    query: StrictStr
    filters: QueryFilters | None = None

    @field_validator("session_id")
    @classmethod
    def _canonical_session_id(cls, value: str) -> str:
        return _validate_nonblank(value).strip()

    _nonblank_query = field_validator("query")(_validate_nonblank)


class LocalRetrievalRequest(FrozenModel):
    """Input to local retrieval after query construction."""

    original_query: StrictStr
    retrieval_query: StrictStr
    filters: QueryFilters | None = None

    _nonblank_queries = field_validator("original_query", "retrieval_query")(
        _validate_nonblank
    )


class InternalRetrievalFilters(FrozenModel):
    """Minimal internal-only retrieval constraints."""

    chunk_types: (
        Annotated[
            tuple[_RetrievalChunkTypeInput, ...],
            BeforeValidator(validate_ordered_collection_input),
        ]
        | None
    ) = None

    @field_validator("chunk_types")
    @classmethod
    def _nonempty_unique_chunk_types(
        cls, value: tuple[RetrievalChunkType, ...] | None
    ) -> tuple[RetrievalChunkType, ...] | None:
        if value is not None:
            _validate_chunk_types(value)
        return value


class StrataScopeFilter(FrozenModel):
    """Trusted time and metadata constraints for Strata children."""

    target_commit_ts: Annotated[StrictInt, Field(ge=-(2**63), lt=2**63)]
    section_roles: (
        Annotated[
            tuple[StrataSectionRole, ...],
            BeforeValidator(validate_ordered_collection_input),
        ]
        | None
    ) = None
    logical_doc_ids: (
        Annotated[
            tuple[StrictStr, ...], BeforeValidator(validate_ordered_collection_input)
        ]
        | None
    ) = None
    kep_statuses: (
        Annotated[
            tuple[StrictStr, ...], BeforeValidator(validate_ordered_collection_input)
        ]
        | None
    ) = None

    @field_validator("logical_doc_ids", "kep_statuses")
    @classmethod
    def _nonblank_values(cls, values: tuple[str, ...] | None) -> tuple[str, ...] | None:
        if values is None:
            return None
        return tuple(_validate_nonblank(value) for value in values)


class ResolvedRetrievalScope(FrozenModel):
    """Flattened deterministic scope consumed by all retrieval branches."""

    file_name: StrictStr | None = None
    source_type: _SourceTypeInput | None = None
    sheet_name: StrictStr | None = None
    chunk_types: Annotated[
        tuple[_RetrievalChunkTypeInput, ...],
        BeforeValidator(validate_ordered_collection_input),
    ]
    authorized_domains: (
        Annotated[
            tuple[StrictStr, ...],
            BeforeValidator(validate_ordered_collection_input),
        ]
        | None
    ) = None
    classification_ceiling: _ClassificationLevelInput | None = None
    strata_filter: StrataScopeFilter | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    _nonblank_optional_strings = field_validator("file_name", "sheet_name")(
        _validate_optional_nonblank
    )
    _nonempty_unique_chunk_types = field_validator("chunk_types")(_validate_chunk_types)

    @field_validator("authorized_domains")
    @classmethod
    def _validate_authorized_domains(
        cls, value: tuple[str, ...] | None
    ) -> tuple[str, ...] | None:
        if value is None:
            return None
        normalized = tuple(sorted({validate_domain_id(item) for item in value}))
        if not normalized:
            raise ValueError("authorized_domains must not be empty when provided")
        return normalized

    @model_validator(mode="after")
    def _validate_acl_pair(self) -> Self:
        if (self.authorized_domains is None) != (self.classification_ceiling is None):
            raise ValueError(
                "authorized_domains and classification_ceiling must both be set or both be None"
            )
        if self.strata_filter is not None and (
            self.authorized_domains is None
            or self.classification_ceiling is None
            or self.chunk_types != (RetrievalChunkType.TEXT_CHILD,)
        ):
            raise ValueError(
                "Strata scope requires authorized domains, clearance and text children"
            )
        return self
