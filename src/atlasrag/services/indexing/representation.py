"""Lossless representation construction bound to PartIConfig.representation_version."""

from dataclasses import dataclass

from pydantic import TypeAdapter

from atlasrag.domain.enums import RetrievalChunkType
from atlasrag.domain.indexing.failures import RepresentationInputLimitError
from atlasrag.domain.indexing.models import (
    INDEX_TEXT_MAX_BYTES,
    IndexStructuredMetadataV1,
    RepresentationProfile,
    RepresentationProfileV1,
    RepresentationProfileV2,
    RetrievalRepresentation,
)
from atlasrag.domain.ingestion.chunks import (
    ChunkRecord,
    ChunkType,
    TableProvenance,
    TextChildProvenance,
    render_table_slice,
)

SUPPORTED_REPRESENTATION_VERSIONS = frozenset(
    {"representation-v1", "representation-v2"}
)
_REPRESENTATION_PROFILE_ADAPTER: TypeAdapter[RepresentationProfile] = TypeAdapter(
    RepresentationProfile
)


def representation_profile_for_version(
    representation_version: str,
) -> RepresentationProfile:
    """Resolve one supported closed representation profile from version identifier."""
    if representation_version == "representation-v1":
        return RepresentationProfileV1()
    if representation_version == "representation-v2":
        return RepresentationProfileV2()
    raise ValueError(f"unsupported representation_version: {representation_version!r}")


def contextualize_table_text(table_text: str, section_path: tuple[str, ...]) -> str:
    """Prefix rendered table text with its canonical section_path breadcrumb when present."""
    if not section_path:
        return table_text
    return f"{' > '.join(section_path)}\n{table_text}"


@dataclass(frozen=True, init=False)
class RepresentationBuilder:
    """Bind the closed profile to PartIConfig.representation_version.

    The caller supplies the configured version and may lower the UTF-8 capacity.
    The default capacity matches the existing derived index text column.
    """

    profile: RepresentationProfile
    max_text_bytes: int

    def __init__(
        self,
        profile: RepresentationProfile,
        *,
        representation_version: str,
        max_text_bytes: int = INDEX_TEXT_MAX_BYTES,
    ) -> None:
        if not isinstance(profile, (RepresentationProfileV1, RepresentationProfileV2)):
            raise TypeError(
                "profile must be a RepresentationProfileV1 or RepresentationProfileV2"
            )
        validated = _REPRESENTATION_PROFILE_ADAPTER.validate_python(profile)
        if (
            not isinstance(representation_version, str)
            or representation_version != validated.representation_version
        ):
            raise ValueError("configured representation_version does not match profile")
        if (
            isinstance(max_text_bytes, bool)
            or not isinstance(max_text_bytes, int)
            or not 1 <= max_text_bytes <= INDEX_TEXT_MAX_BYTES
        ):
            raise ValueError(
                f"max_text_bytes must be an integer in [1, {INDEX_TEXT_MAX_BYTES}]"
            )
        object.__setattr__(self, "profile", validated)
        object.__setattr__(self, "max_text_bytes", max_text_bytes)

    def build(self, chunk: ChunkRecord) -> RetrievalRepresentation:
        """Revalidate a canonical retrievable chunk before emitting its text."""
        if not isinstance(chunk, ChunkRecord):
            raise TypeError("chunk must be a canonical ChunkRecord")
        if set(vars(chunk)) - set(ChunkRecord.model_fields):
            raise ValueError("unknown chunk fields")
        validated = ChunkRecord.model_validate(chunk)
        if validated != chunk:
            raise ValueError("chunk must already be canonical")
        if validated.chunk_type is ChunkType.TEXT_PARENT:
            raise ValueError("TEXT_PARENT is not retrievable")
        assert isinstance(validated.provenance, (TextChildProvenance, TableProvenance))
        text = validated.raw_content
        anchor = None
        if validated.chunk_type is ChunkType.TABLE:
            assert validated.table_slice is not None
            text = render_table_slice(validated.table_slice)
            if isinstance(self.profile, RepresentationProfileV2):
                text = contextualize_table_text(text, validated.section_path)
            anchor = validated.table_slice.source_anchor
        actual_bytes = len(text.encode("utf-8"))
        if actual_bytes > self.max_text_bytes:
            raise RepresentationInputLimitError(
                actual_bytes=actual_bytes, max_bytes=self.max_text_bytes
            )
        return RetrievalRepresentation(
            chunk_id=validated.chunk_id,
            document_id=validated.document_id,
            revision_id=validated.revision_id,
            chunk_type=RetrievalChunkType(validated.chunk_type.value),
            dense_text=text,
            sparse_text=text,
            structured_metadata=IndexStructuredMetadataV1(
                section_path=validated.section_path,
                provenance=validated.provenance,
                source_anchor=anchor,
            ),
        )
