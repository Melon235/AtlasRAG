"""Offline qualification suite (15 scenarios) for Stage 12 WP-B0 budget guard."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from atlasrag.application.answer import AnswerRunner
from atlasrag.config.models import ModelConfig
from atlasrag.domain.answer import AnswerInput, AnswerLocalEvidence
from atlasrag.domain.enums import (
    AnswerExecutionOutcome,
    EvidenceType,
    LocalAnswerEvidenceStatus,
)
from atlasrag.domain.errors import ErrorCode
from atlasrag.domain.evidence import LocalEvidence, LocalProvenance, SourceAnchor
from atlasrag.domain.requests import UserTurnRequest
from atlasrag.graphs.answer.subgraph import AnswerServices
from atlasrag.providers.generation.deepseek import (
    DeepSeekGenerationProvider,
    DeepSeekQueryRewriteProvider,
)
from atlasrag.services.answer.citations import CitationResolver
from atlasrag.services.answer.compression import IdentityCompression
from atlasrag.services.answer.generation_input import (
    GenerationInput,
    GenerationInputBuilder,
)
from atlasrag.services.answer.profile import AnswerProfile
from atlasrag.services.answer.review import OutputReviewService
from atlasrag.services.rag_core.query import QueryConstructionService
from stage12.wpb_harness import (
    DEFAULT_DEEPSEEK_PRICING,
    PLACEHOLDER_API_KEY,
    WPB_CORPUS_TOTAL_BYTES,
    WPB_REGISTERED_SUBMISSIONS,
    BudgetGuardBlockedError,
    BudgetGuardConfig,
    DenyAllDeepSeekTransport,
    GuardedDeepSeekTransport,
    OwnerAuthorizationError,
    PreSendCancellationBarrier,
    RealExecutionAuthorization,
    assert_paid_execution_authorized,
    create_non_retrying_deepseek_transport,
    materialize_synthetic_corpus,
    verify_synthetic_corpus,
)

_DEEPSEEK_CHAT_URL = "https://api.deepseek.com/v1/chat/completions"


def _model_config() -> ModelConfig:
    return ModelConfig(
        embedding_model_id="Qwen/Qwen3-Embedding-0.6B",
        embedding_model_revision="97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
        embedding_tokenizer_id="Qwen/Qwen3-Embedding-0.6B",
        embedding_tokenizer_revision="97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3",
        reranker_model_id="BAAI/bge-reranker-v2-m3",
        reranker_model_revision="953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e",
        query_model_id="deepseek-flash",
        query_model_revision="2026-12-01",
        generation_model_id="deepseek-flash",
        generation_model_revision="2026-12-01",
        deepseek_api_key=SecretStr("test-key"),
        model_device="cpu",
    )


def _usage_payload(
    *,
    prompt_tokens: int = 100,
    completion_tokens: int = 50,
    cache_hit: int | None = None,
    reasoning_tokens: int | None = None,
    content_obj: dict[str, Any] | None = None,
) -> dict[str, Any]:
    usage: dict[str, Any] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }
    if cache_hit is not None:
        usage["prompt_cache_hit_tokens"] = cache_hit
        usage["prompt_cache_miss_tokens"] = prompt_tokens - cache_hit
    if reasoning_tokens is not None:
        usage["completion_tokens_details"] = {"reasoning_tokens": reasoning_tokens}
    content = content_obj or {
        "retrieval_query": "Helios Gateway telemetry port",
    }
    return {
        "id": "cmpl-test",
        "choices": [{"message": {"content": json.dumps(content)}}],
        "usage": usage,
    }


def _make_deepseek_post_request(
    *,
    url: str = _DEEPSEEK_CHAT_URL,
    method: str = "POST",
    model: str = "deepseek-flash",
    headers: dict[str, str] | None = None,
    prompt_marker: str = "What port is Helios Gateway using?",
) -> httpx.Request:
    return httpx.Request(
        method,
        url,
        headers=headers or {"Authorization": "Bearer test-dummy-key"},
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt_marker}],
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "stream": False,
        },
    )


def _sample_local_evidence() -> AnswerLocalEvidence:
    return AnswerLocalEvidence(
        citation_id="L1",
        evidence=LocalEvidence(
            evidence_type=EvidenceType.TEXT_PARENT,
            context_id="ctx-1",
            document_id="doc-1",
            revision_id="rev-1",
            content="gRPC Telemetry runs on port 9443.",
            provenance=LocalProvenance(
                file_name="01_helios_overview.md",
                relative_source_path="01_helios_overview.md",
                section_path=("Telemetry & Ports",),
                source_anchor=SourceAnchor(heading="Telemetry & Ports"),
            ),
        ),
    )


@pytest.mark.asyncio
async def test_01_paid_execution_fails_closed_without_owner_authorization() -> None:
    """Default PENDING_OWNER_APPROVAL and DenyAllDeepSeekTransport fail closed."""
    with pytest.raises(OwnerAuthorizationError, match="PENDING_OWNER_APPROVAL"):
        assert_paid_execution_authorized(RealExecutionAuthorization())

    with pytest.raises(
        OwnerAuthorizationError, match="explicit owner approval reference"
    ):
        assert_paid_execution_authorized(
            RealExecutionAuthorization(
                approved=True,
                allow_paid_deepseek=True,
                approval_reference="PENDING_OWNER_APPROVAL",
                pricing_confirmed_at_utc="2026-12-01T08:45:00Z",
                api_key="sk-real-key-here",
            )
        )

    with pytest.raises(OwnerAuthorizationError, match="non-placeholder"):
        assert_paid_execution_authorized(
            RealExecutionAuthorization(
                approved=True,
                allow_paid_deepseek=True,
                approval_reference="OWNER-2026-12-01-WPB",
                pricing_confirmed_at_utc="2026-12-01T08:45:00Z",
                api_key=PLACEHOLDER_API_KEY,
            )
        )

    with pytest.raises(OwnerAuthorizationError, match="sanitized-content"):
        assert_paid_execution_authorized(
            RealExecutionAuthorization(
                approved=True,
                allow_paid_deepseek=True,
                approval_reference="OWNER-2026-12-01-WPB",
                pricing_confirmed_at_utc="2026-12-01T08:45:00Z",
                web_evidence_strategy="summary",
                api_key="sk-live-approved",
            )
        )

    deny_transport = DenyAllDeepSeekTransport()
    async with httpx.AsyncClient(transport=deny_transport) as client:
        with pytest.raises(BudgetGuardBlockedError) as exc_info:
            await client.send(_make_deepseek_post_request())
    assert exc_info.value.reason == "DENY_ALL_TRANSPORT"
    assert exc_info.value.code == ErrorCode.RESOURCE_EXHAUSTED
    assert deny_transport.attempted_requests == 1


@pytest.mark.asyncio
async def test_02_24_admitted_succeed_and_25th_blocked_pre_wire() -> None:
    """Exactly 24 admitted calls succeed; 25th is blocked pre-wire with 0 bytes sent."""
    wire_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(
            200, json=_usage_payload(prompt_tokens=10, completion_tokens=5)
        )

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard) as client:
        for _ in range(24):
            resp = await client.send(_make_deepseek_post_request())
            assert resp.status_code == 200
        with pytest.raises(BudgetGuardBlockedError) as exc_info:
            await client.send(_make_deepseek_post_request())

    assert exc_info.value.reason == "MAX_ADMITTED_ATTEMPTS_REACHED"
    assert wire_calls == 24
    snap = guard.snapshot()
    assert snap.admitted_attempts == 24
    assert snap.blocked_attempts == 1
    assert snap.halted is True
    assert snap.halt_reason == "MAX_ADMITTED_ATTEMPTS_REACHED"
    assert snap.entries[-1].usage_status == "BLOCKED_PRE_SEND"


@pytest.mark.asyncio
async def test_03_40000_token_threshold_halts_subsequent_calls() -> None:
    """Crossing 40,000 cumulative tokens completes in-flight response then halts next call."""
    wire_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(
            200, json=_usage_payload(prompt_tokens=15_000, completion_tokens=5_000)
        )

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard) as client:
        r1 = await client.send(_make_deepseek_post_request())
        assert r1.status_code == 200
        assert not guard.snapshot().halted
        r2 = await client.send(_make_deepseek_post_request())
        assert r2.status_code == 200
        assert guard.snapshot().halted is True
        with pytest.raises(BudgetGuardBlockedError, match="GUARD_ALREADY_HALTED"):
            await client.send(_make_deepseek_post_request())

    assert wire_calls == 2
    snap = guard.snapshot()
    assert snap.total_tokens == 40_000
    assert snap.halt_reason == "TOKEN_THRESHOLD_REACHED"
    assert snap.blocked_attempts == 1


@pytest.mark.asyncio
async def test_04_estimated_cost_threshold_peak_and_off_peak() -> None:
    """Verify exact Decimal USD pricing on peak & off-peak tiers and $0.10 halt."""
    off_peak_guard = GuardedDeepSeekTransport(
        httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json=_usage_payload(
                    prompt_tokens=1_000_000,
                    completion_tokens=0,
                    cache_hit=500_000,
                    reasoning_tokens=0,
                ),
            )
        ),
        BudgetGuardConfig(
            max_total_tokens=10_000_000,
            max_estimated_cost_usd=Decimal("0.10"),
            pricing_tier="off_peak",
        ),
    )
    # 500k * 0.003 / 1M + 500k * 0.15 / 1M = 0.0015 + 0.075 = 0.0765 (< 0.10)
    async with httpx.AsyncClient(transport=off_peak_guard) as client:
        await client.send(_make_deepseek_post_request())
    assert off_peak_guard.snapshot().estimated_cost_usd == "0.076500000"
    assert off_peak_guard.snapshot().halted is False

    # Peak tier exceeding $0.10: 50,000 output tokens @ $1.20/1M = $0.060; 2 calls = $0.120 >= $0.10
    wire_calls = 0

    def peak_handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(
            200,
            json=_usage_payload(
                prompt_tokens=0,
                completion_tokens=50_000,
                cache_hit=0,
                reasoning_tokens=10_000,
            ),
        )

    peak_guard = GuardedDeepSeekTransport(
        httpx.MockTransport(peak_handler),
        BudgetGuardConfig(
            max_total_tokens=500_000,
            max_estimated_cost_usd=Decimal("0.10"),
            pricing_tier="peak",
            pricing=DEFAULT_DEEPSEEK_PRICING,
        ),
    )
    async with httpx.AsyncClient(transport=peak_guard) as client:
        await client.send(_make_deepseek_post_request())
        assert Decimal(peak_guard.snapshot().estimated_cost_usd) == Decimal(
            "0.060000000"
        )
        assert peak_guard.snapshot().halted is False
        await client.send(_make_deepseek_post_request())
        assert Decimal(peak_guard.snapshot().estimated_cost_usd) == Decimal(
            "0.120000000"
        )
        assert peak_guard.snapshot().halted is True
        with pytest.raises(BudgetGuardBlockedError):
            await client.send(_make_deepseek_post_request())

    assert wire_calls == 2
    assert peak_guard.snapshot().halt_reason == "COST_THRESHOLD_REACHED"
    assert peak_guard.snapshot().entries[0].reasoning_tokens == 10_000


@pytest.mark.parametrize(
    "bad_body",
    [
        b"not-json",
        json.dumps({"choices": []}).encode(),
        json.dumps({"usage": {"prompt_tokens": 10, "completion_tokens": 5}}).encode(),
        json.dumps(
            {
                "usage": {
                    "prompt_tokens": True,
                    "completion_tokens": 5,
                    "total_tokens": 6,
                }
            }
        ).encode(),
        json.dumps(
            {"usage": {"prompt_tokens": -1, "completion_tokens": 5, "total_tokens": 4}}
        ).encode(),
        json.dumps(
            {"usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 99}}
        ).encode(),
        json.dumps(
            {
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                    "completion_tokens_details": {"reasoning_tokens": 99},
                }
            }
        ).encode(),
    ],
)
@pytest.mark.asyncio
async def test_05_missing_or_malformed_usage_marks_usage_unknown_and_halts(
    bad_body: bytes,
) -> None:
    """Missing/malformed usage on HTTP 200 fails closed with USAGE_UNKNOWN and halts."""
    wire_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(
            200, content=bad_body, headers={"Content-Type": "application/json"}
        )

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard) as client:
        with pytest.raises(BudgetGuardBlockedError) as exc_info:
            await client.send(_make_deepseek_post_request())
        with pytest.raises(BudgetGuardBlockedError):
            await client.send(_make_deepseek_post_request())

    assert exc_info.value.usage_status == "USAGE_UNKNOWN"
    assert wire_calls == 1
    assert guard.snapshot().usage_unknown is True
    assert guard.snapshot().halted is True


@pytest.mark.parametrize("status_code", [401, 402, 403])
@pytest.mark.asyncio
async def test_06_http_auth_and_billing_errors_halt_without_retry(
    status_code: int,
) -> None:
    """HTTP 401/402/403 from DeepSeekGenerationProvider halts cleanly with zero retries."""
    wire_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(status_code, json={"error": {"message": "rejected"}})

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    answer_input = AnswerInput(
        original_query="What port?",
        local_evidence_status=LocalAnswerEvidenceStatus.SUFFICIENT,
        local_evidence=(_sample_local_evidence(),),
    )
    gen_input: GenerationInput = GenerationInputBuilder(profile=AnswerProfile()).build(
        answer_input
    )

    async with httpx.AsyncClient(transport=guard) as client:
        provider = DeepSeekGenerationProvider(
            client=client,
            api_key=SecretStr("test-key"),
            model_id="deepseek-flash",
            endpoint=_DEEPSEEK_CHAT_URL,
            max_retries=2,
        )
        with pytest.raises(BudgetGuardBlockedError):
            await provider.generate(gen_input)
    assert wire_calls == 1
    assert guard.snapshot().halted is True
    assert guard.snapshot().entries[0].http_status == status_code


@pytest.mark.parametrize("failure_mode", ["429", "500", "timeout", "connect_error"])
@pytest.mark.asyncio
async def test_07_429_500_timeout_and_connect_error_halt_without_retry_storm(
    failure_mode: str,
) -> None:
    """Real DeepSeek providers + QueryConstructionService emit only 1 attempt on error."""
    wire_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        if failure_mode == "429":
            return httpx.Response(429, json={"error": "rate_limit"})
        if failure_mode == "500":
            return httpx.Response(500, json={"error": "server_error"})
        if failure_mode == "timeout":
            raise httpx.ReadTimeout("simulated timeout", request=request)
        raise httpx.ConnectError("simulated connect failure", request=request)

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard) as client:
        rewrite_provider = DeepSeekQueryRewriteProvider(
            client=client,
            api_key=SecretStr("test-key"),
            model_id="deepseek-flash",
            endpoint=_DEEPSEEK_CHAT_URL,
            max_retries=1,
        )
        service = QueryConstructionService(
            provider=rewrite_provider,
            clock=lambda: datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
            max_attempts=3,
        )
        with pytest.raises(BudgetGuardBlockedError):
            await service.construct(
                UserTurnRequest(
                    session_id="web_test",
                    query="What port is Helios Gateway using?",
                )
            )
        with pytest.raises(BudgetGuardBlockedError):
            await service.construct(
                UserTurnRequest(
                    session_id="web_test",
                    query="Second attempt after halt",
                )
            )

    assert wire_calls == 1
    assert guard.snapshot().halted is True
    assert guard.snapshot().usage_unknown is True


@pytest.mark.asyncio
async def test_08_unread_stream_and_oversized_response_handled_safely() -> None:
    """Guard safely reads async byte streams and enforces max_response_bytes."""

    class _StreamBody(httpx.AsyncByteStream):
        def __init__(self, chunks: list[bytes]) -> None:
            self._chunks = chunks
            self.closed = False

        async def __aiter__(self) -> AsyncIterator[bytes]:
            for chunk in self._chunks:
                yield chunk

        async def aclose(self) -> None:
            self.closed = True

    stream_a = _StreamBody(
        [
            b'{"id":"1","usage":{"prompt_tokens":3,"completion_tokens":',
            b'2,"total_tokens":5}}',
        ]
    )
    stream_b = _StreamBody([b"x" * 256, b"y" * 256])
    idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal idx
        idx += 1
        if idx == 1:
            return httpx.Response(200, stream=stream_a)
        return httpx.Response(200, stream=stream_b)

    guard = GuardedDeepSeekTransport(
        httpx.MockTransport(handler),
        BudgetGuardConfig(max_response_bytes=300),
    )
    async with httpx.AsyncClient(transport=guard) as client:
        resp = await client.send(_make_deepseek_post_request())
        assert resp.json()["usage"]["total_tokens"] == 5
        assert stream_a.closed is True

        with pytest.raises(BudgetGuardBlockedError) as exc_info:
            await client.send(_make_deepseek_post_request())
        assert exc_info.value.reason == "USAGE_UNKNOWN_RESPONSE_TOO_LARGE"
        assert stream_b.closed is True


@pytest.mark.parametrize(
    ("url", "method", "model", "expected_reason"),
    [
        (
            "https://evil.example.com/v1/chat/completions",
            "POST",
            "deepseek-flash",
            "UNAPPROVED_HOST",
        ),
        (
            "http://api.deepseek.com/v1/chat/completions",
            "POST",
            "deepseek-flash",
            "UNAPPROVED_SCHEME",
        ),
        (_DEEPSEEK_CHAT_URL, "GET", "deepseek-flash", "UNAPPROVED_METHOD"),
        (
            "https://api.deepseek.com/v1/models",
            "POST",
            "deepseek-flash",
            "UNAPPROVED_PATH",
        ),
        (_DEEPSEEK_CHAT_URL, "POST", "deepseek-chat", "UNAPPROVED_MODEL"),
    ],
)
@pytest.mark.asyncio
async def test_09_allowlist_blocks_unapproved_targets_and_models_pre_wire(
    url: str,
    method: str,
    model: str,
    expected_reason: str,
) -> None:
    """Allowlist rejects wrong host, scheme, method, path, or model pre-send."""
    wire_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(200, json=_usage_payload())

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard) as client:
        with pytest.raises(BudgetGuardBlockedError) as exc_info:
            await client.send(
                _make_deepseek_post_request(url=url, method=method, model=model)
            )

    assert exc_info.value.reason == expected_reason
    assert wire_calls == 0
    assert guard.snapshot().admitted_attempts == 0
    assert guard.snapshot().blocked_attempts == 1


@pytest.mark.asyncio
async def test_10_cancellation_before_vs_after_admission() -> None:
    """Pre-send barrier cancel leaves 0 calls & guard unhalted; in-flight cancel halts."""
    wire_calls = 0
    in_flight_started = asyncio.Event()

    def ok_handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(
            200, json=_usage_payload(prompt_tokens=20, completion_tokens=10)
        )

    guard_a = GuardedDeepSeekTransport(httpx.MockTransport(ok_handler))
    barrier = PreSendCancellationBarrier(guard_a)
    barrier.arm_next_request()

    async with httpx.AsyncClient(transport=barrier) as client:
        task = asyncio.create_task(client.send(_make_deepseek_post_request()))
        await barrier.arrived.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        recovered = await client.send(_make_deepseek_post_request())
        assert recovered.status_code == 200

    assert wire_calls == 1
    assert guard_a.snapshot().admitted_attempts == 1
    assert guard_a.snapshot().halted is False

    class _StallingTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            in_flight_started.set()
            await asyncio.sleep(10)
            return httpx.Response(200, json=_usage_payload())

    guard_b = GuardedDeepSeekTransport(_StallingTransport())
    async with httpx.AsyncClient(transport=guard_b) as client:
        task_b = asyncio.create_task(client.send(_make_deepseek_post_request()))
        await in_flight_started.wait()
        task_b.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task_b
        with pytest.raises(BudgetGuardBlockedError):
            await client.send(_make_deepseek_post_request())

    snap_b = guard_b.snapshot()
    assert snap_b.usage_unknown is True
    assert snap_b.halted is True
    assert snap_b.entries[0].usage_status == "USAGE_UNKNOWN"


@pytest.mark.asyncio
async def test_11_halt_flag_never_resets_within_run() -> None:
    """Once halted on an error, subsequent valid calls remain blocked."""
    call_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            return httpx.Response(200, json={"usage": None})
        return httpx.Response(200, json=_usage_payload())

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard) as client:
        with pytest.raises(BudgetGuardBlockedError):
            await client.send(_make_deepseek_post_request())
        for _ in range(3):
            with pytest.raises(BudgetGuardBlockedError, match="GUARD_ALREADY_HALTED"):
                await client.send(_make_deepseek_post_request())

    assert call_idx == 1
    assert guard.snapshot().blocked_attempts == 3


@pytest.mark.asyncio
async def test_12_concurrent_admission_race_enforces_exact_cap() -> None:
    """Concurrent requests racing on admission cap never exceed max_admitted_attempts."""
    wire_calls = 0

    async def async_handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        await asyncio.sleep(0.01)
        return httpx.Response(
            200, json=_usage_payload(prompt_tokens=10, completion_tokens=5)
        )

    guard = GuardedDeepSeekTransport(
        httpx.MockTransport(async_handler),
        BudgetGuardConfig(max_admitted_attempts=4),
    )
    async with httpx.AsyncClient(transport=guard) as client:
        results = await asyncio.gather(
            *(client.send(_make_deepseek_post_request()) for _ in range(10)),
            return_exceptions=True,
        )

    ok_count = sum(1 for item in results if isinstance(item, httpx.Response))
    blocked_count = sum(
        1 for item in results if isinstance(item, BudgetGuardBlockedError)
    )
    assert ok_count == 4
    assert blocked_count == 6
    assert wire_calls == 4
    assert guard.snapshot().admitted_attempts == 4
    assert guard.snapshot().blocked_attempts == 6
    assert guard.snapshot().halted is True


@pytest.mark.asyncio
async def test_13_end_to_end_real_providers_with_mock_transport_within_budget() -> None:
    """Real DeepSeek providers + QueryConstructionService + AnswerRunner under guard."""
    wire_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        body = json.loads(request.content.decode("utf-8"))
        assert body["model"] == "deepseek-flash"
        assert body["thinking"] == {"type": "disabled"}
        user_msg = body["messages"][-1]["content"]
        if "UNTRUSTED_EVIDENCE_DATA_JSON" in user_msg:
            content_obj = {
                "answer_text": "Helios Gateway listens on gRPC telemetry port 9443 [L1].",
                "used_citation_ids": ["L1"],
            }
            return httpx.Response(
                200,
                json=_usage_payload(
                    prompt_tokens=320,
                    completion_tokens=45,
                    cache_hit=100,
                    content_obj=content_obj,
                ),
            )
        return httpx.Response(
            200,
            json=_usage_payload(
                prompt_tokens=180,
                completion_tokens=30,
                cache_hit=0,
                content_obj={"retrieval_query": "Helios Gateway telemetry port"},
            ),
        )

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    models = _model_config()
    async with httpx.AsyncClient(transport=guard) as client:
        rewrite_provider = DeepSeekQueryRewriteProvider(
            client=client,
            api_key=SecretStr("test-key"),
            model_id=models.query_model_id,
            endpoint=_DEEPSEEK_CHAT_URL,
        )
        gen_provider = DeepSeekGenerationProvider(
            client=client,
            api_key=SecretStr("test-key"),
            model_id=models.generation_model_id,
            endpoint=_DEEPSEEK_CHAT_URL,
        )
        query_service = QueryConstructionService(
            provider=rewrite_provider,
            clock=lambda: datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
            max_attempts=3,
        )
        profile = AnswerProfile(max_regenerations=1)
        answer_runner = AnswerRunner(
            AnswerServices(
                compression=IdentityCompression(),
                builder=GenerationInputBuilder(profile=profile),
                generation=gen_provider,
                review=OutputReviewService(),
                resolver=CitationResolver(),
                profile=profile,
            )
        )

        constructed = await query_service.construct(
            UserTurnRequest(
                session_id="web_test",
                query="What is the Helios Gateway telemetry port?",
            )
        )
        assert constructed.request.retrieval_query == "Helios Gateway telemetry port"

        final_response, outcome = await answer_runner.run(
            AnswerInput(
                original_query="What is the Helios Gateway telemetry port?",
                local_evidence_status=LocalAnswerEvidenceStatus.SUFFICIENT,
                local_evidence=(_sample_local_evidence(),),
            )
        )

    assert outcome == AnswerExecutionOutcome.SUCCESS
    assert "9443" in final_response.answer_text
    assert wire_calls == 2
    snap = guard.snapshot()
    assert snap.admitted_attempts == 2
    assert snap.total_tokens == 575
    assert snap.halted is False


@pytest.mark.asyncio
async def test_14_ledger_and_errors_redact_api_key_headers_and_prompts() -> None:
    """Redacted ledger and exceptions never expose Authorization, query params, or prompts."""
    secret_key = "sk-live-secret-marker-999"
    secret_qp = "secret-qp-token-888"
    secret_prompt = "SECRET_PROMPT_TEXT_777"

    guard = GuardedDeepSeekTransport(
        httpx.MockTransport(
            lambda req: httpx.Response(
                200, json=_usage_payload(prompt_tokens=10, completion_tokens=5)
            )
        ),
        BudgetGuardConfig(max_admitted_attempts=1),
    )
    async with httpx.AsyncClient(transport=guard) as client:
        req_ok = _make_deepseek_post_request(
            url=f"{_DEEPSEEK_CHAT_URL}?api_key={secret_qp}",
            headers={"Authorization": f"Bearer {secret_key}"},
            prompt_marker=secret_prompt,
        )
        await client.send(req_ok)
        with pytest.raises(BudgetGuardBlockedError) as exc_info:
            await client.send(req_ok)

    err_dump = f"{exc_info.value!r} {exc_info.value!s}"
    ledger_json = json.dumps(guard.snapshot().to_redacted_dict())
    for secret in (secret_key, secret_qp, secret_prompt):
        assert secret not in err_dump
        assert secret not in ledger_json
    assert guard.snapshot().entries[0].url == _DEEPSEEK_CHAT_URL


def test_15_synthetic_corpus_materialization_hashes_and_submission_manifest(
    tmp_path: Path,
) -> None:
    """4 synthetic files match exact 1,222 bytes + SHA-256s; 8 submissions match contract."""
    kb_dir = tmp_path / "synthetic_kb"
    digests = materialize_synthetic_corpus(kb_dir)
    assert len(digests) == 4
    total_bytes = sum((kb_dir / name).stat().st_size for name in digests)
    assert total_bytes == WPB_CORPUS_TOTAL_BYTES

    assert len(WPB_REGISTERED_SUBMISSIONS) == 8
    assert WPB_REGISTERED_SUBMISSIONS[6].submission_id == "Sub-7"
    assert WPB_REGISTERED_SUBMISSIONS[6].is_cancel_case is True
    assert sum(sub.nominal_deepseek_calls for sub in WPB_REGISTERED_SUBMISSIONS) == 10

    with pytest.raises(ValueError, match="not empty"):
        materialize_synthetic_corpus(kb_dir)

    (kb_dir / "04_borealis_storage.md").write_text("# tampered\n", encoding="utf-8")
    with pytest.raises(ValueError, match="expected 195 bytes"):
        verify_synthetic_corpus(kb_dir)


@pytest.mark.asyncio
async def test_16_serialized_single_in_flight_queued_token_threshold() -> None:
    """Queued concurrent caller never hits wire once first response crosses 40k tokens."""
    wire_calls = 0
    active_in_flight = 0
    max_in_flight = 0
    first_entered = asyncio.Event()
    release_first = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls, active_in_flight, max_in_flight
        wire_calls += 1
        active_in_flight += 1
        max_in_flight = max(max_in_flight, active_in_flight)
        try:
            first_entered.set()
            await release_first.wait()
            return httpx.Response(
                200, json=_usage_payload(prompt_tokens=30_000, completion_tokens=10_500)
            )
        finally:
            active_in_flight -= 1

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard) as client:
        t1 = asyncio.create_task(client.send(_make_deepseek_post_request()))
        await first_entered.wait()
        t2 = asyncio.create_task(client.send(_make_deepseek_post_request()))
        await asyncio.sleep(0.02)
        release_first.set()
        r1 = await t1
        assert r1.status_code == 200
        with pytest.raises(BudgetGuardBlockedError, match="GUARD_ALREADY_HALTED"):
            await t2

    assert max_in_flight == 1
    assert wire_calls == 1
    snap = guard.snapshot()
    assert snap.admitted_attempts == 1
    assert snap.blocked_attempts == 1
    assert snap.total_tokens == 40_500
    assert snap.halted is True


@pytest.mark.asyncio
async def test_17_serialized_single_in_flight_queued_cost_threshold() -> None:
    """Queued concurrent caller is blocked pre-wire once first response crosses $0.10."""
    wire_calls = 0
    first_entered = asyncio.Event()
    release_first = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        first_entered.set()
        await release_first.wait()
        return httpx.Response(
            200,
            json=_usage_payload(prompt_tokens=0, completion_tokens=90_000, cache_hit=0),
        )

    guard = GuardedDeepSeekTransport(
        httpx.MockTransport(handler),
        BudgetGuardConfig(
            max_total_tokens=200_000, max_estimated_cost_usd=Decimal("0.10")
        ),
    )
    async with httpx.AsyncClient(transport=guard) as client:
        t1 = asyncio.create_task(client.send(_make_deepseek_post_request()))
        await first_entered.wait()
        t2 = asyncio.create_task(client.send(_make_deepseek_post_request()))
        await asyncio.sleep(0.02)
        release_first.set()
        r1 = await t1
        assert r1.status_code == 200
        with pytest.raises(BudgetGuardBlockedError, match="GUARD_ALREADY_HALTED"):
            await t2

    assert wire_calls == 1
    snap = guard.snapshot()
    assert snap.halt_reason == "COST_THRESHOLD_REACHED"
    assert snap.estimated_cost_usd == "0.108000000"


@pytest.mark.asyncio
async def test_18_queued_request_blocked_when_first_yields_usage_unknown() -> None:
    """Unknown usage on first admitted call permanently halts queued caller pre-wire."""
    wire_calls = 0
    first_entered = asyncio.Event()
    release_first = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        first_entered.set()
        await release_first.wait()
        return httpx.Response(200, json={"choices": []})

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard) as client:
        t1 = asyncio.create_task(client.send(_make_deepseek_post_request()))
        await first_entered.wait()
        t2 = asyncio.create_task(client.send(_make_deepseek_post_request()))
        await asyncio.sleep(0.02)
        release_first.set()
        with pytest.raises(BudgetGuardBlockedError) as exc1:
            await t1
        with pytest.raises(BudgetGuardBlockedError, match="GUARD_ALREADY_HALTED"):
            await t2

    assert exc1.value.usage_status == "USAGE_UNKNOWN"
    assert wire_calls == 1
    assert guard.snapshot().admitted_attempts == 1
    assert guard.snapshot().blocked_attempts == 1
    assert guard.snapshot().usage_unknown is True
    assert guard.snapshot().halted is True


@pytest.mark.asyncio
async def test_19_cancel_during_response_read_and_repeated_cancel_during_close() -> (
    None
):
    """Cancellation during response read + repeated cancel in aclose() still settles."""
    reading_started = asyncio.Event()
    close_started = asyncio.Event()

    class _CancelInReadAndCloseStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'{"id":"1","usage":'
            reading_started.set()
            await asyncio.sleep(10)

        async def aclose(self) -> None:
            close_started.set()
            await asyncio.sleep(10)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_CancelInReadAndCloseStream())

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard) as client:
        task = asyncio.create_task(client.send(_make_deepseek_post_request()))
        await reading_started.wait()
        task.cancel()
        await close_started.wait()
        # Inject repeated cancellation while response.aclose() is running
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(BudgetGuardBlockedError, match="GUARD_ALREADY_HALTED"):
            await client.send(_make_deepseek_post_request())

    snap = guard.snapshot()
    assert snap.admitted_attempts == 1
    assert snap.blocked_attempts == 1
    assert snap.usage_unknown is True
    assert snap.halted is True
    assert snap.entries[0].usage_status == "USAGE_UNKNOWN"


@pytest.mark.asyncio
async def test_20_response_close_failure_forces_usage_unknown_and_halt() -> None:
    """Failure inside resp.aclose() still produces 1 USAGE_UNKNOWN entry and permanent halt."""

    class _CloseFailStream(httpx.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield json.dumps(
                _usage_payload(prompt_tokens=10, completion_tokens=5)
            ).encode()

        async def aclose(self) -> None:
            raise OSError("simulated close error")

    wire_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(200, stream=_CloseFailStream())

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard) as client:
        with pytest.raises(BudgetGuardBlockedError) as exc_info:
            await client.send(_make_deepseek_post_request())
        with pytest.raises(BudgetGuardBlockedError, match="GUARD_ALREADY_HALTED"):
            await client.send(_make_deepseek_post_request())

    assert "OSError" in exc_info.value.reason
    assert wire_calls == 1
    snap = guard.snapshot()
    assert snap.admitted_attempts == 1
    assert snap.usage_unknown is True
    assert snap.halted is True
    assert snap.entries[0].usage_status == "USAGE_UNKNOWN"


@pytest.mark.asyncio
async def test_21_redirect_blocked_and_non_retrying_transport() -> None:
    """HTTP 3xx redirects are blocked as USAGE_UNKNOWN and transport disables retries."""
    transport = create_non_retrying_deepseek_transport()
    try:
        assert transport._pool._retries == 0  # noqa: SLF001
    finally:
        await transport.aclose()

    wire_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(302, headers={"Location": "https://evil.example.com/v1"})

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard, follow_redirects=False) as client:
        with pytest.raises(BudgetGuardBlockedError) as exc_info:
            await client.send(_make_deepseek_post_request())

    assert exc_info.value.reason == "HTTP_REDIRECT_BLOCKED_302"
    assert wire_calls == 1
    assert guard.snapshot().halted is True
    assert guard.snapshot().usage_unknown is True


@pytest.mark.asyncio
async def test_22_conservative_cache_split_and_unreported_reasoning_never_zeroed() -> (
    None
):
    """Missing cache split uses conservative miss rate; missing reasoning is NOT 0."""
    payload_no_details = {
        "id": "cmpl-test",
        "choices": [
            {"message": {"content": json.dumps({"retrieval_query": "Helios"})}}
        ],
        "usage": {
            "prompt_tokens": 1000,
            "completion_tokens": 100,
            "total_tokens": 1100,
        },
    }
    guard = GuardedDeepSeekTransport(
        httpx.MockTransport(lambda req: httpx.Response(200, json=payload_no_details))
    )
    async with httpx.AsyncClient(transport=guard) as client:
        await client.send(_make_deepseek_post_request())

    entry = guard.snapshot().entries[0]
    assert entry.cache_split_source == "CONSERVATIVE_ALL_MISS_INFERRED"
    assert entry.prompt_cache_hit_tokens == 0
    assert entry.prompt_cache_miss_tokens == 1000
    assert entry.reasoning_tokens is None
    assert entry.reasoning_tokens_status == "NOT_REPORTED"
    # Conservative peak: 1000 * 0.30/1M + 100 * 1.20/1M = 0.000300 + 0.000120 = 0.000420
    assert entry.estimated_cost_usd == "0.000420000"


@pytest.mark.asyncio
async def test_23_disarmed_guard_blocks_during_prep_and_allows_after_arm() -> None:
    """Disarmed guard blocks prep calls without latching halt, then allows once armed."""
    wire_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal wire_calls
        wire_calls += 1
        return httpx.Response(
            200, json=_usage_payload(prompt_tokens=10, completion_tokens=5)
        )

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler), armed=False)
    async with httpx.AsyncClient(transport=guard) as client:
        with pytest.raises(BudgetGuardBlockedError) as exc_info:
            await client.send(_make_deepseek_post_request())
        assert exc_info.value.reason == "GUARD_DISARMED_PREPARATION"
        assert guard.snapshot().halted is False
        assert wire_calls == 0

        guard.arm()
        resp = await client.send(_make_deepseek_post_request())
        assert resp.status_code == 200
        assert wire_calls == 1


@pytest.mark.asyncio
async def test_24_real_provider_regeneration_path_counted_truthfully() -> None:
    """AnswerRunner REGENERATE retry accounts both generation admissions accurately."""
    attempt = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempt
        attempt += 1
        body = json.loads(request.content.decode("utf-8"))
        assert body["thinking"] == {"type": "disabled"}
        if attempt == 1:
            content_obj = {"answer_text": "Port 9443 [L1].", "used_citation_ids": []}
        else:
            content_obj = {
                "answer_text": "Port 9443 [L1].",
                "used_citation_ids": ["L1"],
            }
        return httpx.Response(
            200,
            json=_usage_payload(
                prompt_tokens=200,
                completion_tokens=40,
                cache_hit=50,
                content_obj=content_obj,
            ),
        )

    guard = GuardedDeepSeekTransport(httpx.MockTransport(handler))
    async with httpx.AsyncClient(transport=guard) as client:
        gen_provider = DeepSeekGenerationProvider(
            client=client,
            api_key=SecretStr("test-key"),
            model_id="deepseek-flash",
            endpoint=_DEEPSEEK_CHAT_URL,
        )
        profile = AnswerProfile(max_regenerations=1)
        runner = AnswerRunner(
            AnswerServices(
                compression=IdentityCompression(),
                builder=GenerationInputBuilder(profile=profile),
                generation=gen_provider,
                review=OutputReviewService(),
                resolver=CitationResolver(),
                profile=profile,
            )
        )
        final_resp, outcome = await runner.run(
            AnswerInput(
                original_query="What port?",
                local_evidence_status=LocalAnswerEvidenceStatus.SUFFICIENT,
                local_evidence=(_sample_local_evidence(),),
            )
        )

    assert outcome == AnswerExecutionOutcome.SUCCESS
    assert tuple(c.citation_id for c in final_resp.citations) == ("L1",)
    snap = guard.snapshot()
    assert snap.admitted_attempts == 2
    assert snap.total_tokens == 480
    assert snap.entries[0].cache_split_source == "REPORTED"
    assert snap.entries[0].reasoning_tokens is None
    assert snap.entries[0].reasoning_tokens_status == "NOT_REPORTED"
