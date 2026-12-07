"""Typed domain security epoch persistence within caller-owned transactions."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from psycopg import AsyncConnection
from psycopg.rows import DictRow

from atlasrag.domain.base import validate_domain_id
from atlasrag.domain.errors import CanonicalDataError, InvariantViolationError
from atlasrag.repositories.postgres.errors import (
    marks_uow_failed,
    postgres_error_boundary,
    validate_canonical_row,
)
from atlasrag.repositories.postgres.records import DomainSecurityState


def _canonical_domain_list(domain_ids: Sequence[str]) -> list[str]:
    if isinstance(domain_ids, (str, bytes, bytearray)):
        raise InvariantViolationError
    cleaned: list[str] = []
    for raw in domain_ids:
        if not isinstance(raw, str):
            raise InvariantViolationError
        try:
            cleaned.append(validate_domain_id(raw))
        except ValueError as error:
            raise InvariantViolationError from error
    return sorted(set(cleaned))


class DomainSecurityRepository:
    """Read and atomically increment authoritative PostgreSQL domain epochs."""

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
    async def get_epochs(
        self,
        domain_ids: Sequence[str],
        *,
        for_share: bool = False,
    ) -> dict[str, int]:
        states = await self.get_states(domain_ids, for_share=for_share)
        return {state.domain_id: state.domain_epoch for state in states}

    @marks_uow_failed
    async def get_states(
        self, domain_ids: Sequence[str], *, for_share: bool = False
    ) -> tuple[DomainSecurityState, ...]:
        """Read epoch and token revocation watermark from the same authoritative rows."""
        self._guard()
        canonical = _canonical_domain_list(domain_ids)
        if not canonical:
            return ()
        lock_clause = " FOR SHARE" if for_share else ""
        with postgres_error_boundary():
            cursor = await self._connection.execute(
                f"""
                SELECT domain_id, domain_epoch, min_token_iat, updated_at
                FROM domain_security_state
                WHERE domain_id = ANY(%s)
                ORDER BY domain_id{lock_clause}
                """,
                (canonical,),
            )
            rows = await cursor.fetchall()
        return tuple(validate_canonical_row(DomainSecurityState, row) for row in rows)

    @marks_uow_failed
    async def list_states(self) -> tuple[DomainSecurityState, ...]:
        """List all persisted domain security states in deterministic order."""
        self._guard()
        with postgres_error_boundary():
            cursor = await self._connection.execute(
                """
                SELECT domain_id, domain_epoch, min_token_iat, updated_at
                FROM domain_security_state
                ORDER BY domain_id
                """
            )
            rows = await cursor.fetchall()
        return tuple(validate_canonical_row(DomainSecurityState, row) for row in rows)

    @marks_uow_failed
    async def ensure_domain(
        self, domain_id: str, *, initial_epoch: int = 1
    ) -> DomainSecurityState:
        """Explicitly initialize a domain epoch row if not yet present."""
        self._guard()
        try:
            canonical = validate_domain_id(domain_id)
        except ValueError as error:
            raise InvariantViolationError from error
        if (
            isinstance(initial_epoch, bool)
            or not isinstance(initial_epoch, int)
            or initial_epoch < 1
        ):
            raise InvariantViolationError
        with postgres_error_boundary():
            await self._connection.execute(
                """
                INSERT INTO domain_security_state (domain_id, domain_epoch, updated_at)
                VALUES (%s, %s, NOW())
                ON CONFLICT (domain_id) DO NOTHING
                """,
                (canonical, initial_epoch),
            )
            cursor = await self._connection.execute(
                """
                SELECT domain_id, domain_epoch, min_token_iat, updated_at
                FROM domain_security_state
                WHERE domain_id = %s
                """,
                (canonical,),
            )
            row = await cursor.fetchone()
        if row is None:
            raise CanonicalDataError
        return validate_canonical_row(DomainSecurityState, row)

    @marks_uow_failed
    async def bump_epochs(
        self, domain_ids: Sequence[str], *, min_token_iat: int | None = None
    ) -> dict[str, int]:
        """Atomically increment domain_epoch for every requested domain in UoW."""
        self._guard()
        canonical = _canonical_domain_list(domain_ids)
        if not canonical or (
            min_token_iat is not None
            and (type(min_token_iat) is not int or not 0 < min_token_iat < 2**63)
        ):
            raise InvariantViolationError
        watermark = ""
        params: tuple[object, ...] = (canonical,)
        if min_token_iat is not None:
            watermark = ", min_token_iat = GREATEST(min_token_iat, %s)"
            params = (canonical, min_token_iat)
        with postgres_error_boundary():
            cursor = await self._connection.execute(
                f"""
                WITH locked AS MATERIALIZED (
                    SELECT domain_id FROM domain_security_state WHERE domain_id = ANY(%s)
                    ORDER BY domain_id FOR UPDATE
                )
                UPDATE domain_security_state
                SET domain_epoch = domain_epoch + 1, updated_at = NOW(){watermark}
                WHERE domain_id IN (SELECT domain_id FROM locked)
                RETURNING domain_id, domain_epoch, min_token_iat, updated_at
                """,
                params,
            )
            rows = await cursor.fetchall()
        states = tuple(validate_canonical_row(DomainSecurityState, row) for row in rows)
        if {state.domain_id for state in states} != set(canonical):
            raise CanonicalDataError
        return {state.domain_id: state.domain_epoch for state in states}

    def _guard(self) -> None:
        if self._ensure_active is not None:
            self._ensure_active()

    def _repository_failed(self) -> None:
        if self._mark_failed is not None:
            self._mark_failed()
