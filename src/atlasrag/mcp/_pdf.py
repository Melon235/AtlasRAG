"""Bounded PDF object, page-tree and text readers. No active content is evaluated."""

from __future__ import annotations

import io
import re
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TypeAlias


class PdfFormatError(ValueError):
    pass


_MAX_STREAM = 8 << 20
_MAX_TOTAL = 16 << 20
_MAX_OBJECTS = 32768
_MAX_CODES = 65536
_MAX_PREDICTOR_WORK = 1 << 20
_MAX_MAPPED_GLYPH_BYTES = 1 << 20
_MAX_TOKENS = 300000
_SPACE = b"\0\t\n\f\r "
_SKIP = re.compile(rb"(?:[\x00\t\n\f\r ]+|%[^\r\n]*)+")
_WORD = re.compile(rb"[^\x00\t\n\f\r ()<>\[\]{}/%]+")
_REF = re.compile(rb"(\d{1,10})\s+(\d{1,5})\s+R\b")
_OBJ = re.compile(rb"(\d{1,10})\s+(\d{1,5})\s+obj\b")
_NUMBER = re.compile(rb"[+-]?(?:\d+\.\d*|\.\d+|\d+)")
_ENDSTREAM = re.compile(rb"(?:\r\n|[\r\n])endstream\b")


@dataclass(frozen=True)
class Ref:
    number: int
    generation: int


class Name(str):
    pass


Value: TypeAlias = (
    "Ref | Name | int | float | str | bytes | list[Value] | dict[str, Value]"
)


class Reader:
    def __init__(
        self, data: bytes, pos: int = 0, *, token_limit: int | None = None
    ) -> None:
        self.data = data
        self.pos = pos
        self.tokens = 0
        self.token_limit = _MAX_TOKENS if token_limit is None else token_limit

    def skip(self) -> None:
        skipped = _SKIP.match(self.data, self.pos)
        if skipped:
            self.pos = skipped.end()

    def value(self, depth: int = 0) -> Value:
        self.skip()
        self.tokens += 1
        if depth > 32 or self.tokens > self.token_limit:
            raise PdfFormatError("PDF structure exceeds limit")
        data, pos = self.data, self.pos
        if pos >= len(data):
            raise PdfFormatError("Missing PDF operand")
        if data.startswith(b"<<", pos):
            self.pos += 2
            mapping: dict[str, Value] = {}
            self.skip()
            while not data.startswith(b">>", self.pos):
                key = self.value(depth + 1)
                if not isinstance(key, Name) or key in mapping:
                    raise PdfFormatError("Invalid dictionary key")
                mapping[key] = self.value(depth + 1)
                self.skip()
            self.pos += 2
            return mapping
        ch = data[pos]
        self.pos += 1
        if ch == 91:
            items = []
            self.skip()
            while not data.startswith(b"]", self.pos):
                items.append(self.value(depth + 1))
                self.skip()
            self.pos += 1
            return items
        if ch == 40:
            return self.literal()
        if ch == 60:
            end = data.find(b">", self.pos)
            if end < 0:
                raise PdfFormatError("Unclosed hex string")
            hexes = data[self.pos : end].translate(None, _SPACE)
            self.pos = end + 1
            return bytes.fromhex((hexes + b"0" * (len(hexes) % 2)).decode("ascii"))
        if ch == 47:
            word = _WORD.match(data, self.pos)
            if not word:
                return Name("")
            self.pos = word.end()
            if word.end() - word.start() > 4096:
                raise PdfFormatError("PDF name exceeds limit")
            return Name(
                re.sub(
                    rb"#([a-fA-F0-9]{2})", lambda m: bytes([int(m[1], 16)]), word[0]
                ).decode("latin1")
            )
        ref = _REF.match(data, pos) if 48 <= ch <= 57 else None
        if ref:
            self.pos = ref.end()
            return Ref(int(ref[1]), int(ref[2]))
        word = _WORD.match(data, pos)
        if not word:
            raise PdfFormatError("Invalid PDF token")
        self.pos = word.end()
        raw = word[0]
        if _NUMBER.fullmatch(raw):
            if len(raw) > 64:
                raise PdfFormatError("Numeric operand exceeds PDF limit")
            return float(raw) if b"." in raw else int(raw)
        return raw.decode("latin1")

    def literal(self) -> bytes:
        result = bytearray()
        nesting = 1
        escapes = {110: 10, 114: 13, 116: 9, 98: 8, 102: 12}
        while self.pos < len(self.data):
            ch = self.data[self.pos]
            self.pos += 1
            if ch == 92:
                if self.pos >= len(self.data):
                    break
                ch = self.data[self.pos]
                self.pos += 1
                if ch in (10, 13):
                    if ch == 13 and self.data.startswith(b"\n", self.pos):
                        self.pos += 1
                    continue
                if 48 <= ch <= 55:
                    end = self.pos
                    while (
                        end < min(self.pos + 2, len(self.data))
                        and 48 <= self.data[end] <= 55
                    ):
                        end += 1
                    ch = int(self.data[self.pos - 1 : end], 8) & 255
                    self.pos = end
                else:
                    ch = escapes.get(ch, ch)
            elif ch == 40:
                nesting += 1
            elif ch == 41:
                nesting -= 1
                if not nesting:
                    return bytes(result)
            result.append(ch)
        raise PdfFormatError("Unclosed PDF literal")


