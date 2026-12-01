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
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import httpx

from atlasrag.providers.embedding.qwen import QWEN_MODEL_ID, QWEN_REVISION
from atlasrag.providers.reranker.bge import (
    BGE_RERANKER_MODEL_ID,
    BGE_RERANKER_REVISION,
)
from atlasrag.server.auth import (
    is_runtime_lock_active,
    read_secure_local_file,
    server_discovery_path,
)
from stage12.wpb_harness import (
    DEFAULT_DEEPSEEK_PRICING,
    WPB_CORPUS_TOTAL_BYTES,
    WPB_REGISTERED_SUBMISSIONS,
    WPB_SYNTHETIC_FIXTURES,
    BudgetGuardConfig,
    OwnerAuthorizationError,
    RealExecutionAuthorization,
    assert_paid_execution_authorized,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ACCEPTED_WPB0_COMMIT = "c86acc5c25415baaf7df61284443d3bb13ada344"
OWNER_APPROVAL_REFERENCE = (
    "Melon235/AtlasRAG Stage 12 WP-B1 Final Paid Real RAG Acceptance Authorization "
    "(2026-12-01T17:58:55+08:00)"
)
MANIFEST_VERSION = "stage12-wpb1-v1"
EXECUTABLE_FILES = (
    "src/atlasrag/providers/generation/deepseek.py",
    "tests/stage12/wpb_harness.py",
    "tests/stage12/wpb1_runner.py",
)

RunnerMode = Literal["mock", "live"]


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compute_executable_hashes(repo_root: Path = REPO_ROOT) -> dict[str, str]:
    """Return deterministic SHA-256 digests of the frozen WP-B1 executable files."""
    return {rel: _sha256_file(repo_root / rel) for rel in EXECUTABLE_FILES}


def compute_runtime_fingerprint(
    *,
    model_device: str,
    web_evidence_strategy: str,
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
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class ExecutionManifest:
    """Frozen manifest binding WP-B1 owner authorization to exact code, data, and caps."""

    manifest_version: str
    owner_approval_reference: str
    accepted_wpb0_commit: str
    qualified_commit: str
    executable_hashes: dict[str, str]
    fixture_hashes: dict[str, dict[str, Any]]
    corpus_total_bytes: int
    registered_submissions: tuple[dict[str, Any], ...]
    model_config_spec: dict[str, Any]
    runtime_config_fingerprint: str
    pricing_snapshot: dict[str, Any]
    budget_config: dict[str, Any]
    offline_qualification_evidence: dict[str, Any]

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
    owner_approval_reference: str = OWNER_APPROVAL_REFERENCE,
    model_device: str = "cuda",
    offline_qualification_evidence: dict[str, Any] | None = None,
    repo_root: Path = REPO_ROOT,
) -> ExecutionManifest:
    """Build the canonical frozen WP-B1 execution manifest from repository constants."""
    guard_cfg = BudgetGuardConfig()
    pricing = DEFAULT_DEEPSEEK_PRICING
    return ExecutionManifest(
        manifest_version=MANIFEST_VERSION,
        owner_approval_reference=owner_approval_reference,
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
            for sub in WPB_REGISTERED_SUBMISSIONS
        ),
        model_config_spec={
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
        },
        runtime_config_fingerprint=compute_runtime_fingerprint(
            model_device=model_device,
            web_evidence_strategy="sanitized-content",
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
            "max_registered_submissions": 8,
            "max_admitted_attempts": guard_cfg.max_admitted_attempts,
            "max_total_tokens": guard_cfg.max_total_tokens,
            "max_estimated_cost_usd": str(guard_cfg.max_estimated_cost_usd),
            "pricing_tier": guard_cfg.pricing_tier,
            "max_response_bytes": guard_cfg.max_response_bytes,
            "block_redirects": guard_cfg.block_redirects,
            "allowed_models": sorted(guard_cfg.allowed_models),
        },
        offline_qualification_evidence=offline_qualification_evidence or {},
    )


