"""Which bytes of a picture file are only coded picture data, for the secret scan (#1022, ORCH-3210).

The secret scan reads a picture's bytes as text. Coded picture data is close to random, so the loose label
rules (a short secret-looking name, `=` or `:`, a value) match by chance in many screenshots. label_view()
gives the bytes the label rules read: the file with each proven run of picture data replaced by a separator.
Every other byte (headers, Exif, XMP, comments, ICC profiles, unknown parts) is still read with every rule,
and the token patterns and the stored-key check read the whole file (secretscan.passes). The format is found
from the bytes, never from the file name. Anything odd gives no proof (None): every byte is read with every
rule, as before.

- PNG (pngpixels) and JPEG (jpegpixels): every code is decoded, the block or pixel count must come out right.
- GIF: each picture's LZW codes are decoded; the pixel count must match its size and the data end with its
  end code.
- WebP (VP8, VP8L, compressed alpha) and HEIC/AVIF (HEVC or AV1 picture items): these are coded with an
  arithmetic coder, for which every byte sequence is valid data, so the proof is the file structure: the
  RIFF or box walk must cover the file exactly, the frame headers must be right, and for HEIC/AVIF only the
  bytes of the coded picture units (NAL units or OBUs) that the item table points at count.

In every proven run, text stays text: a run of TEXT_RUN or more characters of plain text (ASCII or UTF-16)
is kept for the label rules, as for any other bytes that are not text (secretscan._text_lines). Text placed
into the picture data on purpose is always such a run. Accepted gap (as for an encoding like base64): a
secret written in the coded form itself."""

from __future__ import annotations

import re

from orch import jpegpixels, pngpixels

TEXT_RUN = 12  # as secretscan.TEXT_RUN: never longer than for other bytes that are not text
SEP = pngpixels.SEP
EDGE = pngpixels.EDGE
MAX_PARTS = 10000  # a bounded walk: more blocks, chunks or boxes than this = no proof
_TEXT = rb"[\t\n\r\x20-\x7e]"
_TEXT_RUNS = re.compile(
    rb"%s{%d,}|(?:%s\x00){%d,}|(?:\x00%s){%d,}" % (_TEXT, TEXT_RUN, _TEXT, TEXT_RUN, _TEXT, TEXT_RUN)
)
GIF = (b"GIF87a", b"GIF89a")
_HEIF_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1", b"avif", b"avis"}


class _Bad(Exception):
    pass


def label_view(data: bytes) -> bytes | None:
    """What the label rules read for a picture whose coded data is proven; None = no proof (or no picture)."""
    if data.startswith(pngpixels.MAGIC):
        return pngpixels.label_view(data)
    try:
        if data.startswith(jpegpixels.MAGIC):
            spans = jpegpixels.pixel_spans(data)
        elif data.startswith(GIF):
            spans = _gif(data)
        elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            spans = _webp(data)
        elif data[4:8] == b"ftyp":
            spans = _heif(data)
        else:
            return None
    except (_Bad, IndexError, ValueError, KeyError):
        return None
    spans = [(a + EDGE, z - EDGE) for a, z in spans if z - a > 2 * EDGE]
    if not spans:
        return None
    parts, last = [], 0
    for a, z in spans:
        parts.append(data[last:a])
        for m in _TEXT_RUNS.finditer(data, a, z):  # text inside a run stays text
            parts += [SEP, m.group(), SEP]
        parts.append(SEP)
        last = z
    parts.append(data[last:])
    return b"".join(parts)


# --- GIF ---


def _blocks(data: bytes, pos: int) -> tuple[int, bytes]:
    """The sub-blocks from `pos`: (byte after the terminator, the joined bytes)."""
    out = []
    for _ in range(1 << 20):
        n = data[pos]
        if n == 0:
            return pos + 1, b"".join(out)
        piece = data[pos + 1 : pos + 1 + n]
        if len(piece) != n:
            raise _Bad("eof")
        out.append(piece)
        pos += 1 + n
    raise _Bad("too many blocks")