def _dict(value: Value) -> dict[str, Value]:
    if not isinstance(value, dict):
        raise PdfFormatError("Expected PDF dictionary")
    return value


def _integer(value: Value | None) -> int:
    if not isinstance(value, int) or value < 0:
        raise PdfFormatError("Expected PDF unsigned integer")
    return value


def _inflate(raw: bytes, limit: int) -> bytes:
    inflater = zlib.decompressobj()
    output = bytearray()
    for pos in range(0, len(raw), 65536):
        output.extend(
            inflater.decompress(raw[pos : pos + 65536], limit - len(output) + 1)
        )
        if len(output) > limit or inflater.unconsumed_tail or inflater.unused_data:
            raise PdfFormatError("Invalid or oversized compressed stream")
    if not inflater.eof:
        raise PdfFormatError("Incomplete compressed stream")
    return bytes(output)


def _ascii85(raw: bytes, limit: int) -> bytes:
    data = raw.strip(_SPACE).removeprefix(b"<~")
    if not data.endswith(b"~>"):
        raise PdfFormatError("Incomplete ASCII85 stream")
    result = bytearray()
    value = digits = 0
    for char in memoryview(data)[:-2]:
        if char in _SPACE:
            continue
        if char == 122 and digits == 0:
            result.extend(bytes(4))
        elif 33 <= char <= 117:
            value = 85 * value + char - 33
            digits += 1
            if digits == 5:
                if value > 0xFFFFFFFF:
                    raise PdfFormatError("Invalid ASCII85 group")
                result.extend(value.to_bytes(4))
                value = digits = 0
        else:
            raise PdfFormatError("Invalid ASCII85 stream")
        if len(result) > limit:
            raise PdfFormatError("ASCII85 exceeds stream limit")
    if digits:
        used = digits - 1
        for _ in range(5 - digits):
            value = 85 * value + 84
        if not used or value > 0xFFFFFFFF or len(result) + used > limit:
            raise PdfFormatError("Invalid ASCII85 tail")
        result.extend(value.to_bytes(4)[:used])
    return bytes(result)


