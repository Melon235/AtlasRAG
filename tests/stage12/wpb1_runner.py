"""Executable Stage 12 WP-B1 bounded real RAG acceptance runner & manifest gate."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import hmac
import importlib
import json
import os
import re
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import SecretStr

from atlasrag.config.models import RuntimeConfig
from atlasrag.domain.results import FinalLocalCitation
from atlasrag.providers.embedding.qwen import QWEN_MODEL_ID, QWEN_REVISION
from atlasrag.providers.reranker.bge import (
    BGE_RERANKER_MODEL_ID,
    BGE_RERANKER_REVISION,
)
from atlasrag.server.auth import (
    control_token_path,
    is_runtime_lock_active,
    read_secure_local_file,
    server_discovery_path,
)
from stage12.wpb_harness import (
    DEFAULT_DEEPSEEK_PRICING,
    PLACEHOLDER_API_KEY,
    WPB_CORPUS_TOTAL_BYTES,
    WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS,
    WPB_LOCAL_FIRST_PROFILE_ID,
    WPB_LOCAL_FIRST_SUBMISSIONS,
    WPB_SYNTHETIC_FIXTURES,
    BudgetGuardConfig,
    OwnerAuthorizationError,
    RealExecutionAuthorization,
    assert_paid_execution_authorized,
)
from stage12.wpb_journal import (
    DurableAcceptanceJournal,
    JournalPersistenceError,
    claim_durable_one_shot,
    default_live_claim_dir,
    reconcile_journal,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ACCEPTED_WPB0_COMMIT = "c86acc5c25415baaf7df61284443d3bb13ada344"
EXPECTED_CHUNK_COUNTS: dict[str, int] = {
    "01_helios_overview.md": 5,
    "02_helios_cache_policy.md": 4,
    "03_aurora_scheduler_notes.txt": 2,
    "04_borealis_storage.md": 2,
}
MOCK_SYNTHETIC_APPROVAL_REFERENCE = "MOCK_ONLY_SYNTHETIC_QUALIFICATION_REF"
MOCK_SYNTHETIC_APPROVAL_PROVENANCE = "MOCK_ONLY_SYNTHETIC_PROVENANCE"
MOCK_SYNTHETIC_QUALIFICATION_ID = "MOCK_ONLY_QUALIFICATION_ID"
MANIFEST_VERSION = "stage12-wpb1-local-first-7-v1"
EXECUTABLE_FILES = (
    "src/atlasrag/providers/generation/deepseek.py",
    "tests/stage12/wpb_harness.py",
    "tests/stage12/wpb_journal.py",
    "tests/stage12/wpb1_runner.py",
    "tests/integration/test_stage12_wpb1_acceptance.py",
    "scripts/stage12_wpb1_run.sh",
)

RunnerMode = Literal["mock", "live"]


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compute_executable_hashes(repo_root: Path = REPO_ROOT) -> dict[str, str]:
    """Return deterministic SHA-256 digests of the frozen WP-B1 executable files."""
    return {rel: _sha256_file(repo_root / rel) for rel in EXECUTABLE_FILES}


def validate_effective_runtime_config(
    runtime_config: RuntimeConfig,
    *,
    expected_device: str = "cuda",
    allow_mock_key: bool = False,
) -> dict[str, Any]:
    """Validate an actual RuntimeConfig object and return its redacted invariant summary."""
    if runtime_config.models.query_model_id != "deepseek-flash":
        raise OwnerAuthorizationError(
            f"Effective query_model_id must be 'deepseek-flash', got {runtime_config.models.query_model_id!r}."
        )
    if runtime_config.models.generation_model_id != "deepseek-flash":
        raise OwnerAuthorizationError(
            f"Effective generation_model_id must be 'deepseek-flash', got {runtime_config.models.generation_model_id!r}."
        )
    if runtime_config.models.model_device != expected_device:
        raise OwnerAuthorizationError(
            f"Effective model_device must be {expected_device!r}, got {runtime_config.models.model_device!r}."
        )
    if runtime_config.answer.web_evidence_strategy != "sanitized-content":
        raise OwnerAuthorizationError(
            f"Effective web_evidence_strategy must be 'sanitized-content', got {runtime_config.answer.web_evidence_strategy!r}."
        )
    if not runtime_config.cache.query_cache_enabled:
        raise OwnerAuthorizationError(
            "Effective query_cache_enabled must be True for Stage 12 acceptance."
        )
    if runtime_config.part_i.embedding_dimension != 1024:
        raise OwnerAuthorizationError(
            f"Effective embedding_dimension must be 1024, got {runtime_config.part_i.embedding_dimension}."
        )
    if runtime_config.part_i.representation_version != "representation-v2":
        raise OwnerAuthorizationError(
            f"Effective representation_version must be 'representation-v2', got {runtime_config.part_i.representation_version!r}."
        )
    if not allow_mock_key:
        secret_key = runtime_config.models.deepseek_api_key.get_secret_value().strip()
        if not secret_key or secret_key == PLACEHOLDER_API_KEY:
            raise OwnerAuthorizationError(
                "Effective runtime deepseek_api_key must not be empty or placeholder in live mode."
            )
        searxng_url = str(runtime_config.infrastructure.searxng_url or "").strip()
        if not searxng_url.startswith(("http://", "https://")):
            raise OwnerAuthorizationError(
                "Effective runtime searxng_url must be configured in live mode."
            )

    return {
        "embedding_model_id": QWEN_MODEL_ID,
        "embedding_model_revision": QWEN_REVISION,
        "reranker_model_id": BGE_RERANKER_MODEL_ID,
        "reranker_model_revision": BGE_RERANKER_REVISION,
        "query_model_id": runtime_config.models.query_model_id,
        "generation_model_id": runtime_config.models.generation_model_id,
        "thinking_mode": "disabled",
        "rewrite_max_tokens": 256,
        "generation_max_tokens": 1024,
        "web_evidence_strategy": runtime_config.answer.web_evidence_strategy,
        "summary_provider_disabled": True,
        "model_device": runtime_config.models.model_device,
        "embedding_dimension": runtime_config.part_i.embedding_dimension,
        "representation_version": runtime_config.part_i.representation_version,
        "query_cache_enabled": runtime_config.cache.query_cache_enabled,
        "parent_cache_enabled": runtime_config.cache.parent_cache_enabled,
        "generation_prompt_version": runtime_config.answer.generation_prompt_version,
        "compression_strategy": runtime_config.answer.compression_strategy,
    }


def build_wpb1_live_runtime_config(
    *,
    postgres_dsn: str,
    knowledge_directory: Path,
    redis_host: str,
    redis_port: int,
    milvus_host: str,
    milvus_port: int,
    searxng_url: str,
    api_key: str,
    model_device: str = "cuda",
) -> RuntimeConfig:
    """Build the single shared WP-B1 live effective RuntimeConfig for parent & child."""
    from integration.stage10_helpers import build_stage10_runtime_config

    base_cfg = build_stage10_runtime_config(
        postgres_dsn=postgres_dsn,
        knowledge_directory=knowledge_directory,
        redis_host=redis_host,
        redis_port=redis_port,
        milvus_host=milvus_host,
        milvus_port=milvus_port,
        model_device=model_device,
        part_i_overrides={"representation_version": "representation-v2"},
        maintenance_overrides={"max_document_concurrency": 1},
    )
    return base_cfg.model_copy(
        update={
            "infrastructure": base_cfg.infrastructure.model_copy(
                update={"searxng_url": searxng_url}
            ),
            "models": base_cfg.models.model_copy(
                update={
                    "query_model_id": "deepseek-flash",
                    "generation_model_id": "deepseek-flash",
                    "deepseek_api_key": SecretStr(api_key),
                }
            ),
            "answer": base_cfg.answer.model_copy(
                update={"web_evidence_strategy": "sanitized-content"}
            ),
        }
    )


def compute_runtime_fingerprint(
    *,
    model_device: str,
    web_evidence_strategy: str,
    embedding_dimension: int = 1024,
    representation_version: str = "representation-v2",
    query_cache_enabled: bool = True,
    parent_cache_enabled: bool = True,
    generation_prompt_version: str = "generation-v1",
    compression_strategy: str = "lossless-v1",
) -> str:
    """Compute a deterministic fingerprint of the frozen runtime configuration."""
    payload = {
        "model_device": model_device,
        "embedding_model_id": QWEN_MODEL_ID,
        "embedding_model_revision": QWEN_REVISION,
        "reranker_model_id": BGE_RERANKER_MODEL_ID,
        "reranker_model_revision": BGE_RERANKER_REVISION,
        "query_model_id": "deepseek-flash",
        "generation_model_id": "deepseek-flash",
        "thinking_mode": "disabled",
        "rewrite_max_tokens": 256,
        "generation_max_tokens": 1024,
        "web_evidence_strategy": web_evidence_strategy,
        "summary_provider_disabled": True,
        "embedding_dimension": embedding_dimension,
        "representation_version": representation_version,
        "query_cache_enabled": query_cache_enabled,
        "parent_cache_enabled": parent_cache_enabled,
        "generation_prompt_version": generation_prompt_version,
        "compression_strategy": compression_strategy,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class ExecutionManifest:
    """Frozen manifest binding WP-B1 execution to exact code, data, runtime, and caps."""

    manifest_version: str
    accepted_wpb0_commit: str
    qualified_commit: str
    executable_hashes: dict[str, str]
    fixture_hashes: dict[str, dict[str, Any]]
    corpus_total_bytes: int
    acceptance_profile: str
    deferred_submissions: dict[str, str]
    registered_submissions: tuple[dict[str, Any], ...]
    model_config_spec: dict[str, Any]
    runtime_config_fingerprint: str
    pricing_snapshot: dict[str, Any]
    budget_config: dict[str, Any]

    def canonical_json(self) -> str:
        return json.dumps(
            dataclasses.asdict(self),
            sort_keys=True,
            separators=(",", ":"),
        )

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


def build_frozen_manifest(
    *,
    qualified_commit: str,
    model_device: str = "cuda",
    runtime_config: RuntimeConfig | None = None,
    allow_mock_key: bool = False,
    repo_root: Path = REPO_ROOT,
) -> ExecutionManifest:
    """Build the canonical frozen WP-B1 execution manifest from repository constants."""
    guard_cfg = BudgetGuardConfig()
    pricing = DEFAULT_DEEPSEEK_PRICING
    if runtime_config is not None:
        model_spec = validate_effective_runtime_config(
            runtime_config,
            expected_device=model_device,
            allow_mock_key=allow_mock_key,
        )
    else:
        model_spec = {
            "embedding_model_id": QWEN_MODEL_ID,
            "embedding_model_revision": QWEN_REVISION,
            "reranker_model_id": BGE_RERANKER_MODEL_ID,
            "reranker_model_revision": BGE_RERANKER_REVISION,
            "query_model_id": "deepseek-flash",
            "generation_model_id": "deepseek-flash",
            "thinking_mode": "disabled",
            "rewrite_max_tokens": 256,
            "generation_max_tokens": 1024,
            "web_evidence_strategy": "sanitized-content",
            "summary_provider_disabled": True,
            "model_device": model_device,
            "embedding_dimension": 1024,
            "representation_version": "representation-v2",
            "query_cache_enabled": True,
            "parent_cache_enabled": True,
            "generation_prompt_version": "generation-v1",
            "compression_strategy": "lossless-v1",
        }

    return ExecutionManifest(
        manifest_version=MANIFEST_VERSION,
        accepted_wpb0_commit=ACCEPTED_WPB0_COMMIT,
        qualified_commit=qualified_commit,
        executable_hashes=compute_executable_hashes(repo_root),
        fixture_hashes={
            spec.relative_path: {
                "source_type": spec.source_type.value,
                "utf8_bytes": spec.utf8_bytes,
                "sha256": spec.sha256,
            }
            for spec in WPB_SYNTHETIC_FIXTURES
        },
        corpus_total_bytes=WPB_CORPUS_TOTAL_BYTES,
        acceptance_profile=WPB_LOCAL_FIRST_PROFILE_ID,
        deferred_submissions=dict(WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS),
        registered_submissions=tuple(
            {
                "submission_id": sub.submission_id,
                "session_label": sub.session_label,
                "query": sub.query,
                "filters": sub.filters,
                "expected_cache": sub.expected_cache,
                "expected_substrings": list(sub.expected_substrings),
                "nominal_deepseek_calls": sub.nominal_deepseek_calls,
                "is_cancel_case": sub.is_cancel_case,
            }
            for sub in WPB_LOCAL_FIRST_SUBMISSIONS
        ),
        model_config_spec=model_spec,
        runtime_config_fingerprint=compute_runtime_fingerprint(
            model_device=str(model_spec["model_device"]),
            web_evidence_strategy=str(model_spec["web_evidence_strategy"]),
            embedding_dimension=int(model_spec["embedding_dimension"]),
            representation_version=str(model_spec["representation_version"]),
            query_cache_enabled=bool(model_spec["query_cache_enabled"]),
            parent_cache_enabled=bool(model_spec["parent_cache_enabled"]),
            generation_prompt_version=str(model_spec["generation_prompt_version"]),
            compression_strategy=str(model_spec["compression_strategy"]),
        ),
        pricing_snapshot={
            "source_url": pricing.source_url,
            "verified_at_utc": pricing.verified_at_utc,
            "model_id": pricing.model_id,
            "backend_model_version": pricing.backend_model_version,
            "peak_input_cache_hit_per_1m": str(pricing.peak_input_cache_hit_per_1m),
            "peak_input_cache_miss_per_1m": str(pricing.peak_input_cache_miss_per_1m),
            "peak_output_per_1m": str(pricing.peak_output_per_1m),
        },
        budget_config={
            "max_registered_submissions": 7,
            "max_admitted_attempts": guard_cfg.max_admitted_attempts,
            "max_total_tokens": guard_cfg.max_total_tokens,
            "max_estimated_cost_usd": str(guard_cfg.max_estimated_cost_usd),
            "pricing_tier": guard_cfg.pricing_tier,
            "max_response_bytes": guard_cfg.max_response_bytes,
            "block_redirects": guard_cfg.block_redirects,
            "allowed_models": sorted(guard_cfg.allowed_models),
        },
    )


def parse_live_execution_env(
    environ: Mapping[str, str] | None = None,
) -> RealExecutionAuthorization:
    """Parse mandatory external live-mode authorization inputs with zero fallbacks."""
    env = os.environ if environ is None else environ
    auth = RealExecutionAuthorization(
        approved=str(env.get("ATLASRAG_WPB1_APPROVED", "")).strip() == "1",
        allow_paid_deepseek=(
            str(env.get("ATLASRAG_WPB1_ALLOW_PAID_DEEPSEEK", "")).strip() == "1"
        ),
        approval_reference=str(env.get("ATLASRAG_WPB1_APPROVAL_REFERENCE", "")).strip(),
        approval_provenance=str(
            env.get("ATLASRAG_WPB1_APPROVAL_PROVENANCE", "")
        ).strip(),
        qualified_commit=str(env.get("ATLASRAG_WPB1_QUALIFIED_COMMIT", "")).strip(),
        expected_manifest_digest=str(
            env.get("ATLASRAG_WPB1_EXPECTED_MANIFEST_DIGEST", "")
        ).strip(),
        offline_qualification_evidence_id=str(
            env.get("ATLASRAG_WPB1_OFFLINE_QUALIFICATION_ID", "")
        ).strip(),
        pricing_confirmed_at_utc=str(
            env.get("ATLASRAG_WPB1_PRICING_CONFIRMED_AT", "")
        ).strip(),
        web_evidence_strategy="sanitized-content",
        api_key=str(env.get("DEEPSEEK_API_KEY", "")).strip(),
        authorization_mode="live",
    )
    assert_paid_execution_authorized(auth, strict_live_envelope=True)
    return auth


def verify_manifest_and_authorization(
    *,
    manifest: ExecutionManifest,
    auth: RealExecutionAuthorization,
    mode: RunnerMode = "live",
    expected_manifest_digest: str | None = None,
    expected_executable_hashes: dict[str, str] | None = None,
    runtime_config: RuntimeConfig | None = None,
    require_clean_git_tree: bool = False,
    now_utc: datetime | None = None,
    repo_root: Path = REPO_ROOT,
) -> tuple[str, str]:
    """Fail-closed binding verification before constructing any paid provider client."""
    is_live = mode == "live"
    if not is_live and auth.authorization_mode != "mock":
        raise OwnerAuthorizationError(
            "Mock mode requires explicit mock authorization envelope isolation."
        )
    assert_paid_execution_authorized(
        auth,
        strict_live_envelope=is_live,
        now_utc=now_utc,
    )

    if auth.qualified_commit.strip() != manifest.qualified_commit:
        raise OwnerAuthorizationError(
            "qualified_commit mismatch between authorization and manifest."
        )
    if manifest.manifest_version != MANIFEST_VERSION:
        raise OwnerAuthorizationError("Manifest version mismatch.")
    if manifest.accepted_wpb0_commit != ACCEPTED_WPB0_COMMIT:
        raise OwnerAuthorizationError("Accepted WP-B0 baseline commit mismatch.")
    if not re.fullmatch(r"[0-9a-f]{40}", manifest.qualified_commit):
        raise OwnerAuthorizationError(
            "qualified_commit must be a 40-char git commit SHA."
        )

    expected_spec = {
        spec.relative_path: {
            "source_type": spec.source_type.value,
            "utf8_bytes": spec.utf8_bytes,
            "sha256": spec.sha256,
        }
        for spec in WPB_SYNTHETIC_FIXTURES
    }
    if (
        manifest.fixture_hashes != expected_spec
        or manifest.corpus_total_bytes != WPB_CORPUS_TOTAL_BYTES
    ):
        raise OwnerAuthorizationError(
            "Manifest fixture specification differs from approved WP-B corpus."
        )

    if manifest.acceptance_profile != WPB_LOCAL_FIRST_PROFILE_ID:
        raise OwnerAuthorizationError(
            "Manifest acceptance_profile differs from amended local-first-7 profile."
        )
    if manifest.deferred_submissions != WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS:
        raise OwnerAuthorizationError(
            "Manifest deferred_submissions differs from amended local-first-7 deferral record."
        )

    expected_subs = tuple(
        {
            "submission_id": sub.submission_id,
            "session_label": sub.session_label,
            "query": sub.query,
            "filters": sub.filters,
            "expected_cache": sub.expected_cache,
            "expected_substrings": list(sub.expected_substrings),
            "nominal_deepseek_calls": sub.nominal_deepseek_calls,
            "is_cancel_case": sub.is_cancel_case,
        }
        for sub in WPB_LOCAL_FIRST_SUBMISSIONS
    )
    if (
        manifest.registered_submissions != expected_subs
        or len(manifest.registered_submissions) != 7
    ):
        raise OwnerAuthorizationError(
            "Manifest registered_submissions differs from frozen 7-submission local-first plan."
        )

    models = manifest.model_config_spec
    if (
        models.get("query_model_id") != "deepseek-flash"
        or models.get("generation_model_id") != "deepseek-flash"
        or models.get("thinking_mode") != "disabled"
        or models.get("rewrite_max_tokens") != 256
        or models.get("generation_max_tokens") != 1024
        or models.get("web_evidence_strategy") != "sanitized-content"
        or models.get("summary_provider_disabled") is not True
        or models.get("embedding_model_id") != QWEN_MODEL_ID
        or models.get("embedding_model_revision") != QWEN_REVISION
        or models.get("reranker_model_id") != BGE_RERANKER_MODEL_ID
        or models.get("reranker_model_revision") != BGE_RERANKER_REVISION
        or models.get("representation_version") != "representation-v2"
    ):
        raise OwnerAuthorizationError(
            "Manifest model specification differs from approved WP-B1 settings."
        )

    if runtime_config is not None:
        runtime_spec = validate_effective_runtime_config(
            runtime_config,
            expected_device=str(models.get("model_device", "cuda")),
            allow_mock_key=not is_live,
        )
        if runtime_spec != models:
            raise OwnerAuthorizationError(
                "Effective RuntimeConfig differs from frozen manifest model_config_spec."
            )

    expected_fp = compute_runtime_fingerprint(
        model_device=str(models.get("model_device", "cuda")),
        web_evidence_strategy="sanitized-content",
        embedding_dimension=int(models.get("embedding_dimension", 1024)),
        representation_version=str(
            models.get("representation_version", "representation-v2")
        ),
        query_cache_enabled=bool(models.get("query_cache_enabled", True)),
        parent_cache_enabled=bool(models.get("parent_cache_enabled", True)),
        generation_prompt_version=str(
            models.get("generation_prompt_version", "generation-v1")
        ),
        compression_strategy=str(models.get("compression_strategy", "lossless-v1")),
    )
    if manifest.runtime_config_fingerprint != expected_fp:
        raise OwnerAuthorizationError("Manifest runtime_config_fingerprint mismatch.")

    budget = manifest.budget_config
    if (
        budget.get("max_registered_submissions") != 7
        or int(budget.get("max_admitted_attempts", 999)) > 24
        or int(budget.get("max_total_tokens", 999_999)) > 40_000
        or Decimal(str(budget.get("max_estimated_cost_usd", "999"))) > Decimal("0.10")
        or budget.get("pricing_tier") != "peak"
        or budget.get("allowed_models") != ["deepseek-flash"]
    ):
        raise OwnerAuthorizationError(
            "Manifest budget bounds exceed approved WP-B1 limits."
        )

    pricing = manifest.pricing_snapshot
    if (
        pricing.get("model_id") != "deepseek-flash"
        or Decimal(str(pricing.get("peak_input_cache_hit_per_1m", "9")))
        != DEFAULT_DEEPSEEK_PRICING.peak_input_cache_hit_per_1m
        or Decimal(str(pricing.get("peak_input_cache_miss_per_1m", "9")))
        != DEFAULT_DEEPSEEK_PRICING.peak_input_cache_miss_per_1m
        or Decimal(str(pricing.get("peak_output_per_1m", "9")))
        != DEFAULT_DEEPSEEK_PRICING.peak_output_per_1m
    ):
        raise OwnerAuthorizationError(
            "Manifest pricing_snapshot differs from approved rates."
        )

    actual_exec_hashes = compute_executable_hashes(repo_root)
    if manifest.executable_hashes != actual_exec_hashes:
        raise OwnerAuthorizationError(
            "Actual executable file SHA-256 differs from manifest."
        )
    if (
        expected_executable_hashes is not None
        and actual_exec_hashes != expected_executable_hashes
    ):
        raise OwnerAuthorizationError(
            "Executable file hashes do not match frozen expectations."
        )

    if require_clean_git_tree:
        head_proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            check=False,
            capture_output=True,
            text=True,
        )
        if (
            head_proc.returncode != 0
            or head_proc.stdout.strip() != manifest.qualified_commit
        ):
            raise OwnerAuthorizationError(
                "Git HEAD does not match manifest qualified_commit."
            )
        status_proc = subprocess.run(
            ["git", "-C", str(repo_root), "status", "--porcelain"],
            check=False,
            capture_output=True,
            text=True,
        )
        if status_proc.returncode != 0 or status_proc.stdout.strip():
            raise OwnerAuthorizationError(
                "Live WP-B1 execution requires a clean frozen working tree."
            )

    digest = manifest.digest()
    effective_expected = (
        auth.expected_manifest_digest.strip()
        if expected_manifest_digest is None
        else expected_manifest_digest.strip()
    )
    if is_live:
        if not re.fullmatch(r"[0-9a-f]{64}", effective_expected):
            raise OwnerAuthorizationError(
                "Live WP-B1 execution requires an exact 64-hex expected_manifest_digest."
            )
        if digest != effective_expected:
            raise OwnerAuthorizationError(
                "Manifest SHA-256 digest does not match expected frozen digest."
            )
    elif effective_expected and digest != effective_expected:
        raise OwnerAuthorizationError(
            "Manifest SHA-256 digest does not match expected frozen digest."
        )

    exec_id = f"wpb1-{manifest.qualified_commit[:12]}-{digest[:12]}"
    return exec_id, digest


def claim_one_shot_execution(
    *,
    mode: RunnerMode = "live",
    claim_dir: Path | None = None,
    execution_id: str,
    manifest_digest: str,
    qualified_commit: str,
    auth: RealExecutionAuthorization,
    environ: Mapping[str, str] | None = None,
) -> tuple[Path, Path, Path, Path]:
    """Atomically and durably claim one-shot WP-B1 execution before any paid HTTP call."""
    if mode == "live":
        resolved_dir = (
            default_live_claim_dir(environ) if claim_dir is None else claim_dir
        )
    else:
        if claim_dir is None:
            raise OwnerAuthorizationError(
                "Mock execution requires an explicit isolated mock claim_dir."
            )
        resolved_dir = claim_dir
    try:
        return claim_durable_one_shot(
            claim_dir=resolved_dir,
            mode=mode,
            execution_id=execution_id,
            manifest_digest=manifest_digest,
            qualified_commit=qualified_commit,
            approval_reference=auth.approval_reference,
            approval_provenance=auth.approval_provenance,
            offline_qualification_evidence_id=auth.offline_qualification_evidence_id,
        )
    except JournalPersistenceError as exc:
        raise OwnerAuthorizationError(exc.safe_message) from None
    except FileExistsError as exc:
        raise OwnerAuthorizationError(
            f"Duplicate/repeat WP-B1 execution blocked by durable one-shot claim: {exc.filename}"
        ) from None


class GuardIpcClient:
    """Line-delimited JSON loopback client for orchestrating WP-B1 guard/barrier."""

    def __init__(self, *, port: int, token: str, timeout: float = 20.0) -> None:
        self._port = port
        self._token = token
        self._timeout = timeout

    def call(self, action: str, **params: Any) -> dict[str, Any]:
        req_body: dict[str, Any] = {"token": self._token, "action": action, **params}
        payload = json.dumps(req_body).encode("utf-8") + b"\n"
        with socket.create_connection(
            ("127.0.0.1", self._port), timeout=self._timeout
        ) as sock:
            sock.settimeout(self._timeout)
            sock.sendall(payload)
            buf = bytearray()
            while True:
                chunk = sock.recv(4096)
                if not chunk:
                    break
                buf.extend(chunk)
                if b"\n" in buf:
                    break
        line = bytes(buf).splitlines()[0].decode("utf-8")
        decoded = json.loads(line)
        if not isinstance(decoded, dict) or not decoded.get("ok"):
            raise RuntimeError(f"WP-B1 IPC action {action!r} failed: {decoded}")
        return decoded


async def start_guard_ipc_server(
    *,
    ipc_file: Path,
    token: str,
    guard: Any,
    barrier: Any,
    event_log: list[dict[str, Any]],
    coordinator_ref: dict[str, Any],
    session_probe_fn: Callable[[str], dict[str, Any]] | None = None,
    cache_probe_fn: Callable[[str, str, dict[str, str] | None], dict[str, Any]]
    | None = None,
) -> asyncio.base_events.Server:
    """Expose guard/barrier/settlement probes cleanly on the ServerLauncher asyncio loop."""

    async def _handle(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=10.0)
            req = json.loads(raw.decode("utf-8"))
            if not hmac.compare_digest(str(req.get("token", "")), token):
                writer.write(b'{"ok":false,"error":"unauthorized"}\n')
                await writer.drain()
                return
            action = str(req.get("action", ""))
            if action == "arm_guard":
                guard.arm()
                resp: dict[str, Any] = {"ok": True, "armed": True}
            elif action == "begin_submission":
                sub_id = str(req.get("submission_id", ""))
                guard.begin_submission(sub_id)
                resp = {"ok": True, "active_submission_id": sub_id}
            elif action == "end_submission":
                sub_id_opt = req.get("submission_id")
                guard.end_submission(
                    str(sub_id_opt) if sub_id_opt is not None else None
                )
                resp = {"ok": True, "active_submission_id": guard.active_submission_id}
            elif action == "arm_barrier":
                barrier.arm_next_request()
                resp = {"ok": True, "barrier_armed": True}
            elif action == "wait_barrier_arrived":
                await asyncio.wait_for(barrier.arrived.wait(), timeout=20.0)
                resp = {
                    "ok": True,
                    "arrived": True,
                    "guard": guard.snapshot().to_redacted_dict(),
                }
            elif action == "settlement_probe":
                coord = coordinator_ref.get("coordinator")
                session_id = str(req.get("session_id", ""))
                extra_slot = (
                    session_probe_fn(session_id) if session_probe_fn is not None else {}
                )
                resp = {
                    "ok": True,
                    "gate_active_queries": (
                        coord.gate.active_queries if coord is not None else None
                    ),
                    "gate_mode": (coord.gate.mode.value if coord is not None else None),
                    "in_flight_tasks_count": (
                        len(coord.tasks.snapshot()) if coord is not None else None
                    ),
                    **extra_slot,
                }
            elif action == "mock_cache_has":
                if cache_probe_fn is None:
                    resp = {"ok": True, "supported": False, "present": None}
                else:
                    probe = cache_probe_fn(
                        str(req.get("session_id", "")),
                        str(req.get("query", "")),
                        req.get("filters"),
                    )
                    resp = {"ok": True, "supported": True, **probe}
            elif action == "status":
                resp = {
                    "ok": True,
                    "guard": guard.snapshot().to_redacted_dict(),
                    "active_submission_id": guard.active_submission_id,
                    "barrier_entered_count": barrier.entered_count,
                    "barrier_cancelled_count": barrier.cancelled_count,
                    "events_count": len(event_log),
                    "observed_events": list(event_log),
                }
            else:
                resp = {"ok": False, "error": f"unknown action {action!r}"}
            writer.write((json.dumps(resp) + "\n").encode("utf-8"))
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(_handle, "127.0.0.1", 0)
    sock = server.sockets[0]
    port = int(sock.getsockname()[1])
    ipc_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    ipc_file.write_text(json.dumps({"port": port}), encoding="utf-8")
    os.chmod(ipc_file, 0o600)
    return server


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def build_live_startup_diagnostics(
    *,
    embedding_provider: Any,
    reranker_provider: Any,
    cuda_device_name: str,
    torch_cuda_allocated_mib: float,
    torch_cuda_reserved_mib: float,
    model_init_elapsed_seconds: float,
) -> dict[str, Any]:
    """Build JSON-serializable CUDA startup diagnostics preserving pinned identity schemas."""
    assert embedding_provider is not None
    assert reranker_provider is not None
    raw_emb = getattr(embedding_provider, "_provider", embedding_provider)
    raw_rerank = getattr(reranker_provider, "_provider", reranker_provider)
    assert raw_emb.identity.model_id == QWEN_MODEL_ID, raw_emb.identity
    assert raw_emb.identity.model_revision == QWEN_REVISION, raw_emb.identity
    assert raw_rerank.identity.model_id == BGE_RERANKER_MODEL_ID, raw_rerank.identity
    assert raw_rerank.identity.model_revision == BGE_RERANKER_REVISION, (
        raw_rerank.identity
    )
    return {
        "embedding_class": type(raw_emb).__name__,
        "embedding_identity": raw_emb.identity.model_dump(mode="json"),
        "reranker_class": type(raw_rerank).__name__,
        "reranker_identity": raw_rerank.identity.model_dump(mode="json"),
        "cuda_device_name": str(cuda_device_name),
        "torch_cuda_allocated_mib": round(float(torch_cuda_allocated_mib), 2),
        "torch_cuda_reserved_mib": round(float(torch_cuda_reserved_mib), 2),
        "model_init_elapsed_seconds": round(float(model_init_elapsed_seconds), 3),
    }


def serialize_production_observation(obs: Any) -> dict[str, Any]:
    """Serialize one ProductionObservation preserving candidates, selections, and latency."""
    return {
        "invocation_id": obs.invocation_id,
        "stage": obs.stage.value,
        "status": obs.status,
        "degraded": bool(obs.degraded),
        "attempt_index": int(obs.attempt_index),
        "latency_ms": (
            round(float(obs.latency_ms), 3) if obs.latency_ms is not None else None
        ),
        "selected_identities": list(obs.selected_identities),
        "candidates": [
            {
                "identity": cand.identity,
                "rank": int(cand.rank),
                "score": float(cand.score) if cand.score is not None else None,
                "document_id": cand.document_id,
            }
            for cand in obs.candidates
        ],
    }


def _render_server_child_script(
    *,
    mode: RunnerMode,
    postgres_dsn: str,
    knowledge_dir: Path,
    redis_host: str,
    redis_port: int,
    milvus_host: str,
    milvus_port: int,
    searxng_url: str,
    state_dir: Path,
    lock_file: Path,
    ipc_file: Path,
    ipc_token: str,
    diag_file: Path,
    port: int,
    api_key_env: str,
    model_device: str,
    mock_http_port: int | None,
    run_dir: Path | None = None,
    execution_id: str = "wpb1-exec",
    manifest_digest: str = "",
    offline_deny_deepseek: bool = False,
) -> str:
    return f"""
