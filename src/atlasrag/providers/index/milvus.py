"""Async boundary around PyMilvus's synchronous derived-index operations."""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import AsyncGenerator, Callable, Mapping, Sequence
from contextlib import aclosing
from typing import Protocol, TypeVar

from pydantic import TypeAdapter, ValidationError
from pymilvus.exceptions import (  # type: ignore[import-untyped]
    DataNotMatchException,
    DataTypeNotMatchException,
)

from atlasrag.domain.enums import RetrievalChunkType
from atlasrag.domain.errors import (
    ConfigurationError,
    DependencyTimeoutError,
    DependencyUnavailableError,
    InvariantViolationError,
    ProviderResponseError,
)
from atlasrag.domain.indexing.models import IndexStructuredMetadataV1
from atlasrag.providers.index.models import (
    CanonicalId,
    MilvusChunkRecord,
    MilvusSearchHit,
    validate_milvus_record,
    validate_milvus_record_set,
)
from atlasrag.providers.index.projection import (
    PROJECTION_FIELDS,
    IndexProjectionMalformedError,
    IndexWriteRejectedError,
    MilvusRevisionProjection,
)
from atlasrag.providers.index.schema import (
    COLLECTION_NAME,
    MILVUS_SCHEMA_VERSION_V2_ACL,
    build_collection_schema,
    build_index_params,
    collection_schema_mismatches,
    index_schema_mismatches,
)

_ResultT = TypeVar("_ResultT")
_CANONICAL_ID = TypeAdapter(CanonicalId)
_COLLECTION_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,254}\Z")
_MAX_QUERY_BATCH_SIZE = 16_384
# Bound transient payload materialization independently of query pagination.
_MAX_INSERT_BATCH_SIZE = 16_384


class _MilvusClient(Protocol):
    def has_collection(self, **kwargs: object) -> object: ...

    def create_collection(self, **kwargs: object) -> object: ...

    def describe_collection(self, **kwargs: object) -> object: ...

    def list_indexes(self, **kwargs: object) -> object: ...

    def describe_index(self, **kwargs: object) -> object: ...

    def load_collection(self, **kwargs: object) -> object: ...

    def delete(self, **kwargs: object) -> object: ...

    def flush(self, **kwargs: object) -> object: ...

    def insert(self, **kwargs: object) -> object: ...

    def upsert(self, **kwargs: object) -> object: ...

    def query(self, **kwargs: object) -> object: ...

    def search(self, **kwargs: object) -> object: ...

    def query_iterator(self, **kwargs: object) -> object: ...

    def close(self) -> object: ...


async def _await_settled(task: asyncio.Task[_ResultT]) -> _ResultT:
    """Do not propagate cancellation while an owned operation is still running."""

    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
        try:
            task.result()
        except (Exception, asyncio.CancelledError):
            pass
        raise


def _is_timeout_failure(error: Exception) -> bool:
    if isinstance(error, TimeoutError):
        return True
    code = getattr(error, "code", None)
    if callable(code):
        try:
            status = code()
        except Exception:
            status = None
        status_name = getattr(status, "name", status)
        if str(status_name).upper().endswith("DEADLINE_EXCEEDED"):
            return True
    text = f"{type(error).__name__} {error}".upper()
    return any(
        marker in text for marker in ("DEADLINE_EXCEEDED", "TIMED OUT", "TIMEOUT")
    )


_SEARCH_OUTPUT_FIELDS = (
    "chunk_id",
    "document_id",
    "revision_id",
    "parent_id",
    "chunk_type",
    "content",
)
_MAX_SEARCH_LIMIT = 1_000


def _search_limit(value: object) -> int:
    if type(value) is not int or not 1 <= value <= _MAX_SEARCH_LIMIT:
        raise InvariantViolationError
    return value


