"""Which bytes of a JPEG are only Huffman-coded picture data (ORCH-3210, like pngpixels for PNG).

The secret scan reads a picture's bytes as text. A JPEG's coded picture data is close to random, so the loose
label rules (a short secret-looking name, `=` or `:`, a value) match by chance in about one of six large
screenshots. This module proves which bytes are entropy-coded scan data and nothing else, so the scan can keep
the label rules away from them; every other byte (markers, Exif, XMP, comments, tables, a thumbnail) is still
scanned with every rule, and the token patterns and the stored-key check read the whole file.

The proof walks the marker segments and decodes every scan with its own Huffman tables, block by block
(structure only, no pixels are built; pure Python): the right number of blocks for the frame size, every
code in the tables, no run past the end of a block, restart markers in order, only one-bits after the last
code.
Baseline, extended and progressive Huffman JPEGs (8-bit) are proven. Anything odd gives no proof (None), and
the caller scans every byte with every rule, as before:
- not a JPEG, a broken segment, a frame kind other than those (arithmetic, lossless, 12-bit), a missing table;
- a code in no table, a run past the end of a block, a wrong block count, a restart marker out of order;
- bytes after the end that are not another whole JPEG (the second picture of a multi-picture file).

Accepted gap (as for PNG): Huffman tables deliberately chosen so that the coded bytes spell a label and a
value. The token patterns and the stored-key check still read those bytes, and the label rules still read EDGE
bytes at each edge of a scan."""

from __future__ import annotations

MAGIC = b"\xff\xd8\xff"
EDGE = 16  # as pngpixels.EDGE
SEP = b"\n\x00\n\n\x00\n"  # as pngpixels.SEP
MAX_SEGMENTS = 10000
MAX_PICTURES = 4  # a multi-picture file (a picture and its gain map or depth map): more = no proof
MAX_BLOCKS = 1 << 23  # blocks decoded over all scans: more = no proof (bounded work)
_SOF_HUFFMAN = {0xC0: False, 0xC1: False, 0xC2: True}  # frame marker -> progressive


class _Bad(Exception):
    pass


def _table(counts: bytes, symbols: bytes, dc: bool) -> list[int]:
    """A decode table indexed by the next 16 bits (MSB first): entry = (bits of code plus its extra bits) << 5
    | code length, with the symbol << 10; 0 = no code. Refuses an oversubscribed table and one whose code of
    all one-bits is used (both are errors in the JPEG standard)."""
    t = [0] * 65536
    code, i = 0, 0
    for n in range(1, 17):
        for _ in range(counts[n - 1]):
            if code >= 1 << n:
                raise _Bad("table")
            sym = symbols[i]
            i += 1
            extra = sym if dc else sym & 15
            if extra > (11 if dc else 10):
                raise _Bad("symbol")
            a = code << (16 - n)
            t[a : a + (1 << (16 - n))] = [sym << 10 | (n + extra) << 5 | n] * (1 << (16 - n))
            code += 1
        code <<= 1
    return t


class _Bits:
    """MSB-first bits of one restart interval (stuffing removed); past its end it reads one-bits, and done()
    tells whether the decode stayed inside and left only one-bits (the padding) behind."""

    __slots__ = ("u", "pos", "acc", "n", "pad")

    def __init__(self, u: bytes):
        self.u, self.pos, self.acc, self.n, self.pad = u, 0, 0, 0, 0

    def fill(self) -> None:
        k = (64 - self.n) >> 3
        chunk = self.u[self.pos : self.pos + k]
        got = len(chunk)
        if got < k:
            self.pad += k - got
            if self.pad > 8:
                raise _Bad("eof")
            chunk += b"\xff" * (k - got)
        self.pos += got
        self.acc = ((self.acc & ((1 << self.n) - 1)) << (8 * k)) | int.from_bytes(chunk, "big")
        self.n += 8 * k

    def done(self) -> bool:
        left = len(self.u) * 8 - ((self.pos + self.pad) * 8 - self.n)  # real bits not read
        if left < 0 or left >= 8:
            return False
        return left == 0 or self.u[-1] & ((1 << left) - 1) == (1 << left) - 1


