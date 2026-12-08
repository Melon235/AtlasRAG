"""Offline publication authority, revocation and parser work boundaries."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from atlasrag.domain.errors import ConfigurationError
from atlasrag.domain.ingestion.source import derive_document_id
from atlasrag.mcp import bootstrap
from atlasrag.mcp.directory_files import directory_fd
from atlasrag.mcp.parsers import pdf_table_cells
from atlasrag.services.sync.models import GlobalSafetyResult, SourceAvailability
from atlasrag.services.sync.reconciliation import classify_source
from atlasrag.services.sync.scanner import KnowledgeDirectoryScanner
from stage13.test_stage13_5_multiformat import content, grant, manifest
from stage13.test_stage13_6_shared_runtime_bridge import SharedOwner, runtime


@pytest.fixture
def publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path, SharedOwner]:
    root = tmp_path / "knowledge"
    root.mkdir()
    (root / "policy.docx").write_bytes(content("docx", "采购"))
    manifest(root, [grant("policy.docx")])
    owner = SharedOwner(root, tmp_path / "pending")
    monkeypatch.setattr(bootstrap, "shared_composition", owner.composition)
    return root, tmp_path / "versions.json", owner


async def publish(root: Path, output: Path) -> dict[str, object]:
    return await bootstrap.run_bootstrap(
        runtime(root), root / ".atlasrag-mcp.json", output
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["inside", "fd", "symlink", "parent-link"])
async def test_versions_cannot_share_the_source_trust_boundary(
    publication: tuple[Path, Path, SharedOwner], case: str
) -> None:
    root, output, owner = publication
    inside = root / "metadata"
    inside.mkdir()
    with directory_fd(inside) as fd:
        if case == "fd":
            output = Path(f"/proc/self/fd/{fd}/versions.json")
        elif case == "parent-link":
            alias = root.parent / "alias"
            alias.symlink_to(inside, target_is_directory=True)
            output = alias / output.name
        elif case == "symlink":
            output.symlink_to(inside / output.name)
        else:
            output = inside / output.name
        with pytest.raises((ConfigurationError, ValueError, OSError)):
            await publish(root, output)
    assert not owner.factory.database.documents
    assert not owner.marker.exists() and not (inside / "versions.json").exists()


@pytest.mark.asyncio
async def test_hidden_sources_excluded_from_bootstrap_and_host(
    publication: tuple[Path, Path, SharedOwner],
) -> None:
    root, output, owner = publication
    hidden = root / ".history"
    hidden.mkdir()
    (root / ".previous.md").write_text("archived")
    (hidden / "policy.txt").write_text("archived")
    (hidden / "link.md").symlink_to(root / "policy.docx")
    snap = root.parent / "snapshot"
    snap.mkdir()
    _, inventory = bootstrap._inventory(
        runtime(root), root / ".atlasrag-mcp.json", snap
    )
    assert set(inventory) == {"policy.docx"}
    assert {p.name for p in snap.iterdir()} == {"policy.docx"}
    scanned = KnowledgeDirectoryScanner(publication_sources_only=True).scan(root)
    assert [entry.source.relative_source_path for entry in scanned.entries] == [
        "policy.docx"
    ]
    for path in (".previous.md", ".history/policy.txt"):
        assert classify_source(root, path, publication_sources_only=True) == (
            SourceAvailability.MISSING,
            None,
        )
    manifest(root, [grant(".previous.md")])
    with pytest.raises(ValueError, match="Missing or unsupported"):
        await publish(root, output)
    assert not owner.marker.exists() and not owner.factory.database.documents


@pytest.mark.asyncio
async def test_missing_established_epoch_cannot_be_reinitialized(
    publication: tuple[Path, Path, SharedOwner],
) -> None:
    root, output, owner = publication
    await publish(root, output)
    previous = output.read_bytes()
    owner.h.epochs.clear()
    with pytest.raises(ValueError, match="Missing security state"):
        await publish(root, output)
    assert not owner.h.epochs
    assert owner.marker.is_file() and output.read_bytes() == previous


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ["missing", "incomplete"])
async def test_withdrawal_requires_complete_grant_inventory(
    publication: tuple[Path, Path, SharedOwner], broken: str
) -> None:
    root, output, owner = publication
    await publish(root, output)
    prior = output.read_bytes()
    manifest(root, [])
    if broken == "missing":
        output.unlink()
    else:
        output.write_text('{"documents":[]}')
    with pytest.raises(ValueError, match="publication inventory"):
        await publish(root, output)
    assert owner.marker.exists()
    output.write_bytes(prior)
    await publish(root, output)
    assert not owner.marker.exists()
    assert not owner.factory.database.documents[
        derive_document_id("policy.docx")
    ].acl_principals
    assert not bootstrap.load_versions(output)
    assert all(
        not row.structured_metadata["acl_principals"] for row in owner.index.rows
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "managed", [[1], ["invalid"], [derive_document_id("p.txt")] * 2]
)
async def test_invalid_managed_inventory_keeps_fence(
    publication: tuple[Path, Path, SharedOwner], managed: list[Any]
) -> None:
    root, output, owner = publication
    owner.corrupt = True
    with pytest.raises(ValueError):
        await publish(root, output)
    marker = json.loads(owner.marker.read_bytes())
    marker["managed"] = managed
    owner.marker.write_text(json.dumps(marker))
    owner.corrupt = False
    with pytest.raises(ConfigurationError):
        await publish(root, output)
    assert owner.marker.exists() and not output.exists()


@pytest.mark.asyncio
async def test_grant_withdrawn_during_strong_verification_keeps_fence(
    publication: tuple[Path, Path, SharedOwner], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, output, owner = publication
    original = owner.verify_published_index
    checks = 0

    async def verify() -> GlobalSafetyResult:
        nonlocal checks
        result = await original()
        checks += 1
        if checks == 2:
            manifest(root, [])
        return result

    monkeypatch.setattr(owner, "verify_published_index", verify)
    with pytest.raises(ValueError, match="inputs changed"):
        await publish(root, output)
    assert owner.marker.exists() and not output.exists()
    await publish(root, output)
    assert not owner.marker.exists()
    assert not owner.factory.database.documents[
        derive_document_id("policy.docx")
    ].acl_principals


def test_pdf_columns_preserve_whitespace_and_table_boundaries() -> None:
    label = "Invoice" + "\N{NO-BREAK SPACE}" * 128 + "date"
    assert pdf_table_cells(label) == [label]
    assert pdf_table_cells(label + "  |  金额\t日期") == [label, "金额", "日期"]
    assert pdf_table_cells("item  price   date") == ["item", "price", "date"]


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["classification_rank", "domain_id"])
async def test_strong_v2_proof_requires_observed_security_scalars(missing: str) -> None:
    from providers.test_milvus_provider import (
        FakeMilvusClient,
        FakeQueryIterator,
        provider,
    )
    from stage4.test_index_provider import projection

    from atlasrag.providers.index.projection import IndexProjectionMalformedError

    client = FakeMilvusClient()
    observed = projection(structured_metadata={"acl_principals": []})
    observed.pop(missing)
    client.iterator = FakeQueryIterator(client.calls, [[observed]])
    with pytest.raises(IndexProjectionMalformedError):
        _ = [row async for row in provider(client).iter_all_projection()]
    assert client.calls[-1].name == "iterator.close"


@pytest.mark.asyncio
async def test_native_provider_reads_only_validated_revision_bytes(
    tmp_path: Path,
) -> None:
    from atlasrag.domain.ingestion.document import DocumentContainer
    from atlasrag.domain.ingestion.source import CandidateBuildContext, SourceFile
    from atlasrag.mcp.stdlib_parser import SnapshotNativeParser
    from atlasrag.providers.parsing.text import TextParser
    from atlasrag.services.ingestion.identity import build_candidate_context

    root = tmp_path / "knowledge"
    root.mkdir()
    original = root / "policy.txt"
    original.write_text("approved text")
    source = SourceFile.from_knowledge_directory(root, "policy.txt")
    context = build_candidate_context(source, "f" * 64)
    staged_paths = []

    class DelayedRead(TextParser):
        async def parse(
            self, source: SourceFile, context: CandidateBuildContext
        ) -> DocumentContainer:
            staged_paths.append(source.absolute_path)
            original.write_text("updated text")
            return await super().parse(source, context)

    result = await SnapshotNativeParser(DelayedRead()).parse(source, context)
    assert result.revision_id == context.revision_id
    assert [e.content for e in result.elements] == ["approved text"]
    assert result.source.relative_source_path == "policy.txt"
    assert len(staged_paths) == 1 and not staged_paths[0].exists()


@pytest.mark.asyncio
async def test_shared_maintenance_rejects_linked_source(tmp_path: Path) -> None:
    import os

    from atlasrag.domain.errors import SourceMutationError
    from atlasrag.domain.ingestion.source import SourceFile
    from atlasrag.mcp.stdlib_parser import SnapshotNativeParser
    from atlasrag.providers.parsing.text import TextParser
    from atlasrag.services.ingestion.identity import build_candidate_context
    from atlasrag.services.sync.failures import ScanError

    root = tmp_path / "knowledge"
    root.mkdir()
    path = root / "policy.txt"
    path.write_text("approved text")
    source = SourceFile.from_knowledge_directory(root, "policy.txt")
    context = build_candidate_context(source, "e" * 64)
    os.link(path, tmp_path / "other-name")
    with pytest.raises(ScanError):
        KnowledgeDirectoryScanner(publication_sources_only=True).scan(root)
    assert classify_source(root, "policy.txt", publication_sources_only=True) == (
        SourceAvailability.UNAVAILABLE,
        None,
    )
    with pytest.raises(SourceMutationError):
        await SnapshotNativeParser(TextParser()).parse(source, context)


@pytest.mark.parametrize("line", ["A|B|C|D", "A  B  C  D", "A | B  C  D"])
def test_pdf_column_allocation_is_bounded(
    line: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from atlasrag.mcp import parsers

    monkeypatch.setattr(parsers, "_MAX_TEXT", 3)
    with pytest.raises(parsers.LocalDocumentParseError):
        parsers.pdf_table_cells(line)


@pytest.mark.asyncio
async def test_business_version_alone_invalidates_evidence_key(
    publication: tuple[Path, Path, SharedOwner],
) -> None:
    import time
    from typing import cast

    from atlasrag.domain.enums import RetrievalChunkType
    from atlasrag.domain.mcp import SearchDomainDocsRequest
    from atlasrag.providers.index.models import MilvusSearchHit
    from atlasrag.server.app import _enterprise_evidence
    from stage13.test_m3_revalidation_and_service import principal
    from stage13.test_m5_mcp_http_and_runtime import config as mcp_config

    root, output, owner = publication
    await publish(root, output)
    published = next(row for row in owner.index.rows if row.chunk_type == "TABLE")
    hit = MilvusSearchHit(
        chunk_id=published.chunk_id,
        document_id=published.document_id,
        revision_id=published.revision_id,
        chunk_type=RetrievalChunkType.TABLE,
        content=published.content,
        score=0.9,
    )
    owner.h.row = owner.factory.database.documents[hit.document_id]
    owner.h.index.dense_hits = owner.h.index.bm25_hits = (hit,)
    redis = owner.local_evidence.redis
    cfg = mcp_config(publication_manifest_path=str(output))
    request = SearchDomainDocsRequest(query="采购")
    caller = principal(expires_at_epoch_seconds=int(time.time()) + 300)

    async def query() -> tuple[str, str]:
        service = _enterprise_evidence(cast(Any, owner), runtime(root), cfg)
        result = await service.search_domain_docs(principal=caller, request=request)
        assert result.status.value == "OK" and result.cache_status.value != "HIT"
        key = redis.get_mcp_evidence_payload.await_args.args[0]
        return result.evidence_items[0].document_version, key

    version, old_key = await query()
    _, signed = redis.put_fenced_mcp_evidence_payload.await_args.args
    epochs = owner.h.epochs.copy()
    manifest(root, [dict(grant("policy.docx"), document_version="2")])
    await publish(root, output)
    assert epochs == owner.h.epochs and version != "2"
    redis.get_mcp_evidence_payload.side_effect = {old_key: signed}.get
    new_version, new_key = await query()
    assert new_version == "2" and new_key != old_key


@pytest.mark.asyncio
@pytest.mark.parametrize("granted,states", [(True, 1), (True, 0), (False, 0)])
async def test_delete_revokes_active_grants_in_caller_transaction(
    granted: bool, states: int
) -> None:
    from typing import cast
    from unittest.mock import AsyncMock

    from atlasrag.domain.errors import CanonicalDataError
    from atlasrag.repositories.postgres.documents import DocumentRepository

    conn = AsyncMock()
    deleted = AsyncMock()
    deleted.rowcount = 1
    deleted.fetchone.return_value = {"domain_id": "finance", "revoked": granted}
    updated = AsyncMock()
    updated.rowcount = states
    conn.execute.side_effect = [deleted, updated]
    repo = DocumentRepository(cast(Any, conn))
    if granted and not states:
        with pytest.raises(CanonicalDataError):
            await repo.delete(derive_document_id("policy.pdf"))
    else:
        assert await repo.delete(derive_document_id("policy.pdf")) == 1
    sql = conn.execute.await_args_list
    assert "RETURNING domain_id, acl_principals" in sql[0].args[0]
    assert len(sql) == (2 if granted else 1)
    if granted:
        assert "GREATEST(min_token_iat," in sql[1].args[0]
        assert sql[1].args[1] == ("finance",)
    conn.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_output_directory_must_remain_the_pinned_directory(
    publication: tuple[Path, Path, SharedOwner], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _, owner = publication
    destination = root.parent / "receipts"
    destination.mkdir()
    displaced = root.parent / "displaced"
    original = owner.verify_published_index
    checks = 0

    async def verify() -> GlobalSafetyResult:
        nonlocal checks
        result = await original()
        checks += 1
        if checks == 2:
            destination.rename(displaced)
            destination.mkdir()
        return result

    monkeypatch.setattr(owner, "verify_published_index", verify)
    output = destination / "versions.json"
    with pytest.raises(ConfigurationError):
        await publish(root, output)
    assert owner.marker.exists()
    assert not output.exists() and not (displaced / output.name).exists()
    await publish(root, output)
    assert output.exists() and not owner.marker.exists()