def _predictor(data: bytes, params: Value, budget: int) -> bytes:
    if params == "null":
        return data
    settings = _dict(params)
    predictor = _integer(settings.get("Predictor", 1))
    if predictor == 1:
        return data
    if len(data) > budget:
        raise PdfFormatError("PDF predictor work exceeds limit")
    columns = _integer(settings.get("Columns", 1))
    colors = _integer(settings.get("Colors", 1))
    if not (
        10 <= predictor <= 15
        and 1 <= columns <= 4096
        and 1 <= colors <= 4
        and settings.get("BitsPerComponent", 8) == 8
    ):
        raise PdfFormatError("Unsupported Flate predictor")
    width = colors * columns
    if len(data) % (width + 1):
        raise PdfFormatError("Incomplete PNG predictor row")
    output = bytearray()
    previous = bytearray(width)
    for start in range(0, len(data), width + 1):
        kind = data[start]
        row = bytearray(data[start + 1 : start + 1 + width])
        if kind > 4:
            raise PdfFormatError("Invalid PNG row filter")
        if kind:
            for i, value in enumerate(row):
                left = row[i - colors] if i >= colors else 0
                up = previous[i]
                if kind == 1:
                    base = left
                elif kind == 2:
                    base = up
                elif kind == 3:
                    base = (left + up) // 2
                else:
                    corner = previous[i - colors] if i >= colors else 0
                    estimate = left + up - corner
                    dl, du, dc = (
                        abs(estimate - left),
                        abs(estimate - up),
                        abs(estimate - corner),
                    )
                    base = left if dl <= du and dl <= dc else up if du <= dc else corner
                row[i] = (value + base) & 255
        output.extend(row)
        previous = row
    return bytes(output)


def _xref_table(raw: bytes, offset: int) -> Iterator[tuple[int, int, int, int]]:
    reader = Reader(raw, offset)
    if reader.value() != "xref":
        raise PdfFormatError("Invalid cross-reference offset")
    first = reader.value()
    total = 0
    while first != "trailer":
        start = _integer(first)
        count = _integer(reader.value())
        total += count
        if total > _MAX_OBJECTS + 1:
            raise PdfFormatError("Oversized cross-reference")
        for number in range(start, start + count):
            location = _integer(reader.value())
            generation = _integer(reader.value())
            tag = reader.value()
            if tag not in ("f", "n"):
                raise PdfFormatError("Invalid cross-reference entry")
            yield number, int(tag == "n"), location, generation
        first = reader.value()


def _xref_rows(
    info: dict[str, Value], data: bytes
) -> Iterator[tuple[int, int, int, int]]:
    widths = info.get("W")
    size = _integer(info.get("Size"))
    index = info.get("Index", [0, size])
    if (
        not isinstance(widths, list)
        or len(widths) != 3
        or not isinstance(index, list)
        or len(index) % 2
    ):
        raise PdfFormatError("Invalid cross-reference stream")
    fields = [_integer(w) for w in widths]
    if max(fields) > 8 or sum(fields) == 0:
        raise PdfFormatError("Invalid cross-reference widths")
    pos = 0
    total = 0
    for i in range(0, len(index), 2):
        start, count = _integer(index[i]), _integer(index[i + 1])
        total += count
        if (
            start + count > size
            or total > _MAX_OBJECTS + 1
            or pos + count * sum(fields) > len(data)
        ):
            raise PdfFormatError("Invalid cross-reference index")
        for number in range(start, start + count):
            values = []
            for width in fields:
                values.append(int.from_bytes(data[pos : pos + width]))
                pos += width
            yield number, values[0] if fields[0] else 1, values[1], values[2]
    if pos != len(data):
        raise PdfFormatError("Incorrect cross-reference length")