import asyncio
import dataclasses
import importlib
import json
import os
from pathlib import Path
import time
import httpx
from pydantic import SecretStr
from atlasrag.domain.enums import EvidenceType
from atlasrag.domain.evidence import SourceAnchor
from atlasrag.domain.observation import ObservationStage, ProductionObservation
from atlasrag.domain.requests import UserTurnRequest
from atlasrag.domain.results import FinalLocalCitation, FinalResponse, FinalWebCitation
from atlasrag.providers.embedding.qwen import QWEN_MODEL_ID, QWEN_REVISION
from atlasrag.providers.reranker.bge import BGE_RERANKER_MODEL_ID, BGE_RERANKER_REVISION
from atlasrag.providers.generation.deepseek import (
    DeepSeekGenerationProvider,
    DeepSeekQueryRewriteProvider,
)
from atlasrag.runtime import ownership as ownership_module
from atlasrag.runtime.composition import ApplicationComposition
from atlasrag.runtime.production import build_default_business
from atlasrag.services.cache.session import QueryCacheStatus
from atlasrag.application.retrieval import RetrievalExecution
import atlasrag.server.app as _app_mod
from atlasrag.server.config import ServerConfig
from atlasrag.server.launcher import ServerLauncher
from stage12.wpb_harness import (
    PLACEHOLDER_API_KEY,
    BudgetGuardConfig,
    DenyAllDeepSeekTransport,
    GuardedDeepSeekTransport,
    PreSendCancellationBarrier,
    create_non_retrying_deepseek_transport,
)
from stage12.wpb_journal import DurableAcceptanceJournal
from stage12.wpb1_runner import (
    build_live_startup_diagnostics,
    build_wpb1_live_runtime_config,
    serialize_production_observation,
    start_guard_ipc_server,
    validate_effective_runtime_config,
)