def _lzw(s: bytes, min_size: int) -> int:
    """Walk an LZW stream: how many pixels it decodes to. Raises _Bad on a code that is not defined yet, a
    missing end code, or bytes left after it."""
    clear, end = 1 << min_size, (1 << min_size) + 1
    size, nxt, prev = min_size + 1, end + 1, -1
    lens = [1] * clear + [0] * (4096 - clear)
    b = n = pos = out = 0
    L = len(s)
    while True:
        while n < size:
            if pos >= L:
                raise _Bad("no end code")
            b |= s[pos] << n
            pos += 1
            n += 8
        code = b & ((1 << size) - 1)
        b >>= size
        n -= size
        if code == clear:
            size, nxt, prev = min_size + 1, end + 1, -1
            continue
        if code == end:
            if L - pos > 0:
                raise _Bad("bytes after the end code")
            return out
        if prev < 0:
            if code > clear:
                raise _Bad("first code")
            out += 1
        else:
            if code < nxt and (code < clear or lens[code]):
                got = lens[code]
            elif code == nxt and nxt < 4096:
                got = lens[prev] + 1
            else:
                raise _Bad("code")
            if nxt < 4096:
                lens[nxt] = lens[prev] + 1
                nxt += 1
                if nxt == 1 << size and size < 12:
                    size += 1
            out += got
        prev = code


def _gif(data: bytes) -> list[tuple[int, int]]:
    flags = data[10]
    pos = 13 + (3 << ((flags & 7) + 1) if flags & 0x80 else 0)
    spans = []
    for _ in range(MAX_PARTS):
        kind = data[pos]
        if kind == 0x3B:
            if pos + 1 != len(data):
                raise _Bad("bytes after the end")
            return spans
        if kind == 0x21:
            pos, _ = _blocks(data, pos + 2)
        elif kind == 0x2C:
            w, h = (
                int.from_bytes(data[pos + 5 : pos + 7], "little"),
                int.from_bytes(data[pos + 7 : pos + 9], "little"),
            )
            f = data[pos + 9]
            pos += 10 + (3 << ((f & 7) + 1) if f & 0x80 else 0)
            min_size = data[pos]
            if not 2 <= min_size <= 8 or not w or not h:
                raise _Bad("image")
            start = pos + 1
            pos, stream = _blocks(data, start)
            if _lzw(stream, min_size) != w * h:
                raise _Bad("pixel count")
            spans.append((start, pos - 1))
        else:
            raise _Bad("block")
    raise _Bad("too many blocks")


# --- WebP ---


def _riff(data: bytes, pos: int, end: int, spans: list[tuple[int, int]]) -> None:
    for _ in range(MAX_PARTS):
        if pos == end:
            return
        kind, size = data[pos : pos + 4], int.from_bytes(data[pos + 4 : pos + 8], "little")
        body, nxt = pos + 8, pos + 8 + size + (size & 1)
        if pos + 8 > end or nxt > end:
            raise _Bad("chunk")
        if kind == b"VP8 ":
            tag = int.from_bytes(data[body : body + 3], "little")
            first = tag >> 5
            if (
                tag & 1
                or (tag >> 1) & 7 > 3
                or not tag & 0x10
                or data[body + 3 : body + 6] != b"\x9d\x01\x2a"
            ):
                raise _Bad("VP8 header")
            if 10 + first > size or not data[body + 6 : body + 10].strip(b"\0"):
                raise _Bad("VP8 sizes")
            spans.append((body + 10, body + size))
        elif kind == b"VP8L":
            if size < 6 or data[body] != 0x2F or data[body + 4] >> 5:
                raise _Bad("VP8L header")
            spans.append((body + 5, body + size))
        elif kind == b"ALPH":
            if size >= 2 and data[body] & 3 == 1 and not data[body] >> 6:  # lossless-compressed alpha
                spans.append((body + 1, body + size))
        elif kind == b"ANMF":
            if size < 16:
                raise _Bad("frame")
            _riff(data, body + 16, body + size, spans)
        pos = nxt
    raise _Bad("too many chunks")


def _webp(data: bytes) -> list[tuple[int, int]]:
    if int.from_bytes(data[4:8], "little") + 8 != len(data):
        raise _Bad("RIFF size")
    spans: list[tuple[int, int]] = []
    _riff(data, 12, len(data), spans)
    return spans


# --- HEIC / AVIF ---


def _boxes(data: bytes, pos: int, end: int):
    """(type, body start, box end) of each box from `pos` to exactly `end`."""
    for _ in range(MAX_PARTS):
        if pos == end:
            return
        size, kind, head = int.from_bytes(data[pos : pos + 4], "big"), data[pos + 4 : pos + 8], 8
        if size == 1:
            size, head = int.from_bytes(data[pos + 8 : pos + 16], "big"), 16
        elif size == 0:
            size = end - pos
        if size < head or pos + size > end:
            raise _Bad("box")
        yield kind, pos + head, pos + size
        pos += size
    raise _Bad("too many boxes")


def _child(data: bytes, a: int, z: int, kind: bytes) -> tuple[int, int]:
    found = [(b, e) for k, b, e in _boxes(data, a, z) if k == kind]
    if len(found) != 1:
        raise _Bad(f"{kind!r} box")
    return found[0]