class Document:
    def __init__(self, raw: bytes) -> None:
        tail = re.search(
            rb"startxref\s+(\d{1,10})\s+%%EOF[\x00\t\n\f\r ]*\Z", raw[-2048:]
        )
        if not re.match(rb"%PDF-(?:1\.[4-9]|2\.\d)\b", raw) or not tail:
            raise PdfFormatError("Invalid PDF framing")
        xref_offset = int(tail[1])
        locations: dict[Ref, tuple[int, int, int]] = {}
        xref_stream: Ref | None = None
        self.objects: dict[Ref, Value] = {}
        self.streams: dict[Ref, bytes] = {}
        self.decoded: dict[Ref, bytes] = {}
        self.maps: dict[Ref, dict[bytes, str]] = {}
        self.remaining = _MAX_TOTAL
        self.work = _MAX_TOTAL
        self.predictor_budget = _MAX_PREDICTOR_WORK
        self.code_budget = _MAX_CODES
        self.glyph_budget = _MAX_MAPPED_GLYPH_BYTES
        reader = Reader(raw)
        trailers: list[dict[str, Value]] = []
        while reader.pos < len(raw):
            reader.skip()
            if reader.pos == len(raw):
                break
            obj = _OBJ.match(raw, reader.pos)
            if not obj:
                position = reader.pos
                token = reader.value()
                if token == "xref" and position != xref_offset:
                    raise PdfFormatError("Multiple PDF cross-references")
                if token == "trailer":
                    trailers.append(_dict(reader.value()))
                continue
            ref = Ref(int(obj[1]), int(obj[2]))
            if ref in self.objects or len(self.objects) >= _MAX_OBJECTS:
                raise PdfFormatError("Duplicate or excessive PDF objects")
            locations[ref] = (1, obj.start(), ref.generation)
            reader.pos = obj.end()
            value = reader.value()
            self.objects[ref] = value
            reader.skip()
            if raw.startswith(b"stream", reader.pos):
                attributes = _dict(value)
                marker = re.compile(rb"stream[ \t]*(?:\r\n|\n|\r)").match(
                    raw, reader.pos
                )
                if not marker:
                    raise PdfFormatError("Invalid PDF stream")
                start = marker.end()
                length = attributes.get("Length")
                if isinstance(length, int) and 0 <= length <= len(raw) - start:
                    end = start + length
                    reader.pos = end
                    if raw.startswith(b"\r", reader.pos):
                        reader.pos += 1
                    if raw.startswith(b"\n", reader.pos):
                        reader.pos += 1
                elif isinstance(length, Ref):
                    stop = _ENDSTREAM.search(raw, start)
                    if not stop:
                        raise PdfFormatError("Unterminated stream")
                    end, reader.pos = stop.start(), stop.end() - 9
                else:
                    raise PdfFormatError("Invalid PDF stream length")
                self.streams[ref] = raw[start:end]
                if reader.value() != "endstream":
                    raise PdfFormatError("Invalid PDF stream terminator")
                if attributes.get("Type") == "XRef":
                    if obj.start() != xref_offset:
                        raise PdfFormatError("Multiple PDF cross-references")
                    xref_stream = ref
                    trailers.append(attributes)
            if reader.value() != "endobj":
                raise PdfFormatError("Missing object terminator")
        if any("Encrypt" in d for d in trailers):
            raise PdfFormatError("Encrypted PDF")
        self.object_tokens_left = _MAX_TOKENS - reader.tokens
        for ref in self.streams:
            info = _dict(self.objects[ref])
            if info.get("Type") == "ObjStm":
                for index, key in enumerate(self.unpack(ref, info)):
                    locations[key] = (2, ref.number, index)
        for ref, data in self.streams.items():
            if self.resolve(_dict(self.objects[ref])["Length"]) != len(data):
                raise PdfFormatError("Incorrect indirect stream length")
        roots = [d["Root"] for d in trailers if "Root" in d]
        if len(roots) != 1 or len(trailers) != 1 or "Prev" in trailers[0]:
            raise PdfFormatError("Ambiguous PDF catalog")
        records = (
            _xref_rows(trailers[0], self.stream(xref_stream))
            if xref_stream
            else _xref_table(raw, xref_offset)
        )
        for number, kind, loc, index in records:
            if kind == 0:
                continue
            key = Ref(number, index if kind == 1 else 0)
            if locations.pop(key, None) != (kind, loc, index):
                raise PdfFormatError("Incorrect PDF cross-reference")
        if locations:
            raise PdfFormatError("Unindexed PDF objects")
        self.catalog = _dict(self.resolve(roots[0]))
        if self.catalog.get("Type") != "Catalog":
            raise PdfFormatError("Invalid PDF catalog")

    def resolve(self, value: Value) -> Value:
        return self.objects[value] if isinstance(value, Ref) else value

    def stream(self, ref: Value) -> bytes:
        if not isinstance(ref, Ref):
            raise PdfFormatError("Missing stream reference")
        if ref not in self.decoded:
            data = self.streams[ref]
            attributes = _dict(self.objects[ref])
            filters = attributes.get("Filter", [])
            chain = filters if isinstance(filters, list) else [filters]
            options = attributes.get("DecodeParms", ["null"] * len(chain))
            parameters = options if isinstance(options, list) else [options]
            if len(chain) > 2 or len(chain) != len(parameters):
                raise PdfFormatError("Unsupported PDF text stream encoding")
            for f, param in zip(chain, parameters, strict=True):
                if f in ("FlateDecode", "Fl"):
                    inflated = _inflate(data, min(self.remaining, _MAX_STREAM))
                    data = _predictor(inflated, param, self.predictor_budget)
                    if data is not inflated:
                        self.predictor_budget -= len(inflated)
                elif f in ("ASCII85Decode", "A85"):
                    data = _ascii85(data, min(self.remaining, _MAX_STREAM))
                else:
                    raise PdfFormatError("Unsupported PDF text stream filter")
                self.remaining -= len(data)
            if not chain:
                self.remaining -= len(data)
            if len(data) > _MAX_STREAM or self.remaining < 0:
                raise PdfFormatError("Decoded PDF exceeds budget")
            self.decoded[ref] = data
        data = self.decoded[ref]
        self.work -= 64 + len(data)
        if self.work < 0:
            raise PdfFormatError("PDF processing exceeds budget")
        return data

    def unpack(self, ref: Ref, info: dict[str, Value]) -> Iterator[Ref]:
        raw = self.stream(ref)
        first = _integer(info.get("First"))
        count = _integer(info.get("N"))
        if first > len(raw) or count > _MAX_OBJECTS - len(self.objects):
            raise PdfFormatError("Invalid object stream")
        header = raw[:first].split(None, 2 * count)
        if len(header) != 2 * count:
            raise PdfFormatError("Invalid object stream index")
        for i in range(count):
            key = Ref(int(header[2 * i]), 0)
            offset = int(header[2 * i + 1])
            end = int(header[2 * i + 3]) if i + 1 < count else len(raw) - first
            if not 0 <= offset < end <= len(raw) - first or key in self.objects:
                raise PdfFormatError("Invalid packed object")
            packed = Reader(
                raw[first + offset : first + end], token_limit=self.object_tokens_left
            )
            self.objects[key] = packed.value()
            self.object_tokens_left -= packed.tokens
            packed.skip()
            if packed.pos != len(packed.data):
                raise PdfFormatError("Trailing packed PDF data")
            yield key

    def cmap(self, font: Value) -> dict[bytes, str]:
        ref = _dict(self.resolve(font)).get("ToUnicode")
        if ref is None:
            return {}
        if not isinstance(ref, Ref):
            raise PdfFormatError("Invalid CMap reference")
        if ref not in self.maps:
            self.maps[ref] = _cmap(self.stream(ref), self.code_budget)
            self.code_budget -= len(self.maps[ref])
        return self.maps[ref]


