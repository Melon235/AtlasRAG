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
from redis import Redis
from stage12.wpb1_runner import (
    EXPECTED_CHUNK_COUNTS,
    GuardIpcClient,
    _unused_port,
    build_frozen_manifest,
    build_wpb1_live_runtime_config,
    claim_one_shot_execution,
    execute_registered_submissions_in_chromium,
    finalize_wpb1_run_journal,
    parse_live_execution_env,
    spawn_wpb1_server,
    stop_wpb1_server_and_capture_receipt,
    verify_manifest_and_authorization,
)
from stage12.wpb_harness import (
    WPB_CORPUS_TOTAL_BYTES,
    WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS,
    WPB_LOCAL_FIRST_PROFILE_ID,
    WPB_LOCAL_FIRST_SUBMISSIONS,
    materialize_synthetic_corpus,
)
from stage12.wpb_journal import (
    DurableAcceptanceJournal,
    default_live_runs_dir,
    verify_final_journal_for_pass,
)

import atlasrag.runtime.ownership as ownership_module
from atlasrag.application.hashing import request_hash
from atlasrag.cli.main import EXIT_OK
from atlasrag.cli.main import main as cli_main
from atlasrag.config.models import RuntimeConfig
from atlasrag.domain.requests import QueryFilters, UserTurnRequest
from atlasrag.providers.cache.keys import query_cache_key
from atlasrag.repositories.postgres.pool import PostgresPool
from atlasrag.repositories.postgres.records import IngestionStatus
from atlasrag.repositories.postgres.uow import PostgresUnitOfWork
from atlasrag.server.auth import (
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


def build_formal_live_acceptance_runtime_config(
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
    """Construct the formal live acceptance parent effective RuntimeConfig."""
    return build_wpb1_live_runtime_config(
        postgres_dsn=postgres_dsn,
        knowledge_directory=knowledge_directory,
        redis_host=redis_host,
        redis_port=redis_port,
        milvus_host=milvus_host,
        milvus_port=milvus_port,
        searxng_url=searxng_url,
        api_key=api_key,
        model_device=model_device,
    )


@pytest.mark.asyncio
async def test_s12_wpb1_bounded_real_rag_acceptance(
    postgres_dsn: str,
    milvus_uri: str,
    tmp_path: Path,
) -> None:
    """Fail-closed frozen-manifest WP-B1 acceptance across Qwen, BGE, DeepSeek, SearXNG, & Chromium."""
    _require_wpb1_live()

    # 1. Fail-closed owner authorization + effective runtime validation + frozen manifest
    auth = parse_live_execution_env(os.environ)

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

    effective_cfg = build_formal_live_acceptance_runtime_config(
        postgres_dsn=postgres_dsn,
        knowledge_directory=knowledge_dir,
        redis_host=redis_host,
        redis_port=redis_port,
        milvus_host=milvus_host,
        milvus_port=milvus_port,
        searxng_url=searxng_url,
        api_key=auth.api_key,
        model_device="cuda",
    )

    manifest = build_frozen_manifest(
        qualified_commit=auth.qualified_commit,
        model_device="cuda",
        runtime_config=effective_cfg,
        allow_mock_key=False,
        repo_root=REPO_ROOT,
    )
    exec_id, manifest_digest = verify_manifest_and_authorization(
        manifest=manifest,
        auth=auth,
        mode="live",
        expected_manifest_digest=auth.expected_manifest_digest,
        runtime_config=effective_cfg,
        require_clean_git_tree=True,
        repo_root=REPO_ROOT,
    )

    # 2. Durable cross-invocation one-shot claim (never inside tmp_path)
    claim_paths = claim_one_shot_execution(
        mode="live",
        claim_dir=None,
        execution_id=exec_id,
        manifest_digest=manifest_digest,
        qualified_commit=auth.qualified_commit,
        auth=auth,
        environ=os.environ,
    )

    # 3. Durable acceptance journal & report outside compose/pytest temp cleanup
    run_dir_env = os.environ.get("ATLASRAG_WPB1_RUN_DIR", "").strip()
    run_dir = (
        Path(run_dir_env)
        if run_dir_env
        else default_live_runs_dir(os.environ) / exec_id
    )
    mirror_report_env = os.environ.get("ATLASRAG_WPB1_REPORT_OUT", "").strip()
    mirror_report_path = Path(mirror_report_env) if mirror_report_env else None
    journal = DurableAcceptanceJournal(
        run_dir=run_dir,
        execution_id=exec_id,
        manifest_digest=manifest_digest,
        mode="live",
        mirror_report_path=mirror_report_path,
        forbidden_secrets=(auth.api_key,),
    )
    journal.set_report_context(
        qualified_commit=manifest.qualified_commit,
        approval_reference=auth.approval_reference,
        approval_provenance=auth.approval_provenance,
        offline_qualification_evidence_id=auth.offline_qualification_evidence_id,
        claim_files=[str(p) for p in claim_paths],
        manifest=json.loads(manifest.canonical_json()),
        baseline_vram=baseline_vram,
        baseline_ram=baseline_ram,
    )
    journal.record_run_started(
        qualified_commit=manifest.qualified_commit,
        claim_files=claim_paths,
        approval_reference=auth.approval_reference,
        approval_provenance=auth.approval_provenance,
        offline_qualification_evidence_id=auth.offline_qualification_evidence_id,
    )

    state_dir = tmp_path / "state"
    lock_file = tmp_path / "lock" / "runtime.lock"
    ipc_file = tmp_path / "ipc" / "guard_ipc.json"
    diag_file = tmp_path / "diag.json"
    ipc_token = secrets.token_hex(24)

    screenshot_dir_env = os.environ.get("ATLASRAG_WPB1_SCREENSHOT_DIR", "").strip()
    screenshot_dir = (
        Path(screenshot_dir_env) if screenshot_dir_env else run_dir / "screenshots"
    )

    browser_results: dict[str, Any] = {}
    status_body: dict[str, Any] = {}
    stop_receipt_holder: dict[str, Any] = {}
    doc_summary: list[dict[str, Any]] = []
    run_error: str | None = None
    all_submissions_passed = False

    try:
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
                run_dir=run_dir,
                execution_id=exec_id,
                manifest_digest=manifest_digest,
            ) as proc:
                base_url = json.loads(
                    read_secure_local_file(server_discovery_path(state_dir))
                )["url"]
                ipc_port = int(json.loads(ipc_file.read_text(encoding="utf-8"))["port"])
                ipc = GuardIpcClient(port=ipc_port, token=ipc_token, timeout=30.0)

                def _sync_and_ready() -> dict[str, Any]:
                    rc_sync, out_sync, err_sync = _run_cli_with_lock(
                        lock_file,
                        [
                            "sync",
                            "--poll-interval",
                            "0.1",
                            "--state-dir",
                            str(state_dir),
                        ],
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

                # Assert exact 4/4 READY docs and exact [5, 4, 2, 2] chunk counts = 13 total
                pool = PostgresPool(postgres_dsn, min_size=1, max_size=2)
                await pool.open()
                total_chunks = 0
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
                            expected_cnt = EXPECTED_CHUNK_COUNTS[
                                doc.relative_source_path
                            ]
                            assert cnt == expected_cnt, (
                                doc.relative_source_path,
                                cnt,
                                expected_cnt,
                            )
                            total_chunks += cnt
                            doc_summary.append(
                                {
                                    "relative_source_path": doc.relative_source_path,
                                    "ingestion_status": doc.ingestion_status.value,
                                    "chunk_count": cnt,
                                }
                            )
                        assert total_chunks == 13, total_chunks
                finally:
                    await pool.close()

                runtime_fp = str(status_body["runtime_fingerprint"])

                def _redis_cache_check(session_id: str, spec: Any) -> dict[str, Any]:
                    filters = (
                        QueryFilters.model_validate(spec.filters)
                        if spec.filters
                        else None
                    )
                    req = UserTurnRequest(
                        session_id=session_id,
                        query=spec.query,
                        filters=filters,
                    )
                    key = query_cache_key(session_id, runtime_fp, request_hash(req))
                    rcli = Redis(host=redis_host, port=redis_port, db=0)
                    try:
                        exists = int(rcli.exists(key)) > 0
                        session_keys = [
                            k.decode("utf-8", errors="replace")
                            if isinstance(k, bytes)
                            else str(k)
                            for k in rcli.scan_iter(f"atlasrag:query:{session_id}:*")
                        ]
                        return {
                            "present": exists,
                            "checked_key": key,
                            "session_cached_keys_count": len(session_keys),
                        }
                    finally:
                        rcli.close()

                def _run_live_chromium_and_stop() -> tuple[
                    dict[str, Any],
                    dict[str, int] | None,
                    dict[str, int],
                    dict[str, int] | None,
                    dict[str, int],
                    dict[str, Any],
                ]:
                    pre_ipc = ipc.call("status")
                    assert pre_ipc["guard"]["admitted_attempts"] == 0, pre_ipc

                    pre_v = _sample_vram_mib()
                    pre_r = _sample_ram_mib()
                    import importlib.metadata as _meta

                    pw_ver = _meta.version("playwright")
                    journal.record_precheck(
                        {
                            "acceptance_profile": WPB_LOCAL_FIRST_PROFILE_ID,
                            "deferred_submissions": dict(
                                WPB_LOCAL_FIRST_DEFERRED_SUBMISSIONS
                            ),
                            "corpus_digests": digests,
                            "corpus_total_bytes": WPB_CORPUS_TOTAL_BYTES,
                            "ingested_documents": doc_summary,
                            "total_chunks": total_chunks,
                            "playwright_version": pw_ver,
                            "status_response": status_body,
                            "pre_query_vram": pre_v,
                            "pre_query_ram": pre_r,
                        }
                    )
                    journal.write_report()

                    ipc.call("arm_guard")
                    res: dict[str, Any] = {}
                    post_v: dict[str, int] | None = None
                    post_r: dict[str, int] = {}
                    try:
                        res = execute_registered_submissions_in_chromium(
                            base_url=base_url,
                            ipc=ipc,
                            screenshot_dir=screenshot_dir,
                            journal=journal,
                            cache_absence_check=_redis_cache_check,
                        )
                    finally:
                        post_v = _sample_vram_mib()
                        post_r = _sample_ram_mib()
                        journal.set_report_context(
                            pre_query_vram=pre_v,
                            pre_query_ram=pre_r,
                            post_query_vram=post_v,
                            post_query_ram=post_r,
                        )
                        stop_wpb1_server_and_capture_receipt(
                            run_cli_stop=lambda: _run_cli_with_lock(
                                lock_file,
                                [
                                    "stop",
                                    "--timeout",
                                    "20.0",
                                    "--state-dir",
                                    str(state_dir),
                                    "--json",
                                ],
                            ),
                            wait_proc=lambda t: proc.wait(timeout=t),
                            state_dir=state_dir,
                            journal=journal,
                            stop_receipt_out=stop_receipt_holder,
                            wait_timeout=10.0,
                            raise_on_failure=True,
                        )

                    return res, pre_v, pre_r, post_v, post_r, dict(stop_receipt_holder)

                try:
                    (
                        browser_results,
                        pre_query_vram,
                        pre_query_ram,
                        post_query_vram,
                        post_query_ram,
                        _stop_receipt,
                    ) = await anyio.to_thread.run_sync(_run_live_chromium_and_stop)
                finally:
                    if not stop_receipt_holder and proc.poll() is None:
                        await anyio.to_thread.run_sync(
                            lambda: stop_wpb1_server_and_capture_receipt(
                                run_cli_stop=lambda: _run_cli_with_lock(
                                    lock_file,
                                    [
                                        "stop",
                                        "--timeout",
                                        "20.0",
                                        "--state-dir",
                                        str(state_dir),
                                        "--json",
                                    ],
                                ),
                                wait_proc=lambda t: proc.wait(timeout=t),
                                state_dir=state_dir,
                                journal=journal,
                                stop_receipt_out=stop_receipt_holder,
                                wait_timeout=10.0,
                                raise_on_failure=False,
                            )
                        )

        diag = json.loads(diag_file.read_text(encoding="utf-8"))
        guard_final = diag["guard"]
        expected_ids = tuple(sub.submission_id for sub in WPB_LOCAL_FIRST_SUBMISSIONS)
        assert len(browser_results["submissions"]) == len(expected_ids) == 7
        assert [sub["submission_id"] for sub in browser_results["submissions"]] == list(
            expected_ids
        )
        assert all(sub["assertions_passed"] for sub in browser_results["submissions"])
        assert int(guard_final["admitted_attempts"]) <= 24
        assert guard_final["usage_unknown"] is False
        assert int(diag["barrier_entered_count"]) == 1
        assert int(diag["barrier_cancelled_count"]) == 1
        verify_final_journal_for_pass(
            journal.journal_path,
            guard_snapshot=guard_final,
            expected_submission_ids=expected_ids,
        )
        all_submissions_passed = True
        journal.set_report_context(
            status_response=status_body,
            ingested_documents=doc_summary,
            pre_query_vram=pre_query_vram,
            pre_query_ram=pre_query_ram,
            post_query_vram=post_query_vram,
            post_query_ram=post_query_ram,
            browser_results=browser_results,
            server_diagnostics=diag,
        )
    except Exception as exc:
        run_error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        finalize_wpb1_run_journal(
            journal=journal,
            journal_path=journal.journal_path,
            all_submissions_passed=all_submissions_passed,
            stop_receipt=stop_receipt_holder or None,
            run_error=run_error,
            diag_file=diag_file,
            report_updates={
                **({"status_response": status_body} if status_body else {}),
                **({"ingested_documents": doc_summary} if doc_summary else {}),
                **({"browser_results": browser_results} if browser_results else {}),
            },
        )
