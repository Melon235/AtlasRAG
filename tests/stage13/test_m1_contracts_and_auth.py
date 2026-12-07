"""Unit tests for Stage 13 M1 security contracts, McpConfig, and Fail-Closed auth."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from collections.abc import MutableMapping
from math import inf, nan
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from atlasrag.domain import (
    ClassificationLevel,
    DocumentVersionConstraints,
    EffectiveAuthorizationScope,
    McpCacheStatus,
    McpEvidenceItem,
    McpRankingMetadata,
    McpReasonCode,
    McpResponseStatus,
    McpScopeDeniedError,
    McpTraceCorrelation,
    PrincipalContext,
    SearchDomainDocsRequest,
    SearchDomainDocsResponse,
    compute_acl_scope_hash,
    resolve_effective_scope,
)
from atlasrag.domain.enums import EvidenceType, SourceType
from atlasrag.domain.errors import ConfigurationError
from atlasrag.domain.evidence import SourceAnchor
from atlasrag.domain.requests import QueryFilters
from atlasrag.mcp.auth import (
    JwtPrincipalResolver,
    McpAuthenticationError,
    McpAuthMiddleware,
    bound_principal_context,
    get_current_principal,
)
from atlasrag.mcp.config import McpAuthMode, McpConfig, load_mcp_config

_TEST_SECRET = "super-secret-hs256-signing-key-at-least-32-bytes"
_DOC_ID = "doc_" + "a" * 64
_REV_ID = "rev_" + "b" * 64
_CONTENT_HASH = "c" * 64


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _make_hs256_jwt(
    payload: dict[str, Any],
    *,
    secret: str = _TEST_SECRET,
    header_override: dict[str, Any] | None = None,
) -> str:
    header: dict[str, Any] = {"alg": "HS256", "typ": "JWT"}
    if header_override is not None:
        header.update(header_override)
    header_b64 = _b64url(
        json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    payload_b64 = _b64url(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header_b64}.{payload_b64}.{_b64url(sig)}"


def _hs256_config(**changes: object) -> McpConfig:
    values: dict[str, object] = {
        "enabled": True,
        "auth_mode": McpAuthMode.HS256_SHARED_SECRET,
        "issuer": "https://idp.internal.example",
        "audience": "atlasrag-mcp",
        "hs256_secret": _TEST_SECRET,
    }
    values.update(changes)
    return McpConfig.model_validate(values)


def _sample_principal(**changes: object) -> PrincipalContext:
    values: dict[str, object] = {
        "principal_id": "user-alice",
        "issuer": "https://idp.internal.example",
        "subject": "user-alice",
        "authorized_domains": ("finance", "hr"),
        "classification_ceiling": ClassificationLevel.CONFIDENTIAL,
        "principal_roles": ("role-analyst",),
        "token_id": "jti-1",
        "issued_at_epoch_seconds": 999,
        "expires_at_epoch_seconds": 2_000_000_000,
        "auth_method": "HS256_SHARED_SECRET",
    }
    values.update(changes)
    return PrincipalContext.model_validate(values)


def _sample_evidence_item(**changes: object) -> McpEvidenceItem:
    values: dict[str, object] = {
        "citation_id": "L1",
        "document_id": _DOC_ID,
        "asset_id": "asset-001",
        "document_version": "v1.2",
        "revision_id": _REV_ID,
        "chunk_id": "chunk-1",
        "context_id": "parent-1",
        "domain_id": "finance",
        "classification": ClassificationLevel.INTERNAL,
        "file_name": "policy.pdf",
        "relative_source_path": "finance/policy.pdf",
        "evidence_type": EvidenceType.TEXT_PARENT,
        "section_path": ("Section 1",),
        "source_anchor": None,
        "content": "Authorized local policy text.",
        "content_hash": _CONTENT_HASH,
        "ranking_metadata": McpRankingMetadata(
            rank=1,
            dense_score=0.81,
            bm25_score=0.62,
            fusion_score=0.75,
            rerank_score=0.88,
        ),
    }
    values.update(changes)
    return McpEvidenceItem.model_validate(values)


def test_mcp_contracts_are_frozen_forbid_extras_and_reject_surrogates() -> None:
    principal = _sample_principal()
    assert principal.authorized_domains == ("finance", "hr")
    assert principal.acl_principals == ("role-analyst", "user-alice")

    with pytest.raises(ValidationError, match="frozen"):
        setattr(principal, "principal_id", "mutated")

    with pytest.raises(ValidationError, match="Extra inputs"):
        SearchDomainDocsRequest.model_validate(
            {"query": "revenue guidance", "unexpected": True}
        )

    with pytest.raises(ValidationError, match="surrogate"):
        SearchDomainDocsRequest(query="bad \ud800 text")

    with pytest.raises(ValidationError):
        McpRankingMetadata(rank=1, rerank_score=nan)
    with pytest.raises(ValidationError):
        McpRankingMetadata(rank=1, dense_score=inf)


def test_response_contract_enforces_web_invoked_false_and_honest_anchors() -> None:
    item = _sample_evidence_item()
    ok_resp = SearchDomainDocsResponse(
        status=McpResponseStatus.OK,
        reason_code=McpReasonCode.AUTHORIZED_LOCAL_EVIDENCE,
        trace_id="trace-ok-1",
        cache_status=McpCacheStatus.MISS,
        evidence_items=(item,),
    )
    assert ok_resp.web_invoked is False

    with pytest.raises(ValidationError):
        SearchDomainDocsResponse.model_validate(
            {
                "status": "OK",
                "reason_code": "AUTHORIZED_LOCAL_EVIDENCE",
                "trace_id": "trace-bad-web",
                "cache_status": "MISS",
                "web_invoked": True,
                "evidence_items": [item.model_dump(mode="json")],
            }
        )

    # TEXT_PARENT must never forge source_anchor; TABLE retains real SourceAnchor.
    with pytest.raises(ValidationError, match="TEXT_PARENT"):
        _sample_evidence_item(
            evidence_type=EvidenceType.TEXT_PARENT,
            source_anchor=SourceAnchor(page_number=3),
        )
    table_item = _sample_evidence_item(
        evidence_type=EvidenceType.TABLE,
        source_anchor=SourceAnchor(sheet_name="Summary", cell_range="A1:C5"),
    )
    assert table_item.source_anchor is not None

    # Status / reason_code / evidence_items consistency matrix.
    with pytest.raises(ValidationError):
        SearchDomainDocsResponse(
            status=McpResponseStatus.OK,
            reason_code=McpReasonCode.AUTHORIZED_LOCAL_EVIDENCE,
            trace_id="trace-empty-ok",
            cache_status=McpCacheStatus.MISS,
            evidence_items=(),
        )
    with pytest.raises(ValidationError):
        SearchDomainDocsResponse(
            status=McpResponseStatus.DENIED,
            reason_code=McpReasonCode.UNAUTHENTICATED,
            trace_id="trace-denied-items",
            cache_status=McpCacheStatus.MISS,
            evidence_items=(item,),
        )
    with pytest.raises(ValidationError):
        SearchDomainDocsResponse(
            status=McpResponseStatus.DENIED,
            reason_code=McpReasonCode.AUTHORIZATION_DENIED,
            trace_id="trace-denied-hit",
            cache_status=McpCacheStatus.HIT,
            evidence_items=(),
        )
    insufficient_resp = SearchDomainDocsResponse(
        status=McpResponseStatus.EMPTY,
        reason_code=McpReasonCode.INSUFFICIENT_LOCAL_EVIDENCE,
        trace_id="trace-insufficient",
        cache_status=McpCacheStatus.MISS,
        boundary_notice="Local knowledge base lacked sufficient evidence.",
        evidence_items=(),
    )
    assert insufficient_resp.web_invoked is False

    with pytest.raises(ValidationError):
        SearchDomainDocsResponse(
            status=McpResponseStatus.EMPTY,
            reason_code=McpReasonCode.AUTHORIZED_LOCAL_EVIDENCE,
            trace_id="trace-bad-empty-reason",
            cache_status=McpCacheStatus.MISS,
            evidence_items=(),
        )


def test_effective_scope_resolution_and_fail_closed_domain_semantics() -> None:
    principal = _sample_principal(
        authorized_domains=("hr", "finance"),
        classification_ceiling=ClassificationLevel.CONFIDENTIAL,
    )

    # Omitted requested_domains -> all authorized_domains, sorted canonically.
    req_omitted = SearchDomainDocsRequest(
        query="benefits",
        requested_domains=None,
        requested_max_classification=ClassificationLevel.RESTRICTED,
        document_version_constraints=DocumentVersionConstraints(
            document_id=_DOC_ID,
            document_version="v1",
            revision_id=_REV_ID,
        ),
        filters=QueryFilters(file_name="benefits.pdf", source_type=SourceType.PDF),
        trace_correlation=McpTraceCorrelation(
            correlation_id="corr-1",
            mcp_session_id="mcp_session_01",
        ),
    )
    scope = resolve_effective_scope(principal, req_omitted)
    assert scope.effective_domains == ("finance", "hr")
    # Effective classification capped at caller_clearance (CONFIDENTIAL < RESTRICTED).
    assert scope.classification_ceiling is ClassificationLevel.CONFIDENTIAL
    assert scope.scope_hash == compute_acl_scope_hash(
        ("finance", "hr"),
        ClassificationLevel.CONFIDENTIAL,
        principal.acl_principals,
    )

    # Explicit empty requested_domains [] -> Fail-Closed AUTHORIZATION_DENIED.
    with pytest.raises(McpScopeDeniedError) as exc_empty:
        resolve_effective_scope(
            principal,
            SearchDomainDocsRequest(query="benefits", requested_domains=()),
        )
    assert exc_empty.value.reason_code is McpReasonCode.AUTHORIZATION_DENIED

    # Duplicate authorized domains canonicalized; unauthorized domain rejected.
    dedup_scope = resolve_effective_scope(
        principal,
        SearchDomainDocsRequest(
            query="benefits",
            requested_domains=("hr", "hr"),
            requested_max_classification=ClassificationLevel.INTERNAL,
        ),
    )
    assert dedup_scope.effective_domains == ("hr",)
    assert dedup_scope.classification_ceiling is ClassificationLevel.INTERNAL

    with pytest.raises(McpScopeDeniedError) as exc_unauth:
        resolve_effective_scope(
            principal,
            SearchDomainDocsRequest(
                query="secrets",
                requested_domains=("hr", "legal"),
            ),
        )
    assert exc_unauth.value.reason_code is McpReasonCode.AUTHORIZATION_DENIED

    # Empty authorized_domains on principal -> Fail-Closed.
    with pytest.raises(McpScopeDeniedError):
        resolve_effective_scope(
            _sample_principal(authorized_domains=()),
            SearchDomainDocsRequest(query="anything"),
        )

    # Tampering scope_hash fails EffectiveAuthorizationScope validation.
    with pytest.raises(ValidationError, match="scope_hash"):
        EffectiveAuthorizationScope(
            principal_id="user-alice",
            effective_domains=("finance",),
            classification_ceiling=ClassificationLevel.INTERNAL,
            acl_principals=("user-alice",),
            scope_hash="0" * 64,
        )


def test_mcp_config_defaults_validation_and_redacted_loader(tmp_path: Path) -> None:
    default_cfg = McpConfig()
    assert default_cfg.enabled is False
    assert default_cfg.mount_path == "/mcp"

    for invalid_payload in [
        {"enabled": True},
        {"enabled": True, "issuer": "https://idp", "audience": "aud"},
        {
            "enabled": True,
            "auth_mode": "HS256_SHARED_SECRET",
            "issuer": "https://idp",
            "audience": "aud",
            "hs256_secret": "too-short",
        },
        {
            "enabled": True,
            "auth_mode": "OIDC_JWT",
            "issuer": "https://idp",
            "audience": "aud",
            "jwks_uri": "https://user:pass@idp/jwks.json",
        },
        {"mount_path": "/"},
        {"mount_path": "/api/v1"},
        {"mount_path": "/mcp/"},
    ]:
        with pytest.raises(ValidationError):
            McpConfig.model_validate(invalid_payload)

    cfg_file = tmp_path / "mcp.json"
    cfg_file.write_text(
        json.dumps(
            {
                "enabled": True,
                "auth_mode": "HS256_SHARED_SECRET",
                "issuer": "https://idp.internal.example",
                "audience": "atlasrag-mcp",
                "hs256_secret": _TEST_SECRET,
            }
        ),
        encoding="utf-8",
    )
    loaded = load_mcp_config(
        config_file=cfg_file,
        environ={
            "ATLASRAG_MCP_CONFIG_JSON": json.dumps({"evidence_cache_ttl_seconds": 120})
        },
    )
    assert loaded.enabled is True
    assert loaded.evidence_cache_ttl_seconds == 120

    secret_val = "short-secret-must-not-leak"
    with pytest.raises(ConfigurationError) as exc_info:
        load_mcp_config(
            environ={
                "ATLASRAG_MCP_CONFIG_JSON": json.dumps(
                    {
                        "enabled": True,
                        "auth_mode": "HS256_SHARED_SECRET",
                        "issuer": "https://idp",
                        "audience": "aud",
                        "hs256_secret": secret_val,
                    }
                )
            }
        )
    assert secret_val not in str(exc_info.value)


@pytest.mark.asyncio
async def test_jwt_principal_resolver_accepts_valid_and_fails_closed() -> None:
    cfg = _hs256_config()
    resolver = JwtPrincipalResolver(cfg)
    now = 1_700_000_000
    valid_claims: dict[str, Any] = {
        "iss": "https://idp.internal.example",
        "aud": "atlasrag-mcp",
        "sub": "user-alice",
        "iat": now - 10,
        "nbf": now - 5,
        "exp": now + 300,
        "jti": "tok-123",
        "atlasrag_domains": ["hr", "finance"],
        "security_clearance": "CONFIDENTIAL",
        "roles": ["analyst", "finance-reader"],
    }
    valid_token = _make_hs256_jwt(valid_claims)

    principal = await resolver.resolve(f"Bearer {valid_token}", now_epoch=now)
    assert principal.principal_id == "user-alice"
    assert principal.authorized_domains == ("finance", "hr")
    assert principal.classification_ceiling is ClassificationLevel.CONFIDENTIAL
    assert principal.principal_roles == ("analyst", "finance-reader")
    assert principal.token_id == "tok-123"

    # Fail-Closed matrix: missing, malformed, alg=none, wrong sig, expired, bad claims.
    bad_headers: list[str | None] = [
        None,
        "",
        "   ",
        f"Basic {valid_token}",
        "Bearer ",
        "Bearer not-a-jwt",
        "Bearer a.b",
        f"Bearer {valid_token} extra",
        "Bearer "
        + _make_hs256_jwt(
            valid_claims, secret="wrong-secret-key-at-least-32-bytes-long"
        ),
        "Bearer " + _make_hs256_jwt(valid_claims, header_override={"alg": "none"}),
        "Bearer " + _make_hs256_jwt(valid_claims, header_override={"alg": "RS256"}),
        "Bearer " + _make_hs256_jwt({**valid_claims, "iss": "https://evil.example"}),
        "Bearer " + _make_hs256_jwt({**valid_claims, "aud": "other-service"}),
        "Bearer " + _make_hs256_jwt({**valid_claims, "sub": "  "}),
        "Bearer " + _make_hs256_jwt({**valid_claims, "exp": now - 100}),
        "Bearer " + _make_hs256_jwt({**valid_claims, "nbf": now + 100}),
        "Bearer " + _make_hs256_jwt({**valid_claims, "exp": now + 7200}),
        "Bearer "
        + _make_hs256_jwt(
            {k: v for k, v in valid_claims.items() if k != "atlasrag_domains"}
        ),
        "Bearer " + _make_hs256_jwt({**valid_claims, "atlasrag_domains": "finance"}),
        "Bearer "
        + _make_hs256_jwt({**valid_claims, "atlasrag_domains": ["INVALID DOMAIN!"]}),
        "Bearer "
        + _make_hs256_jwt(
            {k: v for k, v in valid_claims.items() if k != "security_clearance"}
        ),
        "Bearer "
        + _make_hs256_jwt({**valid_claims, "security_clearance": "TOP_SECRET"}),
    ]
    for bad_header in bad_headers:
        with pytest.raises(McpAuthenticationError):
            await resolver.resolve(bad_header, now_epoch=now)

    # Disabled McpConfig fails closed even with a signed token.
    disabled_resolver = JwtPrincipalResolver(McpConfig(enabled=False))
    with pytest.raises(McpAuthenticationError):
        await disabled_resolver.resolve(f"Bearer {valid_token}", now_epoch=now)


@pytest.mark.asyncio
async def test_oidc_jwt_resolver_uses_pluggable_signature_verifier() -> None:
    cfg = McpConfig(
        enabled=True,
        auth_mode=McpAuthMode.OIDC_JWT,
        issuer="https://idp.internal.example",
        audience="atlasrag-mcp",
        jwks_uri="https://idp.internal.example/.well-known/jwks.json",
    )
    now = 1_700_000_000

    class _StubVerifier:
        def __init__(self, expected_kid: str) -> None:
            self._expected_kid = expected_kid

        async def verify(
            self,
            *,
            algorithm: str,
            key_id: str | None,
            signing_input: bytes,
            signature: bytes,
        ) -> bool:
            return algorithm == "RS256" and key_id == self._expected_kid

    token = _make_hs256_jwt(
        {
            "iss": "https://idp.internal.example",
            "aud": ["atlasrag-mcp"],
            "sub": "svc-worker",
            "iat": now,
            "exp": now + 120,
            "atlasrag_domains": ["eng"],
            "security_clearance": "INTERNAL",
        },
        header_override={"alg": "RS256", "kid": "key-1"},
    )
    resolver = JwtPrincipalResolver(cfg, signature_verifier=_StubVerifier("key-1"))
    principal = await resolver.resolve(f"Bearer {token}", now_epoch=now)
    assert principal.principal_id == "svc-worker"
    assert principal.authorized_domains == ("eng",)

    bad_resolver = JwtPrincipalResolver(cfg, signature_verifier=_StubVerifier("key-2"))
    with pytest.raises(McpAuthenticationError):
        await bad_resolver.resolve(f"Bearer {token}", now_epoch=now)


@pytest.mark.asyncio
async def test_asgi_auth_middleware_enforces_401_and_contextvar_isolation() -> None:
    # Outside any request context, get_current_principal fails closed.
    with pytest.raises(McpAuthenticationError):
        get_current_principal()

    cfg = _hs256_config()
    now = int(asyncio.get_running_loop().time()) + 1_700_000_000
    # Use real wall-clock future exp so middleware resolve(now_epoch=None) succeeds.
    import time

    future_exp = int(time.time()) + 600
    token_alice = _make_hs256_jwt(
        {
            "iss": "https://idp.internal.example",
            "aud": "atlasrag-mcp",
            "sub": "alice",
            "iat": future_exp - 600,
            "exp": future_exp,
            "atlasrag_domains": ["finance"],
            "security_clearance": "INTERNAL",
        }
    )
    token_bob = _make_hs256_jwt(
        {
            "iss": "https://idp.internal.example",
            "aud": "atlasrag-mcp",
            "sub": "bob",
            "iat": future_exp - 600,
            "exp": future_exp,
            "atlasrag_domains": ["hr"],
            "security_clearance": "CONFIDENTIAL",
        }
    )

    seen_principals: list[str] = []
    non_mcp_calls: list[str] = []

    async def downstream_app(scope: Any, receive: Any, send: Any) -> None:
        path = scope["path"]
        if path == "/mcp":
            principal = get_current_principal()
            # Yield control to verify concurrent ContextVar isolation.
            await asyncio.sleep(0.01)
            assert get_current_principal().principal_id == principal.principal_id
            seen_principals.append(principal.principal_id)
            body = json.dumps({"principal": principal.principal_id}).encode("utf-8")
        else:
            non_mcp_calls.append(path)
            body = b'{"ok":true}'
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body, "more_body": False})

    middleware = McpAuthMiddleware(
        downstream_app,
        resolver=JwtPrincipalResolver(cfg),
        mount_path="/mcp",
    )

    async def invoke(
        path: str, headers: list[tuple[bytes, bytes]]
    ) -> tuple[int, dict[str, Any]]:
        sent: list[MutableMapping[str, Any]] = []

        async def receive() -> MutableMapping[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: MutableMapping[str, Any]) -> None:
            sent.append(message)

        await middleware(
            {"type": "http", "method": "POST", "path": path, "headers": headers},
            receive,
            send,
        )
        status = int(sent[0]["status"])
        payload = json.loads(sent[1]["body"].decode("utf-8"))
        return status, payload

    # Missing/tampered/duplicate auth headers -> 401 DENIED/UNAUTHENTICATED, no downstream hit.
    for bad_headers in [
        [],
        [(b"authorization", b"Bearer tampered.token.here")],
        [
            (b"authorization", f"Bearer {token_alice}".encode("ascii")),
            (b"authorization", f"Bearer {token_bob}".encode("ascii")),
        ],
    ]:
        status, payload = await invoke("/mcp", bad_headers)
        assert status == 401
        parsed = SearchDomainDocsResponse.model_validate(payload)
        assert parsed.status is McpResponseStatus.DENIED
        assert parsed.reason_code is McpReasonCode.UNAUTHENTICATED
        assert parsed.web_invoked is False
        assert parsed.evidence_items == ()
    assert seen_principals == []

    # Concurrent valid requests stay isolated and clean up ContextVar afterwards.
    res_a, res_b = await asyncio.gather(
        invoke("/mcp", [(b"authorization", f"Bearer {token_alice}".encode("ascii"))]),
        invoke("/mcp", [(b"authorization", f"Bearer {token_bob}".encode("ascii"))]),
    )
    assert res_a == (200, {"principal": "alice"})
    assert res_b == (200, {"principal": "bob"})
    assert set(seen_principals) == {"alice", "bob"}

    with pytest.raises(McpAuthenticationError):
        get_current_principal()

    # Non-MCP paths bypass MCP auth middleware untouched.
    health_status, health_payload = await invoke("/api/v1/health", [])
    assert health_status == 200
    assert health_payload == {"ok": True}
    assert non_mcp_calls == ["/api/v1/health"]

    # bound_principal_context resets cleanly even on exception.
    with pytest.raises(RuntimeError):
        with bound_principal_context(_sample_principal(principal_id="ctx-user")):
            assert get_current_principal().principal_id == "ctx-user"
            raise RuntimeError("boom")
    with pytest.raises(McpAuthenticationError):
        get_current_principal()

    assert now > 0
    assert SecretStr(_TEST_SECRET).get_secret_value() == _TEST_SECRET
