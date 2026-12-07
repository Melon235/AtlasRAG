"""Offline byte-to-evidence and publication isolation checks."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import statistics
import time
import zipfile
import zlib
from collections import Counter
from pathlib import Path
from unittest.mock import Mock
from xml.sax.saxutils import escape

import httpx
import pytest

from atlasrag.domain.ingestion.source import derive_document_id, derive_revision_id
from atlasrag.domain.mcp import SearchDomainDocsRequest, SearchDomainDocsResponse
from atlasrag.mcp import _pdf, directory_files, local_runtime, parsers
from atlasrag.mcp.cache import InMemoryMcpEvidenceCache
from atlasrag.mcp.directory_files import DIRECTORY_PIPELINE, sync_receipt
from atlasrag.mcp.local_runtime import (
    LocalDirectoryMcpRuntime,
    create_local_directory_mcp_app,
)
from atlasrag.mcp.parsers import (
    LocalDocumentParseError,
    ParsedLocalDocument,
    parse_local_document,
)
from stage13.test_m3_revalidation_and_service import principal
from stage13.test_m5_mcp_http_and_runtime import auth, call, config
from stage13.test_m6_local_runtime_and_sync_cli import cli

WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SHEET = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
FORMATS = ("pdf", "docx", "xlsx", "md", "txt")


def package(parts: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, body in parts.items():
            archive.writestr(path, body.encode())
    return out.getvalue()


def office(parts: dict[str, str], main: str, types: dict[str, str]) -> bytes:
    declarations = "".join(
        f'<Override PartName="/{name}" ContentType="application/vnd.openxmlformats-officedocument.{kind}"/>'
        for name, kind in types.items()
    )
    return package(
        parts
        | {
            "_rels/.rels": f'<Relationships xmlns="{PKG}"><Relationship Id="rId1" Type="{REL}/officeDocument" Target="{main}"/></Relationships>',
            "[Content_Types].xml": f'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>{declarations}</Types>',
        }
    )


def word(label: str) -> bytes:
    cells = "".join(
        "<w:tr>"
        + "".join(
            "<w:tc><w:p><w:r><w:t>" + escape(c) + "</w:t></w:r></w:p></w:tc>"
            for c in row
        )
        + "</w:tr>"
        for row in [("项目", "额度"), (label, "42")]
    )
    main = "word/document.xml"
    xml = f'<w:document xmlns:w="{WORD}"><w:body><w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>采购规定</w:t></w:r></w:p><w:p><w:r><w:t>供应商须备案。</w:t></w:r></w:p><w:tbl>{cells}</w:tbl></w:body></w:document>'
    return office({main: xml}, main, {main: "wordprocessingml.document.main+xml"})


def excel(label: str, rows: int = 1) -> bytes:
    main = "xl/workbook.xml"
    parts = {
        main: f'<workbook xmlns="{SHEET}" xmlns:r="{REL}"><sheets><sheet name="预算" sheetId="1" r:id="r1"/><sheet name="核算" sheetId="2" r:id="r2"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{PKG}"><Relationship Id="r1" Type="{REL}/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="r2" Type="{REL}/worksheet" Target="/xl/worksheets/sheet2.xml"/><Relationship Id="strings" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/></Relationships>',
        "xl/sharedStrings.xml": f'<sst xmlns="{SHEET}"><si><r><t>费用</t></r><r><t>预算</t></r></si></sst>',
    }
    first = '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="D1" t="inlineStr"><is><t>金额</t></is></c></row>'
    body = "".join(
        f'<row r="{n}"><c r="A{n}" t="inlineStr"><is><t>{escape(label)}</t></is></c><c r="D{n}"><v>123</v></c></row>'
        for n in range(5, 5 + rows)
    )
    second = '<row r="2"><c r="A2" t="b"><v>1</v></c><c r="C2" t="str"><f>SUM(D1:D5)</f><v>123</v></c></row>'
    types = {
        main: "spreadsheetml.sheet.main+xml",
        "xl/sharedStrings.xml": "spreadsheetml.sharedStrings+xml",
    }
    for n, content in enumerate((first + body, second), 1):
        name = f"xl/worksheets/sheet{n}.xml"
        parts[name] = (
            f'<worksheet xmlns="{SHEET}"><sheetData>{content}</sheetData></worksheet>'
        )
        types[name] = "spreadsheetml.worksheet+xml"
    return office(parts, main, types)


def stream(raw: bytes) -> bytes:
    compressed = zlib.compress(raw)
    return (
        f"<< /Length {len(compressed)} /Filter /FlateDecode >>\nstream\n".encode()
        + compressed
        + b"\nendstream"
    )


def pdf(label: str) -> bytes:
    def hextext(s: str) -> bytes:
        return b"<FEFF" + s.encode("utf-16-be").hex().encode() + b">"

    cmap = b"""begincmap