ownership_module.canonical_lock_path = lambda: Path({str(lock_file)!r})
ipc_file = Path({str(ipc_file)!r})
diag_file = Path({str(diag_file)!r})
mode = {mode!r}
offline_deny_deepseek = {offline_deny_deepseek!r}
run_dir_raw = {str(run_dir) if run_dir is not None else ""!r}

_orig_service_cls = _app_mod.ApplicationServerService
_captured_service = {{}}

class _AcceptanceProbeServerService(_orig_service_cls):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _captured_service["service"] = self

_app_mod.ApplicationServerService = _AcceptanceProbeServerService

if mode == "live":
    if offline_deny_deepseek:
        assert not run_dir_raw, "offline_deny_deepseek must not use a durable run directory"
        api_key_val = PLACEHOLDER_API_KEY
        assert {searxng_url!r}.startswith(("http://", "https://"))
    else:
        api_key_val = os.environ.get({api_key_env!r}, "").strip()
        assert api_key_val, "Missing live DEEPSEEK_API_KEY env var inside child runner"
    torch = importlib.import_module("torch")
    assert torch.cuda.is_available(), "CUDA required for live WP-B1 execution"
    cfg = build_wpb1_live_runtime_config(
        postgres_dsn={postgres_dsn!r},
        knowledge_directory=Path({str(knowledge_dir)!r}),
        redis_host={redis_host!r},
        redis_port={redis_port!r},
        milvus_host={milvus_host!r},
        milvus_port={milvus_port!r},
        searxng_url={searxng_url!r},
        api_key=api_key_val,
        model_device={model_device!r},
    )
    validate_effective_runtime_config(
        cfg,
        expected_device={model_device!r},
        allow_mock_key=offline_deny_deepseek,
    )
    if offline_deny_deepseek:
        inner_transport = DenyAllDeepSeekTransport()
        forbidden_secrets = ()
    else:
        inner_transport = create_non_retrying_deepseek_transport(timeout_seconds=60.0)
        forbidden_secrets = (api_key_val,)
