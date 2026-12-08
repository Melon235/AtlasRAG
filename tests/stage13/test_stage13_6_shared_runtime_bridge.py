"""Offline shared parser, authoritative publication and exact projection checks."""

from __future__ import annotations

import json
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from stage3.fakes import FakeUnitOfWorkFactory
from stage4.candidate_fakes import config as indexing_config
from stage5.test_current_repair import Embedding, Index

from atlasrag.cli.main import main
from atlasrag.config.fingerprint import pipeline_fingerprint
from atlasrag.config.models import STDLIB_PARSER_VERSION, RuntimeConfig
from atlasrag.domain.enums import RetrievalChunkType
from atlasrag.domain.errors import ConfigurationError
from atlasrag.domain.ingestion.enums import ElementType, ParseOutcome
from atlasrag.domain.ingestion.source import SourceFile
from atlasrag.domain.mcp import SearchDomainDocsRequest
from atlasrag.mcp import bootstrap
from atlasrag.mcp.stdlib_parser import StdlibDocumentParser
from atlasrag.providers.index.models import MilvusSearchHit
from atlasrag.providers.parsing.docling import DoclingParser
from atlasrag.providers.parsing.markdown import MarkdownParser
from atlasrag.providers.parsing.text import TextParser
from atlasrag.repositories.postgres.records import IngestionStatus, StoredDocument
from atlasrag.runtime.config import load_runtime_config
from atlasrag.runtime.modes import RuntimeMode
from atlasrag.runtime.production import shared_parser_router
from atlasrag.server.app import _enterprise_evidence
from atlasrag.services.ingestion.chunking import ChunkingProfile, build_chunks
from atlasrag.services.ingestion.identity import build_candidate_context
from atlasrag.services.ingestion.mapping import (
    build_document_parse_metadata_slot,
    map_chunks_to_stored,
    map_elements_to_stored,
)
from atlasrag.services.local_evidence.parent_context import ParentContextService
from atlasrag.services.sync.current_repair import CurrentIndexRepairService
from atlasrag.services.sync.models import (
    BuildExecutionSummary,
    DeletionSummary,
    GlobalSafetyResult,
    SyncOutcome,
)
from atlasrag.services.sync.verification import GlobalKnowledgeVerificationService
from stage13.test_m3_revalidation_and_service import NOW, Harness, principal
from stage13.test_m5_mcp_http_and_runtime import config as mcp_config
from stage13.test_stage13_5_multiformat import content, grant, manifest


def runtime(root: Path) -> RuntimeConfig:
    config = indexing_config()
    return config.model_copy(
        update={
            "infrastructure": config.infrastructure.model_copy(
                update={"knowledge_directory": str(root)}
            ),
            "part_i": config.part_i.model_copy(
                update={
                    "milvus_schema_version": "schema-v2-acl",
                    "parser_behavior_version": STDLIB_PARSER_VERSION,
                }
            ),
        }
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("fmt", ["pdf", "docx", "xlsx", "md", "txt"])
async def test_real_router_and_canonical_tables(tmp_path: Path, fmt: str) -> None:
    name = "policy." + fmt
    (tmp_path / name).write_bytes(content(fmt, "付款规则"))
    source = SourceFile.from_knowledge_directory(tmp_path, name)
    native_pdf = cast(Any, SimpleNamespace(parse=AsyncMock()))
    native = shared_parser_router(native_pdf)
    assert native.mineru is native_pdf and isinstance(native.docling, DoclingParser)
    enabled = shared_parser_router(native_pdf, StdlibDocumentParser())
    parser = enabled.parser_for(source)
    assert isinstance(
        parser, {"md": MarkdownParser, "txt": TextParser}.get(fmt, StdlibDocumentParser)
    )
    doc = await parser.parse(source, build_candidate_context(source, "a" * 64))
    assert doc.parse_info.outcome == ParseOutcome.SUCCESS
    chunks = build_chunks(doc)
    assert chunks and doc.elements
    tables = [elem for elem in doc.elements if elem.element_type == ElementType.TABLE]
    if fmt != "txt":
        assert tables and all(
            elem.source_anchor
            and elem.table_data
            and elem.table_data.source_anchor == elem.source_anchor
            for elem in tables
        )
    if fmt == "pdf":
        assert tables[0].source_anchor and tables[0].source_anchor.page_number == 2
        assert any("audit" in elem.content for elem in doc.elements)
    if fmt == "xlsx":
        assert {
            elem.source_anchor.sheet_name for elem in tables if elem.source_anchor
        } == {"预算", "核算"}
        assert tables[0].source_anchor and tables[0].source_anchor.cell_range == "A1:D5"
    if fmt == "docx":
        assert tables[0].section_path == ("采购规定",)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["corrupt", "oversize", "linked"])
