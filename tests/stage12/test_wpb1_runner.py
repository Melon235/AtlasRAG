"""Offline F01-F04 WP-B1 qualification: live auth binding, durable claim, ledger, & E2E."""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import io
import json
import os
import secrets
import stat
import subprocess
import sys
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr, ValidationError

import atlasrag.runtime.ownership as ownership_module
from atlasrag._canonical import canonical_sha256
from atlasrag.cli.main import EXIT_OK
from atlasrag.cli.main import main as cli_main
from atlasrag.config.fingerprint import pipeline_fingerprint, runtime_fingerprint
from atlasrag.config.models import RuntimeConfig
from atlasrag.domain.enums import RetrievalChunkType, SourceType
from atlasrag.domain.indexing.models import EmbeddingModelIdentity
from atlasrag.domain.ingestion.chunks import (
    ChunkingStrategy,
    ChunkType,
    ElementSpan,
    RetrievalRole,
    TextChildProvenance,
    TextParentProvenance,
    build_canonical_chunk,
)
from atlasrag.domain.ingestion.document import DocumentMetadata, ParseInfo
from atlasrag.domain.ingestion.enums import ElementType, ParseOutcome, ParseReliability
from atlasrag.domain.ingestion.source import derive_document_id, derive_revision_id
from atlasrag.domain.observation import (
    ObservationStage,
    ObservedCandidate,
    ProductionObservation,
)
from atlasrag.domain.requests import UserTurnRequest
from atlasrag.providers.cache.redis import RedisCacheProvider
from atlasrag.providers.embedding.qwen import (
    QWEN_DIMENSION,
    QWEN_MODEL_ID,
    QWEN_REVISION,
)
from atlasrag.providers.generation.deepseek import (
    DeepSeekQueryRewriteProvider,
    DeepSeekSummaryProvider,
)
from atlasrag.providers.index.models import MilvusSearchHit
from atlasrag.providers.reranker.base import RerankerModelIdentity
from atlasrag.providers.reranker.bge import (
    BGE_RERANKER_MODEL_ID,
    BGE_RERANKER_REVISION,
)
from atlasrag.repositories.postgres.chunks import CanonicalChunkHeader
from atlasrag.repositories.postgres.records import (
    IngestionStatus,
    RuntimeMetadata,
    StoredChunk,
    StoredDocument,
)
from atlasrag.runtime import production as production_module
from atlasrag.runtime.composition import SharedResources
from atlasrag.server.auth import (
    control_token_path,
    read_secure_local_file,
    server_discovery_path,
)
from atlasrag.services.ingestion.chunking import (
    DEFAULT_CHUNKER_BEHAVIOR_VERSION,
    PINNED_DEFAULT_CHUNKING_PROFILE_FINGERPRINT,
)
from atlasrag.services.ingestion.identity import build_element
from atlasrag.services.ingestion.mapping import (
    build_document_parse_metadata_slot,
    empty_document_parse_metadata_envelope,
    map_chunk_from_stored,
    map_chunk_to_stored,
    replace_document_parse_metadata_slot,
    serialize_document_parse_metadata_envelope,
)
from stage12.wpb1_runner import (
    MOCK_SYNTHETIC_APPROVAL_PROVENANCE,
    MOCK_SYNTHETIC_APPROVAL_REFERENCE,
    MOCK_SYNTHETIC_QUALIFICATION_ID,
    REPO_ROOT,
    GuardIpcClient,
    _render_server_child_script,
    _unused_port,
    assert_canonical_local_citation_contract,
    assert_no_unexpected_web_invocation,
    build_frozen_manifest,
    build_live_startup_diagnostics,
    build_wpb1_live_runtime_config,
    claim_one_shot_execution,
    compute_runtime_fingerprint,
    execute_registered_submissions_in_chromium,
    finalize_wpb1_run_journal,
    normalize_shutdown_receipt,
    parse_live_execution_env,
    resolve_wpb1_run_status,
    serialize_production_observation,
    spawn_wpb1_server,
    stop_wpb1_server_and_capture_receipt,
    validate_effective_runtime_config,
    verify_manifest_and_authorization,
)
from stage12.wpb_harness import (
    PLACEHOLDER_API_KEY,
    WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS,
    WPB_LOCAL_FIRST_PROFILE_ID,
    WPB_LOCAL_FIRST_SUBMISSIONS,
    WPB_REGISTERED_SUBMISSIONS,
    BudgetGuardBlockedError,
    BudgetGuardConfig,
    GuardedDeepSeekTransport,
    OwnerAuthorizationError,
    RealExecutionAuthorization,
    assert_paid_execution_authorized,
)
from stage12.wpb_journal import (
    DurableAcceptanceJournal,
    JournalPersistenceError,
    default_live_claim_dir,
    reconcile_journal,
    verify_final_journal_for_pass,
)

FAKE_COMMIT = "c86acc5c25415baaf7df61284443d3bb13ada344"


def _now_utc_iso(*, offset_hours: float = 0.0) -> str:
    dt = datetime.now(UTC) + timedelta(hours=offset_hours)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _valid_mock_auth(
    *,
    qualified_commit: str = FAKE_COMMIT,
    api_key: str = "sk-mock-runner-dummy-001",
) -> RealExecutionAuthorization:
    return RealExecutionAuthorization(
        approved=True,
        approval_reference=MOCK_SYNTHETIC_APPROVAL_REFERENCE,
        approval_provenance=MOCK_SYNTHETIC_APPROVAL_PROVENANCE,
        qualified_commit=qualified_commit,
        expected_manifest_digest="",
        offline_qualification_evidence_id=MOCK_SYNTHETIC_QUALIFICATION_ID,
        pricing_confirmed_at_utc=_now_utc_iso(),
        allow_paid_deepseek=True,
        web_evidence_strategy="sanitized-content",
        api_key=api_key,
        authorization_mode="mock",
    )


def _valid_live_auth(
    *,
    qualified_commit: str = FAKE_COMMIT,
    expected_manifest_digest: str,
    api_key: str = "sk-live-real-owner-key-abc123",
    pricing_confirmed_at_utc: str | None = None,
) -> RealExecutionAuthorization:
    return RealExecutionAuthorization(
        approved=True,
        approval_reference="OWNER-AUTH-20261201-STAGE12-WPB1",
        approval_provenance="owner-github-review:Melon235#wpb1-final",
        qualified_commit=qualified_commit,
        expected_manifest_digest=expected_manifest_digest,
        offline_qualification_evidence_id="ci:46624924252|int:46624924216",
        pricing_confirmed_at_utc=pricing_confirmed_at_utc or _now_utc_iso(),
        allow_paid_deepseek=True,
        web_evidence_strategy="sanitized-content",
        api_key=api_key,
        authorization_mode="live",
    )


def _sample_prod_config(knowledge_dir: Path) -> RuntimeConfig:
    from stage11.conftest import sample_runtime_config

    cfg = sample_runtime_config()
    return cfg.model_copy(
        update={
            "infrastructure": cfg.infrastructure.model_copy(
                update={
                    "knowledge_directory": str(knowledge_dir),
                    "searxng_url": "http://127.0.0.1:8080",
                }
            ),
            "models": cfg.models.model_copy(
                update={
                    "query_model_id": "deepseek-flash",
                    "generation_model_id": "deepseek-flash",
                    "deepseek_api_key": SecretStr("sk-live-real-owner-key-abc123"),
                    "model_device": "cuda",
                }
            ),
            "answer": cfg.answer.model_copy(
                update={"web_evidence_strategy": "sanitized-content"}
            ),
            "part_i": cfg.part_i.model_copy(
                update={"representation_version": "representation-v2"}
            ),
        }
    )


