"""Read-only, descriptor-relative document scanning for the local directory bridge."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Collection, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from time import time_ns

from atlasrag._canonical import canonical_sha256
from atlasrag.domain.base import validate_domain_id
from atlasrag.domain.ingestion.source import (
    canonical_relative_source_path,
    derive_document_id,
    derive_revision_id,
)
from atlasrag.mcp.parsers import parse_local_document

DIRECTORY_PIPELINE = canonical_sha256("atlasrag-mcp-local-directory-v1")
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_MAX_ENTRIES = 8192
_MAX_DEPTH = 64
_MAX_DOC_BYTES = 8 * 1024 * 1024
_MAX_TEXT_BYTES = _MAX_DOC_BYTES
_MAX_CORPUS_BYTES = 64 * 1024 * 1024
_SUFFIXES = {".md", ".txt", ".pdf", ".docx", ".xlsx"}


@contextmanager
def directory_fd(root: Path, *, parent_fd: int | None = None) -> Iterator[int]:
    match = re.fullmatch(r"/proc/self/fd/(\d+)", str(root))
    if parent_fd is not None:
        if root.is_absolute() or ".." in root.parts:
            raise ValueError("Invalid relative directory")
        fd = os.dup(parent_fd)
    elif match:
        fd = os.dup(int(match[1]))
    else:
        if ".." in root.parts:
            raise ValueError("Invalid root")
        fd = os.open("/" if root.is_absolute() else ".", _DIR_FLAGS)
    try:
        if not match:
            for component in root.parts:
                if component == root.anchor:
                    continue
                child = os.open(component, _DIR_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = child
        if not stat.S_ISDIR(os.fstat(fd).st_mode):
            raise ValueError("Not a directory")
        yield fd
    finally:
        os.close(fd)


@dataclass(frozen=True)
class DirectoryFile:
    path: str
    mtime_ns: int
    content_hash: str
    revision_id: str
    raw: bytes | None
    source_stat: os.stat_result
    racy: bool = True


def check_regular(info: os.stat_result) -> None:
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Expected a single-link regular file")


def unchanged(before: os.stat_result, after: os.stat_result) -> bool:
    return os.path.samestat(before, after) and (
        before.st_ctime_ns,
        before.st_mtime_ns,
        before.st_size,
        before.st_nlink,
    ) == (after.st_ctime_ns, after.st_mtime_ns, after.st_size, after.st_nlink)


def timestamp_is_racy(info: os.stat_result, read_started_ns: int) -> bool:
    # A read in the writer's timestamp tick cannot establish a stable stat-only cache entry.
    return max(info.st_ctime_ns, info.st_mtime_ns) >= read_started_ns - 2_000_000_000


def snapshot_matches(
    parent: int, name: str, expected: os.stat_result, witness: bytes | None
) -> bool:
    current = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if (
        not stat.S_ISREG(current.st_mode)
        or current.st_nlink != 1
        or not unchanged(expected, current)
    ):
        return False
    if witness is None:
        return True
    if len(witness) != expected.st_size:
        return False
    with os.fdopen(
        os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent), "rb"
    ) as stream:
        before = os.fstat(stream.fileno())
        if not unchanged(expected, before):
            return False
        for start in range(0, len(witness), 65536):
            if (
                stream.read(min(65536, len(witness) - start))
                != memoryview(witness)[start : start + 65536]
            ):
                return False
        if not unchanged(expected, os.fstat(stream.fileno())):
            return False
    return unchanged(expected, os.stat(name, dir_fd=parent, follow_symlinks=False))


def scan_files_at(
    root_fd: int,
    *,
    text_paths: Collection[str] | None = None,
    reject_special: bool = False,
    cached_stats: Mapping[str, DirectoryFile] | None = None,
) -> list[DirectoryFile]:
    documents: list[DirectoryFile] = []
    entries = 0
    remaining_text = _MAX_CORPUS_BYTES

    def walk(parent: int, prefix: str, depth: int) -> None:
        nonlocal entries, remaining_text
        if depth > _MAX_DEPTH:
            raise ValueError("Directory depth exceeds scan limit")
        with os.scandir(parent) as children:
            for entry in children:
                entries += 1
                if entries > _MAX_ENTRIES:
                    raise ValueError("Directory exceeds entry limit")
                if entry.name.startswith("."):
                    continue
                path = prefix + entry.name
                listed = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(listed.st_mode):
                    raise ValueError("Linked entry")
                if stat.S_ISDIR(listed.st_mode):
                    child = os.open(entry.name, _DIR_FLAGS, dir_fd=parent)
                    try:
                        if not os.path.samestat(listed, os.fstat(child)):
                            raise ValueError("Directory changed during scan")
                        walk(child, path + "/", depth + 1)
                    finally:
                        os.close(child)
                elif (
                    stat.S_ISREG(listed.st_mode)
                    and Path(path).suffix.lower() in _SUFFIXES
                ):
                    if text_paths is not None and path not in text_paths:
                        continue
                    path = canonical_relative_source_path(path)
                    check_regular(listed)
                    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                    with os.fdopen(
                        os.open(entry.name, flags, dir_fd=parent), "rb"
                    ) as stream:
                        before = os.fstat(stream.fileno())
                        check_regular(before)
                        if not unchanged(listed, before):
                            raise ValueError("Document changed during scan")
                        size = before.st_size
                        if size > min(_MAX_DOC_BYTES, _MAX_TEXT_BYTES, remaining_text):
                            raise ValueError("Published text exceeds scan limit")
                        remaining_text -= size
                        cached = cached_stats.get(path) if cached_stats else None
                        same_stat = (
                            cached is not None
                            and cached.path == path
                            and unchanged(cached.source_stat, before)
                        )
                        if cached is not None and same_stat and not cached.racy:
                            documents.append(cached)
                        else:
                            racy = timestamp_is_racy(before, time_ns())
                            content = stream.read(size)
                            if len(content) != size:
                                raise ValueError("Document changed during scan")
                            if (
                                cached is not None
                                and same_stat
                                and content == cached.raw
                            ):
                                documents.append(
                                    cached
                                    if racy
                                    else replace(cached, raw=None, racy=False)
                                )
                            else:
                                if racy and not snapshot_matches(
                                    parent, entry.name, before, content
                                ):
                                    raise ValueError("Document changed during scan")
                                digest = hashlib.sha256(content).hexdigest()
                                documents.append(
                                    DirectoryFile(
                                        path,
                                        before.st_mtime_ns,
                                        digest,
                                        derive_revision_id(
                                            derive_document_id(path),
                                            digest,
                                            DIRECTORY_PIPELINE,
                                        ),
                                        content,
                                        before,
                                        racy,
                                    )
                                )
                        if not unchanged(before, os.fstat(stream.fileno())):
                            raise ValueError("Document changed during scan")
                else:
                    if reject_special and not stat.S_ISREG(listed.st_mode):
                        raise ValueError("Unexpected special file")
                    continue
                if not unchanged(
                    listed, os.stat(entry.name, dir_fd=parent, follow_symlinks=False)
                ):
                    raise ValueError("Directory entry changed during scan")

    walk(root_fd, "", 0)
    return documents


def sync_receipt(root: Path, domain: str, trace: str) -> str:
    validate_domain_id(domain)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", trace):
        raise ValueError("Invalid trace identifier")
    with directory_fd(root) as fd:
        docs = scan_files_at(fd)
    if not docs:
        raise ValueError("No supported documents")
    for doc in docs:
        assert doc.raw is not None
        parse_local_document(doc.path, doc.raw)
    latest = max(docs, key=lambda doc: (doc.mtime_ns, doc.path))
    result = json.dumps(
        {
            "sync_id": "sync_" + trace,
            "revision_id": latest.revision_id,
            "content_hash": latest.content_hash,
            "domain_id": domain,
            "synced_files": sorted(doc.path for doc in docs),
        },
        separators=(",", ":"),
    )
    if len(result) + 1 > 65536:
        raise ValueError("Receipt exceeds 64 KiB")
    return result