else:
    assert not offline_deny_deepseek, "offline_deny_deepseek requires mode='live'"
    api_key_val = "mock-runner-dummy-key"
    from stage11.conftest import sample_runtime_config
    cfg = sample_runtime_config()
    cfg = cfg.model_copy(
        update={{
            "models": cfg.models.model_copy(
                update={{
                    "query_model_id": "deepseek-flash",
                    "generation_model_id": "deepseek-flash",
                    "deepseek_api_key": SecretStr(api_key_val),
                    "model_device": "cpu",
                }}
            ),
            "answer": cfg.answer.model_copy(
                update={{"web_evidence_strategy": "sanitized-content"}}
            ),
            "part_i": cfg.part_i.model_copy(
                update={{"representation_version": "representation-v2"}}
            ),
        }}
    )
    validate_effective_runtime_config(cfg, expected_device="cpu", allow_mock_key=True)

    def _mock_deepseek_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "deepseek-flash"
        assert body["thinking"] == {{"type": "disabled"}}
        user_msg = body["messages"][-1]["content"]
        if "UNTRUSTED_EVIDENCE_DATA_JSON" in user_msg:
            if "429" in user_msg or "RFC 6585" in user_msg:
                ans = "RFC 6585 defines HTTP status code 429 for Too Many Requests [W1]."
                cites = ["W1"]
            elif "450 seconds" in user_msg:
                ans = (
                    "Helios Edge Cache enforces a default TTL of 450 seconds, max object "
                    "size of 256 KiB, and bypass header X-Helios-Bypass: 1 [L1]."
                )
                cites = ["L1"]
            elif "12 seconds" in user_msg or "Aurora" in user_msg:
                ans = (
                    "Aurora Batch Scheduler depends on Helios Gateway port 9443, emits "
                    "heartbeats every 12 seconds, and Helios completes warmup in 18 seconds [L1] [L2]."
                )
                cites = ["L1", "L2"]
            else:
                ans = (
                    "Helios Gateway uses gRPC telemetry port 9443 and its maintenance "
                    "window is Sunday 02:00 UTC [L1]."
                )
                cites = ["L1"]
            content = json.dumps({{"answer_text": ans, "used_citation_ids": cites}})
            return httpx.Response(
                200,
                json={{
                    "id": "mock-gen",
                    "choices": [{{"message": {{"content": content}}}}],
                    "usage": {{
                        "prompt_tokens": 220,
                        "completion_tokens": 35,
                        "total_tokens": 255,
                        "prompt_cache_hit_tokens": 60,
                    }},
                }},
            )
        q_payload = json.loads(user_msg)
        content = json.dumps({{"retrieval_query": q_payload["query"]}})
        return httpx.Response(
            200,
            json={{
                "id": "mock-rw",
                "choices": [{{"message": {{"content": content}}}}],
                "usage": {{
                    "prompt_tokens": 110,
                    "completion_tokens": 15,
                    "total_tokens": 125,
                    "prompt_cache_hit_tokens": 0,
                }},
            }},
        )

    inner_transport = httpx.MockTransport(_mock_deepseek_handler)
    forbidden_secrets = ()

journal = (
    DurableAcceptanceJournal(
        run_dir=Path(run_dir_raw),
        execution_id={execution_id!r},
        manifest_digest={manifest_digest!r},
        mode=mode,
        forbidden_secrets=forbidden_secrets,
    )
    if run_dir_raw
    else None
)

guard = GuardedDeepSeekTransport(
    inner_transport,
    BudgetGuardConfig(),
    armed=False,
    journal=journal,
    require_active_submission=True,
    strict_purpose_enforcement=True,
)
barrier = PreSendCancellationBarrier(guard)
observed_events = []
coordinator_ref = {{}}
mock_cache_ref = {{}}

def _session_probe(session_id: str) -> dict[str, object]:
    svc = _captured_service.get("service")
    if svc is None:
        return {{}}
    return {{
        "supervisor_in_flight_queries": svc.supervisor.in_flight_queries,
        "supervisor_in_flight_streams": svc.supervisor.in_flight_streams,
        "session_in_flight": svc.sessions.in_flight(session_id) if session_id else None,
        "active_sessions_count": svc.sessions.active_count(),
    }}

def _mock_cache_probe(session_id: str, query: str, filters: object) -> dict[str, object]:
    cache = mock_cache_ref.get("cache")
    if cache is None:
        return {{"present": None}}
    matched = [k for k in cache.keys() if k[0] == session_id and k[1] == query]
    return {{"present": bool(matched), "key_count": len(matched)}}

async def coordinator_factory(runtime_config, bus, on_shutdown_settled):
    init_started = time.perf_counter()
    validate_effective_runtime_config(
        runtime_config,
        expected_device=({model_device!r} if mode == "live" else "cpu"),
        allow_mock_key=(mode != "live" or offline_deny_deepseek),
    )
    guarded_client = httpx.AsyncClient(
        timeout=60.0,
        transport=barrier,
        follow_redirects=False,
        trust_env=False,
    )

    class _TeeObserver:
        def observe(self, obs):
            observed_events.append(serialize_production_observation(obs))
            bus.observe(obs)

    tee_observer = _TeeObserver()
    ipc_server = await start_guard_ipc_server(
        ipc_file=ipc_file,
        token={ipc_token!r},
        guard=guard,
        barrier=barrier,
        event_log=observed_events,
        coordinator_ref=coordinator_ref,
        session_probe_fn=_session_probe,
        cache_probe_fn=_mock_cache_probe if mode != "live" else None,
    )
    startup_stats = {{
        "mode": mode,
        "offline_deny_deepseek": offline_deny_deepseek,
        "effective_runtime_spec": validate_effective_runtime_config(
            runtime_config,
            expected_device=({model_device!r} if mode == "live" else "cpu"),
            allow_mock_key=(mode != "live" or offline_deny_deepseek),
        ),
    }}

    async def _write_final_diag():
        diag_data = {{
            "startup": startup_stats,
            "guard": guard.snapshot().to_redacted_dict(),
            "barrier_entered_count": barrier.entered_count,
            "barrier_cancelled_count": barrier.cancelled_count,
            "observed_events": observed_events,
        }}
        diag_file.write_text(json.dumps(diag_data, indent=2), encoding="utf-8")

    async def _cleanup_all():
        try:
            await _write_final_diag()
            ipc_server.close()
            await ipc_server.wait_closed()
            if on_shutdown_settled is not None:
                res = on_shutdown_settled()
                if asyncio.iscoroutine(res):
                    await res
        finally:
            await guarded_client.aclose()

    if mode == "live":
        async def _guarded_build(shared):
            torch = importlib.import_module("torch")
            startup_stats.update(
                build_live_startup_diagnostics(
                    embedding_provider=shared.embedding,
                    reranker_provider=shared.reranker,
                    cuda_device_name=str(torch.cuda.get_device_name(0)),
                    torch_cuda_allocated_mib=torch.cuda.memory_allocated() / (1024 * 1024),
                    torch_cuda_reserved_mib=torch.cuda.memory_reserved() / (1024 * 1024),
                    model_init_elapsed_seconds=time.perf_counter() - init_started,
                )
            )
            updated_shared = dataclasses.replace(shared, deepseek_http=guarded_client)
            return await build_default_business(updated_shared)

        try:
            coord = await ApplicationComposition(runtime_config).start(
                build_business=_guarded_build,
                observer=tee_observer,
                on_shutdown_settled=_cleanup_all,
            )
            coordinator_ref["coordinator"] = coord
            return coord
        except Exception:
            await _cleanup_all()
            raise
    else:
        from stage11.conftest import build_test_dependencies
        from atlasrag.runtime.coordinator import ApplicationCoordinator
        from atlasrag.runtime.ownership import RuntimeOwnershipLock
        from atlasrag.services.answer.citations import CitationResolver
        from atlasrag.services.answer.compression import IdentityCompression
        from atlasrag.services.answer.generation_input import GenerationInput, GenerationInputBuilder
        from atlasrag.services.answer.profile import AnswerProfile
        from atlasrag.services.answer.review import OutputReviewService
        from atlasrag.application.answer import AnswerRunner
        from atlasrag.domain.answer import AnswerInput, AnswerLocalEvidence, AnswerWebEvidence
        from atlasrag.domain.enums import (
            LocalAnswerEvidenceStatus,
            WebEvidenceRepresentation,
        )
        from atlasrag.domain.evidence import LocalEvidence, LocalProvenance
        from atlasrag.domain.web import WebEvidence
        from atlasrag.graphs.answer.subgraph import AnswerServices
        from atlasrag.services.rag_core.query import QueryConstructionService
        from datetime import UTC, datetime

        mock_cache = {{}}
        mock_cache_ref["cache"] = mock_cache
        rewriter = DeepSeekQueryRewriteProvider(
            model_id="deepseek-flash",
            api_key=SecretStr(api_key_val),
            client=guarded_client,
            endpoint="https://api.deepseek.com/v1/chat/completions",
        )
        gen = DeepSeekGenerationProvider(
            model_id="deepseek-flash",
            api_key=SecretStr(api_key_val),
            client=guarded_client,
            endpoint="https://api.deepseek.com/v1/chat/completions",
        )
        query_svc = QueryConstructionService(
            provider=rewriter,
            clock=lambda: datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        )
        profile = AnswerProfile(max_regenerations=1)
        ans_runner = AnswerRunner(
            AnswerServices(
                compression=IdentityCompression(),
                builder=GenerationInputBuilder(profile=profile),
                generation=gen,
                review=OutputReviewService(),
                resolver=CitationResolver(),
                profile=profile,
            )
        )

        async def _mock_retrieval(req: UserTurnRequest) -> RetrievalExecution:
            from atlasrag.domain.observation import current_invocation_id
            inv_id = current_invocation_id()
            f_key = req.filters.model_dump_json() if req.filters is not None else ""
            c_key = (req.session_id, req.query, f_key)
            is_web = "RFC 6585" in req.query
            if not is_web and c_key in mock_cache:
                return RetrievalExecution(response=mock_cache[c_key], cache_status=QueryCacheStatus.HIT)

            constructed = await query_svc.construct(req)
            q_text = constructed.request.retrieval_query
            tee_observer.observe(ProductionObservation(stage=ObservationStage.DENSE, status="OK", invocation_id=inv_id))
            tee_observer.observe(ProductionObservation(stage=ObservationStage.RERANKER, status="OK", invocation_id=inv_id))
            if is_web:
                tee_observer.observe(ProductionObservation(stage=ObservationStage.ROUTING, status="WEB", invocation_id=inv_id))
                ans_input = AnswerInput(
                    original_query=q_text,
                    local_evidence_status=LocalAnswerEvidenceStatus.NONE,
                    web_evidence=(
                        AnswerWebEvidence(
                            citation_id="W1",
                            evidence=WebEvidence(
                                title="RFC 6585",
                                url="https://datatracker.ietf.org/doc/html/rfc6585",
                                domain="datatracker.ietf.org",
                                search_rank=1,
                                content="RFC 6585 Section 4 specifies HTTP 429 Too Many Requests.",
                                representation=WebEvidenceRepresentation.SANITIZED_CONTENT,
                            ),
                        ),
                    ),
                )
            elif "Edge Cache" in q_text or "TTL" in q_text:
                ans_input = AnswerInput(
                    original_query=q_text,
                    local_evidence_status=LocalAnswerEvidenceStatus.SUFFICIENT,
                    local_evidence=(
                        AnswerLocalEvidence(
                            citation_id="L1",
                            evidence=LocalEvidence(
                                evidence_type=EvidenceType.TEXT_PARENT,
                                context_id="ctx-cache",
                                document_id="doc-2",
                                revision_id="rev-2",
                                content="Default TTL 450 seconds, max size 256 KiB, X-Helios-Bypass: 1.",
                                provenance=LocalProvenance(
                                    file_name="02_helios_cache_policy.md",
                                    relative_source_path="02_helios_cache_policy.md",
                                    section_path=("Bypass Rules",),
                                    source_anchor=None,
                                ),
                            ),
                        ),
                    ),
                )
            elif "Aurora" in q_text:
                ans_input = AnswerInput(
                    original_query=q_text,
                    local_evidence_status=LocalAnswerEvidenceStatus.SUFFICIENT,
                    local_evidence=(
                        AnswerLocalEvidence(
                            citation_id="L1",
                            evidence=LocalEvidence(
                                evidence_type=EvidenceType.TEXT_PARENT,
                                context_id="ctx-helios",
                                document_id="doc-1",
                                revision_id="rev-1",
                                content="Warmup 18 seconds; gRPC Telemetry port 9443.",
                                provenance=LocalProvenance(
                                    file_name="01_helios_overview.md",
                                    relative_source_path="01_helios_overview.md",
                                    section_path=("Telemetry & Ports",),
                                    source_anchor=None,
                                ),
                            ),
                        ),
                        AnswerLocalEvidence(
                            citation_id="L2",
                            evidence=LocalEvidence(
                                evidence_type=EvidenceType.TEXT_PARENT,
                                context_id="ctx-aurora",
                                document_id="doc-3",
                                revision_id="rev-3",
                                content="Heartbeats every 12 seconds; gRPC telemetry port 9443.",
                                provenance=LocalProvenance(
                                    file_name="03_aurora_scheduler_notes.txt",
                                    relative_source_path="03_aurora_scheduler_notes.txt",
                                    source_anchor=None,
                                ),
                            ),
                        ),
                    ),
                )
            else:
                ans_input = AnswerInput(
                    original_query=q_text,
                    local_evidence_status=LocalAnswerEvidenceStatus.SUFFICIENT,
                    local_evidence=(
                        AnswerLocalEvidence(
                            citation_id="L1",
                            evidence=LocalEvidence(
                                evidence_type=EvidenceType.TABLE,
                                context_id="ctx-helios",
                                document_id="doc-1",
                                revision_id="rev-1",
                                content="gRPC Telemetry port 9443; Maintenance Window Sunday 02:00 UTC.",
                                provenance=LocalProvenance(
                                    file_name="01_helios_overview.md",
                                    relative_source_path="01_helios_overview.md",
                                    section_path=("Telemetry & Ports",),
                                    source_anchor=SourceAnchor(heading="Telemetry & Ports"),
                                ),
                            ),
                        ),
                    ),
                )

            final_resp, _ = await ans_runner.run(ans_input)
            tee_observer.observe(ProductionObservation(stage=ObservationStage.ANSWER, status="SUCCESS", invocation_id=inv_id))
            if not is_web:
                mock_cache[c_key] = final_resp
                return RetrievalExecution(response=final_resp, cache_status=QueryCacheStatus.MISS)
            return RetrievalExecution(response=final_resp, cache_status=QueryCacheStatus.BYPASSED)

        deps, _ = build_test_dependencies(
            retrieval_with_facts=_mock_retrieval,
            on_shutdown_settled=_cleanup_all,
        )
        ownership = RuntimeOwnershipLock(Path({str(lock_file)!r}))
        ownership.acquire()
        deps = dataclasses.replace(deps, ownership=ownership, ownership_acquired=True)
        coord = await ApplicationCoordinator.start(deps)
        coordinator_ref["coordinator"] = coord
        return coord

