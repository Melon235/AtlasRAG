"""Offline checks for the Stage 13 authority, publication and resource invariants."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from providers.test_milvus_provider import (
    FakeMilvusClient,
    calls_named,
    collection_description,
    milvus_record,
)

from atlasrag.domain.errors import (
    ConfigurationError,
    InvariantViolationError,
    ProviderResponseError,
)
from atlasrag.domain.mcp import McpResponseStatus, SearchDomainDocsRequest
from atlasrag.mcp import directory_files, local_runtime
from atlasrag.mcp.auth import JwtPrincipalResolver, McpAuthenticationError, Message
from atlasrag.mcp.cache import InMemoryMcpEvidenceCache, RedisMcpEvidenceCache
from atlasrag.mcp.directory_files import DirectoryFile, sync_receipt
from atlasrag.mcp.local_runtime import LocalDirectoryMcpRuntime
from atlasrag.mcp.revalidation import AclReadUnit, McpEpochRevokedError
from atlasrag.mcp.server import create_mcp_asgi_app
from atlasrag.providers.cache.keys import mcp_evidence_cache_key
from atlasrag.providers.index.milvus import MilvusIndexProvider
from atlasrag.providers.index.schema import MILVUS_SCHEMA_VERSION_V1
from atlasrag.repositories.postgres.documents import DocumentRepository
from atlasrag.repositories.postgres.domain_security import DomainSecurityRepository
from stage13.test_m1_contracts_and_auth import _make_hs256_jwt
from stage13.test_m2_acl_migration_and_prefilter import (
    _FakeConnection,
    _run_alembic_offline,
)
from stage13.test_m3_revalidation_and_service import NOW, Harness, document, principal
from stage13.test_m5_mcp_http_and_runtime import auth, call, config
from stage13.test_m6_local_runtime_and_sync_cli import publish


@pytest.mark.asyncio
async def test_ingestion_updates_content_without_replacing_authority() -> None:
    conn = _FakeConnection()
    await DocumentRepository(cast(Any, conn)).put(document())
    sql, params = conn.queries[0]
    assert params
    # Execute the actual conflict clause against a local SQL engine.
    cols = sql.partition("(")[2].partition(")")[0]
    values = tuple(str(p) for p in params)
    with sqlite3.connect(":memory:") as db:
        db.execute(f"CREATE TABLE documents ({cols}, PRIMARY KEY(document_id))")
        db.execute(sql.replace("%s", "?"), values)
        db.execute(
            "UPDATE documents SET domain_id='sealed', classification_rank=3, acl_principals='[]', ingestion_status='RECEIVED'"
        )
        db.execute(sql.replace("%s", "?"), values)
        assert db.execute(
            "SELECT domain_id, classification_rank, acl_principals, ingestion_status FROM documents"
        ).fetchone() == ("sealed", 3, "[]", "READY")


@pytest.mark.asyncio
async def test_metadata_accepts_only_a_collection_of_principals() -> None:
    conn = _FakeConnection()
    with pytest.raises(InvariantViolationError):
        await DocumentRepository(cast(Any, conn)).update_security_metadata(
            document().document_id,
            domain_id="finance",
            classification_rank=1,
            acl_principals="analyst",
            updated_at=NOW,
        )
    assert conn.queries == []


def test_epoch_trigger_upgrade_and_rollback_sql() -> None:
    upgrade = _run_alembic_offline("upgrade", "20261203_0002:20261207_0003", "--sql")
    assert upgrade.returncode == 0, upgrade.stderr
    sql = " ".join(upgrade.stdout.split())
    for invariant in (
        "min_token_iat BIGINT NOT NULL DEFAULT 0",
        "AFTER INSERT OR UPDATE OR DELETE ON documents",
        "OLD.current_revision_id",
        "OLD.classification_rank",
        "OLD.acl_principals",
        "ARRAY[old_domain, new_domain]",
        "SELECT DISTINCT d",
        "ORDER BY d",
        "domain_epoch = domain_epoch + 1",
        "IF NOT FOUND",
        "RAISE EXCEPTION",
        "WHEN revokes_old_grants AND target_domain = old_domain",
        "GREATEST(min_token_iat",
        "ELSE min_token_iat END",
    ):
        assert invariant in sql
    down = _run_alembic_offline("downgrade", "20261207_0003:20261203_0002", "--sql")
    assert down.returncode == 0, down.stderr
    assert "DROP TRIGGER atlasrag_document_epoch" in down.stdout


@pytest.mark.asyncio
async def test_admin_watermark_and_epoch_are_one_uow_write() -> None:
    conn = _FakeConnection()
    repo = DomainSecurityRepository(cast(Any, conn))
    row = {
        "domain_id": "finance",
        "domain_epoch": 8,
        "min_token_iat": 901,
        "updated_at": NOW,
    }
    conn.queue([row])
    assert await repo.bump_epochs(["finance"], min_token_iat=900) == {"finance": 8}
    sql, params = conn.queries[0]
    assert "min_token_iat = GREATEST(min_token_iat, %s)" in sql
    assert "domain_epoch = domain_epoch + 1" in sql
    assert params == (["finance"], 900) and conn.commits == 0
    conn.queue([row])
    assert (await repo.get_states(["finance"], for_share=True))[0].min_token_iat == 901
    assert "FOR SHARE" in conn.queries[-1][0]


@pytest.mark.asyncio
async def test_auth_requires_verifiable_issuance_and_valid_lifetime() -> None:
    resolver = JwtPrincipalResolver(config())
    claims = {
        "iss": "atlas-control-plane",
        "aud": "atlas-rag-mcp",
        "principal_id": "alice",
        "sub": "control",
        "exp": 1000,
        "authorized_domains": ["finance"],
        "clearance": "INTERNAL",
    }
    for invalid in (claims, claims | {"iat": 690}):
        with pytest.raises(McpAuthenticationError):
            await resolver.resolve("Bearer " + _make_hs256_jwt(invalid), now_epoch=980)
    verified = await resolver.resolve(
        "Bearer " + _make_hs256_jwt(claims | {"iat": 700}), now_epoch=980
    )
    assert verified.issued_at_epoch_seconds == 700


@pytest.mark.asyncio
@pytest.mark.parametrize("snapshot", [1, 2, 3, 4, 5, 6])
async def test_stale_token_stops_at_admission_or_active_gate(snapshot: int) -> None:
    h = Harness()
    read = h.get_epochs
    calls = 0

    async def load(domains: tuple[str, ...], *, for_share: bool) -> dict[str, int]:
        nonlocal calls
        calls += 1
        if calls == snapshot:
            h.watermark = 900
            h.epochs["finance"] += 1
        return await read(domains, for_share=for_share)

    h.get_epochs = load  # type: ignore[method-assign]
    result = await h.search()
    assert (
        result.status.value == "DENIED"
        and result.reason_code.value == "AUTHORIZATION_DENIED"
    )
    assert not result.evidence_items
    h.writes.assert_not_awaited()
    if snapshot == 1:
        h.reads.assert_not_awaited()
    assert (
        await h.search(principal(issued_at_epoch_seconds=901))
    ).status is McpResponseStatus.OK


@pytest.mark.asyncio
async def test_hit_rechecks_revocation_watermark_before_publication() -> None:
    h = Harness()
    assert (await h.search()).status is McpResponseStatus.OK
    get = h.cache.get

    async def read(key: str, write_fence: str) -> Any:
        response = await get(key, write_fence)
        assert response is not None
        h.watermark = 902
        h.epochs["finance"] += 1
        return response

    h.cache.get = read  # type: ignore[method-assign]
    result = await h.search()
    assert result.status is McpResponseStatus.DENIED and not result.evidence_items
    assert h.writes.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel", [False, True])
async def test_pg_and_runtime_leases_cover_transport_handoff(cancel: bool) -> None:
    h = Harness()
    lock = asyncio.Lock()
    leased = False

    @asynccontextmanager
    async def unit() -> AsyncIterator[AclReadUnit]:
        async with lock, h.uow() as uow:
            yield cast(AclReadUnit, uow)

    @asynccontextmanager
    async def lease() -> AsyncIterator[bool]:
        nonlocal leased
        leased = True
        try:
            yield True
        finally:
            leased = False

    h.service._revalidator = replace(h.validator, uow_factory=unit)
    app = create_mcp_asgi_app(config(), h.service, lease=lease)
    writing = asyncio.Event()
    allow_write = asyncio.Event()
    put = h.cache.put

    async def pause_write(*args: Any, **kwargs: Any) -> bool:
        writing.set()
        await allow_write.wait()
        return await put(*args, **kwargs)

    h.cache.put = pause_write  # type: ignore[method-assign]
    entered = asyncio.Event()
    finish = asyncio.Event()

    async def send(message: Message) -> None:
        if message["type"] == "http.response.body":
            assert (
                json.loads(message["body"])["result"]["structuredContent"]["status"]
                == "OK"
            )
            assert leased and lock.locked()
            entered.set()
            await finish.wait()

    scope = {
        "type": "http",
        "path": "/mcp",
        "method": "POST",
        "headers": [
            (b"host", b"localhost"),
            (b"content-type", b"application/json"),
            (b"authorization", auth(roles=["analyst"])["Authorization"].encode()),
        ],
    }
    task = asyncio.ensure_future(
        app(
            scope,
            AsyncMock(
                return_value={
                    "type": "http.request",
                    "body": json.dumps(call()).encode(),
                }
            ),
            send,
        )
    )
    await asyncio.wait_for(writing.wait(), 3)
    writer = asyncio.create_task(lock.acquire())
    await asyncio.sleep(0)
    assert not writer.done()
    allow_write.set()
    await asyncio.wait_for(entered.wait(), 3)
    assert not writer.done()
    if cancel:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        finish.set()
        await task
    await asyncio.wait_for(writer, 1)
    lock.release()
    assert not leased


@pytest.mark.asyncio
async def test_cache_evicts_one_time_keys_and_expired_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 0
    cache = InMemoryMcpEvidenceCache(clock=lambda: now)
    monkeypatch.setattr(cache, "_MAX_ENTRIES", 2)
    result = await Harness().search()
    fence = await cache.get_write_fence()
    assert fence
    keys = [mcp_evidence_cache_key("s", "p", "d", "v", "r", str(i)) for i in range(4)]
    for key in keys[:3]:
        assert await cache.put(key, result, fence, 1)
    assert await cache.get(keys[0], fence) is None
    assert await cache.get(keys[2], fence) == result
    now = 2
    assert await cache.put(keys[3], result, fence, 1)
    assert set(cache._entries) == {keys[3]}


def test_directory_reads_only_single_link_publications(tmp_path: Path) -> None:
    sample = tmp_path / "policy.md"
    sample.write_text("fixture")
    manifest = publish(tmp_path)
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    os.link(sample, tmp_path / ".second-name")
    with pytest.raises(ValueError, match="single-link"):
        runtime._scan()
    with pytest.raises(ValueError, match="single-link"):
        sync_receipt(tmp_path, "finance", "trace")
    (tmp_path / ".second-name").unlink()
    os.link(manifest, tmp_path / ".second-manifest-name")
    with pytest.raises(ValueError, match="single-link"):
        runtime._scan()


@pytest.mark.asyncio
async def test_directory_snapshot_binds_manifest_generation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "policy.md").write_text("fixture")
    publish(tmp_path)
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    await runtime.refresh()
    (tmp_path / "policy.md").write_text("updated fixture")
    with pytest.raises(McpEpochRevokedError):
        await runtime.list_published_in_domains(["finance"], list(runtime._docs))
    publish(tmp_path, grants=[])
    with pytest.raises(McpEpochRevokedError):
        await runtime.get_states(["finance"])
    scan = directory_files.scan_files_at

    def change_manifest(
        fd: int, *, text_paths: Collection[str], cached_stats: dict[str, DirectoryFile]
    ) -> list[DirectoryFile]:
        files = scan(fd, text_paths=text_paths, cached_stats=cached_stats)
        publish(tmp_path)
        return files

    monkeypatch.setattr(local_runtime, "scan_files_at", change_manifest)
    with pytest.raises(ValueError, match="manifest changed"):
        await runtime.refresh()
    assert await runtime.get_states(["finance"]) == ()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("limit", "value"),
    [("_MAX_TEXT_BYTES", 3), ("_MAX_CORPUS_BYTES", 7), ("_MAX_ENTRIES", 1)],
)
async def test_directory_rejects_snapshot_over_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str, value: int
) -> None:
    manifest = publish(tmp_path)
    records = json.loads(manifest.read_text())["documents"]
    records[0].pop("document_id")
    records.append(records[0] | {"path": "other.md"})
    manifest.write_text(json.dumps({"documents": records}))
    for record in records:
        (tmp_path / record["path"]).write_text("data")
    monkeypatch.setattr(directory_files, limit, value)
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    result = await runtime.search_domain_docs(
        principal=principal(
            issued_at_epoch_seconds=1, expires_at_epoch_seconds=4_000_000_000
        ),
        request=SearchDomainDocsRequest(query="data"),
    )
    assert result.status is McpResponseStatus.DEGRADED and not result.evidence_items


@pytest.mark.asyncio
async def test_v1_collection_can_start_and_v2_mcp_rejects_it() -> None:
    client = FakeMilvusClient()
    desc = collection_description()
    acl = {"domain_id", "classification_rank"}
    desc["fields"] = [
        field
        for field in cast(list[dict[str, object]], desc["fields"])
        if field["name"] not in acl
    ]
    client.collection_description = desc
    v1 = MilvusIndexProvider(
        cast(Any, client),
        embedding_dimension=3,
        schema_version=MILVUS_SCHEMA_VERSION_V1,
    )
    await v1.initialize()
    rec = milvus_record()
    await v1.insert_revision_batch(
        [rec], document_id=rec.document_id, revision_id=rec.revision_id
    )
    assert not acl.intersection(
        cast(Any, calls_named(client, "insert")[-1].kwargs)["data"][0]
    )
    assert [row async for row in v1.iter_all_projection()] == []
    assert not acl.intersection(
        cast(Any, calls_named(client, "query_iterator")[-1].kwargs)["output_fields"]
    )
    with pytest.raises(ConfigurationError):
        await MilvusIndexProvider(cast(Any, client), embedding_dimension=3).initialize()


@pytest.mark.asyncio
async def test_fence_rotation_starts_independent_computation() -> None:
    h = Harness()
    first = asyncio.Event()
    resume = asyncio.Event()

    async def rank(query: str, passages: tuple[str, ...]) -> tuple[float, ...]:
        if not first.is_set():
            first.set()
            await resume.wait()
        return await h.scores(query, passages)

    h.rank.side_effect = rank
    leader = asyncio.create_task(h.search())
    try:
        await asyncio.wait_for(first.wait(), 2)
        h.cache.write_fence = "next-generation"
        assert (await asyncio.wait_for(h.search(), 2)).status is McpResponseStatus.OK
    finally:
        resume.set()
    assert (await leader).status is McpResponseStatus.DEGRADED
    assert h.writes.await_count == 1


@pytest.mark.asyncio
async def test_cancelled_directory_reader_keeps_scan_owned_until_settlement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    entered, release = asyncio.Event(), asyncio.Event()
    count = 0

    async def scan() -> None:
        nonlocal count
        count += 1
        entered.set()
        await release.wait()

    monkeypatch.setattr(runtime, "_refresh_once", scan)
    first = asyncio.create_task(runtime.refresh())
    await entered.wait()
    first.cancel()
    second = asyncio.create_task(runtime.refresh())
    await asyncio.sleep(0)
    assert count == 1 and not first.done()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    await asyncio.wait_for(second, 2)
    assert count == 2


@pytest.mark.asyncio
async def test_redis_evidence_authenticates_payload_and_complete_key() -> None:
    provider = AsyncMock()
    cache = RedisMcpEvidenceCache(provider)
    value = await Harness().search()
    key = mcp_evidence_cache_key("s", "alice", "d", "v", "r", "h")
    other_key = mcp_evidence_cache_key("s", "bob", "d", "v", "r", "h")
    await cache.put(key, value, "one", 60)
    _, payload = provider.put_fenced_mcp_evidence_payload.await_args.args
    provider.get_mcp_evidence_payload.return_value = payload
    assert await cache.get(key, "one") == value
    with pytest.raises(ProviderResponseError):
        await cache.get(other_key, "one")
    provider.get_mcp_evidence_payload.return_value = payload.replace(
        value.trace_id, "different-trace"
    )
    with pytest.raises(ProviderResponseError):
        await cache.get(key, "one")
