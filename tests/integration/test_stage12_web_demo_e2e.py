"""Layer C isolated real-infrastructure Stage 12 Web Demo E2E tests."""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from redis.asyncio import Redis

import atlasrag.runtime.ownership as ownership_module
from atlasrag.cli.main import EXIT_OK
from atlasrag.cli.main import main as cli_main
from atlasrag.repositories.postgres.pool import PostgresPool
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

pytestmark = pytest.mark.integration
REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module", autouse=True)
def _require_stage12_ownership() -> None:
    verify_stage10_service_ownership()
    if os.environ.get("ATLASRAG_REQUIRE_BROWSER_E2E") == "1":
        importlib.import_module("playwright.sync_api")


GUIDE_SYNTHETIC = (
    "# AtlasRAG Stage 12 WP-A Synthetic Guide\n\n"
    "## Query Cache Verification\n\n"
    "Version one documents zephyrite-token-stage12 verification in local evidence.\n"
)


def _unused_port() -> int:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@contextmanager
def _spawn_web_demo_server(
    *,
    postgres_dsn: str,
    knowledge_dir: Path,
    redis_host: str,
    redis_port: int,
    milvus_host: str,
    milvus_port: int,
    state_dir: Path,
    lock_file: Path,
    diag_dir: Path,
    port: int,
    answer_text: str,
) -> Iterator[subprocess.Popen[str]]:
    lock_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(lock_file.parent, 0o700)
    diag_dir.mkdir(mode=0o700, parents=True, exist_ok=True)

    runner = f"""
import json
from pathlib import Path
import httpx
from atlasrag.runtime import composition as composition_module
from atlasrag.runtime import ownership as ownership_module
from atlasrag.server.config import ServerConfig
from atlasrag.server.launcher import ServerLauncher
from integration.stage10_helpers import (
    FakeBgeReranker,
    FakeQwenEmbedding,
    HttpMockState,
    build_stage10_runtime_config,
)

ownership_module.canonical_lock_path = lambda: Path({str(lock_file)!r})
diag_dir = Path({str(diag_dir)!r})
state = HttpMockState(answer_text={answer_text!r})
orig_async_client = httpx.AsyncClient

def _handler(request: httpx.Request) -> httpx.Response:
    url_text = str(request.url)
    if "deepseek" in url_text:
        body = json.loads(request.content.decode("utf-8"))
        user_content = body["messages"][1]["content"]
        state.prompts.append(user_content)
        if "UNTRUSTED_EVIDENCE_DATA_JSON" in user_content:
            state.deepseek_generation_calls += 1
            (diag_dir / "gen_calls").write_text(str(state.deepseek_generation_calls))
            payload = json.dumps({{"answer_text": state.answer_text, "used_citation_ids": ["L1"]}})
        else:
            state.deepseek_rewrite_calls += 1
            original_query = json.loads(user_content).get("query", "guide")
            payload = json.dumps({{"retrieval_query": original_query}})
        return httpx.Response(200, json={{"choices": [{{"message": {{"content": payload}}}}]}})
    if "/search" in url_text:
        state.searxng_search_calls += 1
        return httpx.Response(state.searxng_status, json={{"results": []}})
    state.searxng_probe_calls += 1
    return httpx.Response(state.searxng_status, text="ok")

def _factory(**kwargs):
    timeout = kwargs.get("timeout")
    return orig_async_client(
        transport=httpx.MockTransport(_handler),
        timeout=timeout if isinstance(timeout, httpx.Timeout) else httpx.Timeout(10.0),
    )

composition_module.QwenEmbeddingProvider = lambda **_: FakeQwenEmbedding()
composition_module.BgeRerankerProvider = lambda **_: FakeBgeReranker()
httpx.AsyncClient = _factory

cfg = build_stage10_runtime_config(
    postgres_dsn={postgres_dsn!r},
    knowledge_directory=Path({str(knowledge_dir)!r}),
    redis_host={redis_host!r},
    redis_port={redis_port!r},
    milvus_host={milvus_host!r},
    milvus_port={milvus_port!r},
)
server_cfg = ServerConfig(
    host="127.0.0.1",
    port={port!r},
    state_directory={str(state_dir)!r},
    min_manual_refresh_interval_seconds=0.0,
)
code = ServerLauncher(runtime_config=cfg, server_config=server_cfg, log_level="warning").run()
raise SystemExit(code)
"""
    env = dict(os.environ)
    env["PYTHONPATH"] = f"{REPO_ROOT / 'src'}:{REPO_ROOT / 'tests'}:{REPO_ROOT}"
    proc = subprocess.Popen(
        [sys.executable, "-c", runner],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    discovery = server_discovery_path(state_dir)
    deadline = time.monotonic() + 25.0
    try:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out, err = proc.communicate()
                raise AssertionError(
                    f"Stage 12 E2E server exited prematurely ({proc.returncode}): {out}\n{err}"
                )
            if discovery.exists():
                try:
                    raw = json.loads(read_secure_local_file(discovery))
                    if raw.get("pid") == proc.pid:
                        break
                except (OSError, ValueError, json.JSONDecodeError):
                    pass
            time.sleep(0.05)
        assert discovery.exists(), "Timed out waiting for Stage 12 E2E server.json"
        yield proc
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)
        if lock_file.exists():
            assert is_runtime_lock_active(lock_file) is False


