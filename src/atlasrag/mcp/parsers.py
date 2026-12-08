"""Bounded offline parsers for local publications."""

from __future__ import annotations

import io
import re
import struct
import zipfile
import zlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal
from xml.etree import ElementTree as ET
from xml.parsers import expat

from atlasrag.domain.evidence import SourceAnchor
from atlasrag.domain.ingestion.elements import normalize_canonical_text
from atlasrag.mcp._pdf import pdf_pages
from atlasrag.providers.parsing.markdown import (
    _closes_fence,
    _heading,
    _opening_fence,
    _table_start,
)

_MAX_INPUT = 8 << 20
_MAX_MEMBER = 8 << 20
_MAX_UNPACKED = 16 << 20
_MAX_MEMBERS = 256
_MAX_TEXT = 16384
_MAX_ROWS = 64
_MAX_OUTPUT = 8 << 20
_MAX_BLOCKS = 8192
_MAX_EXPANDED_NAMES = 32 << 20


class LocalDocumentParseError(ValueError):
    """The supplied bytes cannot be published within the supported format limits."""


@dataclass(frozen=True, slots=True)
class ParsedBlock:
    evidence_type: Literal["TEXT_PARENT", "TABLE"]
    section_path: tuple[str, ...]
    text: str
    source_anchor: SourceAnchor | None


@dataclass(frozen=True, slots=True)
class ParsedLocalDocument:
    blocks: tuple[ParsedBlock, ...]
    parser_name: str


def _paragraph(text: str, section: tuple[str, ...]) -> Iterator[ParsedBlock]:
    text = text.strip()
    for i in range(0, len(text), _MAX_TEXT):
        yield ParsedBlock("TEXT_PARENT", section, text[i : i + _MAX_TEXT], None)


def _table(
    lines: Iterable[str], section: tuple[str, ...], anchor: SourceAnchor
) -> Iterator[ParsedBlock]:
    page: list[str] = []
    size = 0
    header = ""
    for line in lines:
        if not header:
            header = line
        if page and (size + len(line) + 1 > _MAX_TEXT or len(page) >= _MAX_ROWS):
            yield ParsedBlock("TABLE", section, "\n".join(page), anchor)
            page = [header]
            size = len(header)
        size += len(line) + bool(page)
        if size > _MAX_TEXT:
            raise LocalDocumentParseError("Table row exceeds evidence limit")
        page.append(line)
    if page:
        yield ParsedBlock("TABLE", section, "\n".join(page), anchor)


def _section(stack: list[tuple[int, str]], level: int, title: str) -> tuple[str, ...]:
    while stack and stack[-1][0] >= level:
        stack.pop()
    if len(title) > 1024:
        raise LocalDocumentParseError("Section title exceeds limit")
    stack.append((level, title))
    return tuple(t for _, t in stack)


def _plain(raw: bytes, markdown: bool) -> Iterator[ParsedBlock]:
    lines = normalize_canonical_text(raw.decode("utf-8-sig")).split("\n")
    stack: list[tuple[int, str]] = []
    section: tuple[str, ...] = ()
    i = 0
    paragraph: list[str] = []
    while i < len(lines):
        line = lines[i]
        heading = _heading(line)
        if (
            not markdown
            and not heading
            and re.fullmatch(
                r"第[一二三四五六七八九十百零\d]+[章节篇]\s*.{1,100}", line
            )
        ):
            heading = (1 if "章" in line[:8] else 2, line.strip())
        fence = _opening_fence(line) if markdown else None
        table = markdown and _table_start(lines, i)
        if heading or fence or table or not line.strip():
            yield from _paragraph("\n".join(paragraph), section)
            paragraph.clear()
        if heading:
            section = _section(stack, *heading)
            paragraph.append(heading[1])
        elif fence:
            start = i
            i += 1
            while i < len(lines) and not _closes_fence(lines[i], fence):
                i += 1
            if i == len(lines):
                raise LocalDocumentParseError("Unclosed code fence")
            yield from _paragraph("\n".join(lines[start : i + 1]), section)
        elif table:
            start = i
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                i += 1
            yield from _table(
                lines[start:i],
                section,
                SourceAnchor(heading=section[-1] if section else line.strip()),
            )
            continue
        elif line.strip():
            paragraph.append(line)
        i += 1
    yield from _paragraph("\n".join(paragraph), section)


