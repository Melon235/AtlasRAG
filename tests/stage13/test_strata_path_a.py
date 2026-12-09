"""Offline regressions for the opt-in Strata Part I and local retrieval ports."""

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from stage3.test_candidate_services import NOW
from stage4.candidate_fakes import Embedding, Index, candidate
from stage4.indexing_fixtures import retrieval_record, table_chunk, text_chunks
from stage5.test_recovery import target_for
from stage6.test_retrieval import FakeEmbedding, FakeSearch, published, service

from atlasrag._canonical import canonical_sha256
from atlasrag.config.fingerprint import pipeline_fingerprint
from atlasrag.config.models import PartIConfig
from atlasrag.domain.enums import ClassificationLevel, RetrievalChunkType
from atlasrag.domain.errors import InvariantViolationError
from atlasrag.domain.indexing.models import (
    IndexStructuredMetadataV1,
    StrataMetadataProjection,
)
from atlasrag.domain.ingestion.source import derive_revision_id
from atlasrag.domain.mcp import SearchDomainDocsRequest
from atlasrag.domain.requests import (
    LocalRetrievalRequest,
    QueryFilters,
    StrataScopeFilter,
)
from atlasrag.providers.index.milvus import MilvusIndexProvider
from atlasrag.providers.index.projection import (
    IndexProjectionMalformedError,
    MilvusRevisionProjection,
)
from atlasrag.providers.parsing.routing import ParserRouter
from atlasrag.providers.parsing.text import TextParser
from atlasrag.repositories.postgres.records import IngestionStatus
from atlasrag.services.indexing import build
from atlasrag.services.indexing.records import map_retrieval_record_to_milvus
from atlasrag.services.ingestion.chunking import build_chunks
from atlasrag.services.local_evidence.scope import (
    PublishedRevisionSet,
    RetrievalScopeBuilder,
)
from atlasrag.services.sync.models import RecoveryBoundary
from atlasrag.services.sync.recovery import DocumentRecoveryService


def projection() -> StrataMetadataProjection:
    return StrataMetadataProjection(
        doc_id="KEP-3329",
        kep_status="implemented",
        section_role="normative",
        valid_from_ts=10,
        valid_to_ts=40,
    )


@pytest.mark.parametrize("kind", ["text", "table"])
def test_strata_none_preserves_the_native_serialized_record(kind: str) -> None:
    record = retrieval_record(text_chunks()[1] if kind == "text" else table_chunk())
    metadata = record.structured_metadata
    expected = {
        "schema_version": 1,
        "section_path": list(metadata.section_path),
        "provenance": metadata.provenance.model_dump(mode="json"),
        "source_anchor": (
            None
            if metadata.source_anchor is None
            else metadata.source_anchor.model_dump(mode="json")
        ),
    }
    assert metadata.model_dump(mode="json") == expected
    assert (
        map_retrieval_record_to_milvus(record).model_dump(mode="json")[
            "structured_metadata"
        ]
        == expected
    )
    if kind == "table":
        with pytest.raises(ValidationError):
            IndexStructuredMetadataV1.model_validate(
                {**expected, "strata": projection()}
            )


def test_fixed_strata_behavior_versions_are_the_only_extra_build_inputs(
    tmp_path: Path,
) -> None:
    _, ctx, config = candidate(tmp_path)
    legacy = config.model_dump(mode="json")
    profile = legacy["part_i"]
    for key in (
        "strata_parser_version",
        "strata_chunker_version",
        "strata_projection_format_version",
    ):
        assert key not in profile and getattr(config.part_i, key) is None
    fields = (
        "embedding_model_id",
        "embedding_model_revision",
        "embedding_tokenizer_id",
        "embedding_tokenizer_revision",
    )
    assert pipeline_fingerprint(config) == canonical_sha256(
        {
            "models": {key: legacy["models"][key] for key in fields},
            "part_i": profile,
        }
    )
    config_fields = {
        "strata_parser_version": "kep-1",
        "strata_chunker_version": "chunks-1",
        "strata_projection_format_version": "strata-json-1",
    }
    runtime = config.model_copy(
        update={"part_i": PartIConfig.model_validate(profile | config_fields)}
    )
    before = pipeline_fingerprint(runtime)
    assert before == pipeline_fingerprint(runtime.model_copy(deep=True))
    for name in config_fields:
        changed = runtime.model_copy(
            update={"part_i": runtime.part_i.model_copy(update={name: "next"})}
        )
        assert derive_revision_id(
            ctx.document_id, ctx.content_hash, before
        ) != derive_revision_id(
            ctx.document_id, ctx.content_hash, pipeline_fingerprint(changed)
        )
    for mutable in ("valid_from_ts", "acl_principals", "snapshot_id"):
        with pytest.raises(ValidationError):
            PartIConfig.model_validate(profile | config_fields | {mutable: 1})


