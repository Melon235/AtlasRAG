"""Offline WPB-G03 qualification tests: manifest binding, one-shot claim, & Mock Chromium E2E."""

from __future__ import annotations

import dataclasses
import importlib
import json
import os
import secrets
from pathlib import Path

import httpx
import pytest

import atlasrag.runtime.ownership as ownership_module
from atlasrag.cli.main import EXIT_OK
from atlasrag.cli.main import main as cli_main
from atlasrag.server.auth import (
    control_token_path,
    read_secure_local_file,
    server_discovery_path,
)
from stage12.wpb1_runner import (
    OWNER_APPROVAL_REFERENCE,
    GuardIpcClient,
    _unused_port,
    build_frozen_manifest,
    claim_one_shot_execution,
    execute_registered_submissions_in_chromium,
    spawn_wpb1_server,
    verify_manifest_and_authorization,
)
from stage12.wpb_harness import (
    PLACEHOLDER_API_KEY,
    OwnerAuthorizationError,
    RealExecutionAuthorization,
)

FAKE_COMMIT = "c86acc5c25415baaf7df61284443d3bb13ada344"


def _valid_auth(
    api_key: str = "sk-test-qualified-nonplaceholder",
) -> RealExecutionAuthorization:
    return RealExecutionAuthorization(
        approved=True,
        approval_reference=OWNER_APPROVAL_REFERENCE,
        pricing_confirmed_at_utc="2026-12-01T18:00:00Z",
        allow_paid_deepseek=True,
        web_evidence_strategy="sanitized-content",
        api_key=api_key,
    )


def test_wpb1_manifest_binding_and_authorization_rejections() -> None:
    """Manifest binding rejects unapproved, mismatched, or tampered fields fail-closed."""
    manifest = build_frozen_manifest(qualified_commit=FAKE_COMMIT)
    exec_id, digest = verify_manifest_and_authorization(
        manifest=manifest,
        auth=_valid_auth(),
    )
    assert exec_id == f"wpb1-{FAKE_COMMIT[:12]}-{digest[:12]}"

    # Missing explicit owner approval -> rejected
    with pytest.raises(OwnerAuthorizationError):
        verify_manifest_and_authorization(
            manifest=manifest,
            auth=RealExecutionAuthorization(approved=True),
        )

    # Approval reference mismatch -> rejected
    with pytest.raises(OwnerAuthorizationError, match="reference mismatch"):
        verify_manifest_and_authorization(
            manifest=manifest,
            auth=dataclasses.replace(_valid_auth(), approval_reference="invented-ref"),
        )

    # Placeholder API key -> rejected
    with pytest.raises(OwnerAuthorizationError, match="non-placeholder"):
        verify_manifest_and_authorization(
            manifest=manifest,
            auth=_valid_auth(api_key=PLACEHOLDER_API_KEY),
        )

    # Materially altered model spec -> rejected
    bad_model = dataclasses.replace(
        manifest,
        model_config_spec={
            **manifest.model_config_spec,
            "query_model_id": "deepseek-chat",
        },
    )
    with pytest.raises(OwnerAuthorizationError, match="model specification"):
        verify_manifest_and_authorization(manifest=bad_model, auth=_valid_auth())

    # Materially altered thinking mode -> rejected
    bad_thinking = dataclasses.replace(
        manifest,
        model_config_spec={**manifest.model_config_spec, "thinking_mode": "enabled"},
    )
    with pytest.raises(OwnerAuthorizationError, match="model specification"):
        verify_manifest_and_authorization(manifest=bad_thinking, auth=_valid_auth())

    # Materially altered budget -> rejected
    bad_budget = dataclasses.replace(
        manifest,
        budget_config={**manifest.budget_config, "max_admitted_attempts": 25},
    )
    with pytest.raises(OwnerAuthorizationError, match="budget bounds"):
        verify_manifest_and_authorization(manifest=bad_budget, auth=_valid_auth())

    # Materially altered fixture digest -> rejected
    bad_fixture = dataclasses.replace(
        manifest,
        corpus_total_bytes=999,
    )
    with pytest.raises(OwnerAuthorizationError, match="fixture specification"):
        verify_manifest_and_authorization(manifest=bad_fixture, auth=_valid_auth())

    # Materially altered executable hash -> rejected
    bad_exec = dataclasses.replace(
        manifest,
        executable_hashes={
            **manifest.executable_hashes,
            "tests/stage12/wpb1_runner.py": "0" * 64,
        },
    )
    with pytest.raises(OwnerAuthorizationError, match="SHA-256 differs"):
        verify_manifest_and_authorization(manifest=bad_exec, auth=_valid_auth())

    # Expected digest mismatch -> rejected
    with pytest.raises(OwnerAuthorizationError, match="digest does not match"):
        verify_manifest_and_authorization(
            manifest=manifest,
            auth=_valid_auth(),
            expected_manifest_digest="f" * 64,
        )


def test_wpb1_one_shot_execution_claim_rejects_duplicate_execution(
    tmp_path: Path,
) -> None:
    """Atomic one-shot claim prevents accidental repeat runs."""
    claim_dir = tmp_path / "claims"
    manifest = build_frozen_manifest(qualified_commit=FAKE_COMMIT)
    exec_id, digest = verify_manifest_and_authorization(
        manifest=manifest, auth=_valid_auth()
    )

    claim_one_shot_execution(
        claim_dir=claim_dir,
        execution_id=exec_id,
        manifest_digest=digest,
    )

    with pytest.raises(OwnerAuthorizationError, match="Duplicate/repeat"):
        claim_one_shot_execution(
            claim_dir=claim_dir,
            execution_id=exec_id,
            manifest_digest=digest,
        )

    with pytest.raises(OwnerAuthorizationError, match="Duplicate/repeat"):
        claim_one_shot_execution(
            claim_dir=claim_dir,
            execution_id="wpb1-other-exec-id",
            manifest_digest=digest,
        )


def test_wpb1_full_runner_mock_transport_chromium_8_submissions(tmp_path: Path) -> None:
    """Qualify full WPB-G03 runner end-to-end against MockTransport and real Chromium."""
    if os.environ.get("ATLASRAG_REQUIRE_BROWSER_E2E") != "1":
        pytest.importorskip("playwright.sync_api")

    secret_marker = "sk-mock-secret-never-appear-in-evidence-777"
    manifest = build_frozen_manifest(qualified_commit=FAKE_COMMIT, model_device="cpu")
    exec_id, digest = verify_manifest_and_authorization(
        manifest=manifest,
        auth=_valid_auth(api_key=secret_marker),
    )
    claim_one_shot_execution(
        claim_dir=tmp_path / "claims",
        execution_id=exec_id,
        manifest_digest=digest,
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
        )

        # Stop cleanly via atlasrag stop --json
        orig_lock = ownership_module.canonical_lock_path
        ownership_module.canonical_lock_path = lambda: lock_file
        try:
            import io
            from contextlib import redirect_stdout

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
    assert len(results["submissions"]) == 8
    assert all(sub["assertions_passed"] for sub in results["submissions"])
    assert guard_snap["admitted_attempts"] == 10
    assert guard_snap["usage_unknown"] is False
    assert guard_snap["halted"] is False
    assert diag["barrier_entered_count"] == 1
    assert diag["barrier_cancelled_count"] == 1
    assert len(list(shots_dir.glob("*.png"))) == 8

    serialized_report = json.dumps({"results": results, "diag": diag})
    assert secret_marker not in serialized_report
    assert "mock-runner-dummy-key" not in serialized_report
