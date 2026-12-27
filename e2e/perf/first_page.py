"""The first page of a dashboard in a workspace as big as a real one (ORCH-6428): after a first start, a restart, an
update, an add-on change and a quiet time, while helpers write, and with a connected server that never answers.

usage: python e2e/perf/first_page.py <seeded workspace> [--json <file>]

Run it with the Python that has orch and orch_dashboard (or PYTHONPATH on a checkout's sources: the same script measures
an older one), ORCH_HOME a throwaway folder with ORCH_HOME_STRICT=1, on a workspace seed.py made:
  seed.py <ws> --tickets 6300 --sessions 8000 --record-files 288000
Each start is a process of its own. Prints a table: seconds to the first answer of /api/state, seconds until the copy
holds everything, and (when this version knows its parts) the seconds of each part."""

import argparse
import gzip
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def _serve(root: Path, case: str) -> dict:
    from orch_dashboard import server
    from orch_dashboard.data import SELF

    server.Handler._signed_in = lambda self: True  # this script's own requests are signed in
    srv = server.make_server(root, 0, SELF)
    cache = srv.state_cache
    began = time.perf_counter()
    server.warm(srv)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/api/state"

    def ask():
        t = time.perf_counter()
        with urllib.request.urlopen(url, timeout=300) as r:
            r.read()
        return time.perf_counter() - t

    def built():
        while not cache.built_began:
            time.sleep(0.02)

    out = {}
    if case in ("rest", "work"):
        built()
        time.sleep(1)
        files = sorted((root / ".orch" / "tickets").glob("t_*.json"))
        if case == "rest":  # nobody looked for minutes, helpers changed six tickets
            ask()
            for p in files[:6]:
                p.write_bytes(p.read_bytes() + b"\n")
            cache.requested -= 600
            began, before = time.perf_counter(), cache.built_began
            out["first"] = ask()
            while cache.built_began == before:
                time.sleep(0.02)
            out["whole"] = time.perf_counter() - began
        else:
            stop = threading.Event()

            def helper(n):
                while not stop.wait(0.5):
                    files[n].write_bytes(files[n].read_bytes() + b"\n")

            assert srv.revisions.join()
            for n in range(8):
                threading.Thread(target=helper, args=(n,), daemon=True).start()
            took = []
            while time.perf_counter() - began < 60 and len(took) < 60:
                took.append(ask())
                time.sleep(0.25)
            stop.set()
            out["first"], out["whole"] = max(took), None
    else:
        out["first"] = ask()
        built()
        out["whole"] = time.perf_counter() - began
        out["warm"] = min(ask() for _ in range(3))
    out["parts"] = dict(getattr(getattr(cache, "parts", None), "times", {}))
    time.sleep(1.5)  # the copy for the next start is written beside
    srv.shutdown()
    return out


def _start(root: Path, case: str) -> dict:
    r = subprocess.run(
        [sys.executable, __file__, str(root), "--case", case], capture_output=True, text=True, timeout=400, check=False
    )
    if r.returncode:
        raise SystemExit(f"{case}: {r.stderr[-1500:]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def _deaf_server(root: Path):
    """A connected server that takes the connection and never answers, as on 27 Dec."""
    s = socket.create_server(("127.0.0.1", 0), backlog=50)
    f = root / ".orch" / "secrets" / "relay.json"
    f.parent.mkdir(mode=0o700, exist_ok=True)
    f.write_text(json.dumps({"url": f"http://127.0.0.1:{s.getsockname()[1]}", "token": "t" * 40, "workspace": "ws_test"}))
    f.chmod(0o600)
    return s, f


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("workspace")
    ap.add_argument("--json")
    ap.add_argument("--case", help=argparse.SUPPRESS)
    a = ap.parse_args()
    root = Path(a.workspace).resolve()
    if a.case:
        out = _serve(root, a.case)
        print(json.dumps(out), flush=True)
        os._exit(0)  # no wait for a part that hangs on purpose
    from seed import MARK

    if os.environ.get("ORCH_HOME_STRICT") != "1" or not (root / ".orch" / MARK).is_file():
        raise SystemExit("Only a workspace seed.py made, in a throwaway home (ORCH_HOME, ORCH_HOME_STRICT=1).")
    run, on = root / ".orch" / "run", root / ".orch" / "addons.json"
    saved = run / "dashboard" / "last-state.gz"
    for f in (run / "ticket-index.json", saved):
        f.unlink(missing_ok=True)
    got = {"first start ever": _start(root, "start"), "restart": _start(root, "start")}
    doc = json.loads(gzip.decompress(saved.read_bytes()))
    saved.write_bytes(gzip.compress(json.dumps({**doc, "code": "the version before"}).encode()))
    got["after an update"] = _start(root, "start")
    kept = on.read_text() if on.is_file() else None
    on.write_text((kept or json.dumps({"active": {}})) + "\n")
    got["after an add-on change"] = _start(root, "start")
    got["after a quiet time"] = _start(root, "rest")
    got["8 helpers write (slowest answer)"] = _start(root, "work")
    deaf, f = _deaf_server(root)
    try:
        got["a server never answers"] = _start(root, "start")
    finally:
        f.unlink()
        deaf.close()
    print("| | First answer | Everything there |\n|---|---:|---:|")
    for k, v in got.items():
        print(f"| {k} | {v['first']:.2f} s | {'-' if v['whole'] is None else format(v['whole'], '.2f') + ' s'} |")
    print("\n| Part of the build | First start | Restart |\n|---|---:|---:|")
    cold, again = got["first start ever"]["parts"], got["restart"]["parts"]
    for n in sorted(cold, key=lambda n: -cold[n]):
        print(f"| {n} | {cold[n]:.2f} s | {again.get(n, 0):.2f} s |")
    if a.json:
        Path(a.json).write_text(json.dumps(got, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