def test_wpb1_manifest_binding_and_authorization_rejections(tmp_path: Path) -> None:
    """F01: Strict live authorization rejects missing, mock, stale, or mismatched inputs."""
    manifest = build_frozen_manifest(qualified_commit=FAKE_COMMIT)
    digest = manifest.digest()
    live_auth = _valid_live_auth(
        qualified_commit=FAKE_COMMIT,
        expected_manifest_digest=digest,
    )
    exec_id, verified_digest = verify_manifest_and_authorization(
        manifest=manifest,
        auth=live_auth,
        mode="live",
        expected_manifest_digest=digest,
    )
    assert exec_id == f"wpb1-{FAKE_COMMIT[:12]}-{digest[:12]}"
    assert verified_digest == digest

    # Mock auth inputs NEVER authorize live mode
    with pytest.raises(OwnerAuthorizationError, match="cannot authorize live"):
        verify_manifest_and_authorization(
            manifest=manifest,
            auth=_valid_mock_auth(qualified_commit=FAKE_COMMIT),
            mode="live",
            expected_manifest_digest=digest,
        )

    # Missing expected manifest digest (None) rejected in live mode
    with pytest.raises(OwnerAuthorizationError, match="64-hex"):
        verify_manifest_and_authorization(
            manifest=manifest,
            auth=dataclasses.replace(live_auth, expected_manifest_digest=""),
            mode="live",
            expected_manifest_digest=None,
        )

    # Missing or malformed qualified commit rejected (no HEAD fallback)
    with pytest.raises(OwnerAuthorizationError, match="qualified_commit"):
        verify_manifest_and_authorization(
            manifest=manifest,
            auth=dataclasses.replace(live_auth, qualified_commit="not-a-sha"),
            mode="live",
            expected_manifest_digest=digest,
        )
    with pytest.raises(OwnerAuthorizationError, match="qualified_commit mismatch"):
        verify_manifest_and_authorization(
            manifest=manifest,
            auth=dataclasses.replace(live_auth, qualified_commit="a" * 40),
            mode="live",
            expected_manifest_digest=digest,
        )

    # Missing/mock approval provenance rejected
    with pytest.raises(OwnerAuthorizationError, match="provenance"):
        verify_manifest_and_authorization(
            manifest=manifest,
            auth=dataclasses.replace(live_auth, approval_provenance=""),
            mode="live",
            expected_manifest_digest=digest,
        )
    with pytest.raises(OwnerAuthorizationError, match="provenance"):
        verify_manifest_and_authorization(
            manifest=manifest,
            auth=dataclasses.replace(
                live_auth, approval_provenance=MOCK_SYNTHETIC_APPROVAL_PROVENANCE
            ),
            mode="live",
            expected_manifest_digest=digest,
        )

    # Missing/mock offline qualification evidence identity rejected
    with pytest.raises(OwnerAuthorizationError, match="qualification evidence"):
        verify_manifest_and_authorization(
            manifest=manifest,
            auth=dataclasses.replace(live_auth, offline_qualification_evidence_id=""),
            mode="live",
            expected_manifest_digest=digest,
        )

    # Stale or future pricing timestamp rejected
    with pytest.raises(OwnerAuthorizationError, match="stale"):
        assert_paid_execution_authorized(
            dataclasses.replace(
                live_auth,
                pricing_confirmed_at_utc=_now_utc_iso(offset_hours=-48.0),
            ),
            strict_live_envelope=True,
        )
    with pytest.raises(OwnerAuthorizationError, match="future"):
        assert_paid_execution_authorized(
            dataclasses.replace(
                live_auth,
                pricing_confirmed_at_utc=_now_utc_iso(offset_hours=2.0),
            ),
            strict_live_envelope=True,
        )

    # Placeholder/mock API keys rejected in live mode
    for bad_key in (PLACEHOLDER_API_KEY, "sk-mock-secret-123456", "dummy-key-123"):
        with pytest.raises(OwnerAuthorizationError, match="non-placeholder"):
            verify_manifest_and_authorization(
                manifest=manifest,
                auth=dataclasses.replace(live_auth, api_key=bad_key),
                mode="live",
                expected_manifest_digest=digest,
            )

    # parse_live_execution_env fails closed when any required variable is absent
    with pytest.raises(OwnerAuthorizationError):
        parse_live_execution_env(
            {
                "ATLASRAG_WPB1_APPROVED": "1",
                "ATLASRAG_WPB1_ALLOW_PAID_DEEPSEEK": "1",
            }
        )

    # Effective RuntimeConfig validation rejects drifted production models/strategy/cache
    good_cfg = _sample_prod_config(tmp_path)
    assert (
        validate_effective_runtime_config(good_cfg, expected_device="cuda")[
            "query_model_id"
        ]
        == "deepseek-flash"
    )
    bad_cfg_model = good_cfg.model_copy(
        update={
            "models": good_cfg.models.model_copy(
                update={"query_model_id": "deepseek-chat"}
            )
        }
    )
    with pytest.raises(OwnerAuthorizationError, match="query_model_id"):
        validate_effective_runtime_config(bad_cfg_model, expected_device="cuda")

    bad_cfg_web = good_cfg.model_copy(
        update={
            "answer": good_cfg.answer.model_copy(
                update={"web_evidence_strategy": "summary"}
            )
        }
    )
    with pytest.raises(OwnerAuthorizationError, match="web_evidence_strategy"):
        validate_effective_runtime_config(bad_cfg_web, expected_device="cuda")

    bad_cfg_cache = good_cfg.model_copy(
        update={
            "cache": good_cfg.cache.model_copy(update={"query_cache_enabled": False})
        }
    )
    with pytest.raises(OwnerAuthorizationError, match="query_cache_enabled"):
        validate_effective_runtime_config(bad_cfg_cache, expected_device="cuda")

    bad_cfg_repr = good_cfg.model_copy(
        update={
            "part_i": good_cfg.part_i.model_copy(
                update={"representation_version": "representation-v1"}
            )
        }
    )
    with pytest.raises(OwnerAuthorizationError, match="representation_version"):
        validate_effective_runtime_config(bad_cfg_repr, expected_device="cuda")

    # Materially altered manifest fields still fail closed
    bad_model = dataclasses.replace(
        manifest,
        model_config_spec={
            **manifest.model_config_spec,
            "query_model_id": "deepseek-chat",
        },
    )
    with pytest.raises(OwnerAuthorizationError, match="model specification"):
        verify_manifest_and_authorization(
            manifest=bad_model,
            auth=live_auth,
            mode="live",
            expected_manifest_digest=digest,
        )

    bad_exec = dataclasses.replace(
        manifest,
        executable_hashes={
            **manifest.executable_hashes,
            "tests/stage12/wpb1_runner.py": "0" * 64,
        },
    )
    with pytest.raises(OwnerAuthorizationError, match="SHA-256 differs"):
        verify_manifest_and_authorization(
            manifest=bad_exec,
            auth=live_auth,
            mode="live",
            expected_manifest_digest=digest,
        )

    # Live shell entrypoint fails closed with exit code 2 without all external env vars
    shell_proc = subprocess.run(
        ["bash", str(REPO_ROOT / "scripts/stage12_wpb1_run.sh")],
        cwd=str(REPO_ROOT),
        env={
            "PATH": os.environ.get("PATH", ""),
            "ATLASRAG_WPB1_APPROVED": "1",
            "ATLASRAG_WPB1_ALLOW_PAID_DEEPSEEK": "1",
            "DEEPSEEK_API_KEY": "sk-dummy-missing-other-flags",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert shell_proc.returncode == 2
    assert "ATLASRAG_WPB1_APPROVAL_REFERENCE" in shell_proc.stderr


def test_wpb1_cross_invocation_subprocess_claim_rejection(
    tmp_path: Path,
) -> None:
    """F02: Separate subprocesses with distinct tmp dirs cannot reuse one-shot live claims."""
    shared_xdg = tmp_path / "durable_xdg_state"
    inv1_tmp = tmp_path / "invocation_1_tmp"
    inv2_tmp = tmp_path / "invocation_2_tmp"
    inv3_tmp = tmp_path / "invocation_3_tmp"
    for d in (inv1_tmp, inv2_tmp, inv3_tmp):
        d.mkdir(parents=True, exist_ok=True)

    manifest = build_frozen_manifest(qualified_commit=FAKE_COMMIT)
    digest = manifest.digest()
    auth = _valid_live_auth(
        qualified_commit=FAKE_COMMIT, expected_manifest_digest=digest
    )

    child_code = (
        "import os, sys; "
        "from pathlib import Path; "
        "from stage12.wpb1_runner import build_frozen_manifest, verify_manifest_and_authorization, claim_one_shot_execution, parse_live_execution_env; "
        "auth = parse_live_execution_env(os.environ); "
        "m = build_frozen_manifest(qualified_commit=auth.qualified_commit); "
        "eid, dig = verify_manifest_and_authorization(manifest=m, auth=auth, mode='live', expected_manifest_digest=auth.expected_manifest_digest); "
        "paths = claim_one_shot_execution(mode='live', claim_dir=None, execution_id=eid, manifest_digest=dig, qualified_commit=auth.qualified_commit, auth=auth, environ=os.environ); "
        "print('|'.join(str(p) for p in paths))"
    )
    base_env = {
        **os.environ,
        "PYTHONPATH": f"{REPO_ROOT / 'src'}:{REPO_ROOT / 'tests'}:{REPO_ROOT}",
        "XDG_STATE_HOME": str(shared_xdg),
        "ATLASRAG_WPB1_APPROVED": "1",
        "ATLASRAG_WPB1_ALLOW_PAID_DEEPSEEK": "1",
        "ATLASRAG_WPB1_APPROVAL_REFERENCE": auth.approval_reference,
        "ATLASRAG_WPB1_APPROVAL_PROVENANCE": auth.approval_provenance,
        "ATLASRAG_WPB1_QUALIFIED_COMMIT": FAKE_COMMIT,
        "ATLASRAG_WPB1_EXPECTED_MANIFEST_DIGEST": digest,
        "ATLASRAG_WPB1_OFFLINE_QUALIFICATION_ID": auth.offline_qualification_evidence_id,
        "ATLASRAG_WPB1_PRICING_CONFIRMED_AT": auth.pricing_confirmed_at_utc,
        "DEEPSEEK_API_KEY": auth.api_key,
    }

    # Subprocess 1: succeeds and persists claim outside inv1_tmp
    p1 = subprocess.run(
        [sys.executable, "-c", child_code],
        cwd=str(inv1_tmp),
        env={**base_env, "TMPDIR": str(inv1_tmp)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert p1.returncode == 0, f"stdout={p1.stdout}\nstderr={p1.stderr}"
    claimed_files = [Path(s) for s in p1.stdout.strip().split("|")]
    assert len(claimed_files) == 4
    live_dir = default_live_claim_dir({"XDG_STATE_HOME": str(shared_xdg)})
    assert stat.S_IMODE(live_dir.stat().st_mode) == 0o700
    for cf in claimed_files:
        assert cf.parent == live_dir
        assert stat.S_IMODE(cf.stat().st_mode) == 0o600
        assert str(inv1_tmp) not in str(cf)

    # Subprocess 2: different TMPDIR & cwd, SAME authorization -> REJECTED
    p2 = subprocess.run(
        [sys.executable, "-c", child_code],
        cwd=str(inv2_tmp),
        env={**base_env, "TMPDIR": str(inv2_tmp)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert p2.returncode != 0
    assert "Duplicate/repeat WP-B1 execution blocked" in (p2.stderr + p2.stdout)

    # New commit + new manifest digest must NOT implicitly renew the consumed Owner approval ref
    new_commit = "1" * 40
    new_manifest = build_frozen_manifest(qualified_commit=new_commit)
    new_digest = new_manifest.digest()
    with pytest.raises(OwnerAuthorizationError, match="Duplicate/repeat"):
        claim_one_shot_execution(
            mode="live",
            claim_dir=None,
            execution_id=f"wpb1-{new_commit[:12]}-{new_digest[:12]}",
            manifest_digest=new_digest,
            qualified_commit=new_commit,
            auth=dataclasses.replace(
                auth,
                qualified_commit=new_commit,
                expected_manifest_digest=new_digest,
            ),
            environ={"XDG_STATE_HOME": str(shared_xdg)},
        )

    # Mock claim store cannot be mixed with live claim store
    mock_dir = tmp_path / "isolated_mock_claims"
    claim_one_shot_execution(
        mode="mock",
        claim_dir=mock_dir,
        execution_id="wpb1-mock-1",
        manifest_digest=digest,
        qualified_commit=FAKE_COMMIT,
        auth=_valid_mock_auth(),
    )
    with pytest.raises(OwnerAuthorizationError, match="namespace isolation"):
        claim_one_shot_execution(
            mode="live",
            claim_dir=mock_dir,
            execution_id="wpb1-live-mix",
            manifest_digest="e" * 64,
            qualified_commit=FAKE_COMMIT,
            auth=dataclasses.replace(
                auth, approval_reference="OWNER-MIX-CHECK-20261201"
            ),
        )


def _rewrite_payload(
    query: str = "helios port", model: str = "deepseek-flash"
) -> bytes:
    return json.dumps(
        {
            "model": model,
            "temperature": 0.0,
            "max_tokens": 256,
            "thinking": {"type": "disabled"},
            "messages": [
                {
                    "role": "system",
                    "content": "Return JSON with key retrieval_query.",
                },
                {"role": "user", "content": json.dumps({"query": query})},
            ],
        }
    ).encode("utf-8")


@pytest.mark.asyncio
async def test_wpb1_journal_interrupted_admission_missing_settlement(
    tmp_path: Path,
) -> None:
    """F03: Crash after LLM_ADMISSION leaves unresolved admission with UNKNOWN_POTENTIAL_COST."""
    journal = DurableAcceptanceJournal(
        run_dir=tmp_path / "durable_run_crash",
        execution_id="wpb1-crash-test",
        manifest_digest="a" * 64,
        mode="mock",
    )

    class _CrashAfterAdmission(BaseException):
        pass

    def _crash_hook(attempt_id: int, admission_uuid: str) -> None:
        raise _CrashAfterAdmission(
            f"simulated SIGKILL on {attempt_id}:{admission_uuid}"
        )

    wire_calls = 0

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"retrieval_query":"x"}'}}],
                "usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 20,
                    "total_tokens": 120,
                    "prompt_cache_hit_tokens": 0,
                },
            },
        )

    guard = GuardedDeepSeekTransport(
        httpx.MockTransport(_handler),
        BudgetGuardConfig(),
        armed=True,
        journal=journal,
        require_active_submission=True,
        strict_purpose_enforcement=True,
        post_admission_crash_hook=_crash_hook,
    )
    guard.begin_submission("Sub-1")

    req = httpx.Request(
        "POST",
        "https://api.deepseek.com/v1/chat/completions",
        content=_rewrite_payload(),
    )
    with pytest.raises(_CrashAfterAdmission):
        async with httpx.AsyncClient(transport=guard) as client:
            await client.send(req)

    # Independently reconcile from durable journal file ONLY (new process view)
    reconciled = reconcile_journal(journal.journal_path)
    assert reconciled["admitted_attempts"] == 1
    assert reconciled["settled_attempts"] == 0
    assert len(reconciled["unresolved_admissions"]) == 1
    unresolved = reconciled["unresolved_admissions"][0]
    assert unresolved["status"] == "UNRESOLVED_ADMISSION"
    assert unresolved["billing_uncertainty"] == "UNKNOWN_POTENTIAL_COST"
    assert unresolved["estimated_cost_usd"] is None
    assert unresolved["submission_id"] == "Sub-1"
    assert unresolved["request_purpose"] == "QUERY_REWRITE"
    assert reconciled["has_unknown_potential_cost"] is True
    assert reconciled["estimated_cost_status"] == "UNKNOWN_POTENTIAL_COST"


@pytest.mark.asyncio
async def test_wpb1_journal_settled_then_unknown_cost_and_cross_process_recovery(
    tmp_path: Path,
) -> None:
    """F03: Settled + USAGE_UNKNOWN preserved across processes; unknown != confirmed $0."""
    run_dir = tmp_path / "durable_run_settled_fail"
    journal = DurableAcceptanceJournal(
        run_dir=run_dir,
        execution_id="wpb1-settle-unknown",
        manifest_digest="b" * 64,
        mode="mock",
    )
    call_idx = 0

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": '{"retrieval_query":"ok"}'}}],
                    "usage": {
                        "prompt_tokens": 1000,
                        "completion_tokens": 100,
                        "total_tokens": 1100,
                        "prompt_cache_hit_tokens": 0,
                    },
                },
            )
        return httpx.Response(500, json={"error": "upstream failure"})

    guard = GuardedDeepSeekTransport(
        httpx.MockTransport(_handler),
        BudgetGuardConfig(),
        armed=True,
        journal=journal,
        require_active_submission=True,
        strict_purpose_enforcement=True,
    )
    guard.begin_submission("Sub-1")
    req = httpx.Request(
        "POST",
        "https://api.deepseek.com/v1/chat/completions",
        content=_rewrite_payload(),
    )
    async with httpx.AsyncClient(transport=guard) as client:
        resp1 = await client.send(req)
        assert resp1.status_code == 200
        with pytest.raises(BudgetGuardBlockedError) as exc_info:
            await client.send(req)
    assert exc_info.value.usage_status == "USAGE_UNKNOWN"

    snap = guard.snapshot()
    assert snap.has_unknown_potential_cost is True
    assert snap.entries[1].billing_uncertainty == "UNKNOWN_POTENTIAL_COST"
    assert snap.entries[1].estimated_cost_usd is None
    journal.write_report()

    # Simulate partial trailing crash write, then inspect in a separate Python subprocess
    with journal.journal_path.open("ab") as fh:
        fh.write(b'{"seq":999,"truncated":')
        fh.flush()
        os.fsync(fh.fileno())

    probe_proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import json, sys; from pathlib import Path; "
                "from stage12.wpb_journal import reconcile_journal; "
                "print(json.dumps(reconcile_journal(Path(sys.argv[1]))))"
            ),
            str(journal.journal_path),
        ],
        env={
            **os.environ,
            "PYTHONPATH": f"{REPO_ROOT / 'src'}:{REPO_ROOT / 'tests'}:{REPO_ROOT}",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    recovered = json.loads(probe_proc.stdout)
    assert recovered["admitted_attempts"] == 2
    assert recovered["settled_attempts"] == 2
    assert recovered["unresolved_admissions"] == []
    assert recovered["has_unknown_potential_cost"] is True
    assert recovered["estimated_cost_status"] == "UNKNOWN_POTENTIAL_COST"
    assert recovered["corrupt_tail_lines"] == ["line_5:truncated_or_invalid_json"]


@pytest.mark.asyncio
async def test_wpb1_journal_out_of_scenario_and_unauthorized_purpose_halt(
    tmp_path: Path,
) -> None:
    """F03: Out-of-scenario, summary, and thinking-enabled attempts fail closed and halt."""
    journal = DurableAcceptanceJournal(
        run_dir=tmp_path / "durable_out_of_scenario",
        execution_id="wpb1-oos",
        manifest_digest="c" * 64,
        mode="mock",
    )
    wire_calls = 0

    def _handler(_req: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(200, json={})

    guard = GuardedDeepSeekTransport(
        httpx.MockTransport(_handler),
        BudgetGuardConfig(),
        armed=True,
        journal=journal,
        require_active_submission=True,
        strict_purpose_enforcement=True,
    )

    # 1. Out-of-scenario call (no begin_submission active) -> blocks and halts guard!
    async with httpx.AsyncClient(transport=guard) as client:
        with pytest.raises(BudgetGuardBlockedError) as exc1:
            await client.send(
                httpx.Request(
                    "POST",
                    "https://api.deepseek.com/v1/chat/completions",
                    content=_rewrite_payload(),
                )
            )
    assert exc1.value.reason == "OUT_OF_SCENARIO_ATTEMPT"
    assert wire_calls == 0
    assert guard.snapshot().halted is True

    # Even binding a submission afterwards stays permanently halted
    guard.begin_submission("Sub-1")
    async with httpx.AsyncClient(transport=guard) as client:
        with pytest.raises(BudgetGuardBlockedError) as exc2:
            await client.send(
                httpx.Request(
                    "POST",
                    "https://api.deepseek.com/v1/chat/completions",
                    content=_rewrite_payload(),
                )
            )
    assert "GUARD_ALREADY_HALTED" in exc2.value.reason
    assert wire_calls == 0

    # 2. Separate guard: summary call with DeepSeekSummaryProvider payload is blocked & halted
    summary_guard = GuardedDeepSeekTransport(
        httpx.MockTransport(_handler),
        BudgetGuardConfig(),
        armed=True,
        journal=journal,
        require_active_submission=True,
        strict_purpose_enforcement=True,
    )
    summary_guard.begin_submission("Sub-6")
    summary_client = httpx.AsyncClient(transport=summary_guard)
    summary_provider = DeepSeekSummaryProvider(
        model_id="deepseek-flash",
        api_key=SecretStr("sk-mock-001"),
        client=summary_client,
    )
    with pytest.raises(BudgetGuardBlockedError) as exc3:
        await summary_provider.summarize(query="RFC 6585", sources=())
    await summary_client.aclose()
    assert exc3.value.reason == "UNAPPROVED_REQUEST_PURPOSE"
    assert summary_guard.snapshot().halted is True
    assert wire_calls == 0


@pytest.mark.asyncio
async def test_wpb1_journal_settlement_persistence_failure_halts_permanently_and_blocks_pass(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """F03-R1: Settlement persistence error halts before lock release & blocks queued/retry/PASS."""
    # Part A: Queued concurrent request + subsequent request + reconciliation PASS gate
    journal = DurableAcceptanceJournal(
        run_dir=tmp_path / "settlement_fail_run",
        execution_id="wpb1-settle-fail",
        manifest_digest="f" * 64,
        mode="mock",
    )
    journal.record_run_started(
        qualified_commit=FAKE_COMMIT,
        claim_files=(),
        approval_reference=MOCK_SYNTHETIC_APPROVAL_REFERENCE,
        approval_provenance=MOCK_SYNTHETIC_APPROVAL_PROVENANCE,
        offline_qualification_evidence_id=MOCK_SYNTHETIC_QUALIFICATION_ID,
    )
    journal.record_scenario_started(
        submission_id="Sub-1",
        session_id="web_s1",
        session_label="Session A",
        expected_cache="MISS",
    )

    in_flight_entered = asyncio.Event()
    release_first = asyncio.Event()
    wire_calls = 0

    class _PausingValidTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal wire_calls
            wire_calls += 1
            in_flight_entered.set()
            await release_first.wait()
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": '{"retrieval_query":"helios telemetry"}'
                            }
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 300,
                        "completion_tokens": 45,
                        "total_tokens": 345,
                        "prompt_cache_hit_tokens": 0,
                    },
                },
                request=request,
            )

    def _fail_settlement(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise OSError("simulated disk write error on settlement")

    monkeypatch.setattr(journal, "record_llm_settlement", _fail_settlement)

    guard = GuardedDeepSeekTransport(
        _PausingValidTransport(),
        BudgetGuardConfig(),
        armed=True,
        journal=journal,
        require_active_submission=True,
        strict_purpose_enforcement=True,
    )
    guard.begin_submission("Sub-1")

    req1 = httpx.Request(
        "POST",
        "https://api.deepseek.com/v1/chat/completions",
        content=_rewrite_payload("first"),
    )
    req2 = httpx.Request(
        "POST",
        "https://api.deepseek.com/v1/chat/completions",
        content=_rewrite_payload("queued second"),
    )
    req3 = httpx.Request(
        "POST",
        "https://api.deepseek.com/v1/chat/completions",
        content=_rewrite_payload("third after halt"),
    )

    async with httpx.AsyncClient(transport=guard) as client:
        t1 = asyncio.create_task(client.send(req1))
        await in_flight_entered.wait()
        # Queue req2 on guard._lock while req1 is in-flight
        t2 = asyncio.create_task(client.send(req2))
        await asyncio.sleep(0)
        release_first.set()
        res1, res2 = await asyncio.gather(t1, t2, return_exceptions=True)

        # Follow-up req3 after settlement failure must also be blocked pre-send
        with pytest.raises(BudgetGuardBlockedError) as exc3:
            await client.send(req3)

    assert isinstance(res1, BudgetGuardBlockedError)
    assert res1.reason == "SETTLEMENT_JOURNAL_PERSIST_FAILED:OSError"
    assert isinstance(res2, BudgetGuardBlockedError)
    assert (
        res2.reason == "GUARD_ALREADY_HALTED:SETTLEMENT_JOURNAL_PERSIST_FAILED:OSError"
    )
    assert (
        exc3.value.reason
        == "GUARD_ALREADY_HALTED:SETTLEMENT_JOURNAL_PERSIST_FAILED:OSError"
    )
    assert wire_calls == 1

    # Preserves trustworthy in-memory usage while distinguishing unresolved durable accounting
    snap = guard.snapshot()
    assert snap.halted is True
    assert snap.halt_reason == "SETTLEMENT_JOURNAL_PERSIST_FAILED:OSError"
    assert snap.admitted_attempts == 1
    assert snap.blocked_attempts == 2
    assert snap.total_tokens == 345
    assert Decimal(snap.estimated_cost_usd) > Decimal("0")
    assert snap.durable_settlement_failed is True
    assert snap.has_unresolved_durable_accounting is True
    snap_dict = snap.to_redacted_dict()
    assert snap_dict["estimated_cost_status"] == "UNRESOLVED_DURABLE_SETTLEMENT"
    assert snap.entries[0].prompt_tokens == 300
    assert snap.entries[0].completion_tokens == 45
    assert snap.entries[0].billing_uncertainty == "UNRESOLVED_DURABLE_SETTLEMENT"
    assert snap.entries[0].durable_settlement_status == "UNRESOLVED_DURABLE_SETTLEMENT"

    # Durable journal retains original LLM_ADMISSION without duplicate/invented settlements
    raw_events = [
        json.loads(line)
        for line in journal.journal_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [e["event_type"] for e in raw_events].count("LLM_ADMISSION") == 1
    assert [e["event_type"] for e in raw_events].count("LLM_SETTLEMENT") == 0
    reconciled = reconcile_journal(journal.journal_path)
    assert reconciled["admitted_attempts"] == 1
    assert reconciled["settled_attempts"] == 0
    assert len(reconciled["unresolved_admissions"]) == 1
    assert reconciled["unresolved_admissions"][0]["status"] == "UNRESOLVED_ADMISSION"
    assert reconciled["has_unknown_potential_cost"] is True
    assert reconciled["estimated_cost_status"] == "UNKNOWN_POTENTIAL_COST"

    # Execution CANNOT be classified as PASS under verify_final_journal_for_pass
    with pytest.raises(JournalPersistenceError, match="unresolved_admissions"):
        verify_final_journal_for_pass(
            journal.journal_path,
            guard_snapshot=snap_dict,
            expected_submission_ids=tuple(
                sub.submission_id for sub in WPB_LOCAL_FIRST_SUBMISSIONS
            ),
        )

    # Part B: Real provider retry boundary does NOT retry after settlement failure
    provider_journal = DurableAcceptanceJournal(
        run_dir=tmp_path / "provider_retry_check",
        execution_id="wpb1-provider-retry-check",
        manifest_digest="e" * 64,
        mode="mock",
    )
    provider_wire_calls = 0

    def _valid_rewrite_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal provider_wire_calls
        provider_wire_calls += 1
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"retrieval_query":"helios"}'}}],
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 15,
                    "total_tokens": 135,
                    "prompt_cache_hit_tokens": 0,
                },
            },
        )

    monkeypatch.setattr(provider_journal, "record_llm_settlement", _fail_settlement)
    provider_guard = GuardedDeepSeekTransport(
        httpx.MockTransport(_valid_rewrite_handler),
        BudgetGuardConfig(),
        armed=True,
        journal=provider_journal,
        require_active_submission=True,
        strict_purpose_enforcement=True,
    )
    provider_guard.begin_submission("Sub-1")
    async with httpx.AsyncClient(transport=provider_guard) as provider_http:
        rewriter = DeepSeekQueryRewriteProvider(
            model_id="deepseek-flash",
            api_key=SecretStr("sk-mock-001"),
            client=provider_http,
            max_retries=2,
        )
        with pytest.raises(BudgetGuardBlockedError) as p_exc:
            await rewriter.rewrite(
                "helios",
                now="2026-12-01T10:00:00Z",
                timezone_name="UTC",
            )
    assert p_exc.value.reason == "SETTLEMENT_JOURNAL_PERSIST_FAILED:OSError"
    assert provider_wire_calls == 1
    assert provider_guard.snapshot().halted is True