@pytest.mark.asyncio
@pytest.mark.parametrize("custom", [False, True])
async def test_document_build_uses_default_or_injected_chunk_builder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, custom: bool
) -> None:
    factory, ctx, runtime = candidate(tmp_path)
    stored = factory.database.documents[ctx.document_id]
    factory.database.documents[ctx.document_id] = stored.model_copy(
        update={
            "ingestion_status": IngestionStatus.PARSED,
        }
    )
    embedding = Embedding(factory, runtime)
    parser = TextParser()
    calls = []

    def chosen(document: Any, profile: Any) -> Any:
        calls.append(profile)
        return build_chunks(document, profile)

    def must_not_run(*args: Any) -> Any:
        raise AssertionError("default builder called despite explicit injection")

    monkeypatch.setattr(build, "build_chunks", must_not_run if custom else chosen)
    resources = build.BuildResources(
        config=runtime,
        uow_factory=factory,
        parsers=ParserRouter(parser, parser, parser, parser),
        embedding=embedding,
        index=Index(factory, embedding),
        clock=lambda: NOW,
        chunk_builder=chosen if custom else None,
    )
    steps = build.DocumentBuildServices(resources, ctx, checkpoint=AsyncMock())
    document = await DocumentRecoveryService(
        factory,
        runtime=runtime,
        embedding=embedding,
        index=resources.index,
        clock=lambda: NOW,
    )._load_parsed(ctx)
    assert await steps.build_chunks(document) == build_chunks(
        document, resources.chunking_profile
    )
    assert calls == [resources.chunking_profile]


@pytest.mark.asyncio
async def test_recovery_reuses_chunk_builder_and_persisted_strata_projection(
    tmp_path: Path,
) -> None:
    factory, ctx, runtime = candidate(tmp_path)
    stored = factory.database.documents[ctx.document_id]
    factory.database.documents[ctx.document_id] = stored.model_copy(
        update={
            "ingestion_status": IngestionStatus.PARSED,
        }
    )
    factory.database.chunks.clear()
    embedding = Embedding(factory, runtime)
    index = Index(factory, embedding)
    calls = []

    def custom(document: Any, profile: Any) -> Any:
        calls.append(document)
        return build_chunks(document, profile)

    class Metadata:
        async def load(self, document_id, revision_id, chunk_ids, *, published):
            assert (document_id, revision_id, published) == (
                ctx.document_id,
                ctx.revision_id,
                False,
            )
            return dict.fromkeys(chunk_ids, projection())

    provider = Metadata()
    recover = DocumentRecoveryService(
        factory,
        runtime=runtime,
        embedding=embedding,
        index=index,
        clock=lambda: NOW,
        chunk_builder=custom,
        strata_metadata_provider=provider,
    )
    await recover.resume(target_for(ctx, RecoveryBoundary.PARSED), ctx.source)
    assert len(calls) == 1
    assert (
        factory.database.documents[ctx.document_id].current_revision_id
        == ctx.revision_id
    )
    assert index.rows
    assert all(
        row.model_dump(mode="json")["structured_metadata"]["strata"]
        == projection().model_dump(mode="json")
        for row in index.rows
    )


def test_public_search_schema_keeps_the_original_filter_fields() -> None:
    fields = QueryFilters.model_json_schema()["properties"]
    assert set(fields) == {"file_name", "source_type", "sheet_name"}
    schema = SearchDomainDocsRequest.model_json_schema()
    assert schema["$defs"]["QueryFilters"]["properties"] == fields
    assert "StrataScopeFilter" not in str(schema)
    with pytest.raises(ValidationError):
        QueryFilters.model_validate({"target_commit_ts": 10})
    with pytest.raises(ValidationError):
        StrataScopeFilter.model_validate({"target_commit_ts": None})
    with pytest.raises(ValidationError):
        StrataScopeFilter.model_validate({})