def _check_expanded_names(source: str) -> None:
    # Inspect unexpanded names before ElementTree allocates namespace-qualified keys.
    parser = expat.ParserCreate(intern=None)
    uri_lengths: dict[str, int] = {}
    remaining = _MAX_EXPANDED_NAMES
    nodes = depth = 0

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal remaining, nodes, depth
        nodes += 1
        depth += 1
        if nodes > 150000 or depth > 64:
            raise LocalDocumentParseError("XML structure exceeds limit")
        for key, value in attrs.items():
            if key == "xmlns" or key.startswith("xmlns:"):
                prefix = key.partition(":")[2]
                uri_lengths[prefix] = max(uri_lengths.get(prefix, 0), len(value))
        prefix, separator, _ = tag.partition(":")
        remaining -= uri_lengths.get(prefix if separator else "", 0)
        for key in attrs:
            prefix, separator, _ = key.partition(":")
            if separator:
                remaining -= uri_lengths.get(prefix, 0)
        if remaining < 0:
            raise LocalDocumentParseError("XML expanded names exceed limit")

    def end(tag: str) -> None:
        nonlocal depth
        depth -= 1

    parser.EndElementHandler = end
    parser.StartElementHandler = start
    parser.Parse(source, True)


def _xml(parts: dict[str, bytes], name: str) -> ET.Element:
    raw = parts[name]
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        source = raw.decode("utf-16")
    elif raw.startswith(b"<\0"):
        source = raw.decode("utf-16-le")
    elif raw.startswith(b"\0<"):
        source = raw.decode("utf-16-be")
    else:
        source = raw.decode("utf-8-sig")
    if "\0" in source or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", source, re.I):
        raise LocalDocumentParseError("XML declarations prohibited")
    _check_expanded_names(source)
    return ET.fromstring(source)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_P = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def _word_text(element: ET.Element) -> str:
    return "".join(n.text or "" for n in element.iter(_W + "t")).strip()


def _pipe(cells: Iterable[str]) -> str:
    return (
        "| "
        + " | ".join(cell.replace("|", r"\|").replace("\n", " ") for cell in cells)
        + " |"
    )


def _word_blocks(node: ET.Element) -> Iterator[ET.Element]:
    for child in node:
        if child.tag in {_W + "p", _W + "tbl"}:
            yield child
        elif child.tag in {_W + "sdt", _W + "sdtContent", _W + "ins", _W + "customXml"}:
            yield from _word_blocks(child)


def _word_table(node: ET.Element, section: tuple[str, ...]) -> Iterator[ParsedBlock]:
    rows = []
    nested = []
    for row in node.findall(_W + "tr"):
        cells = []
        for cell in row.findall(_W + "tc"):
            paragraphs = []
            for child in _word_blocks(cell):
                if child.tag == _W + "tbl":
                    nested.append(child)
                else:
                    paragraphs.append(_word_text(child))
            cells.append(" ".join(paragraphs).strip())
        rows.append(cells)
    header = next((cell for row in rows for cell in row if cell), None)
    if header is not None:
        yield from _table(
            map(_pipe, rows),
            section,
            SourceAnchor(heading=section[-1] if section else header),
        )
    for table in nested:
        yield from _word_table(table, section)


