"""Real headless Chromium E2E tests for Stage 12 Web Demo (OD12-04 Option A)."""

from __future__ import annotations

import asyncio
import contextlib
import importlib
import os
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from stage11.conftest import sample_runtime_config, start_test_coordinator

from atlasrag.application.retrieval import RetrievalExecution
from atlasrag.domain.enums import EvidenceType
from atlasrag.domain.evidence import SourceAnchor
from atlasrag.domain.observation import (
    ObservationStage,
    ProductionObservation,
    current_invocation_id,
)
from atlasrag.domain.requests import UserTurnRequest
from atlasrag.domain.results import (
    FinalLocalCitation,
    FinalResponse,
    FinalWebCitation,
)
from atlasrag.runtime.coordinator import ApplicationCoordinator
from atlasrag.runtime.modes import RuntimeMode
from atlasrag.server.app import create_app
from atlasrag.server.config import ServerConfig
from atlasrag.server.events import InvocationEventBus
from atlasrag.services.cache.session import QueryCacheStatus


def _load_sync_playwright() -> Any:
    if os.environ.get("ATLASRAG_REQUIRE_BROWSER_E2E") != "1":
        pytest.importorskip("playwright.sync_api")
    return importlib.import_module("playwright.sync_api").sync_playwright


sync_playwright = _load_sync_playwright()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@dataclass
class _DemoBackendState:
    event_bus: InvocationEventBus = field(default_factory=InvocationEventBus)
    cache: dict[tuple[str, str, str], FinalResponse] = field(default_factory=dict)
    recorded_requests: list[UserTurnRequest] = field(default_factory=list)
    cancelled_queries: int = 0
    slow_started: asyncio.Event = field(default_factory=asyncio.Event)
    slow_cancelled: asyncio.Event = field(default_factory=asyncio.Event)
    coordinator: ApplicationCoordinator | None = None


@contextlib.contextmanager
def _running_demo_server() -> Iterator[tuple[str, _DemoBackendState]]:
    port = _free_port()
    state = _DemoBackendState()
    runtime_cfg = sample_runtime_config()
    server_cfg = ServerConfig(
        host="127.0.0.1",
        port=port,
        min_manual_refresh_interval_seconds=0.1,
    )

    async def _retrieval_with_facts(req: UserTurnRequest) -> RetrievalExecution:
        state.recorded_requests.append(req)
        inv_id = current_invocation_id()
        filter_key = req.filters.model_dump_json() if req.filters is not None else ""
        cache_key = (req.session_id, req.query, filter_key)

        if req.query == "slow-cancel":
            state.event_bus.observe(
                ProductionObservation(
                    stage=ObservationStage.DENSE,
                    status="OK",
                    invocation_id=inv_id,
                    attempt_index=1,
                )
            )
            state.slow_started.set()
            try:
                await asyncio.sleep(30.0)
            except asyncio.CancelledError:
                state.cancelled_queries += 1
                state.slow_cancelled.set()
                raise

        if cache_key in state.cache and req.query != "xss-adversarial":
            return RetrievalExecution(
                response=state.cache[cache_key],
                cache_status=QueryCacheStatus.HIT,
            )

        for stage, status in (
            (ObservationStage.DENSE, "OK"),
            (ObservationStage.BM25, "OK"),
            (ObservationStage.FUSION, "OK"),
            (ObservationStage.RERANKER, "OK"),
            (ObservationStage.EVIDENCE, "OK"),
            (ObservationStage.SUFFICIENCY, "SUFFICIENT"),
            (ObservationStage.ROUTING, "ANSWER"),
            (ObservationStage.ANSWER, "SUCCESS"),
        ):
            state.event_bus.observe(
                ProductionObservation(
                    stage=stage,
                    status=status,
                    invocation_id=inv_id,
                    attempt_index=1,
                )
            )

        if req.query == "xss-adversarial":
            good_web = FinalWebCitation(
                citation_id="W1",
                title="<img src=x onerror='window.__xss=2'>RFC 6585 HTTP 429",
                url="https://example.org/rfc6585",  # type: ignore[arg-type]
                domain="example.org",
            )
            local_no_anchor = FinalLocalCitation(
                citation_id="L1",
                file_name="<script>window.__xss=1</script>notes.txt",
                relative_source_path="notes.txt",
                evidence_type=EvidenceType.TEXT_PARENT,
                source_anchor=None,
            )
            resp = FinalResponse(
                answer_text=(
                    "# Summary\n\n"
                    "Literal <script>window.__xss=3</script> and "
                    "[badmd](javascript:alert(1)) with `inline` **bold** *em* "
                    "[L1] [W1].\n\n"
                    "- Local item [L1]\n"
                    "- Web item [W1]\n\n"
                    "```text\n<img onerror=alert(1)>\n```"
                ),
                citations=(local_no_anchor, good_web),
            )
            return RetrievalExecution(
                response=resp,
                cache_status=QueryCacheStatus.MISS,
            )

        resp = FinalResponse(
            answer_text=(
                "## Helios Telemetry\n\n"
                "Helios Gateway uses **port 9443** and warms up in `18 seconds` [L1].\n"
            ),
            citations=(
                FinalLocalCitation(
                    citation_id="L1",
                    file_name="01_helios_overview.md",
                    relative_source_path="01_helios_overview.md",
                    evidence_type=EvidenceType.TEXT_PARENT,
                    source_anchor=SourceAnchor(heading="Telemetry & Ports"),
                ),
            ),
        )
        state.cache[cache_key] = resp
        return RetrievalExecution(response=resp, cache_status=QueryCacheStatus.MISS)

    ready_gate = threading.Event()
    server_holder: list[uvicorn.Server] = []

    def _serve_thread() -> None:
        async def _runner() -> None:
            coord, _ = await start_test_coordinator(
                retrieval_with_facts=_retrieval_with_facts
            )
            state.coordinator = coord
            app = create_app(
                runtime_config=runtime_cfg,
                server_config=server_cfg,
                coordinator=coord,
                event_bus=state.event_bus,
            )
            config = uvicorn.Config(
                app=app,
                host="127.0.0.1",
                port=port,
                log_level="warning",
                access_log=False,
            )
            server = uvicorn.Server(config)
            server_holder.append(server)

            async def _notify_ready() -> None:
                while not server.started:
                    await asyncio.sleep(0.02)
                ready_gate.set()

            watcher = asyncio.create_task(_notify_ready())
            try:
                await server.serve()
            finally:
                watcher.cancel()
                await coord.shutdown()

        asyncio.run(_runner())

    thread = threading.Thread(target=_serve_thread, daemon=True)
    thread.start()
    assert ready_gate.wait(timeout=15.0), "Test uvicorn server failed to start"
    try:
        yield f"http://127.0.0.1:{port}", state
    finally:
        if server_holder:
            server_holder[0].should_exit = True
        thread.join(timeout=10.0)


