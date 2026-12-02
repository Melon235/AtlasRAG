"""Acceptance-only Stage 12 WP-B0 preparation harness and DeepSeek HTTP budget guard."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import httpx

from atlasrag.config.models import RuntimeConfig
from atlasrag.domain.enums import SourceType
from atlasrag.domain.errors import ConfigurationError, ResourceExhaustedError
from atlasrag.domain.observation import NULL_OBSERVER, ProductionObserver
from atlasrag.runtime.composition import (
    ApplicationComposition,
    BusinessBundle,
    SharedResources,
)
from atlasrag.runtime.coordinator import ApplicationCoordinator
from atlasrag.runtime.production import build_default_business
from atlasrag.server.launcher import LauncherCoordinatorFactory

if TYPE_CHECKING:
    from stage12.wpb_journal import DurableAcceptanceJournal

PricingTier = Literal["peak", "off_peak"]
UsageStatus = Literal["RECORDED", "USAGE_UNKNOWN", "BLOCKED_PRE_SEND"]
CacheSplitSource = Literal[
    "REPORTED",
    "DERIVED_FROM_HIT",
    "DERIVED_FROM_MISS",
    "CONSERVATIVE_ALL_MISS_INFERRED",
]
ReasoningTokensStatus = Literal["REPORTED", "NOT_REPORTED"]
RequestPurpose = Literal[
    "QUERY_REWRITE",
    "ANSWER_GENERATION",
    "UNAPPROVED_PURPOSE",
]
BillingUncertainty = Literal[
    "ESTIMATED_FROM_USAGE",
    "UNKNOWN_POTENTIAL_COST",
    "UNRESOLVED_DURABLE_SETTLEMENT",
    "NOT_TRANSMITTED",
]
DurableSettlementStatus = Literal[
    "PERSISTED",
    "UNRESOLVED_DURABLE_SETTLEMENT",
    "NOT_RECORDED",
]

PLACEHOLDER_API_KEY = "wpb0-prep-deny-all-not-authorized"


class BudgetGuardBlockedError(ResourceExhaustedError):
    """Fail-closed budget/safety block that bypasses DeepSeek and query retries."""

    def __init__(
        self,
        *,
        reason: str,
        safe_message: str,
        attempt_id: int | None = None,
        usage_status: UsageStatus | None = None,
    ) -> None:
        super().__init__()
        self.reason = reason
        self.safe_message = safe_message
        self.attempt_id = attempt_id
        self.usage_status = usage_status
        self.args = (self.code, safe_message)


class OwnerAuthorizationError(ConfigurationError):
    """Fail-closed authorization error blocking paid DeepSeek execution until approved."""

    def __init__(self, safe_message: str) -> None:
        super().__init__()
        self.safe_message = safe_message
        self.args = (self.code, safe_message)


class _ResponseTooLargeError(Exception):
    """Internal marker when a response body exceeds the configured guard cap."""


@dataclass(frozen=True)
class DeepSeekPricingSnapshot:
    """Verified official DeepSeek pricing snapshot (USD per 1M tokens)."""

    source_url: str
    verified_at_utc: str
    model_id: str
    backend_model_version: str
    peak_window_utc: str
    peak_input_cache_hit_per_1m: Decimal
    peak_input_cache_miss_per_1m: Decimal
    peak_output_per_1m: Decimal
    off_peak_input_cache_hit_per_1m: Decimal
    off_peak_input_cache_miss_per_1m: Decimal
    off_peak_output_per_1m: Decimal


DEFAULT_DEEPSEEK_PRICING = DeepSeekPricingSnapshot(
    source_url="https://api-docs.deepseek.com/quick_start/pricing",
    verified_at_utc="2026-12-01T08:45:00Z",
    model_id="deepseek-flash",
    backend_model_version="DeepSeek-V4.1-Flash-1017",
    peak_window_utc="01:00-04:00 & 06:00-10:00 UTC Mon-Fri (excl. CN public holidays)",
    peak_input_cache_hit_per_1m=Decimal("0.006"),
    peak_input_cache_miss_per_1m=Decimal("0.30"),
    peak_output_per_1m=Decimal("1.20"),
    off_peak_input_cache_hit_per_1m=Decimal("0.003"),
    off_peak_input_cache_miss_per_1m=Decimal("0.15"),
    off_peak_output_per_1m=Decimal("0.60"),
)


@dataclass(frozen=True)
class ParsedUsage:
    """Validated token usage extracted from an HTTP 200 DeepSeek payload."""

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    prompt_cache_hit_tokens: int
    prompt_cache_miss_tokens: int
    cache_split_source: CacheSplitSource
    reasoning_tokens: int | None
    reasoning_tokens_status: ReasoningTokensStatus


@dataclass(frozen=True)
class BudgetGuardConfig:
    """Strict pre-send and post-response safety limits for WP-B runs."""

    max_admitted_attempts: int = 24
    max_total_tokens: int = 40_000
    max_estimated_cost_usd: Decimal = Decimal("0.10")
    allowed_scheme: str = "https"
    allowed_hosts: frozenset[str] = frozenset({"api.deepseek.com"})
    allowed_method: str = "POST"
    allowed_paths: frozenset[str] = frozenset(
        {"/v1/chat/completions", "/chat/completions"}
    )
    allowed_models: frozenset[str] = frozenset({"deepseek-flash"})
    max_response_bytes: int = 1_048_576
    block_redirects: bool = True
    pricing_tier: PricingTier = "peak"
    pricing: DeepSeekPricingSnapshot = DEFAULT_DEEPSEEK_PRICING


@dataclass(frozen=True)
class ExecutionLedgerEntry:
    """Redacted per-attempt execution record containing zero secrets or prompts."""

    attempt_id: int | None
    timestamp_utc: str
    method: str
    url: str
    model_id: str | None
    http_status: int | None
    usage_status: UsageStatus
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    prompt_cache_hit_tokens: int | None
    prompt_cache_miss_tokens: int | None
    cache_split_source: CacheSplitSource | None
    reasoning_tokens: int | None
    reasoning_tokens_status: ReasoningTokensStatus | None
    estimated_cost_usd: str | None
    cumulative_admitted_attempts: int
    cumulative_total_tokens: int
    cumulative_estimated_cost_usd: str
    halted: bool
    note: str
    admission_uuid: str | None = None
    submission_id: str | None = None
    request_purpose: RequestPurpose | None = None
    billing_uncertainty: BillingUncertainty = "NOT_TRANSMITTED"
    durable_settlement_status: DurableSettlementStatus = "NOT_RECORDED"


@dataclass(frozen=True)
class BudgetGuardSnapshot:
    """Redacted summary of cumulative WP-B guard state and ledger entries."""

    admitted_attempts: int
    blocked_attempts: int
    total_tokens: int
    estimated_cost_usd: str
    halted: bool
    halt_reason: str | None
    usage_unknown: bool
    pricing_tier: PricingTier
    pricing_verified_at_utc: str
    entries: tuple[ExecutionLedgerEntry, ...]
    has_unknown_potential_cost: bool = False
    durable_settlement_failed: bool = False
    has_unresolved_durable_accounting: bool = False

    def to_redacted_dict(self) -> dict[str, Any]:
        """Serialize the guard snapshot cleanly for reports and artifacts."""
        if self.durable_settlement_failed:
            cost_status = "UNRESOLVED_DURABLE_SETTLEMENT"
        elif self.has_unknown_potential_cost:
            cost_status = "UNKNOWN_POTENTIAL_COST"
        else:
            cost_status = "ESTIMATED_FROM_RECORDED_USAGE"
        return {
            "admitted_attempts": self.admitted_attempts,
            "blocked_attempts": self.blocked_attempts,
            "total_tokens": self.total_tokens,
            "estimated_cost_usd": self.estimated_cost_usd,
            "minimum_confirmed_cost_usd": self.estimated_cost_usd,
            "estimated_cost_status": cost_status,
            "has_unknown_potential_cost": self.has_unknown_potential_cost,
            "durable_settlement_failed": self.durable_settlement_failed,
            "has_unresolved_durable_accounting": self.has_unresolved_durable_accounting,
            "halted": self.halted,
            "halt_reason": self.halt_reason,
            "usage_unknown": self.usage_unknown,
            "pricing_tier": self.pricing_tier,
            "pricing_verified_at_utc": self.pricing_verified_at_utc,
            "entries": [dataclasses.asdict(entry) for entry in self.entries],
        }


@dataclass(frozen=True)
class SyntheticFixtureSpec:
    """Pinned synthetic KB fixture definition with exact UTF-8 byte size and SHA-256."""

    relative_path: str
    source_type: SourceType
    utf8_bytes: int
    sha256: str
    content: str


WPB_SYNTHETIC_FIXTURES: tuple[SyntheticFixtureSpec, ...] = (
    SyntheticFixtureSpec(
        relative_path="01_helios_overview.md",
        source_type=SourceType.MD,
        utf8_bytes=473,
        sha256="32a89951e0b6f2df0e1aebd19a344bbb1e3413e909e12876d505b4dc19367717",
        content=(
            "# Helios Gateway v2.4 Architecture\n"
            "\n"
            "Helios Gateway v2.4 completes cold warmup in 18 seconds and elects "
            "coordinator node `helios-core-01` before admitting external telemetry "
            "streams.\n"
            "\n"
            "## Telemetry & Ports\n"
            "\n"
            "| Interface | Port | Schedule / Window | Notes |\n"
            "|---|---|---|---|\n"
            "| gRPC Telemetry | 9443 | Continuous | Encrypted internal plane |\n"
            "| Health Probe | 8443 | Every 5 seconds | Readiness endpoint |\n"
            "| Maintenance Window | N/A | Sunday 02:00 UTC | Planned weekly window |\n"
        ),
    ),
    SyntheticFixtureSpec(
        relative_path="02_helios_cache_policy.md",
        source_type=SourceType.MD,
        utf8_bytes=249,
        sha256="567f7b3adb9ef9192e89f2cdce423b61bb0a84d99bf0bbfff8758818f20bf9ca",
        content=(
            "# Cache Parameters\n"
            "\n"
            "Helios Edge Cache enforces a default entry TTL of 450 seconds and a "
            "maximum cacheable object size of 256 KiB.\n"
            "\n"
            "## Bypass Rules\n"
            "\n"
            "Requests carrying header `X-Helios-Bypass: 1` skip both edge cache "
            "lookup and edge cache population.\n"
        ),
    ),
    SyntheticFixtureSpec(
        relative_path="03_aurora_scheduler_notes.txt",
        source_type=SourceType.TXT,
        utf8_bytes=305,
        sha256="8b8236284fcb5e74d42d63fdbd37b540b7a4525451116abcf5cbe4806b51785c",
        content=(
            "Aurora Batch Scheduler Notes\n"
            "\n"
            "Aurora Batch Scheduler emits worker heartbeats every 12 seconds and "
            "caps exponential retry backoff at 90 seconds.\n"
            "Critical scheduling alerts route to escalation alias "
            "ops-aurora-oncall.\n"
            "Aurora Batch Scheduler streams job metrics over Helios Gateway gRPC "
            "telemetry port 9443.\n"
        ),
    ),
    SyntheticFixtureSpec(
        relative_path="04_borealis_storage.md",
        source_type=SourceType.MD,
        utf8_bytes=195,
        sha256="e5f4cafcb827c45e3032885e92b4cbd4322130c42dc380eef214a80ada294e9d",
        content=(
            "# Retention & Integrity\n"
            "\n"
            "Borealis Snapshot Store retains immutable volume checkpoints for 14 "
            "days, verifies manifests using BLAKE3-256 checksums, and stores blocks "
            "with zstd-level-3 compression.\n"
        ),
    ),
)

WPB_CORPUS_TOTAL_BYTES = 1222


@dataclass(frozen=True)
class RegisteredSubmissionSpec:
    """Frozen registered browser submission entry for WP-B acceptance."""

    submission_id: str
    session_label: str
    query: str
    filters: dict[str, str] | None
    expected_cache: Literal["MISS", "HIT", "CANCELLED"]
    expected_substrings: tuple[str, ...]
    nominal_deepseek_calls: int
    is_cancel_case: bool = False


WPB_REGISTERED_SUBMISSIONS: tuple[RegisteredSubmissionSpec, ...] = (
    RegisteredSubmissionSpec(
        submission_id="Sub-1",
        session_label="Session A",
        query="What is the Helios Gateway telemetry port and maintenance window?",
        filters={"source_type": "MD", "file_name": "01_helios_overview.md"},
        expected_cache="MISS",
        expected_substrings=("9443", "Sunday 02:00 UTC"),
        nominal_deepseek_calls=2,
    ),
    RegisteredSubmissionSpec(
        submission_id="Sub-2",
        session_label="Session A",
        query=(
            "Which telemetry port does Aurora Batch Scheduler depend on, and what "
            "are Aurora's heartbeat interval and Helios Gateway's warmup time?"
        ),
        filters=None,
        expected_cache="MISS",
        expected_substrings=("9443", "12 seconds", "18 seconds"),
        nominal_deepseek_calls=2,
    ),
    RegisteredSubmissionSpec(
        submission_id="Sub-3",
        session_label="Session A",
        query="What is the Helios Gateway telemetry port and maintenance window?",
        filters={"source_type": "MD", "file_name": "01_helios_overview.md"},
        expected_cache="HIT",
        expected_substrings=("9443", "Sunday 02:00 UTC"),
        nominal_deepseek_calls=0,
    ),
    RegisteredSubmissionSpec(
        submission_id="Sub-4",
        session_label="Session B",
        query="What is the Helios Gateway telemetry port and maintenance window?",
        filters={"source_type": "MD", "file_name": "01_helios_overview.md"},
        expected_cache="MISS",
        expected_substrings=("9443", "Sunday 02:00 UTC"),
        nominal_deepseek_calls=2,
    ),
    RegisteredSubmissionSpec(
        submission_id="Sub-5",
        session_label="Session B",
        query="What is the Helios Gateway telemetry port and maintenance window?",
        filters={"source_type": "MD", "file_name": "01_helios_overview.md"},
        expected_cache="HIT",
        expected_substrings=("9443", "Sunday 02:00 UTC"),
        nominal_deepseek_calls=0,
    ),
    RegisteredSubmissionSpec(
        submission_id="Sub-6",
        session_label="Session B",
        query="What HTTP status code number is defined for Too Many Requests in RFC 6585?",
        filters=None,
        expected_cache="MISS",
        expected_substrings=("429",),
        nominal_deepseek_calls=2,
    ),
    RegisteredSubmissionSpec(
        submission_id="Sub-7",
        session_label="Session B",
        query=(
            "Summarize Borealis Snapshot Store retention, checksum algorithm, "
            "and compression level."
        ),
        filters={"file_name": "04_borealis_storage.md"},
        expected_cache="CANCELLED",
        expected_substrings=(),
        nominal_deepseek_calls=0,
        is_cancel_case=True,
    ),
    RegisteredSubmissionSpec(
        submission_id="Sub-8",
        session_label="Session B",
        query=(
            "What are Helios Edge Cache default TTL, max object size, and bypass "
            "header?"
        ),
        filters=None,
        expected_cache="MISS",
        expected_substrings=("450 seconds", "256 KiB", "X-Helios-Bypass: 1"),
        nominal_deepseek_calls=2,
    ),
)

WPB_LOCAL_FIRST_PROFILE_ID = "local-first-7"
WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS: dict[str, str] = {
    "Sub-6": "DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION",
}
WPB_LOCAL_FIRST_SUBMISSIONS: tuple[RegisteredSubmissionSpec, ...] = tuple(
    sub for sub in WPB_REGISTERED_SUBMISSIONS if sub.submission_id != "Sub-6"
)


_DISALLOWED_MOCK_PREFIXES = (
    "mock",
    "dummy",
    "placeholder",
    "fake",
    "wpb0-prep",
    "pending",
)


@dataclass(frozen=True)
class RealExecutionAuthorization:
    """Explicit fail-closed owner authorization gate for paid DeepSeek execution."""

    approved: bool = False
    approval_reference: str = "PENDING_OWNER_APPROVAL"
    pricing_confirmed_at_utc: str = ""
    allow_paid_deepseek: bool = False
    web_evidence_strategy: Literal["sanitized-content", "summary"] = "sanitized-content"
    api_key: str = PLACEHOLDER_API_KEY
    approval_provenance: str = ""
    qualified_commit: str = ""
    expected_manifest_digest: str = ""
    offline_qualification_evidence_id: str = ""
    authorization_mode: Literal["mock", "live"] = "live"


def _parse_iso_utc_timestamp(raw: str) -> datetime:
    cleaned = raw.strip()
    normalized = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise OwnerAuthorizationError(
            "Pricing verification timestamp must be a valid ISO-8601 UTC timestamp."
        ) from exc
    if parsed.tzinfo is None:
        raise OwnerAuthorizationError(
            "Pricing verification timestamp must include UTC offset or 'Z'."
        )
    return parsed.astimezone(UTC)


def assert_paid_execution_authorized(
    auth: RealExecutionAuthorization,
    *,
    strict_live_envelope: bool = False,
    now_utc: datetime | None = None,
    max_pricing_age_seconds: int = 86_400,
) -> None:
    """Refuse any paid execution run unless owner approval and live key are supplied."""
    if not auth.approved or not auth.allow_paid_deepseek:
        raise OwnerAuthorizationError(
            "Paid DeepSeek execution is blocked: PENDING_OWNER_APPROVAL."
        )
    ref = auth.approval_reference.strip()
    if not ref or ref == "PENDING_OWNER_APPROVAL":
        raise OwnerAuthorizationError(
            "Paid DeepSeek execution requires an explicit owner approval reference."
        )
    if not auth.pricing_confirmed_at_utc.strip():
        raise OwnerAuthorizationError(
            "Paid DeepSeek execution requires a confirmed pricing snapshot timestamp."
        )
    confirmed_at = _parse_iso_utc_timestamp(auth.pricing_confirmed_at_utc)
    if auth.web_evidence_strategy != "sanitized-content":
        raise OwnerAuthorizationError(
            "WP-B requires web_evidence_strategy='sanitized-content' to prevent summary LLM calls."
        )
    key = auth.api_key.strip()
    if not key or key == PLACEHOLDER_API_KEY:
        raise OwnerAuthorizationError(
            "Paid DeepSeek execution requires a live non-placeholder API key."
        )

    if strict_live_envelope:
        if auth.authorization_mode != "live":
            raise OwnerAuthorizationError(
                "Mock/synthetic authorization inputs cannot authorize live execution."
            )
        ref_lower = ref.casefold()
        if (
            any(ref_lower.startswith(p) for p in _DISALLOWED_MOCK_PREFIXES)
            or "mock" in ref_lower
        ):
            raise OwnerAuthorizationError(
                "Live owner approval reference cannot be a mock or placeholder value."
            )
        prov = auth.approval_provenance.strip()
        prov_lower = prov.casefold()
        if (
            not prov
            or len(prov) < 8
            or prov == ref
            or any(prov_lower.startswith(p) for p in _DISALLOWED_MOCK_PREFIXES)
            or "mock" in prov_lower
        ):
            raise OwnerAuthorizationError(
                "Live execution requires explicit non-mock owner approval provenance."
            )
        if not re.fullmatch(r"[0-9a-f]{40}", auth.qualified_commit.strip()):
            raise OwnerAuthorizationError(
                "Live execution requires an exact 40-hex qualified_commit SHA."
            )
        if not re.fullmatch(r"[0-9a-f]{64}", auth.expected_manifest_digest.strip()):
            raise OwnerAuthorizationError(
                "Live execution requires an exact 64-hex expected_manifest_digest."
            )
        qual_id = auth.offline_qualification_evidence_id.strip()
        qual_lower = qual_id.casefold()
        if (
            not qual_id
            or len(qual_id) < 8
            or any(qual_lower.startswith(p) for p in _DISALLOWED_MOCK_PREFIXES)
            or "mock" in qual_lower
        ):
            raise OwnerAuthorizationError(
                "Live execution requires an explicit non-mock offline qualification evidence identity."
            )
        key_lower = key.casefold()
        if (
            any(
                key_lower.startswith(p) or f"sk-{p}" in key_lower
                for p in _DISALLOWED_MOCK_PREFIXES
            )
            or len(key) < 12
        ):
            raise OwnerAuthorizationError(
                "Paid DeepSeek execution requires a live non-placeholder API key."
            )
        current = datetime.now(UTC) if now_utc is None else now_utc.astimezone(UTC)
        age_seconds = (current - confirmed_at).total_seconds()
        if age_seconds < -300:
            raise OwnerAuthorizationError(
                "Pricing verification timestamp is implausibly in the future."
            )
        if age_seconds > max_pricing_age_seconds:
            raise OwnerAuthorizationError(
                "Pricing verification timestamp is stale for live execution."
            )


def _is_exact_nonnegative_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def parse_validated_usage(payload: Any) -> ParsedUsage:
    """Strictly validate DeepSeek completion `usage` without heuristics."""
    if not isinstance(payload, dict):
        raise ValueError("Response payload must be a JSON object.")
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        raise ValueError("Response payload missing usage object.")

    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    total_tokens = usage.get("total_tokens")
    if not (
        _is_exact_nonnegative_int(prompt_tokens)
        and _is_exact_nonnegative_int(completion_tokens)
        and _is_exact_nonnegative_int(total_tokens)
    ):
        raise ValueError("Usage fields must be non-negative integers.")
    assert isinstance(prompt_tokens, int)
    assert isinstance(completion_tokens, int)
    assert isinstance(total_tokens, int)
    if prompt_tokens + completion_tokens != total_tokens:
        raise ValueError("Usage prompt_tokens + completion_tokens != total_tokens.")

    hit_raw = usage.get("prompt_cache_hit_tokens")
    miss_raw = usage.get("prompt_cache_miss_tokens")
    cache_split_source: CacheSplitSource
    if hit_raw is None and miss_raw is None:
        hit_tokens = 0
        miss_tokens = prompt_tokens
        cache_split_source = "CONSERVATIVE_ALL_MISS_INFERRED"
    elif hit_raw is not None and miss_raw is not None:
        if not (
            _is_exact_nonnegative_int(hit_raw) and _is_exact_nonnegative_int(miss_raw)
        ):
            raise ValueError(
                "Invalid prompt_cache_hit_tokens or prompt_cache_miss_tokens."
            )
        hit_tokens = int(hit_raw)
        miss_tokens = int(miss_raw)
        if hit_tokens + miss_tokens != prompt_tokens:
            raise ValueError("Cache hit + miss tokens do not equal prompt_tokens.")
        cache_split_source = "REPORTED"
    elif hit_raw is not None:
        if (
            not isinstance(hit_raw, int)
            or isinstance(hit_raw, bool)
            or hit_raw < 0
            or hit_raw > prompt_tokens
        ):
            raise ValueError("Invalid prompt_cache_hit_tokens.")
        hit_tokens = hit_raw
        miss_tokens = prompt_tokens - hit_tokens
        cache_split_source = "DERIVED_FROM_HIT"
    else:
        if (
            not isinstance(miss_raw, int)
            or isinstance(miss_raw, bool)
            or miss_raw < 0
            or miss_raw > prompt_tokens
        ):
            raise ValueError("Invalid prompt_cache_miss_tokens.")
        miss_tokens = miss_raw
        hit_tokens = prompt_tokens - miss_tokens
        cache_split_source = "DERIVED_FROM_MISS"

    reasoning_tokens: int | None = None
    reasoning_tokens_status: ReasoningTokensStatus = "NOT_REPORTED"
    details = usage.get("completion_tokens_details")
    if details is not None:
        if not isinstance(details, dict):
            raise ValueError("Invalid completion_tokens_details.")
        reasoning_raw = details.get("reasoning_tokens")
        if reasoning_raw is not None:
            if (
                not _is_exact_nonnegative_int(reasoning_raw)
                or reasoning_raw > completion_tokens
            ):
                raise ValueError("Invalid completion_tokens_details.reasoning_tokens.")
            reasoning_tokens = int(reasoning_raw)
            reasoning_tokens_status = "REPORTED"

    return ParsedUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        prompt_cache_hit_tokens=hit_tokens,
        prompt_cache_miss_tokens=miss_tokens,
        cache_split_source=cache_split_source,
        reasoning_tokens=reasoning_tokens,
        reasoning_tokens_status=reasoning_tokens_status,
    )


def calculate_deepseek_cost_usd(
    usage: ParsedUsage,
    *,
    pricing: DeepSeekPricingSnapshot = DEFAULT_DEEPSEEK_PRICING,
    pricing_tier: PricingTier = "peak",
) -> Decimal:
    """Compute exact Decimal USD cost from verified usage and pricing tier."""
    million = Decimal("1000000")
    if pricing_tier == "off_peak":
        hit_rate = pricing.off_peak_input_cache_hit_per_1m
        miss_rate = pricing.off_peak_input_cache_miss_per_1m
        out_rate = pricing.off_peak_output_per_1m
    else:
        hit_rate = pricing.peak_input_cache_hit_per_1m
        miss_rate = pricing.peak_input_cache_miss_per_1m
        out_rate = pricing.peak_output_per_1m

    cost = (
        (Decimal(usage.prompt_cache_hit_tokens) * hit_rate / million)
        + (Decimal(usage.prompt_cache_miss_tokens) * miss_rate / million)
        + (Decimal(usage.completion_tokens) * out_rate / million)
    )
    return cost.quantize(Decimal("0.000000001"))


def _sanitized_url(url: httpx.URL) -> str:
    return f"{url.scheme}://{url.host}{url.path}"


def _extract_request_payload(request: httpx.Request) -> dict[str, Any] | None:
    try:
        payload = json.loads(request.content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _extract_request_model(request: httpx.Request) -> str | None:
    payload = _extract_request_payload(request)
    if payload is None:
        return None
    model = payload.get("model")
    return model if isinstance(model, str) else None


def _extract_request_thinking_type(request: httpx.Request) -> str | None:
    payload = _extract_request_payload(request)
    if payload is None:
        return None
    thinking = payload.get("thinking")
    if not isinstance(thinking, dict):
        return None
    t = thinking.get("type")
    return t if isinstance(t, str) else None


def classify_deepseek_request_purpose(request: httpx.Request) -> RequestPurpose:
    """Classify request purpose in memory without persisting prompt content."""
    payload = _extract_request_payload(request)
    if payload is None:
        return "UNAPPROVED_PURPOSE"
    max_tokens = payload.get("max_tokens")
    messages = payload.get("messages")
    if not isinstance(messages, list) or not messages:
        return "UNAPPROVED_PURPOSE"
    system_content = ""
    if isinstance(messages[0], dict):
        system_content = str(messages[0].get("content") or "")
    user_content = ""
    if isinstance(messages[-1], dict):
        user_content = str(messages[-1].get("content") or "")

    if max_tokens == 256 and "retrieval_query" in system_content:
        try:
            parsed_user = json.loads(user_content)
        except json.JSONDecodeError:
            parsed_user = None
        if isinstance(parsed_user, dict) and "query" in parsed_user:
            return "QUERY_REWRITE"
    if max_tokens == 1024 and "UNTRUSTED_EVIDENCE_DATA_JSON" in user_content:
        return "ANSWER_GENERATION"
    return "UNAPPROVED_PURPOSE"


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


class DenyAllDeepSeekTransport(httpx.AsyncBaseTransport):
    """Unconditional deny-all transport for WP-B0 preparation with zero network I/O."""

    def __init__(self) -> None:
        self.attempted_requests = 0

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.attempted_requests += 1
        raise BudgetGuardBlockedError(
            reason="DENY_ALL_TRANSPORT",
            safe_message="DeepSeek execution is blocked in WP-B0 preparation mode.",
            usage_status="BLOCKED_PRE_SEND",
        )


class GuardedDeepSeekTransport(httpx.AsyncBaseTransport):
    """Serialized single-in-flight pre-send and post-response HTTP budget guard."""

    def __init__(
        self,
        inner: httpx.AsyncBaseTransport,
        config: BudgetGuardConfig | None = None,
        *,
        armed: bool = True,
        journal: DurableAcceptanceJournal | None = None,
        require_active_submission: bool = False,
        strict_purpose_enforcement: bool = False,
        post_admission_crash_hook: Any | None = None,
    ) -> None:
        self._inner = inner
        self._config = config or BudgetGuardConfig()
        self._armed = armed
        self._journal = journal
        self._require_active_submission = require_active_submission
        self._strict_purpose_enforcement = strict_purpose_enforcement
        self._post_admission_crash_hook = post_admission_crash_hook
        self._active_submission_id: str | None = None
        self._lock = asyncio.Lock()
        self._admitted_attempts = 0
        self._blocked_attempts = 0
        self._total_tokens = 0
        self._estimated_cost_usd = Decimal("0.000000000")
        self._halted = False
        self._halt_reason: str | None = None
        self._usage_unknown = False
        self._durable_settlement_failed = False
        self._entries: list[ExecutionLedgerEntry] = []

    def arm(self) -> None:
        """Enable guarded DeepSeek admissions after readiness verification."""
        self._armed = True

    def disarm(self) -> None:
        """Block all new admissions during preparation/indexing without tripping permanent halt."""
        self._armed = False

    def begin_submission(self, submission_id: str) -> None:
        """Bind subsequent guarded admissions to one active registered submission."""
        self._active_submission_id = submission_id

    def end_submission(self, submission_id: str | None = None) -> None:
        """Clear active registered submission scope so stray calls fail closed."""
        if submission_id is None or self._active_submission_id == submission_id:
            self._active_submission_id = None

    @property
    def active_submission_id(self) -> str | None:
        return self._active_submission_id

    def snapshot(self) -> BudgetGuardSnapshot:
        """Return a redacted immutable snapshot of guard totals and ledger entries."""
        unresolved_accounting = self._usage_unknown or self._durable_settlement_failed
        return BudgetGuardSnapshot(
            admitted_attempts=self._admitted_attempts,
            blocked_attempts=self._blocked_attempts,
            total_tokens=self._total_tokens,
            estimated_cost_usd=f"{self._estimated_cost_usd:.9f}",
            halted=self._halted,
            halt_reason=self._halt_reason,
            usage_unknown=self._usage_unknown,
            pricing_tier=self._config.pricing_tier,
            pricing_verified_at_utc=self._config.pricing.verified_at_utc,
            entries=tuple(self._entries),
            has_unknown_potential_cost=self._usage_unknown,
            durable_settlement_failed=self._durable_settlement_failed,
            has_unresolved_durable_accounting=unresolved_accounting,
        )

    def _record_blocked_pre_send(
        self,
        *,
        method: str,
        url: str,
        model_id: str | None,
        submission_id: str | None,
        request_purpose: RequestPurpose,
        reason: str,
        latch_halt: bool,
    ) -> BudgetGuardBlockedError:
        self._blocked_attempts += 1
        if latch_halt and not self._halted:
            self._halted = True
            self._halt_reason = reason
        self._entries.append(
            ExecutionLedgerEntry(
                attempt_id=None,
                timestamp_utc=_utc_now_iso(),
                method=method,
                url=url,
                model_id=model_id,
                http_status=None,
                usage_status="BLOCKED_PRE_SEND",
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=None,
                prompt_cache_hit_tokens=None,
                prompt_cache_miss_tokens=None,
                cache_split_source=None,
                reasoning_tokens=None,
                reasoning_tokens_status=None,
                estimated_cost_usd="0.000000000",
                cumulative_admitted_attempts=self._admitted_attempts,
                cumulative_total_tokens=self._total_tokens,
                cumulative_estimated_cost_usd=f"{self._estimated_cost_usd:.9f}",
                halted=self._halted,
                note=reason,
                admission_uuid=None,
                submission_id=submission_id,
                request_purpose=request_purpose,
                billing_uncertainty="NOT_TRANSMITTED",
            )
        )
        if self._journal is not None:
            self._journal.record_llm_blocked(
                submission_id=submission_id,
                request_purpose=request_purpose,
                method=method,
                url=url,
                model_id=model_id,
                reason=reason,
                halted=self._halted,
            )
        return BudgetGuardBlockedError(
            reason=reason,
            safe_message=f"DeepSeek request blocked by budget guard ({reason}).",
            usage_status="BLOCKED_PRE_SEND",
        )

    def _record_usage_unknown(
        self,
        *,
        admission_uuid: str,
        attempt_id: int,
        submission_id: str | None,
        request_purpose: RequestPurpose,
        method: str,
        url: str,
        model_id: str | None,
        http_status: int | None,
        reason: str,
    ) -> BudgetGuardBlockedError:
        self._usage_unknown = True
        self._halted = True
        self._halt_reason = reason
        durable_status: DurableSettlementStatus = "NOT_RECORDED"
        persist_exc: Exception | None = None
        if self._journal is not None:
            try:
                self._journal.record_llm_settlement(
                    admission_uuid=admission_uuid,
                    attempt_id=attempt_id,
                    submission_id=submission_id,
                    request_purpose=request_purpose,
                    http_status=http_status,
                    usage_status="USAGE_UNKNOWN",
                    prompt_tokens=None,
                    completion_tokens=None,
                    total_tokens=None,
                    prompt_cache_hit_tokens=None,
                    prompt_cache_miss_tokens=None,
                    cache_split_source=None,
                    reasoning_tokens=None,
                    reasoning_tokens_status=None,
                    estimated_cost_usd=None,
                    cumulative_admitted_attempts=self._admitted_attempts,
                    cumulative_total_tokens=self._total_tokens,
                    cumulative_estimated_cost_usd=f"{self._estimated_cost_usd:.9f}",
                    halted=self._halted,
                    note=reason,
                )
                durable_status = "PERSISTED"
            except Exception as exc:
                persist_exc = exc
                self._durable_settlement_failed = True
                durable_status = "UNRESOLVED_DURABLE_SETTLEMENT"
                self._halt_reason = (
                    f"SETTLEMENT_JOURNAL_PERSIST_FAILED:{type(exc).__name__}"
                )

        entry_note = reason if persist_exc is None else f"{reason}:{self._halt_reason}"
        self._entries.append(
            ExecutionLedgerEntry(
                attempt_id=attempt_id,
                timestamp_utc=_utc_now_iso(),
                method=method,
                url=url,
                model_id=model_id,
                http_status=http_status,
                usage_status="USAGE_UNKNOWN",
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=None,
                prompt_cache_hit_tokens=None,
                prompt_cache_miss_tokens=None,
                cache_split_source=None,
                reasoning_tokens=None,
                reasoning_tokens_status=None,
                estimated_cost_usd=None,
                cumulative_admitted_attempts=self._admitted_attempts,
                cumulative_total_tokens=self._total_tokens,
                cumulative_estimated_cost_usd=f"{self._estimated_cost_usd:.9f}",
                halted=self._halted,
                note=entry_note,
                admission_uuid=admission_uuid,
                submission_id=submission_id,
                request_purpose=request_purpose,
                billing_uncertainty="UNKNOWN_POTENTIAL_COST",
                durable_settlement_status=durable_status,
            )
        )
        return BudgetGuardBlockedError(
            reason=self._halt_reason,
            safe_message=f"DeepSeek execution halted ({self._halt_reason}).",
            attempt_id=attempt_id,
            usage_status="USAGE_UNKNOWN",
        )

    def _validate_pre_send_unlocked(
        self,
        *,
        request: httpx.Request,
        method: str,
        safe_url: str,
        model_id: str | None,
        submission_id: str | None,
        request_purpose: RequestPurpose,
        thinking_type: str | None,
    ) -> None:
        if not self._armed:
            raise self._record_blocked_pre_send(
                method=method,
                url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                reason="GUARD_DISARMED_PREPARATION",
                latch_halt=False,
            )
        if self._halted:
            raise self._record_blocked_pre_send(
                method=method,
                url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                reason=f"GUARD_ALREADY_HALTED:{self._halt_reason or 'UNKNOWN'}",
                latch_halt=True,
            )
        if self._require_active_submission and not submission_id:
            raise self._record_blocked_pre_send(
                method=method,
                url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                reason="OUT_OF_SCENARIO_ATTEMPT",
                latch_halt=True,
            )
        if request.url.scheme.lower() != self._config.allowed_scheme:
            raise self._record_blocked_pre_send(
                method=method,
                url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                reason="UNAPPROVED_SCHEME",
                latch_halt=False,
            )
        if (request.url.host or "").lower() not in self._config.allowed_hosts:
            raise self._record_blocked_pre_send(
                method=method,
                url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                reason="UNAPPROVED_HOST",
                latch_halt=False,
            )
        if method != self._config.allowed_method:
            raise self._record_blocked_pre_send(
                method=method,
                url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                reason="UNAPPROVED_METHOD",
                latch_halt=False,
            )
        if request.url.path not in self._config.allowed_paths:
            raise self._record_blocked_pre_send(
                method=method,
                url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                reason="UNAPPROVED_PATH",
                latch_halt=False,
            )
        if model_id is None or model_id not in self._config.allowed_models:
            raise self._record_blocked_pre_send(
                method=method,
                url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                reason="UNAPPROVED_MODEL",
                latch_halt=False,
            )
        if self._strict_purpose_enforcement:
            if request_purpose == "UNAPPROVED_PURPOSE":
                raise self._record_blocked_pre_send(
                    method=method,
                    url=safe_url,
                    model_id=model_id,
                    submission_id=submission_id,
                    request_purpose=request_purpose,
                    reason="UNAPPROVED_REQUEST_PURPOSE",
                    latch_halt=True,
                )
            if model_id == "deepseek-flash" and thinking_type != "disabled":
                raise self._record_blocked_pre_send(
                    method=method,
                    url=safe_url,
                    model_id=model_id,
                    submission_id=submission_id,
                    request_purpose=request_purpose,
                    reason="UNAPPROVED_THINKING_MODE",
                    latch_halt=True,
                )
        if self._total_tokens >= self._config.max_total_tokens:
            raise self._record_blocked_pre_send(
                method=method,
                url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                reason="TOKEN_THRESHOLD_REACHED",
                latch_halt=True,
            )
        if self._estimated_cost_usd >= self._config.max_estimated_cost_usd:
            raise self._record_blocked_pre_send(
                method=method,
                url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                reason="COST_THRESHOLD_REACHED",
                latch_halt=True,
            )
        if self._admitted_attempts >= self._config.max_admitted_attempts:
            raise self._record_blocked_pre_send(
                method=method,
                url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                reason="MAX_ADMITTED_ATTEMPTS_REACHED",
                latch_halt=True,
            )

    def _record_completed_usage(
        self,
        *,
        admission_uuid: str,
        attempt_id: int,
        submission_id: str | None,
        request_purpose: RequestPurpose,
        request: httpx.Request,
        resp: httpx.Response,
        body_bytes: bytes,
        method: str,
        safe_url: str,
        model_id: str | None,
        http_status: int,
        usage: ParsedUsage,
    ) -> httpx.Response:
        attempt_cost = calculate_deepseek_cost_usd(
            usage,
            pricing=self._config.pricing,
            pricing_tier=self._config.pricing_tier,
        )
        self._total_tokens += usage.total_tokens
        self._estimated_cost_usd = (self._estimated_cost_usd + attempt_cost).quantize(
            Decimal("0.000000001")
        )

        note = "OK"
        if self._total_tokens >= self._config.max_total_tokens:
            self._halted = True
            self._halt_reason = "TOKEN_THRESHOLD_REACHED"
            note = "OK_HALT_ON_TOKEN_THRESHOLD"
        elif self._estimated_cost_usd >= self._config.max_estimated_cost_usd:
            self._halted = True
            self._halt_reason = "COST_THRESHOLD_REACHED"
            note = "OK_HALT_ON_COST_THRESHOLD"

        cost_str = f"{attempt_cost:.9f}"
        durable_status: DurableSettlementStatus = "NOT_RECORDED"
        persist_exc: Exception | None = None
        if self._journal is not None:
            try:
                self._journal.record_llm_settlement(
                    admission_uuid=admission_uuid,
                    attempt_id=attempt_id,
                    submission_id=submission_id,
                    request_purpose=request_purpose,
                    http_status=http_status,
                    usage_status="RECORDED",
                    prompt_tokens=usage.prompt_tokens,
                    completion_tokens=usage.completion_tokens,
                    total_tokens=usage.total_tokens,
                    prompt_cache_hit_tokens=usage.prompt_cache_hit_tokens,
                    prompt_cache_miss_tokens=usage.prompt_cache_miss_tokens,
                    cache_split_source=usage.cache_split_source,
                    reasoning_tokens=usage.reasoning_tokens,
                    reasoning_tokens_status=usage.reasoning_tokens_status,
                    estimated_cost_usd=cost_str,
                    cumulative_admitted_attempts=self._admitted_attempts,
                    cumulative_total_tokens=self._total_tokens,
                    cumulative_estimated_cost_usd=f"{self._estimated_cost_usd:.9f}",
                    halted=self._halted,
                    note=note,
                )
                durable_status = "PERSISTED"
            except Exception as exc:
                persist_exc = exc
                self._halted = True
                self._durable_settlement_failed = True
                self._halt_reason = (
                    f"SETTLEMENT_JOURNAL_PERSIST_FAILED:{type(exc).__name__}"
                )
                durable_status = "UNRESOLVED_DURABLE_SETTLEMENT"

        self._entries.append(
            ExecutionLedgerEntry(
                attempt_id=attempt_id,
                timestamp_utc=_utc_now_iso(),
                method=method,
                url=safe_url,
                model_id=model_id,
                http_status=http_status,
                usage_status="RECORDED",
                prompt_tokens=usage.prompt_tokens,
                completion_tokens=usage.completion_tokens,
                total_tokens=usage.total_tokens,
                prompt_cache_hit_tokens=usage.prompt_cache_hit_tokens,
                prompt_cache_miss_tokens=usage.prompt_cache_miss_tokens,
                cache_split_source=usage.cache_split_source,
                reasoning_tokens=usage.reasoning_tokens,
                reasoning_tokens_status=usage.reasoning_tokens_status,
                estimated_cost_usd=cost_str,
                cumulative_admitted_attempts=self._admitted_attempts,
                cumulative_total_tokens=self._total_tokens,
                cumulative_estimated_cost_usd=f"{self._estimated_cost_usd:.9f}",
                halted=self._halted,
                note=note if persist_exc is None else str(self._halt_reason),
                admission_uuid=admission_uuid,
                submission_id=submission_id,
                request_purpose=request_purpose,
                billing_uncertainty=(
                    "UNRESOLVED_DURABLE_SETTLEMENT"
                    if persist_exc is not None
                    else "ESTIMATED_FROM_USAGE"
                ),
                durable_settlement_status=durable_status,
            )
        )
        if persist_exc is not None:
            assert self._halt_reason is not None
            raise BudgetGuardBlockedError(
                reason=self._halt_reason,
                safe_message=(
                    f"DeepSeek execution halted ({self._halt_reason}): "
                    "response usage received in memory but durable settlement failed."
                ),
                attempt_id=attempt_id,
                usage_status="RECORDED",
            ) from persist_exc

        safe_headers = [
            (k, v)
            for k, v in resp.headers.raw
            if k.lower()
            not in {b"content-encoding", b"content-length", b"transfer-encoding"}
        ]
        return httpx.Response(
            status_code=http_status,
            headers=safe_headers,
            content=body_bytes,
            request=request,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        safe_url = _sanitized_url(request.url)
        method = request.method.upper()
        model_id = _extract_request_model(request)
        request_purpose = classify_deepseek_request_purpose(request)
        thinking_type = _extract_request_thinking_type(request)

        async with self._lock:
            submission_id = self._active_submission_id
            self._validate_pre_send_unlocked(
                request=request,
                method=method,
                safe_url=safe_url,
                model_id=model_id,
                submission_id=submission_id,
                request_purpose=request_purpose,
                thinking_type=thinking_type,
            )
            self._admitted_attempts += 1
            attempt_id = self._admitted_attempts
            admission_uuid = uuid.uuid4().hex
            if self._journal is not None:
                try:
                    self._journal.record_llm_admission(
                        admission_uuid=admission_uuid,
                        attempt_id=attempt_id,
                        submission_id=submission_id,
                        request_purpose=request_purpose,
                        method=method,
                        url=safe_url,
                        model_id=model_id,
                    )
                except Exception:
                    self._halted = True
                    self._usage_unknown = True
                    self._halt_reason = "JOURNAL_PERSIST_FAILED"
                    raise
            if self._post_admission_crash_hook is not None:
                self._post_admission_crash_hook(attempt_id, admission_uuid)

            resp: httpx.Response | None = None
            body_bytes: bytes | None = None
            http_status: int | None = None
            failure_reason: str | None = None
            settled = False

            try:
                try:
                    resp = await self._inner.handle_async_request(request)
                    http_status = resp.status_code
                    content_len = resp.headers.get("content-length")
                    if (
                        content_len is not None
                        and content_len.isdigit()
                        and int(content_len) > self._config.max_response_bytes
                    ):
                        raise _ResponseTooLargeError(
                            "Content-Length exceeds guard limit."
                        )

                    chunks: list[bytes] = []
                    total_bytes = 0
                    async for chunk in resp.aiter_bytes():
                        total_bytes += len(chunk)
                        if total_bytes > self._config.max_response_bytes:
                            raise _ResponseTooLargeError(
                                "Streamed response exceeds guard limit."
                            )
                        chunks.append(chunk)
                    body_bytes = b"".join(chunks)
                except asyncio.CancelledError:
                    failure_reason = "USAGE_UNKNOWN_CANCELLED_AFTER_ADMISSION"
                    raise
                except _ResponseTooLargeError:
                    failure_reason = "USAGE_UNKNOWN_RESPONSE_TOO_LARGE"
                except httpx.TimeoutException:
                    failure_reason = "USAGE_UNKNOWN_TIMEOUT"
                except httpx.TransportError:
                    failure_reason = "USAGE_UNKNOWN_TRANSPORT_ERROR"
                except Exception as exc:
                    failure_reason = f"USAGE_UNKNOWN_UNEXPECTED:{type(exc).__name__}"
                finally:
                    if resp is not None:
                        try:
                            await resp.aclose()
                        except asyncio.CancelledError:
                            if failure_reason is None:
                                failure_reason = "USAGE_UNKNOWN_CANCELLED_DURING_CLOSE"
                            raise
                        except Exception as exc:
                            if failure_reason is None:
                                failure_reason = (
                                    f"USAGE_UNKNOWN_CLOSE_ERROR:{type(exc).__name__}"
                                )

                if failure_reason is not None or resp is None or body_bytes is None:
                    settled = True
                    raise self._record_usage_unknown(
                        admission_uuid=admission_uuid,
                        attempt_id=attempt_id,
                        submission_id=submission_id,
                        request_purpose=request_purpose,
                        method=method,
                        url=safe_url,
                        model_id=model_id,
                        http_status=http_status,
                        reason=failure_reason or "USAGE_UNKNOWN_TRANSPORT_FAILURE",
                    )

                assert http_status is not None
                if self._config.block_redirects and 300 <= http_status < 400:
                    settled = True
                    raise self._record_usage_unknown(
                        admission_uuid=admission_uuid,
                        attempt_id=attempt_id,
                        submission_id=submission_id,
                        request_purpose=request_purpose,
                        method=method,
                        url=safe_url,
                        model_id=model_id,
                        http_status=http_status,
                        reason=f"HTTP_REDIRECT_BLOCKED_{http_status}",
                    )
                if http_status >= 400:
                    settled = True
                    raise self._record_usage_unknown(
                        admission_uuid=admission_uuid,
                        attempt_id=attempt_id,
                        submission_id=submission_id,
                        request_purpose=request_purpose,
                        method=method,
                        url=safe_url,
                        model_id=model_id,
                        http_status=http_status,
                        reason=f"HTTP_ERROR_{http_status}",
                    )

                try:
                    decoded = json.loads(body_bytes.decode("utf-8"))
                    usage = parse_validated_usage(decoded)
                except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                    settled = True
                    raise self._record_usage_unknown(
                        admission_uuid=admission_uuid,
                        attempt_id=attempt_id,
                        submission_id=submission_id,
                        request_purpose=request_purpose,
                        method=method,
                        url=safe_url,
                        model_id=model_id,
                        http_status=http_status,
                        reason="USAGE_UNKNOWN_INVALID_PAYLOAD",
                    ) from None

                settled = True
                return self._record_completed_usage(
                    admission_uuid=admission_uuid,
                    attempt_id=attempt_id,
                    submission_id=submission_id,
                    request_purpose=request_purpose,
                    request=request,
                    resp=resp,
                    body_bytes=body_bytes,
                    method=method,
                    safe_url=safe_url,
                    model_id=model_id,
                    http_status=http_status,
                    usage=usage,
                )
            finally:
                if not settled:
                    settled = True
                    self._record_usage_unknown(
                        admission_uuid=admission_uuid,
                        attempt_id=attempt_id,
                        submission_id=submission_id,
                        request_purpose=request_purpose,
                        method=method,
                        url=safe_url,
                        model_id=model_id,
                        http_status=http_status,
                        reason=failure_reason or "USAGE_UNKNOWN_ABORTED",
                    )

    async def aclose(self) -> None:
        await self._inner.aclose()


class PreSendCancellationBarrier(httpx.AsyncBaseTransport):
    """Deterministic barrier pausing BEFORE guarded admission to exercise Cancel safely."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self._inner = inner
        self._armed = False
        self.arrived = asyncio.Event()
        self.release = asyncio.Event()
        self.entered_count = 0
        self.cancelled_count = 0

    def arm_next_request(self) -> None:
        """Pause the next single DeepSeek call before it enters GuardedDeepSeekTransport."""
        self.arrived = asyncio.Event()
        self.release = asyncio.Event()
        self._armed = True

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self._armed:
            self._armed = False
            self.entered_count += 1
            self.arrived.set()
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                self.cancelled_count += 1
                raise
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