@pytest.mark.asyncio
async def test_wpb1_production_build_default_business_cannot_bypass_guard(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """F04: Actual build_default_business wiring routes rewrite + generation through guard."""
    now = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    fp = canonical_sha256({"pipeline": "wpb1-prod-test"})
    doc_id = derive_document_id("01_helios_overview.md")
    c_hash = canonical_sha256({"seed": "wpb1-prod-path"})
    rev_id = derive_revision_id(doc_id, c_hash, fp)

    parent_text = (
        "Helios Gateway uses gRPC telemetry port 9443 and Maintenance Sunday 02:00 UTC."
    )
    element = build_element(
        document_id=doc_id,
        revision_id=rev_id,
        element_type=ElementType.PARAGRAPH,
        order=0,
        content=parent_text,
    )
    envelope = replace_document_parse_metadata_slot(
        empty_document_parse_metadata_envelope(),
        slot_name="current",
        slot=build_document_parse_metadata_slot(
            {  # type: ignore[arg-type]
                "schema_version": 1,
                "document_id": doc_id,
                "revision_id": rev_id,
                "source": {
                    "relative_source_path": "01_helios_overview.md",
                    "file_name": "01_helios_overview.md",
                    "source_type": SourceType.MD.value,
                },
                "metadata": DocumentMetadata(),
                "parse_info": ParseInfo(
                    outcome=ParseOutcome.SUCCESS,
                    reliability=ParseReliability.RELIABLE,
                    parser_name="test-parser",
                    parser_version="1",
                ),
                "elements": (element,),
            }
        ),
    )
    stored_doc = StoredDocument(
        document_id=doc_id,
        file_name="01_helios_overview.md",
        relative_source_path="01_helios_overview.md",
        source_type=SourceType.MD,
        observed_content_hash=c_hash,
        current_revision_id=rev_id,
        current_content_hash=c_hash,
        current_pipeline_fingerprint=fp,
        ingestion_status=IngestionStatus.READY,
        parse_metadata=serialize_document_parse_metadata_envelope(envelope),  # type: ignore[arg-type]
        created_at=now,
        updated_at=now,
    )
    span = ElementSpan(
        element_id=element.element_id,
        element_order=0,
        char_start=0,
        char_end=max(1, len(parent_text)),
    )
    parent_rec = build_canonical_chunk(
        document_id=doc_id,
        revision_id=rev_id,
        chunk_type=ChunkType.TEXT_PARENT,
        retrieval_role=RetrievalRole.CONTEXT_ONLY,
        chunking_strategy=ChunkingStrategy.STRUCTURE,
        raw_content=parent_text,
        parent_id=None,
        order=0,
        section_path=("Telemetry & Ports",),
        provenance=TextParentProvenance(source_spans=(span,)),
    )
    parent_stored = map_chunk_to_stored(
        parent_rec,
        chunker_behavior_version=DEFAULT_CHUNKER_BEHAVIOR_VERSION,
        profile_fingerprint=PINNED_DEFAULT_CHUNKING_PROFILE_FINGERPRINT,
        created_at=now,
    )
    parent_domain = map_chunk_from_stored(parent_stored)
    child_rec = build_canonical_chunk(
        document_id=doc_id,
        revision_id=rev_id,
        chunk_type=ChunkType.TEXT_CHILD,
        retrieval_role=RetrievalRole.RETRIEVABLE,
        chunking_strategy=ChunkingStrategy.RECURSIVE,
        raw_content=parent_domain.raw_content,
        parent_id=parent_stored.chunk_id,
        order=1,
        section_path=parent_domain.section_path,
        provenance=TextChildProvenance(
            source_spans=(span,),
            parent_char_start=0,
            parent_char_end=len(parent_domain.raw_content),
        ),
    )
    child_stored = map_chunk_to_stored(
        child_rec,
        chunker_behavior_version=DEFAULT_CHUNKER_BEHAVIOR_VERSION,
        profile_fingerprint=PINNED_DEFAULT_CHUNKING_PROFILE_FINGERPRINT,
        created_at=now,
    )
    chunks_by_id: dict[str, StoredChunk] = {
        parent_stored.chunk_id: parent_stored,
        child_stored.chunk_id: child_stored,
    }

    class _DocsRepo:
        async def list(self) -> tuple[StoredDocument, ...]:
            return (stored_doc,)

        async def get_by_id(self, requested_id: str) -> StoredDocument | None:
            return stored_doc if requested_id == doc_id else None

    class _ChunksRepo:
        async def list_by_ids(self, ids: Any) -> tuple[StoredChunk, ...]:
            return tuple(chunks_by_id[i] for i in ids if i in chunks_by_id)

        async def get_by_id(self, chunk_id: str) -> StoredChunk | None:
            return chunks_by_id.get(chunk_id)

        async def get_canonical_context_header(
            self, d_id: str, r_id: str, chunk_id: str
        ) -> CanonicalChunkHeader | None:
            sc = chunks_by_id.get(chunk_id)
            if sc is None or d_id != doc_id or r_id != rev_id:
                return None
            return CanonicalChunkHeader(
                chunk_id=sc.chunk_id,
                document_id=sc.document_id,
                revision_id=sc.revision_id,
                chunk_type=sc.chunk_type,
                parent_id=sc.parent_id,
                section_path=sc.section_path,
                source_anchor=sc.source_anchor,
                sheet_name=sc.sheet_name,
            )

    class _MetaRepo:
        async def get(self) -> RuntimeMetadata:
            return RuntimeMetadata(query_cache_invalidation_required=False)

    class _FakeUow:
        documents = _DocsRepo()
        chunks = _ChunksRepo()
        runtime_metadata = _MetaRepo()

        async def __aenter__(self) -> _FakeUow:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

    monkeypatch.setattr(
        production_module, "PostgresUnitOfWork", lambda pool: _FakeUow()
    )

    child_hit = MilvusSearchHit(
        chunk_id=child_stored.chunk_id,
        document_id=doc_id,
        revision_id=rev_id,
        chunk_type=RetrievalChunkType.TEXT_CHILD,
        parent_id=parent_stored.chunk_id,
        content=child_stored.content,
        score=0.98,
    )

    class _MilvusStub:
        embedding_dimension = QWEN_DIMENSION
        analyzer = "standard"

        async def initialize(self) -> None:
            return None

        async def health(self) -> None:
            return None

        async def search_dense(
            self, _vec: object, *, filter_expression: str, limit: int
        ) -> tuple[MilvusSearchHit, ...]:
            return (child_hit,)

        async def search_bm25(
            self, _q: str, *, filter_expression: str, limit: int
        ) -> tuple[MilvusSearchHit, ...]:
            return (child_hit,)

    class _EmbStub:
        identity = EmbeddingModelIdentity(
            model_id=QWEN_MODEL_ID,
            model_revision=QWEN_REVISION,
            tokenizer_id=QWEN_MODEL_ID,
            tokenizer_revision=QWEN_REVISION,
            dimension=QWEN_DIMENSION,
            device="cuda",
        )

        async def embed_query(self, _query: str) -> tuple[float, ...]:
            return (1.0,) * QWEN_DIMENSION

    class _RerankStub:
        identity = RerankerModelIdentity(
            model_id=BGE_RERANKER_MODEL_ID,
            model_revision=BGE_RERANKER_REVISION,
            tokenizer_id=BGE_RERANKER_MODEL_ID,
            tokenizer_revision=BGE_RERANKER_REVISION,
            device="cuda",
            dtype="float16",
            max_input_tokens=8192,
        )

        async def score(
            self, _query: str, passages: tuple[str, ...]
        ) -> tuple[float, ...]:
            return tuple(0.95 for _ in passages)

    class _MinerUStub:
        async def parse(self, source: object, context: object) -> object:
            raise AssertionError

    class _MiniRawRedis:
        def __init__(self) -> None:
            self.values: dict[str, str] = {}

        async def get(self, key: str) -> str | None:
            return self.values.get(key)

        async def set(self, key: str, value: str, ex: int | None = None) -> bool:
            del ex
            self.values[key] = value
            return True

        async def ping(self) -> bool:
            return True

        async def eval(self, _script: str, numkeys: int, *args: Any) -> Any:
            if numkeys == 1:
                fence_key, candidate = str(args[0]), str(args[1])
                return self.values.setdefault(fence_key, candidate)
            if numkeys == 2 and len(args) == 2:
                key, fence_key = str(args[0]), str(args[1])
                return [self.values.get(fence_key), self.values.get(key)]
            if numkeys == 2 and len(args) >= 4:
                key, fence_key, expected_fence, payload = (
                    str(args[0]),
                    str(args[1]),
                    str(args[2]),
                    str(args[3]),
                )
                if self.values.get(fence_key) != expected_fence:
                    return 0
                self.values[key] = payload
                return 1
            return None

        async def aclose(self) -> None:
            return None

    wire_payloads: list[dict[str, Any]] = []

    def _deepseek_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        wire_payloads.append(body)
        assert body["model"] == "deepseek-flash"
        assert body["thinking"] == {"type": "disabled"}
        user_msg = body["messages"][-1]["content"]
        if "UNTRUSTED_EVIDENCE_DATA_JSON" in user_msg:
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "answer_text": "Port 9443; Sunday 02:00 UTC [L1].",
                                        "used_citation_ids": ["L1"],
                                    }
                                )
                            }
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 180,
                        "completion_tokens": 25,
                        "total_tokens": 205,
                        "prompt_cache_hit_tokens": 0,
                    },
                },
            )
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"retrieval_query": "Helios telemetry port"}
                            )
                        }
                    }
                ],
                "usage": {
                    "prompt_tokens": 90,
                    "completion_tokens": 12,
                    "total_tokens": 102,
                    "prompt_cache_hit_tokens": 0,
                },
            },
        )

    journal = DurableAcceptanceJournal(
        run_dir=tmp_path / "prod_path_journal",
        execution_id="wpb1-prod-injection",
        manifest_digest="d" * 64,
        mode="mock",
    )
    guard = GuardedDeepSeekTransport(
        httpx.MockTransport(_deepseek_handler),
        BudgetGuardConfig(),
        armed=False,
        journal=journal,
        require_active_submission=True,
        strict_purpose_enforcement=True,
    )
    deepseek_client = httpx.AsyncClient(
        transport=guard,
        follow_redirects=False,
        trust_env=False,
    )
    web_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(500)),
        follow_redirects=False,
        trust_env=False,
    )
    shared = SharedResources(
        config=_sample_prod_config(tmp_path),
        ownership=object(),  # type: ignore[arg-type]
        pool=object(),  # type: ignore[arg-type]
        milvus=_MilvusStub(),  # type: ignore[arg-type]
        redis_provider=RedisCacheProvider(_MiniRawRedis()),  # type: ignore[arg-type]
        embedding=_EmbStub(),  # type: ignore[arg-type]
        reranker=_RerankStub(),  # type: ignore[arg-type]
        guard=object(),  # type: ignore[arg-type]
        guarded_mineru=_MinerUStub(),  # type: ignore[arg-type]
        knowledge_directory=tmp_path,
        deepseek_http=deepseek_client,
        web_http=web_client,
    )
    bundle = await production_module.build_default_business(shared)
    try:
        # While disarmed, production bundle CANNOT bypass guard!
        with pytest.raises(BudgetGuardBlockedError) as disarmed_exc:
            await bundle.retrieval(
                UserTurnRequest(session_id="web_prod_test", query="Helios port?")
            )
        assert disarmed_exc.value.reason == "GUARD_DISARMED_PREPARATION"
        assert len(wire_payloads) == 0

        # When armed and scoped to Sub-1, BOTH rewrite and generation hit guard + journal!
        guard.arm()
        guard.begin_submission("Sub-1")
        try:
            resp = await bundle.retrieval(
                UserTurnRequest(session_id="web_prod_test", query="Helios port?")
            )
        finally:
            guard.end_submission("Sub-1")

        assert "9443" in resp.answer_text
        assert len(wire_payloads) == 2
        assert wire_payloads[0]["max_tokens"] == 256
        assert wire_payloads[1]["max_tokens"] == 1024
        snap = guard.snapshot()
        assert snap.admitted_attempts == 2
        assert [
            e.request_purpose for e in snap.entries if e.attempt_id is not None
        ] == [
            "QUERY_REWRITE",
            "ANSWER_GENERATION",
        ]
        reconciled = reconcile_journal(journal.journal_path)
        assert reconciled["admitted_attempts"] == 2
        assert reconciled["settled_attempts"] == 2
        assert reconciled["unresolved_admissions"] == []
    finally:
        await bundle.close()
        await deepseek_client.aclose()
        await web_client.aclose()


