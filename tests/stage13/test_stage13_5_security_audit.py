"""Offline security boundaries for the directory publication pipeline."""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import re
import time
import zipfile
import zlib
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from atlasrag.domain.evidence import EvidenceRef, LocalEvidence
from atlasrag.domain.mcp import SearchDomainDocsRequest
from atlasrag.domain.retrieval import RetrievalCandidate
from atlasrag.mcp import _pdf, directory_files, local_runtime, parsers
from atlasrag.mcp.local_runtime import LocalDirectoryMcpRuntime
from atlasrag.mcp.parsers import LocalDocumentParseError, parse_local_document
from atlasrag.mcp.revalidation import McpEpochRevokedError
from stage13.test_m3_revalidation_and_service import principal
from stage13.test_m5_mcp_http_and_runtime import config
from stage13.test_stage13_5_multiformat import (
    FORMATS,
    SHEET,
    WORD,
    content,
    excel,
    grant,
    manifest,
    package,
    query,
    stream,
    word,
)


def test_qualified_names_charged_before_tree_allocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raw = word("正常预算")
    monkeypatch.setattr(parsers, "_MAX_EXPANDED_NAMES", len(WORD))
    with pytest.raises(LocalDocumentParseError, match="expanded names"):
        parse_local_document("policy.docx", raw)


def test_alternate_zip_directory_rejected_before_opening_members() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        member = zipfile.ZipInfo("word/document.xml")
        # An inert directory comment occupies the ZIP64 locator position.
        member.comment = b"PK\x06\x07" + bytes(16)
        archive.writestr(member, "<document/>")
    with pytest.raises(LocalDocumentParseError, match="ZIP64"):
        parse_local_document("policy.docx", out.getvalue())


def test_shared_string_budget_includes_skipped_cells_across_sheets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with zipfile.ZipFile(io.BytesIO(excel("额度"))) as src:
        parts = {n: src.read(n).decode() for n in src.namelist()}
    parts["xl/sharedStrings.xml"] = (
        f'<sst xmlns="{SHEET}"><si><t xml:space="preserve">{" " * 20}</t></si></sst>'
    )
    sheet = f'<worksheet xmlns="{SHEET}"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row></sheetData></worksheet>'
    parts["xl/worksheets/sheet1.xml"] = parts["xl/worksheets/sheet2.xml"] = sheet
    monkeypatch.setattr(parsers, "_MAX_OUTPUT", 32)
    with pytest.raises(LocalDocumentParseError, match="workbook strings"):
        parse_local_document("policy.xlsx", package(parts))


def _text_pdf(
    ops: bytes, *, other_content: bytes | None = None, predicted: bool = False
) -> bytes:
    # A two-page publication with a font key supplied by the page tree.
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] /MediaBox [0 0 420 520] /Resources << /Font << /F1 7 0 R /F2 8 0 R >> >> >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R /Resources << /ProcSet [/PDF /Text] >> >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 6 0 R >>",
        b"",
        b"",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 9 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
        stream(b"1 beginbfchar <39> <0031> endbfchar"),
    ]
    for index, data in enumerate((ops, other_content or ops), 4):
        if predicted:
            # A one-byte PNG row has only its upper neighbor as predictor.
            previous = 0
            rows = bytearray()
            for value in data:
                rows.extend((4, (value - previous) % 256))
                previous = value
            objects[index] = stream(bytes(rows)).replace(
                b"<<", b"<< /DecodeParms << /Predictor 15 /Columns 1 >>", 1
            )
        else:
            objects[index] = stream(data)
    data_out = bytearray(b"%PDF-1.5\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(data_out))
        data_out.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(data_out)
    data_out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        data_out.extend(f"{offset:010d} 00000 n \n".encode())
    data_out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    )
    return bytes(data_out)


def test_pdf_uses_font_state_for_numeric_evidence() -> None:
    data = _text_pdf(b"/F1 12 Tf q /F2 12 Tf BT (9) Tj ET Q BT (9) Tj ET")
    assert [b.text for b in parse_local_document("report.pdf", data).blocks] == [
        "9\n1",
        "9\n1",
    ]


