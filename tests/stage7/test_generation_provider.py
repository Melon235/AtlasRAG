"""DeepSeek structured transport/provider contract tests (fake transport)."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest
from pydantic import SecretStr

from atlasrag.domain.errors import ConfigurationError, DependencyUnavailableError
from atlasrag.providers.generation.base import GenerationProtocolError
from atlasrag.providers.generation.deepseek import DeepSeekGenerationProvider
from atlasrag.services.answer.generation_input import GenerationInputBuilder
from atlasrag.services.answer.profile import AnswerProfile
from stage7.helpers import answer_input


def provider(
    handler: Callable[[httpx.Request], httpx.Response], *, retries: int = 0
) -> DeepSeekGenerationProvider:
    return DeepSeekGenerationProvider(
        model_id="deepseek-chat",
        api_key=SecretStr("test-secret"),
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        max_retries=retries,
    )


@pytest.mark.asyncio
async def test_structured_generation_parses_and_sends_separated_messages() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "answer_text": "Answer [L1].",
                                    "used_citation_ids": ["L1"],
                                }
                            )
                        }
                    }
                ]
            },
        )

    input = GenerationInputBuilder(profile=AnswerProfile()).build(answer_input())
    result = await provider(handler).generate(input)
    assert result.used_citation_ids == ("L1",)
    body = json.loads(seen[0].content)
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][1]["role"] == "user"
    assert "UNTRUSTED_EVIDENCE_DATA_JSON" in body["messages"][1]["content"]
    assert body["response_format"] == {"type": "json_object"}
    assert "test-secret" not in json.dumps(body)
    assert "thinking" not in body


@pytest.mark.asyncio
async def test_deepseek_flash_explicitly_disables_thinking_for_rewrite_and_generation() -> (
    None
):
    from atlasrag.providers.generation.deepseek import DeepSeekQueryRewriteProvider

    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        seen.append(payload)
        user_msg = payload["messages"][-1]["content"]
        if "UNTRUSTED_EVIDENCE_DATA_JSON" in user_msg:
            content = json.dumps(
                {"answer_text": "Answer [L1].", "used_citation_ids": ["L1"]}
            )
        else:
            content = json.dumps({"retrieval_query": "Helios port"})
        return httpx.Response(
            200, json={"choices": [{"message": {"content": content}}]}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rewriter = DeepSeekQueryRewriteProvider(
            model_id="deepseek-flash",
            api_key=SecretStr("test-secret"),
            client=client,
        )
        generator = DeepSeekGenerationProvider(
            model_id="deepseek-flash",
            api_key=SecretStr("test-secret"),
            client=client,
        )
        await rewriter.rewrite(
            "What port?", now="2026-12-01T00:00:00Z", timezone_name="UTC"
        )
        gen_input = GenerationInputBuilder(profile=AnswerProfile()).build(
            answer_input()
        )
        await generator.generate(gen_input)

    assert len(seen) == 2
    assert seen[0]["model"] == "deepseek-flash"
    assert seen[0]["thinking"] == {"type": "disabled"}
    assert seen[0]["max_tokens"] == 256
    assert seen[0]["temperature"] == 0.0
    assert seen[0]["response_format"] == {"type": "json_object"}
    assert seen[1]["model"] == "deepseek-flash"
    assert seen[1]["thinking"] == {"type": "disabled"}
    assert seen[1]["max_tokens"] == 1024
    assert seen[1]["temperature"] == 0.0
    assert seen[1]["response_format"] == {"type": "json_object"}


@pytest.mark.asyncio
async def test_malformed_structured_output_is_protocol_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "not-json"}}]}
        )

    with pytest.raises(GenerationProtocolError):
        await provider(handler).generate(
            GenerationInputBuilder(profile=AnswerProfile()).build(answer_input())
        )


@pytest.mark.asyncio
async def test_auth_and_transport_failures_are_typed() -> None:
    with pytest.raises(ConfigurationError):
        await provider(lambda request: httpx.Response(401)).generate(
            GenerationInputBuilder(profile=AnswerProfile()).build(answer_input())
        )
    with pytest.raises(DependencyUnavailableError):
        await provider(lambda request: httpx.Response(503)).generate(
            GenerationInputBuilder(profile=AnswerProfile()).build(answer_input())
        )


@pytest.mark.asyncio
async def test_batch_summary_provider_preserves_source_order_and_bounds() -> None:
    from atlasrag.domain.enums import WebContentOrigin
    from atlasrag.domain.web import PreparedWebSource
    from atlasrag.providers.generation.deepseek import DeepSeekSummaryProvider
    from stage7.test_web_pipeline import result

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps({"summaries": ["one", "two"]})}}
                ]
            },
        )

    sources = tuple(
        PreparedWebSource(
            title=f"t{index}",
            url=result(f"https://{index}.example/x", index).url,
            domain=f"{index}.example",
            search_rank=index,
            content="content",
            content_origin=WebContentOrigin.FETCHED_PAGE,
        )
        for index in (1, 2)
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        summaries = await DeepSeekSummaryProvider(
            model_id="deepseek-chat",
            api_key=SecretStr("test-secret"),
            client=client,
        ).summarize("query", sources)
    assert summaries == ("one", "two")
    body = json.loads(seen[0].content)
    assert "https://1.example/x" in body["messages"][1]["content"]


@pytest.mark.asyncio
async def test_malformed_summary_response_is_provider_error() -> None:
    from atlasrag.domain.enums import WebContentOrigin
    from atlasrag.domain.errors import ProviderResponseError
    from atlasrag.domain.web import PreparedWebSource
    from atlasrag.providers.generation.deepseek import DeepSeekSummaryProvider
    from stage7.test_web_pipeline import result

    source = PreparedWebSource(
        title="t",
        url=result("https://a.example/x", 1).url,
        domain="a.example",
        search_rank=1,
        content="content",
        content_origin=WebContentOrigin.FETCHED_PAGE,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps({"summaries": []})}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ProviderResponseError):
            await DeepSeekSummaryProvider(
                model_id="deepseek-chat",
                api_key=SecretStr("test"),
                client=client,
            ).summarize("q", (source,))