def test_wpb1_journal_midway_browser_failure_and_shutdown_failure_persistence(
    tmp_path: Path,
) -> None:
    """F03: Browser failure midway & shutdown failure still persist durable partial/failure report."""
    if os.environ.get("ATLASRAG_REQUIRE_BROWSER_E2E") != "1":
        pytest.importorskip("playwright.sync_api")

    run_dir = tmp_path / "durable_browser_failure_run"
    mirror_report = tmp_path / "mirror_failure_report.json"
    journal = DurableAcceptanceJournal(
        run_dir=run_dir,
        execution_id="wpb1-midway-fail",
        manifest_digest="e" * 64,
        mode="mock",
        mirror_report_path=mirror_report,
    )
    journal.record_run_started(
        qualified_commit=FAKE_COMMIT,
        claim_files=(),
        approval_reference=MOCK_SYNTHETIC_APPROVAL_REFERENCE,
        approval_provenance=MOCK_SYNTHETIC_APPROVAL_PROVENANCE,
        offline_qualification_evidence_id=MOCK_SYNTHETIC_QUALIFICATION_ID,
    )

    state_dir = tmp_path / "state"
    lock_file = tmp_path / "lock" / "runtime.lock"
    ipc_file = tmp_path / "ipc" / "guard_ipc.json"
    diag_file = tmp_path / "diag.json"
    shots_dir = tmp_path / "shots"
    ipc_token = secrets.token_hex(24)
    stop_err = "SimulatedShutdownError: server stop failed"

    try:
        with spawn_wpb1_server(
            mode="mock",
            state_dir=state_dir,
            lock_file=lock_file,
            ipc_file=ipc_file,
            ipc_token=ipc_token,
            diag_file=diag_file,
            port=_unused_port(),
            model_device="cpu",
            run_dir=run_dir,
            execution_id="wpb1-midway-fail",
            manifest_digest="e" * 64,
        ):
            base_url = json.loads(
                read_secure_local_file(server_discovery_path(state_dir))
            )["url"]
            ipc_port = int(json.loads(ipc_file.read_text(encoding="utf-8"))["port"])
            ipc = GuardIpcClient(port=ipc_port, token=ipc_token)
            ipc.call("arm_guard")
            with pytest.raises(RuntimeError, match="Injected fault after Sub-1"):
                execute_registered_submissions_in_chromium(
                    base_url=base_url,
                    ipc=ipc,
                    screenshot_dir=shots_dir,
                    journal=journal,
                    fail_after_submission_id="Sub-1",
                )
            # Cleanly stop mock subprocess while recording a simulated shutdown failure
            orig_lock = ownership_module.canonical_lock_path
            ownership_module.canonical_lock_path = lambda: lock_file
            try:
                cli_main(
                    ["stop", "--timeout", "10.0", "--state-dir", str(state_dir)],
                    environ={},
                )
            finally:
                ownership_module.canonical_lock_path = orig_lock
    finally:
        journal.record_run_finished(
            status="PARTIAL_FAILURE",
            error=stop_err,
            stop_receipt={"status": "SHUTDOWN_FAILED", "reason": stop_err},
        )

    assert mirror_report.exists()
    report = json.loads(mirror_report.read_text(encoding="utf-8"))
    assert report["run_finished"]["status"] == "PARTIAL_FAILURE"
    assert report["run_finished"]["error"] == stop_err
    assert report["run_finished"]["stop_receipt"]["status"] == "SHUTDOWN_FAILED"
    assert report["admitted_attempts"] == 2
    assert report["settled_attempts"] == 2
    assert report["unresolved_admissions"] == []
    assert len(report["scenarios"]) == 1
    assert report["scenarios"][0]["submission_id"] == "Sub-1"
    assert report["scenarios"][0]["assertions_passed"] is True
    assert report["scenarios"][0]["raw_sse_summary"]["final"]["cache_status"] == "MISS"


