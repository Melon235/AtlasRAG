"""Validated configuration and loader for the Stage 13 enterprise MCP surface."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Self
from urllib.parse import urlsplit

from pydantic import (
    AnyHttpUrl,
    BeforeValidator,
    Field,
    SecretStr,
    StrictBool,
    StrictInt,
    StrictStr,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from atlasrag._canonical import validate_unicode_scalar_text
from atlasrag.config.models import PositiveStrictInt
from atlasrag.domain.base import (
    FrozenModel,
    validate_domain_id,
    validate_string_enum_input,
)
from atlasrag.domain.enums import ClassificationLevel
from atlasrag.domain.errors import ConfigurationError
from atlasrag.domain.ingestion.source import canonical_relative_source_path

_HTTP_URL_ADAPTER: TypeAdapter[AnyHttpUrl] = TypeAdapter(AnyHttpUrl)
_SECRET_KEYS = frozenset({"hs256_secret", "jwks_json"})
_RESERVED_MOUNT_PREFIXES = ("/api", "/static", "/health", "/ready")


class PublicationGrant(FrozenModel):
    path: str
    domain_id: str
    classification: ClassificationLevel
    acl_principals: tuple[str, ...]
    document_version: str
    document_id: str | None = None
    _path = field_validator("path")(canonical_relative_source_path)
    _domain = field_validator("domain_id")(validate_domain_id)


class GrantManifest(FrozenModel):
    documents: tuple[PublicationGrant, ...]


class McpAuthMode(StrEnum):
    """Supported enterprise authentication modes for the MCP surface."""

    OIDC_JWT = "OIDC_JWT"
    HS256_SHARED_SECRET = "HS256_SHARED_SECRET"


_McpAuthModeInput = Annotated[McpAuthMode, BeforeValidator(validate_string_enum_input)]


def _validate_nonblank(value: str) -> str:
    cleaned = validate_unicode_scalar_text(value)
    if not cleaned.strip():
        raise ValueError("must not be blank")
    return cleaned


def _validate_optional_nonblank(value: str | None) -> str | None:
    if value is not None:
        return _validate_nonblank(value)
    return None


def _validate_secret_text(value: object) -> object:
    if value is None:
        return None
    if isinstance(value, SecretStr):
        raw_value = value.get_secret_value()
    elif isinstance(value, str):
        raw_value = value
    else:
        raise ValueError("secret must be a string")
    if not isinstance(raw_value, str):
        raise ValueError("secret must contain a string")
    _validate_nonblank(raw_value)
    return value


def _validate_http_url_without_userinfo(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = _validate_nonblank(value)
    _HTTP_URL_ADAPTER.validate_python(cleaned, strict=True)
    if "@" in urlsplit(cleaned).netloc:
        raise ValueError("URL userinfo is not permitted")
    return cleaned


class McpConfig(FrozenModel):
    """Frozen fail-closed configuration for the enterprise MCP server adapter."""

    enabled: StrictBool = False
    mount_path: StrictStr = "/mcp"
    auth_mode: _McpAuthModeInput = McpAuthMode.OIDC_JWT
    issuer: StrictStr | None = None
    audience: StrictStr | None = None
    jwks_uri: StrictStr | None = None
    hs256_secret: SecretStr | None = None
    domains_claim: StrictStr = "atlasrag_domains"
    clearance_claim: StrictStr = "security_clearance"
    publication_manifest_path: StrictStr | None = None
    principal_id_claim: StrictStr = "sub"
    roles_claim: StrictStr = "roles"
    clock_skew_seconds: Annotated[StrictInt, Field(ge=0, le=300)] = 30
    max_token_ttl_seconds: Annotated[PositiveStrictInt, Field(le=86_400)] = 3600
    reject_unauthorized_domains: StrictBool = True
    evidence_cache_enabled: StrictBool = True
    evidence_cache_ttl_seconds: Annotated[PositiveStrictInt, Field(le=86_400)] = 300
    max_request_bytes: Annotated[PositiveStrictInt, Field(le=1_048_576)] = 65_536
    max_response_bytes: Annotated[PositiveStrictInt, Field(ge=1024, le=33_554_432)] = (
        1_048_576
    )

    _nonblank_claims = field_validator(
        "domains_claim", "clearance_claim", "roles_claim", "principal_id_claim"
    )(_validate_nonblank)
    _nonblank_optional = field_validator("issuer", "audience")(
        _validate_optional_nonblank
    )
    _valid_jwks_uri = field_validator("jwks_uri")(_validate_http_url_without_userinfo)
    _valid_hs256_secret = field_validator("hs256_secret", mode="before")(
        _validate_secret_text
    )

    @field_validator("mount_path")
    @classmethod
    def _validate_mount_path(cls, value: str) -> str:
        cleaned = _validate_nonblank(value)
        if cleaned != cleaned.strip() or any(
            ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in cleaned
        ):
            raise ValueError("mount_path must not contain whitespace or control chars")
        if not cleaned.startswith("/") or cleaned == "/" or cleaned.endswith("/"):
            raise ValueError(
                "mount_path must start with '/' and not be '/' or end with '/'"
            )
        if (
            not re.fullmatch(r"/[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*", cleaned)
            or cleaned == "/healthz"
        ):
            raise ValueError("mount_path must not contain query or fragment")
        for reserved in _RESERVED_MOUNT_PREFIXES:
            if cleaned == reserved or cleaned.startswith(f"{reserved}/"):
                raise ValueError(f"mount_path collides with reserved path {reserved}")
        return cleaned

    @model_validator(mode="after")
    def _validate_enabled_security(self) -> Self:
        if not self.enabled:
            return self
        if self.issuer is None or self.audience is None:
            raise ValueError("enabled McpConfig requires both issuer and audience")
        if self.auth_mode is McpAuthMode.HS256_SHARED_SECRET:
            if self.hs256_secret is None:
                raise ValueError(
                    "HS256_SHARED_SECRET auth_mode requires hs256_secret when enabled"
                )
            secret = self.hs256_secret.get_secret_value()
            compact = re.sub(r"[^a-z0-9]", "", secret.casefold())
            if (
                len(secret.strip().encode("utf-8")) < 32
                or len(set(secret.strip())) < 5
                or re.fullmatch(r"(.{1,16})\1+", secret.strip()) is not None
                or any(
                    marker in compact
                    for marker in (
                        "changeme",
                        "replaceme",
                        "example",
                        "your256bitsecret",
                        "yoursecrethere",
                        "placeholder",
                    )
                )
            ):
                raise ValueError(
                    "hs256_secret must be a strong signing secret of at least 32 bytes"
                )
        elif self.auth_mode is McpAuthMode.OIDC_JWT:
            if self.jwks_uri is None:
                raise ValueError("OIDC_JWT auth_mode requires jwks_uri when enabled")
        return self


def _merge(target: dict[str, Any], source: Mapping[str, Any]) -> None:
    for key, value in source.items():
        if isinstance(value, Mapping) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = value


def _redacted(value: object) -> object:
    if isinstance(value, Mapping):
        return {
            key: "***" if key.lower() in _SECRET_KEYS else _redacted(item)
            for key, item in value.items()
        }
    return value


def load_mcp_config(
    *,
    environ: Mapping[str, str] | None = None,
    config_file: Path | None = None,
) -> McpConfig:
    """Load McpConfig from optional JSON file and explicit env overrides."""

    source_env = os.environ if environ is None else environ
    payload: dict[str, Any] = {}
    selected = config_file
    if selected is None:
        raw_path = source_env.get("ATLASRAG_MCP_CONFIG")
        selected = Path(raw_path) if raw_path else None
    if selected is not None:
        try:
            loaded = json.loads(selected.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ConfigurationError from error
        if not isinstance(loaded, dict):
            raise ConfigurationError
        _merge(payload, loaded)
    raw_env = source_env.get("ATLASRAG_MCP_CONFIG_JSON")
    if raw_env:
        try:
            override = json.loads(raw_env)
        except json.JSONDecodeError as error:
            raise ConfigurationError from error
        if not isinstance(override, dict):
            raise ConfigurationError
        _merge(payload, override)
    for field in McpConfig.model_fields:
        value = source_env.get("ATLASRAG_MCP_" + field.upper())
        if value is None:
            continue
        if field in {
            "enabled",
            "evidence_cache_enabled",
            "reject_unauthorized_domains",
        }:
            normalized = value.strip().lower()
            if normalized not in {"true", "false", "0", "1"}:
                raise ConfigurationError
            payload[field] = normalized in {"true", "1"}
        elif field.endswith(("_seconds", "_bytes")):
            try:
                payload[field] = int(value)
            except ValueError:
                raise ConfigurationError from None
        else:
            payload[field] = value
    try:
        return McpConfig.model_validate(payload)
    except ValidationError as error:
        safe_errors = _redacted(error.errors(include_url=False, include_input=False))
        raise ConfigurationError from ValueError(safe_errors)
