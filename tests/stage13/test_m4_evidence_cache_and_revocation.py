"""Deterministic cache isolation, single-flight settlement and revocation races."""

from __future__ import annotations

import asyncio
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest

from atlasrag.domain.errors import InvariantViolationError
from atlasrag.domain.mcp import (
    McpCacheStatus,
    McpReasonCode,
    McpResponseStatus,
    SearchDomainDocsRequest,
    SearchDomainDocsResponse,
    resolve_effective_scope,
)
from atlasrag.mcp.cache import (
    InMemoryMcpEvidenceCache,
    RedisMcpEvidenceCache,
    ScopedMcpSingleFlight,
    evidence_key,
)
from atlasrag.providers.cache.keys import (
    QUERY_WRITE_FENCE_KEY,
    mcp_evidence_cache_key,
    query_cache_key,
)
from atlasrag.providers.cache.redis import RedisCacheProvider
from stage13.test_m3_revalidation_and_service import Harness, principal


def test_key_components_and_canonical_dimensions() -> None:
    parts = ("scope", "acl", "epochs", "pipeline", "semantics", "request")
    key = mcp_evidence_cache_key(*parts)
    assert key == "atlasrag:mcp:evidence:scope:acl:epochs:pipeline:semantics:request"
    assert query_cache_key("s", "r", "h").startswith("atlasrag:query:")
    for i in range(6):
        with pytest.raises(InvariantViolationError):
            mcp_evidence_cache_key(*(parts[:i] + ("x:y",) + parts[i + 1 :]))
    req = SearchDomainDocsRequest(query=" q ")
    scope = resolve_effective_scope(principal(), req)

    def build(**updates: object) -> str:
        return evidence_key(
            scope,
            {"finance": 1},
            "fp",
            "sem",
            SearchDomainDocsRequest.model_validate(req.model_dump() | updates),
        )

    assert build() == build(trace_correlation={"correlation_id": "different"})
    assert (
        len(
            {
                build(),
                build(query="q"),
                build(max_evidence=1),
                build(filters={"file_name": "a"}),
                build(document_version_constraints={"document_version": "v1"}),
                evidence_key(scope, {"finance": 2}, "fp", "sem", req),
            }
        )
        == 6
    )


@pytest.mark.asyncio
async def test_concurrent_misses_and_per_caller_trace() -> None:
    h = Harness()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def wait_score(query: str, texts: tuple[str, ...]) -> tuple[float, ...]:
        entered.set()
        await release.wait()
        return await h.scores(query, texts)

    h.rank.side_effect = wait_score
    tasks = [
        asyncio.create_task(
            h.search(trace_correlation={"correlation_id": f"trace-{i}"})
        )
        for i in range(32)
    ]
    await asyncio.wait_for(entered.wait(), 3)
    release.set()
    results = await asyncio.wait_for(asyncio.gather(*tasks), 5)
    assert [r.trace_id for r in results] == [f"trace-{i}" for i in range(32)]
    assert all(
        r.status is McpResponseStatus.OK and r.cache_status is McpCacheStatus.MISS
        for r in results
    )
    assert len(h.embedding.queries) == h.rank.await_count == h.writes.await_count == 1
    hit = await h.search(trace_correlation={"correlation_id": "new-hit"})
    assert hit.trace_id == "new-hit" and hit.cache_status is McpCacheStatus.HIT


@pytest.mark.asyncio
async def test_concurrent_subject_domain_clearance_isolation() -> None:
    h = Harness()
    h.epochs["hr"] = 1
    other = principal(principal_id="bob", principal_roles=[])
    results = await asyncio.gather(
        h.search(),
        h.search(other),
        h.search(principal(authorized_domains=["hr"])),
        h.search(requested_max_classification="PUBLIC_INTERNAL"),
    )
    assert [r.status for r in results] == [McpResponseStatus.OK] + [
        McpResponseStatus.EMPTY
    ] * 3
    assert all(not r.evidence_items for r in results[1:])
    assert len({call.args[0] for call in h.writes.await_args_list}) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("when", ["during_retrieval", "before_write"])
async def test_epoch_revocation_during_query(when: str) -> None:
    h = Harness()
    entered = asyncio.Event()
    release = asyncio.Event()
    if when == "during_retrieval":

        async def scoring(query: str, texts: tuple[str, ...]) -> tuple[float, ...]:
            entered.set()
            await release.wait()
            return await h.scores(query, texts)

        h.rank.side_effect = scoring
    else:
        reads = 0
        original = h.get_epochs

        async def epochs(
            domains: tuple[str, ...], *, for_share: bool
        ) -> dict[str, int]:
            nonlocal reads
            reads += 1
            if reads == 6:  # start, manifest, rerank, expand, publication, cache write
                entered.set()
                await release.wait()
            return await original(domains, for_share=for_share)

        h.get_epochs = epochs  # type: ignore[method-assign]
    task = asyncio.create_task(h.search())
    await asyncio.wait_for(entered.wait(), 3)
    h.epochs["finance"] = 2
    release.set()
    res = await asyncio.wait_for(task, 3)
    assert (
        res.status is McpResponseStatus.DEGRADED
        and res.reason_code is McpReasonCode.INFRASTRUCTURE_OR_EPOCH_FAILURE
    )
    assert not res.evidence_items
    h.writes.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["epoch", "acl", "fence"])
