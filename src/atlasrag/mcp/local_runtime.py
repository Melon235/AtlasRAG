"""Loopback directory demonstration with a process-local publication manifest."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import field_validator

from atlasrag.domain.base import FrozenModel, validate_domain_id
from atlasrag.domain.enums import (
    ClassificationLevel,
    RetrievalBranch,
    RetrievalBranchStatus,
    RetrievalChunkType,
)
from atlasrag.domain.evidence import EvidenceRef, LocalEvidence, LocalProvenance
from atlasrag.domain.ingestion.source import (
    canonical_relative_source_path,
    derive_document_id,
    source_type_for_path,
)
from atlasrag.domain.mcp import (
    PrincipalContext,
    SearchDomainDocsRequest,
    SearchDomainDocsResponse,
)
from atlasrag.domain.requests import LocalRetrievalRequest
from atlasrag.domain.retrieval import (
    CandidateScores,
    RetrievalBranchResult,
    RetrievalCandidate,
)
from atlasrag.mcp.auth import ASGIApp, Receive, Scope, Send, _unique_members
from atlasrag.mcp.cache import InMemoryMcpEvidenceCache
from atlasrag.mcp.config import McpConfig
from atlasrag.mcp.directory_files import (
    DIRECTORY_PIPELINE,
    DirectoryFile,
    check_regular,
    directory_fd,
    scan_files_at,
    unchanged,
)
from atlasrag.mcp.revalidation import (
    AclReadUnit,
    CanonicalAclRevalidator,
    McpEpochRevokedError,
    McpEpochUnavailableError,
)
from atlasrag.mcp.server import create_mcp_asgi_app
from atlasrag.mcp.service import McpSearchDomainDocsService
from atlasrag.providers.reranker.base import RerankerModelIdentity
from atlasrag.repositories.postgres.records import (
    DomainSecurityState,
    IngestionStatus,
    StoredDocument,
)
from atlasrag.services.local_evidence.profile import LocalEvidenceProfile
from atlasrag.services.local_evidence.reranking import RerankerService
from atlasrag.services.local_evidence.retrieval import HybridRetrieval
from atlasrag.services.local_evidence.scope import PublishedRevisionSet
from atlasrag.services.local_evidence.selection import UniqueEvidenceSelector


class _Grant(FrozenModel):
    path: str
    domain_id: str
    classification: ClassificationLevel
    acl_principals: tuple[str, ...]
    document_version: str
    document_id: str | None = None
    _path = field_validator("path")(canonical_relative_source_path)
    _domain = field_validator("domain_id")(validate_domain_id)


class _Manifest(FrozenModel):
    documents: tuple[_Grant, ...]


@dataclass(frozen=True)
class _Document:
    row: StoredDocument
    version: str
    text: str
    source_stat: os.stat_result = field(compare=False)


def _document(file: DirectoryFile, grant: _Grant) -> _Document:
    ident = derive_document_id(file.path)
    if grant.document_id not in (None, ident) or not grant.document_version.strip():
        raise ValueError("Invalid document identity or version")
    published = datetime.fromtimestamp(file.mtime_ns / 1e9, UTC)
    row = StoredDocument(
        document_id=ident,
        file_name=Path(file.path).name,
        relative_source_path=file.path,
        source_type=source_type_for_path(file.path),
        current_revision_id=file.revision_id,
        observed_content_hash=file.content_hash,
        current_content_hash=file.content_hash,
        current_pipeline_fingerprint=DIRECTORY_PIPELINE,
        ingestion_status=IngestionStatus.READY,
        domain_id=grant.domain_id,
        classification_rank=grant.classification.classification_rank(),
        acl_principals=grant.acl_principals,
        created_at=published,
        updated_at=published,
        parse_metadata={
            "schema_version": 1,
            "building": None,
            "current": {
                "revision_id": file.revision_id,
                "parse_info": {
                    "outcome": "SUCCESS",
                    "reliability": "RELIABLE",
                    "parser_name": "directory-text",
                    "parser_version": "1",
                },
                "document_metadata": {},
            },
        },
    )
    assert file.text is not None
    return _Document(row, grant.document_version, file.text, file.source_stat)


def _tokens(text: str) -> Counter[str]:
    return Counter(re.findall(r"[\u3400-\u9fff]|[^\W_\u3400-\u9fff]+", text.casefold()))


class _LexicalScorer:
    identity = RerankerModelIdentity(
        model_id="term-coverage",
        model_revision="1",
        tokenizer_id="local-terms",
        tokenizer_revision="1",
        device="cpu",
        dtype="float",
        max_input_tokens=16384,
    )

    async def initialize(self, *, allow_download: bool = False) -> None:
        pass

    async def score(self, query: str, passages: Sequence[str]) -> tuple[float, ...]:
        terms = set(_tokens(query))
        return tuple(
            len(terms.intersection(_tokens(p))) / max(1, len(terms)) for p in passages
        )


@dataclass(frozen=True)
class _DirectoryValidator(CanonicalAclRevalidator):
    refresh: Callable[[], Awaitable[None]] = field(kw_only=True)

    async def get_epochs(self, domains: tuple[str, ...]) -> dict[str, int]:
        # Refresh only after admission and scope resolution, before the initial snapshot.
        try:
            await self.refresh()
        except (OSError, ValueError, RecursionError) as exc:
            raise McpEpochUnavailableError from exc
        return await super().get_epochs(domains)


class _DirectorySearch(McpSearchDomainDocsService):
    directory_demo = True


class LocalDirectoryMcpRuntime:
    """Each refresh atomically replaces publications and advances touched domain epochs."""

    def __init__(
        self,
        knowledge_root: Path,
        mcp_config: McpConfig,
        manifest_path: Path | None = None,
    ) -> None:
        self.root = knowledge_root
        self.manifest = manifest_path or knowledge_root / ".atlasrag-mcp.json"
        self._docs: dict[str, _Document] = {}
        self._versions: dict[tuple[str, str], str] = {}
        self._states: dict[str, DomainSecurityState] = {}
        self._manifest_stat: os.stat_result | None = None
        self._valid = False
        self._lock = asyncio.Lock()
        self._reload = asyncio.Lock()
        self.profile = LocalEvidenceProfile()
        self.selector = UniqueEvidenceSelector(profile=self.profile)
        self.reranker = RerankerService(provider=_LexicalScorer(), profile=self.profile)
        self.service = _DirectorySearch(
            config=mcp_config,
            revalidator=_DirectoryValidator(
                self.unit, self._versions, refresh=self.refresh
            ),
            local=self,
            cache=InMemoryMcpEvidenceCache(),
            pipeline_fp=DIRECTORY_PIPELINE,
            retrieval_semantics_fp="directory-terms-v1",
        )

    @property
    def retrieval(self) -> LocalDirectoryMcpRuntime:
        return self

    @property
    def parent_context(self) -> LocalDirectoryMcpRuntime:
        return self

    @property
    def documents(self) -> LocalDirectoryMcpRuntime:
        return self

    @property
    def domain_security(self) -> LocalDirectoryMcpRuntime:
        return self

    def _scan(self) -> tuple[dict[str, _Document], os.stat_result]:
        with ExitStack() as opened:
            root = opened.enter_context(directory_fd(self.root))
            parent = (
                root
                if self.manifest.parent == self.root
                else opened.enter_context(directory_fd(self.manifest.parent))
            )
            fd = os.open(
                self.manifest.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=parent,
            )
            stream = opened.enter_context(os.fdopen(fd, "rb"))
            before = os.fstat(fd)
            check_regular(before)
            raw = stream.read(4194305)
            if len(raw) > 4194304:
                raise ValueError("Manifest exceeds size limit")
            manifest = _Manifest.model_validate(
                json.loads(raw, object_pairs_hook=_unique_members)
            )
            grants = {g.path: g for g in manifest.documents}
            if len(grants) != len(manifest.documents):
                raise ValueError("Duplicate publication path")
            docs = {}
            for file in scan_files_at(root, text_paths=grants.keys()):
                doc = _document(file, grants[file.path])
                docs[doc.row.document_id] = doc
            if not unchanged(
                before,
                os.stat(self.manifest.name, dir_fd=parent, follow_symlinks=False),
            ):
                raise ValueError("Publication manifest changed during scan")
            return docs, before

    async def refresh(self) -> None:
        async with self._reload:
            # Keep the worker and its snapshot owned until the thread has actually settled.
            job = asyncio.create_task(self._refresh_once())
            cancelled = None
            try:
                while not job.done():
                    try:
                        await asyncio.shield(job)
                    except asyncio.CancelledError as exc:
                        cancelled = exc
                job.result()
            finally:
                if cancelled is not None:
                    raise cancelled

    async def _refresh_once(self) -> None:
        try:
            docs, manifest_stat = await asyncio.to_thread(self._scan)
        except (OSError, ValueError, RecursionError):
            async with self._lock:
                self._valid = False
            raise
        async with self._lock:
            touched = set() if self._valid else set(self._states)
            revoked = set()
            for key in self._docs.keys() | docs.keys():
                before, after = self._docs.get(key), docs.get(key)
                if before == after:
                    continue
                if before is not None:
                    touched.add(before.row.domain_id)
                if after is not None:
                    touched.add(after.row.domain_id)
                if (
                    before
                    and after
                    and before.row.acl_principals
                    and (
                        before.row.domain_id != after.row.domain_id
                        or before.row.classification_rank
                        < after.row.classification_rank
                        or not set(before.row.acl_principals).issubset(
                            after.row.acl_principals
                        )
                    )
                ):
                    revoked.add(before.row.domain_id)
            now = datetime.now(UTC)
            for domain in touched:
                state = self._states.get(domain)
                minimum = 0 if state is None else state.min_token_iat
                if domain in revoked:
                    minimum = max(minimum, int(now.timestamp()))
                self._states[domain] = DomainSecurityState(
                    domain_id=domain,
                    domain_epoch=1 if state is None else state.domain_epoch + 1,
                    min_token_iat=minimum,
                    updated_at=now,
                )
            self._manifest_stat = manifest_stat
            self._valid = True
            self._docs = docs
            self._versions.clear()
            self._versions.update(
                {
                    (k, d.row.current_revision_id): d.version
                    for k, d in docs.items()
                    if d.row.current_revision_id is not None
                }
            )

    @asynccontextmanager
    async def unit(self) -> AsyncIterator[AclReadUnit]:
        async with self._lock:
            yield self

    async def get_epochs(
        self, domain_ids: Sequence[str], *, for_share: bool = False
    ) -> dict[str, int]:
        states = await self.get_states(domain_ids, for_share=for_share)
        return {s.domain_id: s.domain_epoch for s in states}

    async def get_states(
        self, domain_ids: Sequence[str], *, for_share: bool = False
    ) -> tuple[DomainSecurityState, ...]:
        if not self._valid or self._manifest_stat is None:
            return ()
        with directory_fd(self.manifest.parent) as parent:
            current = os.stat(self.manifest.name, dir_fd=parent, follow_symlinks=False)
        if not unchanged(self._manifest_stat, current):
            raise McpEpochRevokedError
        return tuple(self._states[d] for d in domain_ids if d in self._states)

    async def list_published_in_domains(
        self, domains: Sequence[str], document_ids: Sequence[str] | None
    ) -> tuple[StoredDocument, ...]:
        selected = [
            d
            for k, d in self._docs.items()
            if d.row.domain_id in domains
            and (document_ids is None or k in document_ids)
        ]
        if document_ids and selected:
            with directory_fd(self.root) as root:
                for doc in selected:
                    path = Path(doc.row.relative_source_path)
                    with directory_fd(path.parent, parent_fd=root) as parent:
                        current = os.stat(
                            path.name, dir_fd=parent, follow_symlinks=False
                        )
                    if not unchanged(doc.source_stat, current):
                        raise McpEpochRevokedError
        return tuple(d.row for d in selected)

    async def search_domain_docs(
        self,
        *,
        principal: PrincipalContext,
        request: SearchDomainDocsRequest,
        publication: AsyncExitStack | None = None,
    ) -> SearchDomainDocsResponse:
        return await self.service.search_domain_docs(
            principal=principal, request=request, publication=publication
        )

    async def retrieve(
        self,
        request: LocalRetrievalRequest,
        *,
        authorized_domains: tuple[str, ...],
        classification_ceiling: ClassificationLevel,
        published: PublishedRevisionSet,
    ) -> HybridRetrieval:
        query = _tokens(request.retrieval_query)
        passages = []
        filters = request.filters
        for ident, rev in published.pairs:
            doc = self._docs.get(ident)
            if doc is None or doc.row.current_revision_id != rev:
                continue
            if filters and (
                filters.sheet_name
                or filters.file_name not in (None, doc.row.file_name)
                or filters.source_type not in (None, doc.row.source_type)
            ):
                continue
            for n, start in enumerate(range(0, len(doc.text), 8192)):
                passage = doc.text[start : start + 8192]
                passages.append((ident, rev, n, passage, _tokens(passage)))
        count = len(passages)
        avg = sum(t.total() for *_, t in passages) / max(1, count)
        frequency = Counter(term for *_, t in passages for term in t)
        dense = []
        sparse = []
        for ident, rev, n, passage, tokens in passages:
            common = query.keys() & tokens.keys()
            if not common:
                continue
            cosine = sum(query[t] * tokens[t] for t in common) / math.sqrt(
                sum(v * v for v in query.values()) * sum(v * v for v in tokens.values())
            )
            bm25 = sum(
                math.log1p((count - frequency[t] + 0.5) / (frequency[t] + 0.5))
                * tokens[t]
                * 2.2
                / (tokens[t] + 1.2 * (0.25 + 0.75 * tokens.total() / avg))
                for t in common
            )
            cid = f"{rev}_{n}"
            candidate = RetrievalCandidate(
                document_id=ident,
                revision_id=rev,
                chunk_id="child_" + cid,
                parent_id="parent_" + cid,
                chunk_type=RetrievalChunkType.TEXT_CHILD,
                retrieval_text=passage,
                scores=CandidateScores(dense_score=cosine),
            )
            dense.append((cosine, candidate))
            sparse.append(
                (
                    bm25,
                    candidate.model_copy(
                        update={"scores": CandidateScores(bm25_score=bm25)}
                    ),
                )
            )

        def branch(
            hits: list[tuple[float, RetrievalCandidate]],
            kind: RetrievalBranch,
            limit: int,
        ) -> RetrievalBranchResult:
            ordered = sorted(hits, key=lambda v: (-v[0], v[1].chunk_id))[:limit]
            return RetrievalBranchResult(
                branch=kind,
                status=RetrievalBranchStatus.OK
                if ordered
                else RetrievalBranchStatus.EMPTY,
                candidates=tuple(v for _, v in ordered),
            )

        return HybridRetrieval(
            branch(dense, RetrievalBranch.DENSE, self.profile.dense_top_k),
            branch(sparse, RetrievalBranch.BM25, self.profile.bm25_top_k),
        )

    async def expand(self, refs: tuple[EvidenceRef, ...]) -> tuple[LocalEvidence, ...]:
        evidence = []
        for ref in refs:
            doc = self._docs[ref.document_id]
            if doc.row.current_revision_id != ref.revision_id:
                raise ValueError("Revision changed")
            start = int(ref.context_id.rsplit("_", 1)[1]) * 8192
            evidence.append(
                LocalEvidence(
                    **ref.model_dump(),
                    content=doc.text[start : start + 8192],
                    provenance=LocalProvenance(
                        file_name=doc.row.file_name,
                        relative_source_path=doc.row.relative_source_path,
                        source_anchor=None,
                    ),
                )
            )
        return tuple(evidence)


def create_local_directory_mcp_app(
    knowledge_root: Path, mcp_config: McpConfig, manifest_path: Path | None = None
) -> ASGIApp:
    runtime = LocalDirectoryMcpRuntime(knowledge_root, mcp_config, manifest_path)
    endpoint = create_mcp_asgi_app(mcp_config, runtime)

    async def loopback_only(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            hosts = [
                v.decode("latin1") for k, v in scope["headers"] if k.lower() == b"host"
            ]
            try:
                host = urlsplit("//" + hosts[0]).hostname if len(hosts) == 1 else None
                client = scope.get("client")
                local = host is not None and (
                    host == "localhost" or ip_address(host).is_loopback
                )
                local = local and bool(client and ip_address(client[0]).is_loopback)
            except ValueError:
                local = False
            if not local:
                await send(
                    {
                        "type": "http.response.start",
                        "status": 403,
                        "headers": [
                            (b"cache-control", b"no-store"),
                            (b"x-content-type-options", b"nosniff"),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": b""})
                return
        await endpoint(scope, receive, send)

    return loopback_only
