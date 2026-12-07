"""Loopback enterprise document retrieval with a process-local publication manifest."""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
from bisect import insort
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AsyncExitStack, ExitStack, asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from ipaddress import ip_address
from pathlib import Path
from time import time_ns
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
    snapshot_matches,
    timestamp_is_racy,
    unchanged,
)
from atlasrag.mcp.parsers import ParsedBlock, ParsedLocalDocument, parse_local_document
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


@dataclass(frozen=True, slots=True)
class _Passage:
    block: ParsedBlock
    retrieval_text: str
    terms: Counter[str]
    length: int
    norm: float


@dataclass(frozen=True)
class _Document:
    row: StoredDocument
    version: str
    parser_name: str
    file: DirectoryFile
    grant: _Grant
    passages: tuple[_Passage, ...]
    index_size: int

    @property
    def source_stat(self) -> os.stat_result:
        return self.file.source_stat


def _document(
    file: DirectoryFile, grant: _Grant, previous: _Document | None
) -> _Document:
    if (
        previous
        and previous.grant == grant
        and previous.file.content_hash == file.content_hash
        and unchanged(previous.source_stat, file.source_stat)
    ):
        return (
            previous
            if file.racy == previous.file.racy
            else replace(previous, file=file)
        )
    if (
        previous
        and previous.file.path == file.path
        and previous.file.revision_id == file.revision_id
        and previous.file.content_hash == file.content_hash
    ):
        passages = previous.passages
        parser_name = previous.parser_name
        index_size = previous.index_size
    else:
        if file.raw is None:
            raise ValueError("Missing verified source bytes")
        parsed = parse_local_document(file.path, file.raw)
        parser_name = parsed.parser_name
        passages, index_size = _index(parsed)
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
                    "parser_name": parser_name,
                    "parser_version": "1",
                },
                "document_metadata": {},
            },
        },
    )
    return _Document(
        row,
        grant.document_version,
        parser_name,
        file if file.racy else replace(file, raw=None),
        grant,
        passages,
        index_size,
    )


def _tokens(text: str) -> Counter[str]:
    terms: Counter[str] = Counter()
    for match in re.finditer(
        r"[\u3400-\u9fff]+|[a-z0-9]+(?:[._:/-][a-z0-9]+)*|=[a-z0-9$][a-z0-9$(),:.*+/^%_!=<>-]{0,255}",
        text.casefold(),
    ):
        word = match[0]
        if "\u3400" <= word[0] <= "\u9fff":
            terms.update(word)
            terms.update(word[i : i + 2] for i in range(len(word) - 1))
        else:
            terms[word] += 1
            if not word.isalnum():
                terms.update(re.findall("[a-z0-9]+", word))
    return terms


_MAX_DOCUMENT_INDEX_BYTES = 32 << 20


def _index(parsed: ParsedLocalDocument) -> tuple[tuple[_Passage, ...], int]:
    result = []
    size = 0
    for block in parsed.blocks:
        heading = " ".join(block.section_path)
        if block.evidence_type == "TABLE":
            heading += " " + block.text.partition("\n")[0]
        retrieval_text = (
            (heading + "\n" + block.text) if heading.strip() else block.text
        )
        terms = _tokens(retrieval_text)
        terms.update(_tokens(heading))
        # Account for retained objects even when a block has few or no terms.
        size += 512 + 4 * len(retrieval_text) + 128 * len(terms)
        if size > _MAX_DOCUMENT_INDEX_BYTES:
            raise ValueError("Document term index exceeds limit")
        result.append(
            _Passage(
                block,
                retrieval_text,
                terms,
                terms.total(),
                math.sqrt(sum(v * v for v in terms.values())),
            )
        )
    return tuple(result), size