def verify_manifest_and_authorization(
    *,
    manifest: ExecutionManifest,
    auth: RealExecutionAuthorization,
    expected_manifest_digest: str | None = None,
    expected_executable_hashes: dict[str, str] | None = None,
    require_clean_git_tree: bool = False,
    repo_root: Path = REPO_ROOT,
) -> tuple[str, str]:
    """Fail-closed binding verification before constructing any paid provider client."""
    assert_paid_execution_authorized(auth)

    if auth.approval_reference.strip() != manifest.owner_approval_reference.strip():
        raise OwnerAuthorizationError(
            "Owner approval reference mismatch between authorization and frozen manifest."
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
        for sub in WPB_REGISTERED_SUBMISSIONS
    )
    if (
        manifest.registered_submissions != expected_subs
        or len(manifest.registered_submissions) != 8
    ):
        raise OwnerAuthorizationError(
            "Manifest registered_submissions differs from frozen 8-submission plan."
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
    ):
        raise OwnerAuthorizationError(
            "Manifest model specification differs from approved WP-B1 settings."
        )

    expected_fp = compute_runtime_fingerprint(
        model_device=str(models.get("model_device", "cuda")),
        web_evidence_strategy="sanitized-content",
    )
    if manifest.runtime_config_fingerprint != expected_fp:
        raise OwnerAuthorizationError("Manifest runtime_config_fingerprint mismatch.")

    budget = manifest.budget_config
    if (
        budget.get("max_registered_submissions") != 8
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
    if expected_manifest_digest is not None and digest != expected_manifest_digest:
        raise OwnerAuthorizationError(
            "Manifest SHA-256 digest does not match expected frozen digest."
        )

    exec_id = f"wpb1-{manifest.qualified_commit[:12]}-{digest[:12]}"
    return exec_id, digest


def claim_one_shot_execution(
    *,
    claim_dir: Path,
    execution_id: str,
    manifest_digest: str,
) -> tuple[Path, Path]:
    """Atomically claim one-shot WP-B1 execution to block accidental repeat paid runs."""
    claim_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(claim_dir, 0o700)
    exec_claim = claim_dir / f"{execution_id}.claim.json"
    digest_claim = claim_dir / f"manifest_{manifest_digest[:24]}.claim.json"
    payload = json.dumps(
        {
            "execution_id": execution_id,
            "manifest_digest": manifest_digest,
            "claimed_at_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "pid": os.getpid(),
        },
        indent=2,
    ).encode("utf-8")

    created: list[Path] = []
    try:
        for path in (exec_claim, digest_claim):
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, payload)
            finally:
                os.close(fd)
            created.append(path)
    except FileExistsError as exc:
        for path in created:
            path.unlink(missing_ok=True)
        raise OwnerAuthorizationError(
            f"Duplicate/repeat WP-B1 paid execution blocked by one-shot claim: {exc.filename}"
        ) from None
    return exec_claim, digest_claim


