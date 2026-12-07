"""Permission-scoped, disposable local evidence cache and asyncio miss coalescing."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
from collections.abc import Awaitable, Callable, Mapping
from time import monotonic
from typing import Protocol
from uuid import uuid4

from atlasrag._canonical import canonical_sha256
from atlasrag.domain.base import FrozenModel
from atlasrag.domain.errors import InvariantViolationError, ProviderResponseError
from atlasrag.domain.mcp import (
    EffectiveAuthorizationScope,
    McpResponseStatus,
    SearchDomainDocsRequest,
    SearchDomainDocsResponse,
)
from atlasrag.providers.cache.keys import (
    mcp_evidence_cache_key,
    validate_mcp_evidence_key,
    validate_write_fence_input,
)
from atlasrag.providers.cache.redis import RedisCacheProvider


def evidence_key(
    scope: EffectiveAuthorizationScope,
    epochs: Mapping[str, int],
    pipeline_fp: str,
    retrieval_semantics_fp: str,
    request: SearchDomainDocsRequest,
) -> str:
    return mcp_evidence_cache_key(
        canonical_sha256([scope.effective_domains, scope.classification_ceiling]),
        canonical_sha256([scope.principal_id, scope.acl_principals]),
        canonical_sha256(sorted(epochs.items())),
        pipeline_fp,
        retrieval_semantics_fp,
        canonical_sha256(
            request.model_dump(
                mode="json",
                include={
                    "query",
                    "filters",
                    "max_evidence",
                    "document_version_constraints",
                },
            )
        ),
    )


class McpEvidenceCacheStore(Protocol):
    async def get_write_fence(self) -> str | None: ...
    async def get(
        self, key: str, write_fence: str
    ) -> SearchDomainDocsResponse | None: ...
    async def put(
        self,
        key: str,
        response: SearchDomainDocsResponse,
        write_fence: str,
        ttl_seconds: int,
    ) -> bool: ...


class _Entry(FrozenModel):
    write_fence: str
    response: SearchDomainDocsResponse


def _entry(
    key: str, response: SearchDomainDocsResponse, fence: str, ttl: int
) -> _Entry:
    validate_mcp_evidence_key(key)
    if (
        type(ttl) is not int
        or not 1 <= ttl <= 86_400
        or response.status not in {McpResponseStatus.OK, McpResponseStatus.EMPTY}
    ):
        raise InvariantViolationError
    return _Entry(write_fence=validate_write_fence_input(fence), response=response)


_PROCESS_CACHE_KEY = secrets.token_bytes(32)


class RedisMcpEvidenceCache:
    """A fence rotation invalidates previously written entries even under the same key."""

    def __init__(self, provider: RedisCacheProvider) -> None:
        self._provider = provider

    @staticmethod
    def _tag(key: str, payload: bytes) -> bytes:
        return (
            hmac.digest(
                _PROCESS_CACHE_KEY, key.encode("utf-8") + b"\x00" + payload, "sha256"
            )
            .hex()
            .encode("ascii")
        )

    async def get_write_fence(self) -> str | None:
        return await self._provider.get_query_write_fence()

    async def get(self, key: str, write_fence: str) -> SearchDomainDocsResponse | None:
        raw = await self._provider.get_mcp_evidence_payload(key)
        if raw is None:
            return None
        try:
            data = raw.encode("utf-8") if isinstance(raw, str) else raw
            if data.startswith(b"{"):
                # Pre-audit JSON entries have no authenticity proof. Recompute from PG.
                return None
            parts = data.split(b".", 2)
            if len(parts) != 3:
                raise ProviderResponseError
            generation, tag, payload = parts
            if generation != hashlib.sha256(write_fence.encode()).hexdigest().encode():
                return None
            if not hmac.compare_digest(tag, self._tag(key, payload)):
                raise ProviderResponseError
            entry = _Entry.model_validate_json(payload)
            if entry.write_fence != write_fence:
                raise ProviderResponseError
        except ValueError as exc:
            raise ProviderResponseError from exc
        if entry.response.status not in {McpResponseStatus.OK, McpResponseStatus.EMPTY}:
            raise ProviderResponseError
        return entry.response

    async def put(
        self,
        key: str,
        response: SearchDomainDocsResponse,
        write_fence: str,
        ttl_seconds: int,
    ) -> bool:
        entry = _entry(key, response, write_fence, ttl_seconds)
        payload = entry.model_dump_json()
        tag = self._tag(key, payload.encode("utf-8")).decode("ascii")
        return await self._provider.put_fenced_mcp_evidence_payload(
            key,
            ".".join((hashlib.sha256(write_fence.encode()).hexdigest(), tag, payload)),
            write_fence=write_fence,
            ttl_seconds=ttl_seconds,
        )


class InMemoryMcpEvidenceCache:
    _MAX_ENTRIES = 512

    def __init__(
        self, *, clock: Callable[[], float] = monotonic, max_entries: int = _MAX_ENTRIES
    ) -> None:
        if type(max_entries) is not int or max_entries < 1:
            raise ValueError("max_entries must be a positive integer")
        self._MAX_ENTRIES = max_entries
        self._clock = clock
        self.write_fence: str | None = uuid4().hex
        self._entries: dict[str, tuple[float, _Entry]] = {}

    def discard_evidence_in(self, domains: set[str]) -> None:
        if domains:
            for key, (_, entry) in tuple(self._entries.items()):
                if any(
                    item.domain_id in domains for item in entry.response.evidence_items
                ):
                    del self._entries[key]

    async def get_write_fence(self) -> str | None:
        return self.write_fence

    async def get(self, key: str, write_fence: str) -> SearchDomainDocsResponse | None:
        validate_mcp_evidence_key(key)
        record = self._entries.get(key)
        if record is None:
            return None
        expiry, entry = record
        if expiry <= self._clock():
            del self._entries[key]
            return None
        return entry.response if entry.write_fence == write_fence else None

    async def put(
        self,
        key: str,
        response: SearchDomainDocsResponse,
        write_fence: str,
        ttl_seconds: int,
    ) -> bool:
        entry = _entry(key, response, write_fence, ttl_seconds)
        if self.write_fence != write_fence:
            return False
        now = self._clock()
        for expired in [k for k, (expiry, _) in self._entries.items() if expiry <= now]:
            del self._entries[expired]
        self._entries.pop(key, None)
        if len(self._entries) >= self._MAX_ENTRIES:
            del self._entries[next(iter(self._entries))]
        self._entries[key] = (now + ttl_seconds, entry)
        return True


class ScopedMcpSingleFlight:
    """The caller owning a slot settles all waiters before releasing the key."""

    def __init__(self) -> None:
        self._pending: dict[
            tuple[str, str | None], asyncio.Future[SearchDomainDocsResponse]
        ] = {}

    async def run(
        self,
        key: str,
        compute: Callable[[], Awaitable[SearchDomainDocsResponse]],
        *,
        write_fence: str | None = None,
    ) -> SearchDomainDocsResponse:
        slot = (key, write_fence)
        pending = self._pending.get(slot)
        if pending is not None:
            return await asyncio.shield(pending)
        pending = asyncio.get_running_loop().create_future()
        self._pending[slot] = pending
        try:
            response = await compute()
            pending.set_result(response)
            return response
        except asyncio.CancelledError:
            pending.cancel()
            raise
        except BaseException as exc:
            pending.set_exception(exc)
            pending.exception()  # The leader observes the error even without followers.
            raise
        finally:
            del self._pending[slot]