def test_wpb1_full_runner_mock_transport_chromium_8_submissions(tmp_path: Path) -> None:
    """Mock qualification of 8 submissions against MockTransport (fake retrieval) & Chromium."""
    if os.environ.get("ATLASRAG_REQUIRE_BROWSER_E2E") != "1":
        pytest.importorskip("playwright.sync_api")

    secret_marker = "sk-mock-secret-never-appear-in-evidence-777"
    manifest = build_frozen_manifest(qualified_commit=FAKE_COMMIT, model_device="cpu")
    mock_auth = _valid_mock_auth(qualified_commit=FAKE_COMMIT, api_key=secret_marker)
    exec_id, digest = verify_manifest_and_authorization(
        manifest=manifest,
        auth=mock_auth,
        mode="mock",
    )
    claim_one_shot_execution(
        mode="mock",
        claim_dir=tmp_path / "mock_claims",
        execution_id=exec_id,
        manifest_digest=digest,
        qualified_commit=FAKE_COMMIT,
        auth=mock_auth,
    )

    run_dir = tmp_path / "mock_run_journal"
    journal = DurableAcceptanceJournal(
        run_dir=run_dir,
        execution_id=exec_id,
        manifest_digest=digest,
        mode="mock",
        forbidden_secrets=(secret_marker,),
    )
    journal.set_report_context(qualification_kind="mock_browser_e2e")
    journal.record_run_started(
        qualified_commit=FAKE_COMMIT,
        claim_files=(),
        approval_reference=mock_auth.approval_reference,
        approval_provenance=mock_auth.approval_provenance,
        offline_qualification_evidence_id=mock_auth.offline_qualification_evidence_id,
    )

    state_dir = tmp_path / "state"
    lock_file = tmp_path / "lock" / "runtime.lock"
    ipc_file = tmp_path / "ipc" / "guard_ipc.json"
    diag_file = tmp_path / "diag.json"
    shots_dir = tmp_path / "screenshots"
    ipc_token = secrets.token_hex(24)

    with spawn_wpb1_server(
        mode="mock",
        state_dir=state_dir,
        lock_file=lock_file,
        ipc_file=ipc_file,
        ipc_token=ipc_token,
        diag_file=diag_file,
        port=_unused_port(),
        model_device="cpu",
        run_dir=run_dir,
        execution_id=exec_id,
        manifest_digest=digest,
    ) as proc:
        base_url = json.loads(read_secure_local_file(server_discovery_path(state_dir)))[
            "url"
        ]
        ipc_port = int(json.loads(ipc_file.read_text(encoding="utf-8"))["port"])
        ipc = GuardIpcClient(port=ipc_port, token=ipc_token)

        # Verify server starts disarmed before arming guard
        with httpx.Client(base_url=base_url, trust_env=False, timeout=10.0) as client:
            st = client.get("/api/v1/status").json()
            assert st["mode"] == "SERVING"
            assert st["ready"] is True

        ipc.call("arm_guard")
        pw_mod = importlib.import_module("playwright.sync_api")
        assert pw_mod is not None

        results = execute_registered_submissions_in_chromium(
            base_url=base_url,
            ipc=ipc,
            screenshot_dir=shots_dir,
            journal=journal,
        )

        # Stop cleanly via atlasrag stop --json
        orig_lock = ownership_module.canonical_lock_path
        ownership_module.canonical_lock_path = lambda: lock_file
        try:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(
                    [
                        "stop",
                        "--timeout",
                        "15.0",
                        "--state-dir",
                        str(state_dir),
                        "--json",
                    ],
                    environ={},
                )
            assert rc == EXIT_OK
            stop_receipt = json.loads(buf.getvalue())
            assert stop_receipt["status"] == "CLEAN_SHUTDOWN"
        finally:
            ownership_module.canonical_lock_path = orig_lock

        assert proc.wait(timeout=10.0) == EXIT_OK
        assert not server_discovery_path(state_dir).exists()
        assert not control_token_path(state_dir).exists()

    diag = json.loads(diag_file.read_text(encoding="utf-8"))
    guard_snap = diag["guard"]
    verify_final_journal_for_pass(
        journal.journal_path,
        guard_snapshot=guard_snap,
        expected_submission_ids=tuple(
            sub.submission_id for sub in WPB_LOCAL_FIRST_SUBMISSIONS
        ),
    )
    journal.record_run_finished(status="PASSED", stop_receipt=stop_receipt)
    report = json.loads(journal.report_path.read_text(encoding="utf-8"))
    assert results["acceptance_profile"] == WPB_LOCAL_FIRST_PROFILE_ID
    assert results["deferred_submissions"] == WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS
    assert len(results["submissions"]) == 7
    assert [sub["submission_id"] for sub in results["submissions"]] == [
        "Sub-1",
        "Sub-2",
        "Sub-3",
        "Sub-4",
        "Sub-5",
        "Sub-7",
        "Sub-8",
    ]
    assert all(sub["assertions_passed"] for sub in results["submissions"])
    assert guard_snap["admitted_attempts"] == 8
    assert guard_snap["usage_unknown"] is False
    assert guard_snap["halted"] is False
    assert diag["barrier_entered_count"] == 1
    assert diag["barrier_cancelled_count"] == 1
    assert len(list(shots_dir.glob("*.png"))) == 7
    assert report["qualification_kind"] == "mock_browser_e2e"
    assert report["admitted_attempts"] == 8
    assert report["settled_attempts"] == 8
    assert report["unresolved_admissions"] == []
    report_by_id = {sc["submission_id"]: sc for sc in report["scenarios"]}
    assert (
        report_by_id["Sub-1"]["canonical_local_citations"][0]["evidence_type"]
        == "TABLE"
    )
    assert (
        report_by_id["Sub-1"]["canonical_local_citations"][0]["source_anchor"][
            "heading"
        ]
        == "Telemetry & Ports"
    )
    assert (
        report_by_id["Sub-8"]["canonical_local_citations"][0]["file_name"]
        == "02_helios_cache_policy.md"
    )
    assert (
        report_by_id["Sub-8"]["canonical_local_citations"][0]["evidence_type"]
        == "TEXT_PARENT"
    )
    assert (
        report_by_id["Sub-8"]["canonical_local_citations"][0]["source_anchor"] is None
    )

    serialized_report = json.dumps({"results": results, "diag": diag, "report": report})
    assert secret_marker not in serialized_report
    assert "mock-runner-dummy-key" not in serialized_report


