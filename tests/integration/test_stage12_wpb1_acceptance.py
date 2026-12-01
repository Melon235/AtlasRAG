"""Stage 12 WP-B1 bounded real RAG acceptance test (fail-closed pending owner auth)."""

from __future__ import annotations

import io
import json
import os
import re
import secrets
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest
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
    WPB_CORPUS_TOTAL_BYTES,
    RealExecutionAuthorization,
    materialize_synthetic_corpus,
)

import atlasrag.runtime.ownership as ownership_module
from atlasrag.cli.main import EXIT_OK
from atlasrag.cli.main import main as cli_main
from atlasrag.repositories.postgres.pool import PostgresPool
from atlasrag.repositories.postgres.records import IngestionStatus
from atlasrag.repositories.postgres.uow import PostgresUnitOfWork
from atlasrag.server.auth import (
    control_token_path,
    read_secure_local_file,
    server_discovery_path,
)
from integration.stage10_helpers import (
    parse_stage10_endpoints,
    stage10_isolation_guard,
    verify_stage10_service_ownership,
)
from scripts.stage10_isolation import parse_env_file

pytestmark = pytest.mark.integration
REPO_ROOT = Path(__file__).resolve().parents[2]


def _require_wpb1_live() -> None:
    if os.environ.get("ATLASRAG_WPB1_LIVE_ACCEPTANCE") != "1":
        pytest.skip(
            "WP-B1 live paid acceptance runs only under ATLASRAG_WPB1_LIVE_ACCEPTANCE=1"
        )
    verify_stage10_service_ownership()