def _run_cli_with_lock(lock_file: Path, argv: list[str]) -> int:
    orig_lock_fn = ownership_module.canonical_lock_path
    ownership_module.canonical_lock_path = lambda: lock_file
    try:
        return cli_main(argv, environ={})
    finally:
        ownership_module.canonical_lock_path = orig_lock_fn


def _stop_e2e_cli(
    state_dir: Path, lock_file: Path, proc: subprocess.Popen[str]
) -> None:
    rc = _run_cli_with_lock(
        lock_file,
        ["stop", "--timeout", "15.0", "--state-dir", str(state_dir), "--json"],
    )
    assert rc == EXIT_OK
    assert proc.wait(timeout=5.0) == EXIT_OK
    assert not server_discovery_path(state_dir).exists()
    assert not control_token_path(state_dir).exists()


def _stream_web_query(
    client: httpx.Client,
    *,
    base_url: str,
    session_id: str,
    query: str,
) -> tuple[list[str], list[str], dict[str, Any]]:
    sse_events: list[str] = []
    sse_stages: list[str] = []
    final_sse: dict[str, Any] = {}
    with client.stream(
        "POST",
        "/api/v1/query/stream",
        json={"session_id": session_id, "query": query},
        headers={"Origin": base_url, "X-AtlasRAG-Client": "web"},
    ) as stream_resp:
        assert stream_resp.status_code == 200
        cur_event = ""
        for line in stream_resp.iter_lines():
            if line.startswith("event: "):
                cur_event = line[len("event: ") :]
                sse_events.append(cur_event)
            elif line.startswith("data: "):
                parsed = json.loads(line[len("data: ") :])
                if cur_event == "progress":
                    sse_stages.append(parsed["stage"])
                elif cur_event == "final":
                    final_sse = parsed
    return sse_events, sse_stages, final_sse