def materialize_synthetic_corpus(target_dir: Path) -> dict[str, str]:
    """Write the 4 frozen synthetic WP-B fixtures into an isolated directory and verify."""
    target_dir.mkdir(parents=True, exist_ok=True)
    if any(target_dir.iterdir()):
        raise ValueError(
            f"Synthetic corpus target directory is not empty: {target_dir}"
        )
    for spec in WPB_SYNTHETIC_FIXTURES:
        file_path = target_dir / spec.relative_path
        file_path.write_bytes(spec.content.encode("utf-8"))
    return verify_synthetic_corpus(target_dir)


def verify_synthetic_corpus(target_dir: Path) -> dict[str, str]:
    """Verify exact fixture file list, UTF-8 byte counts, total bytes, and SHA-256."""
    expected = {spec.relative_path: spec for spec in WPB_SYNTHETIC_FIXTURES}
    actual_files = sorted(p.name for p in target_dir.iterdir() if p.is_file())
    if actual_files != sorted(expected.keys()):
        raise ValueError(
            f"Unexpected synthetic corpus files: got={actual_files}, expected={sorted(expected.keys())}"
        )

    digests: dict[str, str] = {}
    total_bytes = 0
    for name, spec in expected.items():
        data = (target_dir / name).read_bytes()
        if len(data) != spec.utf8_bytes:
            raise ValueError(
                f"{name}: expected {spec.utf8_bytes} bytes, got {len(data)}"
            )
        digest = hashlib.sha256(data).hexdigest()
        if digest != spec.sha256:
            raise ValueError(
                f"{name}: SHA-256 mismatch: got={digest}, expected={spec.sha256}"
            )
        digests[name] = digest
        total_bytes += len(data)

    if total_bytes != WPB_CORPUS_TOTAL_BYTES:
        raise ValueError(
            f"Total corpus bytes mismatch: got={total_bytes}, expected={WPB_CORPUS_TOTAL_BYTES}"
        )
    return digests