class _LexicalScorer:
    identity = RerankerModelIdentity(
        model_id="term-coverage",
        model_revision="2",
        tokenizer_id="local-terms",
        tokenizer_revision="2",
        device="cpu",
        dtype="float",
        max_input_tokens=16384,
    )

    async def initialize(self, *, allow_download: bool = False) -> None:
        pass

    async def score(self, query: str, passages: Sequence[str]) -> tuple[float, ...]:
        terms = set(_tokens(query))
        matches = [terms.intersection(_tokens(p)) for p in passages]
        frequency = Counter(t for match in matches for t in match)
        weights = {
            t: (1.0 + math.log((len(passages) + 1) / (frequency[t] + 1)))
            * (2 if len(t) > 1 else 1)
            for t in terms
        }
        total = math.fsum(weights.values())
        return tuple(
            math.fsum(weights[t] for t in match) / total if total else 0.0
            for match in matches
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
        self._manifest_witness: bytes | None = None
        self._cache = InMemoryMcpEvidenceCache()
        self._valid = False
        self._pending_refresh: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._reload = asyncio.Lock()
        self.profile = LocalEvidenceProfile()
        self.selector = UniqueEvidenceSelector(profile=self.profile)
        self.reranker = RerankerService(provider=_LexicalScorer(), profile=self.profile)
        self.service = _DirectorySearch(
            config=mcp_config,
            revalidator=_DirectoryValidator(
                self.unit, self._versions, refresh=self._admission_refresh
            ),
            local=self,
            cache=self._cache,
            pipeline_fp=DIRECTORY_PIPELINE,
            retrieval_semantics_fp="directory-terms-v2",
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

    def _scan(self) -> tuple[dict[str, _Document], os.stat_result, bytes | None]:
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
            recent = timestamp_is_racy(before, time_ns())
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
            previous = {doc.file.path: doc for doc in self._docs.values()}
            cached_stats = {path: doc.file for path, doc in previous.items()}
            size = 0
            for file in scan_files_at(
                root, text_paths=grants.keys(), cached_stats=cached_stats
            ):
                doc = _document(file, grants[file.path], previous.get(file.path))
                size += doc.index_size
                if size > (128 << 20):
                    raise ValueError("Corpus term index exceeds limit")
                docs[doc.row.document_id] = doc
            witness = raw if recent else None
            if not snapshot_matches(parent, self.manifest.name, before, witness):
                raise ValueError("Publication manifest changed during scan")
            return docs, before, witness

    async def _admission_refresh(self) -> None:
        job = self._pending_refresh
        if job is None or job.done():
            job = self._pending_refresh = asyncio.create_task(self.refresh())
        try:
            await self._settle(job)
        finally:
            if self._pending_refresh is job:
                self._pending_refresh = None

    async def refresh(self) -> None:
        async with self._reload:
            # Keep the worker and its snapshot owned until the thread has actually settled.
            job = asyncio.create_task(self._refresh_once())
            await self._settle(job)

    @staticmethod
    async def _settle(job: asyncio.Task[None]) -> None:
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
            docs, manifest_stat, witness = await asyncio.to_thread(self._scan)
        except (OSError, ValueError, RecursionError):
            async with self._lock:
                self._valid = False
            raise
        async with self._lock:
            touched = set() if self._valid else set(self._states)
            revoked = set()
            for key in self._docs.keys() | docs.keys():
                before, after = self._docs.get(key), docs.get(key)
                if before and after and before.row is after.row:
                    continue
                if before is not None:
                    touched.add(before.row.domain_id)
                if after is not None:
                    touched.add(after.row.domain_id)
                if (
                    before
                    and before.row.acl_principals
                    and (
                        after is None
                        or before.row.domain_id != after.row.domain_id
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
            self._cache.discard_evidence_in(touched)
            self._manifest_witness = witness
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
        await self._verify_manifest()
        return tuple(self._states[d] for d in domain_ids if d in self._states)

    async def _verify_manifest(self) -> None:
        expected, witness = self._manifest_stat, self._manifest_witness
        if expected is None:
            raise McpEpochRevokedError

        def verify() -> None:
            with directory_fd(self.manifest.parent) as parent:
                if not snapshot_matches(parent, self.manifest.name, expected, witness):
                    raise McpEpochRevokedError

        if witness and len(witness) > 65536:
            await self._settle(asyncio.create_task(asyncio.to_thread(verify)))
        else:
            verify()

    async def list_published_in_domains(
        self, domains: Sequence[str], document_ids: Sequence[str] | None
    ) -> tuple[StoredDocument, ...]:
        selected = [
            d
            for k, d in self._docs.items()
            if d.row.domain_id in domains
            and (document_ids is None or k in document_ids)
        ]

        def verify() -> None:
            with directory_fd(self.root) as root:
                for doc in selected:
                    path = Path(doc.row.relative_source_path)
                    with directory_fd(path.parent, parent_fd=root) as parent:
                        if not snapshot_matches(
                            parent, path.name, doc.source_stat, doc.file.raw
                        ):
                            raise McpEpochRevokedError

        if document_ids and selected:
            if sum(len(d.file.raw or b"") for d in selected) > 65536:
                await self._settle(asyncio.create_task(asyncio.to_thread(verify)))
            else:
                verify()
            await self._verify_manifest()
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
                filters.file_name not in (None, doc.row.file_name)
                or filters.source_type not in (None, doc.row.source_type)
            ):
                continue
            for n, passage in enumerate(doc.passages):
                anchor = passage.block.source_anchor
                if (
                    filters
                    and filters.sheet_name
                    and (anchor is None or filters.sheet_name != anchor.sheet_name)
                ):
                    continue
                passages.append((ident, rev, n, passage))
        count = len(passages)
        avg = sum(p.length for *_, p in passages) / max(1, count)
        frequency = Counter(
            t for *_, p in passages for t in query.keys() & p.terms.keys()
        )
        idf = {
            t: math.log1p((count - frequency[t] + 0.5) / (frequency[t] + 0.5))
            for t in frequency
        }
        query_norm = math.sqrt(sum(v * v for v in query.values()))
        dense: list[tuple[float, str, str, str, _Passage]] = []
        sparse: list[tuple[float, str, str, str, _Passage]] = []

        def retain(
            hits: list[tuple[float, str, str, str, _Passage]],
            limit: int,
            score: float,
            chunk: str,
            ident: str,
            rev: str,
            p: _Passage,
        ) -> None:
            rank = (-score, chunk)
            if len(hits) < limit or rank < hits[-1][:2]:
                insort(hits, (-score, chunk, ident, rev, p), key=lambda hit: hit[:2])
                if len(hits) > limit:
                    hits.pop()

        for ident, rev, n, p in passages:
            common = query.keys() & p.terms.keys()
            if not common:
                continue
            cosine = sum(query[t] * p.terms[t] for t in common) / (query_norm * p.norm)
            bm25 = math.fsum(
                idf[t]
                * p.terms[t]
                * 2.2
                / (p.terms[t] + 1.2 * (0.25 + 0.75 * p.length / avg))
                for t in common
            )
            prefix = "table" if p.block.evidence_type == "TABLE" else "child"
            chunk = f"{prefix}_{rev}_{n}"
            retain(dense, self.profile.dense_top_k, cosine, chunk, ident, rev, p)
            retain(sparse, self.profile.bm25_top_k, bm25, chunk, ident, rev, p)

        def branch(
            hits: list[tuple[float, str, str, str, _Passage]], kind: RetrievalBranch
        ) -> RetrievalBranchResult:
            candidates = []
            for negative, chunk, ident, rev, p in hits:
                table = p.block.evidence_type == "TABLE"
                candidates.append(
                    RetrievalCandidate(
                        document_id=ident,
                        revision_id=rev,
                        chunk_id=chunk,
                        parent_id=None
                        if table
                        else "parent_" + chunk.removeprefix("child_"),
                        chunk_type=RetrievalChunkType.TABLE
                        if table
                        else RetrievalChunkType.TEXT_CHILD,
                        retrieval_text=p.retrieval_text,
                        scores=CandidateScores(dense_score=-negative)
                        if kind is RetrievalBranch.DENSE
                        else CandidateScores(bm25_score=-negative),
                    )
                )
            return RetrievalBranchResult(
                branch=kind,
                status=RetrievalBranchStatus.OK
                if hits
                else RetrievalBranchStatus.EMPTY,
                candidates=tuple(candidates),
            )

        return HybridRetrieval(
            branch(dense, RetrievalBranch.DENSE), branch(sparse, RetrievalBranch.BM25)
        )

    async def expand(self, refs: tuple[EvidenceRef, ...]) -> tuple[LocalEvidence, ...]:
        evidence = []
        for ref in refs:
            doc = self._docs.get(ref.document_id)
            if doc is None or doc.row.current_revision_id != ref.revision_id:
                raise McpEpochRevokedError
            block = doc.passages[int(ref.context_id.rsplit("_", 1)[1])].block
            if block.evidence_type != ref.evidence_type.value:
                raise ValueError("Evidence type changed")
            evidence.append(
                LocalEvidence(
                    **ref.model_dump(),
                    content=block.text,
                    provenance=LocalProvenance(
                        file_name=doc.row.file_name,
                        relative_source_path=doc.row.relative_source_path,
                        section_path=block.section_path,
                        source_anchor=block.source_anchor,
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