def _attach_error_collectors(page: Any, errors: list[str]) -> None:
    page.on(
        "pageerror",
        lambda exc: errors.append(f"pageerror: {exc}"),
    )
    page.on(
        "console",
        lambda msg: (
            errors.append(f"console.{msg.type}: {msg.text}")
            if msg.type == "error"
            else None
        ),
    )


def _save_screenshot(page: Any, name: str) -> None:
    shot_dir = os.environ.get("ATLASRAG_STAGE12_SCREENSHOT_DIR")
    if shot_dir:
        out = Path(shot_dir)
        out.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(out / f"{name}.png"), full_page=True)


def test_real_chromium_web_demo_flows_and_security() -> None:
    with _running_demo_server() as (base_url, state):
        console_errors: list[str] = []
        network_urls: list[str] = []

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            pw_version = importlib.import_module("importlib.metadata").version(
                "playwright"
            )
            print(
                f"Stage 12 browser test: playwright={pw_version} chromium={browser.version}"
            )
            context = browser.new_context()
            try:
                page_a = context.new_page()
                _attach_error_collectors(page_a, console_errors)
                page_a.on("request", lambda req: network_urls.append(req.url))

                page_a.goto(base_url, wait_until="networkidle")
                page_a.wait_for_function(
                    "() => document.getElementById('session-id-display').textContent.startsWith('web_')"
                )
                assert page_a.locator("#runtime-badge").text_content() == "运行就绪"
                assert page_a.locator("html").get_attribute("lang") == "zh-CN"
                page_a.click("#language-btn")
                assert page_a.locator("#runtime-badge").text_content() == "Ready"
                session_a = page_a.locator("#session-id-display").text_content()
                assert session_a is not None and session_a.startswith("web_")

                # Verify zero sessionStorage/localStorage usage.
                assert page_a.evaluate("() => window.sessionStorage.length") == 0
                assert page_a.evaluate("() => window.localStorage.length") == 0

                # 1. Page A query Q1 (with verbatim spaces + optional filters) -> MISS.
                page_a.locator("#filters-panel summary").click()
                page_a.fill("#filter-file-name", "01_helios_overview.md")
                page_a.select_option("#filter-source-type", "MD")
                raw_q1 = "  What is Helios Gateway telemetry port?  "
                page_a.fill("#query-input", raw_q1)
                page_a.click("#submit-btn")
                page_a.wait_for_function(
                    "() => document.getElementById('query-state-badge').dataset.state === 'Completed'"
                )
                assert page_a.locator("#cache-status-display").text_content() == "MISS"
                assert "port 9443" in (
                    page_a.locator("#answer-body").text_content() or ""
                )
                assert page_a.locator("#progress-list li").count() >= 5
                assert "01_helios_overview.md" in (
                    page_a.locator("#local-citations-list").text_content() or ""
                )
                assert "Heading: Telemetry & Ports" in (
                    page_a.locator("#local-citations-list").text_content() or ""
                )
                trace_a1 = page_a.locator("#trace-id-display").text_content()
                _save_screenshot(page_a, "01_local_rag_miss")

                # Verify verbatim query + filters arrived on backend.
                assert state.recorded_requests[-1].query == raw_q1
                assert state.recorded_requests[-1].filters is not None
                assert (
                    state.recorded_requests[-1].filters.file_name
                    == "01_helios_overview.md"
                )

                # 2. Repeat exact Q1 on Page A -> HIT with zero fabricated retrieval stages.
                page_a.click("#submit-btn")
                page_a.wait_for_function(
                    f"() => document.getElementById('trace-id-display').textContent !== {trace_a1!r} "
                    "&& document.getElementById('query-state-badge').dataset.state === 'Completed'"
                )
                assert page_a.locator("#cache-status-display").text_content() == "HIT"
                assert page_a.locator("#progress-list li").evaluate_all(
                    "(rows) => rows.map((row) => row.dataset.stage)"
                ) == ["ACCEPTED", "CACHE_RETURN"]
                _save_screenshot(page_a, "02_redis_cache_hit")

                # 3. Independent Tab B & opener-opened Tab C get disjoint web_* sessions.
                page_b = context.new_page()
                _attach_error_collectors(page_b, console_errors)
                page_b.goto(base_url, wait_until="networkidle")
                page_b.wait_for_function(
                    "() => document.getElementById('session-id-display').textContent.startsWith('web_')"
                )
                session_b = page_b.locator("#session-id-display").text_content()
                assert session_b is not None and session_b != session_a

                with context.expect_page() as popup_info:
                    page_a.evaluate(f"() => window.open({base_url!r}, '_blank')")
                page_c = popup_info.value
                _attach_error_collectors(page_c, console_errors)
                page_c.wait_for_function(
                    "() => document.getElementById('session-id-display').textContent.startsWith('web_')"
                )
                session_c = page_c.locator("#session-id-display").text_content()
                assert session_c not in {session_a, session_b}
                page_c.close()

                # Page B submits exact Q1 -> MISS then HIT.
                page_b.locator("#filters-panel summary").click()
                page_b.fill("#filter-file-name", "01_helios_overview.md")
                page_b.select_option("#filter-source-type", "MD")
                page_b.fill("#query-input", raw_q1)
                page_b.click("#submit-btn")
                page_b.wait_for_function(
                    "() => document.getElementById('query-state-badge').dataset.state === 'Completed'"
                )
                assert page_b.locator("#cache-status-display").text_content() == "MISS"

                trace_b1 = page_b.locator("#trace-id-display").text_content()
                page_b.click("#submit-btn")
                page_b.wait_for_function(
                    f"() => document.getElementById('trace-id-display').textContent !== {trace_b1!r} "
                    "&& document.getElementById('query-state-badge').dataset.state === 'Completed'"
                )
                assert page_b.locator("#cache-status-display").text_content() == "HIT"
                page_b.close()

                # 4. Reloading Page A creates a fresh server-issued session.
                page_a.reload(wait_until="networkidle")
                page_a.wait_for_function(
                    "() => document.getElementById('session-id-display').textContent.startsWith('web_')"
                )
                page_a.click("#language-btn")
                session_a_reloaded = page_a.locator(
                    "#session-id-display"
                ).text_content()
                assert session_a_reloaded is not None
                assert session_a_reloaded != session_a

                # 5. Adversarial XSS & unsafe URL rendering test.
                page_a.fill("#query-input", "xss-adversarial")
                page_a.click("#submit-btn")
                page_a.wait_for_function(
                    "() => document.getElementById('query-state-badge').dataset.state === 'Completed'"
                )
                assert page_a.evaluate("() => window.__xss") is None
                assert (
                    page_a.locator(
                        "#answer-body script, #answer-body img, #local-citations-list script, #web-citations-list img"
                    ).count()
                    == 0
                )
                assert page_a.locator("#web-citations-list a").count() == 1
                web_link = page_a.locator("#web-citations-list a").first
                assert web_link.get_attribute("href") == "https://example.org/rfc6585"
                assert web_link.get_attribute("rel") == "noopener noreferrer"
                assert web_link.get_attribute("target") == "_blank"
                assert "file://" not in (
                    page_a.locator("#local-citations-list").inner_html()
                )
                # Also verify no fabricated Page/Heading when source_anchor is null.
                local_text = (
                    page_a.locator("#local-citations-list").text_content() or ""
                )
                assert "Page " not in local_text and "Heading:" not in local_text

                # Verify browser blocks javascript: citation URL even if delivered via SSE.
                def _adversarial_url_route(route: Any) -> None:
                    import json as _json

                    body_obj = _json.loads(route.request.post_data or "{}")
                    sid = body_obj["session_id"]
                    sse_body = (
                        f'event: accepted\ndata: {{"trace_id":"t_adv_url","session_id":{_json.dumps(sid)}}}\n\n'
                        f"event: final\ndata: {_json.dumps({'trace_id': 't_adv_url', 'session_id': sid, 'cache_status': 'MISS', 'elapsed_ms': 1.0, 'response': {'answer_text': 'See [W1].', 'citations': [{'citation_id': 'W1', 'source_kind': 'WEB', 'title': 'Bad Link', 'url': 'javascript:alert(1)', 'domain': 'bad.example'}]}})}\n\n"
                    )
                    route.fulfill(
                        status=200,
                        headers={"Content-Type": "text/event-stream"},
                        body=sse_body,
                    )

                page_a.route("**/api/v1/query/stream", _adversarial_url_route)
                page_a.fill("#query-input", "xss-bad-url")
                page_a.click("#submit-btn")
                page_a.wait_for_function(
                    "() => document.getElementById('trace-id-display').textContent === 't_adv_url' "
                    "&& document.getElementById('query-state-badge').dataset.state === 'Completed'"
                )
                assert page_a.locator("#web-citations-list a").count() == 0
                assert "[unsafe URL blocked]" in (
                    page_a.locator("#web-citations-list").text_content() or ""
                )
                page_a.unroute("**/api/v1/query/stream", _adversarial_url_route)
                _save_screenshot(page_a, "03_xss_and_citations")

                # 6. Cancellation via AbortController + immediate resubmit.
                page_a.fill("#query-input", "slow-cancel")
                page_a.click("#submit-btn")
                page_a.wait_for_function(
                    "() => document.getElementById('trace-id-display').textContent !== '—' "
                    "&& document.getElementById('query-state-badge').dataset.state === 'Query in progress'"
                )
                page_a.click("#cancel-btn")
                assert (
                    page_a.locator("#query-state-badge").text_content() == "Cancelled"
                )
                assert "not confirmed settled" in (
                    page_a.locator("#invocation-banner").text_content() or ""
                )
                _save_screenshot(page_a, "04_cancelled_state")

                # Immediately submit follow-up query and confirm recovery + backend cancel.
                page_a.fill("#query-input", "follow-up after cancel")
                page_a.click("#submit-btn")
                page_a.wait_for_function(
                    "() => document.getElementById('query-state-badge').dataset.state === 'Completed'"
                )
                deadline = time.monotonic() + 5.0
                while state.cancelled_queries < 1 and time.monotonic() < deadline:
                    time.sleep(0.05)
                assert state.cancelled_queries >= 1

                # 7. New Session rotates session_id and clears answer view.
                old_sid = page_a.locator("#session-id-display").text_content()
                page_a.click("#new-session-btn")
                page_a.wait_for_function(
                    f"() => document.getElementById('session-id-display').textContent.startsWith('web_') "
                    f"&& document.getElementById('session-id-display').textContent !== {old_sid!r}"
                )
                assert page_a.locator("#query-state-badge").text_content() == "Idle"

                # 8. RuntimeMode transitions (BLOCKED & MAINTENANCE) disable submit.
                assert state.coordinator is not None
                state.coordinator.gate._mode = RuntimeMode.BLOCKED
                page_a.click("#runtime-panel summary")
                page_a.click("#refresh-status-btn")
                page_a.wait_for_function(
                    "() => document.getElementById('runtime-badge').textContent === 'Blocked'"
                )
                assert page_a.locator("#submit-btn").is_disabled()
                _save_screenshot(page_a, "05_blocked_state")

                state.coordinator.gate._mode = RuntimeMode.MAINTENANCE
                time.sleep(0.15)
                page_a.click("#refresh-status-btn")
                page_a.wait_for_function(
                    "() => document.getElementById('runtime-badge').textContent === 'Maintenance'"
                )
                assert page_a.locator("#submit-btn").is_disabled()

                # Zero control-plane URLs accessed by browser.
                assert not any("/api/v1/control" in url for url in network_urls)
                assert console_errors == [], (
                    f"Unexpected browser errors: {console_errors}"
                )
            finally:
                context.close()
                browser.close()