def test_predictor_budget_is_shared_by_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    ops = b"BT /F2 12 Tf (budget) Tj ET"
    data = _text_pdf(ops, predicted=True)
    assert [b.text for b in parse_local_document("report.pdf", data).blocks] == [
        "budget",
        "budget",
    ]
    monkeypatch.setattr(_pdf, "_MAX_PREDICTOR_WORK", 2 * len(ops))
    with pytest.raises(LocalDocumentParseError) as error:
        parse_local_document("report.pdf", data)
    assert "predictor work" in str(error.value.__cause__)


def test_decoded_intermediate_stages_consume_document_budget() -> None:
    data = _text_pdf(b"BT /F2 12 Tf (budget) Tj ET")
    doc = _pdf.Document(data)
    key = _pdf.Ref(5, 0)
    first = doc.streams[key]
    doc.streams[key] = zlib.compress(first)
    info = doc.objects[key]
    assert isinstance(info, dict)
    info["Filter"] = [_pdf.Name("FlateDecode"), _pdf.Name("FlateDecode")]
    doc.remaining = len(first)
    with pytest.raises(_pdf.PdfFormatError):
        doc.stream(key)


def test_object_streams_share_retained_token_budget() -> None:
    doc = _pdf.Document(_text_pdf(b"BT /F2 12 Tf (ok) Tj ET"))
    doc.object_tokens_left = 3
    packed_header = b"20 0 21 4 "
    key = _pdf.Ref(10, 0)
    doc.streams[key] = packed_header + b"[1] [2]"
    doc.objects[key] = {}
    with pytest.raises(_pdf.PdfFormatError, match="structure exceeds limit"):
        tuple(doc.unpack(key, {"N": 2, "First": len(packed_header)}))