def _docx(archive: dict[str, bytes]) -> Iterator[ParsedBlock]:
    body = _xml(archive, "word/document.xml").find(_W + "body")
    if body is None:
        raise LocalDocumentParseError("Missing Word document body")
    stack: list[tuple[int, str]] = []
    section: tuple[str, ...] = ()
    paragraphs: list[str] = []
    style_names: dict[str, str] = {}
    if "word/styles.xml" in archive:
        for word_style in _xml(archive, "word/styles.xml").findall(_W + "style"):
            name = word_style.find(_W + "name")
            if name is not None:
                style_names[word_style.get(_W + "styleId", "")] = name.get(
                    _W + "val", ""
                )
    for node in _word_blocks(body):
        if node.tag == _W + "p":
            text = _word_text(node)
            if not text:
                continue
            style = node.find(f"{_W}pPr/{_W}pStyle")
            style_id = style.get(_W + "val", "") if style is not None else ""
            style_name = style_names.get(style_id, style_id)
            heading = re.fullmatch(r"(?:heading|标题)\s*([1-9])?", style_name, re.I)
            if heading or style_name.casefold() == "title":
                yield from _paragraph("\n".join(paragraphs), section)
                paragraphs.clear()
                level = int(heading[1] or 1) if heading else 0
                section = _section(stack, level, text)
            paragraphs.append(text)
        elif node.tag == _W + "tbl":
            yield from _paragraph("\n".join(paragraphs), section)
            paragraphs.clear()
            yield from _word_table(node, section)
    yield from _paragraph("\n".join(paragraphs), section)


def _column(n: int) -> str:
    name = ""
    while n:
        n, remainder = divmod(n - 1, 26)
        name = chr(65 + remainder) + name
    return name


@dataclass
class _SharedStrings:
    values: list[str]
    remaining: int

    def lookup(self, index: int) -> str:
        if not 0 <= index < len(self.values):
            raise LocalDocumentParseError("Invalid shared string index")
        value = self.values[index]
        self.remaining -= len(value)
        if self.remaining < 0:
            raise LocalDocumentParseError("Expanded workbook strings exceed limit")
        return value


def _sheet(
    sheet: ET.Element, name: str, strings: _SharedStrings
) -> Iterator[ParsedBlock]:
    rows: list[tuple[int, dict[int, str]]] = []
    width = 0
    last = 0
    size = 0
    for row in sheet.iter(_S + "row"):
        number = int(row.get("r", str(last + 1)))
        if not last < number <= 1048576:
            raise LocalDocumentParseError("Invalid worksheet row")
        last = number
        cells: dict[int, str] = {}
        col = 0
        for cell in row.findall(_S + "c"):
            address = re.fullmatch(
                r"([A-Z]{1,3})([1-9]\d{0,6})",
                cell.get("r", _column(col + 1) + str(number)),
            )
            if not address or int(address[2]) != number:
                raise LocalDocumentParseError("Invalid cell address")
            position = 0
            for ch in address[1]:
                position = position * 26 + ord(ch) - 64
            if not col < position <= 16384:
                raise LocalDocumentParseError("Invalid worksheet column")
            col = position
            value = cell.findtext(_S + "v", "")
            kind = cell.get("t", "n")
            if kind == "s":
                value = strings.lookup(int(value))
            elif kind == "inlineStr":
                value = "".join(t.text or "" for t in cell.iter(_S + "t"))
            elif kind == "b":
                if value not in {"0", "1"}:
                    raise LocalDocumentParseError("Invalid boolean value")
                value = "TRUE" if value == "1" else "FALSE"
            formula = cell.findtext(_S + "f")
            if formula:
                value = f"={formula}" + (f" → {value}" if value else "")
            size += len(value)
            if size > _MAX_OUTPUT:
                raise LocalDocumentParseError("Expanded worksheet exceeds limit")
            if value.strip():
                cells[col] = value
                width = max(width, col)
        if cells:
            rows.append((number, cells))
    if not rows:
        return
    left = min(min(c) for _, c in rows)

    def render(cells: dict[int, str]) -> str:
        if (width - left + 1) * 3 > _MAX_TEXT:
            raise LocalDocumentParseError("Worksheet width exceeds evidence limit")
        return _pipe(cells.get(i, "") for i in range(left, width + 1))

    header = render(rows[0][1])
    lines = [header]
    used = len(header)
    start = end = rows[0][0]
    if used > _MAX_TEXT:
        raise LocalDocumentParseError("Worksheet header exceeds evidence limit")

    def block() -> ParsedBlock:
        anchor = SourceAnchor(
            sheet_name=name, cell_range=f"{_column(left)}{start}:{_column(width)}{end}"
        )
        return ParsedBlock("TABLE", (name,), "\n".join(lines), anchor)

    for number, cells in rows[1:]:
        line = render(cells)
        if used + 1 + len(line) > _MAX_TEXT or len(lines) >= _MAX_ROWS:
            yield block()
            lines = [header]
            used = len(header)
            start = number
        used += len(line) + 1
        if used > _MAX_TEXT:
            raise LocalDocumentParseError("Worksheet row exceeds evidence limit")
        lines.append(line)
        end = number
    yield block()