def _sample_vram_mib() -> dict[str, int] | None:
    proc = subprocess.run(
        [
            "nvidia-smi",
            "--query-gpu=memory.used,memory.free,memory.total",
            "--format=csv,noheader,nounits",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    parts = [part.strip() for part in proc.stdout.strip().splitlines()[0].split(",")]
    if len(parts) != 3:
        return None
    return {
        "used_mib": int(parts[0]),
        "free_mib": int(parts[1]),
        "total_mib": int(parts[2]),
    }


def _sample_ram_mib() -> dict[str, int]:
    meminfo = Path("/proc/meminfo").read_text(encoding="utf-8")
    values: dict[str, int] = {}
    for key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
        match = re.search(rf"^{key}:\s+(\d+)\s+kB$", meminfo, flags=re.MULTILINE)
        if match is not None:
            values[key] = int(match.group(1)) // 1024
    mem_total = values.get("MemTotal", 0)
    mem_avail = values.get("MemAvailable", 0)
    swap_total = values.get("SwapTotal", 0)
    swap_free = values.get("SwapFree", 0)
    return {
        "ram_total_mib": mem_total,
        "ram_available_mib": mem_avail,
        "ram_used_mib": max(0, mem_total - mem_avail),
        "swap_total_mib": swap_total,
        "swap_used_mib": max(0, swap_total - swap_free),
    }


def _run_cli_with_lock(lock_file: Path, argv: list[str]) -> tuple[int, str, str]:
    orig_lock = ownership_module.canonical_lock_path
    ownership_module.canonical_lock_path = lambda: lock_file
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    try:
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = cli_main(argv, environ={})
        return rc, out_buf.getvalue(), err_buf.getvalue()
    finally:
        ownership_module.canonical_lock_path = orig_lock


@pytest.mark.asyncio
async def test_s12_wpb1_bounded_real_rag_acceptance(
    postgres_dsn: str,
    milvus_uri: str,
    tmp_path: Path,
) -> None:
    """Fail-closed frozen-manifest WP-B1 acceptance across Qwen, BGE, DeepSeek, SearXNG, & Chromium."""
    _require_wpb1_live()

    # 1. Fail-closed owner authorization + frozen manifest + one-shot claim BEFORE any network client
    qualified_commit = os.environ.get("ATLASRAG_WPB1_QUALIFIED_COMMIT", "").strip()
    if not qualified_commit:
        qualified_commit = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    auth = RealExecutionAuthorization(
        approved=os.environ.get("ATLASRAG_WPB1_APPROVED") == "1",
        approval_reference=os.environ.get(
            "ATLASRAG_WPB1_APPROVAL_REFERENCE", OWNER_APPROVAL_REFERENCE
        ),
        pricing_confirmed_at_utc=os.environ.get(
            "ATLASRAG_WPB1_PRICING_CONFIRMED_AT", ""
        ),
        allow_paid_deepseek=os.environ.get("ATLASRAG_WPB1_ALLOW_PAID_DEEPSEEK") == "1",
        web_evidence_strategy="sanitized-content",
        api_key=os.environ.get("DEEPSEEK_API_KEY", ""),
    )
    manifest = build_frozen_manifest(
        qualified_commit=qualified_commit,
        owner_approval_reference=OWNER_APPROVAL_REFERENCE,
        model_device="cuda",
        offline_qualification_evidence={
            "wpb_guard_tests_passed": 39,
            "stage7_tests_passed": 50,
            "wpb0_commit": "c86acc5c25415baaf7df61284443d3bb13ada344",
        },
    )
    exec_id, manifest_digest = verify_manifest_and_authorization(
        manifest=manifest,
        auth=auth,
        expected_manifest_digest=os.environ.get(
            "ATLASRAG_WPB1_EXPECTED_MANIFEST_DIGEST"
        )
        or None,
        require_clean_git_tree=True,
        repo_root=REPO_ROOT,
    )

    claim_dir = Path(
        os.environ.get("ATLASRAG_WPB1_CLAIM_DIR", str(tmp_path / "claims"))
    )
    claim_paths = claim_one_shot_execution(
        claim_dir=claim_dir,
        execution_id=exec_id,
        manifest_digest=manifest_digest,
    )

    # 2. Isolated infra, preflight VRAM/RAM, and synthetic 4-file corpus verification
    _, (redis_host, redis_port), (milvus_host, milvus_port) = parse_stage10_endpoints()
    env_file = Path(os.environ["ATLASRAG_STAGE10B_ENV_FILE"])
    searxng_url = parse_env_file(env_file)["ATLASRAG_SEARXNG_URL"].rstrip("/")

    baseline_vram = _sample_vram_mib()
    baseline_ram = _sample_ram_mib()

    knowledge_dir = tmp_path / "kb"
    digests = materialize_synthetic_corpus(knowledge_dir)
    assert len(digests) == 4
    assert (
        sum((knowledge_dir / name).stat().st_size for name in digests)
        == WPB_CORPUS_TOTAL_BYTES
    )

    state_dir = tmp_path / "state"
    lock_file = tmp_path / "lock" / "runtime.lock"
    ipc_file = tmp_path / "ipc" / "guard_ipc.json"
    diag_file = tmp_path / "diag.json"
    ipc_token = secrets.token_hex(24)

    screenshot_dir_env = os.environ.get("ATLASRAG_WPB1_SCREENSHOT_DIR")
    screenshot_dir = (
        Path(screenshot_dir_env) if screenshot_dir_env else tmp_path / "screenshots"
    )

    browser_results: dict[str, Any] = {}
    status_body: dict[str, Any] = {}
    stop_receipt: dict[str, Any] = {}
    pre_query_vram: dict[str, int] | None = None
    pre_query_ram: dict[str, int] = {}
    post_query_vram: dict[str, int] | None = None
    post_query_ram: dict[str, int] = {}
    doc_summary: list[dict[str, Any]] = []

    async with stage10_isolation_guard(
        redis_host=redis_host, redis_port=redis_port, milvus_uri=milvus_uri
    ):
        with spawn_wpb1_server(
            mode="live",
            postgres_dsn=postgres_dsn,
            knowledge_dir=knowledge_dir,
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
            port=_unused_port(),
            model_device="cuda",
        ) as proc:
            base_url = json.loads(
                read_secure_local_file(server_discovery_path(state_dir))
            )["url"]
            ipc_port = int(json.loads(ipc_file.read_text(encoding="utf-8"))["port"])
            ipc = GuardIpcClient(port=ipc_port, token=ipc_token, timeout=30.0)

            def _sync_and_ready() -> dict[str, Any]:
                rc_sync, out_sync, err_sync = _run_cli_with_lock(
                    lock_file,
                    ["sync", "--poll-interval", "0.1", "--state-dir", str(state_dir)],
                )
                assert rc_sync == EXIT_OK, f"sync failed: {out_sync}\n{err_sync}"
                with httpx.Client(
                    base_url=base_url, trust_env=False, timeout=20.0
                ) as cli:
                    st = cli.get("/api/v1/status")
                    assert st.status_code == 200
                    body = st.json()
                assert body["mode"] == "SERVING", body
                assert body["ready"] is True, body
                assert body["knowledge_verified"] is True, body
                assert body["query_cache"] == "ACTIVE", body
                for dep_name in (
                    "postgres",
                    "milvus",
                    "redis",
                    "searxng",
                    "embedding",
                    "reranker",
                ):
                    assert body["dependencies"][dep_name] == "HEALTHY", (
                        f"{dep_name} unhealthy: {body}"
                    )
                return dict(body)

            status_body = await anyio.to_thread.run_sync(_sync_and_ready)

            # Assert 4/4 READY documents in PostgreSQL before enabling paid DeepSeek calls
            pool = PostgresPool(postgres_dsn, min_size=1, max_size=2)
            await pool.open()
            try:
                async with PostgresUnitOfWork(pool) as unit:
                    docs = sorted(
                        await unit.documents.list(),
                        key=lambda d: d.relative_source_path,
                    )
                    assert [d.relative_source_path for d in docs] == sorted(
                        digests.keys()
                    )
                    for doc in docs:
                        assert doc.ingestion_status is IngestionStatus.READY
                        assert doc.current_revision_id is not None
                        cnt = await unit.chunks.count_revision(
                            doc.document_id, doc.current_revision_id
                        )
                        assert cnt >= 1
                        doc_summary.append(
                            {
                                "relative_source_path": doc.relative_source_path,
                                "ingestion_status": doc.ingestion_status.value,
                                "chunk_count": cnt,
                            }
                        )
            finally:
                await pool.close()

            def _run_live_chromium_and_stop() -> tuple[
                dict[str, Any],
                dict[str, int] | None,
                dict[str, int],
                dict[str, int] | None,
                dict[str, int],
                dict[str, Any],
            ]:
                # Ensure 0 paid calls occurred during startup/sync before arming guard
                pre_ipc = ipc.call("status")
                assert pre_ipc["guard"]["admitted_attempts"] == 0, pre_ipc

                pre_v = _sample_vram_mib()
                pre_r = _sample_ram_mib()

                ipc.call("arm_guard")
                partial_or_full: dict[str, Any] = {}
                try:
                    partial_or_full = execute_registered_submissions_in_chromium(
                        base_url=base_url,
                        ipc=ipc,
                        screenshot_dir=screenshot_dir,
                    )
                finally:
                    post_v = _sample_vram_mib()
                    post_r = _sample_ram_mib()
                    rc_stop, out_stop, err_stop = _run_cli_with_lock(
                        lock_file,
                        [
                            "stop",
                            "--timeout",
                            "20.0",
                            "--state-dir",
                            str(state_dir),
                            "--json",
                        ],
                    )
                    assert rc_stop == EXIT_OK, f"stop failed: {out_stop}\n{err_stop}"
                    receipt = json.loads(out_stop)
                    assert receipt["status"] == "CLEAN_SHUTDOWN", receipt
                    assert proc.wait(timeout=10.0) == EXIT_OK
                    assert not server_discovery_path(state_dir).exists()
                    assert not control_token_path(state_dir).exists()

                return partial_or_full, pre_v, pre_r, post_v, post_r, receipt

            (
                browser_results,
                pre_query_vram,
                pre_query_ram,
                post_query_vram,
                post_query_ram,
                stop_receipt,
            ) = await anyio.to_thread.run_sync(_run_live_chromium_and_stop)

    diag = json.loads(diag_file.read_text(encoding="utf-8"))
    report: dict[str, Any] = {
        "execution_id": exec_id,
        "manifest_digest": manifest_digest,
        "owner_approval_reference": manifest.owner_approval_reference,
        "qualified_commit": manifest.qualified_commit,
        "claim_files": [str(p) for p in claim_paths],
        "manifest": json.loads(manifest.canonical_json()),
        "baseline_vram": baseline_vram,
        "baseline_ram": baseline_ram,
        "pre_query_vram": pre_query_vram,
        "pre_query_ram": pre_query_ram,
        "post_query_vram": post_query_vram,
        "post_query_ram": post_query_ram,
        "status_response": status_body,
        "ingested_documents": doc_summary,
        "browser_results": browser_results,
        "server_diagnostics": diag,
        "stop_receipt": stop_receipt,
    }

    report_out = os.environ.get("ATLASRAG_WPB1_REPORT_OUT")
    if report_out:
        out_file = Path(report_out)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    # Strict final assertions
    guard_final = diag["guard"]
    assert len(browser_results["submissions"]) == 8
    assert all(sub["assertions_passed"] for sub in browser_results["submissions"])
    assert int(guard_final["admitted_attempts"]) <= 24
    assert guard_final["usage_unknown"] is False
    assert int(diag["barrier_entered_count"]) == 1
    assert int(diag["barrier_cancelled_count"]) == 1
