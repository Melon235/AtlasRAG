"""Typed document persistence bound to one caller-owned transaction."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from psycopg import AsyncConnection
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from atlasrag.domain.base import validate_domain_id
from atlasrag.domain.errors import CanonicalDataError, InvariantViolationError
from atlasrag.repositories.postgres.errors import (
    marks_uow_failed,
    postgres_error_boundary,
    require_canonical_id,
    validate_canonical_row,
    validate_rowcount,
)
from atlasrag.repositories.postgres.records import StoredDocument

_COLUMNS = """
    document_id,
    file_name,
    relative_source_path,
    source_type,
    observed_content_hash,
    current_revision_id,
    current_content_hash,
    current_pipeline_fingerprint,
    building_revision_id,
    building_content_hash,
    building_pipeline_fingerprint,
    ingestion_status,
    failed_stage,
    parse_metadata,
    created_at,
    updated_at,
    domain_id,
    classification_rank,
    acl_principals
"""

_INSERT = f"""
    INSERT INTO documents ({_COLUMNS})
    VALUES ({", ".join(["%s"] * 19)})
"""

_UPSERT = (
    _INSERT
    + """
    ON CONFLICT (document_id) DO UPDATE SET
        file_name = EXCLUDED.file_name,
        relative_source_path = EXCLUDED.relative_source_path,
        source_type = EXCLUDED.source_type,
        observed_content_hash = EXCLUDED.observed_content_hash,
        current_revision_id = EXCLUDED.current_revision_id,
        current_content_hash = EXCLUDED.current_content_hash,
        current_pipeline_fingerprint = EXCLUDED.current_pipeline_fingerprint,
        building_revision_id = EXCLUDED.building_revision_id,
        building_content_hash = EXCLUDED.building_content_hash,
        building_pipeline_fingerprint = EXCLUDED.building_pipeline_fingerprint,
        ingestion_status = EXCLUDED.ingestion_status,
        failed_stage = EXCLUDED.failed_stage,
        parse_metadata = EXCLUDED.parse_metadata,
        updated_at = EXCLUDED.updated_at
