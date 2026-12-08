"""Publish a verified shared index under the runtime's exclusive ownership lock."""

from __future__ import annotations

import json
import os
import secrets
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from atlasrag.config.fingerprint import pipeline_fingerprint
from atlasrag.config.models import STDLIB_PARSER_VERSION, RuntimeConfig
from atlasrag.domain.base import DEFAULT_RESTRICTED_DOMAIN
from atlasrag.domain.enums import DEFAULT_CLASSIFICATION_RANK
from atlasrag.domain.errors import ConfigurationError
from atlasrag.domain.ingestion.source import (
    derive_document_id,
    derive_revision_id,
    source_type_for_path,
    validate_document_id,
)
from atlasrag.domain.mcp import DocumentVersionConstraints
from atlasrag.mcp.auth import _unique_members
from atlasrag.mcp.config import GrantManifest, PublicationGrant
from atlasrag.mcp.directory_files import (
    check_regular,
    directory_fd,
    scan_files_at,
    snapshot_matches,
)
from atlasrag.mcp.stdlib_parser import SnapshotNativeParser, StdlibDocumentParser
from atlasrag.providers.index.schema import MILVUS_SCHEMA_VERSION_V2_ACL
from atlasrag.repositories.postgres.records import IngestionStatus, StoredDocument
from atlasrag.repositories.postgres.uow import PostgresUnitOfWork
from atlasrag.runtime.composition import ApplicationComposition
from atlasrag.runtime.modes import RuntimeMode
from atlasrag.services.ingestion.mapping import empty_document_parse_metadata_envelope
from atlasrag.services.local_evidence.scope import PublishedRevisionSnapshotService
from atlasrag.services.sync.models import ServingSafety, SyncOutcome


def shared_composition(runtime: RuntimeConfig) -> ApplicationComposition:
    parser = (
        StdlibDocumentParser()
        if runtime.part_i.parser_behavior_version == STDLIB_PARSER_VERSION
        else None
    )
    return ApplicationComposition(
        runtime,
        binary_parser=parser,
        native_parser_guard=SnapshotNativeParser
        if runtime.part_i.milvus_schema_version == MILVUS_SCHEMA_VERSION_V2_ACL
        else None,
    )


def _read_json(path: Path, limit: int) -> object:
    with directory_fd(path.parent) as parent:
        with os.fdopen(
            os.open(
                path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent
            ),
            "rb",
        ) as stream:
            info = os.fstat(stream.fileno())
            check_regular(info)
            data = stream.read(limit + 1)
            if len(data) > limit or not snapshot_matches(parent, path.name, info, data):
                raise ValueError("Invalid or changing publication file")
            return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_members)


@contextmanager
def publication_directory(
    path: Path, knowledge_root: Path, *, require_corpus: bool = True
) -> Iterator[Path]:
    """Pin the publication directory and exclude every descendant of the corpus."""
    with directory_fd(path.parent) as parent:
        try:
            with directory_fd(knowledge_root) as root:
                root_stat = os.fstat(root)
        except FileNotFoundError:
            if require_corpus:
                raise
            # An absent corpus cannot contain this already-open directory. A bootstrap
            # still requires an accessible root for its initial and final inventories.
            yield Path(f"/proc/self/fd/{parent}") / path.name
            return
        ancestor = os.dup(parent)
        try:
            while True:
                current = os.fstat(ancestor)
                if os.path.samestat(current, root_stat):
                    raise ConfigurationError
                upper = os.open("..", os.O_RDONLY | os.O_DIRECTORY, dir_fd=ancestor)
                os.close(ancestor)
                ancestor = upper
                if os.path.samestat(current, os.fstat(upper)):
                    break
        finally:
            os.close(ancestor)
        yield Path(f"/proc/self/fd/{parent}") / path.name


def load_versions(path: Path) -> dict[tuple[str, str], str]:
    try:
        data = _read_json(path, 8 << 20)
        if (
            not isinstance(data, dict)
            or set(data) != {"documents"}
            or not isinstance(data["documents"], list)
        ):
            raise ValueError("Invalid publication")
        versions = {}
        for record in data["documents"]:
            entry = DocumentVersionConstraints.model_validate(record)
            if (
                not entry.document_id
                or not entry.revision_id
                or not entry.document_version
            ):
                raise ValueError("Incomplete publication")
            pair = (entry.document_id, entry.revision_id)
            if pair in versions:
                raise ValueError("Duplicate publication")
            versions[pair] = entry.document_version
        return versions
    except (ValueError, OSError, RecursionError) as error:
        raise ConfigurationError from error