1 begincodespacerange <00> <FF> endcodespacerange
1 beginbfchar <01> <8D22> endbfchar
1 beginbfrange <02> <03> [<52A1> <5236>] endbfrange
1 beginbfrange <04> <05> <0041> endbfrange
endcmap"""
    parts = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 /MediaBox [0 0 612 792] /Resources << /Font << /F1 7 0 R /F2 8 0 R >> >> >>",
        b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R >>",
        b"<< /Type /Page /Parent 2 0 R /Contents [6 0 R] >>",
        stream(
            rb"BT /F2 12 Tf 10 740 Td [<0102> 20 <030405>] TJ /F1 12 Tf (audit \(2026\)) ' 0 0 (octal\041) "
            + b'" ET'
        ),
        stream(
            b"BT /F1 12 Tf 10 740 Td "
            + hextext("类别 | 限额")
            + b" Tj 0 -16 Td "
            + hextext(label + " | 320")
            + b" Tj ET"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /ToUnicode 9 0 R >>",
        stream(cmap),
    ]
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for n, value in enumerate(parts, 1):
        offsets.append(len(out))
        out.extend(f"{n} 0 obj\n".encode() + value + b"\nendobj\n")
    start = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for loc in offsets[1:]:
        out.extend(f"{loc:010} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    )
    return bytes(out)


def content(fmt: str, label: str) -> bytes:
    if fmt == "pdf":
        return pdf(label)
    if fmt == "docx":
        return word(label)
    if fmt == "xlsx":
        return excel(label)
    if fmt == "md":
        return (
            "# 报销制度\n\n| 项目 | 金额 |\n| --- | --- |\n| "
            + label
            + " | 35 |\n\n~~~sql\nSELECT 42 | 7\n~~~\n"
        ).encode()
    return ("第一章 出行\n\n" + label + " 配额。").encode()


def grant(
    path: str, domain: str = "finance", acl: str = "alice", level: str = "INTERNAL"
) -> dict[str, object]:
    return {
        "path": path,
        "domain_id": domain,
        "classification": level,
        "acl_principals": [acl],
        "document_version": "2026.12",
    }


def manifest(root: Path, grants: list[dict[str, object]]) -> None:
    (root / ".atlasrag-mcp.json").write_text(json.dumps({"documents": grants}))


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.asyncio
async def test_bytes_cli_and_authenticated_evidence(tmp_path: Path, fmt: str) -> None:
    name = "制度." + fmt
    raw = content(fmt, "差旅津贴")
    (tmp_path / name).write_bytes(raw)
    manifest(tmp_path, [grant(name)])
    receipt = cli(
        "sync",
        "--knowledge-dir",
        str(tmp_path),
        "--domain",
        "finance",
        "--trace-id",
        "trace_a",
        "--json",
    )
    assert receipt.returncode == 0, receipt.stderr
    digest = hashlib.sha256(raw).hexdigest()
    rev = derive_revision_id(derive_document_id(name), digest, DIRECTORY_PIPELINE)
    assert json.loads(receipt.stdout) == {
        "sync_id": "sync_trace_a",
        "revision_id": rev,
        "content_hash": digest,
        "domain_id": "finance",
        "synced_files": [name],
    }
    app = create_local_directory_mcp_app(tmp_path, config())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost",
        headers=auth(),
    ) as client:
        response = await client.post("/mcp", json=call(query="差旅津贴"))
    result = response.json()["result"]["structuredContent"]
    assert result["status"] == "OK" and result["web_invoked"] is False
    item = result["evidence_items"][0]
    assert (item["citation_id"], item["revision_id"], item["content_hash"]) == (
        "L1",
        rev,
        digest,
    )
    assert "差旅津贴" in item["content"]
    if fmt == "txt":
        assert item["evidence_type"] == "TEXT_PARENT" and item["source_anchor"] is None
    else:
        assert item["evidence_type"] == "TABLE"
        anchor = item["source_anchor"]
        if fmt == "pdf":
            assert anchor["page_number"] == 2
        elif fmt == "xlsx":
            assert anchor["cell_range"] == "A1:D5" and anchor["sheet_name"] == "预算"
        else:
            assert anchor["heading"] == ("采购规定" if fmt == "docx" else "报销制度")


@pytest.mark.parametrize("suffix", ["pdf", "docx", "xlsx"])
def test_frozen_binary_samples_have_anchored_tables(suffix: str) -> None:
    path = Path(__file__).parents[1] / "fixtures" / "stage3" / ("simple." + suffix)
    doc = parse_local_document(path.name, path.read_bytes())
    assert any(b.evidence_type == "TABLE" and b.source_anchor for b in doc.blocks)
    assert all(
        b.source_anchor is None for b in doc.blocks if b.evidence_type == "TEXT_PARENT"
    )


def test_object_and_xref_streams_with_positioned_table() -> None:
    # The page lives inside an object stream. Each table cell has its own text matrix.
    page = b"3 0 << /Type /Page /Parent 2 0 R /Contents 4 0 R >>"
    raw = bytearray(b"%PDF-1.5\n")
    offsets = {}

    def obj(n: int, value: bytes) -> None:
        offsets[n] = len(raw)
        raw.extend(f"{n} 0 obj\n".encode() + value + b"\nendobj\n")

    obj(1, b"<< /Type /Catalog /Pages 2 0 R >>")
    obj(
        2,
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] /MediaBox [0 0 400 500] /Resources << /Font << /F1 6 0 R >> >> >>",
    )
    ops = b"\n".join(
        f"BT /F1 12 Tf 1 0 0 1 {x} {y} Tm ({v}) Tj ET".encode()
        for x, y, v in [
            (15, 450, "Item"),
            (150, 450, "Amount"),
            (15, 430, "Rail"),
            (150, 430, "120"),
        ]
    )
    data = base64.a85encode(zlib.compress(ops)) + b"~>"
    obj(
        4,
        f"<< /Length {len(data)} /Filter [/ASCII85Decode /FlateDecode] >>\nstream\n".encode()
        + data
        + b"\nendstream",
    )
    obj(5, stream(page).replace(b"<<", b"<< /Type /ObjStm /N 1 /First 4", 1))
    obj(6, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    offset = len(raw)
    offsets[7] = offset
    entries = [
        (0, 0, 65535),
        *((2, 5, 0) if n == 3 else (1, offsets[n], 0) for n in range(1, 8)),
    ]
    xref = b"".join(
        bytes([kind]) + a.to_bytes(4) + b.to_bytes(2) for kind, a, b in entries
    )
    obj(
        7,
        stream(
            b"".join(
                bytes([2])
                + bytes(
                    (v - (xref[i - 7 + j] if i else 0)) % 256
                    for j, v in enumerate(xref[i : i + 7])
                )
                for i in range(0, len(xref), 7)
            )
        ).replace(
            b"<<",
            b"<< /Type /XRef /Size 8 /Root 1 0 R /W [1 4 2] /DecodeParms << /Predictor 12 /Columns 7 >>",
            1,
        ),
    )
    raw.extend(f"startxref\n{offset}\n%%EOF\n".encode())
    blocks = parse_local_document("packed.pdf", bytes(raw)).blocks
    assert (
        len(blocks) == 1
        and blocks[0].source_anchor
        and blocks[0].source_anchor.page_number == 1
    )
    assert blocks[0].text == "Item  Amount\nRail  120"
    with pytest.raises(LocalDocumentParseError):
        parse_local_document(
            "broken.pdf",
            bytes(raw).replace(f"startxref\n{offset}".encode(), b"startxref\n0"),
        )


def test_structural_parsing_and_pagination() -> None:
    parsed = parse_local_document("x.pdf", pdf("零用款"))
    assert parsed.blocks[0].text == "财务制AB\naudit (2026)\noctal!"
    assert parsed.blocks[0].source_anchor is None
    blocks = parse_local_document("x.md", content("md", "明细")).blocks
    assert (
        blocks[-1].evidence_type == "TEXT_PARENT" and "SELECT 42 | 7" in blocks[-1].text
    )
    blocks = parse_local_document("x.docx", word("明细")).blocks
    assert (
        blocks[0].source_anchor is None
        and blocks[0].section_path == ("采购规定",)
        and "供应商" in blocks[0].text
    )
    pages = parse_local_document("x.xlsx", excel("明细", rows=65)).blocks
    assert [b.source_anchor.cell_range for b in pages if b.source_anchor] == [
        "A1:D67",
        "A68:D69",
        "A2:C2",
    ]
    assert "| 费用预算 |  |  | 金额 |" in pages[1].text
    assert "TRUE" in pages[-1].text and "=SUM(D1:D5) → 123" in pages[-1].text
    assert all(len(b.text) <= 16384 for b in pages)


@pytest.mark.parametrize("limit", ["_MAX_MEMBER", "_MAX_UNPACKED", "_MAX_MEMBERS"])
def test_zip_limits_before_publication(
    monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    monkeypatch.setattr(parsers, limit, 1)
    with pytest.raises(LocalDocumentParseError):
        parse_local_document("x.docx", word("有效"))


@pytest.mark.parametrize("decl", ["<!DOCTYPE document>", '<!ENTITY label "one">'])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_xml_declarations_are_rejected(decl: str, encoding: str) -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml", (decl + "<document/>").encode(encoding))
    with pytest.raises(LocalDocumentParseError, match="declarations"):
        parse_local_document("x.docx", out.getvalue())


def test_bad_inputs_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(LocalDocumentParseError):
        parse_local_document("x.pdf", b"%PDF-1.4\n1 0 obj\n<<")
    with pytest.raises(LocalDocumentParseError):
        parse_local_document("x.txt", b"\xff")
    with pytest.raises(LocalDocumentParseError):
        parse_local_document("x.xlsx", package({"../unrelated.xml": "<x/>"}))
    monkeypatch.setattr(_pdf, "_MAX_STREAM", 16)
    with pytest.raises(LocalDocumentParseError):
        parse_local_document("x.pdf", pdf("常规文本"))


def test_cache_capacity() -> None:
    assert InMemoryMcpEvidenceCache()._MAX_ENTRIES == 512
    assert InMemoryMcpEvidenceCache(max_entries=7)._MAX_ENTRIES == 7
    with pytest.raises(ValueError):
        InMemoryMcpEvidenceCache(max_entries=0)


async def query(
    runtime: LocalDirectoryMcpRuntime,
    term: str,
    domain: str = "finance",
    actor: str = "alice",
    role: str = "analyst",
    **kwargs: object,
) -> SearchDomainDocsResponse:
    return await runtime.search_domain_docs(
        principal=principal(
            principal_id=actor,
            principal_roles=[role],
            authorized_domains=[domain],
            issued_at_epoch_seconds=int(time.time()) - 1,
            expires_at_epoch_seconds=int(time.time()) + 100,
        ),
        request=SearchDomainDocsRequest.model_validate({"query": term} | kwargs),
    )


@pytest.mark.asyncio
async def test_incremental_reads_replacements_links_and_unpublication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    formats = ("pdf", "docx", "xlsx")
    paths = ["pub." + f for f in formats]
    for path, fmt in zip(paths, formats, strict=True):
        (tmp_path / path).write_bytes(content(fmt, "原有配额"))
    manifest(tmp_path, [grant(p) for p in paths])
    parsed: Counter[str] = Counter()
    original = parse_local_document

    def counted(path: str, raw: bytes) -> ParsedLocalDocument:
        parsed[path] += 1
        return original(path, raw)

    monkeypatch.setattr(local_runtime, "parse_local_document", counted)
    hashes = Mock(wraps=hashlib)
    monkeypatch.setattr(directory_files, "hashlib", hashes)
    rt = LocalDirectoryMcpRuntime(tmp_path, config())
    await rt.refresh()
    assert hashes.sha256.call_count == len(paths)
    await rt.refresh()
    assert hashes.sha256.call_count == len(paths)
    assert parsed == Counter(paths)
    formula = await query(rt, "=SUM(D1:D5)", filters={"sheet_name": "核算"})
    assert formula.evidence_items and all(
        item.source_anchor and item.source_anchor.sheet_name == "核算"
        for item in formula.evidence_items
    )
    assert parsed == Counter(paths)
    for index, (path, fmt) in enumerate(zip(paths, formats, strict=True), 1):
        first = await query(rt, "原有配额", filters={"file_name": path})
        assert first.evidence_items
        await query(rt, "原有配额", filters={"file_name": path})
        assert parsed[path] == 1
        (tmp_path / path).write_bytes(content(fmt, "更新额度"))
        changed = await query(rt, "更新额度", filters={"file_name": path})
        assert (
            changed.cache_status == "MISS"
            and "更新额度" in changed.evidence_items[0].content
        )
        assert (
            changed.evidence_items[0].revision_id != first.evidence_items[0].revision_id
        )
        assert (await rt.get_epochs(["finance"]))["finance"] == 1 + index
        assert parsed[path] == 2
    old = tmp_path / paths[0]
    rewritten = tmp_path / ".rewrite"
    rewritten.write_bytes(old.read_bytes())
    os.replace(rewritten, old)
    await rt.refresh()
    assert (await rt.get_epochs(["finance"]))["finance"] == 5
    assert hashes.sha256.call_count == 7
    assert parsed == Counter({p: 2 for p in paths})
    os.link(old, tmp_path / ".alias")
    with pytest.raises(ValueError, match="single-link"):
        await rt.refresh()
    assert (await query(rt, "更新额度")).status == "DEGRADED"
    (tmp_path / ".alias").unlink()
    (tmp_path / "link.pdf").symlink_to(old)
    with pytest.raises(ValueError):
        sync_receipt(tmp_path, "finance", "check")
    (tmp_path / "link.pdf").unlink()
    manifest(tmp_path, [grant(paths[1])])
    await rt.refresh()
    assert [doc.file.path for doc in rt._docs.values()] == [paths[1]]
    sheet = await query(rt, "更新额度", filters={"sheet_name": "预算"})
    assert not sheet.evidence_items


@pytest.mark.asyncio
async def test_term_order_formula_and_identifier_rank_first(tmp_path: Path) -> None:
    publications = {
        "rule.txt": "费用核算 FIN-08 =D1*E2",
        "reordered.txt": "核算费用 FIN_08 =D1+E2",
    }
    for path, body in publications.items():
        (tmp_path / path).write_text(body)
    manifest(tmp_path, [grant(path) for path in publications])
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    for path, body in publications.items():
        for term in body.split():
            result = await query(runtime, term)
            assert result.evidence_items[0].file_name == path


@pytest.mark.asyncio
async def test_multi_domain_90_documents_and_90_concurrent_queries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    domains = ("finance", "sales", "legal", "logistics", "hr")
    cities = ("北京", "上海", "深圳", "重庆", "南京")
    topics = (
        "出差补贴",
        "报废审批",
        "差旅报销",
        "费用核算",
        "采购合同",
        "排班工时",
        "税务稽核",
        "车辆租赁",
        "设备维修",
        "安全巡检",
        "客户退款",
        "薪酬津贴",
        "知识产权",
        "运输保险",
        "节日福利",
        "仓库盘点",
        "离职交接",
        "采购限额",
    )
    formats = [
        fmt
        for fmt, n in zip(FORMATS, (20, 18, 18, 18, 16), strict=True)
        for _ in range(n)
    ]
    grants = []
    expected: dict[tuple[str, str, str], str] = {}
    for i, fmt in enumerate(formats):
        domain, city, topic = domains[i % 5], cities[i % 5], topics[i // 5]
        role = ("audit", "buyer")[i // 5 % 2]
        level = "CONFIDENTIAL" if i // 5 % 7 == 6 else "INTERNAL"
        name = f"{i:03}.{fmt}"
        (tmp_path / name).write_bytes(content(fmt, city + topic))
        grants.append(grant(name, domain, role, level))
        if level == "INTERNAL":
            expected[domain, role, topic] = name
    manifest(tmp_path, grants)
    runtime = LocalDirectoryMcpRuntime(tmp_path, config())
    await runtime.refresh()
    scan = Mock(wraps=runtime._scan)
    monkeypatch.setattr(runtime, "_scan", scan)
    keys = list(expected)

    async def check(key: tuple[str, str, str]) -> None:
        domain, role, topic = key
        result = await query(
            runtime, cities[domains.index(domain)] + topic, domain, role + "-user", role
        )
        assert result.status == "OK" and result.web_invoked is False
        assert expected[key] in [item.file_name for item in result.evidence_items]
        assert all(
            item.file_name
            in {
                path
                for (d, r, _), path in expected.items()
                if d == domain and role == r
            }
            for item in result.evidence_items
        )

    started = time.perf_counter()
    await asyncio.gather(*(check(keys[i % len(keys)]) for i in range(90)))
    burst_ms = (time.perf_counter() - started) * 1000
    assert scan.call_count == 1
    samples = []
    for key in keys[:10]:
        start = time.perf_counter()
        await check(key)
        samples.append((time.perf_counter() - start) * 1000)
    print(
        f"90 files, 90 concurrent queries, {len(keys)} distinct authorized targets; burst {burst_ms:.2f} ms; warm median {statistics.median(samples):.2f} ms"
    )