"""
)


def _document_parameters(document: StoredDocument) -> tuple[object, ...]:
    serialized = document.model_dump(mode="json")
    return (
        document.document_id,
        document.file_name,
        document.relative_source_path,
        document.source_type.value,
        document.observed_content_hash,
        document.current_revision_id,
        document.current_content_hash,
        document.current_pipeline_fingerprint,
        document.building_revision_id,
        document.building_content_hash,
        document.building_pipeline_fingerprint,
        document.ingestion_status.value,
        document.failed_stage.value if document.failed_stage is not None else None,
        Jsonb(serialized["parse_metadata"]),
        document.created_at,
        document.updated_at,
        document.domain_id,
        document.classification_rank,
        Jsonb(list(document.acl_principals)),
    )


class DocumentRepository:
    """Store and load immutable document records without transaction control."""

    def __init__(
        self,
        connection: AsyncConnection[DictRow],
        *,
        ensure_active: Callable[[], None] | None = None,
        mark_failed: Callable[[], None] | None = None,
    ) -> None:
        self._connection = connection
        self._ensure_active = ensure_active
        self._mark_failed = mark_failed

    @marks_uow_failed
    async def put(self, document: StoredDocument) -> None:
        self._guard()
        with postgres_error_boundary():
            await self._connection.execute(_UPSERT, _document_parameters(document))

    @marks_uow_failed
    async def insert(self, document: StoredDocument) -> None:
        """Insert a new identity without overwriting an intervening publication."""
        self._guard()
        with postgres_error_boundary():
            await self._connection.execute(_INSERT, _document_parameters(document))

    @marks_uow_failed
    async def get_by_id(self, document_id: str) -> StoredDocument | None:
        return await self._get_one("document_id", require_canonical_id(document_id))

    @marks_uow_failed
    async def get_by_relative_source_path(
        self, relative_source_path: str
    ) -> StoredDocument | None:
        return await self._get_one("relative_source_path", relative_source_path)

    @marks_uow_failed
    async def delete(self, document_id: str) -> int:
        """Delete exactly one document row after caller-owned child cleanup."""
        self._guard()
        canonical_id = require_canonical_id(document_id)
        with postgres_error_boundary():
            cursor = await self._connection.execute(
                """
                DELETE FROM documents WHERE document_id = %s
                RETURNING domain_id, acl_principals <> '[]'::jsonb AS revoked
                """,
                (canonical_id,),
            )
            removed = validate_rowcount(cursor.rowcount)
            if removed:
                old = await cursor.fetchone()
                if old is None or type(old["revoked"]) is not bool:
                    raise CanonicalDataError
                if old["revoked"]:
                    # The delete trigger has already advanced and locked this epoch.
                    state = await self._connection.execute(
                        """
                        UPDATE domain_security_state
                        SET min_token_iat = GREATEST(min_token_iat,
                            floor(extract(epoch FROM clock_timestamp()))::bigint)
                        WHERE domain_id = %s
                        """,
                        (old["domain_id"],),
                    )
                    if state.rowcount != 1:
                        raise CanonicalDataError
        return removed

    @marks_uow_failed
    async def list(self) -> tuple[StoredDocument, ...]:
        self._guard()
        with postgres_error_boundary():
            cursor = await self._connection.execute(
                f"""
                SELECT {_COLUMNS}
                FROM documents
                ORDER BY relative_source_path, document_id
                """
            )
            rows = await cursor.fetchall()
        return tuple(validate_canonical_row(StoredDocument, row) for row in rows)

    @marks_uow_failed
    async def list_published_in_domains(
        self, domains: Sequence[str], document_ids: Sequence[str] | None
    ) -> tuple[StoredDocument, ...]:
        """Read current rows only for the requested domains and optional candidate IDs."""
        self._guard()
        if document_ids is not None and not document_ids:
            return ()
        params: tuple[object, ...] = (list(domains),)
        subset = ""
        if document_ids is not None:
            subset = " AND document_id = ANY(%s)"
            params += (list(document_ids),)
        with postgres_error_boundary():
            cursor = await self._connection.execute(
                f"SELECT {_COLUMNS} FROM documents WHERE current_revision_id IS NOT NULL "
                f"AND domain_id = ANY(%s){subset} ORDER BY document_id",
                params,
            )
            rows = await cursor.fetchall()
        return tuple(validate_canonical_row(StoredDocument, row) for row in rows)

    @marks_uow_failed
    async def update_security_metadata(
        self,
        document_id: str,
        *,
        domain_id: str,
        classification_rank: int,
        acl_principals: Sequence[str],
        updated_at: datetime,
    ) -> StoredDocument:
        """Update document domain, classification_rank, and ACL principals in UoW."""
        self._guard()
        canonical_id = require_canonical_id(document_id)
        try:
            canonical_domain = validate_domain_id(domain_id)
        except ValueError as error:
            raise InvariantViolationError from error
        if (
            isinstance(classification_rank, bool)
            or not isinstance(classification_rank, int)
            or not 0 <= classification_rank <= 3
        ):
            raise InvariantViolationError
        if (
            not isinstance(updated_at, datetime)
            or updated_at.tzinfo is None
            or updated_at.utcoffset() != timedelta(0)
        ):
            raise InvariantViolationError
        if isinstance(acl_principals, (str, bytes, bytearray)) or not isinstance(
            acl_principals, Sequence
        ):
            raise InvariantViolationError
        normalized_acl: list[str] = []
        for item in acl_principals:
            if not isinstance(item, str) or not item.strip() or "\x00" in item:
                raise InvariantViolationError
            normalized_acl.append(item)
        unique_acl = sorted(set(normalized_acl))
        with postgres_error_boundary():
            cursor = await self._connection.execute(
                f"""
                UPDATE documents
                SET domain_id = %s,
                    classification_rank = %s,
                    acl_principals = %s,
                    updated_at = %s
                WHERE document_id = %s
                RETURNING {_COLUMNS}
                """,
                (
                    canonical_domain,
                    classification_rank,
                    Jsonb(unique_acl),
                    updated_at,
                    canonical_id,
                ),
            )
            row = await cursor.fetchone()
        if row is None:
            raise CanonicalDataError
        return validate_canonical_row(StoredDocument, row)

    async def _get_one(self, column: str, value: str) -> StoredDocument | None:
        self._guard()
        if column not in {"document_id", "relative_source_path"}:
            raise AssertionError("unsupported document lookup column")
        with postgres_error_boundary():
            cursor = await self._connection.execute(
                f"SELECT {_COLUMNS} FROM documents WHERE {column} = %s",
                (value,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return validate_canonical_row(StoredDocument, row)

    def _guard(self) -> None:
        if self._ensure_active is not None:
            self._ensure_active()

    def _repository_failed(self) -> None:
        if self._mark_failed is not None:
            self._mark_failed()