def _replace(path: Path, value: object) -> None:
    data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) > 8 << 20:
        raise ValueError("Publication exceeds limit")
    with directory_fd(path.parent) as parent:
        temporary = ".atlasrag-" + secrets.token_hex(16)
        fd = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent
        )
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(fd, 0o600)
                stream.write(data)
                stream.flush()
                os.fsync(fd)
            os.replace(temporary, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
        finally:
            try:
                os.unlink(temporary, dir_fd=parent)
            except FileNotFoundError:
                pass


@dataclass(frozen=True)
class _Entry:
    grant: PublicationGrant
    digest: str
    revision: str

    @property
    def security(self) -> tuple[str, int, tuple[str, ...]]:
        return (
            self.grant.domain_id,
            self.grant.classification.classification_rank(),
            tuple(sorted(set(self.grant.acl_principals))),
        )


def _inventory(
    runtime: RuntimeConfig, manifest: Path, snapshot: Path | None = None
) -> tuple[dict[str, _Entry], dict[str, str]]:
    root = Path(runtime.infrastructure.knowledge_directory).absolute()
    if not manifest.absolute().is_relative_to(root):
        raise ValueError("Manifest must be inside the knowledge directory")
    with directory_fd(root) as fd:
        sources = scan_files_at(fd, reject_special=True)
        relative = manifest.absolute().relative_to(root)
        with directory_fd(relative.parent, parent_fd=fd) as parent:
            parsed = GrantManifest.model_validate(
                _read_json(Path(f"/proc/self/fd/{parent}") / relative.name, 4 << 20)
            )
    grants = {grant.path: grant for grant in parsed.documents}
    if len(grants) != len(parsed.documents):
        raise ValueError("Duplicate manifest path")
    entries = {}
    fp = pipeline_fingerprint(runtime)
    for file in sources:
        if snapshot is not None:
            assert file.raw is not None
            target = snapshot / file.path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as out:
                out.write(file.raw)
        grant = grants.get(file.path)
        if grant is None:
            continue
        ident = derive_document_id(file.path)
        if (
            grant.document_id not in (None, ident)
            or not grant.acl_principals
            or any(not item.strip() or "\x00" in item for item in grant.acl_principals)
        ):
            raise ValueError("Invalid publication grant")
        DocumentVersionConstraints(
            document_id=ident, document_version=grant.document_version
        )
        entries[ident] = _Entry(
            grant, file.content_hash, derive_revision_id(ident, file.content_hash, fp)
        )
    if len(entries) != len(grants):
        raise ValueError("Missing or unsupported source")
    return entries, {file.path: file.content_hash for file in sources}


async def _stage(
    factory: Callable[[], PostgresUnitOfWork],
    entries: dict[str, _Entry],
    previous_ids: set[str],
) -> list[str]:
    now = datetime.now(UTC)
    affected = {e.grant.domain_id for e in entries.values()}
    async with factory() as unit:
        # Recreating an established domain would reset its token revocation watermark.
        granted = [row for row in await unit.documents.list() if row.acl_principals]
        established = {row.domain_id for row in granted}
        epochs = await unit.domain_security.get_epochs(
            sorted(established), for_share=True
        )
        if established != epochs.keys():
            raise ValueError("Missing security state for existing grants")
        if any(
            row.document_id not in previous_ids and row.document_id not in entries
            for row in granted
        ):
            raise ValueError(
                "Existing grants are absent from the publication inventory"
            )
        for domain in sorted(affected):
            await unit.domain_security.ensure_domain(domain)
        for ident in sorted(previous_ids | entries.keys()):
            stored = await unit.documents.get_by_id(ident)
            entry = entries.get(ident)
            if entry is None and stored is None:
                continue
            domain, rank, principals = (
                entry.security
                if entry
                else (DEFAULT_RESTRICTED_DOMAIN, DEFAULT_CLASSIFICATION_RANK, ())
            )
            if stored is not None:
                if stored.acl_principals:
                    affected.add(stored.domain_id)
                if entry is None and domain not in affected:
                    await unit.domain_security.ensure_domain(domain)
                    affected.add(domain)
            if stored is None:
                assert entry is not None
                path = entry.grant.path
                await unit.documents.insert(
                    StoredDocument(
                        document_id=ident,
                        relative_source_path=path,
                        file_name=Path(path).name,
                        source_type=source_type_for_path(path),
                        observed_content_hash=entry.digest,
                        ingestion_status=IngestionStatus.RECEIVED,
                        parse_metadata=empty_document_parse_metadata_envelope().model_dump(
                            mode="json"
                        ),
                        created_at=now,
                        updated_at=now,
                        domain_id=domain,
                        classification_rank=rank,
                        acl_principals=principals,
                    )
                )
            elif (
                stored.domain_id,
                stored.classification_rank,
                stored.acl_principals,
            ) != (domain, rank, principals):
                await unit.documents.update_security_metadata(
                    ident,
                    domain_id=domain,
                    classification_rank=rank,
                    acl_principals=principals,
                    updated_at=now,
                )
        # The document trigger advances epochs and revocation watermarks in this transaction.
        await unit.commit()
    return sorted(affected)


async def run_bootstrap(
    runtime: RuntimeConfig, manifest: Path, output_versions: Path
) -> dict[str, object]:
    if runtime.part_i.milvus_schema_version != MILVUS_SCHEMA_VERSION_V2_ACL:
        raise ConfigurationError
    manifest, output = manifest.absolute(), output_versions.absolute()
    if output == manifest or output.suffix.lower() != ".json":
        raise ConfigurationError
    # Native SDKs reopen paths. Give the canonical sync graph a private, complete
    # byte snapshot so even an in-place source replacement cannot alter its input.
    root = Path(runtime.infrastructure.knowledge_directory).absolute()
    with (
        publication_directory(output, root) as pinned_output,
        TemporaryDirectory(prefix="atlasrag-publication-") as workspace,
    ):
        snapshot = Path(workspace)
        if snapshot.is_relative_to(
            Path(runtime.infrastructure.knowledge_directory).absolute()
        ):
            raise ValueError(
                "Temporary workspace must be outside the knowledge directory"
            )
        entries, hashes = _inventory(runtime, manifest, snapshot)
        return await _publish(
            runtime, manifest, output, pinned_output, snapshot, entries, hashes
        )


async def _publish(
    runtime: RuntimeConfig,
    manifest: Path,
    output: Path,
    pinned_output: Path,
    snapshot: Path,
    entries: dict[str, _Entry],
    hashes: dict[str, str],
) -> dict[str, object]:
    domains = sorted({e.grant.domain_id for e in entries.values()})
    pending: Path | None = None
    previous: set[str] = set()
    infra = runtime.infrastructure
    binding = [
        str(manifest),
        str(output),
        str(Path(infra.knowledge_directory).absolute()),
        infra.postgres_host,
        infra.postgres_port,
        infra.postgres_database,
        infra.milvus_host,
        infra.milvus_port,
    ]

    def begin(path: Path) -> None:
        nonlocal pending
        try:
            prior = _read_json(path, 8 << 20)
        except FileNotFoundError:
            pass
        else:
            if (
                not isinstance(prior, dict)
                or prior.get("target") != binding
                or not isinstance(prior.get("managed"), list)
            ):
                raise ConfigurationError
            managed = prior["managed"]
            if any(type(ident) is not str for ident in managed):
                raise ConfigurationError
            try:
                previous.update(validate_document_id(ident) for ident in managed)
            except ValueError as exc:
                raise ConfigurationError from exc
            if len(previous) != len(managed):
                raise ConfigurationError
        with directory_fd(pinned_output.parent) as parent:
            try:
                info = os.stat(output.name, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                check_regular(info)
                previous.update(doc for doc, _ in load_versions(pinned_output))
        _replace(
            path, {"target": binding, "managed": sorted(previous | entries.keys())}
        )
        pending = path

    indexing_runtime = runtime.model_copy(
        update={
            "infrastructure": infra.model_copy(
                update={"knowledge_directory": str(snapshot)}
            )
        }
    )
    owner = await shared_composition(indexing_runtime).start(begin_publication=begin)
    try:
        access = owner.local_evidence
        if pending is None or access is None:
            raise ConfigurationError
        affected = await _stage(access.uow_factory, entries, previous)
        result = await (
            owner.recover()
            if owner.gate.mode == RuntimeMode.BLOCKED
            else owner.run_maintenance()
        )
        if (
            result.outcome != SyncOutcome.SUCCESS
            or result.serving_safety != ServingSafety.SAFE_TO_SERVE
        ):
            raise ValueError("Synchronization or index verification failed")
        async with access.uow_factory() as unit:
            epochs = await unit.domain_security.get_epochs(affected, for_share=True)
            if set(epochs) != set(affected) or any(
                epoch < 1 for epoch in epochs.values()
            ):
                raise ValueError("Missing publication epoch")
            rows = await unit.documents.list()
            revisions = PublishedRevisionSnapshotService.from_documents(rows)
            observed = {row.document_id: row for row in revisions.revisions}
            versions = []
            for ident, entry in sorted(entries.items()):
                row = observed.get(ident)
                if (
                    row is None
                    or row.revision_id != entry.revision
                    or (row.domain_id, row.classification_rank, row.acl_principals)
                    != entry.security
                ):
                    raise ValueError("Published revision or ACL differs from manifest")
                versions.append(
                    {
                        "document_id": ident,
                        "revision_id": row.revision_id,
                        "document_version": entry.grant.document_version,
                    }
                )
            if any(
                row.acl_principals and row.document_id not in entries for row in rows
            ):
                raise ValueError("Withdrawn document retains an active grant")
            # Re-read Strong projections while the epoch locks fence concurrent
            # administrators between the synchronization verdict and file publication.
            verified = await owner.verify_published_index()
            if verified.serving_safety != ServingSafety.SAFE_TO_SERVE:
                raise ValueError("Final projection verification failed")
            if (entries, hashes) != _inventory(runtime, manifest):
                raise ValueError("Publication inputs changed during synchronization")
            root = Path(infra.knowledge_directory)
            with publication_directory(output, root) as current:
                if not current.parent.samefile(pinned_output.parent):
                    raise ConfigurationError
                _replace(pinned_output, {"documents": versions})
                if not output.samefile(pinned_output):
                    raise ConfigurationError
            with directory_fd(pending.parent) as state:
                os.unlink(pending.name, dir_fd=state)
                os.fsync(state)
    finally:
        await owner.shutdown()
    return {
        "domains": domains,
        "bootstrapped_documents": len(entries),
        "milvus_schema_version": MILVUS_SCHEMA_VERSION_V2_ACL,
        "output_versions_path": str(output),
    }
