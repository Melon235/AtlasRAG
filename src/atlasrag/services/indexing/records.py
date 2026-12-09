"""Explicit mappings from canonical representations to transient derived rows."""

from collections.abc import Sequence

from atlasrag.domain.base import DEFAULT_RESTRICTED_DOMAIN
from atlasrag.domain.enums import DEFAULT_CLASSIFICATION_RANK
from atlasrag.domain.errors import InvariantViolationError
from atlasrag.domain.indexing.models import (
    IndexStructuredMetadataV1,
    RetrievalRecord,
    RetrievalRepresentation,
    StrataMetadataProjection,
)
from atlasrag.domain.ingestion.chunks import ChunkRecord, RetrievalRole
from atlasrag.domain.ingestion.document import DocumentContainer
from atlasrag.providers.index.models import MilvusChunkRecord
from atlasrag.providers.index.projection import MilvusRevisionProjection
from atlasrag.services.indexing.ports import StrataMetadataProvider


async def load_strata_metadata(
    provider: StrataMetadataProvider | None,
    document: DocumentContainer,
    chunks: Sequence[ChunkRecord],
    *,
    published: bool,
) -> dict[str, StrataMetadataProjection]:
    if provider is None:
        return {}
    chunk_ids = tuple(
        chunk.chunk_id
        for chunk in chunks
        if chunk.retrieval_role is RetrievalRole.RETRIEVABLE
    )
    metadata = await provider.load(
        document.document_id, document.revision_id, chunk_ids, published=published
    )
    if metadata and metadata.keys() != set(chunk_ids):
        raise InvariantViolationError
    return metadata


def _structured_metadata(
    representation: RetrievalRepresentation,
    strata: StrataMetadataProjection | None,
) -> IndexStructuredMetadataV1:
    if strata is None:
        return representation.structured_metadata
    return IndexStructuredMetadataV1.model_validate(
        {
            **representation.structured_metadata.model_dump(mode="python"),
            "strata": strata,
        }
    )


def build_expected_projection(
    document: DocumentContainer,
    chunk: ChunkRecord,
    representation: RetrievalRepresentation,
    *,
    domain_id: str = DEFAULT_RESTRICTED_DOMAIN,
    classification_rank: int = DEFAULT_CLASSIFICATION_RANK,
    include_acl: bool = True,
    strata: StrataMetadataProjection | None = None,
) -> MilvusRevisionProjection:
    """Derive scalar verification authority without embeddings or placeholder vectors."""
    if (document.document_id, document.revision_id) != (
        chunk.document_id,
        chunk.revision_id,
    ) or (
        representation.chunk_id,
        representation.document_id,
        representation.revision_id,
    ) != (chunk.chunk_id, chunk.document_id, chunk.revision_id):
        raise InvariantViolationError
    return MilvusRevisionProjection(
        chunk_id=chunk.chunk_id,
        document_id=chunk.document_id,
        revision_id=chunk.revision_id,
        parent_id=chunk.parent_id,
        file_name=document.source.file_name,
        chunk_type=representation.chunk_type.value,
        source_type=document.source.source_type.value,
        content=representation.dense_text,
        sparse_text=representation.sparse_text,
        structured_metadata=_structured_metadata(representation, strata).model_dump(
            mode="json"
        ),
        domain_id=domain_id if include_acl else DEFAULT_RESTRICTED_DOMAIN,
        classification_rank=classification_rank
        if include_acl
        else DEFAULT_CLASSIFICATION_RANK,
    )


def build_retrieval_record(
    document: DocumentContainer,
    chunk: ChunkRecord,
    representation: RetrievalRepresentation,
    dense_vector: tuple[float, ...],
    *,
    domain_id: str = DEFAULT_RESTRICTED_DOMAIN,
    classification_rank: int = DEFAULT_CLASSIFICATION_RANK,
    strata: StrataMetadataProjection | None = None,
) -> RetrievalRecord:
    """Attach canonical source/Parent identities to one already validated vector."""
    if (document.document_id, document.revision_id) != (
        chunk.document_id,
        chunk.revision_id,
    ) or (
        representation.chunk_id,
        representation.document_id,
        representation.revision_id,
    ) != (chunk.chunk_id, chunk.document_id, chunk.revision_id):
        raise InvariantViolationError
    return RetrievalRecord(
        chunk_id=representation.chunk_id,
        document_id=representation.document_id,
        revision_id=representation.revision_id,
        file_name=document.source.file_name,
        parent_id=chunk.parent_id,
        chunk_type=representation.chunk_type,
        source_type=document.source.source_type,
        content=representation.dense_text,
        sparse_text=representation.sparse_text,
        dense_vector=dense_vector,
        structured_metadata=_structured_metadata(representation, strata),
        domain_id=domain_id,
        classification_rank=classification_rank,
    )


def map_retrieval_record_to_milvus(record: RetrievalRecord) -> MilvusChunkRecord:
    """Serialize typed structural facts explicitly at the existing Milvus boundary."""
    validated = RetrievalRecord.model_validate(record)
    return MilvusChunkRecord(
        chunk_id=validated.chunk_id,
        document_id=validated.document_id,
        revision_id=validated.revision_id,
        file_name=validated.file_name,
        parent_id=validated.parent_id,
        chunk_type=validated.chunk_type,
        source_type=validated.source_type,
        content=validated.content,
        sparse_text=validated.sparse_text,
        dense_vector=validated.dense_vector,
        structured_metadata=validated.structured_metadata.model_dump(mode="json"),
        domain_id=validated.domain_id,
        classification_rank=validated.classification_rank,
    )
