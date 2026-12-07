"""Zero-trust MCP authentication, PrincipalResolver, and pure ASGI ContextVar middleware."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any, Protocol
from uuid import uuid4

from pydantic import SecretStr, ValidationError

from atlasrag.domain.mcp import (
    ClassificationLevel,
    McpCacheStatus,
    McpReasonCode,
    McpResponseStatus,
    PrincipalContext,
    SearchDomainDocsResponse,
)
from atlasrag.mcp.config import McpAuthMode, McpConfig

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

_PRINCIPAL_CONTEXT: ContextVar[PrincipalContext | None] = ContextVar(
    "atlasrag_mcp_principal", default=None
)
_ALLOWED_OIDC_ALGORITHMS = frozenset({"RS256", "ES256", "PS256", "EdDSA"})


class McpAuthenticationError(Exception):
    """Fail-closed authentication failure mapped to DENIED / UNAUTHENTICATED."""

    reason_code: McpReasonCode = McpReasonCode.UNAUTHENTICATED

    def __init__(self, safe_message: str = "Authentication required.") -> None:
        self.safe_message = safe_message
        super().__init__(safe_message)


class McpAuthorizationError(Exception):
    """Fail-closed authorization failure mapped to DENIED / AUTHORIZATION_DENIED."""

    reason_code: McpReasonCode = McpReasonCode.AUTHORIZATION_DENIED

    def __init__(self, safe_message: str = "Authorization denied.") -> None:
        self.safe_message = safe_message
        super().__init__(safe_message)


def get_current_principal() -> PrincipalContext:
    """Return the verified PrincipalContext for the active async task or fail closed."""

    principal = _PRINCIPAL_CONTEXT.get()
    if principal is None:
        raise McpAuthenticationError("No verified MCP principal in active context.")
    return principal


def set_current_principal(
    principal: PrincipalContext,
) -> Token[PrincipalContext | None]:
    """Bind a verified PrincipalContext into the active ContextVar."""

    validated = PrincipalContext.model_validate(principal)
    return _PRINCIPAL_CONTEXT.set(validated)


def reset_current_principal(token: Token[PrincipalContext | None]) -> None:
    """Restore the prior PrincipalContext token."""

    _PRINCIPAL_CONTEXT.reset(token)


@contextmanager
def bound_principal_context(
    principal: PrincipalContext,
) -> Iterator[PrincipalContext]:
    """Context manager binding a verified PrincipalContext and resetting on exit."""

    validated = PrincipalContext.model_validate(principal)
    token = set_current_principal(validated)
    try:
        yield validated
    finally:
        reset_current_principal(token)


class SignatureVerifier(Protocol):
    """Cryptographic signature verification interface for JWT tokens."""

    async def verify(
        self,
        *,
        algorithm: str,
        key_id: str | None,
        signing_input: bytes,
        signature: bytes,
    ) -> bool:
        """Return True iff the signature is cryptographically valid."""


class HmacSha256Verifier:
    """Constant-time HMAC-SHA256 JWT signature verifier."""

    def __init__(self, secret: SecretStr) -> None:
        raw = secret.get_secret_value().encode("utf-8")
        if len(raw) < 32:
            raise ValueError("HS256 secret must be at least 32 bytes")
        self._secret_bytes = raw

    async def verify(
        self,
        *,
        algorithm: str,
        key_id: str | None,
        signing_input: bytes,
        signature: bytes,
    ) -> bool:
        if algorithm != "HS256":
            return False
        expected = hmac.new(self._secret_bytes, signing_input, hashlib.sha256).digest()
        return hmac.compare_digest(expected, signature)


class PrincipalResolver(Protocol):
    """Abstraction resolving an Authorization header into a verified PrincipalContext."""

    async def resolve(
        self,
        authorization_header: str | None,
        *,
        now_epoch: int | None = None,
    ) -> PrincipalContext:
        """Verify credentials and return a PrincipalContext, or raise McpAuthenticationError."""


def _reject_non_finite_json(constant: str) -> Any:
    raise ValueError(f"non-finite JSON constant {constant!r} is forbidden")


def _decode_base64url_segment(segment: str) -> bytes:
    if not segment or "=" in segment or "+" in segment or "/" in segment:
        raise McpAuthenticationError("Malformed bearer token encoding.")
    if any(ch.isspace() for ch in segment):
        raise McpAuthenticationError("Malformed bearer token encoding.")
    padding = "=" * (-len(segment) % 4)
    try:
        return base64.b64decode(
            (segment + padding).encode("ascii"),
            altchars=b"-_",
            validate=True,
        )
    except (binascii.Error, UnicodeEncodeError) as error:
        raise McpAuthenticationError("Malformed bearer token encoding.") from error


def _unique_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON member")
    return result


def _decode_json_object(raw_bytes: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(
            raw_bytes.decode("utf-8"),
            parse_constant=_reject_non_finite_json,
            object_pairs_hook=_unique_members,
        )
    except (ValueError, RecursionError) as error:
        raise McpAuthenticationError("Malformed bearer token payload.") from error
    if not isinstance(parsed, dict):
        raise McpAuthenticationError("Malformed bearer token object.")
    return parsed


def _parse_bearer_token(authorization_header: str | None) -> str:
    if not isinstance(authorization_header, str):
        raise McpAuthenticationError("Missing Authorization bearer header.")
    stripped = authorization_header.strip()
    if not stripped:
        raise McpAuthenticationError("Missing Authorization bearer header.")
    scheme, separator, token = stripped.partition(" ")
    if separator != " " or scheme.casefold() != "bearer" or not token:
        raise McpAuthenticationError("Authorization header must use Bearer scheme.")
    if any(ch.isspace() for ch in token):
        raise McpAuthenticationError("Malformed bearer token.")
    return token


def _require_int_claim(payload: Mapping[str, Any], claim_name: str) -> int:
    value = payload.get(claim_name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise McpAuthenticationError(f"Invalid or missing '{claim_name}' token claim.")
    return value


def _validate_audience(payload: Mapping[str, Any], expected_audience: str) -> None:
    aud = payload.get("aud")
    if isinstance(aud, str):
        if aud == expected_audience:
            return
        raise McpAuthenticationError("Token audience mismatch.")
    if isinstance(aud, list) and all(isinstance(item, str) for item in aud):
        if expected_audience in aud:
            return
    raise McpAuthenticationError("Token audience mismatch.")


class JwtPrincipalResolver:
    """Fail-closed JWT PrincipalResolver enforcing signature, claims, and grants."""

    def __init__(
        self,
        config: McpConfig,
        *,
        signature_verifier: SignatureVerifier | None = None,
    ) -> None:
        self._config = McpConfig.model_validate(config)
        if signature_verifier is not None:
            self._verifier: SignatureVerifier | None = signature_verifier
        elif (
            self._config.enabled
            and self._config.auth_mode is McpAuthMode.HS256_SHARED_SECRET
            and self._config.hs256_secret is not None
        ):
            self._verifier = HmacSha256Verifier(self._config.hs256_secret)
        else:
            self._verifier = None

    async def resolve(
        self,
        authorization_header: str | None,
        *,
        now_epoch: int | None = None,
    ) -> PrincipalContext:
        if not self._config.enabled:
            raise McpAuthenticationError("MCP authentication is disabled.")
        if self._verifier is None:
            raise McpAuthenticationError("No signature verifier configured for MCP.")
        assert self._config.issuer is not None
        assert self._config.audience is not None

        token = _parse_bearer_token(authorization_header)
        parts = token.split(".")
        if len(parts) != 3:
            raise McpAuthenticationError("Malformed JWT structure.")
        header_b64, payload_b64, sig_b64 = parts

        header = _decode_json_object(_decode_base64url_segment(header_b64))
        payload = _decode_json_object(_decode_base64url_segment(payload_b64))
        signature = _decode_base64url_segment(sig_b64)

        alg = header.get("alg")
        if not isinstance(alg, str) or not alg or alg.casefold() == "none":
            raise McpAuthenticationError("Unsupported or missing JWT algorithm.")
        if self._config.auth_mode is McpAuthMode.HS256_SHARED_SECRET:
            if alg != "HS256":
                raise McpAuthenticationError("Unexpected JWT signing algorithm.")
        elif alg not in _ALLOWED_OIDC_ALGORITHMS:
            raise McpAuthenticationError("Unexpected JWT signing algorithm.")

        kid_raw = header.get("kid")
        if kid_raw is not None and (
            not isinstance(kid_raw, str) or not kid_raw.strip()
        ):
            raise McpAuthenticationError("Invalid JWT key identifier.")

        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        verified = await self._verifier.verify(
            algorithm=alg,
            key_id=kid_raw,
            signing_input=signing_input,
            signature=signature,
        )
        if not verified:
            raise McpAuthenticationError("Bearer token signature verification failed.")

        issuer = payload.get("iss")
        if not isinstance(issuer, str) or issuer != self._config.issuer:
            raise McpAuthenticationError("Token issuer mismatch.")
        _validate_audience(payload, self._config.audience)

        subject = payload.get("sub")
        if not isinstance(subject, str) or not subject.strip():
            raise McpAuthenticationError("Missing or blank token subject.")

        current_time = int(time.time()) if now_epoch is None else now_epoch
        skew = self._config.clock_skew_seconds
        exp = _require_int_claim(payload, "exp")
        if exp <= 0 or current_time > exp + skew:
            raise McpAuthenticationError("Bearer token has expired.")

        if "nbf" in payload:
            nbf = _require_int_claim(payload, "nbf")
            if current_time + skew < nbf:
                raise McpAuthenticationError("Bearer token is not yet valid.")

        if exp - current_time > self._config.max_token_ttl_seconds + skew:
            raise McpAuthenticationError("Bearer token lifetime exceeds policy.")
        iat = _require_int_claim(payload, "iat")
        if iat > current_time + skew:
            raise McpAuthenticationError("Bearer token issued-at is in the future.")
        if exp <= iat or exp - iat > self._config.max_token_ttl_seconds:
            raise McpAuthenticationError("Bearer token lifetime exceeds policy.")

        token_id: str | None = None
        if "jti" in payload:
            jti_raw = payload["jti"]
            if not isinstance(jti_raw, str) or not jti_raw.strip():
                raise McpAuthenticationError("Invalid token identifier claim.")
            token_id = jti_raw

        if self._config.domains_claim not in payload:
            raise McpAuthenticationError("Missing authorized domains claim.")
        domains_raw = payload[self._config.domains_claim]
        if not isinstance(domains_raw, list) or not all(
            isinstance(item, str) for item in domains_raw
        ):
            raise McpAuthenticationError("Invalid authorized domains claim.")

        if self._config.clearance_claim not in payload:
            raise McpAuthenticationError("Missing security clearance claim.")
        clearance_raw = payload[self._config.clearance_claim]
        if not isinstance(clearance_raw, str):
            raise McpAuthenticationError("Invalid security clearance claim.")
        try:
            clearance = ClassificationLevel(clearance_raw)
        except ValueError as error:
            raise McpAuthenticationError("Invalid security clearance claim.") from error

        roles_raw: object = payload.get(self._config.roles_claim, ())
        if isinstance(roles_raw, list):
            if not all(isinstance(item, str) for item in roles_raw):
                raise McpAuthenticationError("Invalid roles claim.")
            roles = tuple(roles_raw)
        elif roles_raw == ():
            roles = ()
        else:
            raise McpAuthenticationError("Invalid roles claim.")

        principal_id = payload.get(self._config.principal_id_claim)
        if not isinstance(principal_id, str) or not principal_id.strip():
            raise McpAuthenticationError("Missing or blank principal identity.")
        try:
            return PrincipalContext(
                principal_id=principal_id,
                issuer=issuer,
                subject=subject,
                authorized_domains=tuple(domains_raw),
                classification_ceiling=clearance,
                principal_roles=roles,
                token_id=token_id,
                issued_at_epoch_seconds=iat,
                expires_at_epoch_seconds=exp,
                auth_method=self._config.auth_mode.value,
            )
        except ValidationError as error:
            raise McpAuthenticationError(
                "Token claims failed principal contract validation."
            ) from error


class McpAuthMiddleware:
    """Pure ASGI middleware verifying enterprise credentials and binding ContextVar."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        resolver: PrincipalResolver,
        mount_path: str = "/mcp",
    ) -> None:
        self._app = app
        self._resolver = resolver
        self._mount_path = mount_path

    def _matches_mount_path(self, path: str) -> bool:
        return path == self._mount_path or path.startswith(f"{self._mount_path}/")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return

        path = str(scope.get("path", ""))
        if not self._matches_mount_path(path):
            await self._app(scope, receive, send)
            return

        auth_values: list[str] = []
        for raw_key, raw_value in scope.get("headers", ()):
            if raw_key.decode("latin1").casefold() == "authorization":
                auth_values.append(raw_value.decode("latin1"))

        if len(auth_values) > 1:
            await self._send_unauthenticated(
                send,
                safe_message="Duplicate Authorization headers are rejected.",
            )
            return

        auth_header = auth_values[0] if auth_values else None
        try:
            principal = await self._resolver.resolve(auth_header)
        except McpAuthenticationError as error:
            await self._send_unauthenticated(send, safe_message=error.safe_message)
            return

        token = set_current_principal(principal)
        try:
            await self._app(scope, receive, send)
        finally:
            reset_current_principal(token)

    async def _send_unauthenticated(
        self,
        send: Send,
        *,
        safe_message: str,
    ) -> None:
        payload = SearchDomainDocsResponse(
            status=McpResponseStatus.DENIED,
            reason_code=McpReasonCode.UNAUTHENTICATED,
            trace_id=f"mcp_auth_{uuid4().hex[:16]}",
            cache_status=McpCacheStatus.MISS,
            web_invoked=False,
            boundary_notice=safe_message,
            evidence_items=(),
        )
        body = json.dumps(
            payload.model_dump(mode="json"),
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"content-length", str(len(body)).encode("ascii")),
                    (b"cache-control", b"no-store"),
                    (b"www-authenticate", b"Bearer"),
                    (b"x-content-type-options", b"nosniff"),
                ],
            }
        )
        await send(
            {
                "type": "http.response.body",
                "body": body,
                "more_body": False,
            }
        )