def _search_expression(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise InvariantViolationError
    return value


def _search_vector(value: object, dimension: int) -> list[float]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise InvariantViolationError
    if len(value) != dimension:
        raise InvariantViolationError
    rows: list[float] = []
    for component in value:
        if isinstance(component, bool) or not isinstance(component, (int, float)):
            raise InvariantViolationError
        number = float(component)
        if not math.isfinite(number):
            raise InvariantViolationError
        rows.append(number)
    return rows


def _search_hits(response: object, *, limit: int) -> tuple[MilvusSearchHit, ...]:
    if not isinstance(response, list) or len(response) != 1:
        raise ProviderResponseError
    raw_hits = response[0]
    if not isinstance(raw_hits, list) or len(raw_hits) > limit:
        raise ProviderResponseError
    hits: list[MilvusSearchHit] = []
    identities: set[str] = set()
    for raw in raw_hits:
        if not isinstance(raw, Mapping):
            raise ProviderResponseError
        entity = raw.get("entity")
        if not isinstance(entity, Mapping):
            entity = raw
        payload: dict[str, object] = {}
        for field_name in _SEARCH_OUTPUT_FIELDS:
            value = entity.get(field_name)
            if field_name == "chunk_id" and value is None:
                value = raw.get("id")
            payload[field_name] = value
        payload["score"] = raw.get("distance", raw.get("score"))
        try:
            hit = MilvusSearchHit.model_validate(payload)
        except (ValidationError, TypeError, ValueError):
            raise ProviderResponseError from None
        if hit.chunk_id in identities:
            raise ProviderResponseError
        identities.add(hit.chunk_id)
        hits.append(hit)
    return tuple(hits)


async def _run_sync(
    operation: Callable[..., _ResultT],
    /,
    *args: object,
    **kwargs: object,
) -> _ResultT:
    """Run one SDK operation off-loop and translate only its exception boundary."""

    try:
        worker = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
        return await _await_settled(worker)
    except Exception as error:
        if _is_timeout_failure(error):
            raise DependencyTimeoutError from None
        # PyMilvus may expose MilvusException, grpc failures, built-in socket
        # errors, or wrapped runtime errors depending on the failing operation.
        raise DependencyUnavailableError from None


async def _settle_index_task(task: asyncio.Task[_ResultT]) -> _ResultT:
    """Settle new index operations with cancellation taking precedence.

    A worker's late rejection must not turn an already cancelled build into a
    business failure. Stage 2's runner and replacement semantics stay unchanged.
    """

    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        try:
            task.result()
        except (Exception, asyncio.CancelledError):
            pass
        raise


def _validate_collection_name(value: object) -> str:
    if not isinstance(value, str) or _COLLECTION_NAME.fullmatch(value) is None:
        raise InvariantViolationError
    return value


def _validate_timeout(value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise InvariantViolationError
    return float(value)


def _validate_batch_size(value: object) -> int:
    if type(value) is not int or not 1 <= value <= _MAX_QUERY_BATCH_SIZE:
        raise InvariantViolationError
    return value


def _local_identifier(value: object) -> str:
    try:
        return _CANONICAL_ID.validate_python(value)
    except ValidationError:
        raise InvariantViolationError from None


def _response_identifier(value: object) -> str:
    try:
        return _CANONICAL_ID.validate_python(value)
    except ValidationError:
        raise ProviderResponseError from None


def _literal(value: str) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _revision_filter(document_id: str, revision_id: str) -> str:
    return (
        f"document_id == {_literal(document_id)} and "
        f"revision_id == {_literal(revision_id)}"
    )


def _document_filter(document_id: str) -> str:
    return f"document_id == {_literal(document_id)}"


_ALL_RECORDS_FILTER = 'chunk_id != ""'


def _expect_none(response: object) -> None:
    if response is not None:
        raise ProviderResponseError


def _validate_has_collection(response: object) -> bool:
    if type(response) is not bool:
        raise ProviderResponseError
    return response


def _validate_index_names(response: object) -> tuple[str, ...]:
    if not isinstance(response, (list, tuple)):
        raise ProviderResponseError
    names: list[str] = []
    seen: set[str] = set()
    for value in response:
        if not isinstance(value, str) or not value or value in seen:
            raise ProviderResponseError
        seen.add(value)
        names.append(value)
    return tuple(sorted(names))


def _validate_insert_response(
    response: object,
    expected_ids: tuple[str, ...],
    *,
    count_key: str = "insert_count",
) -> None:
    if not isinstance(response, Mapping):
        raise ProviderResponseError
    count = response.get(count_key)
    raw_ids = response.get("ids")
    if type(count) is not int or count != len(expected_ids):
        raise ProviderResponseError
    if isinstance(raw_ids, (str, bytes, bytearray)) or not isinstance(
        raw_ids, Sequence
    ):
        raise ProviderResponseError
    actual_ids = tuple(_response_identifier(value) for value in raw_ids)
    if (
        len(actual_ids) != len(expected_ids)
        or len(set(actual_ids)) != len(actual_ids)
        or set(actual_ids) != set(expected_ids)
    ):
        raise ProviderResponseError


def _validate_delete_response(response: object) -> int:
    if not isinstance(response, Mapping):
        raise ProviderResponseError
    count = response.get("delete_count")
    if type(count) is not int or count < 0:
        raise ProviderResponseError
    return count


def _validate_count_response(response: object) -> int:
    if not isinstance(response, (list, tuple)) or len(response) != 1:
        raise ProviderResponseError
    row = response[0]
    if not isinstance(row, Mapping) or set(row) != {"count(*)"}:
        raise ProviderResponseError
    count = row["count(*)"]
    if type(count) is not int or count < 0:
        raise ProviderResponseError
    return count


def _validate_identity_page(
    response: object,
    *,
    batch_size: int,
) -> tuple[str, ...]:
    if not isinstance(response, (list, tuple)) or len(response) > batch_size:
        raise ProviderResponseError
    identities: list[str] = []
    for row in response:
        if not isinstance(row, Mapping) or set(row) != {"chunk_id"}:
            raise ProviderResponseError
        identities.append(_response_identifier(row["chunk_id"]))
    return tuple(identities)


def _record_payload(
    record: MilvusChunkRecord, schema_version: str = MILVUS_SCHEMA_VERSION_V2_ACL
) -> dict[str, object]:
    serialized = record.model_dump(mode="json")
    metadata = serialized["structured_metadata"]
    if not isinstance(metadata, dict):
        raise InvariantViolationError
    return {
        "chunk_id": record.chunk_id,
        "document_id": record.document_id,
        "revision_id": record.revision_id,
        "file_name": record.file_name,
        "parent_id": record.parent_id,
        "chunk_type": record.chunk_type.value,
        "source_type": record.source_type.value,
        "content": record.content,
        "sparse_text": record.sparse_text,
        "dense_vector": list(record.dense_vector),
        "structured_metadata": metadata,
        **(
            {
                "domain_id": record.domain_id,
                "classification_rank": record.classification_rank,
            }
            if schema_version == MILVUS_SCHEMA_VERSION_V2_ACL
            else {}
        ),
    }


class MilvusIndexProvider:
    """Technical async capability over the rebuildable Milvus index."""

    def __init__(
        self,
        client: _MilvusClient,
        *,
        embedding_dimension: int,
        analyzer: str = "standard",
        schema_version: str = MILVUS_SCHEMA_VERSION_V2_ACL,
        collection_name: str = COLLECTION_NAME,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._client = client
        self._collection_name = _validate_collection_name(collection_name)
        self._timeout_seconds = _validate_timeout(timeout_seconds)
        self._embedding_dimension = embedding_dimension
        self._analyzer = analyzer
        self._schema_version = schema_version
        self._projection_fields = [
            f
            for f in PROJECTION_FIELDS
            if schema_version == MILVUS_SCHEMA_VERSION_V2_ACL
            or f not in {"domain_id", "classification_rank"}
        ]
        # Build eagerly so all local configuration errors precede SDK calls.
        self._schema = build_collection_schema(
            embedding_dimension,
            analyzer=analyzer,
            schema_version=schema_version,
        )
        self._index_params = build_index_params()

    @property
    def embedding_dimension(self) -> int:
        """Configured dimension; initialize validates it against the actual schema."""
        return self._embedding_dimension

    @property
    def analyzer(self) -> str:
        """Configured analyzer; initialize validates it against the actual schema."""
        return self._analyzer

    async def _call(
        self,
        operation: Callable[..., _ResultT],
        /,
        **kwargs: object,
    ) -> _ResultT:
        return await _run_sync(
            operation,
            **kwargs,
            timeout=self._timeout_seconds,
        )

    async def initialize(self) -> None:
        """Create a missing collection or fail closed on any incompatibility."""

        exists = _validate_has_collection(
            await self._call(
                self._client.has_collection,
                collection_name=self._collection_name,
            )
        )
        if not exists:
            response = await self._call(
                self._client.create_collection,
                collection_name=self._collection_name,
                schema=self._schema,
                index_params=self._index_params,
            )
            _expect_none(response)
            return

        collection_description = await self._call(
            self._client.describe_collection,
            collection_name=self._collection_name,
        )
        index_names = _validate_index_names(
            await self._call(
                self._client.list_indexes,
                collection_name=self._collection_name,
            )
        )
        index_descriptions = []
        for index_name in index_names:
            index_descriptions.append(
                await self._call(
                    self._client.describe_index,
                    collection_name=self._collection_name,
                    index_name=index_name,
                )
            )

        collection_mismatches = collection_schema_mismatches(
            collection_description,
            embedding_dimension=self._embedding_dimension,
            analyzer=self._analyzer,
            schema_version=self._schema_version,
            collection_name=self._collection_name,
        )
        index_mismatches = index_schema_mismatches(index_descriptions)
        if collection_mismatches or index_mismatches:
            raise ConfigurationError

        response = await self._call(
            self._client.load_collection,
            collection_name=self._collection_name,
        )
        _expect_none(response)

    async def replace_revision_set(
        self,
        records: Sequence[MilvusChunkRecord],
        *,
        document_id: str,
        revision_id: str,
    ) -> None:
        """Replace one candidate revision with a complete validated exact set."""

        validated = validate_milvus_record_set(
            records,
            document_id=document_id,
            revision_id=revision_id,
            embedding_dimension=self._embedding_dimension,
        )
        payloads = [
            _record_payload(record, self._schema_version) for record in validated
        ]
        expected_ids = tuple(record.chunk_id for record in validated)
        expression = _revision_filter(document_id, revision_id)

        replacement = asyncio.create_task(
            self._replace_validated_set(
                payloads,
                expected_ids=expected_ids,
                expression=expression,
            )
        )
        await _await_settled(replacement)

    async def _replace_validated_set(
        self,
        payloads: list[dict[str, object]],
        *,
        expected_ids: tuple[str, ...],
        expression: str,
    ) -> None:
        """Finish a validated replacement before propagating caller cancellation."""

        deleted = await self._call(
            self._client.delete,
            collection_name=self._collection_name,
            filter=expression,
        )
        _validate_delete_response(deleted)
        await self._visibility_barrier()
        if not payloads:
            return

        inserted = await self._call(
            self._client.insert,
            collection_name=self._collection_name,
            data=payloads,
        )
        _validate_insert_response(inserted, expected_ids)
        await self._visibility_barrier()

    async def count_revision(self, document_id: str, revision_id: str) -> int:
        document_id = _local_identifier(document_id)
        revision_id = _local_identifier(revision_id)
        response = await self._call(
            self._client.query,
            collection_name=self._collection_name,
            filter=_revision_filter(document_id, revision_id),
            output_fields=["count(*)"],
            consistency_level="Strong",
        )
        return _validate_count_response(response)

    async def insert_revision_batch(
        self,
        records: Sequence[MilvusChunkRecord],
        *,
        document_id: str,
        revision_id: str,
    ) -> None:
        """Append one bounded, completely validated batch; never delete rows."""

        if not isinstance(records, Sequence) or len(records) > _MAX_INSERT_BATCH_SIZE:
            raise InvariantViolationError
        validated = validate_milvus_record_set(
            records,
            document_id=document_id,
            revision_id=revision_id,
            embedding_dimension=self._embedding_dimension,
        )
        payloads = [
            _record_payload(record, self._schema_version) for record in validated
        ]
        if not payloads:
            return
        # This boundary intentionally differs from the Stage 2 generic runner:
        # only typed deterministic data errors become candidate rejection.
        try:
            worker = asyncio.create_task(
                asyncio.to_thread(
                    self._client.insert,
                    collection_name=self._collection_name,
                    data=payloads,
                    timeout=self._timeout_seconds,
                )
            )
            response = await _settle_index_task(worker)
        except (DataNotMatchException, DataTypeNotMatchException):
            raise IndexWriteRejectedError from None
        except Exception as error:
            if _is_timeout_failure(error):
                raise DependencyTimeoutError from None
            raise DependencyUnavailableError from None
        _validate_insert_response(response, tuple(row.chunk_id for row in validated))

    async def wait_revision_visible(self, document_id: str, revision_id: str) -> None:
        """Flush prior writes before a Strong projection verifies this revision."""

        _local_identifier(document_id)
        _local_identifier(revision_id)
        await _settle_index_task(asyncio.create_task(self._visibility_barrier()))

    async def upsert_structured_metadata_in_place(
        self, expected: Sequence[MilvusRevisionProjection]
    ) -> None:
        """Update a bounded batch of Strata children under the caller's write lock.

        Sparse vectors are generated by Milvus from the unchanged sparse_text.
        Require all target rows to exist and verify every insertable field.
        """
        if not expected:
            return
        if self._schema_version != MILVUS_SCHEMA_VERSION_V2_ACL:
            raise InvariantViolationError
        _validate_batch_size(len(expected))
        projections = {
            _local_identifier(row.chunk_id): row.model_dump(mode="json")
            for row in expected
        }
        if len(projections) != len(expected) or any(
            row.chunk_type != RetrievalChunkType.TEXT_CHILD.value
            or IndexStructuredMetadataV1.model_validate(
                row.model_dump(mode="json")["structured_metadata"]
            ).strata
            is None
            for row in expected
        ):
            raise InvariantViolationError

        await _settle_index_task(
            asyncio.create_task(self._update_metadata(projections))
        )

    async def _update_metadata(self, projections: dict[str, dict[str, object]]) -> None:
        ids = tuple(projections)
        before = await self._read_upsert_rows(ids)
        expected_rows = {}
        changed = []
        for chunk_id, fields in projections.items():
            raw = before[chunk_id]
            target = {**fields, "dense_vector": raw["dense_vector"]}
            if {**raw, "structured_metadata": target["structured_metadata"]} != target:
                raise IndexProjectionMalformedError
            expected_rows[chunk_id] = target
            if json.dumps(raw["structured_metadata"], sort_keys=True) != json.dumps(
                target["structured_metadata"], sort_keys=True
            ):
                changed.append(target)

        if changed:
            response = await self._call(
                self._client.upsert, collection_name=self._collection_name, data=changed
            )
            changed_ids = tuple(_local_identifier(row["chunk_id"]) for row in changed)
            _validate_insert_response(response, changed_ids, count_key="upsert_count")
        observed = await self._read_upsert_rows(ids)
        if json.dumps(observed, sort_keys=True) != json.dumps(
            expected_rows, sort_keys=True
        ):
            raise IndexProjectionMalformedError

    async def _read_upsert_rows(
        self, ids: tuple[str, ...]
    ) -> dict[str, dict[str, object]]:
        values = ", ".join(_literal(chunk_id) for chunk_id in ids)
        response = await self._call(
            self._client.query,
            collection_name=self._collection_name,
            filter=f"chunk_id in [{values}]",
            output_fields=[*self._projection_fields, "dense_vector"],
            consistency_level="Strong",
            limit=len(ids),
        )
        if not isinstance(response, (list, tuple)) or len(response) != len(ids):
            raise IndexProjectionMalformedError
        rows = {}
        try:
            for raw in response:
                record = validate_milvus_record(
                    MilvusChunkRecord.model_validate(raw),
                    embedding_dimension=self._embedding_dimension,
                )
                rows[record.chunk_id] = _record_payload(record)
        except (ValidationError, InvariantViolationError):
            raise IndexProjectionMalformedError from None
        if rows.keys() != set(ids):
            raise IndexProjectionMalformedError
        return rows

    async def iter_revision_projection(
        self,
        document_id: str,
        revision_id: str,
        *,
        batch_size: int = 1_000,
    ) -> AsyncGenerator[MilvusRevisionProjection, None]:
        """Yield every observed row for one exact document/revision scope."""
        document_id = _local_identifier(document_id)
        revision_id = _local_identifier(revision_id)
        async with aclosing(
            self._iter_projection(
                _revision_filter(document_id, revision_id), batch_size=batch_size
            )
        ) as rows:
            async for row in rows:
                yield row

    async def iter_document_projection(
        self,
        document_id: str,
        *,
        batch_size: int = 1_000,
    ) -> AsyncGenerator[MilvusRevisionProjection, None]:
        """Yield every revision row belonging to one canonical document."""
        document_id = _local_identifier(document_id)
        async with aclosing(
            self._iter_projection(_document_filter(document_id), batch_size=batch_size)
        ) as rows:
            async for row in rows:
                yield row

    async def iter_all_projection(
        self,
        *,
        batch_size: int = 1_000,
    ) -> AsyncGenerator[MilvusRevisionProjection, None]:
        """Yield every searchable row in the collection without filtering."""
        async with aclosing(
            self._iter_projection(_ALL_RECORDS_FILTER, batch_size=batch_size)
        ) as rows:
            async for row in rows:
                yield row

    async def _iter_projection(
        self, filter_expression: str, *, batch_size: int
    ) -> AsyncGenerator[MilvusRevisionProjection, None]:
        """Yield every observed scalar row using bounded Strong pages.

        Consumers must call ``aclose`` on early exit (for example using
        ``contextlib.aclosing``). Full traversal closes automatically. Neither
        IDs nor types are filtered or deduplicated before independent comparison.
        """

        if not isinstance(filter_expression, str) or not filter_expression:
            raise InvariantViolationError
        batch_size = _validate_batch_size(batch_size)
        iterator: object | None = None
        primary_error: BaseException | None = None

        async def acquire() -> None:
            nonlocal iterator
            iterator = await self._call(
                self._client.query_iterator,
                collection_name=self._collection_name,
                filter=filter_expression,
                output_fields=self._projection_fields,
                batch_size=batch_size,
                limit=-1,
                consistency_level="Strong",
            )

        try:
            # Keep ownership even if cancellation arrives before acquisition
            # returns. The shielded task stores the iterator before settling.
            await _settle_index_task(asyncio.create_task(acquire()))
            next_page = getattr(iterator, "next", None)
            close = getattr(iterator, "close", None)
            if not callable(next_page) or not callable(close):
                raise ProviderResponseError
            while True:
                response = await _settle_index_task(
                    asyncio.create_task(_run_sync(next_page))
                )
                if (
                    not isinstance(response, (list, tuple))
                    or len(response) > batch_size
                ):
                    raise IndexProjectionMalformedError
                if not response:
                    break
                try:
                    page = tuple(
                        MilvusRevisionProjection.model_validate(row) for row in response
                    )
                except (ValidationError, TypeError, ValueError):
                    raise IndexProjectionMalformedError from None
                for row in page:
                    yield row
        except GeneratorExit:
            raise
        except BaseException as error:
            primary_error = error
            raise
        finally:
            close = getattr(iterator, "close", None)
            if callable(close):
                try:
                    await _settle_index_task(asyncio.create_task(_run_sync(close)))
                except asyncio.CancelledError:
                    # Cancellation also wins when it arrives during cleanup of
                    # an already failed read; owned cleanup has still settled.
                    raise
                except BaseException:
                    if isinstance(primary_error, IndexProjectionMalformedError):
                        # Malformed data is deterministic only when owned cleanup
                        # also succeeds. Keep its safe diagnostic cause but prevent
                        # T5 from treating a simultaneous outage as business FAILED.
                        raise ProviderResponseError from primary_error
                    if primary_error is None:
                        raise

    async def list_revision_chunk_ids(
        self,
        document_id: str,
        revision_id: str,
        *,
        batch_size: int = 1_000,
    ) -> tuple[str, ...]:
        document_id = _local_identifier(document_id)
        revision_id = _local_identifier(revision_id)
        batch_size = _validate_batch_size(batch_size)
        iterator = await self._call(
            self._client.query_iterator,
            collection_name=self._collection_name,
            filter=_revision_filter(document_id, revision_id),
            output_fields=["chunk_id"],
            batch_size=batch_size,
            limit=-1,
            consistency_level="Strong",
        )
        next_page = getattr(iterator, "next", None)
        close = getattr(iterator, "close", None)
        if not callable(close):
            raise ProviderResponseError

        identities: list[str] = []
        seen: set[str] = set()
        primary_error: BaseException | None = None
        try:
            if not callable(next_page):
                raise ProviderResponseError
            while True:
                page = _validate_identity_page(
                    await _run_sync(next_page),
                    batch_size=batch_size,
                )
                if not page:
                    break
                for identity in page:
                    if identity in seen:
                        raise ProviderResponseError
                    seen.add(identity)
                    identities.append(identity)
        except BaseException as error:
            primary_error = error
            raise
        finally:
            try:
                await _run_sync(close)
            except BaseException:
                if primary_error is None:
                    raise
        return tuple(sorted(identities))

    async def delete_revision(self, document_id: str, revision_id: str) -> int:
        document_id = _local_identifier(document_id)
        revision_id = _local_identifier(revision_id)
        response = await self._call(
            self._client.delete,
            collection_name=self._collection_name,
            filter=_revision_filter(document_id, revision_id),
        )
        deleted = _validate_delete_response(response)
        await self._visibility_barrier()
        return deleted

    async def delete_document(self, document_id: str) -> int:
        document_id = _local_identifier(document_id)
        response = await self._call(
            self._client.delete,
            collection_name=self._collection_name,
            filter=_document_filter(document_id),
        )
        deleted = _validate_delete_response(response)
        await self._visibility_barrier()
        return deleted

    async def search_dense(
        self,
        query_vector: Sequence[float],
        *,
        filter_expression: str,
        limit: int = 20,
    ) -> tuple[MilvusSearchHit, ...]:
        """Run one bounded dense COSINE search with a precompiled safe filter."""
        vector = _search_vector(query_vector, self._embedding_dimension)
        expression = _search_expression(filter_expression)
        bounded_limit = _search_limit(limit)
        response = await self._call(
            self._client.search,
            collection_name=self._collection_name,
            data=[vector],
            anns_field="dense_vector",
            search_params={"metric_type": "COSINE", "params": {"ef": 128}},
            limit=bounded_limit,
            filter=expression,
            output_fields=list(_SEARCH_OUTPUT_FIELDS),
            consistency_level="Strong",
        )
        return _search_hits(response, limit=bounded_limit)

    async def search_bm25(
        self,
        query_text: str,
        *,
        filter_expression: str,
        limit: int = 20,
    ) -> tuple[MilvusSearchHit, ...]:
        """Run one bounded built-in BM25 search with the same safe filter."""
        if not isinstance(query_text, str) or not query_text or "\x00" in query_text:
            raise InvariantViolationError
        expression = _search_expression(filter_expression)
        bounded_limit = _search_limit(limit)
        response = await self._call(
            self._client.search,
            collection_name=self._collection_name,
            data=[query_text],
            anns_field="sparse_vector",
            search_params={"metric_type": "BM25", "params": {}},
            limit=bounded_limit,
            filter=expression,
            output_fields=list(_SEARCH_OUTPUT_FIELDS),
            consistency_level="Strong",
        )
        return _search_hits(response, limit=bounded_limit)

    async def health(self) -> None:
        exists = _validate_has_collection(
            await self._call(
                self._client.has_collection,
                collection_name=self._collection_name,
            )
        )
        if not exists:
            raise ConfigurationError

    async def close(self) -> None:
        _expect_none(await _run_sync(self._client.close))

    async def _visibility_barrier(self) -> None:
        response = await self._call(
            self._client.flush,
            collection_name=self._collection_name,
        )
        _expect_none(response)