server_cfg = ServerConfig(
    host="127.0.0.1",
    port={port!r},
    state_directory={str(state_dir)!r},
    min_manual_refresh_interval_seconds=0.0,
)
raise SystemExit(
    ServerLauncher(
        runtime_config=cfg,
        server_config=server_cfg,
        coordinator_factory=coordinator_factory,
        log_level="warning",
    ).run()
)
"""


@contextmanager
def spawn_wpb1_server(
    *,
    mode: RunnerMode,
    postgres_dsn: str = "",
    knowledge_dir: Path | None = None,
    redis_host: str = "127.0.0.1",
    redis_port: int = 6379,
    milvus_host: str = "127.0.0.1",
    milvus_port: int = 19530,
    searxng_url: str = "http://127.0.0.1:8080",
    state_dir: Path,
    lock_file: Path,
    ipc_file: Path,
    ipc_token: str,
    diag_file: Path,
    port: int,
    api_key_env: str = "DEEPSEEK_API_KEY",
    model_device: str = "cuda",
    run_dir: Path | None = None,
    execution_id: str = "wpb1-exec",
    manifest_digest: str = "",
    offline_deny_deepseek: bool = False,
) -> Iterator[subprocess.Popen[str]]:
    """Launch ServerLauncher subprocess with serialized guard + IPC control."""
    if offline_deny_deepseek and mode != "live":
        raise ValueError("offline_deny_deepseek is only valid with mode='live'")
    if offline_deny_deepseek and run_dir is not None:
        raise ValueError(
            "offline_deny_deepseek startup qualification must not bind a durable run_dir"
        )
    lock_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(lock_file.parent, 0o700)
    kb = knowledge_dir or state_dir / "unused_kb"
    script = _render_server_child_script(
        mode=mode,
        postgres_dsn=postgres_dsn,
        knowledge_dir=kb,
        redis_host=redis_host,
        redis_port=redis_port,
        milvus_host=milvus_host,
        milvus_port=milvus_port,
        searxng_url=searxng_url,
        state_dir=state_dir,
        lock_file=lock_file,
        ipc_file=ipc_file,
        ipc_token=ipc_token,
        diag_file=diag_file,
        port=port,
        api_key_env=api_key_env,
        model_device=model_device,
        mock_http_port=None,
        run_dir=run_dir,
        execution_id=execution_id,
        manifest_digest=manifest_digest,
        offline_deny_deepseek=offline_deny_deepseek,
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = f"{REPO_ROOT / 'src'}:{REPO_ROOT / 'tests'}:{REPO_ROOT}" + (
        f":{os.environ['PYTHONPATH']}" if os.environ.get("PYTHONPATH") else ""
    )
    if mode == "live":
        env["HF_HUB_OFFLINE"] = "1"
        env["TRANSFORMERS_OFFLINE"] = "1"
        env["TOKENIZERS_PARALLELISM"] = "false"

    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    discovery = server_discovery_path(state_dir)
    deadline = time.monotonic() + (180.0 if mode == "live" else 25.0)
    try:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out, err = proc.communicate()
                raise AssertionError(
                    f"WP-B1 server exited prematurely ({proc.returncode}): {out}\n{err}"
                )
            if discovery.exists() and ipc_file.exists():
                try:
                    raw = json.loads(read_secure_local_file(discovery))
                    if raw.get("pid") == proc.pid:
                        break
                except (OSError, ValueError, json.JSONDecodeError):
                    pass
            time.sleep(0.05)
        assert discovery.exists() and ipc_file.exists(), (
            "Timed out waiting for WP-B1 server discovery/IPC"
        )
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10.0)
        if lock_file.exists():
            assert is_runtime_lock_active(lock_file) is False


def _save_shot(page: Any, screenshot_dir: Path | None, name: str) -> str | None:
    if screenshot_dir is None:
        return None
    screenshot_dir.mkdir(parents=True, exist_ok=True)
    path = screenshot_dir / f"{name}.png"
    page.screenshot(path=str(path), full_page=True)
    return str(path)


def _apply_filters(page: Any, filters: dict[str, str] | None) -> None:
    details = page.locator("#filters-panel")
    if filters and details.get_attribute("open") is None:
        page.locator("#filters-panel summary").click()
    page.select_option(
        "#filter-source-type",
        filters.get("source_type", "") if filters else "",
    )
    page.fill(
        "#filter-file-name",
        filters.get("file_name", "") if filters else "",
    )


_SSE_CAPTURE_INIT_SCRIPT = r"""
(() => {
  if (window.__atlasragFetchTeeInstalled) return;
  window.__atlasragFetchTeeInstalled = true;
  window.__atlasragSseCaptures = [];
  const origFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : (input && input.url) || "";
    const resp = await origFetch(input, init);
    if (String(url).includes("/api/v1/query/stream") && resp && resp.body) {
      const record = {
        url: String(url),
        http_status: resp.status,
        content_type: resp.headers.get("content-type") || "",
        events: [],
        aborted: false,
        stream_error: null,
      };
      window.__atlasragSseCaptures.push(record);
      try {
        const clone = resp.clone();
        const reader = clone.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        (async () => {
          try {
            while (true) {
              const { value, done } = await reader.read();
              if (done) break;
              buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
              let idx;
              while ((idx = buffer.indexOf("\n\n")) !== -1) {
                const rawBlock = buffer.slice(0, idx);
                buffer = buffer.slice(idx + 2);
                let eventName = "message";
                const dataLines = [];
                for (const line of rawBlock.split("\n")) {
                  if (line.startsWith("event:")) {
                    eventName = line.slice(6).trim();
                  } else if (line.startsWith("data:")) {
                    dataLines.push(line.slice(5).trimStart());
                  }
                }
                if (dataLines.length > 0) {
                  const dataText = dataLines.join("\n");
                  let parsedData = null;
                  try {
                    parsedData = JSON.parse(dataText);
                  } catch {
                    parsedData = dataText;
                  }
                  record.events.push({ event: eventName, data: parsedData });
                }
              }
            }
          } catch (err) {
            if (err && err.name === "AbortError") {
              record.aborted = true;
            } else {
              record.stream_error = String(err || "unknown");
            }
          }
        })();
      } catch (e) {
        record.stream_error = String(e || "clone_failed");
      }
    }
    return resp;
  };
})();
"""


def _extract_sse_summary(capture: dict[str, Any] | None) -> dict[str, Any]:
    if capture is None:
        return {
            "http_status": None,
            "aborted": False,
            "accepted": None,
            "progress": [],
            "final": None,
            "error": None,
            "event_names": [],
        }
    events = capture.get("events") or []
    accepted = next((e["data"] for e in events if e.get("event") == "accepted"), None)
    progress = [e["data"] for e in events if e.get("event") == "progress"]
    final = next((e["data"] for e in events if e.get("event") == "final"), None)
    error_ev = next((e["data"] for e in events if e.get("event") == "error"), None)
    return {
        "http_status": capture.get("http_status"),
        "aborted": bool(capture.get("aborted")),
        "stream_error": capture.get("stream_error"),
        "event_names": [e.get("event") for e in events],
        "accepted": accepted,
        "progress": progress,
        "final": final,
        "error": error_ev,
    }


def _verify_canonical_local_citations(
    final_payload: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    assert isinstance(final_payload, dict), (
        f"Missing SSE final payload: {final_payload}"
    )
    resp = final_payload.get("response") or {}
    cites = resp.get("citations") or []
    return [c for c in cites if isinstance(c, dict) and c.get("source_kind") == "LOCAL"]


def assert_canonical_local_citation_contract(
    canonical_local_citations: Sequence[Mapping[str, Any]],
    *,
    expected_file_name: str,
    expected_relative_source_path: str | None = None,
    expected_evidence_type: str,
    expect_non_null_source_anchor: bool,
    expected_anchor_heading: str | None = None,
) -> list[dict[str, Any]]:
    """Validate canonical FinalLocalCitation objects against Stage 6/7 contracts."""
    rel_path = (
        expected_relative_source_path
        if expected_relative_source_path is not None
        else expected_file_name
    )
    validated: list[dict[str, Any]] = []
    for raw in canonical_local_citations:
        cite = FinalLocalCitation.model_validate(raw)
        if not re.fullmatch(r"L[1-9][0-9]*", cite.citation_id):
            raise AssertionError(f"Invalid local citation_id: {cite.citation_id!r}")
        if cite.evidence_type.value == "TEXT_PARENT" and cite.source_anchor is not None:
            raise AssertionError(
                f"TEXT_PARENT local citation must have source_anchor=None: {raw!r}"
            )
        if cite.evidence_type.value == "TABLE" and cite.source_anchor is None:
            raise AssertionError(
                f"TABLE local citation requires non-null source_anchor: {raw!r}"
            )
        validated.append(cite.model_dump(mode="json"))

    matching = [
        c
        for c in validated
        if c["file_name"] == expected_file_name
        and c["relative_source_path"] == rel_path
        and c["evidence_type"] == expected_evidence_type
    ]
    assert matching, (
        f"Expected canonical {expected_evidence_type} citation for {expected_file_name!r} "
        f"({rel_path!r}), got: {canonical_local_citations!r}"
    )
    if expect_non_null_source_anchor:
        assert all(
            isinstance(c.get("source_anchor"), dict) and bool(c["source_anchor"])
            for c in matching
        ), matching
        if expected_anchor_heading is not None:
            assert any(
                c["source_anchor"].get("heading") == expected_anchor_heading
                for c in matching
                if isinstance(c.get("source_anchor"), dict)
            ), matching
    else:
        assert all(c.get("source_anchor") is None for c in matching), matching
    return matching


def _verify_canonical_web_citations(
    final_payload: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    assert isinstance(final_payload, dict), (
        f"Missing SSE final payload: {final_payload}"
    )
    resp = final_payload.get("response") or {}
    cites = resp.get("citations") or []
    return [c for c in cites if isinstance(c, dict) and c.get("source_kind") == "WEB"]


def assert_no_unexpected_web_invocation(
    scenario_record: Mapping[str, Any],
    *,
    observed_events: Sequence[Mapping[str, Any]] = (),
) -> None:
    """Fail closed if a local-first scenario triggered Web fallback or emitted Web citations."""
    rendered_web_citations = [
        item
        for item in (scenario_record.get("web_citations") or ())
        if item not in {"No Web citations in this response.", "暂无网页引用。"}
    ]
    assert not rendered_web_citations, scenario_record
    assert not scenario_record.get("canonical_web_citations"), scenario_record
    assert not scenario_record.get("web_links"), scenario_record
    sse_summary = scenario_record.get("raw_sse_summary") or {}
    sse_prog = sse_summary.get("progress") or []
    trace_id = scenario_record.get("trace_id")
    matching_obs = [
        ev for ev in observed_events if trace_id and ev.get("invocation_id") == trace_id
    ]
    for ev in [*sse_prog, *matching_obs]:
        stage = str(ev.get("stage", ""))
        status = str(ev.get("status", ""))
        if stage == "WEB" or (stage == "ROUTING" and status == "WEB"):
            raise AssertionError(
                f"Unexpected Web invocation during local-first scenario {scenario_record.get('submission_id')}: {ev}"
            )


def execute_registered_submissions_in_chromium(
    *,
    base_url: str,
    ipc: GuardIpcClient,
    screenshot_dir: Path | None = None,
    journal: DurableAcceptanceJournal | None = None,
    cache_absence_check: Callable[[str, Any], dict[str, Any]] | None = None,
    fail_after_submission_id: str | None = None,
) -> dict[str, Any]:
    """Execute the amended 7 local-first browser submissions (Sub-1..Sub-5, Sub-7, Sub-8) in Chromium."""
    sync_playwright = importlib.import_module("playwright.sync_api").sync_playwright
    pw_version = importlib.import_module("importlib.metadata").version("playwright")

    console_errors: list[str] = []
    network_urls: list[str] = []
    submissions_evidence: list[dict[str, Any]] = []

    def _attach(page: Any) -> None:
        page.on("pageerror", lambda exc: console_errors.append(f"pageerror: {exc}"))
        page.on(
            "console",
            lambda msg: (
                console_errors.append(f"console.{msg.type}: {msg.text}")
                if msg.type == "error"
                else None
            ),
        )
        page.on("request", lambda req: network_urls.append(req.url))

    def _read_latest_sse(page: Any, expected_count: int) -> dict[str, Any] | None:
        captures = page.evaluate("() => window.__atlasragSseCaptures || []")
        if len(captures) >= expected_count:
            return dict(captures[-1])
        return None

    def _persist_scenario_outcome(
        rec: dict[str, Any], *, err_msg: str | None = None
    ) -> None:
        if journal is None:
            return
        journal.record_scenario_completed(
            {
                "submission_id": rec["submission_id"],
                "session_id": rec.get("session_id"),
                "status": "PASSED" if rec.get("assertions_passed") else "FAILED",
                "assertions_passed": bool(rec.get("assertions_passed")),
                "trace_id": rec.get("trace_id"),
                "cache_status": rec.get("cache_status"),
                "runtime_state": rec.get("runtime_state"),
                "local_citations": rec.get("local_citations", []),
                "canonical_local_citations": rec.get("canonical_local_citations", []),
                "web_citations": rec.get("web_citations", []),
                "canonical_web_citations": rec.get("canonical_web_citations", []),
                "raw_sse_summary": rec.get("raw_sse_summary"),
                "admission_uuids": [
                    e.get("admission_uuid")
                    for e in rec.get("new_ledger_entries", [])
                    if e.get("admission_uuid")
                ],
                "attempt_delta": rec.get("attempt_delta", 0),
                "screenshot_path": rec.get("screenshot_path"),
                "error": err_msg,
            },
            flush_report=True,
        )

    def _run_normal_submission(
        page: Any,
        spec: Any,
        *,
        session_id: str,
        shot_name: str,
        prev_trace_id: str | None = None,
    ) -> tuple[dict[str, Any], str]:
        if journal is not None:
            journal.record_scenario_started(
                submission_id=spec.submission_id,
                session_id=session_id,
                session_label=spec.session_label,
                expected_cache=spec.expected_cache,
            )
        before_guard = ipc.call("status")["guard"]
        attempts_before = int(before_guard["admitted_attempts"])
        tokens_before = int(before_guard["total_tokens"])
        cost_before = Decimal(str(before_guard["estimated_cost_usd"]))
        prior_sse_count = len(page.evaluate("() => window.__atlasragSseCaptures || []"))

        ipc.call("begin_submission", submission_id=spec.submission_id)
        try:
            _apply_filters(page, spec.filters)
            page.fill("#query-input", spec.query)
            t0 = time.perf_counter()
            page.click("#submit-btn")
            if prev_trace_id is not None:
                page.wait_for_function(
                    f"() => document.getElementById('trace-id-display').textContent !== {prev_trace_id!r} "
                    "&& document.getElementById('query-state-badge').dataset.state === 'Completed'",
                    timeout=90_000,
                )
            else:
                page.wait_for_function(
                    "() => document.getElementById('query-state-badge').dataset.state === 'Completed'",
                    timeout=90_000,
                )
            # Allow SSE clone reader microtask to record terminal event
            page.wait_for_function(
                f"() => ((window.__atlasragSseCaptures || []).length > {prior_sse_count}) "
                "&& ((window.__atlasragSseCaptures || []).at(-1)?.events || []).some(e => e.event === 'final')",
                timeout=10_000,
            )
            elapsed = round(time.perf_counter() - t0, 3)
        finally:
            ipc.call("end_submission", submission_id=spec.submission_id)

        raw_capture = _read_latest_sse(page, prior_sse_count + 1)
        sse_summary = _extract_sse_summary(raw_capture)
        final_sse = sse_summary.get("final")
        canonical_local = (
            _verify_canonical_local_citations(final_sse) if final_sse else []
        )
        canonical_web = _verify_canonical_web_citations(final_sse) if final_sse else []

        trace_id = (page.locator("#trace-id-display").text_content() or "").strip()
        cache_status = (
            page.locator("#cache-status-display").text_content() or ""
        ).strip()
        query_state = (
            page.locator("#query-state-badge").get_attribute("data-state") or ""
        ).strip()
        answer_text = (page.locator("#answer-body").text_content() or "").strip()
        progress_items = page.locator("#progress-list li").evaluate_all(
            "(rows) => rows.map((row) => row.dataset.stage)"
        )
        local_items = [
            t.strip()
            for t in page.locator("#local-citations-list li").all_text_contents()
        ]
        web_items = [
            t.strip()
            for t in page.locator("#web-citations-list li").all_text_contents()
        ]
        web_links = [
            {
                "href": a.get_attribute("href"),
                "rel": a.get_attribute("rel"),
                "target": a.get_attribute("target"),
                "text": (a.text_content() or "").strip(),
            }
            for a in page.locator("#web-citations-list a").all()
        ]

        after_status = ipc.call("status")
        after_guard = after_status["guard"]
        attempts_after = int(after_guard["admitted_attempts"])
        delta_entries = after_guard["entries"][len(before_guard["entries"]) :]
        tokens_after = int(after_guard["total_tokens"])
        cost_after = Decimal(str(after_guard["estimated_cost_usd"]))

        shot_path = _save_shot(page, screenshot_dir, shot_name)
        rec: dict[str, Any] = {
            "submission_id": spec.submission_id,
            "query": spec.query,
            "filters": spec.filters,
            "session_id": session_id,
            "trace_id": trace_id,
            "runtime_state": query_state,
            "progress_stages": progress_items,
            "cache_status": cache_status,
            "answer_text": answer_text,
            "local_citations": local_items,
            "canonical_local_citations": canonical_local,
            "web_citations": web_items,
            "canonical_web_citations": canonical_web,
            "web_links": web_links,
            "raw_sse_summary": sse_summary,
            "elapsed_seconds": elapsed,
            "attempts_before": attempts_before,
            "attempts_after": attempts_after,
            "attempt_delta": attempts_after - attempts_before,
            "token_delta": tokens_after - tokens_before,
            "cost_delta_usd": str(
                (cost_after - cost_before).quantize(Decimal("0.000000001"))
            ),
            "new_ledger_entries": delta_entries,
            "guard_halted": bool(after_guard["halted"]),
            "usage_unknown": bool(after_guard["usage_unknown"]),
            "screenshot_path": shot_path,
            "assertions_passed": False,
        }
        return rec, trace_id

    def _check_cache_absent_or_present(session_id: str, spec: Any) -> dict[str, Any]:
        if cache_absence_check is not None:
            return cache_absence_check(session_id, spec)
        probe = ipc.call(
            "mock_cache_has",
            session_id=session_id,
            query=spec.query,
            filters=spec.filters,
        )
        return dict(probe)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        browser_version = browser.version
        context = browser.new_context()
        context.add_init_script(_SSE_CAPTURE_INIT_SCRIPT)
        try:
            # --- Page A / Session A ---
            page_a = context.new_page()
            _attach(page_a)
            page_a.goto(base_url, wait_until="networkidle")
            page_a.wait_for_function(
                "() => document.getElementById('session-id-display').textContent.startsWith('web_') "
                "&& document.getElementById('runtime-badge').dataset.state === 'ready'"
            )
            session_a = (
                page_a.locator("#session-id-display").text_content() or ""
            ).strip()

            local_specs_by_id = {
                spec.submission_id: spec for spec in WPB_LOCAL_FIRST_SUBMISSIONS
            }

            # Sub-1: Filtered Local RAG (MISS)
            sub1_spec = local_specs_by_id["Sub-1"]
            r1, trace_1 = _run_normal_submission(
                page_a,
                sub1_spec,
                session_id=session_a,
                shot_name="01_sub1_filtered_local_miss",
            )
            submissions_evidence.append(r1)
            try:
                assert not r1["usage_unknown"] and not r1["guard_halted"], r1
                assert r1["cache_status"] == "MISS", r1
                assert r1["raw_sse_summary"]["accepted"]["trace_id"] == trace_1, r1
                assert r1["raw_sse_summary"]["final"]["cache_status"] == "MISS", r1
                assert (
                    "9443" in r1["answer_text"]
                    and "Sunday 02:00 UTC" in r1["answer_text"]
                ), r1
                assert any(
                    "01_helios_overview.md" in c for c in r1["local_citations"]
                ), r1
                assert_canonical_local_citation_contract(
                    r1["canonical_local_citations"],
                    expected_file_name="01_helios_overview.md",
                    expected_evidence_type="TABLE",
                    expect_non_null_source_anchor=True,
                    expected_anchor_heading="Telemetry & Ports",
                )
                assert any("Telemetry & Ports" in c for c in r1["local_citations"]), r1
                assert r1["attempt_delta"] >= 1, r1
                assert all(
                    e.get("request_purpose") in {"QUERY_REWRITE", "ANSWER_GENERATION"}
                    for e in r1["new_ledger_entries"]
                ), r1
                assert_no_unexpected_web_invocation(
                    r1, observed_events=ipc.call("status").get("observed_events", [])
                )
                r1["assertions_passed"] = True
            except Exception as exc:
                _persist_scenario_outcome(r1, err_msg=f"{type(exc).__name__}: {exc}")
                raise
            _persist_scenario_outcome(r1)
            if fail_after_submission_id == "Sub-1":
                raise RuntimeError("Injected fault after Sub-1 settlement")

            # Sub-2: Cross-Document RAG (MISS, .md + .txt with no fabricated source anchor on .txt)
            sub2_spec = local_specs_by_id["Sub-2"]
            r2, trace_2 = _run_normal_submission(
                page_a,
                sub2_spec,
                session_id=session_a,
                shot_name="02_sub2_cross_doc_miss",
                prev_trace_id=trace_1,
            )
            submissions_evidence.append(r2)
            try:
                assert not r2["usage_unknown"] and not r2["guard_halted"], r2
                assert r2["cache_status"] == "MISS", r2
                assert r2["raw_sse_summary"]["final"]["cache_status"] == "MISS", r2
                for expected_fact in ("9443", "12 seconds", "18 seconds"):
                    assert expected_fact in r2["answer_text"], r2
                assert any(
                    "01_helios_overview.md" in c for c in r2["local_citations"]
                ), r2
                assert any(
                    "03_aurora_scheduler_notes.txt" in c for c in r2["local_citations"]
                ), r2
                assert any(
                    c.get("file_name") == "01_helios_overview.md"
                    for c in r2["canonical_local_citations"]
                ), r2["canonical_local_citations"]
                assert_canonical_local_citation_contract(
                    r2["canonical_local_citations"],
                    expected_file_name="03_aurora_scheduler_notes.txt",
                    expected_evidence_type="TEXT_PARENT",
                    expect_non_null_source_anchor=False,
                )
                for item_text in r2["local_citations"]:
                    if "03_aurora_scheduler_notes.txt" in item_text:
                        assert all(
                            marker not in item_text
                            for marker in ("Page ", "Heading:", " 页", "标题:")
                        ), item_text
                assert r2["attempt_delta"] >= 1, r2
                assert_no_unexpected_web_invocation(
                    r2, observed_events=ipc.call("status").get("observed_events", [])
                )
                r2["assertions_passed"] = True
            except Exception as exc:
                _persist_scenario_outcome(r2, err_msg=f"{type(exc).__name__}: {exc}")
                raise
            _persist_scenario_outcome(r2)
            if fail_after_submission_id == "Sub-2":
                raise RuntimeError("Injected fault after Sub-2 settlement")

            # Sub-3: Same-Session Cache HIT (Session A)
            sub3_spec = local_specs_by_id["Sub-3"]
            r3, _trace_3 = _run_normal_submission(
                page_a,
                sub3_spec,
                session_id=session_a,
                shot_name="03_sub3_same_session_hit",
                prev_trace_id=trace_2,
            )
            submissions_evidence.append(r3)
            try:
                assert r3["cache_status"] == "HIT", r3
                assert r3["raw_sse_summary"]["final"]["cache_status"] == "HIT", r3
                assert r3["trace_id"] and r3["trace_id"] != trace_1, r3
                assert r3["attempt_delta"] == 0, r3
                assert r3["new_ledger_entries"] == [], r3
                assert r3["answer_text"] == r1["answer_text"], (
                    r3["answer_text"],
                    r1["answer_text"],
                )
                assert (
                    r3["canonical_local_citations"] == r1["canonical_local_citations"]
                ), (
                    r3["canonical_local_citations"],
                    r1["canonical_local_citations"],
                )
                assert not any(
                    ev.get("stage")
                    in {
                        "DENSE",
                        "BM25",
                        "RERANKER",
                        "QUERY_CONSTRUCTION",
                        "ROUTING",
                        "WEB",
                        "ANSWER",
                    }
                    for ev in r3["raw_sse_summary"]["progress"]
                ), r3["raw_sse_summary"]["progress"]
                assert all(
                    tag not in s
                    for s in r3["progress_stages"]
                    for tag in (
                        "DENSE",
                        "BM25",
                        "RERANKER",
                        "QUERY_CONSTRUCTION",
                        "ROUTING",
                        "ANSWER",
                    )
                ), r3["progress_stages"]
                assert_no_unexpected_web_invocation(
                    r3, observed_events=ipc.call("status").get("observed_events", [])
                )
                r3["assertions_passed"] = True
            except Exception as exc:
                _persist_scenario_outcome(r3, err_msg=f"{type(exc).__name__}: {exc}")
                raise
            _persist_scenario_outcome(r3)

            # --- Page B / Independent Session B ---
            page_b = context.new_page()
            _attach(page_b)
            page_b.goto(base_url, wait_until="networkidle")
            page_b.wait_for_function(
                "() => document.getElementById('session-id-display').textContent.startsWith('web_') "
                "&& document.getElementById('runtime-badge').dataset.state === 'ready'"
            )
            session_b = (
                page_b.locator("#session-id-display").text_content() or ""
            ).strip()
            assert session_b != session_a, (session_a, session_b)

            # Sub-4: Independent Session B MISS
            sub4_spec = local_specs_by_id["Sub-4"]
            r4, trace_4 = _run_normal_submission(
                page_b,
                sub4_spec,
                session_id=session_b,
                shot_name="04_sub4_session_b_miss",
            )
            submissions_evidence.append(r4)
            try:
                assert not r4["usage_unknown"] and not r4["guard_halted"], r4
                assert r4["cache_status"] == "MISS", r4
                assert r4["raw_sse_summary"]["final"]["cache_status"] == "MISS", r4
                assert r4["attempt_delta"] >= 1, r4
                assert (
                    "9443" in r4["answer_text"]
                    and "Sunday 02:00 UTC" in r4["answer_text"]
                ), r4
                assert any(
                    "01_helios_overview.md" in c for c in r4["local_citations"]
                ), r4
                assert_canonical_local_citation_contract(
                    r4["canonical_local_citations"],
                    expected_file_name="01_helios_overview.md",
                    expected_evidence_type="TABLE",
                    expect_non_null_source_anchor=True,
                    expected_anchor_heading="Telemetry & Ports",
                )
                assert any("Telemetry & Ports" in c for c in r4["local_citations"]), r4
                assert_no_unexpected_web_invocation(
                    r4, observed_events=ipc.call("status").get("observed_events", [])
                )
                r4["assertions_passed"] = True
            except Exception as exc:
                _persist_scenario_outcome(r4, err_msg=f"{type(exc).__name__}: {exc}")
                raise
            _persist_scenario_outcome(r4)

            # Sub-5: Second Session B HIT
            sub5_spec = local_specs_by_id["Sub-5"]
            r5, trace_5 = _run_normal_submission(
                page_b,
                sub5_spec,
                session_id=session_b,
                shot_name="05_sub5_session_b_hit",
                prev_trace_id=trace_4,
            )
            submissions_evidence.append(r5)
            try:
                assert r5["cache_status"] == "HIT", r5
                assert r5["raw_sse_summary"]["final"]["cache_status"] == "HIT", r5
                assert r5["trace_id"] != trace_4, r5
                assert r5["attempt_delta"] == 0, r5
                assert r5["new_ledger_entries"] == [], r5
                assert r5["answer_text"] == r4["answer_text"], (
                    r5["answer_text"],
                    r4["answer_text"],
                )
                assert (
                    r5["canonical_local_citations"] == r4["canonical_local_citations"]
                ), (
                    r5["canonical_local_citations"],
                    r4["canonical_local_citations"],
                )
                assert not any(
                    ev.get("stage")
                    in {
                        "DENSE",
                        "BM25",
                        "RERANKER",
                        "QUERY_CONSTRUCTION",
                        "ROUTING",
                        "WEB",
                        "ANSWER",
                    }
                    for ev in r5["raw_sse_summary"]["progress"]
                ), r5["raw_sse_summary"]["progress"]
                assert_no_unexpected_web_invocation(
                    r5, observed_events=ipc.call("status").get("observed_events", [])
                )
                r5["assertions_passed"] = True
            except Exception as exc:
                _persist_scenario_outcome(r5, err_msg=f"{type(exc).__name__}: {exc}")
                raise
            _persist_scenario_outcome(r5)

            # Sub-6 is deferred under the Local-First Web Demo acceptance profile.

            # Sub-7: Real Browser Cancellation with PreSendCancellationBarrier (0 DeepSeek calls)
            sub7_spec = local_specs_by_id["Sub-7"]
            if journal is not None:
                journal.record_scenario_started(
                    submission_id=sub7_spec.submission_id,
                    session_id=session_b,
                    session_label=sub7_spec.session_label,
                    expected_cache=sub7_spec.expected_cache,
                )
            before_7 = ipc.call("status")
            attempts_before_7 = int(before_7["guard"]["admitted_attempts"])
            prior_sse_count_7 = len(
                page_b.evaluate("() => window.__atlasragSseCaptures || []")
            )
            ipc.call("begin_submission", submission_id=sub7_spec.submission_id)
            ipc.call("arm_barrier")
            try:
                _apply_filters(page_b, sub7_spec.filters)
                page_b.fill("#query-input", sub7_spec.query)
                t7_0 = time.perf_counter()
                page_b.click("#submit-btn")
                page_b.wait_for_function(
                    f"() => {{ const t = (document.getElementById('trace-id-display').textContent || '').trim(); "
                    f"return Boolean(t) && t !== '—' && t !== {trace_5!r} "
                    "&& document.getElementById('query-state-badge').dataset.state === 'Query in progress'; }",
                    timeout=30_000,
                )
                barrier_resp = ipc.call("wait_barrier_arrived")
                assert barrier_resp["arrived"] is True
                trace_7 = (
                    page_b.locator("#trace-id-display").text_content() or ""
                ).strip()
                page_b.click("#cancel-btn")
                page_b.wait_for_function(
                    "() => document.getElementById('query-state-badge').dataset.state === 'Cancelled'",
                    timeout=10_000,
                )
                t7_elapsed = round(time.perf_counter() - t7_0, 3)
            finally:
                ipc.call("end_submission", submission_id=sub7_spec.submission_id)
            shot7 = _save_shot(page_b, screenshot_dir, "07_sub7_browser_cancelled")

            # Wait for authoritative server-side cancellation settlement (gate, tasks, supervisor, session slot)
            status_deadline = time.monotonic() + 10.0
            active_queries = -1
            probe_7: dict[str, Any] = {}
            with httpx.Client(
                base_url=base_url, trust_env=False, timeout=5.0
            ) as poll_cli:
                while time.monotonic() < status_deadline:
                    st = poll_cli.get("/api/v1/status").json()
                    active_queries = int(st["active_queries"])
                    probe_7 = ipc.call("settlement_probe", session_id=session_b)
                    if (
                        active_queries == 0
                        and probe_7.get("gate_active_queries") == 0
                        and probe_7.get("in_flight_tasks_count") == 0
                        and probe_7.get("supervisor_in_flight_queries") == 0
                        and probe_7.get("session_in_flight") in {0, None}
                    ):
                        break
                    time.sleep(0.05)

            after_7 = ipc.call("status")
            guard_7 = after_7["guard"]
            raw_capture_7 = _read_latest_sse(page_b, prior_sse_count_7 + 1)
            sse_summary_7 = _extract_sse_summary(raw_capture_7)
            cancel_cache_probe = _check_cache_absent_or_present(session_b, sub7_spec)
            r7: dict[str, Any] = {
                "submission_id": sub7_spec.submission_id,
                "query": sub7_spec.query,
                "filters": sub7_spec.filters,
                "session_id": session_b,
                "trace_id": trace_7,
                "runtime_state": (
                    page_b.locator("#query-state-badge").get_attribute("data-state")
                    or ""
                ).strip(),
                "banner_text": (
                    page_b.locator("#invocation-banner").text_content() or ""
                ).strip(),
                "cache_status": (
                    page_b.locator("#cache-status-display").text_content() or ""
                ).strip(),
                "answer_text": (
                    page_b.locator("#answer-body").text_content() or ""
                ).strip(),
                "local_citations": [],
                "web_citations": [],
                "new_ledger_entries": [],
                "raw_sse_summary": sse_summary_7,
                "active_queries_settled": active_queries,
                "settlement_probe": probe_7,
                "cache_absence_probe": cancel_cache_probe,
                "barrier_entered_count": after_7["barrier_entered_count"],
                "barrier_cancelled_count": after_7["barrier_cancelled_count"],
                "elapsed_seconds": t7_elapsed,
                "attempts_before": attempts_before_7,
                "attempts_after": int(guard_7["admitted_attempts"]),
                "attempt_delta": int(guard_7["admitted_attempts"]) - attempts_before_7,
                "guard_halted": bool(guard_7["halted"]),
                "usage_unknown": bool(guard_7["usage_unknown"]),
                "screenshot_path": shot7,
                "assertions_passed": False,
            }
            submissions_evidence.append(r7)
            try:
                assert r7["runtime_state"] == "Cancelled", r7
                assert (
                    "not confirmed settled" in r7["banner_text"]
                    or "服务端仍在确认资源是否已释放" in r7["banner_text"]
                ), r7
                assert (
                    sse_summary_7["accepted"] is not None
                    and sse_summary_7["accepted"]["trace_id"] == trace_7
                ), (sse_summary_7, trace_7)
                assert sse_summary_7["final"] is None, sse_summary_7
                assert r7["answer_text"] in {
                    "",
                    "You can submit another question.",
                    "可以继续提交新问题。",
                }, r7
                assert (
                    "14 days" not in r7["answer_text"]
                    and "BLAKE3" not in r7["answer_text"]
                ), r7
                assert active_queries == 0, r7
                assert probe_7.get("gate_active_queries") == 0, probe_7
                assert probe_7.get("in_flight_tasks_count") == 0, probe_7
                assert probe_7.get("supervisor_in_flight_queries") == 0, probe_7
                assert probe_7.get("supervisor_in_flight_streams") == 0, probe_7
                assert probe_7.get("session_in_flight") == 0, probe_7
                assert cancel_cache_probe.get("present") is False, cancel_cache_probe
                assert r7["attempt_delta"] == 0, r7
                assert not r7["guard_halted"] and not r7["usage_unknown"], r7
                assert after_7["barrier_entered_count"] == 1, after_7
                assert after_7["barrier_cancelled_count"] == 1, after_7
                assert_no_unexpected_web_invocation(
                    r7, observed_events=after_7.get("observed_events", [])
                )
                r7["assertions_passed"] = True
            except Exception as exc:
                _persist_scenario_outcome(r7, err_msg=f"{type(exc).__name__}: {exc}")
                raise
            _persist_scenario_outcome(r7)

            # Sub-8: Post-Cancel Recovery (MISS)
            sub8_spec = local_specs_by_id["Sub-8"]
            r8, _trace_8 = _run_normal_submission(
                page_b,
                sub8_spec,
                session_id=session_b,
                shot_name="08_sub8_post_cancel_recovery",
                prev_trace_id=trace_7,
            )
            submissions_evidence.append(r8)
            try:
                assert not r8["usage_unknown"] and not r8["guard_halted"], r8
                assert r8["cache_status"] == "MISS", r8
                assert r8["raw_sse_summary"]["final"]["cache_status"] == "MISS", r8
                for fact in ("450 seconds", "256 KiB", "X-Helios-Bypass: 1"):
                    assert fact in r8["answer_text"], r8
                assert any(
                    "02_helios_cache_policy.md" in c for c in r8["local_citations"]
                ), r8
                assert_canonical_local_citation_contract(
                    r8["canonical_local_citations"],
                    expected_file_name="02_helios_cache_policy.md",
                    expected_evidence_type="TEXT_PARENT",
                    expect_non_null_source_anchor=False,
                )
                for item_text in r8["local_citations"]:
                    if "02_helios_cache_policy.md" in item_text:
                        assert all(
                            marker not in item_text
                            for marker in ("Page ", "Heading:", " 页", "标题:")
                        ), item_text
                assert r8["attempt_delta"] >= 1, r8
                assert_no_unexpected_web_invocation(
                    r8, observed_events=ipc.call("status").get("observed_events", [])
                )
                r8["assertions_passed"] = True
            except Exception as exc:
                _persist_scenario_outcome(r8, err_msg=f"{type(exc).__name__}: {exc}")
                raise
            _persist_scenario_outcome(r8)

            assert not any("/api/v1/control" in u for u in network_urls)
            assert console_errors == [], console_errors

            final_ipc = ipc.call("status")
            return {
                "acceptance_profile": WPB_LOCAL_FIRST_PROFILE_ID,
                "deferred_submissions": dict(WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS),
                "playwright_version": pw_version,
                "chromium_version": browser_version,
                "session_a": session_a,
                "session_b": session_b,
                "submissions": submissions_evidence,
                "final_guard_snapshot": final_ipc["guard"],
                "barrier_entered_count": final_ipc["barrier_entered_count"],
                "barrier_cancelled_count": final_ipc["barrier_cancelled_count"],
                "console_errors": console_errors,
            }
        finally:
            context.close()
            browser.close()


def resolve_wpb1_run_status(
    journal_path: Path,
    *,
    all_submissions_passed: bool,
) -> Literal["PASSED", "FAILED", "PARTIAL_FAILURE"]:
    """Classify final WP-B1 run status from durable completed scenarios."""
    if all_submissions_passed:
        return "PASSED"
    if not journal_path.exists():
        return "FAILED"
    reconciled = reconcile_journal(journal_path)
    passed_count = sum(
        1
        for scenario in reconciled.get("scenarios", [])
        if bool(scenario.get("assertions_passed"))
    )
    return "PARTIAL_FAILURE" if passed_count >= 1 else "FAILED"


def normalize_shutdown_receipt(
    *,
    rc_stop: int,
    out_stop: str,
    err_stop: str,
    proc_wait_rc: int | None = None,
    proc_wait_error: str | None = None,
    leftover_files: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build a fail-closed shutdown receipt; never report CLEAN_SHUTDOWN on failure."""
    parsed: dict[str, Any] = {}
    stripped = out_stop.strip()
    if stripped:
        try:
            loaded = json.loads(stripped)
            if isinstance(loaded, dict):
                parsed = dict(loaded)
            else:
                parsed = {"raw_stdout": out_stop}
        except json.JSONDecodeError:
            parsed = {"raw_stdout": out_stop}

    is_clean = (
        rc_stop == 0
        and parsed.get("status") == "CLEAN_SHUTDOWN"
        and proc_wait_error is None
        and proc_wait_rc == 0
        and not leftover_files
    )
    if is_clean:
        return parsed

    failed_receipt = dict(parsed)
    reported_status = failed_receipt.get("status")
    if reported_status and reported_status != "SHUTDOWN_FAILED":
        failed_receipt["reported_status"] = reported_status
    failed_receipt["status"] = "SHUTDOWN_FAILED"
    failed_receipt["rc_stop"] = rc_stop
    if proc_wait_rc is not None:
        failed_receipt["proc_wait_rc"] = proc_wait_rc
    if proc_wait_error:
        failed_receipt["wait_error"] = proc_wait_error
    if err_stop.strip():
        failed_receipt["stderr"] = err_stop.strip()
    if leftover_files:
        failed_receipt["leftover_files"] = list(leftover_files)
    return failed_receipt