async def test_cached_hit_requires_fresh_pg_and_fence(change: str) -> None:
    h = Harness()
    assert (await h.search()).status is McpResponseStatus.OK

    async def changed(key: str, fence: str) -> SearchDomainDocsResponse | None:
        value = await InMemoryMcpEvidenceCache.get(h.cache, key, fence)
        assert value is not None
        if change == "epoch":
            h.epochs["finance"] = 2
        elif change == "acl":
            h.row = h.row.model_copy(update={"acl_principals": ()})
        else:
            h.cache.write_fence = "rotated"
        return value

    h.reads.side_effect = changed
    res = await h.search()
    assert not res.evidence_items and res.cache_status is not McpCacheStatus.HIT
    if change == "acl":
        assert res.reason_code is McpReasonCode.AUTHORIZED_EMPTY_RETRIEVAL
    else:
        assert res.reason_code is McpReasonCode.INFRASTRUCTURE_OR_EPOCH_FAILURE
        assert h.writes.await_count == 1


@pytest.mark.asyncio
async def test_bypass_and_partial_dependency_outage() -> None:
    h = Harness()
    ok = await h.search(bypass_cache=True)
    assert (
        ok.status is McpResponseStatus.OK and ok.cache_status is McpCacheStatus.BYPASSED
    )
    h.reads.assert_not_awaited()
    h.writes.assert_not_awaited()
    h.index.fail_dense = True
    res = await h.search()
    assert not res.evidence_items and res.status is McpResponseStatus.DEGRADED
    h.writes.assert_not_awaited()


@pytest.mark.asyncio
async def test_store_ttl_status_admission_and_atomic_redis_fence() -> None:
    now = 0.0
    cache = InMemoryMcpEvidenceCache(clock=lambda: now)
    response = await Harness().search(bypass_cache=True)
    key = mcp_evidence_cache_key("s", "a", "e", "p", "r", "h")
    fence = cache.write_fence
    assert fence is not None and await cache.put(key, response, fence, 1)
    now = 1.0
    assert await cache.get(key, fence) is None
    cache.write_fence = "new"
    assert not await cache.put(key, response, fence, 1)
    client = AsyncMock()
    redis = RedisMcpEvidenceCache(RedisCacheProvider(cast(Any, client)))
    client.eval.return_value = 0
    assert not await redis.put(key, response, fence, 1)
    script, nkeys, rkey, fkey, payload, ttl, token = client.eval.await_args.args
    assert (nkeys, rkey, fkey, ttl, token) == (
        2,
        key,
        QUERY_WRITE_FENCE_KEY,
        "1",
        fence,
    )
    assert (
        script.index("redis.call('GET'") < script.index("redis.call('SET'")
        and "'EX'" in script
    )
    client.get.return_value = payload
    assert await redis.get(key, fence) == response
    assert await redis.get(key, "new") is None
    for store in (cache, redis):
        for ttl in (0, 86401):
            with pytest.raises(InvariantViolationError):
                await store.put(key, response, fence, ttl)
        for status, reason in [
            (McpResponseStatus.DENIED, McpReasonCode.UNAUTHENTICATED),
            (McpResponseStatus.DEGRADED, McpReasonCode.INFRASTRUCTURE_OR_EPOCH_FAILURE),
        ]:
            failure = SearchDomainDocsResponse(
                status=status,
                reason_code=reason,
                trace_id="t",
                cache_status=McpCacheStatus.BYPASSED,
            )
            with pytest.raises(InvariantViolationError):
                await store.put(key, failure, fence, 10)


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_leader_failure_releases_followers_and_slot(cancel: bool) -> None:
    sf = ScopedMcpSingleFlight()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def compute() -> SearchDomainDocsResponse:
        entered.set()
        await release.wait()
        raise ValueError("failed")

    leader = asyncio.create_task(sf.run("key", compute))
    await entered.wait()
    follower = asyncio.create_task(sf.run("key", compute))
    await asyncio.sleep(0)
    if cancel:
        leader.cancel()
    release.set()
    result = await asyncio.wait_for(
        asyncio.gather(leader, follower, return_exceptions=True), 2
    )
    assert all(
        isinstance(exc, asyncio.CancelledError if cancel else ValueError)
        for exc in result
    )
    assert (await sf.run("key", Harness().search)).status is McpResponseStatus.OK