def _cmap(data: bytes, budget: int) -> dict[bytes, str]:
    mapping: dict[bytes, str] = {}
    groups = re.compile(rb"\b(beginbfchar|beginbfrange)\b")
    pos = 0
    while group := groups.search(data, pos):
        closing = group[1].replace(b"begin", b"end", 1)
        end_pos = data.find(closing, group.end())
        if end_pos < 0:
            raise PdfFormatError("Unclosed CMap group")
        pos = end_pos + len(closing)
        r = Reader(data[group.end() : end_pos])
        r.skip()
        while r.pos < len(r.data):
            start = r.value()
            end = r.value() if group[1] == b"beginbfrange" else start
            dest = r.value()
            if (
                not isinstance(start, bytes)
                or not 1 <= len(start) <= 4
                or not isinstance(end, bytes)
                or len(end) != len(start)
            ):
                raise PdfFormatError("Invalid CMap source")
            lo = int.from_bytes(start)
            count = int.from_bytes(end) - lo + 1
            if not 1 <= count <= budget - len(mapping):
                raise PdfFormatError("CMap exceeds budget")
            if isinstance(dest, list) and len(dest) != count:
                raise PdfFormatError("Invalid CMap array")
            for i in range(count):
                if isinstance(dest, bytes) and 0 < len(dest) <= 32:
                    code = int.from_bytes(dest) + i
                    if code.bit_length() > 8 * len(dest):
                        raise PdfFormatError("Invalid CMap range")
                    out = code.to_bytes(len(dest))
                elif isinstance(dest, list) and isinstance(dest[i], bytes):
                    item = dest[i]
                    if not isinstance(item, bytes) or not 0 < len(item) <= 32:
                        raise PdfFormatError("Invalid CMap destination")
                    out = item
                else:
                    raise PdfFormatError("Invalid CMap destination")
                key = (lo + i).to_bytes(len(start))
                if key in mapping:
                    raise PdfFormatError("Duplicate CMap entry")
                mapping[key] = out.decode("utf-16-be")
            r.skip()
    if not mapping:
        raise PdfFormatError("Unsupported empty CMap")
    return mapping