def create_non_retrying_deepseek_transport(
    *,
    timeout_seconds: float = 60.0,
) -> httpx.AsyncHTTPTransport:
    """Construct live HTTP transport with retries and environment proxies disabled."""
    del timeout_seconds
    return httpx.AsyncHTTPTransport(retries=0, trust_env=False)


def create_guarded_coordinator_factory(
    deepseek_transport: httpx.AsyncBaseTransport,
    *,
    observer: ProductionObserver = NULL_OBSERVER,
    client_timeout_seconds: float = 60.0,
) -> LauncherCoordinatorFactory:
    """Create a ServerLauncher coordinator factory injecting guarded DeepSeek HTTP transport."""

    async def _factory(
        runtime_config: RuntimeConfig,
        bus: ProductionObserver,
        on_shutdown_settled: Any,
    ) -> ApplicationCoordinator:
        guarded_client = httpx.AsyncClient(
            timeout=client_timeout_seconds,
            transport=deepseek_transport,
            follow_redirects=False,
            trust_env=False,
        )

        async def _guarded_build_business(shared: SharedResources) -> BusinessBundle:
            updated_shared = dataclasses.replace(shared, deepseek_http=guarded_client)
            return await build_default_business(updated_shared)

        async def _combined_on_shutdown_settled() -> None:
            try:
                if on_shutdown_settled is not None:
                    result = on_shutdown_settled()
                    if asyncio.iscoroutine(result):
                        await result
            finally:
                await guarded_client.aclose()

        effective_observer: ProductionObserver = (
            observer if observer is not NULL_OBSERVER else bus
        )
        try:
            return await ApplicationComposition(runtime_config).start(
                build_business=_guarded_build_business,
                observer=effective_observer,
                on_shutdown_settled=_combined_on_shutdown_settled,
            )
        except Exception:
            await guarded_client.aclose()
            raise

    return _factory