def _intervals(data: bytes, start: int) -> tuple[int, list[tuple[int, int]]]:
    """The entropy-coded data after an SOS header at `start`: (end byte, [(a, b)] each restart interval)."""
    parts, a, p, rst = [], start, start, 0
    while True:
        i = data.find(b"\xff", p)
        if i < 0 or i + 1 >= len(data):
            raise _Bad("eof")
        m = data[i + 1]
        if m == 0:
            p = i + 2
        elif 0xD0 <= m <= 0xD7:
            if m != 0xD0 + rst % 8:
                raise _Bad("restart order")
            rst += 1
            parts.append((a, i))
            a = p = i + 2
        else:
            parts.append((a, i))
            return i, parts


def _blocks(size: int, factor: int, most: int) -> int:
    """How many 8x8 blocks a component has along one side: ceil(ceil(size * factor / most) / 8)."""
    return ((size * factor + most - 1) // most + 7) // 8


def _scan(data, start, frame, comps, tables, ss, se, ah, ri, history, budget) -> int:
    """Decode one scan from `start` (just after its SOS header). Returns the end byte."""
    progressive, width, height, info = frame["prog"], frame["w"], frame["h"], frame["comp"]
    hmax, vmax = frame["hmax"], frame["vmax"]
    end, parts = _intervals(data, start)
    if len(comps) == 1:
        c = comps[0]
        h, v = info[c[0]][0], info[c[0]][1]
        units, per = _blocks(width, h, hmax) * _blocks(height, v, vmax), [(c, 1)]
    else:
        mx, my = -(-width // (8 * hmax)), -(-height // (8 * vmax))
        units = mx * my
        per = [(c, info[c[0]][0] * info[c[0]][1]) for c in comps]
    budget[0] -= units * sum(n for _, n in per)
    if budget[0] < 0:
        raise _Bad("too many blocks")
    want = -(-units // ri) if ri else 1
    if len(parts) != want:
        raise _Bad("restart count")
    unit = 0
    for a, b in parts:
        bits = _Bits(data[a:b].replace(b"\xff\x00", b"\xff"))
        count = min(ri, units - unit) if ri else units
        if not progressive:
            _baseline(bits, count, per, tables)
        elif ss == 0:
            _dc(bits, count, per, tables, ah)
        else:
            _ac(bits, count, comps[0], tables, ss, se, ah, history, unit)
        if not bits.done():
            raise _Bad("interval end")
        unit += count
    return end


def _baseline(bits: _Bits, count: int, per, tables) -> None:
    order = []
    for c, n in per:
        order += [(tables[0][c[1]], tables[1][c[2]])] * n
    for _ in range(count):
        for dct, act in order:
            if bits.n < 32:
                bits.fill()
            e = dct[(bits.acc >> (bits.n - 16)) & 0xFFFF]
            if not e:
                raise _Bad("dc code")
            bits.n -= (e >> 5) & 31
            k = 1
            while k < 64:
                if bits.n < 32:
                    bits.fill()
                e = act[(bits.acc >> (bits.n - 16)) & 0xFFFF]
                if not e:
                    raise _Bad("ac code")
                bits.n -= (e >> 5) & 31
                rs = e >> 10
                if rs & 15:
                    k += (rs >> 4) + 1
                elif rs == 0xF0:
                    k += 16
                elif rs:
                    raise _Bad("ac symbol")
                else:
                    break
            if k > 64:
                raise _Bad("run past the block")


def _dc(bits: _Bits, count: int, per, tables, ah: int) -> None:
    order = []
    for c, n in per:
        order += [tables[0][c[1]]] * n
    for _ in range(count):
        for dct in order:
            if bits.n < 32:
                bits.fill()
            if ah:
                bits.n -= 1  # one refinement bit per block
                continue
            e = dct[(bits.acc >> (bits.n - 16)) & 0xFFFF]
            if not e:
                raise _Bad("dc code")
            bits.n -= (e >> 5) & 31


def _ac(bits: _Bits, count: int, comp, tables, ss: int, se: int, ah: int, history, first: int) -> None:
    act = tables[1][comp[2]]
    nz = history[comp[0]]
    eobrun = 0
    for unit in range(first, first + count):
        base = unit * 64
        if base + 64 > len(nz):
            raise _Bad("block")
        k = ss
        if not ah:  # first pass over these coefficients
            if eobrun:
                eobrun -= 1
                continue
            while k <= se:
                if bits.n < 32:
                    bits.fill()
                e = act[(bits.acc >> (bits.n - 16)) & 0xFFFF]
                if not e:
                    raise _Bad("ac code")
                bits.n -= e & 31
                rs = e >> 10
                r, s = rs >> 4, rs & 15
                if s:
                    k += r
                    if k > se:
                        raise _Bad("run past the band")
                    bits.n -= s
                    nz[base + k] = 1
                    k += 1
                elif r == 15:
                    k += 16
                    if k > se + 1:
                        raise _Bad("run past the band")
                else:
                    eobrun = 1 << r
                    if r:
                        eobrun += (bits.acc >> (bits.n - r)) & ((1 << r) - 1)
                        bits.n -= r
                    eobrun -= 1
                    break
            continue
        if not eobrun:  # a refinement pass
            while k <= se:
                if bits.n < 32:
                    bits.fill()
                e = act[(bits.acc >> (bits.n - 16)) & 0xFFFF]
                if not e:
                    raise _Bad("ac code")
                bits.n -= e & 31
                rs = e >> 10
                r, s = rs >> 4, rs & 15
                if s:
                    if s != 1:
                        raise _Bad("refinement size")
                    bits.n -= 1
                elif r != 15:
                    eobrun = 1 << r
                    if r:
                        eobrun += (bits.acc >> (bits.n - r)) & ((1 << r) - 1)
                        bits.n -= r
                    break
                while k <= se:
                    if bits.n < 32:
                        bits.fill()
                    if nz[base + k]:
                        bits.n -= 1  # a correction bit
                    else:
                        r -= 1
                        if r < 0:
                            break
                    k += 1
                if s:
                    if k > se:
                        raise _Bad("run past the band")
                    nz[base + k] = 1
                k += 1
        if eobrun:
            while k <= se:
                if bits.n < 32:
                    bits.fill()
                if nz[base + k]:
                    bits.n -= 1
                k += 1
            eobrun -= 1


def _picture(data: bytes, pos: int, budget: list[int], spans: list[tuple[int, int]]) -> int:
    """Walk one JPEG from its SOI at `pos`, add its scan ranges to `spans`, return the byte after its EOI."""
    if data[pos : pos + 3] != MAGIC:
        raise _Bad("not a JPEG")
    pos += 2
    tables: tuple[dict, dict] = ({}, {})
    frame: dict | None = None
    history: dict[int, bytearray] = {}
    ri = scans = 0
    for _ in range(MAX_SEGMENTS):
        if data[pos] != 0xFF:
            raise _Bad("marker")
        while data[pos] == 0xFF:  # fill bytes
            pos += 1
        m = data[pos]
        pos += 1
        if m == 0xD9:
            if not scans:
                raise _Bad("no picture")
            return pos
        if m in (0x00, 0x01, 0xD8) or 0xD0 <= m <= 0xD7:
            raise _Bad("marker")
        size = int.from_bytes(data[pos : pos + 2], "big")
        body = data[pos + 2 : pos + size]
        if size < 2 or len(body) != size - 2:
            raise _Bad("segment")
        seg_end = pos + size
        if m == 0xC4:
            i = 0
            while i < len(body):
                tc, th = body[i] >> 4, body[i] & 15
                counts = body[i + 1 : i + 17]
                total = sum(counts)
                symbols = body[i + 17 : i + 17 + total]
                if tc > 1 or th > 3 or len(counts) != 16 or len(symbols) != total or total > 256:
                    raise _Bad("table")
                tables[tc][th] = _table(counts, symbols, tc == 0)
                i += 17 + total
        elif m == 0xDD:
            if len(body) != 2:
                raise _Bad("restart interval")
            ri = int.from_bytes(body, "big")
        elif m in _SOF_HUFFMAN:
            if frame is not None or len(body) < 6:
                raise _Bad("frame")
            prec, nf = body[0], body[5]
            height, width = int.from_bytes(body[1:3], "big"), int.from_bytes(body[3:5], "big")
            if prec != 8 or not height or not width or not 1 <= nf <= 4 or len(body) != 6 + 3 * nf:
                raise _Bad("frame")
            comp: dict[int, tuple[int, int]] = {}
            for j in range(nf):
                cid, hv = body[6 + 3 * j], body[7 + 3 * j]
                h, v = hv >> 4, hv & 15
                if cid in comp or not 1 <= h <= 4 or not 1 <= v <= 4:
                    raise _Bad("frame")
                comp[cid] = (h, v)
            hmax, vmax = max(h for h, _ in comp.values()), max(v for _, v in comp.values())
            frame = {"prog": _SOF_HUFFMAN[m], "w": width, "h": height, "hmax": hmax, "vmax": vmax}
            frame["comp"] = comp
            for cid, (h, v) in comp.items():  # which coefficients are non-zero yet (progressive refinement)
                n = _blocks(width, h, hmax) * _blocks(height, v, vmax)
                history[cid] = bytearray(n * 64) if frame["prog"] else bytearray()
        elif 0xC0 <= m <= 0xCF and m not in (0xC4, 0xC8, 0xCC):
            raise _Bad("frame kind")  # lossless, arithmetic, hierarchical: no proof
        elif m == 0xDA:
            if frame is None or not body:
                raise _Bad("scan")
            ns = body[0]
            if not 1 <= ns <= 4 or len(body) != 4 + 2 * ns:
                raise _Bad("scan")
            comps = []
            for j in range(ns):
                cid, t = body[1 + 2 * j], body[2 + 2 * j]
                if cid not in frame["comp"]:
                    raise _Bad("scan")
                comps.append((cid, t >> 4, t & 15))
            ss, se, ah, al = body[1 + 2 * ns], body[2 + 2 * ns], body[3 + 2 * ns] >> 4, body[3 + 2 * ns] & 15
            prog = frame["prog"]
            if not prog:
                if (ss, se, ah, al) != (0, 63, 0, 0):
                    raise _Bad("scan")
            elif ah > 13 or al > 13 or (ss == 0 and se != 0) or (ss and (se < ss or se > 63 or ns != 1)):
                raise _Bad("scan")
            for _cid, td, ta in comps:
                if (not prog or ss == 0) and not ah and td not in tables[0]:
                    raise _Bad("missing table")
                if (not prog or ss) and ta not in tables[1]:
                    raise _Bad("missing table")
            start = seg_end
            scans += 1
            end = _scan(data, start, frame, comps, tables, ss, se, ah, ri, history, budget)
            spans.append((start, end))
            pos = end
            continue
        pos = seg_end
    raise _Bad("too many segments")


def pixel_spans(data: bytes) -> list[tuple[int, int]]:
    """The byte ranges [start, end) of `data` that are only entropy-coded picture data, or [] when that can't
    be proven (see the module text). Never raises."""
    try:
        return _spans(data)
    except (_Bad, IndexError, ValueError, KeyError):
        return []


def _spans(data: bytes) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    budget = [MAX_BLOCKS]
    pos = 0
    for _ in range(MAX_PICTURES):
        pos = _picture(data, pos, budget, spans)
        if pos == len(data):
            return [(a + EDGE, z - EDGE) for a, z in spans if z - a > 2 * EDGE]
    return []


def label_view(data: bytes) -> bytes | None:
    """`data` with each proven scan replaced by SEP: what the label rules read. None = no proof (scan every
    byte with every rule)."""
    spans = pixel_spans(data) if data.startswith(MAGIC) else []
    if not spans:
        return None
    parts, last = [], 0
    for a, z in spans:
        parts += [data[last:a], SEP]
        last = z
    parts.append(data[last:])
    return b"".join(parts)