def _decode(raw: bytes, cmap: dict[bytes, str], encoding: str) -> str:
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be")
    if not cmap:
        return raw.decode(encoding)
    pos = 0
    out = io.StringIO()
    while pos < len(raw):
        for width in (4, 3, 2, 1):
            key = raw[pos : pos + width]
            if len(key) == width and key in cmap:
                out.write(cmap[key])
                if out.tell() > _MAX_STREAM:
                    raise PdfFormatError("Decoded PDF string exceeds limit")
                pos += width
                break
        else:
            raise PdfFormatError("Unmapped PDF glyph")
    return out.getvalue()


def _lines(doc: Document, raw: bytes, resources: dict[str, Value]) -> list[str]:
    fonts = _dict(doc.resolve(resources.get("Font", {})))
    reader = Reader(raw)
    operands: list[Value] = []
    lines: list[str] = []
    pieces: list[str] = []
    active = False
    cmap: dict[bytes, str] = {}
    encoding = "cp1252"
    saved_fonts: list[tuple[dict[bytes, str], str]] = []
    position: tuple[float, float] | None = None
    new_text_object = False
    written = 0

    def newline() -> None:
        if pieces:
            line = "".join(pieces).strip()
            if line:
                lines.append(line)
            pieces.clear()

    reader.skip()
    while reader.pos < len(raw):
        op = reader.value()
        if type(op) is not str:
            operands.append(op)
            if len(operands) > 256:
                raise PdfFormatError("Excess PDF operands")
        else:
            if op == "BT":
                if active:
                    raise PdfFormatError("Nested text object")
                active = True
                new_text_object = True
            elif op == "ET":
                if not active:
                    raise PdfFormatError("Unexpected text terminator")
                active = False
            elif op == "BI":
                raise PdfFormatError("Unsupported inline image")
            elif op == "q":
                if len(saved_fonts) >= 64:
                    raise PdfFormatError("PDF graphics stack exceeds limit")
                saved_fonts.append((cmap, encoding))
            elif op == "Q":
                if not saved_fonts:
                    raise PdfFormatError("Unbalanced PDF graphics stack")
                cmap, encoding = saved_fonts.pop()
            elif op == "Tf":
                font = operands[-2]
                if not isinstance(font, Name):
                    raise PdfFormatError("Invalid PDF font selector")
                cmap = doc.cmap(fonts[font])
                info = _dict(doc.resolve(fonts[font]))
                font_encoding = info.get("Encoding")
                if isinstance(font_encoding, str) and re.search(
                    r"-(?:UCS2|UTF16)-[HV]$", font_encoding
                ):
                    encoding = "utf-16-be"
                elif font_encoding == "MacRomanEncoding":
                    encoding = "mac_roman"
                elif info.get("Subtype") == "Type0" and not cmap:
                    raise PdfFormatError("Unsupported CID font without Unicode mapping")
                else:
                    encoding = "cp1252"
            elif active and op in ("Td", "TD", "Tm", "T*"):
                if op == "T*":
                    newline()
                    position = None
                else:
                    if len(operands) != (6 if op == "Tm" else 2):
                        raise PdfFormatError("Invalid PDF text position")
                    dx, dy = operands[-2:]
                    if not isinstance(dx, (int, float)) or not isinstance(
                        dy, (int, float)
                    ):
                        raise PdfFormatError("Invalid PDF text coordinates")
                    absolute = new_text_object or position is None or op == "Tm"
                    x, y = (
                        (dx, dy)
                        if absolute or position is None
                        else (position[0] + dx, position[1] + dy)
                    )
                    if pieces and position and y == position[1] and x > position[0]:
                        pieces.append("  ")
                    else:
                        newline()
                    position = (x, y)
                new_text_object = False
            elif active and op in ("Tj", "TJ", "'", '"'):
                if new_text_object or op in ("'", '"'):
                    newline()
                    position = None
                new_text_object = False
                operand = operands[-1]
                parts = (
                    operand if op == "TJ" and isinstance(operand, list) else [operand]
                )
                for part in parts:
                    if isinstance(part, bytes):
                        if cmap and not part.startswith(b"\xfe\xff"):
                            doc.glyph_budget -= len(part)
                            if doc.glyph_budget < 0:
                                raise PdfFormatError(
                                    "PDF mapped glyph work exceeds limit"
                                )
                        segment = _decode(part, cmap, encoding)
                        written += len(segment)
                        if written > _MAX_STREAM:
                            raise PdfFormatError("PDF page text exceeds limit")
                        pieces.append(segment)
                    elif isinstance(part, (int, float)) and op == "TJ":
                        if part < -150:
                            pieces.append(" ")
                    else:
                        raise PdfFormatError("Invalid text operand")
            operands.clear()
        reader.skip()
    if active:
        raise PdfFormatError("Unclosed PDF text object")
    newline()
    return lines


def pdf_pages(raw: bytes) -> Iterator[list[str]]:
    doc = Document(raw)
    seen: set[Ref] = set()

    def walk(node: Value, fonts: Value, depth: int) -> Iterator[list[str]]:
        if not isinstance(node, Ref) or node in seen or depth > 48:
            raise PdfFormatError("Invalid PDF page tree")
        seen.add(node)
        obj = _dict(doc.resolve(node))
        if "Resources" in obj:
            fonts = _dict(doc.resolve(obj["Resources"])).get("Font", fonts)
        if obj.get("Type") == "Pages":
            kids = doc.resolve(obj["Kids"])
            if not isinstance(kids, list):
                raise PdfFormatError("Invalid page tree children")
            for kid in kids:
                yield from walk(kid, fonts, depth + 1)
        elif obj.get("Type") == "Page":
            content = obj.get("Contents", [])
            if isinstance(content, Ref) and isinstance(doc.resolve(content), list):
                content = doc.resolve(content)
            refs = content if isinstance(content, list) else [content]
            yield _lines(
                doc,
                b"\n".join(doc.stream(r) for r in refs),
                {"Font": fonts},
            )
        else:
            raise PdfFormatError("Invalid page type")

    yield from walk(doc.catalog["Pages"], {}, 0)