def stop_wpb1_server_and_capture_receipt(
    *,
    run_cli_stop: Callable[[], tuple[int, str, str]],
    wait_proc: Callable[[float], int],
    state_dir: Path,
    journal: DurableAcceptanceJournal,
    stop_receipt_out: dict[str, Any],
    wait_timeout: float = 10.0,
    raise_on_failure: bool = True,
) -> dict[str, Any]:
    """Stop the WP-B1 server, normalize receipt fail-closed, and store it on report."""
    rc_stop, out_stop, err_stop = run_cli_stop()
    proc_wait_rc: int | None = None
    proc_wait_error: str | None = None
    try:
        proc_wait_rc = wait_proc(wait_timeout)
    except Exception as exc:
        proc_wait_error = f"{type(exc).__name__}: {exc}"

    leftovers: list[str] = []
    if server_discovery_path(state_dir).exists():
        leftovers.append(str(server_discovery_path(state_dir)))
    if control_token_path(state_dir).exists():
        leftovers.append(str(control_token_path(state_dir)))

    receipt = normalize_shutdown_receipt(
        rc_stop=rc_stop,
        out_stop=out_stop,
        err_stop=err_stop,
        proc_wait_rc=proc_wait_rc,
        proc_wait_error=proc_wait_error,
        leftover_files=tuple(leftovers),
    )
    stop_receipt_out.clear()
    stop_receipt_out.update(receipt)
    journal.set_report_context(stop_receipt=dict(receipt))
    journal.write_report()

    if raise_on_failure:
        assert rc_stop == 0, f"stop failed: {out_stop}\n{err_stop}"
        assert receipt.get("status") == "CLEAN_SHUTDOWN", receipt
        assert proc_wait_error is None and proc_wait_rc == 0, (
            proc_wait_rc,
            proc_wait_error,
        )
        assert not leftovers, leftovers
    return receipt


def finalize_wpb1_run_journal(
    *,
    journal: DurableAcceptanceJournal,
    journal_path: Path,
    all_submissions_passed: bool,
    stop_receipt: Mapping[str, Any] | None,
    run_error: str | None,
    diag_file: Path | None = None,
    report_updates: Mapping[str, Any] | None = None,
) -> Literal["PASSED", "FAILED", "PARTIAL_FAILURE"]:
    """Finalize report context and RUN_FINISHED consistently across pass/fail paths."""
    run_status = resolve_wpb1_run_status(
        journal_path,
        all_submissions_passed=all_submissions_passed,
    )
    normalized_receipt = dict(stop_receipt) if stop_receipt else None
    updates: dict[str, Any] = dict(report_updates or {})
    if diag_file is not None and diag_file.exists():
        try:
            updates["server_diagnostics"] = json.loads(
                diag_file.read_text(encoding="utf-8")
            )
        except (OSError, json.JSONDecodeError):
            pass
    updates["stop_receipt"] = normalized_receipt
    journal.set_report_context(**updates)
    journal.record_run_finished(
        status=run_status,
        error=run_error,
        stop_receipt=normalized_receipt,
    )
    return run_status