def _items(data: bytes, a: int, z: int) -> dict[int, bytes]:
    """iinf: item ID -> item type."""
    version = data[a]
    p = a + 4 + (2 if version == 0 else 4)
    types = {}
    for kind, b, _e in _boxes(data, p, z):
        if kind != b"infe" or data[b] < 2:
            raise _Bad("infe")
        ver, q = data[b], b + 4
        n = 2 if ver == 2 else 4
        item, q = int.from_bytes(data[q : q + n], "big"), q + n + 2
        types[item] = data[q : q + 4]
    return types


def _locations(data: bytes, a: int, z: int) -> dict[int, list[tuple[int, int]]]:
    """iloc: item ID -> [(file offset, length)]; only data in the file itself (construction method 0)."""
    version = data[a]
    if version > 2:
        raise _Bad("iloc version")
    p = a + 4
    off_n, len_n, base_n = data[p] >> 4, data[p] & 15, data[p + 1] >> 4
    idx_n = data[p + 1] & 15 if version else 0
    p += 2
    count_n = 4 if version == 2 else 2
    count, p = int.from_bytes(data[p : p + count_n], "big"), p + count_n
    if count > MAX_PARTS:
        raise _Bad("iloc count")
    out = {}
    total = 0  # extents over all items

    def num(n: int) -> int:
        nonlocal p
        v = int.from_bytes(data[p : p + n], "big") if n else 0
        p += n
        return v

    for _ in range(count):
        if p > z:
            raise _Bad("iloc")
        item = num(count_n)
        method = num(2) & 15 if version else 0
        num(2)  # data reference index
        base = num(base_n)
        extents = []
        for _ in range(num(2)):
            total += 1
            if p > z or total > MAX_PARTS:
                raise _Bad("iloc")  # bounded work, whatever the counts and field sizes say
            num(idx_n)
            off, size = num(off_n), num(len_n)
            extents.append((base + off, size))
        if method == 0:
            out[item] = extents
    if p > z:
        raise _Bad("iloc")
    return out


def _units(data: bytes, a: int, z: int, hevc: bool, spans: list[tuple[int, int]]) -> None:
    """The coded units in one extent [a, z): 4-byte-length NAL units (HEVC) or sized OBUs (AV1), exactly."""
    for _ in range(1 << 20):
        if a == z:
            return
        if hevc:
            n = int.from_bytes(data[a : a + 4], "big")
            body, nxt = a + 4, a + 4 + n
            if n < 3 or nxt > z or data[body] & 0x80:
                raise _Bad("NAL unit")
            unit = data[body + 2 : nxt]
            if b"\0\0\0" in unit or b"\0\0\1" in unit or b"\0\0\2" in unit:
                raise _Bad("NAL bytes")
            if (data[body] >> 1) & 63 < 32:  # a coded slice
                spans.append((body + 2, nxt))
        else:
            h = data[a]
            if h & 0x80 or not h & 2:
                raise _Bad("OBU header")
            p, size, shift = a + 1 + ((h >> 2) & 1), 0, 0
            for _ in range(8):
                byte = data[p]
                p += 1
                size |= (byte & 0x7F) << shift
                shift += 7
                if not byte & 0x80:
                    break
            else:
                raise _Bad("OBU size")
            nxt = p + size
            if nxt > z:
                raise _Bad("OBU size")
            if (h >> 3) & 15 in (4, 6):  # a tile group or a frame
                spans.append((p, nxt))
        a = nxt
    raise _Bad("too many units")


def _heif(data: bytes) -> list[tuple[int, int]]:
    top = list(_boxes(data, 0, len(data)))
    kind, b, e = top[0]
    brands = {data[i : i + 4] for i in range(b, e, 4) if i != b + 4}
    if kind != b"ftyp" or not brands & _HEIF_BRANDS:
        raise _Bad("ftyp")
    metas = [(b, e) for k, b, e in top if k == b"meta"]
    mdats = [(b, e) for k, b, e in top if k == b"mdat"]
    if len(metas) != 1 or not mdats:
        raise _Bad("boxes")
    ma, mz = metas[0]
    types = _items(data, *_child(data, ma + 4, mz, b"iinf"))
    places = _locations(data, *_child(data, ma + 4, mz, b"iloc"))
    spans: list[tuple[int, int]] = []
    for item, kind in types.items():
        if kind not in (b"hvc1", b"av01"):
            continue
        for off, size in places.get(item, []):
            if not size or not any(a <= off and off + size <= z for a, z in mdats):
                raise _Bad("extent")
            _units(data, off, off + size, kind == b"hvc1", spans)
    return sorted(spans)