def _xlsx(archive: dict[str, bytes]) -> Iterator[ParsedBlock]:
    workbook = _xml(archive, "xl/workbook.xml")
    rels = _xml(archive, "xl/_rels/workbook.xml.rels")
    targets = {r.attrib["Id"]: r for r in rels.findall(_P + "Relationship")}
    strings = []
    if "xl/sharedStrings.xml" in archive:
        for si in _xml(archive, "xl/sharedStrings.xml").findall(_S + "si"):
            strings.append("".join(t.text or "" for t in si.iter(_S + "t")))
    seen: set[str] = set()
    shared = _SharedStrings(strings, _MAX_OUTPUT)
    for sheet in workbook.findall(f"{_S}sheets/{_S}sheet"):
        rel = targets[sheet.attrib[_R + "id"]]
        if not rel.get("Type", "").endswith("/worksheet"):
            continue
        target = rel.attrib["Target"]
        part = target[1:] if target.startswith("/") else "xl/" + target
        if (
            rel.get("TargetMode", "Internal") != "Internal"
            or not re.fullmatch(r"xl/worksheets/[^/\\:]+\.xml", part)
            or part in seen
        ):
            raise LocalDocumentParseError("Invalid worksheet relationship")
        seen.add(part)
        yield from _sheet(_xml(archive, part), sheet.attrib["name"], shared)


def _check_directory(raw: bytes) -> None:
    # Bound central-directory allocation before ZipFile constructs member objects.
    end = raw.rfind(b"PK\x05\x06", max(0, len(raw) - 65557))
    if end < 0 or end + 22 > len(raw):
        raise LocalDocumentParseError("Missing ZIP directory")
    disk, central_disk, on_disk, count, size, start, comment = struct.unpack_from(
        "<4H2IH", raw, end + 4
    )
    if (
        disk
        or central_disk
        or count != on_disk
        or count > _MAX_MEMBERS
        or start + size != end
        or end + 22 + comment != len(raw)
    ):
        raise LocalDocumentParseError("Invalid or oversized ZIP directory")
    if end >= 20 and raw.startswith(b"PK\x06\x07", end - 20):
        raise LocalDocumentParseError("Alternate ZIP64 directory prohibited")
    pos = start
    for _ in range(count):
        if pos + 46 > end or not raw.startswith(b"PK\x01\x02", pos):
            raise LocalDocumentParseError("Invalid ZIP directory member")
        fields = struct.unpack_from("<3H", raw, pos + 28)
        pos += 46 + sum(fields)
    if pos != end:
        raise LocalDocumentParseError("Incorrect ZIP directory length")


def _member(raw: bytes, info: zipfile.ZipInfo) -> bytes:
    flags, method = struct.unpack_from("<HH", raw, info.header_offset + 6)
    if flags != info.flag_bits or method != info.compress_type:
        raise LocalDocumentParseError("Inconsistent ZIP member header")
    name_size, extra = struct.unpack_from("<HH", raw, info.header_offset + 26)
    start = info.header_offset + 30 + name_size + extra
    data = raw[start : start + info.compress_size]
    if info.compress_type == zipfile.ZIP_DEFLATED:
        decoder = zlib.decompressobj(-zlib.MAX_WBITS)
        data = decoder.decompress(data, info.file_size + 1)
        if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
            raise LocalDocumentParseError("Incomplete or oversized ZIP stream")
    if len(data) != info.file_size or zlib.crc32(data) != info.CRC:
        raise LocalDocumentParseError("Incorrect ZIP member size or checksum")
    return data