def test_wpb1_live_startup_diagnostics_serializes_pydantic_model_identities(
    tmp_path: Path,
) -> None:
    """Live startup diagnostics serialize actual Pydantic FrozenModel identities cleanly."""
    emb_identity = EmbeddingModelIdentity(
        model_id=QWEN_MODEL_ID,
        model_revision=QWEN_REVISION,
        tokenizer_id=QWEN_MODEL_ID,
        tokenizer_revision=QWEN_REVISION,
        dimension=QWEN_DIMENSION,
        device="cuda:0",
    )
    rerank_identity = RerankerModelIdentity(
        model_id=BGE_RERANKER_MODEL_ID,
        model_revision=BGE_RERANKER_REVISION,
        tokenizer_id=BGE_RERANKER_MODEL_ID,
        tokenizer_revision=BGE_RERANKER_REVISION,
        device="cuda:0",
        dtype="float16",
        max_input_tokens=8192,
    )

    class _FakeQwen:
        identity = emb_identity

    class _FakeBge:
        identity = rerank_identity

    class _FakeGuardedWrapper:
        def __init__(self, provider: Any) -> None:
            self._provider = provider

        @property
        def identity(self) -> Any:
            return self._provider.identity

    raw_diag = build_live_startup_diagnostics(
        embedding_provider=_FakeGuardedWrapper(_FakeQwen()),
        reranker_provider=_FakeGuardedWrapper(_FakeBge()),
        cuda_device_name="NVIDIA GeForce RTX 3070 Laptop GPU",
        torch_cuda_allocated_mib=1809.4321,
        torch_cuda_reserved_mib=2144.0,
        model_init_elapsed_seconds=8.12345,
    )

    encoded = json.dumps(raw_diag)
    decoded = json.loads(encoded)

    assert decoded["embedding_class"] == "_FakeQwen"
    assert decoded["reranker_class"] == "_FakeBge"
    assert decoded["embedding_identity"] == {
        "model_id": QWEN_MODEL_ID,
        "model_revision": QWEN_REVISION,
        "tokenizer_id": QWEN_MODEL_ID,
        "tokenizer_revision": QWEN_REVISION,
        "dimension": 1024,
        "device": "cuda:0",
    }
    assert decoded["reranker_identity"] == {
        "model_id": BGE_RERANKER_MODEL_ID,
        "model_revision": BGE_RERANKER_REVISION,
        "tokenizer_id": BGE_RERANKER_MODEL_ID,
        "tokenizer_revision": BGE_RERANKER_REVISION,
        "device": "cuda:0",
        "dtype": "float16",
        "max_input_tokens": 8192,
    }
    assert decoded["cuda_device_name"] == "NVIDIA GeForce RTX 3070 Laptop GPU"
    assert decoded["torch_cuda_allocated_mib"] == 1809.43
    assert decoded["torch_cuda_reserved_mib"] == 2144.0
    assert decoded["model_init_elapsed_seconds"] == 8.123

    # Verify rendered server child scripts use build_live_startup_diagnostics and enforce
    # strict deny-all isolation when offline_deny_deepseek=True vs live key+transport otherwise.
    deny_script = _render_server_child_script(
        mode="live",
        postgres_dsn="postgresql+psycopg://u:p@127.0.0.1:5432/db",
        knowledge_dir=tmp_path / "kb",
        redis_host="127.0.0.1",
        redis_port=6379,
        milvus_host="127.0.0.1",
        milvus_port=19530,
        searxng_url="http://127.0.0.1:8080",
        state_dir=tmp_path / "state",
        lock_file=tmp_path / "runtime.lock",
        ipc_file=tmp_path / "ipc.json",
        ipc_token="tok",
        diag_file=tmp_path / "diag.json",
        port=18000,
        api_key_env="DEEPSEEK_API_KEY",
        model_device="cuda",
        mock_http_port=None,
        offline_deny_deepseek=True,
    )
    compile(deny_script, "<wpb1-deny-script>", "exec")
    assert "build_live_startup_diagnostics(" in deny_script
    assert "serialize_production_observation(" in deny_script
    assert "dataclasses.asdict(raw_emb.identity)" not in deny_script
    assert "DenyAllDeepSeekTransport()" in deny_script

    live_script = _render_server_child_script(
        mode="live",
        postgres_dsn="postgresql+psycopg://u:p@127.0.0.1:5432/db",
        knowledge_dir=tmp_path / "kb",
        redis_host="127.0.0.1",
        redis_port=6379,
        milvus_host="127.0.0.1",
        milvus_port=19530,
        searxng_url="http://127.0.0.1:8080",
        state_dir=tmp_path / "state",
        lock_file=tmp_path / "runtime.lock",
        ipc_file=tmp_path / "ipc.json",
        ipc_token="tok",
        diag_file=tmp_path / "diag.json",
        port=18000,
        api_key_env="DEEPSEEK_API_KEY",
        model_device="cuda",
        mock_http_port=None,
        offline_deny_deepseek=False,
    )
    compile(live_script, "<wpb1-live-script>", "exec")
    assert "build_live_startup_diagnostics(" in live_script
    assert "serialize_production_observation(" in live_script
    assert "create_non_retrying_deepseek_transport(" in live_script
    assert "Missing live DEEPSEEK_API_KEY" in live_script

    with pytest.raises(ValueError, match="mode='live'"):
        with spawn_wpb1_server(
            mode="mock",
            state_dir=tmp_path / "m_state",
            lock_file=tmp_path / "m.lock",
            ipc_file=tmp_path / "m_ipc.json",
            ipc_token="tok",
            diag_file=tmp_path / "m_diag.json",
            port=18001,
            offline_deny_deepseek=True,
        ):
            pass

    with pytest.raises(ValueError, match="durable run_dir"):
        with spawn_wpb1_server(
            mode="live",
            state_dir=tmp_path / "l_state",
            lock_file=tmp_path / "l.lock",
            ipc_file=tmp_path / "l_ipc.json",
            ipc_token="tok",
            diag_file=tmp_path / "l_diag.json",
            port=18002,
            run_dir=tmp_path / "runs",
            offline_deny_deepseek=True,
        ):
            pass


def test_serialize_production_observation_preserves_diagnostic_fields() -> None:
    """TeeObserver serialization preserves candidates, selections, latency, attempt, and invocation."""
    obs = ProductionObservation(
        stage=ObservationStage.RERANKER,
        status="OK",
        candidates=(
            ObservedCandidate(
                identity="chunk-1",
                rank=1,
                score=0.4125,
                document_id="doc-1",
            ),
            ObservedCandidate(
                identity="chunk-2",
                rank=2,
                score=0.103,
                document_id="doc-1",
            ),
        ),
        selected_identities=("parent-1",),
        latency_ms=42.1239,
        degraded=False,
        invocation_id="trace-123",
        attempt_index=2,
    )
    serialized = serialize_production_observation(obs)
    assert serialized == {
        "invocation_id": "trace-123",
        "stage": "RERANKER",
        "status": "OK",
        "degraded": False,
        "attempt_index": 2,
        "latency_ms": 42.124,
        "selected_identities": ["parent-1"],
        "candidates": [
            {
                "identity": "chunk-1",
                "rank": 1,
                "score": 0.4125,
                "document_id": "doc-1",
            },
            {
                "identity": "chunk-2",
                "rank": 2,
                "score": 0.103,
                "document_id": "doc-1",
            },
        ],
    }
    encoded = json.dumps(serialized)
    assert json.loads(encoded) == serialized


