"""Stage 12 WP-B0 real CUDA + isolated infrastructure preparation verification."""

from __future__ import annotations

import json
import math
import os
import re
import secrets
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest
from redis.asyncio import Redis
from stage12.wpb1_runner import (
    EXPECTED_CHUNK_COUNTS,
    GuardIpcClient,
    build_frozen_manifest,
    spawn_wpb1_server,
)
from stage12.wpb_harness import (
    PLACEHOLDER_API_KEY,
    WPB_CORPUS_TOTAL_BYTES,
    materialize_synthetic_corpus,
)

import atlasrag.runtime.ownership as ownership_module
from atlasrag.cli.main import EXIT_OK
from atlasrag.cli.main import main as cli_main
from atlasrag.config.fingerprint import pipeline_fingerprint, runtime_fingerprint
from atlasrag.providers.embedding.qwen import QWEN_MODEL_ID, QWEN_REVISION
from atlasrag.providers.reranker.bge import (
    BGE_RERANKER_MODEL_ID,
    BGE_RERANKER_REVISION,
)
from atlasrag.repositories.postgres.pool import PostgresPool
from atlasrag.repositories.postgres.records import IngestionStatus
from atlasrag.repositories.postgres.uow import PostgresUnitOfWork
from atlasrag.server.auth import (
    control_token_path,
    is_runtime_lock_active,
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


def _require_wpb0_real_prep() -> None:
    if os.environ.get("ATLASRAG_WPB0_REAL_PREP") != "1":
        pytest.skip(
            "WP-B0 real GPU/infra preparation runs only under ATLASRAG_WPB0_REAL_PREP=1"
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


def _unused_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@contextmanager
def _spawn_real_gpu_wpb0_server(
    *,
    postgres_dsn: str,
    knowledge_dir: Path,
    redis_host: str,
    redis_port: int,
    milvus_host: str,
    milvus_port: int,
    searxng_url: str,
    state_dir: Path,
    lock_file: Path,
    diag_file: Path,
    port: int,
) -> Iterator[subprocess.Popen[str]]:
    lock_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(lock_file.parent, 0o700)

    runner = f"""
import asyncio
import dataclasses
import importlib
import json
import math
from pathlib import Path
import time
import httpx
from pydantic import SecretStr
from atlasrag.runtime import ownership as ownership_module
from atlasrag.runtime.composition import ApplicationComposition
from atlasrag.runtime.production import build_default_business
from atlasrag.server.config import ServerConfig
from atlasrag.server.launcher import ServerLauncher
from integration.stage10_helpers import build_stage10_runtime_config
from stage12.wpb_harness import PLACEHOLDER_API_KEY, DenyAllDeepSeekTransport

torch = importlib.import_module("torch")
assert torch.cuda.is_available(), "CUDA must be available for WP-B0 preparation"

ownership_module.canonical_lock_path = lambda: Path({str(lock_file)!r})
diag_file = Path({str(diag_file)!r})
deny_transport = DenyAllDeepSeekTransport()

base_cfg = build_stage10_runtime_config(
    postgres_dsn={postgres_dsn!r},
    knowledge_directory=Path({str(knowledge_dir)!r}),
    redis_host={redis_host!r},
    redis_port={redis_port!r},
    milvus_host={milvus_host!r},
    milvus_port={milvus_port!r},
    model_device="cuda",
    part_i_overrides={{"representation_version": "representation-v2"}},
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
                "deepseek_api_key": SecretStr(PLACEHOLDER_API_KEY),
            }}
        ),
    }}
)
server_cfg = ServerConfig(
    host="127.0.0.1",
    port={port!r},
    state_directory={str(state_dir)!r},
    min_manual_refresh_interval_seconds=0.0,
)

async def coordinator_factory(runtime_config, bus, on_shutdown_settled):
    init_started = time.perf_counter()
    guarded_client = httpx.AsyncClient(timeout=30.0, transport=deny_transport)
    probe_stats = {{}}

    async def guarded_build_business(shared):
        assert shared.embedding is not None, "QwenEmbeddingProvider must initialize"
        assert shared.reranker is not None, "BgeRerankerProvider must not silently degrade"
        raw_embedding = getattr(shared.embedding, "_provider", shared.embedding)
        raw_reranker = getattr(shared.reranker, "_provider", shared.reranker)
        emb_cls = type(raw_embedding).__name__
        rerank_cls = type(raw_reranker).__name__
        assert emb_cls == "QwenEmbeddingProvider", emb_cls
        assert rerank_cls == "BgeRerankerProvider", rerank_cls

        vec = await shared.embedding.embed_query("Helios Gateway telemetry port")
        assert len(vec) == 1024, len(vec)
        norm = math.sqrt(sum(v * v for v in vec))
        assert math.isfinite(norm) and norm > 0.0

        scores = await shared.reranker.score(
            "Helios Gateway telemetry port and maintenance window",
            [
                "gRPC Telemetry port 9443 Continuous; Maintenance Window Sunday 02:00 UTC.",
                "Borealis Snapshot Store retains immutable volume checkpoints for 14 days.",
            ],
        )
        assert len(scores) == 2
        assert scores[0] > scores[1], f"Expected Helios score > distractor, got {{scores}}"

        probe_stats.update({{
            "embedding_class": emb_cls,
            "reranker_class": rerank_cls,
            "reranker_not_none": True,
            "cuda_device_name": str(torch.cuda.get_device_name(0)),
            "torch_version": str(torch.__version__),
            "torch_cuda_allocated_mib": round(torch.cuda.memory_allocated() / (1024 * 1024), 2),
            "torch_cuda_reserved_mib": round(torch.cuda.memory_reserved() / (1024 * 1024), 2),
            "qwen_dimension": len(vec),
            "qwen_vector_norm": round(norm, 6),
            "bge_scores": [round(float(s), 6) for s in scores],
        }})
        updated_shared = dataclasses.replace(shared, deepseek_http=guarded_client)
        return await build_default_business(updated_shared)

    async def combined_shutdown():
        try:
            if on_shutdown_settled is not None:
                res = on_shutdown_settled()
                if asyncio.iscoroutine(res):
                    await res
        finally:
            await guarded_client.aclose()

    try:
        coordinator = await ApplicationComposition(runtime_config).start(
            build_business=guarded_build_business,
            observer=bus,
            on_shutdown_settled=combined_shutdown,
        )
    except Exception:
        await guarded_client.aclose()
        raise

    probe_stats["model_init_elapsed_seconds"] = round(time.perf_counter() - init_started, 3)
    probe_stats["deepseek_attempted_requests"] = deny_transport.attempted_requests
    diag_file.write_text(json.dumps(probe_stats), encoding="utf-8")
    return coordinator

raise SystemExit(
    ServerLauncher(
        runtime_config=cfg,
        server_config=server_cfg,
        coordinator_factory=coordinator_factory,
        log_level="warning",
    ).run()
)
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = f"{REPO_ROOT / 'src'}:{REPO_ROOT / 'tests'}:{REPO_ROOT}"
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    env["TOKENIZERS_PARALLELISM"] = "false"

    proc = subprocess.Popen(
        [sys.executable, "-c", runner],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    discovery = server_discovery_path(state_dir)
    deadline = time.monotonic() + 180.0
    try:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out, err = proc.communicate()
                raise AssertionError(
                    f"WP-B0 GPU server exited prematurely ({proc.returncode}): {out}\n{err}"
                )
            if discovery.exists():
                try:
                    raw = json.loads(read_secure_local_file(discovery))
                    if raw.get("pid") == proc.pid:
                        break
                except (OSError, ValueError, json.JSONDecodeError):
                    pass
            time.sleep(0.1)
        assert discovery.exists(), "Timed out waiting for WP-B0 GPU server.json"
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10.0)
        if lock_file.exists():
            assert is_runtime_lock_active(lock_file) is False


def _run_cli_with_lock(lock_file: Path, argv: list[str]) -> tuple[int, str, str]:
    import io
    from contextlib import redirect_stderr, redirect_stdout

    orig_lock_fn = ownership_module.canonical_lock_path
    ownership_module.canonical_lock_path = lambda: lock_file
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    try:
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc = cli_main(argv, environ={})
        return rc, out_buf.getvalue(), err_buf.getvalue()
    finally:
        ownership_module.canonical_lock_path = orig_lock_fn


@pytest.mark.asyncio
async def test_s12_wpb0_real_gpu_infra_and_synthetic_corpus_prep(
    postgres_dsn: str,
    milvus_uri: str,
    tmp_path: Path,
) -> None:
    """Real CUDA Qwen + BGE + isolated PG/Redis/Milvus/SearXNG + synthetic 4-file sync."""
    _require_wpb0_real_prep()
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
    diag_file = tmp_path / "diag.json"

    async with stage10_isolation_guard(
        redis_host=redis_host, redis_port=redis_port, milvus_uri=milvus_uri
    ):
        with _spawn_real_gpu_wpb0_server(
            postgres_dsn=postgres_dsn,
            knowledge_dir=knowledge_dir,
            redis_host=redis_host,
            redis_port=redis_port,
            milvus_host=milvus_host,
            milvus_port=milvus_port,
            searxng_url=searxng_url,
            state_dir=state_dir,
            lock_file=lock_file,
            diag_file=diag_file,
            port=_unused_port(),
        ) as proc:
            base_url = json.loads(
                read_secure_local_file(server_discovery_path(state_dir))
            )["url"]

            def _verify_and_sync() -> dict[str, Any]:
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
                    base_url=base_url,
                    follow_redirects=False,
                    trust_env=False,
                    timeout=20.0,
                ) as client:
                    status_resp = client.get("/api/v1/status")
                    assert status_resp.status_code == 200
                    status_body = status_resp.json()

                assert status_body["mode"] == "SERVING", status_body
                assert status_body["ready"] is True, status_body
                assert status_body["knowledge_verified"] is True, status_body
                assert status_body["query_cache"] == "ACTIVE", status_body
                for dep_name in (
                    "postgres",
                    "milvus",
                    "redis",
                    "searxng",
                    "embedding",
                    "reranker",
                ):
                    assert status_body["dependencies"][dep_name] == "HEALTHY", (
                        f"{dep_name} not HEALTHY: {status_body}"
                    )

                serving_vram = _sample_vram_mib()
                serving_ram = _sample_ram_mib()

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
                stop_payload = json.loads(out_stop)
                assert stop_payload["status"] == "CLEAN_SHUTDOWN", stop_payload
                assert proc.wait(timeout=10.0) == EXIT_OK
                assert not server_discovery_path(state_dir).exists()
                assert not control_token_path(state_dir).exists()

                return {
                    "status_response": status_body,
                    "serving_vram": serving_vram,
                    "serving_ram": serving_ram,
                    "stop_receipt_status": stop_payload["status"],
                }

            sync_results = await anyio.to_thread.run_sync(_verify_and_sync)

            # Confirm persisted PG document and chunk records cleanly via real repositories
            doc_summary: list[dict[str, Any]] = []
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
                        chunk_count = await unit.chunks.count_revision(
                            doc.document_id, doc.current_revision_id
                        )
                        assert chunk_count >= 1
                        doc_summary.append(
                            {
                                "relative_source_path": doc.relative_source_path,
                                "ingestion_status": doc.ingestion_status.value,
                                "chunk_count": chunk_count,
                            }
                        )
            finally:
                await pool.close()

        redis_check = Redis(
            host=redis_host, port=redis_port, db=15, decode_responses=True
        )
        await redis_check.aclose()

        diag = json.loads(diag_file.read_text(encoding="utf-8"))
        assert diag["reranker_not_none"] is True
        assert diag["deepseek_attempted_requests"] == 0
        assert math.isfinite(diag["qwen_vector_norm"])

        evidence = {
            "baseline_vram": baseline_vram,
            "baseline_ram": baseline_ram,
            "serving_vram": sync_results["serving_vram"],
            "serving_ram": sync_results["serving_ram"],
            "model_diagnostics": diag,
            "corpus_digests": digests,
            "corpus_total_bytes": WPB_CORPUS_TOTAL_BYTES,
            "ingested_documents": doc_summary,
            "status_response": sync_results["status_response"],
            "stop_receipt_status": sync_results["stop_receipt_status"],
            "deepseek_http_calls": 0,
        }
        print(f"WPB0_EVIDENCE_JSON={json.dumps(evidence)}")

        out_path = os.environ.get("ATLASRAG_WPB0_EVIDENCE_OUT")
        if out_path:
            Path(out_path).write_text(
                json.dumps(evidence, indent=2) + "\n", encoding="utf-8"
            )


@pytest.mark.asyncio
async def test_s12_wpb1_real_cuda_startup_qualification_deny_all(
    postgres_dsn: str,
    milvus_uri: str,
    tmp_path: Path,
) -> None:
    """Exercise the real WP-B1 startup hook & business composition with deny-all DeepSeek."""
    _require_wpb0_real_prep()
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
            run_dir=None,
            offline_deny_deepseek=True,
        ) as proc:
            base_url = json.loads(
                read_secure_local_file(server_discovery_path(state_dir))
            )["url"]
            ipc_port = int(json.loads(ipc_file.read_text(encoding="utf-8"))["port"])
            ipc = GuardIpcClient(port=ipc_port, token=ipc_token, timeout=30.0)

            def _sync_verify_and_stop() -> dict[str, Any]:
                rc_sync, out_sync, err_sync = _run_cli_with_lock(
                    lock_file,
                    [
                        "sync",
                        "--poll-interval",
                        "0.1",
                        "--state-dir",
                        str(state_dir),
                        "--json",
                    ],
                )
                if rc_sync != EXIT_OK:
                    _run_cli_with_lock(
                        lock_file,
                        [
                            "stop",
                            "--timeout",
                            "10.0",
                            "--state-dir",
                            str(state_dir),
                            "--json",
                        ],
                    )
                    srv_out, srv_err = proc.communicate(timeout=10.0)
                    raise AssertionError(
                        f"sync failed ({rc_sync}): {out_sync}\n{err_sync}\n"
                        f"server_stdout={srv_out}\nserver_stderr={srv_err}"
                    )

                with httpx.Client(
                    base_url=base_url,
                    follow_redirects=False,
                    trust_env=False,
                    timeout=20.0,
                ) as client:
                    live_resp = client.get("/api/v1/health/live")
                    assert live_resp.status_code == 200
                    live_body = live_resp.json()

                    ready_resp = client.get("/api/v1/health/ready")
                    assert ready_resp.status_code == 200
                    ready_body = ready_resp.json()
                    assert ready_body["ready"] is True, ready_body

                    status_resp = client.get("/api/v1/status")
                    assert status_resp.status_code == 200
                    status_body = status_resp.json()

                assert status_body["mode"] == "SERVING", status_body
                assert status_body["ready"] is True, status_body
                assert status_body["knowledge_verified"] is True, status_body
                assert status_body["query_cache"] == "ACTIVE", status_body
                for dep_name in (
                    "postgres",
                    "milvus",
                    "redis",
                    "searxng",
                    "embedding",
                    "reranker",
                ):
                    assert status_body["dependencies"][dep_name] == "HEALTHY", (
                        f"{dep_name} not HEALTHY: {status_body}"
                    )

                ipc_status = ipc.call("status")
                assert ipc_status["guard"]["admitted_attempts"] == 0, ipc_status
                assert ipc_status["guard"]["blocked_attempts"] == 0, ipc_status
                assert ipc_status["guard"]["halted"] is False, ipc_status

                post_load_vram = _sample_vram_mib()
                post_load_ram = _sample_ram_mib()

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
                stop_receipt = json.loads(out_stop)
                assert stop_receipt["status"] == "CLEAN_SHUTDOWN", stop_receipt
                assert proc.wait(timeout=10.0) == EXIT_OK
                assert not server_discovery_path(state_dir).exists()
                assert not control_token_path(state_dir).exists()

                return {
                    "health_live": live_body,
                    "health_ready": ready_body,
                    "status_response": status_body,
                    "post_load_vram": post_load_vram,
                    "post_load_ram": post_load_ram,
                    "stop_receipt": stop_receipt,
                }

            runtime_results = await anyio.to_thread.run_sync(_sync_verify_and_stop)

            doc_summary: list[dict[str, Any]] = []
            total_chunks = 0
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
                        chunk_count = await unit.chunks.count_revision(
                            doc.document_id, doc.current_revision_id
                        )
                        expected_count = EXPECTED_CHUNK_COUNTS[doc.relative_source_path]
                        assert chunk_count == expected_count, (
                            doc.relative_source_path,
                            chunk_count,
                            expected_count,
                        )
                        total_chunks += chunk_count
                        doc_summary.append(
                            {
                                "relative_source_path": doc.relative_source_path,
                                "ingestion_status": doc.ingestion_status.value,
                                "chunk_count": chunk_count,
                            }
                        )
                    assert total_chunks == 13, total_chunks
            finally:
                await pool.close()

        diag = json.loads(diag_file.read_text(encoding="utf-8"))
        startup = diag["startup"]
        assert startup["mode"] == "live"
        assert startup["offline_deny_deepseek"] is True
        assert startup["embedding_class"] == "QwenEmbeddingProvider"
        assert startup["reranker_class"] == "BgeRerankerProvider"
        assert startup["embedding_identity"]["model_id"] == QWEN_MODEL_ID
        assert startup["embedding_identity"]["model_revision"] == QWEN_REVISION
        assert startup["embedding_identity"]["dimension"] == 1024
        assert "cuda" in startup["embedding_identity"]["device"]
        assert startup["reranker_identity"]["model_id"] == BGE_RERANKER_MODEL_ID
        assert startup["reranker_identity"]["model_revision"] == BGE_RERANKER_REVISION
        assert startup["reranker_identity"]["dtype"] == "float16"
        assert startup["reranker_identity"]["max_input_tokens"] == 8192
        assert "cuda" in startup["reranker_identity"]["device"]
        assert startup["model_init_elapsed_seconds"] > 0.0
        assert startup["torch_cuda_allocated_mib"] > 0.0
        assert startup["torch_cuda_reserved_mib"] >= startup["torch_cuda_allocated_mib"]

        guard_snap = diag["guard"]
        assert guard_snap["admitted_attempts"] == 0
        assert guard_snap["total_tokens"] == 0
        assert guard_snap["estimated_cost_usd"] == "0.000000000"
        assert guard_snap["halted"] is False

        from integration.test_stage12_wpb1_acceptance import (
            build_formal_live_acceptance_runtime_config,
        )

        parent_cfg = build_formal_live_acceptance_runtime_config(
            postgres_dsn=postgres_dsn,
            knowledge_directory=knowledge_dir,
            redis_host=redis_host,
            redis_port=redis_port,
            milvus_host=milvus_host,
            milvus_port=milvus_port,
            searxng_url=searxng_url,
            api_key=PLACEHOLDER_API_KEY,
            model_device="cuda",
        )
        assert parent_cfg.part_i.representation_version == "representation-v2"
        parent_manifest = build_frozen_manifest(
            qualified_commit="0" * 40,
            model_device="cuda",
            runtime_config=parent_cfg,
            allow_mock_key=True,
            repo_root=REPO_ROOT,
        )
        assert parent_manifest.acceptance_profile == "local-first-7"
        assert [s["submission_id"] for s in parent_manifest.registered_submissions] == [
            "Sub-1",
            "Sub-2",
            "Sub-3",
            "Sub-4",
            "Sub-5",
            "Sub-7",
            "Sub-8",
        ]
        assert startup["effective_runtime_spec"] == parent_manifest.model_config_spec
        assert runtime_results["status_response"][
            "pipeline_fingerprint"
        ] == pipeline_fingerprint(parent_cfg)
        assert runtime_results["status_response"][
            "runtime_fingerprint"
        ] == runtime_fingerprint(parent_cfg)

        qual_evidence = {
            "baseline_vram": baseline_vram,
            "baseline_ram": baseline_ram,
            "post_load_vram": runtime_results["post_load_vram"],
            "post_load_ram": runtime_results["post_load_ram"],
            "startup_diagnostics": startup,
            "health_live": runtime_results["health_live"],
            "health_ready": runtime_results["health_ready"],
            "status_response": runtime_results["status_response"],
            "corpus_digests": digests,
            "corpus_total_bytes": WPB_CORPUS_TOTAL_BYTES,
            "ingested_documents": doc_summary,
            "total_chunks": total_chunks,
            "guard": guard_snap,
            "stop_receipt": runtime_results["stop_receipt"],
            "paid_admissions": 0,
        }
        print(f"WPB1_STARTUP_QUAL_JSON={json.dumps(qual_evidence)}")
