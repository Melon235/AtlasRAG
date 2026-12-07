"""Immutable Stage 13 zero-trust MCP security, scope, and evidence contracts."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    BeforeValidator,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from atlasrag._canonical import canonical_sha256, validate_unicode_scalar_text
from atlasrag.domain.base import (
    FrozenModel,
    StrictReal,
    validate_ordered_collection_input,
    validate_string_enum_input,
)
from atlasrag.domain.base import (
    validate_domain_id as validate_domain_id,
)
from atlasrag.domain.enums import (
    ClassificationLevel as ClassificationLevel,
)
from atlasrag.domain.enums import (
    EvidenceType,
)
from atlasrag.domain.enums import (
    classification_rank as classification_rank,
)
from atlasrag.domain.enums import (
    min_classification as min_classification,
)
from atlasrag.domain.evidence import LocalProvenance, SourceAnchor
from atlasrag.domain.ingestion.source import (
    validate_document_id,
    validate_revision_id,
    validate_sha256_hex,
)
from atlasrag.domain.requests import QueryFilters

_CITATION_ID_PATTERN = r"^L[1-9][0-9]*$"
_MCP_SESSION_ID_PATTERN = r"^mcp_[A-Za-z0-9_-]{8,96}$"


class McpResponseStatus(StrEnum):
    """Deterministic top-level MCP tool response statuses."""

    OK = "OK"
    EMPTY = "EMPTY"
    DENIED = "DENIED"
    DEGRADED = "DEGRADED"


class McpReasonCode(StrEnum):
    """Deterministic MCP outcome and failure reason codes."""

    AUTHORIZED_LOCAL_EVIDENCE = "AUTHORIZED_LOCAL_EVIDENCE"
    AUTHORIZED_EMPTY_RETRIEVAL = "AUTHORIZED_EMPTY_RETRIEVAL"
    INSUFFICIENT_LOCAL_EVIDENCE = "INSUFFICIENT_LOCAL_EVIDENCE"
    AMBIGUOUS_LOCAL_EVIDENCE = "AMBIGUOUS_LOCAL_EVIDENCE"
    UNAUTHENTICATED = "UNAUTHENTICATED"
    AUTHORIZATION_DENIED = "AUTHORIZATION_DENIED"
    INVALID_SCOPE_OR_VERSION = "INVALID_SCOPE_OR_VERSION"
    RUNTIME_BLOCKED_OR_NOT_READY = "RUNTIME_BLOCKED_OR_NOT_READY"
    INFRASTRUCTURE_OR_EPOCH_FAILURE = "INFRASTRUCTURE_OR_EPOCH_FAILURE"


class McpCacheStatus(StrEnum):
    """MCP evidence cache disposition."""

    HIT = "HIT"
    MISS = "MISS"
    BYPASSED = "BYPASSED"


_ClassificationLevelInput = Annotated[
    ClassificationLevel, BeforeValidator(validate_string_enum_input)
]
_EvidenceTypeInput = Annotated[
    EvidenceType, BeforeValidator(validate_string_enum_input)
]
_McpResponseStatusInput = Annotated[
    McpResponseStatus, BeforeValidator(validate_string_enum_input)
]
_McpReasonCodeInput = Annotated[
    McpReasonCode, BeforeValidator(validate_string_enum_input)
]
_McpCacheStatusInput = Annotated[
    McpCacheStatus, BeforeValidator(validate_string_enum_input)
]


def _validate_nonblank(value: str) -> str:
    cleaned = validate_unicode_scalar_text(value)
    if not cleaned.strip():
        raise ValueError("must not be blank")
    return cleaned


def _validate_optional_nonblank(value: str | None) -> str | None:
    if value is not None:
        return _validate_nonblank(value)
    return None


def _canonical_sorted_domains(value: tuple[str, ...]) -> tuple[str, ...]:
    validated = [validate_domain_id(item) for item in value]
    return tuple(sorted(set(validated)))


def _canonical_sorted_nonblank(value: tuple[str, ...]) -> tuple[str, ...]:
    validated = [_validate_nonblank(item) for item in value]
    return tuple(sorted(set(validated)))


def compute_acl_scope_hash(
    effective_domains: tuple[str, ...],
    classification_ceiling: ClassificationLevel,
    acl_principals: tuple[str, ...],
) -> str:
    """Return deterministic SHA-256 over effective authorization scope."""

    payload: dict[str, object] = {
        "effective_domains": sorted(set(effective_domains)),
        "classification_ceiling": classification_ceiling.value,
        "acl_principals": sorted(set(acl_principals)),
    }
    return canonical_sha256(payload)


class PrincipalContext(FrozenModel):
    """Server-verified zero-trust enterprise caller identity and grants."""

    principal_id: StrictStr
    issuer: StrictStr
    subject: StrictStr
    authorized_domains: Annotated[
        tuple[StrictStr, ...],
        BeforeValidator(validate_ordered_collection_input),
    ]
    classification_ceiling: _ClassificationLevelInput
    principal_roles: Annotated[
        tuple[StrictStr, ...],
        BeforeValidator(validate_ordered_collection_input),
    ] = ()
    token_id: StrictStr | None = None
    issued_at_epoch_seconds: Annotated[StrictInt, Field(gt=0)]
    expires_at_epoch_seconds: Annotated[StrictInt, Field(gt=0)]
    auth_method: StrictStr

    _nonblank_required = field_validator(
        "principal_id", "issuer", "subject", "auth_method"
    )(_validate_nonblank)
    _nonblank_token_id = field_validator("token_id")(_validate_optional_nonblank)

    @field_validator("authorized_domains")
    @classmethod
    def _valid_domains(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _canonical_sorted_domains(value)

    @field_validator("principal_roles")
    @classmethod
    def _valid_roles(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _canonical_sorted_nonblank(value)

    @property
    def acl_principals(self) -> tuple[str, ...]:
        """Return sorted unique ACL principals representing this caller."""

        return tuple(sorted({self.principal_id, *self.principal_roles}))


class DocumentVersionConstraints(FrozenModel):
    """Optional logical document/version/revision narrowing constraints."""

    document_id: StrictStr | None = None
    document_version: StrictStr | None = None
    revision_id: StrictStr | None = None

    @field_validator("document_id")
    @classmethod
    def _valid_document_id(cls, value: str | None) -> str | None:
        if value is not None:
            return validate_document_id(value)
        return None

    _valid_document_version = field_validator("document_version")(
        _validate_optional_nonblank
    )

    @field_validator("revision_id")
    @classmethod
    def _valid_revision_id(cls, value: str | None) -> str | None:
        if value is not None:
            return validate_revision_id(value)
        return None


class McpTraceCorrelation(FrozenModel):
    """Optional non-authoritative trace correlation metadata."""

    correlation_id: Annotated[StrictStr, Field(min_length=1, max_length=128)] | None = (
        None
    )
    mcp_session_id: (
        Annotated[StrictStr, Field(pattern=_MCP_SESSION_ID_PATTERN)] | None
    ) = None

    _nonblank_correlation_id = field_validator("correlation_id")(
        _validate_optional_nonblank
    )


class SearchDomainDocsRequest(FrozenModel):
    """Strict request contract for the local-only `search_domain_docs` MCP tool."""

    query: Annotated[StrictStr, Field(min_length=1, max_length=4096)]
    requested_domains: (
        Annotated[
            tuple[StrictStr, ...],
            BeforeValidator(validate_ordered_collection_input),
            Field(max_length=32),
        ]
        | None
    ) = None
    requested_max_classification: _ClassificationLevelInput | None = None
    max_evidence: Annotated[StrictInt, Field(ge=1, le=5)] = 5
    document_version_constraints: DocumentVersionConstraints | None = None
    filters: QueryFilters | None = None
    bypass_cache: StrictBool = False
    trace_correlation: McpTraceCorrelation | None = None

    _nonblank_query = field_validator("query")(_validate_nonblank)

    @field_validator("requested_domains")
    @classmethod
    def _validate_requested_domains(
        cls, value: tuple[str, ...] | None
    ) -> tuple[str, ...] | None:
        if value is None:
            return None
        return tuple(validate_domain_id(item) for item in value)


class EffectiveAuthorizationScope(FrozenModel):
    """Server-resolved non-empty authorization scope used for pre-filtering and caching."""

    principal_id: StrictStr
    effective_domains: Annotated[
        tuple[StrictStr, ...],
        BeforeValidator(validate_ordered_collection_input),
    ]
    classification_ceiling: _ClassificationLevelInput
    acl_principals: Annotated[
        tuple[StrictStr, ...],
        BeforeValidator(validate_ordered_collection_input),
    ]
    scope_hash: StrictStr

    _nonblank_principal = field_validator("principal_id")(_validate_nonblank)

    @field_validator("effective_domains")
    @classmethod
    def _nonempty_valid_domains(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        normalized = _canonical_sorted_domains(value)
        if not normalized:
            raise ValueError("effective_domains must not be empty")
        return normalized

    @field_validator("acl_principals")
    @classmethod
    def _nonempty_acl_principals(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        normalized = _canonical_sorted_nonblank(value)
        if not normalized:
            raise ValueError("acl_principals must not be empty")
        return normalized

    @field_validator("scope_hash")
    @classmethod
    def _valid_scope_hash(cls, value: str) -> str:
        return validate_sha256_hex(value, "scope_hash")

    @model_validator(mode="after")
    def _validate_principal_and_hash(self) -> Self:
        if self.principal_id not in self.acl_principals:
            raise ValueError("acl_principals must include principal_id")
        expected_hash = compute_acl_scope_hash(
            self.effective_domains,
            self.classification_ceiling,
            self.acl_principals,
        )
        if self.scope_hash != expected_hash:
            raise ValueError("scope_hash does not match effective scope components")
        return self


EffectiveScope = EffectiveAuthorizationScope


class McpScopeDeniedError(Exception):
    """Fail-closed authorization or scope validation rejection."""

    _ALLOWED_REASONS = frozenset(
        {
            McpReasonCode.AUTHORIZATION_DENIED,
            McpReasonCode.INVALID_SCOPE_OR_VERSION,
        }
    )

    def __init__(self, reason_code: McpReasonCode, safe_message: str) -> None:
        if reason_code not in self._ALLOWED_REASONS:
            raise ValueError(f"unsupported scope denial reason: {reason_code}")
        self.reason_code = reason_code
        self.safe_message = safe_message
        super().__init__(reason_code, safe_message)


def resolve_effective_scope(
    principal: PrincipalContext,
    request: SearchDomainDocsRequest,
    *,
    reject_unauthorized_domains: bool = True,
) -> EffectiveAuthorizationScope:
    """Resolve fail-closed authorization scope from verified principal and request."""

    principal = PrincipalContext.model_validate(principal)
    request = SearchDomainDocsRequest.model_validate(request)

    if not principal.authorized_domains:
        raise McpScopeDeniedError(
            McpReasonCode.AUTHORIZATION_DENIED,
            "Caller has no authorized domains.",
        )

    authorized_set = set(principal.authorized_domains)
    if request.requested_domains is None:
        effective_domains = principal.authorized_domains
    elif not request.requested_domains:
        # Fail-closed: explicit empty [] never expands to all authorized_domains.
        raise McpScopeDeniedError(
            McpReasonCode.AUTHORIZATION_DENIED,
            "Explicit empty requested_domains is denied.",
        )
    else:
        requested_unique = tuple(sorted(set(request.requested_domains)))
        unauthorized = [item for item in requested_unique if item not in authorized_set]
        if unauthorized and reject_unauthorized_domains:
            raise McpScopeDeniedError(
                McpReasonCode.AUTHORIZATION_DENIED,
                "Requested domain scope is not authorized.",
            )
        effective_domains = tuple(
            item for item in requested_unique if item in authorized_set
        )
        if not effective_domains:
            raise McpScopeDeniedError(
                McpReasonCode.AUTHORIZATION_DENIED,
                "Requested domain scope has no authorized intersection.",
            )

    effective_ceiling = min_classification(
        principal.classification_ceiling,
        request.requested_max_classification,
    )
    acl_principals = principal.acl_principals
    scope_hash = compute_acl_scope_hash(
        effective_domains,
        effective_ceiling,
        acl_principals,
    )
    return EffectiveAuthorizationScope(
        principal_id=principal.principal_id,
        effective_domains=effective_domains,
        classification_ceiling=effective_ceiling,
        acl_principals=acl_principals,
        scope_hash=scope_hash,
    )


class McpRankingMetadata(FrozenModel):
    """Per-evidence ranking scores retained for auditability."""

    rank: Annotated[StrictInt, Field(ge=1)]
    dense_score: StrictReal | None = None
    bm25_score: StrictReal | None = None
    fusion_score: StrictReal | None = None
    rerank_score: StrictReal | None = None


class McpEvidenceItem(FrozenModel):
    """Canonical authorized local evidence item exposed by `search_domain_docs`."""

    citation_id: Annotated[StrictStr, Field(pattern=_CITATION_ID_PATTERN)]
    document_id: StrictStr
    asset_id: StrictStr | None = None
    document_version: StrictStr
    revision_id: StrictStr
    chunk_id: StrictStr
    context_id: StrictStr
    domain_id: StrictStr
    classification: _ClassificationLevelInput
    file_name: StrictStr
    relative_source_path: StrictStr
    evidence_type: _EvidenceTypeInput
    section_path: Annotated[
        tuple[StrictStr, ...],
        BeforeValidator(validate_ordered_collection_input),
    ]
    source_anchor: SourceAnchor | None = None
    content: Annotated[StrictStr, Field(min_length=1, max_length=16384)]
    content_hash: StrictStr
    ranking_metadata: McpRankingMetadata

    _nonblank_required = field_validator(
        "document_version", "chunk_id", "context_id", "file_name"
    )(_validate_nonblank)
    _nonblank_asset = field_validator("asset_id")(_validate_optional_nonblank)

    @field_validator("document_id")
    @classmethod
    def _valid_document_id(cls, value: str) -> str:
        return validate_document_id(value)

    @field_validator("revision_id")
    @classmethod
    def _valid_revision_id(cls, value: str) -> str:
        return validate_revision_id(value)

    @field_validator("domain_id")
    @classmethod
    def _valid_domain_id(cls, value: str) -> str:
        return validate_domain_id(value)

    @field_validator("relative_source_path")
    @classmethod
    def _canonical_relative_source_path(cls, value: str) -> str:
        return LocalProvenance._canonical_relative_source_path(value)

    @field_validator("section_path")
    @classmethod
    def _nonblank_section_path(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        for part in value:
            _validate_nonblank(part)
        return value

    @field_validator("content")
    @classmethod
    def _valid_content(cls, value: str) -> str:
        cleaned = validate_unicode_scalar_text(value)
        if not cleaned:
            raise ValueError("content must not be empty")
        return cleaned

    @field_validator("content_hash")
    @classmethod
    def _valid_content_hash(cls, value: str) -> str:
        return validate_sha256_hex(value, "content_hash")

    @model_validator(mode="after")
    def _enforce_honest_text_parent_anchor(self) -> Self:
        if (
            self.evidence_type is EvidenceType.TEXT_PARENT
            and self.source_anchor is not None
        ):
            raise ValueError("TEXT_PARENT evidence must keep source_anchor=None")
        return self


_OK_REASONS = frozenset({McpReasonCode.AUTHORIZED_LOCAL_EVIDENCE})
_EMPTY_REASONS = frozenset(
    {
        McpReasonCode.AUTHORIZED_EMPTY_RETRIEVAL,
        McpReasonCode.INSUFFICIENT_LOCAL_EVIDENCE,
        McpReasonCode.AMBIGUOUS_LOCAL_EVIDENCE,
    }
)
_DENIED_REASONS = frozenset(
    {
        McpReasonCode.UNAUTHENTICATED,
        McpReasonCode.AUTHORIZATION_DENIED,
        McpReasonCode.INVALID_SCOPE_OR_VERSION,
    }
)
_DEGRADED_REASONS = frozenset(
    {
        McpReasonCode.RUNTIME_BLOCKED_OR_NOT_READY,
        McpReasonCode.INFRASTRUCTURE_OR_EPOCH_FAILURE,
    }
)


class SearchDomainDocsResponse(FrozenModel):
    """Structured fail-closed response contract for `search_domain_docs`."""

    status: _McpResponseStatusInput
    reason_code: _McpReasonCodeInput
    trace_id: StrictStr
    cache_status: _McpCacheStatusInput
    web_invoked: Literal[False] = False
    boundary_notice: StrictStr | None = None
    evidence_items: Annotated[
        tuple[McpEvidenceItem, ...],
        BeforeValidator(validate_ordered_collection_input),
        Field(max_length=5),
    ] = ()

    _nonblank_trace_id = field_validator("trace_id")(_validate_nonblank)
    _nonblank_notice = field_validator("boundary_notice")(_validate_optional_nonblank)

    @model_validator(mode="after")
    def _validate_status_matrix(self) -> Self:
        if self.status is McpResponseStatus.OK:
            if self.reason_code not in _OK_REASONS:
                raise ValueError("OK status requires AUTHORIZED_LOCAL_EVIDENCE")
            if not self.evidence_items:
                raise ValueError("OK status requires at least one evidence item")
            citation_ids = [item.citation_id for item in self.evidence_items]
            if len(citation_ids) != len(set(citation_ids)):
                raise ValueError("evidence_items citation_id values must be unique")
            return self

        if self.evidence_items:
            raise ValueError(
                f"{self.status.value} status must have empty evidence_items"
            )

        if self.status is McpResponseStatus.EMPTY:
            if self.reason_code not in _EMPTY_REASONS:
                raise ValueError(
                    "EMPTY status requires an authorized empty/insufficiency reason"
                )
        elif self.status is McpResponseStatus.DENIED:
            if self.reason_code not in _DENIED_REASONS:
                raise ValueError("DENIED status requires an auth/scope denial reason")
            if self.cache_status is McpCacheStatus.HIT:
                raise ValueError("DENIED response must never report cache HIT")
        elif self.status is McpResponseStatus.DEGRADED:
            if self.reason_code not in _DEGRADED_REASONS:
                raise ValueError("DEGRADED status requires a runtime/infra reason")
            if self.cache_status is McpCacheStatus.HIT:
                raise ValueError("DEGRADED response must never report cache HIT")

        return self