def _new_journal(tmp_path: Path, name: str) -> DurableAcceptanceJournal:
    run_dir = tmp_path / name
    journal = DurableAcceptanceJournal(
        run_dir=run_dir,
        execution_id=f"exec-{name}",
        manifest_digest="a" * 64,
        mode="mock",
    )
    journal.record_run_started(
        qualified_commit=FAKE_COMMIT,
        claim_files=(),
        approval_reference=MOCK_SYNTHETIC_APPROVAL_REFERENCE,
        approval_provenance=MOCK_SYNTHETIC_APPROVAL_PROVENANCE,
        offline_qualification_evidence_id=MOCK_SYNTHETIC_QUALIFICATION_ID,
    )
    return journal


def _read_run_finished_event(journal_path: Path) -> dict[str, Any]:
    lines = [
        json.loads(line)
        for line in journal_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    run_finished_events = [ev for ev in lines if ev.get("event_type") == "RUN_FINISHED"]
    assert len(run_finished_events) == 1
    return dict(run_finished_events[0])


def test_d12_r03_failure_and_shutdown_receipt_consistency(tmp_path: Path) -> None:
    """D12-R03: All 5 failure/success classification and stop_receipt consistency cases."""
    clean_payload = {
        "status": "CLEAN_SHUTDOWN",
        "shutdown_ms": 14,
        "in_flight_drained": True,
    }

    # (a) Failure before any browser submission starts -> FAILED, no fake CLEAN_SHUTDOWN
    j_a = _new_journal(tmp_path, "case_a")
    state_a = tmp_path / "state_a"
    state_a.mkdir()
    status_a = finalize_wpb1_run_journal(
        journal=j_a,
        journal_path=j_a.journal_path,
        all_submissions_passed=False,
        stop_receipt=None,
        run_error="RuntimeError: precheck failed before submissions",
    )
    assert status_a == "FAILED"
    rep_a = json.loads(j_a.report_path.read_text(encoding="utf-8"))
    ev_a = _read_run_finished_event(j_a.journal_path)
    assert ev_a["status"] == "FAILED"
    assert ev_a["stop_receipt"] is None
    assert rep_a["run_finished"]["status"] == "FAILED"
    assert rep_a["run_finished"]["stop_receipt"] is None
    assert rep_a["stop_receipt"] is None

    # (b) Failure during first submission (assertions_passed=False) + CLEAN_SHUTDOWN -> FAILED
    j_b = _new_journal(tmp_path, "case_b")
    state_b = tmp_path / "state_b"
    state_b.mkdir()
    j_b.record_scenario_started(
        submission_id="sub1",
        session_id="sess-a",
        session_label="Session A",
        expected_cache="MISS",
    )
    j_b.record_scenario_completed(
        {"submission_id": "sub1", "assertions_passed": False, "error": "AMBIGUOUS"}
    )
    holder_b: dict[str, Any] = {}
    receipt_b = stop_wpb1_server_and_capture_receipt(
        run_cli_stop=lambda: (EXIT_OK, json.dumps(clean_payload), ""),
        wait_proc=lambda _timeout: EXIT_OK,
        state_dir=state_b,
        journal=j_b,
        stop_receipt_out=holder_b,
        raise_on_failure=True,
    )
    status_b = finalize_wpb1_run_journal(
        journal=j_b,
        journal_path=j_b.journal_path,
        all_submissions_passed=False,
        stop_receipt=holder_b,
        run_error="AssertionError: sub1 failed",
    )
    assert status_b == "FAILED"
    rep_b = json.loads(j_b.report_path.read_text(encoding="utf-8"))
    ev_b = _read_run_finished_event(j_b.journal_path)
    assert receipt_b == clean_payload
    assert ev_b["stop_receipt"] == clean_payload
    assert rep_b["run_finished"]["stop_receipt"] == clean_payload
    assert rep_b["stop_receipt"] == clean_payload
    assert ev_b["status"] == rep_b["run_finished"]["status"] == "FAILED"

    # (c) Failure after at least one passed submission -> PARTIAL_FAILURE + CLEAN_SHUTDOWN
    j_c = _new_journal(tmp_path, "case_c")
    state_c = tmp_path / "state_c"
    state_c.mkdir()
    j_c.record_scenario_started(
        submission_id="sub1",
        session_id="sess-a",
        session_label="Session A",
        expected_cache="MISS",
    )
    j_c.record_scenario_completed({"submission_id": "sub1", "assertions_passed": True})
    j_c.record_scenario_started(
        submission_id="sub2",
        session_id="sess-a",
        session_label="Session A",
        expected_cache="MISS",
    )
    j_c.record_scenario_completed(
        {"submission_id": "sub2", "assertions_passed": False, "error": "timeout"}
    )
    holder_c: dict[str, Any] = {}
    stop_wpb1_server_and_capture_receipt(
        run_cli_stop=lambda: (EXIT_OK, json.dumps(clean_payload), ""),
        wait_proc=lambda _timeout: EXIT_OK,
        state_dir=state_c,
        journal=j_c,
        stop_receipt_out=holder_c,
        raise_on_failure=True,
    )
    status_c = finalize_wpb1_run_journal(
        journal=j_c,
        journal_path=j_c.journal_path,
        all_submissions_passed=False,
        stop_receipt=holder_c,
        run_error="TimeoutError: sub2 failed",
    )
    assert status_c == "PARTIAL_FAILURE"
    rep_c = json.loads(j_c.report_path.read_text(encoding="utf-8"))
    ev_c = _read_run_finished_event(j_c.journal_path)
    assert ev_c["status"] == rep_c["run_finished"]["status"] == "PARTIAL_FAILURE"
    assert ev_c["stop_receipt"] == clean_payload
    assert rep_c["run_finished"]["stop_receipt"] == clean_payload
    assert rep_c["stop_receipt"] == clean_payload

    # (d) Browser execution failure followed by shutdown failure -> SHUTDOWN_FAILED everywhere
    j_d = _new_journal(tmp_path, "case_d")
    state_d = tmp_path / "state_d"
    state_d.mkdir()
    server_discovery_path(state_d).write_text("{}", encoding="utf-8")
    j_d.record_scenario_started(
        submission_id="sub1",
        session_id="sess-a",
        session_label="Session A",
        expected_cache="MISS",
    )
    j_d.record_scenario_completed(
        {"submission_id": "sub1", "assertions_passed": False, "error": "boom"}
    )
    holder_d: dict[str, Any] = {}
    with pytest.raises(AssertionError, match="stop failed"):
        stop_wpb1_server_and_capture_receipt(
            run_cli_stop=lambda: (1, json.dumps(clean_payload), "stop timed out"),
            wait_proc=lambda _timeout: 1,
            state_dir=state_d,
            journal=j_d,
            stop_receipt_out=holder_d,
            raise_on_failure=True,
        )
    status_d = finalize_wpb1_run_journal(
        journal=j_d,
        journal_path=j_d.journal_path,
        all_submissions_passed=False,
        stop_receipt=holder_d,
        run_error="AssertionError: browser + stop failed",
    )
    assert status_d == "FAILED"
    rep_d = json.loads(j_d.report_path.read_text(encoding="utf-8"))
    ev_d = _read_run_finished_event(j_d.journal_path)
    assert holder_d["status"] == "SHUTDOWN_FAILED"
    assert holder_d["reported_status"] == "CLEAN_SHUTDOWN"
    assert holder_d["rc_stop"] == 1
    assert ev_d["stop_receipt"] == holder_d
    assert rep_d["run_finished"]["stop_receipt"] == holder_d
    assert rep_d["stop_receipt"] == holder_d
    assert rep_d["stop_receipt"]["status"] != "CLEAN_SHUTDOWN"
    # Direct normalize_shutdown_receipt edge check for wait timeout even when rc_stop==0
    timeout_receipt = normalize_shutdown_receipt(
        rc_stop=0,
        out_stop=json.dumps(clean_payload),
        err_stop="",
        proc_wait_rc=None,
        proc_wait_error="TimeoutExpired: waiting for child",
    )
    assert timeout_receipt["status"] == "SHUTDOWN_FAILED"

    # (e) Normal 7-scenario local-first completion -> PASSED + consistent CLEAN_SHUTDOWN
    j_e = _new_journal(tmp_path, "case_e")
    state_e = tmp_path / "state_e"
    state_e.mkdir()
    for spec in WPB_LOCAL_FIRST_SUBMISSIONS:
        j_e.record_scenario_started(
            submission_id=spec.submission_id,
            session_id="sess-a",
            session_label=spec.session_label,
            expected_cache=spec.expected_cache,
        )
        j_e.record_scenario_completed(
            {"submission_id": spec.submission_id, "assertions_passed": True}
        )
    holder_e: dict[str, Any] = {}
    stop_wpb1_server_and_capture_receipt(
        run_cli_stop=lambda: (EXIT_OK, json.dumps(clean_payload), ""),
        wait_proc=lambda _timeout: EXIT_OK,
        state_dir=state_e,
        journal=j_e,
        stop_receipt_out=holder_e,
        raise_on_failure=True,
    )
    status_e = finalize_wpb1_run_journal(
        journal=j_e,
        journal_path=j_e.journal_path,
        all_submissions_passed=True,
        stop_receipt=holder_e,
        run_error=None,
    )
    assert status_e == "PASSED"
    assert (
        resolve_wpb1_run_status(j_e.journal_path, all_submissions_passed=True)
        == "PASSED"
    )
    rep_e = json.loads(j_e.report_path.read_text(encoding="utf-8"))
    ev_e = _read_run_finished_event(j_e.journal_path)
    assert ev_e["status"] == rep_e["run_finished"]["status"] == "PASSED"
    assert (
        ev_e["stop_receipt"]
        == rep_e["run_finished"]["stop_receipt"]
        == rep_e["stop_receipt"]
        == clean_payload
    )


def test_local_first_profile_manifest_and_no_unexpected_web_guards() -> None:
    """Local-first profile preserves 8-scenario contract while binding 7 local scenarios fail-closed."""
    assert len(WPB_REGISTERED_SUBMISSIONS) == 8
    assert [s.submission_id for s in WPB_REGISTERED_SUBMISSIONS] == [
        f"Sub-{i}" for i in range(1, 9)
    ]
    assert len(WPB_LOCAL_FIRST_SUBMISSIONS) == 7
    assert [s.submission_id for s in WPB_LOCAL_FIRST_SUBMISSIONS] == [
        "Sub-1",
        "Sub-2",
        "Sub-3",
        "Sub-4",
        "Sub-5",
        "Sub-7",
        "Sub-8",
    ]
    # Exact preservation of original Submission specs (no renumbering or edits)
    original_by_id = {s.submission_id: s for s in WPB_REGISTERED_SUBMISSIONS}
    for local_spec in WPB_LOCAL_FIRST_SUBMISSIONS:
        assert local_spec == original_by_id[local_spec.submission_id]

    manifest = build_frozen_manifest(qualified_commit=FAKE_COMMIT)
    digest = manifest.digest()
    live_auth = _valid_live_auth(
        qualified_commit=FAKE_COMMIT,
        expected_manifest_digest=digest,
    )
    verify_manifest_and_authorization(
        manifest=manifest,
        auth=live_auth,
        mode="live",
        expected_manifest_digest=digest,
    )

    bad_profile = dataclasses.replace(manifest, acceptance_profile="legacy-8")
    with pytest.raises(OwnerAuthorizationError, match="acceptance_profile"):
        verify_manifest_and_authorization(
            manifest=bad_profile,
            auth=live_auth,
            mode="live",
            expected_manifest_digest=bad_profile.digest(),
        )

    bad_deferred = dataclasses.replace(manifest, deferred_submissions={})
    with pytest.raises(OwnerAuthorizationError, match="deferred_submissions"):
        verify_manifest_and_authorization(
            manifest=bad_deferred,
            auth=live_auth,
            mode="live",
            expected_manifest_digest=bad_deferred.digest(),
        )

    # Unexpected Web invocation / routing / citation must be rejected in local-first acceptance
    assert_no_unexpected_web_invocation(
        {
            "submission_id": "Sub-1",
            "trace_id": "trace-ok",
            "web_citations": [],
            "canonical_web_citations": [],
            "web_links": [],
            "raw_sse_summary": {"progress": [{"stage": "ROUTING", "status": "ANSWER"}]},
        },
        observed_events=[
            {"invocation_id": "trace-ok", "stage": "DENSE", "status": "OK"}
        ],
    )
    with pytest.raises(AssertionError, match="Unexpected Web invocation"):
        assert_no_unexpected_web_invocation(
            {
                "submission_id": "Sub-1",
                "trace_id": "trace-web-sse",
                "web_citations": [],
                "canonical_web_citations": [],
                "web_links": [],
                "raw_sse_summary": {
                    "progress": [{"stage": "ROUTING", "status": "WEB"}]
                },
            }
        )
    with pytest.raises(AssertionError, match="Unexpected Web invocation"):
        assert_no_unexpected_web_invocation(
            {
                "submission_id": "Sub-8",
                "trace_id": "trace-web-obs",
                "web_citations": [],
                "canonical_web_citations": [],
                "web_links": [],
                "raw_sse_summary": {"progress": []},
            },
            observed_events=[
                {"invocation_id": "trace-web-obs", "stage": "WEB", "status": "OK"}
            ],
        )
    with pytest.raises(AssertionError):
        assert_no_unexpected_web_invocation(
            {
                "submission_id": "Sub-2",
                "trace_id": "trace-web-cite",
                "web_citations": ["[W1] https://example.com"],
                "canonical_web_citations": [],
                "web_links": [],
                "raw_sse_summary": {"progress": []},
            }
        )


def test_f12_final_01_formal_live_entry_config_and_child_parity(tmp_path: Path) -> None:
    """F12-FINAL-01: Formal live acceptance parent matches child server effective config & manifest."""
    from integration.test_stage12_wpb1_acceptance import (
        build_formal_live_acceptance_runtime_config,
    )

    kb_dir = tmp_path / "kb"
    kb_dir.mkdir(parents=True, exist_ok=True)
    claim_root = tmp_path / "isolated_state"
    dsn = "postgresql://postgres:postgres@127.0.0.1:5432/atlasrag"
    parent_cfg = build_formal_live_acceptance_runtime_config(
        postgres_dsn=dsn,
        knowledge_directory=kb_dir,
        redis_host="127.0.0.1",
        redis_port=6379,
        milvus_host="127.0.0.1",
        milvus_port=19530,
        searxng_url="http://127.0.0.1:18080",
        api_key=PLACEHOLDER_API_KEY,
        model_device="cuda",
    )
    assert parent_cfg.part_i.representation_version == "representation-v2"

    parent_spec = validate_effective_runtime_config(
        parent_cfg,
        expected_device="cuda",
        allow_mock_key=True,
    )
    assert parent_spec["representation_version"] == "representation-v2"
    manifest = build_frozen_manifest(
        qualified_commit="a" * 40,
        model_device="cuda",
        runtime_config=parent_cfg,
        allow_mock_key=True,
        repo_root=REPO_ROOT,
    )
    assert manifest.acceptance_profile == "local-first-7"
    assert manifest.deferred_submissions == {
        "Sub-6": "DEFERRED_EXTERNAL_SEARCH_ENVIRONMENT_LIMITATION"
    }
    assert [s["submission_id"] for s in manifest.registered_submissions] == [
        "Sub-1",
        "Sub-2",
        "Sub-3",
        "Sub-4",
        "Sub-5",
        "Sub-7",
        "Sub-8",
    ]
    assert manifest.model_config_spec == parent_spec

    rendered_child = _render_server_child_script(
        mode="live",
        postgres_dsn=dsn,
        knowledge_dir=kb_dir,
        redis_host="127.0.0.1",
        redis_port=6379,
        milvus_host="127.0.0.1",
        milvus_port=19530,
        searxng_url="http://127.0.0.1:18080",
        state_dir=tmp_path / "state",
        lock_file=tmp_path / "lock" / "runtime.lock",
        ipc_file=tmp_path / "ipc" / "ipc.json",
        ipc_token="test-token",
        diag_file=tmp_path / "diag.json",
        port=18123,
        api_key_env="DEEPSEEK_API_KEY",
        model_device="cuda",
        mock_http_port=None,
        offline_deny_deepseek=True,
    )
    assert "cfg = build_wpb1_live_runtime_config(" in rendered_child
    child_cfg = build_wpb1_live_runtime_config(
        postgres_dsn=dsn,
        knowledge_directory=kb_dir,
        redis_host="127.0.0.1",
        redis_port=6379,
        milvus_host="127.0.0.1",
        milvus_port=19530,
        searxng_url="http://127.0.0.1:18080",
        api_key=PLACEHOLDER_API_KEY,
        model_device="cuda",
    )
    assert pipeline_fingerprint(parent_cfg) == pipeline_fingerprint(child_cfg)
    assert runtime_fingerprint(parent_cfg) == runtime_fingerprint(child_cfg)
    assert (
        compute_runtime_fingerprint(
            model_device=child_cfg.models.model_device,
            web_evidence_strategy=child_cfg.answer.web_evidence_strategy,
            embedding_dimension=child_cfg.part_i.embedding_dimension,
            representation_version=child_cfg.part_i.representation_version,
            query_cache_enabled=child_cfg.cache.query_cache_enabled,
            parent_cache_enabled=child_cfg.cache.parent_cache_enabled,
            generation_prompt_version=child_cfg.answer.generation_prompt_version,
            compression_strategy=child_cfg.answer.compression_strategy,
        )
        == manifest.runtime_config_fingerprint
    )
    assert (
        validate_effective_runtime_config(
            child_cfg, expected_device="cuda", allow_mock_key=True
        )
        == parent_spec
    )
    isolated_claim_dir = default_live_claim_dir({"XDG_STATE_HOME": str(claim_root)})
    assert not isolated_claim_dir.exists()


def test_f12_final_02_canonical_local_citation_contract_validation() -> None:
    """F12-FINAL-02: TEXT_PARENT accepts source_anchor=None; wrong doc/type/fabricated anchor fail."""
    sub8_valid = [
        {
            "citation_id": "L1",
            "source_kind": "LOCAL",
            "file_name": "02_helios_cache_policy.md",
            "relative_source_path": "02_helios_cache_policy.md",
            "evidence_type": "TEXT_PARENT",
            "source_anchor": None,
        },
        {
            "citation_id": "L2",
            "source_kind": "LOCAL",
            "file_name": "02_helios_cache_policy.md",
            "relative_source_path": "02_helios_cache_policy.md",
            "evidence_type": "TEXT_PARENT",
            "source_anchor": None,
        },
    ]
    matched = assert_canonical_local_citation_contract(
        sub8_valid,
        expected_file_name="02_helios_cache_policy.md",
        expected_evidence_type="TEXT_PARENT",
        expect_non_null_source_anchor=False,
    )
    assert len(matched) == 2

    sub1_valid_table = [
        {
            "citation_id": "L1",
            "source_kind": "LOCAL",
            "file_name": "01_helios_overview.md",
            "relative_source_path": "01_helios_overview.md",
            "evidence_type": "TABLE",
            "source_anchor": {
                "page_number": None,
                "heading": "Telemetry & Ports",
                "sheet_name": None,
                "cell_range": None,
            },
        }
    ]
    matched_table = assert_canonical_local_citation_contract(
        sub1_valid_table,
        expected_file_name="01_helios_overview.md",
        expected_evidence_type="TABLE",
        expect_non_null_source_anchor=True,
        expected_anchor_heading="Telemetry & Ports",
    )
    assert len(matched_table) == 1

    # Fabricated non-null source_anchor on TEXT_PARENT must fail.
    with pytest.raises(AssertionError, match="source_anchor=None"):
        assert_canonical_local_citation_contract(
            [
                {
                    **sub8_valid[0],
                    "source_anchor": {"heading": "Bypass Rules"},
                }
            ],
            expected_file_name="02_helios_cache_policy.md",
            expected_evidence_type="TEXT_PARENT",
            expect_non_null_source_anchor=False,
        )

    # Wrong document / wrong relative_source_path must fail.
    with pytest.raises(AssertionError, match="Expected canonical TEXT_PARENT"):
        assert_canonical_local_citation_contract(
            [
                {
                    **sub8_valid[0],
                    "file_name": "01_helios_overview.md",
                    "relative_source_path": "01_helios_overview.md",
                }
            ],
            expected_file_name="02_helios_cache_policy.md",
            expected_evidence_type="TEXT_PARENT",
            expect_non_null_source_anchor=False,
        )
    with pytest.raises(AssertionError, match="Expected canonical TEXT_PARENT"):
        assert_canonical_local_citation_contract(
            [
                {
                    **sub8_valid[0],
                    "relative_source_path": "nested/02_helios_cache_policy.md",
                }
            ],
            expected_file_name="02_helios_cache_policy.md",
            expected_evidence_type="TEXT_PARENT",
            expect_non_null_source_anchor=False,
        )

    # Invalid / missing evidence_type or fabricated extra field must fail.
    with pytest.raises(ValidationError):
        assert_canonical_local_citation_contract(
            [{**sub8_valid[0], "evidence_type": "NOT_A_TYPE"}],
            expected_file_name="02_helios_cache_policy.md",
            expected_evidence_type="TEXT_PARENT",
            expect_non_null_source_anchor=False,
        )
    with pytest.raises(ValidationError):
        assert_canonical_local_citation_contract(
            [{**sub8_valid[0], "fabricated_field": "x"}],
            expected_file_name="02_helios_cache_policy.md",
            expected_evidence_type="TEXT_PARENT",
            expect_non_null_source_anchor=False,
        )

    # TABLE citation with missing source_anchor must fail cleanly.
    with pytest.raises(AssertionError, match="requires non-null source_anchor"):
        assert_canonical_local_citation_contract(
            [{**sub1_valid_table[0], "source_anchor": None}],
            expected_file_name="01_helios_overview.md",
            expected_evidence_type="TABLE",
            expect_non_null_source_anchor=True,
        )