async def test_binary_failure_is_canonical(tmp_path: Path, case: str) -> None:
    path = tmp_path / "p.docx"
    path.write_bytes(content("docx", "ok") if case == "linked" else b"x")
    if case == "oversize":
        with path.open("ab") as f:
            f.truncate((8 << 20) + 1)
    if case == "linked":
        os.link(path, tmp_path / "alias")
    source = SourceFile.from_knowledge_directory(tmp_path, path.name)
    result = await StdlibDocumentParser().parse(
        source, build_candidate_context(source, "a" * 64)
    )
    assert result.parse_info.outcome == ParseOutcome.FAILED and not result.elements


def test_opt_in_changes_revision_namespace(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(indexing_config().model_dump_json())
    default = load_runtime_config(config_file=path, environ={})
    enabled = load_runtime_config(
        config_file=path, environ={"ATLASRAG_MCP_STDLIB_PARSERS": "true"}
    )
    assert default.part_i.parser_behavior_version == "parser-v1"
    assert enabled == load_runtime_config(
        config_file=path, environ={}, stdlib_parsers=True
    )
    assert pipeline_fingerprint(default) != pipeline_fingerprint(enabled)
    with pytest.raises(ConfigurationError):
        load_runtime_config(
            config_file=path, environ={"ATLASRAG_MCP_STDLIB_PARSERS": "typo"}
        )


class SharedOwner:
    """Transactional PG fake with real canonical chunking, repair and global verification."""

    def __init__(self, root: Path, marker: Path) -> None:
        self.marker = marker
        self.config = runtime(root)
        self.factory = FakeUnitOfWorkFactory()
        self.index = Index()
        self.h = Harness()
        self.h.epochs.clear()
        self.gate = SimpleNamespace(mode=RuntimeMode.SERVING)
        self.local_evidence = SimpleNamespace(
            uow_factory=self.unit,
            services=replace(
                self.h.local, parent_context=ParentContextService(cast(Any, self.unit))
            ),
            redis=AsyncMock(),
        )
        self.local_evidence.redis.get_query_write_fence.return_value = "active-fence"
        self.local_evidence.redis.get_mcp_evidence_payload.return_value = None
        self.local_evidence.redis.put_fenced_mcp_evidence_payload.return_value = True
        self.shutdown = AsyncMock()
        self.corrupt = False

    async def start(self, *, begin_publication: Callable[[Path], None]) -> SharedOwner:
        begin_publication(self.marker)
        return self

    @asynccontextmanager
    async def unit(self) -> AsyncIterator[Any]:
        async with self.factory() as tx:
            epochs = self.h.epochs.copy()

            async def ensure(domain: str) -> None:
                epochs.setdefault(domain, 1)

            async def change(ident: str, **fields: object) -> None:
                row = await tx.documents.get_by_id(ident)
                assert row is not None
                await tx.documents.put(row.model_copy(update=fields))
                for domain in {row.domain_id, str(fields["domain_id"])} & epochs.keys():
                    epochs[domain] += 1

            async def commit() -> None:
                await tx.commit()
                self.h.epochs = epochs

            async def published(
                domains: tuple[str, ...], ids: list[str] | None
            ) -> tuple[StoredDocument, ...]:
                return tuple(
                    r
                    for r in await tx.documents.list()
                    if r.domain_id in domains and (ids is None or r.document_id in ids)
                )

            chunks = tuple(
                c for group in self.factory.database.chunks.values() for c in group
            )
            yield SimpleNamespace(
                chunks=SimpleNamespace(
                    list_by_ids=AsyncMock(
                        side_effect=lambda ids: tuple(
                            c for c in chunks if c.chunk_id in ids
                        )
                    )
                ),
                documents=SimpleNamespace(
                    get_by_id=tx.documents.get_by_id,
                    insert=tx.documents.put,
                    list=tx.documents.list,
                    update_security_metadata=change,
                    list_published_in_domains=published,
                ),
                domain_security=SimpleNamespace(
                    ensure_domain=ensure,
                    get_epochs=self.h.get_epochs,
                    get_states=self.h.get_states,
                ),
                commit=commit,
            )

    async def run_maintenance(self) -> Any:
        cfg = self.config
        root = Path(cfg.infrastructure.knowledge_directory)
        fp = pipeline_fingerprint(cfg)
        repair = CurrentIndexRepairService(
            self.factory,
            runtime=cfg,
            embedding=Embedding(cfg),
            index=self.index,
            clock=lambda: NOW,
        )
        for ident, row in list(self.factory.database.documents.items()):
            source = SourceFile.from_knowledge_directory(root, row.relative_source_path)
            ctx = build_candidate_context(source, fp)
            if not row.current_revision_id:
                doc = await StdlibDocumentParser().parse(source, ctx)
                assert doc.parse_info.outcome == ParseOutcome.SUCCESS
                chunks = build_chunks(doc)
                key = ident, ctx.revision_id
                self.factory.database.elements[key] = map_elements_to_stored(
                    doc.elements, created_at=NOW
                )
                self.factory.database.chunks[key] = map_chunks_to_stored(
                    chunks,
                    chunker_behavior_version=cfg.part_i.chunker_behavior_version,
                    profile_fingerprint=ChunkingProfile().profile_fingerprint,
                    created_at=NOW,
                )
                self.factory.database.documents[ident] = row.model_copy(
                    update={
                        "current_revision_id": ctx.revision_id,
                        "current_content_hash": ctx.content_hash,
                        "current_pipeline_fingerprint": fp,
                        "ingestion_status": IngestionStatus.READY,
                        "parse_metadata": {
                            "schema_version": 1,
                            "building": None,
                            "current": build_document_parse_metadata_slot(
                                doc
                            ).model_dump(mode="json"),
                        },
                    }
                )
            await repair.reconcile_current(ident)
        if self.corrupt:
            self.index.rows[0] = self.index.rows[0].model_copy(
                update={"domain_id": "wrong"}
            )
        verdict = await self.verify_published_index()
        return SimpleNamespace(
            outcome=SyncOutcome.SUCCESS, serving_safety=verdict.serving_safety
        )

    async def verify_published_index(self) -> GlobalSafetyResult:
        return await GlobalKnowledgeVerificationService(
            self.factory, self.index, self.config
        ).verify(
            deletion_summary=DeletionSummary(), build_summary=BuildExecutionSummary()
        )

    def composition(self, cfg: RuntimeConfig) -> SharedOwner:
        self.config = cfg
        return self


@pytest.mark.asyncio
async def test_bootstrap_repair_retry_and_enterprise_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "kb"
    root.mkdir()
    path = root / ".atlasrag-mcp.json"
    output = tmp_path / "versions.json"
    for name in ("limits.xlsx", "policy.pdf"):
        (root / name).write_bytes(content(name.split(".")[1], "limits"))
    grants = [grant("limits.xlsx"), grant("policy.pdf", domain="sales")]
    manifest(root, grants)
    owner = SharedOwner(root, tmp_path / "pending")
    monkeypatch.setattr(bootstrap, "shared_composition", owner.composition)
    cfg = runtime(root)
    summary = await bootstrap.run_bootstrap(cfg, path, output)
    assert summary == {
        "domains": ["finance", "sales"],
        "bootstrapped_documents": 2,
        "milvus_schema_version": "schema-v2-acl",
        "output_versions_path": str(output),
    }
    assert output.stat().st_mode & 0o777 == 0o600 and not owner.marker.exists()
    assert set(owner.h.epochs) == {"finance", "sales"}
    assert all(
        r.structured_metadata["acl_principals"] == ("alice",)
        and r.classification_rank == 1
        for r in owner.index.rows
    )
    inserted, epochs = owner.index.inserted, owner.h.epochs.copy()
    await bootstrap.run_bootstrap(cfg, path, output)
    assert owner.index.inserted == inserted and owner.h.epochs == epochs

    projected = next(r for r in owner.index.rows if r.domain_id == "finance")
    hit = MilvusSearchHit(
        chunk_id=projected.chunk_id,
        document_id=projected.document_id,
        revision_id=projected.revision_id,
        chunk_type=RetrievalChunkType.TABLE,
        content=projected.content,
        score=0.9,
    )
    owner.h.index.dense_hits = owner.h.index.bm25_hits = (hit,)
    owner.h.row = owner.factory.database.documents[hit.document_id]
    svc = _enterprise_evidence(
        cast(Any, owner),
        cfg,
        mcp_config(publication_manifest_path=str(output)),
    )
    result = await svc.search_domain_docs(
        principal=principal(expires_at_epoch_seconds=int(time.time()) + 300),
        request=SearchDomainDocsRequest(query="limits"),
    )
    assert result.status.value == "OK" and result.web_invoked is False
    (item,) = result.evidence_items
    assert item.document_version == "2026.12" and item.document_id == hit.document_id
    assert item.source_anchor and item.source_anchor.sheet_name in {"预算", "核算"}
    assert item.source_anchor.cell_range and item.citation_id == "L1"
    _, signed = (
        owner.local_evidence.redis.put_fenced_mcp_evidence_payload.await_args.args
    )
    owner.local_evidence.redis.get_mcp_evidence_payload.return_value = signed
    cached = await svc.search_domain_docs(
        principal=principal(expires_at_epoch_seconds=int(time.time()) + 300),
        request=SearchDomainDocsRequest(query="limits"),
    )
    assert (
        cached.cache_status.value == "HIT"
        and cached.evidence_items == result.evidence_items
    )
    scores = item.ranking_metadata
    assert (
        scores.dense_score == scores.bm25_score == 0.9
        and scores.rerank_score == 0.8
        and scores.fusion_score == pytest.approx(2 / 61)
    )
    assert (
        len(owner.h.index.filters) == 2
        and owner.h.index.filters[0] == owner.h.index.filters[1]
    )
    assert "sales" not in owner.h.index.filters[0]

    original = output.read_bytes()
    grants[0].update(
        acl_principals=["finance-manager"],
        classification="CONFIDENTIAL",
        document_version="2",
    )
    manifest(root, grants[:1])
    owner.corrupt = True
    with pytest.raises(ValueError, match="verification failed"):
        await bootstrap.run_bootstrap(cfg, path, output)
    assert output.read_bytes() == original and owner.marker.is_file()
    owner.corrupt = False
    await bootstrap.run_bootstrap(cfg, path, output)
    assert not owner.marker.exists() and list(
        bootstrap.load_versions(output).values()
    ) == ["2"]
    assert all(
        r.classification_rank == 2
        and r.structured_metadata["acl_principals"] == ("finance-manager",)
        for r in owner.index.rows
        if r.domain_id == "finance"
    )
    assert any(
        r.domain_id == "default_restricted"
        and r.structured_metadata["acl_principals"] == ()
        for r in owner.index.rows
    )


@pytest.mark.parametrize(
    "case",
    [
        "schema",
        "duplicates",
        "bad-id",
        "empty-acl",
        "traversal",
        "symlink",
        "hardlink",
        "manifest-link",
        "too-large",
        "missing",
    ],
)
def test_cli_refuses_invalid_input_before_start(
    tmp_path: Path, case: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        bootstrap,
        "shared_composition",
        lambda *a: pytest.fail("Invalid input reached runtime"),
    )
    root = tmp_path / "kb"
    root.mkdir()
    config = runtime(root)
    name = "policy.txt"
    f = root / name
    f.write_text("policy")
    g = grant(name)
    if case == "bad-id":
        g["document_id"] = "doc_" + "1" * 64
    if case == "empty-acl":
        g["acl_principals"] = []
    if case == "traversal":
        g["path"] = "../policy.txt"
    manifest(root, [g, g] if case == "duplicates" else [g])
    path = root / ".atlasrag-mcp.json"
    if case == "symlink":
        f.unlink()
        f.symlink_to(path)
    if case == "hardlink":
        os.link(f, tmp_path / "link")
    if case == "manifest-link":
        os.link(path, tmp_path / "linked.json")
    if case == "too-large":
        with path.open("ab") as stream:
            stream.truncate((4 << 20) + 1)
    if case == "missing":
        f.unlink()
    if case == "schema":
        config = config.model_copy(
            update={
                "part_i": config.part_i.model_copy(
                    update={"milvus_schema_version": "schema-v1"}
                )
            }
        )
    conf = tmp_path / "runtime.json"
    conf.write_text(config.model_dump_json())
    out = tmp_path / "versions.json"
    assert (
        main(
            [
                "mcp-bootstrap",
                "--config",
                str(conf),
                "--manifest",
                str(path),
                "--output-versions",
                str(out),
                "--json",
            ],
            environ={},
        )
        != 0
    )
    assert not out.exists()


def test_cli_receipt_and_transaction_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "knowledge"
    root.mkdir()
    (root / "rules.pdf").write_bytes(content("pdf", "签核"))
    manifest(root, [grant("rules.pdf")])
    cfg = tmp_path / "runtime.json"
    cfg.write_text(runtime(root).model_dump_json())
    output = tmp_path / "versions.json"
    owner = SharedOwner(root, tmp_path / "pending")
    monkeypatch.setattr(bootstrap, "shared_composition", owner.composition)
    argv = [
        "mcp-bootstrap",
        "--config",
        str(cfg),
        "--manifest",
        str(root / ".atlasrag-mcp.json"),
        "--output-versions",
        str(output),
        "--stdlib-parsers",
        "--json",
    ]
    owner.factory.fail_after("uow.commit", ValueError("private diagnostic"))
    assert main(argv, environ={}) != 0
    captured = capsys.readouterr()
    assert "private diagnostic" not in captured.out + captured.err
    assert (
        not owner.factory.database.documents
        and not owner.h.epochs
        and not output.exists()
    )
    assert owner.marker.is_file()
    assert main(argv, environ={}) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert set(receipt) == {
        "domains",
        "bootstrapped_documents",
        "milvus_schema_version",
        "output_versions_path",
    }
    assert receipt["domains"] == ["finance"] and receipt["bootstrapped_documents"] == 1
    assert not owner.marker.exists()


@pytest.mark.asyncio
async def test_final_verification_failure_retains_publication_fence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "kb"
    root.mkdir()
    (root / "rules.pdf").write_bytes(content("pdf", "审批"))
    manifest(root, [grant("rules.pdf")])
    owner = SharedOwner(root, tmp_path / "pending")
    monkeypatch.setattr(bootstrap, "shared_composition", owner.composition)
    original = owner.verify_published_index
    checks = 0

    async def verify() -> GlobalSafetyResult:
        nonlocal checks
        checks += 1
        if checks == 2:
            row = owner.index.rows[0]
            owner.index.rows[0] = row.model_copy(
                update={
                    "structured_metadata": dict(row.structured_metadata)
                    | {"acl_principals": ["wrong"]}
                }
            )
        return await original()

    monkeypatch.setattr(owner, "verify_published_index", verify)
    output = tmp_path / "versions.json"
    with pytest.raises(ValueError, match="Final projection"):
        await bootstrap.run_bootstrap(
            runtime(root), root / ".atlasrag-mcp.json", output
        )
    assert checks == 2 and not output.exists() and owner.marker.is_file()


@pytest.mark.asyncio
async def test_interrupted_publication_blocks_shared_start_before_providers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stage11.conftest import sample_runtime_config

    from atlasrag.runtime import composition
    from atlasrag.runtime.ownership import RuntimeOwnershipLock

    lock = RuntimeOwnershipLock(tmp_path / "runtime.lock")
    monkeypatch.setattr(composition, "RuntimeOwnershipLock", lambda: lock)
    monkeypatch.setattr(composition, "canonical_lock_path", lambda: lock.path)
    monkeypatch.setattr(
        composition,
        "PostgresPool",
        lambda *args, **kwargs: pytest.fail("Unfinished publication admitted"),
    )
    (tmp_path / "mcp-publication.pending").write_text("{}")
    with pytest.raises(ConfigurationError):
        await bootstrap.shared_composition(sample_runtime_config()).start()
    assert not lock.acquired