def _office(raw: bytes, word: bool) -> Iterator[ParsedBlock]:
    _check_directory(raw)
    parts: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if (
            len(entries) > _MAX_MEMBERS
            or sum(i.file_size for i in entries) > _MAX_UNPACKED
        ):
            raise LocalDocumentParseError("Office package exceeds limit")
        names: set[str] = set()
        for info in entries:
            path = info.orig_filename.rstrip("/")
            if (
                info.file_size > _MAX_MEMBER
                or info.flag_bits & 1
                or info.compress_type not in {zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED}
                or not path
                or any(p in {"", ".", ".."} for p in path.split("/"))
                or re.search(r"[:\\\x00]", path)
                or path in names
            ):
                raise LocalDocumentParseError("Unsafe Office package member")
            names.add(path)
            with archive.open(info):
                # ZipFile checks the local filename, encryption and overlapping members.
                data = _member(raw, info)
                if path.endswith((".xml", ".rels")):
                    parts[path] = data
    yield from (_docx(parts) if word else _xlsx(parts))


def pdf_table_cells(line: str) -> list[str]:
    # Strip whitespace adjacent to an actual pipe before splitting aligned columns.
    # Scanning for a pipe from every whitespace position takes quadratic time.
    parts = line.strip().strip("|").split("|", _MAX_TEXT)
    if len(parts) > _MAX_TEXT:
        raise LocalDocumentParseError("Table row exceeds evidence limit")
    cells: list[str] = []
    for index, part in enumerate(parts):
        if index:
            part = part.lstrip()
        if index < len(parts) - 1:
            part = part.rstrip()
        remaining = _MAX_TEXT - len(cells)
        if remaining == 0:
            raise LocalDocumentParseError("Table row exceeds evidence limit")
        cells.extend(re.split(r"\t+| {2,}", part, maxsplit=remaining))
        if len(cells) > _MAX_TEXT:
            raise LocalDocumentParseError("Table row exceeds evidence limit")
    return cells


def _pdf(raw: bytes) -> Iterator[ParsedBlock]:
    for number, lines in enumerate(pdf_pages(raw), 1):
        i = 0
        paragraph: list[str] = []
        while i < len(lines):
            columns = pdf_table_cells(lines[i])
            if len(columns) > 1:
                j = i + 1
                while j < len(lines) and len(pdf_table_cells(lines[j])) == len(columns):
                    j += 1
                if j - i >= 2:
                    yield from _paragraph("\n".join(paragraph), ())
                    paragraph.clear()
                    yield from _table(lines[i:j], (), SourceAnchor(page_number=number))
                    i = j
                    continue
            paragraph.append(lines[i])
            i += 1
        yield from _paragraph("\n".join(paragraph), ())


def parse_local_document(relative_path: str, raw_bytes: bytes) -> ParsedLocalDocument:
    suffix = PurePosixPath(relative_path).suffix.lower()
    if not raw_bytes or len(raw_bytes) > _MAX_INPUT:
        raise LocalDocumentParseError("Invalid source size")
    try:
        if suffix in {".md", ".txt"}:
            blocks = _plain(raw_bytes, suffix == ".md")
        elif suffix in {".docx", ".xlsx"}:
            blocks = _office(raw_bytes, suffix == ".docx")
        elif suffix == ".pdf":
            blocks = _pdf(raw_bytes)
        else:
            raise LocalDocumentParseError("Unsupported document format")
        output: list[ParsedBlock] = []
        size = 0
        for block in blocks:
            size += len(block.text) + sum(map(len, block.section_path))
            if len(output) >= _MAX_BLOCKS or size > _MAX_OUTPUT:
                raise LocalDocumentParseError("Parsed document exceeds limit")
            output.append(block)
        if not output:
            raise LocalDocumentParseError("Document contains no extractable evidence")
        return ParsedLocalDocument(tuple(output), "directory-" + suffix[1:])
    except LocalDocumentParseError:
        raise
    except (
        ValueError,
        OverflowError,
        ET.ParseError,
        expat.ExpatError,
        struct.error,
        zipfile.BadZipFile,
        zlib.error,
        LookupError,
        NotImplementedError,
        EOFError,
    ) as exc:
        raise LocalDocumentParseError("Invalid local document") from exc