@pytest.mark.asyncio
async def test_s12_e2e_web_demo_serving_static_assets_sse_and_redis_cache_isolation(
    postgres_dsn: str,
    milvus_uri: str,
    tmp_path: Path,
) -> None:
    """Layer C: Real PG/Milvus/Redis serving for Stage 12 Web Demo assets, SSE, and session cache."""

    _, (redis_host, redis_port), (milvus_host, milvus_port) = parse_stage10_endpoints()
    knowledge_dir = tmp_path / "kb"
    knowledge_dir.mkdir(mode=0o700)
    (knowledge_dir / "guide.md").write_text(GUIDE_SYNTHETIC, encoding="utf-8")
    state_dir = tmp_path / "state"
    lock_file = tmp_path / "lock" / "runtime.lock"
    diag_dir = tmp_path / "diag"

    async with stage10_isolation_guard(
        redis_host=redis_host, redis_port=redis_port, milvus_uri=milvus_uri
    ):
        with _spawn_web_demo_server(
            postgres_dsn=postgres_dsn,
            knowledge_dir=knowledge_dir,
            redis_host=redis_host,
            redis_port=redis_port,
            milvus_host=milvus_host,
            milvus_port=milvus_port,
            state_dir=state_dir,
            lock_file=lock_file,
            diag_dir=diag_dir,
            port=_unused_port(),
            answer_text="Synthetic Stage 12 guide answer [L1].",
        ) as proc:
            base_url = json.loads(
                read_secure_local_file(server_discovery_path(state_dir))
            )["url"]

            def _exercise_web_demo() -> None:
                assert (
                    _run_cli_with_lock(
                        lock_file,
                        [
                            "sync",
                            "--poll-interval",
                            "0.05",
                            "--state-dir",
                            str(state_dir),
                        ],
                    )
                    == 0
                )

                with httpx.Client(
                    base_url=base_url,
                    follow_redirects=False,
                    trust_env=False,
                    timeout=15.0,
                ) as client:
                    # 1. Three-route static browser bundle & security headers on live atlasrag serve.
                    index_resp = client.get("/")
                    assert index_resp.status_code == 200
                    assert "text/html" in index_resp.headers["content-type"]
                    assert "Content-Security-Policy" in index_resp.headers
                    assert index_resp.headers["Cache-Control"] == "no-store"
                    assert index_resp.headers["X-Content-Type-Options"] == "nosniff"
                    assert index_resp.headers["Referrer-Policy"] == "no-referrer"
                    assert "zephyrite-token-stage12" not in index_resp.text

                    css_resp = client.get("/static/app.css")
                    assert css_resp.status_code == 200
                    assert "text/css" in css_resp.headers["content-type"]
                    assert css_resp.headers["Cache-Control"] == "no-store"

                    js_resp = client.get("/static/app.js")
                    assert js_resp.status_code == 200
                    assert "javascript" in js_resp.headers["content-type"]
                    assert js_resp.headers["Cache-Control"] == "no-store"

                    assert client.get("/static/../app.py").status_code == 404
                    assert (
                        client.get(
                            "/",
                            headers={"Host": "evil.example:8000"},
                        ).status_code
                        == 403
                    )

                    # 2. Readiness and runtime dependencies healthy.
                    status_body = client.get("/api/v1/status").json()
                    assert status_body["ready"] is True
                    assert status_body["query_cache"] == "ACTIVE"
                    assert status_body["dependencies"]["postgres"] == "HEALTHY"
                    assert status_body["dependencies"]["milvus"] == "HEALTHY"
                    assert status_body["dependencies"]["redis"] == "HEALTHY"

                    # 3. Independent web sessions & real Redis Query Cache MISS -> HIT via SSE.
                    s1 = client.post(
                        "/api/v1/sessions",
                        json={"client_kind": "web"},
                        headers={"Origin": base_url, "X-AtlasRAG-Client": "web"},
                    ).json()["session_id"]
                    s2 = client.post(
                        "/api/v1/sessions",
                        json={"client_kind": "web"},
                        headers={"Origin": base_url, "X-AtlasRAG-Client": "web"},
                    ).json()["session_id"]
                    assert s1 != s2

                    events_1, stages_1, final_1 = _stream_web_query(
                        client,
                        base_url=base_url,
                        session_id=s1,
                        query="Explain zephyrite-token-stage12",
                    )
                    assert events_1[0] == "accepted"
                    assert events_1[-1] == "final"
                    assert final_1["cache_status"] == "MISS"
                    assert set(final_1["response"].keys()) == {
                        "answer_text",
                        "citations",
                    }
                    assert any(
                        c["citation_id"] == "L1"
                        for c in final_1["response"]["citations"]
                    )
                    gen_after_miss = int((diag_dir / "gen_calls").read_text())

                    events_2, stages_2, final_2 = _stream_web_query(
                        client,
                        base_url=base_url,
                        session_id=s1,
                        query="Explain zephyrite-token-stage12",
                    )
                    assert events_2[0] == "accepted"
                    assert events_2[-1] == "final"
                    assert final_2["cache_status"] == "HIT"
                    assert final_2["trace_id"] != final_1["trace_id"]
                    assert not any(
                        st in {"DENSE", "BM25", "RERANKER", "ANSWER"} for st in stages_2
                    )
                    assert int((diag_dir / "gen_calls").read_text()) == gen_after_miss

                    # 4. Separate web session s2 sees MISS then HIT (session isolation).
                    _, _, final_s2_miss = _stream_web_query(
                        client,
                        base_url=base_url,
                        session_id=s2,
                        query="Explain zephyrite-token-stage12",
                    )
                    assert final_s2_miss["cache_status"] == "MISS"
                    gen_after_s2_miss = int((diag_dir / "gen_calls").read_text())
                    assert gen_after_s2_miss > gen_after_miss

                    _, _, final_s2_hit = _stream_web_query(
                        client,
                        base_url=base_url,
                        session_id=s2,
                        query="Explain zephyrite-token-stage12",
                    )
                    assert final_s2_hit["cache_status"] == "HIT"
                    assert (
                        int((diag_dir / "gen_calls").read_text()) == gen_after_s2_miss
                    )

                    # 5. Optional real headless Chromium drive against live PG/Milvus/Redis server when required.
                    if os.environ.get("ATLASRAG_REQUIRE_BROWSER_E2E") == "1":
                        pw_mod = importlib.import_module("playwright.sync_api")
                        sync_playwright = pw_mod.sync_playwright
                        pw_version = importlib.import_module(
                            "importlib.metadata"
                        ).version("playwright")

                        with sync_playwright() as pw:
                            browser = pw.chromium.launch(headless=True)
                            print(
                                f"Stage 12 integration browser: playwright={pw_version} chromium={browser.version}"
                            )
                            context = browser.new_context()
                            page_a = context.new_page()
                            page_b = context.new_page()
                            console_errors: list[str] = []
                            page_errors: list[str] = []
                            for pg in (page_a, page_b):
                                pg.on(
                                    "console",
                                    lambda msg: (
                                        console_errors.append(msg.text)
                                        if msg.type == "error"
                                        else None
                                    ),
                                )
                                pg.on(
                                    "pageerror",
                                    lambda exc: page_errors.append(str(exc)),
                                )

                            query_q = "Explain zephyrite-token-stage12"

                            # Page A / Session A: Q -> MISS, exact Q -> HIT
                            page_a.goto(base_url, wait_until="networkidle")
                            page_a.wait_for_function(
                                "() => document.querySelector('#runtime-badge')?.textContent?.trim() === 'Ready' && document.querySelector('#session-id-display')?.textContent?.startsWith('web_')"
                            )
                            session_a = page_a.locator(
                                "#session-id-display"
                            ).inner_text()
                            page_a.fill("#query-input", query_q)
                            page_a.click("#submit-btn")
                            page_a.wait_for_function(
                                "() => document.querySelector('#query-state-badge')?.textContent?.trim() === 'Completed'"
                            )
                            assert (
                                page_a.locator("#session-id-display").inner_text()
                                == session_a
                            )
                            assert (
                                page_a.locator("#cache-status-display").inner_text()
                                == "MISS"
                            )
                            trace_a1 = page_a.locator("#trace-id-display").inner_text()
                            assert "L1" in (
                                page_a.locator("#local-citations-list").inner_text()
                            )
                            assert "guide.md" in (
                                page_a.locator("#local-citations-list").inner_text()
                            )
                            gen_after_a_miss = int((diag_dir / "gen_calls").read_text())
                            assert gen_after_a_miss > gen_after_s2_miss

                            page_a.click("#submit-btn")
                            page_a.wait_for_function(
                                """(prevTrace) => {
                                    const badge = document.querySelector('#query-state-badge')?.textContent?.trim();
                                    const trace = document.querySelector('#trace-id-display')?.textContent?.trim();
                                    return badge === 'Completed' && trace && trace !== prevTrace;
                                }""",
                                arg=trace_a1,
                            )
                            assert (
                                page_a.locator("#session-id-display").inner_text()
                                == session_a
                            )
                            assert (
                                page_a.locator("#cache-status-display").inner_text()
                                == "HIT"
                            )
                            trace_a2 = page_a.locator("#trace-id-display").inner_text()
                            assert trace_a2 != trace_a1
                            assert "L1" in (
                                page_a.locator("#local-citations-list").inner_text()
                            )
                            assert "guide.md" in (
                                page_a.locator("#local-citations-list").inner_text()
                            )
                            assert (
                                int((diag_dir / "gen_calls").read_text())
                                == gen_after_a_miss
                            )
                            progress_a_hit = page_a.locator(
                                "#progress-list li"
                            ).all_text_contents()
                            assert not any(
                                st in item
                                for item in progress_a_hit
                                for st in ("DENSE", "BM25", "RERANKER", "ANSWER")
                            )

                            # Page B / Session B (second real browser tab): exact Q -> MISS, exact Q -> HIT
                            page_b.goto(base_url, wait_until="networkidle")
                            page_b.wait_for_function(
                                "() => document.querySelector('#runtime-badge')?.textContent?.trim() === 'Ready' && document.querySelector('#session-id-display')?.textContent?.startsWith('web_')"
                            )
                            session_b = page_b.locator(
                                "#session-id-display"
                            ).inner_text()
                            assert session_b != session_a
                            assert (
                                page_a.locator("#session-id-display").inner_text()
                                == session_a
                            )

                            page_b.fill("#query-input", query_q)
                            page_b.click("#submit-btn")
                            page_b.wait_for_function(
                                "() => document.querySelector('#query-state-badge')?.textContent?.trim() === 'Completed'"
                            )
                            assert (
                                page_b.locator("#session-id-display").inner_text()
                                == session_b
                            )
                            assert (
                                page_b.locator("#cache-status-display").inner_text()
                                == "MISS"
                            )
                            trace_b1 = page_b.locator("#trace-id-display").inner_text()
                            assert trace_b1 not in {trace_a1, trace_a2}
                            assert "L1" in (
                                page_b.locator("#local-citations-list").inner_text()
                            )
                            assert "guide.md" in (
                                page_b.locator("#local-citations-list").inner_text()
                            )
                            gen_after_b_miss = int((diag_dir / "gen_calls").read_text())
                            assert gen_after_b_miss > gen_after_a_miss

                            page_b.click("#submit-btn")
                            page_b.wait_for_function(
                                """(prevTrace) => {
                                    const badge = document.querySelector('#query-state-badge')?.textContent?.trim();
                                    const trace = document.querySelector('#trace-id-display')?.textContent?.trim();
                                    return badge === 'Completed' && trace && trace !== prevTrace;
                                }""",
                                arg=trace_b1,
                            )
                            assert (
                                page_b.locator("#session-id-display").inner_text()
                                == session_b
                            )
                            assert (
                                page_b.locator("#cache-status-display").inner_text()
                                == "HIT"
                            )
                            trace_b2 = page_b.locator("#trace-id-display").inner_text()
                            assert trace_b2 not in {trace_a1, trace_a2, trace_b1}
                            assert "L1" in (
                                page_b.locator("#local-citations-list").inner_text()
                            )
                            assert "guide.md" in (
                                page_b.locator("#local-citations-list").inner_text()
                            )
                            assert (
                                int((diag_dir / "gen_calls").read_text())
                                == gen_after_b_miss
                            )
                            progress_b_hit = page_b.locator(
                                "#progress-list li"
                            ).all_text_contents()
                            assert not any(
                                st in item
                                for item in progress_b_hit
                                for st in ("DENSE", "BM25", "RERANKER", "ANSWER")
                            )

                            assert console_errors == []
                            assert page_errors == []
                            context.close()
                            browser.close()

            await asyncio.to_thread(_exercise_web_demo)
            _stop_e2e_cli(state_dir, lock_file, proc)

            # Confirm PostgreSQL corpus and Redis cache keys actually persisted in real infra.
            pool = PostgresPool(postgres_dsn)
            await pool.open()
            try:
                async with PostgresUnitOfWork(pool) as uow:
                    assert uow._connection is not None
                    async with uow._connection.cursor() as cur:
                        await cur.execute(
                            "SELECT count(*) AS doc_count FROM documents WHERE current_revision_id IS NOT NULL"
                        )
                        row = await cur.fetchone()
                        assert row is not None and int(row["doc_count"]) == 1
            finally:
                await pool.close()

            redis_client = Redis(
                host=redis_host, port=redis_port, decode_responses=True
            )
            try:
                keys = await redis_client.keys("atlasrag:query:*")
                min_keys = (
                    4 if os.environ.get("ATLASRAG_REQUIRE_BROWSER_E2E") == "1" else 2
                )
                assert len(keys) >= min_keys
            finally:
                await redis_client.aclose()
