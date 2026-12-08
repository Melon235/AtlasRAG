"""Explicit mappings from canonical representations to transient derived rows."""

from atlasrag.domain.base import DEFAULT_RESTRICTED_DOMAIN
from atlasrag.domain.enums import DEFAULT_CLASSIFICATION_RANK
from atlasrag.domain.errors import InvariantViolationError
from atlasrag.domain.indexing.models import (
    IndexStructuredMetadataV1,
    RetrievalRecord,
    RetrievalRepresentation,
)
from atlasrag.domain.ingestion.chunks import ChunkRecord
from atlasrag.domain.ingestion.document import DocumentContainer
from atlasrag.providers.index.models import JsonValue, MilvusChunkRecord
from atlasrag.providers.index.projection import MilvusRevisionProjection


def build_expected_projection(
    document: DocumentContainer,
    chunk: ChunkRecord,
    representation: RetrievalRepresentation,
    *,
    domain_id: str = DEFAULT_RESTRICTED_DOMAIN,
    classification_rank: int = DEFAULT_CLASSIFICATION_RANK,
    include_acl: bool = True,
    acl_principals: tuple[str, ...] | None = None,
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
        structured_metadata=_index_metadata(
            representation.structured_metadata, acl_principals if include_acl else None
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
        structured_metadata=representation.structured_metadata,
        domain_id=domain_id,
        classification_rank=classification_rank,
    )


def _index_metadata(
    structure: IndexStructuredMetadataV1, principals: tuple[str, ...] | None
) -> dict[str, JsonValue]:
    metadata = structure.model_dump(mode="json")
    if principals is not None:
        metadata["acl_principals"] = list(principals)
    return metadata


def map_retrieval_record_to_milvus(
    record: RetrievalRecord, *, acl_principals: tuple[str, ...] | None = None
) -> MilvusChunkRecord:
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
        structured_metadata=_index_metadata(
            validated.structured_metadata, acl_principals
        ),
        domain_id=validated.domain_id,
        classification_rank=validated.classification_rank,
    )
