"""Canonical binary document parsing for the shared local indexing pipeline."""

from __future__ import annotations

import asyncio
import hashlib
import os
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from atlasrag.domain.enums import SourceType
from atlasrag.domain.errors import SourceMutationError
from atlasrag.domain.ingestion.document import DocumentContainer
from atlasrag.domain.ingestion.elements import (
    TableData,
    build_canonical_element,
    render_table_data,
)
from atlasrag.domain.ingestion.enums import ElementType
from atlasrag.domain.ingestion.source import CandidateBuildContext, SourceFile
from atlasrag.mcp.directory_files import check_regular, directory_fd, snapshot_matches
from atlasrag.mcp.parsers import ParsedBlock, parse_local_document, pdf_table_cells
from atlasrag.providers.parsing.base import (
    DocumentParser,
    failed_document,
    successful_document,
    validate_parse_request,
)
from atlasrag.services.indexing.build import settled_operation


def _table_rows(block: ParsedBlock) -> list[tuple[str, ...]]:
    rows = []
    for line in block.text.splitlines():
        if block.source_anchor and block.source_anchor.page_number:
            cells = pdf_table_cells(line)
        else:
            # The OOXML renderer escapes literal pipes inside cells.
            cells = [cell.replace(r"\|", "|") for cell in line[2:-2].split(" | ")]
        rows.append(tuple(cells))
    return rows


def _copy_source(
    source: SourceFile,
    context: CandidateBuildContext,
    output: BinaryIO,
    *,
    limit: int | None = None,
) -> None:
    path = Path(source.relative_source_path)
    with (
        directory_fd(source.knowledge_directory) as root,
        directory_fd(path.parent, parent_fd=root) as parent,
    ):
        with os.fdopen(
            os.open(
                path.name,
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=parent,
            ),
            "rb",
        ) as stream:
            before = os.fstat(stream.fileno())
            check_regular(before)
            if limit is not None and before.st_size > limit:
                raise ValueError("Source exceeds limit")
            remaining = before.st_size
            digest = hashlib.sha256()
            while remaining:
                chunk = stream.read(min(remaining, 65536))
                if not chunk:
                    raise ValueError("Source changed")
                digest.update(chunk)
                output.write(chunk)
                remaining -= len(chunk)
            witness = output.getvalue() if isinstance(output, BytesIO) else None
            if digest.hexdigest() != context.content_hash or not snapshot_matches(
                parent, path.name, before, witness
            ):
                raise ValueError("Source changed")


class SnapshotNativeParser:
    """Give a path-based provider the exact single-link bytes bound to its revision."""

    def __init__(self, provider: DocumentParser) -> None:
        self._provider = provider

    async def parse(
        self, source: SourceFile, context: CandidateBuildContext
    ) -> DocumentContainer:
        source, context = validate_parse_request(
            source, context, allowed_source_types=tuple(SourceType)
        )
        with TemporaryDirectory(prefix=".atlasrag-parse-") as workspace:
            root = Path(workspace)

            def stage() -> SourceFile:
                path = root / source.relative_source_path
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as staged_file:
                    try:
                        _copy_source(source, context, staged_file)
                    except ValueError as exc:
                        raise SourceMutationError from exc
                return SourceFile.from_knowledge_directory(
                    root, source.relative_source_path
                )

            staged = await settled_operation(asyncio.to_thread(stage))
            return await settled_operation(
                self._provider.parse(
                    staged, context.model_copy(update={"source": staged})
                )
            )


class StdlibDocumentParser:
    """Adapt audited, bounded binary readers to the shared DocumentParser contract."""

    async def parse(
        self, source: SourceFile, context: CandidateBuildContext
    ) -> DocumentContainer:
        source, context = validate_parse_request(
            source,
            context,
            allowed_source_types=(SourceType.PDF, SourceType.DOCX, SourceType.XLSX),
        )
        return await settled_operation(asyncio.to_thread(self._parse, source, context))

    def _parse(
        self, source: SourceFile, context: CandidateBuildContext
    ) -> DocumentContainer:
        name = "stdlib-" + source.source_type.value.lower()
        try:
            with BytesIO() as output:
                _copy_source(source, context, output, limit=8 << 20)
                parsed = parse_local_document(
                    source.relative_source_path, output.getvalue()
                )
            elements = []
            remaining_cells = 262144
            for order, block in enumerate(parsed.blocks):
                table = None
                if block.evidence_type == "TABLE":
                    if block.source_anchor is None:
                        raise ValueError("Missing table provenance")
                    rows = _table_rows(block)
                    width = max(map(len, rows))
                    remaining_cells -= width * max(2, len(rows))
                    if remaining_cells < 0:
                        raise ValueError("Table grid exceeds limit")
                    grid = tuple(row + ("",) * (width - len(row)) for row in rows)
                    table = TableData(
                        headers=grid[0] if len(grid) > 1 else ("",) * width,
                        rows=grid[1:] if len(grid) > 1 else grid,
                        sheet_name=block.source_anchor.sheet_name,
                        source_anchor=block.source_anchor,
                    )
                elements.append(
                    build_canonical_element(
                        document_id=context.document_id,
                        revision_id=context.revision_id,
                        order=order,
                        element_type=ElementType.TABLE
                        if table
                        else ElementType.PARAGRAPH,
                        content=render_table_data(table) if table else block.text,
                        section_path=block.section_path,
                        source_anchor=block.source_anchor,
                        table_data=table,
                    )
                )
            return successful_document(
                source,
                context,
                parser_name=name,
                parser_version="1",
                elements=tuple(elements),
            )
        except (OSError, ValueError):
            return failed_document(
                source,
                context,
                parser_name=name,
                parser_version="1",
                failure_code="INVALID_BINARY_SOURCE",
            )
