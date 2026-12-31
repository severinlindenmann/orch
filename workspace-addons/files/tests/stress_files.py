"""Hard workspaces for the Files page (ORCH-4414): not part of the normal test run.

    python tests/stress_files.py <empty folder> [--scale 1.0]

Builds one workspace with every hard case at once and prints one JSON line with the time and answer size of
each page request on it:
  flat     one folder with 20,000 files (a camera dump, an export)
  wide     2,000 folders, three levels, a few files each
  deep     a chain of 40 nested folders
  tickets  1,500 tickets with files, versions of one file among them
  odd      long names, names in other scripts, big files, empty files, files without an extension
The page side (first paint, opening the flat folder, typing a search, arrow keys) is measured by
stress_page.py on the same folder.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "workspace" / "src"))

from orch_files import index

WORDS = [
    "invoice",
    "order",
    "offer",
    "price",
    "budget",
    "menu",
    "winter",
    "summer",
    "coffee",
    "milk",
    "delivery",
    "customer",
    "supplier",
    "hotel",
    "bakery",
    "report",
    "meeting",
    "notes",
    "plan",
    "summary",
    "draft",
    "final",
    "review",
    "website",
    "payment",
    "receipt",
    "staff",
    "rent",
    "marketing",
]
ODD = ["Müller Bäckerei Offerte", "東京 出張 メモ", "Ελληνικά σημειώσεις", "заметки встреча", "a" * 180]


def _picture(rnd: random.Random) -> bytes:
    """A real little picture (a PNG of 48 x 36 in two colours), so the photo grid shows pictures, not broken ones."""
    import struct
    import zlib

    top, low = (
        bytes(rnd.randrange(40, 230) for _ in range(3)),
        bytes(rnd.randrange(20, 200) for _ in range(3)),
    )
    raw = b"".join(b"\x00" + (top if y < 22 else low) * 48 for y in range(36))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    head = struct.pack(">IIBBBBB", 48, 36, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    )


def _text(rnd: random.Random) -> str:
    return "\n".join(" ".join(rnd.choices(WORDS, k=10)) for _ in range(rnd.randint(3, 12))) + "\n"


def make(root: Path, scale: float = 1.0, seed: int = 11) -> dict:
    rnd = random.Random(seed)
    n = {"flat": int(20_000 * scale), "wide": int(2_000 * scale), "tickets": int(1_500 * scale)}
    flat = root / "Exports" / "camera-2026"
    flat.mkdir(parents=True)
    now = time.time()
    for i in range(n["flat"]):
        ext = ".jpg" if i % 3 else ".txt"
        p = flat / f"IMG_{i:05d}-{rnd.choice(WORDS)}{ext}"
        p.write_bytes(_picture(rnd)) if ext == ".jpg" else p.write_text(_text(rnd), encoding="utf-8")
        # changed today, earlier this week and over the last four months: the photo grid's day headings
        ago = rnd.uniform(0, 0.4) if i < 60 else rnd.uniform(1, 3) if i < 400 else rnd.uniform(7, 120)
        os.utime(p, (now - ago * 86400, now - ago * 86400))
    for i in range(n["wide"]):
        d = root / "Customers" / f"region-{i % 10}" / f"{rnd.choice(WORDS)}-{i:04d}"
        d.mkdir(parents=True, exist_ok=True)
        for j in range(3):
            (d / f"{rnd.choice(WORDS)}-{j}.md").write_text(_text(rnd), encoding="utf-8")
    d = root / "Archive"
    for i in range(40):
        d = d / f"level-{i:02d}"
    d.mkdir(parents=True)
    (d / "bottom-of-the-chain.md").write_text("found at the very bottom\n", encoding="utf-8")
    tickets = root / ".orch" / "tickets"
    tickets.mkdir(parents=True)
    statuses = ["active", "review", "done", "done", "waiting"]
    for i in range(n["tickets"]):
        tid = "t_" + format(i, "06x")
        (tickets / f"{tid}.json").write_text(
            json.dumps(
                {
                    "key": f"ST-{i + 1}",
                    "title": f"{rnd.choice(WORDS).title()} {rnd.choice(WORDS)} for {rnd.choice(WORDS)}",
                    "status": statuses[i % len(statuses)],
                    "updated_at": f"2026-{1 + i % 12:02d}-10T10:00:00",
                    "checklist": [],
                }
            ),
            encoding="utf-8",
        )
        art = tickets / tid / "artifacts"
        art.mkdir(parents=True)
        for j in range(rnd.randint(4, 30)):
            name = (
                f"{rnd.choice(WORDS)}-check-v{j % 4 + 1}.md" if j % 5 == 0 else f"{rnd.choice(WORDS)}-{j}.md"
            )
            (art / name).write_text(_text(rnd), encoding="utf-8")
    odd = root / "Odd names"
    odd.mkdir()
    for i, name in enumerate(ODD):
        (odd / f"{name}.md").write_text(_text(rnd), encoding="utf-8")
    (odd / "empty.txt").write_bytes(b"")
    (odd / "README").write_text("no extension\n", encoding="utf-8")
    with open(odd / "big-video.mp4", "wb") as f:
        f.truncate(300 * 1024 * 1024)  # sparse: big on paper, no disk used
    with open(odd / "big-log.txt", "wb") as f:
        f.write(("log line " * 20 + "\n").encode() * 40_000)
    return n


VOUCH: dict = {}  # the dashboard's word for a signed-in reader; measure() sets it


def _get(port: int, path: str) -> tuple[float, int, int]:
    import urllib.request

    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        headers={"Accept": "application/json", "Sec-Fetch-Site": "same-origin", **VOUCH},
    )
    t = time.perf_counter()
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read()
        code = r.status
    return round((time.perf_counter() - t) * 1000, 1), len(body), code


def measure(root: Path) -> dict:
    import threading

    from orch import pagesession

    from orch_files.server import make_server

    pagesession.vouch_key(root, create=True)
    VOUCH[pagesession.READ_VOUCH_HEADER] = pagesession.read_vouch_key(root) or ""
    t0 = time.monotonic()
    first = index.refresh(root)
    out: dict = {"files": first.total, "first_build_s": round(time.monotonic() - t0, 1)}
    t0 = time.monotonic()
    again = index.refresh(root)
    out["recheck_s"] = round(time.monotonic() - t0, 2)
    out["recheck_changed"] = again.changed
    srv = make_server(root, 0, background=False)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    ids = [t["id"] for g in index.ticket_groups(root) for t in g["tickets"]][:30]
    deep = "Archive/" + "/".join(f"level-{i:02d}" for i in range(40))
    paths = {
        "status": "/api/status",
        "tree": "/api/tree",
        "tickets": "/api/tickets",
        "ticket_files_30": "/api/ticket-files?ids=" + ",".join(ids),
        "folder_top": "/api/folder?p=",
        "folder_flat": "/api/folder?p=Exports/camera-2026",
        "folder_customers": "/api/folder?p=Customers",
        "folder_deep": "/api/folder?p=" + deep,
        "recent": "/api/recent",
        "search_names": "/api/search?q=invoice&limit=100&names=1",
        "search_text": "/api/search?q=invoice&limit=100",
        "search_two": "/api/search?q=coffee%20milk&limit=100",
        "search_short": "/api/search?q=im&limit=100",
        "preview_big_log": "/api/preview?p=Odd%20names/big-log.txt",
    }
    try:
        for k, p in paths.items():
            runs = [_get(port, p) for _ in range(3)]
            out[k] = {"ms": min(r[0] for r in runs), "kb": round(runs[0][1] / 1024, 1), "code": runs[0][2]}
    finally:
        srv.shutdown()
        srv.server_close()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--measure-only", action="store_true")
    a = ap.parse_args()
    root = Path(a.folder)
    root.mkdir(parents=True, exist_ok=True)
    if not a.measure_only:
        if any(root.iterdir()):
            print("Give an empty folder.", file=sys.stderr)
            return 2
        t = time.monotonic()
        made = make(root, a.scale)
        print(json.dumps({"generate_s": round(time.monotonic() - t, 1), **made}), file=sys.stderr)
    print(json.dumps(measure(root), indent=1))
    return 0


if __name__ == "__main__":
    os.nice(5)
    sys.exit(main())