class GuardIpcClient:
    """Line-delimited JSON loopback client for orchestrating WP-B1 guard/barrier."""

    def __init__(self, *, port: int, token: str, timeout: float = 20.0) -> None:
        self._port = port
        self._token = token
        self._timeout = timeout

    def call(self, action: str) -> dict[str, Any]:
        payload = (
            json.dumps({"token": self._token, "action": action}).encode("utf-8") + b"\n"
        )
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
) -> asyncio.base_events.Server:
    """Expose guard arm/barrier/status cleanly on the ServerLauncher asyncio loop."""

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
            elif action == "status":
                resp = {
                    "ok": True,
                    "guard": guard.snapshot().to_redacted_dict(),
                    "barrier_entered_count": barrier.entered_count,
                    "barrier_cancelled_count": barrier.cancelled_count,
                    "events_count": len(event_log),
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
) -> str:
    return f"""
import asyncio
import dataclasses
import importlib
import json
from pathlib import Path
import time
import httpx
from pydantic import SecretStr
from atlasrag.domain.enums import EvidenceType
from atlasrag.domain.evidence import SourceAnchor
from atlasrag.domain.observation import ObservationStage, ProductionObservation
from atlasrag.domain.requests import UserTurnRequest
from atlasrag.domain.results import FinalLocalCitation, FinalResponse, FinalWebCitation
from atlasrag.providers.generation.deepseek import (
    DeepSeekGenerationProvider,
    DeepSeekQueryRewriteProvider,
)
from atlasrag.runtime import ownership as ownership_module
from atlasrag.runtime.composition import ApplicationComposition
from atlasrag.runtime.production import build_default_business
from atlasrag.services.cache.session import QueryCacheStatus
from atlasrag.application.retrieval import RetrievalExecution
from atlasrag.server.config import ServerConfig
from atlasrag.server.launcher import ServerLauncher
from stage12.wpb_harness import (
    BudgetGuardConfig,
    GuardedDeepSeekTransport,
    PreSendCancellationBarrier,
    create_non_retrying_deepseek_transport,
)
from stage12.wpb1_runner import start_guard_ipc_server

ownership_module.canonical_lock_path = lambda: Path({str(lock_file)!r})
ipc_file = Path({str(ipc_file)!r})
diag_file = Path({str(diag_file)!r})
mode = {mode!r}

if mode == "live":
    import os
    api_key_val = os.environ.get({api_key_env!r}, "").strip()
    assert api_key_val, "Missing live DEEPSEEK_API_KEY env var inside child runner"
    torch = importlib.import_module("torch")
    assert torch.cuda.is_available(), "CUDA required for live WP-B1 execution"
    from integration.stage10_helpers import build_stage10_runtime_config
    base_cfg = build_stage10_runtime_config(
        postgres_dsn={postgres_dsn!r},
        knowledge_directory=Path({str(knowledge_dir)!r}),
        redis_host={redis_host!r},
        redis_port={redis_port!r},
        milvus_host={milvus_host!r},
        milvus_port={milvus_port!r},
        model_device={model_device!r},
    )
    cfg = base_cfg.model_copy(
        update={{
            "infrastructure": base_cfg.infrastructure.model_copy(
                update={{"searxng_url": {searxng_url!r}}}
            ),
            "models": base_cfg.models.model_copy(
                update={{
                    "query_model_id": "deepseek-flash",
                    "generation_model_id": "deepseek-flash",
                    "deepseek_api_key": SecretStr(api_key_val),
                }}
            ),
            "answer": base_cfg.answer.model_copy(
                update={{"web_evidence_strategy": "sanitized-content"}}
            ),
        }}
    )
    inner_transport = create_non_retrying_deepseek_transport(timeout_seconds=60.0)
else:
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
        }}
    )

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

guard = GuardedDeepSeekTransport(
    inner_transport,
    BudgetGuardConfig(),
    armed=False,
)
barrier = PreSendCancellationBarrier(guard)
observed_events = []

async def coordinator_factory(runtime_config, bus, on_shutdown_settled):
    init_started = time.perf_counter()
    guarded_client = httpx.AsyncClient(
        timeout=60.0,
        transport=barrier,
        follow_redirects=False,
        trust_env=False,
    )

    class _TeeObserver:
        def observe(self, obs):
            observed_events.append({{
                "invocation_id": obs.invocation_id,
                "stage": obs.stage.value,
                "status": obs.status,
                "degraded": obs.degraded,
                "attempt_index": obs.attempt_index,
            }})
            bus.observe(obs)

    tee_observer = _TeeObserver()
    ipc_server = await start_guard_ipc_server(
        ipc_file=ipc_file,
        token={ipc_token!r},
        guard=guard,
        barrier=barrier,
        event_log=observed_events,
    )
    startup_stats = {{"mode": mode}}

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
            assert shared.embedding is not None
            assert shared.reranker is not None
            raw_emb = getattr(shared.embedding, "_provider", shared.embedding)
            raw_rerank = getattr(shared.reranker, "_provider", shared.reranker)
            startup_stats.update({{
                "embedding_class": type(raw_emb).__name__,
                "reranker_class": type(raw_rerank).__name__,
                "cuda_device_name": str(torch.cuda.get_device_name(0)),
                "torch_cuda_allocated_mib": round(torch.cuda.memory_allocated() / (1024 * 1024), 2),
                "torch_cuda_reserved_mib": round(torch.cuda.memory_reserved() / (1024 * 1024), 2),
                "model_init_elapsed_seconds": round(time.perf_counter() - init_started, 3),
            }})
            updated_shared = dataclasses.replace(shared, deepseek_http=guarded_client)
            return await build_default_business(updated_shared)

        try:
            coord = await ApplicationComposition(runtime_config).start(
                build_business=_guarded_build,
                observer=tee_observer,
                on_shutdown_settled=_cleanup_all,
            )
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
                                    source_anchor=SourceAnchor(heading="Bypass Rules"),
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
                                    source_anchor=SourceAnchor(heading="Telemetry & Ports"),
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
                                evidence_type=EvidenceType.TEXT_PARENT,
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
        return await ApplicationCoordinator.start(deps)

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
) -> Iterator[subprocess.Popen[str]]:
    """Launch ServerLauncher subprocess with serialized guard + IPC control."""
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


def execute_registered_submissions_in_chromium(
    *,
    base_url: str,
    ipc: GuardIpcClient,
    screenshot_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute the exact 8 registered browser submissions (Sub-1..Sub-8) in Chromium."""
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

    def _run_normal_submission(
        page: Any,
        spec: Any,
        *,
        session_id: str,
        shot_name: str,
        prev_trace_id: str | None = None,
    ) -> tuple[dict[str, Any], str]:
        before_guard = ipc.call("status")["guard"]
        attempts_before = int(before_guard["admitted_attempts"])
        tokens_before = int(before_guard["total_tokens"])
        cost_before = Decimal(str(before_guard["estimated_cost_usd"]))

        _apply_filters(page, spec.filters)
        page.fill("#query-input", spec.query)
        t0 = time.perf_counter()
        page.click("#submit-btn")
        if prev_trace_id is not None:
            page.wait_for_function(
                f"() => document.getElementById('trace-id-display').textContent !== {prev_trace_id!r} "
                "&& document.getElementById('query-state-badge').textContent === 'Completed'",
                timeout=90_000,
            )
        else:
            page.wait_for_function(
                "() => document.getElementById('query-state-badge').textContent === 'Completed'",
                timeout=90_000,
            )
        elapsed = round(time.perf_counter() - t0, 3)

        trace_id = (page.locator("#trace-id-display").text_content() or "").strip()
        cache_status = (
            page.locator("#cache-status-display").text_content() or ""
        ).strip()
        query_state = (page.locator("#query-state-badge").text_content() or "").strip()
        answer_text = (page.locator("#answer-body").text_content() or "").strip()
        progress_items = [
            t.strip() for t in page.locator("#progress-list li").all_text_contents()
        ]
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
            "web_citations": web_items,
            "web_links": web_links,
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

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        browser_version = browser.version
        context = browser.new_context()
        try:
            # --- Page A / Session A ---
            page_a = context.new_page()
            _attach(page_a)
            page_a.goto(base_url, wait_until="networkidle")
            page_a.wait_for_function(
                "() => document.getElementById('session-id-display').textContent.startsWith('web_') "
                "&& document.getElementById('runtime-badge').textContent === 'Ready'"
            )
            session_a = (
                page_a.locator("#session-id-display").text_content() or ""
            ).strip()

            # Sub-1: Filtered Local RAG (MISS)
            sub1_spec = WPB_REGISTERED_SUBMISSIONS[0]
            r1, trace_1 = _run_normal_submission(
                page_a,
                sub1_spec,
                session_id=session_a,
                shot_name="01_sub1_filtered_local_miss",
            )
            submissions_evidence.append(r1)
            assert not r1["usage_unknown"] and not r1["guard_halted"], r1
            assert r1["cache_status"] == "MISS", r1
            assert (
                "9443" in r1["answer_text"] and "Sunday 02:00 UTC" in r1["answer_text"]
            ), r1
            assert any("01_helios_overview.md" in c for c in r1["local_citations"]), r1
            assert r1["attempt_delta"] >= 1, r1
            r1["assertions_passed"] = True

            # Sub-2: Cross-Document RAG (MISS, .md + .txt with no fabricated source anchor on .txt)
            sub2_spec = WPB_REGISTERED_SUBMISSIONS[1]
            r2, trace_2 = _run_normal_submission(
                page_a,
                sub2_spec,
                session_id=session_a,
                shot_name="02_sub2_cross_doc_miss",
                prev_trace_id=trace_1,
            )
            submissions_evidence.append(r2)
            assert not r2["usage_unknown"] and not r2["guard_halted"], r2
            assert r2["cache_status"] == "MISS", r2
            for expected_fact in ("9443", "12 seconds", "18 seconds"):
                assert expected_fact in r2["answer_text"], r2
            assert any("01_helios_overview.md" in c for c in r2["local_citations"]), r2
            assert any(
                "03_aurora_scheduler_notes.txt" in c for c in r2["local_citations"]
            ), r2
            for item_text in r2["local_citations"]:
                if "03_aurora_scheduler_notes.txt" in item_text:
                    assert "Page " not in item_text and "Heading:" not in item_text, (
                        item_text
                    )
            assert r2["attempt_delta"] >= 1, r2
            r2["assertions_passed"] = True

            # Sub-3: Same-Session Cache HIT (Session A)
            sub3_spec = WPB_REGISTERED_SUBMISSIONS[2]
            r3, _trace_3 = _run_normal_submission(
                page_a,
                sub3_spec,
                session_id=session_a,
                shot_name="03_sub3_same_session_hit",
                prev_trace_id=trace_2,
            )
            submissions_evidence.append(r3)
            assert r3["cache_status"] == "HIT", r3
            assert r3["trace_id"] and r3["trace_id"] != trace_1, r3
            assert r3["attempt_delta"] == 0, r3
            assert all(
                "DENSE" not in s and "ANSWER" not in s for s in r3["progress_stages"]
            ), r3
            assert "9443" in r3["answer_text"], r3
            r3["assertions_passed"] = True

            # --- Page B / Independent Session B ---
            page_b = context.new_page()
            _attach(page_b)
            page_b.goto(base_url, wait_until="networkidle")
            page_b.wait_for_function(
                "() => document.getElementById('session-id-display').textContent.startsWith('web_') "
                "&& document.getElementById('runtime-badge').textContent === 'Ready'"
            )
            session_b = (
                page_b.locator("#session-id-display").text_content() or ""
            ).strip()
            assert session_b != session_a, (session_a, session_b)

            # Sub-4: Independent Session B MISS
            sub4_spec = WPB_REGISTERED_SUBMISSIONS[3]
            r4, trace_4 = _run_normal_submission(
                page_b,
                sub4_spec,
                session_id=session_b,
                shot_name="04_sub4_session_b_miss",
            )
            submissions_evidence.append(r4)
            assert not r4["usage_unknown"] and not r4["guard_halted"], r4
            assert r4["cache_status"] == "MISS", r4
            assert r4["attempt_delta"] >= 1, r4
            assert "9443" in r4["answer_text"], r4
            r4["assertions_passed"] = True

            # Sub-5: Second Session B HIT
            sub5_spec = WPB_REGISTERED_SUBMISSIONS[4]
            r5, trace_5 = _run_normal_submission(
                page_b,
                sub5_spec,
                session_id=session_b,
                shot_name="05_sub5_session_b_hit",
                prev_trace_id=trace_4,
            )
            submissions_evidence.append(r5)
            assert r5["cache_status"] == "HIT", r5
            assert r5["trace_id"] != trace_4, r5
            assert r5["attempt_delta"] == 0, r5
            r5["assertions_passed"] = True

            # Sub-6: Real Web Fallback (RFC 6585 -> 429 + Web citation, uncached)
            sub6_spec = WPB_REGISTERED_SUBMISSIONS[5]
            r6, trace_6 = _run_normal_submission(
                page_b,
                sub6_spec,
                session_id=session_b,
                shot_name="06_sub6_web_fallback",
                prev_trace_id=trace_5,
            )
            submissions_evidence.append(r6)
            assert not r6["usage_unknown"] and not r6["guard_halted"], r6
            assert r6["cache_status"] in {"BYPASSED", "MISS"}, r6
            assert "429" in r6["answer_text"], r6
            assert len(r6["web_links"]) >= 1, r6
            for link in r6["web_links"]:
                href = str(link.get("href") or "")
                assert href.startswith(("https://", "http://")), link
                assert link.get("rel") == "noopener noreferrer", link
            assert r6["attempt_delta"] >= 1, r6
            r6["assertions_passed"] = True

            # Sub-7: Real Browser Cancellation with PreSendCancellationBarrier (0 DeepSeek calls)
            sub7_spec = WPB_REGISTERED_SUBMISSIONS[6]
            before_7 = ipc.call("status")
            attempts_before_7 = int(before_7["guard"]["admitted_attempts"])
            ipc.call("arm_barrier")
            _apply_filters(page_b, sub7_spec.filters)
            page_b.fill("#query-input", sub7_spec.query)
            t7_0 = time.perf_counter()
            page_b.click("#submit-btn")
            page_b.wait_for_function(
                f"() => document.getElementById('trace-id-display').textContent !== {trace_6!r} "
                "&& document.getElementById('query-state-badge').textContent === 'Query in progress'",
                timeout=30_000,
            )
            barrier_resp = ipc.call("wait_barrier_arrived")
            assert barrier_resp["arrived"] is True
            trace_7 = (page_b.locator("#trace-id-display").text_content() or "").strip()
            page_b.click("#cancel-btn")
            page_b.wait_for_function(
                "() => document.getElementById('query-state-badge').textContent === 'Cancelled'",
                timeout=10_000,
            )
            t7_elapsed = round(time.perf_counter() - t7_0, 3)
            shot7 = _save_shot(page_b, screenshot_dir, "07_sub7_browser_cancelled")

            # Wait for authoritative server-side cancellation settlement (active_queries == 0)
            status_deadline = time.monotonic() + 10.0
            active_queries = -1
            with httpx.Client(
                base_url=base_url, trust_env=False, timeout=5.0
            ) as poll_cli:
                while time.monotonic() < status_deadline:
                    st = poll_cli.get("/api/v1/status").json()
                    active_queries = int(st["active_queries"])
                    if active_queries == 0:
                        break
                    time.sleep(0.05)

            after_7 = ipc.call("status")
            guard_7 = after_7["guard"]
            r7: dict[str, Any] = {
                "submission_id": sub7_spec.submission_id,
                "query": sub7_spec.query,
                "filters": sub7_spec.filters,
                "session_id": session_b,
                "trace_id": trace_7,
                "runtime_state": (
                    page_b.locator("#query-state-badge").text_content() or ""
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
                "active_queries_settled": active_queries,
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
            assert r7["runtime_state"] == "Cancelled", r7
            assert "not confirmed settled" in r7["banner_text"], r7
            assert r7["answer_text"] in {
                "",
                "Submit a question to view the reviewed answer.",
            }, r7
            assert (
                "14 days" not in r7["answer_text"] and "BLAKE3" not in r7["answer_text"]
            ), r7
            assert active_queries == 0, r7
            assert r7["attempt_delta"] == 0, r7
            assert not r7["guard_halted"] and not r7["usage_unknown"], r7
            assert after_7["barrier_entered_count"] == 1, after_7
            r7["assertions_passed"] = True

            # Sub-8: Post-Cancel Recovery (MISS)
            sub8_spec = WPB_REGISTERED_SUBMISSIONS[7]
            r8, _trace_8 = _run_normal_submission(
                page_b,
                sub8_spec,
                session_id=session_b,
                shot_name="08_sub8_post_cancel_recovery",
                prev_trace_id=trace_7,
            )
            submissions_evidence.append(r8)
            assert not r8["usage_unknown"] and not r8["guard_halted"], r8
            assert r8["cache_status"] == "MISS", r8
            for fact in ("450 seconds", "256 KiB", "X-Helios-Bypass: 1"):
                assert fact in r8["answer_text"], r8
            assert any(
                "02_helios_cache_policy.md" in c for c in r8["local_citations"]
            ), r8
            assert r8["attempt_delta"] >= 1, r8
            r8["assertions_passed"] = True

            assert not any("/api/v1/control" in u for u in network_urls)
            assert console_errors == [], console_errors

            final_ipc = ipc.call("status")
            return {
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
