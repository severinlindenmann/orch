"""ORCH-4328 (owner picked plan A on ORCH-3588): visual work shows its result. One check, used by the move to
Review, the Reviewer, its second look and the Auto Reviewer, so none of them counts a before picture or the
owner's own picture as the result again (ORCH-3528: the only picture on a task was the before shot; the after
pictures stayed in the files folder on no task, and nothing noticed).

A program, no AI:
- result files: pictures, videos, pdf and html pages on a task or on a card the helper asked;
- before pictures: `--role support` or "before" in the name or title (a card's --before side too);
- the owner's pictures: files the person put on the ticket (its opening files, files they attached, their
  answers' files); an evidence picture that is the same file, or a near-copy (resized, re-saved), is theirs;
- a result picture that is a near-copy of a before picture is flagged "no visible change" (it still counts:
  a small fix can look the same at a glance);
- left-over pictures: pictures in the ticket's files folder that are on no task and on no card;
- the real width of each picture, read from the file, not from its name.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import stat
import struct
import zlib
from itertools import accumulate
from pathlib import Path

IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp")
RESULTS = (*IMAGES, ".mp4", ".mov", ".webm", ".pdf", ".html", ".htm")
LEFT_OVER = (*IMAGES, ".mp4", ".mov", ".webm")
WIDTHS = (1280, 1920, 390)
SCALES = (1, 2, 3)  # a phone picture taken at 2x or 3x is still a 390 px wide view
BEFORE = re.compile(r"(?<![a-z])before(?![a-z])", re.I)
# --no-picture: fixed reasons, no free text (the owner sees them in red on Review)
NO_PICTURE = {"ci-only": "built in CI only", "not-visible-yet": "not visible yet"}
FEEDBACK_DIR = "feedback"  # tickets.FEEDBACK_DIR: the person's files sent with an answer
GRID = 32  # near-copy thumbnail: GRID x GRID grey cells
MAX_PIXELS = 2_600_000  # bigger pictures get the exact check only (a pure-Python decode would be slow)
MAX_BYTES = 25 * 1024 * 1024
# A resized copy (calibrated on real screenshots, 16 Dec): mean grey difference <= 2.5 and at most 4 cells
# over 12 and 2 over 20 of 1024; the ORCH-3528 fix (one hint row) differed in 10 cells over 12. Same size: the
# same pixels only (a re-saved copy), so a small real fix never counts as the old picture.
NEAR_MEAN, NEAR_OVER12, NEAR_OVER20, SAME_SIZE_MAX = 2.5, 4, 2, 2
CACHE_MAX = 400
MAX_DECODES = 16  # thumbnails decoded in one check at most (the rest: the exact check only)
MAX_LISTED = 500  # files of the files folder looked at in one check
BEFORE_TITLE = re.compile(r"^\s*before\b", re.I)


def ext_of(name: str) -> str:
    return os.path.splitext(str(name or "").lower())[1]


def is_result_file(name: str) -> bool:
    return ext_of(name) in RESULTS


# ------------------------------------------------------------------ the real size


def size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from the file's own header (png, jpeg, gif, webp), or None."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
            return struct.unpack(">II", data[16:24])
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", data[6:10])
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            chunk = data[12:16]
            if chunk == b"VP8 ":
                w, h = struct.unpack("<HH", data[26:30])
                return w & 0x3FFF, h & 0x3FFF
            if chunk == b"VP8L":
                b = int.from_bytes(data[21:25], "little")
                return (b & 0x3FFF) + 1, ((b >> 14) & 0x3FFF) + 1
            if chunk == b"VP8X":
                return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
            return None
        if data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xFF:
                    i += 1 if marker == 0xFF else 2
                    continue
                length = int.from_bytes(data[i + 2 : i + 4], "big")
                if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                    h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                    return w, h
                i += 2 + length
    except (struct.error, IndexError):
        return None
    return None


def view_width(width: int | None, said: str = "") -> int | None:
    """The view width a picture was taken at: 1280, 1920 or 390 (also at 2x or 3x), read from the picture.
    A cut-out of a view (a menu, a dialog) counts for the width its name or title says when it is no wider
    than that view; a name alone never makes a picture wider than it is."""
    if not width:
        return None
    for w in WIDTHS:
        if any(width == w * s for s in SCALES):
            return w
    for w in WIDTHS:
        if re.search(rf"(?<!\d){w}(?!\d)", said) and width <= w * max(SCALES):
            return w
    return None


# ------------------------------------------------------------------ near-copies (png)


def _unfilter(kind: int, row: bytearray, prev: bytes, bpp: int) -> bytearray:
    n = len(row)
    if kind == 0:
        return row
    if kind == 1:  # Sub: running sums per channel, in C
        for c in range(bpp):
            row[c::bpp] = bytes(map((255).__and__, accumulate(row[c::bpp])))
        return row
    if kind == 2:  # Up: lane-wise add of two big numbers, no carries between bytes
        a, b = int.from_bytes(row, "big"), int.from_bytes(prev, "big")
        m7 = int.from_bytes(b"\x7f" * n, "big")
        m8 = int.from_bytes(b"\x80" * n, "big")
        return bytearray((((a & m7) + (b & m7)) ^ ((a ^ b) & m8)).to_bytes(n, "big"))
    if kind == 3:
        for i in range(n):
            left = row[i - bpp] if i >= bpp else 0
            row[i] = (row[i] + ((left + prev[i]) >> 1)) & 255
        return row
    if kind == 4:
        for i in range(n):
            if i >= bpp:
                a, c = row[i - bpp], prev[i - bpp]
            else:
                a = c = 0
            b = prev[i]
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        return row
    raise ValueError("filter")


def png_thumb(data: bytes, grid: int = GRID, max_pixels: int = MAX_PIXELS) -> list[int] | None:
    """A grid x grid grey thumbnail (box averages) of an 8-bit, not interlaced png; None for anything else or
    a picture over max_pixels. Pure Python, bounded: never more than the picture's own size is unpacked."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, idat, head, palette = 8, [], None, None
    try:
        while pos + 8 <= len(data):
            ln = int.from_bytes(data[pos : pos + 4], "big")
            typ = data[pos + 4 : pos + 8]
            body = data[pos + 8 : pos + 8 + ln]
            pos += 12 + ln
            if typ == b"IHDR":
                head = struct.unpack(">IIBBBBB", body[:13])
            elif typ == b"PLTE":
                palette = body
            elif typ == b"IDAT":
                idat.append(body)
            elif typ == b"IEND":
                break
    except struct.error:
        return None
    if not head:
        return None
    w, h, depth, ctype, _, _, interlace = head
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if depth != 8 or interlace or channels is None or not w or not h or w * h > max_pixels:
        return None
    if ctype == 3 and not palette:
        return None
    stride = w * channels
    try:
        raw = zlib.decompressobj().decompress(b"".join(idat), (stride + 1) * h)
    except zlib.error:
        return None
    if len(raw) < (stride + 1) * h:
        return None
    sums, counts = [0] * (grid * grid), [0] * (grid * grid)
    step = max(1, w // (grid * 8))
    xs = list(range(0, w, step))
    cells = [x * grid // w for x in xs]
    grey = [
        (p[0] * 299 + p[1] * 587 + p[2] * 114) // 1000 for p in zip(*[iter(palette or b"")] * 3, strict=False)
    ]
    prev = bytes(stride)
    for y in range(h):
        start = y * (stride + 1)
        try:
            row = _unfilter(raw[start], bytearray(raw[start + 1 : start + 1 + stride]), prev, channels)
        except (ValueError, IndexError):
            return None
        prev = bytes(row)
        base = (y * grid // h) * grid
        for x, cell in zip(xs, cells, strict=True):
            i = x * channels
            if ctype in (2, 6):
                v = (row[i] * 299 + row[i + 1] * 587 + row[i + 2] * 114) // 1000
            elif ctype == 3:
                v = grey[row[i]] if row[i] < len(grey) else 0
            else:
                v = row[i]
            sums[base + cell] += v
            counts[base + cell] += 1
    return [s // c if c else 0 for s, c in zip(sums, counts, strict=True)]


def near(a: list[int] | None, b: list[int] | None, same_size: bool = False) -> bool:
    """Two thumbnails of the same picture: re-saved (same size: the same pixels) or resized (another size:
    small differences in only a few cells)."""
    if not a or not b or len(a) != len(b):
        return False
    diffs = [abs(x - y) for x, y in zip(a, b, strict=True)]
    if same_size:
        return max(diffs) <= SAME_SIZE_MAX
    return (
        sum(diffs) / len(diffs) <= NEAR_MEAN
        and sum(d > 12 for d in diffs) <= NEAR_OVER12
        and sum(d > 20 for d in diffs) <= NEAR_OVER20
    )


# (path, inode, size, modified, changed) -> (sha256, picture size). The dashboard hashed every picture of every
# Review card again on each state build, twice per card (ORCH-5741).
_READ: dict[tuple, tuple] = {}
READ_MAX = 4000


class _Prints:
    """Fingerprints of the files one check looks at: sha256, size and (when needed) the thumbnail, the
    thumbnails remembered in .orch/cache/picture-prints.json by sha256."""

    def __init__(self, root: Path | None):
        self.root = root
        self.info: dict[str, dict | None] = {}
        self.cache: dict | None = None
        self.dirty = False
        self.decoded = 0

    def _cache_path(self) -> Path | None:
        return Path(self.root) / ".orch" / "cache" / "picture-prints.json" if self.root else None

    def get(self, path: Path) -> dict | None:
        key = str(path)
        if key not in self.info:
            self.info[key] = self._read(path)
        return self.info[key]

    def _read(self, path: Path) -> dict | None:
        try:
            st = path.lstat()  # a link is no regular file here
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_BYTES:
                return None
            key = (str(path), st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            had = _READ.get(key)
            if had is None:
                data = path.read_bytes()
                had = (hashlib.sha256(data).hexdigest(), size(data))
                if len(_READ) >= READ_MAX:
                    _READ.clear()
                _READ[key] = had
        except OSError:
            return None
        return {"sha": had[0], "size": had[1], "path": path}

    def thumb(self, path: Path) -> list[int] | None:
        info = self.get(path)
        if not info or ext_of(path.name) != ".png":
            return None
        if "thumb" in info:
            return info["thumb"]
        cache = self._load()
        hit = cache.get(info["sha"])
        if hit is None and info["sha"] not in cache:
            if self.decoded >= MAX_DECODES:
                return None  # bounded work per check; not remembered, so a later check may still decode it
            self.decoded += 1
            try:
                hit = png_thumb(info["path"].read_bytes()[: MAX_BYTES + 1])
            except OSError:
                hit = None
            cache[info["sha"]] = hit
            self.dirty = True
        info["thumb"] = hit
        return hit

    def _load(self) -> dict:
        if self.cache is None:
            self.cache = {}
            p = self._cache_path()
            with contextlib.suppress(OSError, ValueError):
                if p and p.is_file() and not p.is_symlink() and p.stat().st_size < 4 * 1024 * 1024:
                    v = json.loads(p.read_text(encoding="utf-8"))
                    self.cache = v if isinstance(v, dict) else {}
        return self.cache

    def save(self) -> None:
        p = self._cache_path()
        if not self.dirty or p is None or self.cache is None:
            return
        keep = dict(list(self.cache.items())[-CACHE_MAX:])
        with contextlib.suppress(OSError):
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(f".{p.name}.{os.getpid()}.part")
            tmp.write_text(json.dumps(keep), encoding="utf-8")
            os.replace(tmp, p)

    def same(self, a: Path, b: Path) -> str:
        """'exact' (the same file, or the same pixels re-saved), 'near' (a resized copy, pngs of about the
        same shape only) or ''."""
        ia, ib = self.get(a), self.get(b)
        if not ia or not ib:
            return ""
        if ia["sha"] == ib["sha"]:
            return "exact"
        sa, sb = ia["size"], ib["size"]
        if (
            not sa
            or not sb
            or not sa[1]
            or not sb[1]
            or abs(sa[0] / sa[1] - sb[0] / sb[1]) > 0.03 * sa[0] / sa[1]
        ):
            return ""
        same_size = tuple(sa) == tuple(sb)
        if not near(self.thumb(a), self.thumb(b), same_size):
            return ""
        return "exact" if same_size else "near"


# ------------------------------------------------------------------ the one check


def _ticket_dir(root: Path, ticket: dict) -> Path:
    return Path(root) / ".orch" / "tickets" / str(ticket.get("id") or "")


def owner_files(ticket: dict, root: Path | None = None) -> set[str]:
    """Names (relative to the ticket's artifacts/ folder) of the files the person put on the ticket: the
    opening files, files a person attached, and their answers' files (the feedback/ folder is added by
    `check`)."""
    req = ticket.get("request") if isinstance(ticket.get("request"), dict) else {}
    out = {f for f in req.get("files") or [] if isinstance(f, str)}
    from orch import history  # history imports tickets, which imports this module lazily

    for h in history.lines(root, ticket) if root is not None else []:
        if not isinstance(h, dict) or not str(h.get("by") or "").startswith("human:"):
            continue
        text = str(h.get("text") or "")
        if text.startswith("Attached "):
            out.add(text[len("Attached ") :])
    return out


def _card_files(ticket: dict) -> list[tuple[str, str, dict]]:
    """(src, side, question) of every picture or page a helper's card showed: side 'before' or 'result'."""
    out = []
    for q in ticket.get("questions") or []:
        if not isinstance(q, dict) or q.get("taken_back") is not None:
            continue
        card = q.get("card") if isinstance(q.get("card"), dict) else {}
        if card.get("kind") == "check":
            continue  # a finished-work card shows the tasks' evidence again
        pv = card.get("preview") if isinstance(card.get("preview"), dict) else {}
        shown: list[tuple[dict, str]] = []
        if pv.get("type") in ("img", "page"):
            shown.append((pv, "result"))
        elif pv.get("type") == "compare":
            shown += [(pv.get("before") or {}, "before"), (pv.get("after") or {}, "result")]
        elif pv.get("type") == "options":
            shown += [
                (o.get("preview") or o, "result") for o in pv.get("options") or [] if isinstance(o, dict)
            ]
            if isinstance(pv.get("before"), dict):
                shown.append((pv["before"], "before"))
        for f in card.get("files") or []:
            if isinstance(f, dict):
                shown.append((f, "result"))
        for f, side in shown:
            src = f.get("src") or f.get("path") or f.get("file") if isinstance(f, dict) else None
            kind = f.get("type") if isinstance(f, dict) else None
            if isinstance(src, str) and (kind in ("img", "page") or is_result_file(src)):
                out.append((src, side, q))
    return out


def shows_look(q: dict) -> bool:
    """A card that showed pictures or pages (not only text plans): a pick of it needs pictures of the built
    result (ORCH-3588: a pick between written plans whose build is in sub-tickets needs none)."""
    card = q.get("card") if isinstance(q.get("card"), dict) else {}
    pv = card.get("preview") if isinstance(card.get("preview"), dict) else {}
    if pv.get("type") in ("img", "page"):
        return True
    if pv.get("type") == "compare":
        return any(
            isinstance(pv.get(k), dict) and pv[k].get("type") in ("img", "page") for k in ("before", "after")
        )
    if pv.get("type") == "options":
        for o in pv.get("options") or []:
            p = (o.get("preview") or o) if isinstance(o, dict) else {}
            p = p if isinstance(p, dict) else {}
            if p.get("type") in ("img", "page") or is_result_file(str(p.get("src") or p.get("file") or "")):
                return True
        return False
    files = card.get("files") if isinstance(card.get("files"), list) else []
    if any(isinstance(f, dict) and f.get("type") in ("img", "page") for f in files):
        return True
    # a card without a preview of its own (an old card, a plain question): looked at as before
    return not pv and not files


def _plans_only(ticket: dict) -> bool:
    """A draft ticket whose pick cards show only written plans (ORCH-3588): its result is the pick and the
    build tickets, no picture."""
    picks = [
        q
        for q in ticket.get("questions") or []
        if isinstance(q, dict)
        and q.get("taken_back") is None
        and isinstance(q.get("card"), dict)
        and q["card"].get("kind") in ("choice", "plan", "draft")
    ]
    return bool(picks) and not any(shows_look(q) for q in picks)


def _resolve(root: Path, ticket: dict, ref: str) -> Path | None:
    """A card src ('artifacts/x.png', '.orch/tickets/<id>/...') or an evidence ref as a path inside this
    ticket's folder; None for anything else (a full path, '..', a link on the way): never read."""
    ref = ref.replace("\\", "/")
    tdir = _ticket_dir(root, ticket)
    head = f".orch/tickets/{ticket.get('id')}/"
    rel = ref[len(head) :] if ref.startswith(head) else ref
    parts = rel.split("/")
    if (
        not rel
        or rel.startswith("/")
        or re.match(r"[A-Za-z]:", rel)
        or any(p in ("", ".", "..") for p in parts)
    ):
        return None
    cur = tdir
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            return None
    return cur


def _listed(d: Path) -> list[str]:
    out = []
    try:
        if d.is_symlink() or not d.is_dir():
            return out
        for f in d.rglob("*"):
            if len(out) >= MAX_LISTED:
                break
            rel = f.relative_to(d)
            if f.is_symlink() or not f.is_file() or any(p.startswith(".") for p in rel.parts):
                continue
            out.append(rel.as_posix())
    except OSError:
        return out
    return sorted(out)


def check(root: Path, ticket: dict, facts: list | None = None) -> dict:
    """The one picture check. Returns
    {visual, why_visual, ok, results: [..], before: [..], owner: [..], left_over: [names], widths: [1280..],
     no_change: [names], no_picture: reason key or None, line: one plain line}.
    Each picture item: {ref, name, title, width, height, view, at, from: 'task'|'card'|'pick' (a choice card's
    options)}.
    visual: a task or helper's card carries a picture, the kind is draft (unless its pick cards show only
    written plans), or a linked pull request (facts, when given) changes look files. A picture left in the
    files folder on no task only gets listed: a data ticket's chart there makes no ticket visual.
    ok: not visual, or a result picture, or the helper said --no-picture with a fixed reason."""
    prints = _Prints(root)
    tdir = _ticket_dir(root, ticket)
    art = tdir / "artifacts"
    mine = owner_files(ticket, root)
    names = _listed(art)
    owner_paths = [
        art / n for n in names if (n in mine or n.split("/", 1)[0] == FEEDBACK_DIR) and is_result_file(n)
    ]

    items: list[dict] = []
    for c in ticket.get("checklist") or []:
        if not isinstance(c, dict) or c.get("wont_do"):
            continue
        for e in c.get("evidence") or []:
            if (
                not isinstance(e, dict)
                or e.get("type") != "file"
                or not is_result_file(str(e.get("ref") or ""))
            ):
                continue
            ref = str(e.get("ref"))
            files = " ".join(os.path.basename(str(e.get(k) or "")) for k in ("ref", "source"))
            before = (
                e.get("role") == "support"
                or bool(BEFORE.search(files))
                or bool(BEFORE_TITLE.match(str(e.get("title") or "")))
            )
            items.append({"ref": ref, "path": _resolve(root, ticket, ref), "title": str(e.get("title") or ""),
                          "source": str(e.get("source") or ""), "side": "before" if before else "result",
                          "from": "task", "at": e.get("at")})  # fmt: skip
    for src, side, q in _card_files(ticket):
        p = _resolve(root, ticket, src)
        if side == "result" and BEFORE.search(os.path.basename(src)):
            side = "before"
        kind = (q.get("card") or {}).get("kind")
        items.append({"ref": src, "path": p, "title": "", "source": "", "side": side,
                      "from": "pick" if kind == "choice" else "card", "at": q.get("asked_at")})  # fmt: skip

    out: dict = {"results": [], "before": [], "owner": [], "no_change": [], "like_owner": []}
    befores = [i for i in items if i["side"] == "before"]
    for it in items:
        info = prints.get(it["path"]) if it["path"] is not None else None
        sz = info["size"] if info else None
        pub = {
            "ref": it["ref"],
            "name": os.path.basename(it["ref"]),
            "title": it["title"],
            "width": sz[0] if sz else None,
            "height": sz[1] if sz else None,
            "view": view_width(sz[0], " ".join((it["ref"], it["title"], it["source"]))) if sz else None,
            "from": it["from"],
            "at": it["at"],
        }
        src_name = it["source"].split("/artifacts/", 1)[-1] if "/artifacts/" in it["source"] else ""
        # the person's picture: the same file or the same pixels; a resized copy is only flagged, so a small
        # real fix shot at another size is never refused as theirs
        match = {prints.same(it["path"], o) for o in owner_paths} if it["path"] is not None else set()
        if src_name in mine or "exact" in match:
            out["owner"].append(pub)
        elif it["side"] == "before":
            out["before"].append(pub)
        else:
            out["results"].append(pub)
            if "near" in match:
                out["like_owner"].append(pub["name"])
            if it["path"] is not None and any(
                b["path"] is not None and prints.same(it["path"], b["path"]) for b in befores
            ):
                out["no_change"].append(pub["name"])

    # left-over pictures: in the files folder, on no task and no card, not the person's
    used = {(prints.get(i["path"]) or {}).get("sha") for i in items if i["path"] is not None} - {None}
    used_names = {i["source"].split("/artifacts/", 1)[-1] for i in items if "/artifacts/" in i["source"]}
    used_names |= {i["ref"].split("artifacts/", 1)[-1] for i in items if i["from"] != "task"}
    left = []
    for n in names:
        if ext_of(n) not in LEFT_OVER or n in mine or n.split("/", 1)[0] == FEEDBACK_DIR or n in used_names:
            continue
        info = prints.get(art / n)
        if info and info["sha"] in used:
            continue
        left.append(n)
    prints.save()

    from orch import tickets  # tickets imports this module lazily

    why = ""
    if items:
        why = "a task or card carries a picture"
    elif tickets.kind(ticket) == "draft" and not _plans_only(ticket):
        why = "it is a draft"
    elif facts:
        from orch import reviewer

        if any(
            reviewer.kind_of(str(x.get("path") or "")) == "look"
            for f in facts
            if isinstance(f, dict)
            for x in f.get("files") or []
        ):
            why = "its pull request changes a page, style or picture"
    np = ticket.get("no_picture") if isinstance(ticket.get("no_picture"), dict) else {}
    reason = np.get("reason") if np.get("reason") in NO_PICTURE else None
    views = sorted({r["view"] for r in out["results"] if r["view"]}, key=WIDTHS.index)
    ok = not why or bool(out["results"]) or bool(reason)
    out.update(
        visual=bool(why),
        why_visual=why,
        ok=ok,
        left_over=left,
        widths=views,
        no_picture=reason if not out["results"] else None,
    )
    out["line"] = line(out)
    return out


def _names(xs: list, n: int = 3) -> str:
    xs = list(xs)
    more = f" and {len(xs) - n} more" if len(xs) > n else ""
    return ", ".join(xs[:n]) + more


def line(res: dict) -> str:
    """One plain line for a person: what shows the result, or what is missing."""
    if not res.get("visual"):
        return ""
    r = res["results"]
    if r:
        n = len(r)
        text = f"{n} picture{'s' if n != 1 else ''} of the result"
        if res["widths"]:
            text += " (" + ", ".join(str(w) for w in res["widths"]) + " px)"
        if res.get("like_owner"):
            text += f"; looks like a resized copy of the person's own picture: {_names(res['like_owner'])}"
        if res["no_change"]:
            text += f"; no visible change against the before picture: {_names(res['no_change'])}"
        return text
    if res.get("no_picture"):
        return "No picture of the result: " + NO_PICTURE[res["no_picture"]]
    return "No picture of the result" + _missing_why(res)


def _missing_why(res: dict) -> str:
    bits = []
    if res["owner"]:
        bits.append("the person's own picture is no result")
    if res["before"]:
        bits.append("a before picture is no result")
    if res["left_over"]:
        bits.append(f"on no task: {_names(res['left_over'])}")
    return ": " + "; ".join(bits) if bits else ""


def refusal(res: dict, key: str) -> str:
    """The plain refusal at the move to Review (exit 2)."""
    text = "Not done: this is visual work, but no task shows a picture of the result"
    bits = []
    if res["owner"]:
        n = len(res["owner"])
        verb, s = ("is", "") if n == 1 else ("are", "s")
        bits.append(f"{_names([p['name'] for p in res['owner']])} {verb} the person's own picture{s}")
    if res["before"]:
        n = len(res["before"])
        bits.append(f"{_names([p['name'] for p in res['before']])} {'is a' if n == 1 else 'are'} before "
                    f"picture{'s' if n != 1 else ''}")  # fmt: skip
    if bits:
        text += " (" + "; ".join(bits) + ")"
    text += "."
    if res["left_over"]:
        text += (
            f" {len(res['left_over'])} picture{'s are' if len(res['left_over']) != 1 else ' is'} on no task: "
            f"{_names(res['left_over'], 5)}. Put the ones that show the result on a task."
        )
    text += (
        f" Add pictures of the finished work at 1280, 1920 and 390 px (orch shot <address>): "
        f'orch check done {key} <step> --file <picture> --title "After: <what it shows>". '
        f"Keep a before picture with --role support. Only when no picture can be made: "
        f"orch ticket status {key} done --no-picture ci-only|not-visible-yet."
    )
    return text


def left_over_line(res: dict) -> str:
    n = len(res.get("left_over") or [])
    if not n:
        return ""
    return f"{n} picture{'s are' if n != 1 else ' is'} on no task: {_names(res['left_over'], 5)}"