def _coarse_stat(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    # Model two same-inode observations during a single filesystem timestamp tick.
    inode = path.stat().st_ino
    real = directory_files.unchanged

    def same(before: os.stat_result, after: os.stat_result) -> bool:
        if before.st_ino == inode:
            return os.path.samestat(before, after) and (
                before.st_mode,
                before.st_nlink,
                before.st_size,
            ) == (after.st_mode, after.st_nlink, after.st_size)
        return real(before, after)

    monkeypatch.setattr(directory_files, "unchanged", same)
    monkeypatch.setattr(local_runtime, "unchanged", same)


@pytest.mark.asyncio
async def test_racy_content_is_rechecked_at_gates_and_after_tick(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "policy.txt"
    path.write_bytes(b"budget A")
    manifest(tmp_path, [grant(path.name)])
    _coarse_stat(monkeypatch, path)
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    first = await query(runtime, "budget")
    assert first.evidence_items[0].content == "budget A"
    old_epochs = await runtime.get_epochs(["finance"])
    path.write_bytes(b"budget B")
    with pytest.raises(McpEpochRevokedError):
        await runtime.list_published_in_domains(["finance"], list(runtime._docs))
    monkeypatch.setattr(
        directory_files, "time_ns", lambda: path.stat().st_ctime_ns + 3_000_000_000
    )
    next_response = await query(runtime, "budget")
    assert next_response.cache_status == "MISS"
    item = next_response.evidence_items[0]
    assert (
        item.content == "budget B"
        and item.content_hash == hashlib.sha256(b"budget B").hexdigest()
    )
    assert item.revision_id != first.evidence_items[0].revision_id
    assert (await runtime.get_epochs(["finance"]))["finance"] == old_epochs[
        "finance"
    ] + 1
    assert (await query(runtime, "budget")).cache_status == "HIT"


@pytest.mark.asyncio
async def test_same_tick_manifest_change_blocks_in_flight_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "policy.txt"
    path.write_text("business policy")
    manifest(tmp_path, [grant(path.name)])
    _coarse_stat(monkeypatch, tmp_path / ".atlasrag-mcp.json")
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    original = runtime.expand

    async def withdraw(refs: tuple[EvidenceRef, ...]) -> tuple[LocalEvidence, ...]:
        items = await original(refs)
        manifest(tmp_path, [grant(path.name, acl="other")])
        return items

    monkeypatch.setattr(runtime, "expand", withdraw)
    result = await query(runtime, "policy")
    assert (
        result.status == "DEGRADED"
        and not result.evidence_items
        and not runtime._cache._entries
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["delete", "unpublish", "domain", "clear", "class"])
async def test_withdrawal_invalidates_token_and_in_flight_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    path = tmp_path / "policy.txt"
    path.write_text("business policy")
    record = grant(path.name)
    manifest(tmp_path, [record])
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    assert (await query(runtime, "business")).evidence_items
    old = (await runtime.get_states(["finance"]))[0]
    writes = AsyncMock(wraps=runtime._cache.put)
    monkeypatch.setattr(runtime._cache, "put", writes)
    entered, release = asyncio.Event(), asyncio.Event()
    original = runtime.expand

    async def wait_for_update(
        refs: tuple[EvidenceRef, ...],
    ) -> tuple[LocalEvidence, ...]:
        entered.set()
        await release.wait()
        return await original(refs)

    monkeypatch.setattr(runtime, "expand", wait_for_update)
    pending = asyncio.create_task(query(runtime, "policy"))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        if change == "delete":
            path.unlink()
        elif change == "unpublish":
            manifest(tmp_path, [])
        else:
            changes: dict[str, object] = (
                {"domain_id": "hr"}
                if change == "domain"
                else {"acl_principals": []}
                if change == "clear"
                else {"classification": "CONFIDENTIAL"}
            )
            manifest(tmp_path, [record | changes])
        await runtime.refresh()
        state = (await runtime.get_states(["finance"]))[0]
        assert (
            state.domain_epoch == old.domain_epoch + 1
            and state.min_token_iat > old.min_token_iat
        )
        assert not runtime._cache._entries
        if change in {"delete", "unpublish"}:
            assert not runtime._docs and not runtime._versions
    finally:
        release.set()
    result = await asyncio.wait_for(pending, 2)
    assert result.status in {"DENIED", "DEGRADED"} and not result.evidence_items
    writes.assert_not_awaited()
    path.write_text("business policy")
    manifest(tmp_path, [record])
    # A new publication may reuse the same role and revision. The old token stays denied.
    request = SearchDomainDocsRequest(query="policy")

    async def with_iat(issued: int) -> str:
        answer = await runtime.search_domain_docs(
            principal=principal(
                issued_at_epoch_seconds=issued,
                expires_at_epoch_seconds=int(time.time()) + 300,
            ),
            request=request,
        )
        return answer.status

    assert await with_iat(state.min_token_iat) == "DENIED"
    assert await with_iat(state.min_token_iat + 1) == "OK"


@pytest.mark.asyncio
@pytest.mark.parametrize("fmt", FORMATS)
async def test_directory_evidence_frozen_acl_and_anchors(
    tmp_path: Path, fmt: str
) -> None:
    path = tmp_path / ("policy." + fmt)
    path.write_bytes(content(fmt, "差旅报销"))
    manifest(tmp_path, [grant(path.name)])
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    response = await query(runtime, "差旅报销")
    assert response.status == "OK" and response.web_invoked is False
    for n, item in enumerate(response.evidence_items, 1):
        assert item.citation_id == f"L{n}" and re.fullmatch(
            r"L[1-9][0-9]*", item.citation_id
        )
        if item.evidence_type == "TABLE":
            assert item.source_anchor is not None and any(
                item.source_anchor.model_dump().values()
            )
        else:
            assert item.evidence_type == "TEXT_PARENT" and item.source_anchor is None
    denied = await query(runtime, "差旅报销", actor="other")
    assert not denied.evidence_items and denied.web_invoked is False


def test_glyph_budget_covers_all_text_objects(monkeypatch: pytest.MonkeyPatch) -> None:
    data = _text_pdf(b"/F1 12 Tf BT (9) Tj ET")
    monkeypatch.setattr(_pdf, "_MAX_MAPPED_GLYPH_BYTES", 1)
    with pytest.raises(LocalDocumentParseError) as exc:
        parse_local_document("report.pdf", data)
    assert "mapped glyph work" in str(exc.value.__cause__)


def test_empty_term_blocks_consume_retained_index_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    doc = parse_local_document("policy.txt", b"!\n\n?")
    monkeypatch.setattr(local_runtime, "_MAX_DOCUMENT_INDEX_BYTES", 1000)
    with pytest.raises(ValueError, match="index exceeds limit"):
        local_runtime._index(doc)


@pytest.mark.asyncio
async def test_wide_match_builds_only_branch_top_k(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "policy.txt"
    path.write_text("\n\n".join(f"budget {i}" for i in range(65)))
    manifest(tmp_path, [grant(path.name)])
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    constructed = Mock(wraps=RetrievalCandidate)
    monkeypatch.setattr(local_runtime, "RetrievalCandidate", constructed)
    result = await query(runtime, "budget")
    assert result.status == "OK" and result.evidence_items
    assert (
        constructed.call_count
        == runtime.profile.dense_top_k + runtime.profile.bm25_top_k
    )


@pytest.mark.asyncio
async def test_path_spelling_never_selects_another_grant(tmp_path: Path) -> None:
    # Two distinct POSIX entries with visually equivalent Unicode names.
    names = ["caf\u00e9.txt", "cafe\u0301.txt"]
    for i, name in enumerate(names):
        (tmp_path / name).write_text(f"budget for owner {i}")
    manifest(tmp_path, [grant(names[0]), grant(names[1], acl="other")])
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    for index, actor in enumerate(("alice", "other")):
        result = await query(runtime, "budget", actor=actor)
        assert [item.file_name for item in result.evidence_items] == [names[index]]
        restricted = await query(
            runtime, "budget", actor=actor, filters={"file_name": names[1 - index]}
        )
        assert not restricted.evidence_items


@pytest.mark.asyncio
async def test_manifest_rechecked_after_document_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "policy.txt"
    path.write_text("policy")
    manifest(tmp_path, [grant(path.name)])
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    await runtime.refresh()
    original = directory_files.snapshot_matches

    def withdraw(
        parent: int, name: str, expected: os.stat_result, witness: bytes | None
    ) -> bool:
        matched = original(parent, name, expected, witness)
        if name == path.name:
            manifest(tmp_path, [])
        return matched

    monkeypatch.setattr(local_runtime, "snapshot_matches", withdraw)
    async with runtime.unit() as unit:
        assert await unit.domain_security.get_states(["finance"])
        with pytest.raises(McpEpochRevokedError):
            await unit.documents.list_published_in_domains(
                ["finance"], list(runtime._docs)
            )


@pytest.mark.parametrize("invalid", ["row", "width", "missing", "sheet_name", "nul"])
def test_invalid_worksheet_cannot_publish_tables(invalid: str) -> None:
    with zipfile.ZipFile(io.BytesIO(excel("额度"))) as src:
        parts = {name: src.read(name).decode() for name in src.namelist()}
    sheet = "xl/worksheets/sheet1.xml"
    book = "xl/workbook.xml"
    if invalid == "row":
        parts[sheet] = parts[sheet].replace('<row r="1">', '<row r="0">')
    elif invalid == "width":
        parts[sheet] = parts[sheet].replace('r="D5"', 'r="XFD5"')
    elif invalid == "missing":
        del parts[sheet]
    else:
        parts[book] = parts[book].replace(
            'name="预算"', 'name=" "' if invalid == "sheet_name" else 'name="\x00"'
        )
    with pytest.raises(LocalDocumentParseError):
        parse_local_document("policy.xlsx", package(parts))


@pytest.mark.parametrize(
    "mapping", [b"<01> <00>", b"<01> <D800>", b"<01> <0031> <01> <0032>"]
)
def test_invalid_unicode_maps_do_not_publish(mapping: bytes) -> None:
    with pytest.raises((UnicodeDecodeError, _pdf.PdfFormatError)):
        _pdf._cmap(b"beginbfchar " + mapping + b" endbfchar", 4)