@pytest.mark.asyncio
async def test_authorized_strata_scope_reaches_both_searches_and_short_circuits() -> (
    None
):
    request = LocalRetrievalRequest(
        original_query="KEP design", retrieval_query="KEP design"
    )
    builder = RetrievalScopeBuilder()
    strata_filter = StrataScopeFilter(
        target_commit_ts=19,
        section_roles=("normative",),
        logical_doc_ids=('KEP-"escaped"',),
        kep_statuses=("implemented",),
    )
    scope = builder.build_strata_scope(
        strata_filter,
        authorized_domains=("strata-sig-apps",),
        classification_ceiling=ClassificationLevel.PUBLIC_INTERNAL,
    )
    assert scope.chunk_types == (RetrievalChunkType.TEXT_CHILD,)
    with pytest.raises(ValidationError):
        type(scope).model_validate(
            scope.model_copy(
                update={
                    "chunk_types": (
                        RetrievalChunkType.TEXT_CHILD,
                        RetrievalChunkType.TABLE,
                    ),
                }
            )
        )

    search, embedding = FakeSearch(), FakeEmbedding()
    hybrid = service(embedding, search, published())
    load_global = AsyncMock(side_effect=AssertionError("global snapshot fallback"))
    hybrid._snapshot.load = load_global
    with pytest.raises(InvariantViolationError):
        await hybrid.retrieve(request, scope=scope)
    with pytest.raises(InvariantViolationError):
        await hybrid.retrieve(
            request, scope=scope, published=published(), authorized_domains=("other",)
        )
    await hybrid.retrieve(request, scope=scope, published=PublishedRevisionSet())
    for field in ("section_roles", "logical_doc_ids", "kep_statuses"):
        empty = builder.build_strata_scope(
            strata_filter.model_copy(update={field: ()}),
            authorized_domains=("strata-sig-apps",),
            classification_ceiling=ClassificationLevel.PUBLIC_INTERNAL,
        )
        await hybrid.retrieve(request, scope=empty, published=published())
    load_global.assert_not_awaited()
    assert not search.filters and not embedding.queries

    result = await hybrid.retrieve(request, scope=scope, published=published())
    expression, other = search.filters
    assert expression == other
    assert 'chunk_type in ["TEXT_CHILD"]' in expression and "TABLE" not in expression
    assert (
        '["valid_from_ts"] <= 19' in expression and '["valid_to_ts"] > 19' in expression
    )
    assert '["section_role"] in ["normative"]' in expression
    assert '["kep_status"] in ["implemented"]' in expression
    assert r'["doc_id"] in ["KEP-\"escaped\""]' in expression
    assert result.dense.candidates and result.bm25.candidates


@pytest.mark.asyncio
@pytest.mark.parametrize("corrupt", [False, True])
async def test_metadata_upsert_verifies_complete_strong_rows(corrupt: bool) -> None:
    record = map_retrieval_record_to_milvus(retrieval_record(text_chunks()[1]))
    initial = record.model_dump(mode="json")
    expected = MilvusRevisionProjection.model_validate(
        {
            **record.model_dump(mode="json", exclude={"dense_vector"}),
            "structured_metadata": {
                **initial["structured_metadata"],
                "strata": projection().model_dump(mode="json"),
            },
        }
    )

    class Client:
        current = initial.copy()
        writes = 0
        reads = 0

        def query(self, **kwargs):
            assert kwargs["consistency_level"] == "Strong"
            assert self.current["chunk_id"] in kwargs["filter"]
            self.reads += 1
            return [self.current]

        def upsert(self, **kwargs):
            self.writes += 1
            (self.current,) = kwargs["data"]
            if corrupt:
                self.current = self.current | {"dense_vector": [0.0, 0.0, 1.0]}
            return {"upsert_count": 1, "ids": [self.current["chunk_id"]]}

    client = Client()
    index = MilvusIndexProvider(client, embedding_dimension=3)
    if corrupt:
        with pytest.raises(IndexProjectionMalformedError):
            await index.upsert_structured_metadata_in_place([expected])
    else:
        await index.upsert_structured_metadata_in_place([expected])
        fields = expected.model_dump(mode="json")
        assert client.current == {**fields, "dense_vector": initial["dense_vector"]}
        await index.upsert_structured_metadata_in_place([expected])
    assert client.writes == 1
    assert client.reads == (2 if corrupt else 4)
