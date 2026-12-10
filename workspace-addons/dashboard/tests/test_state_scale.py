"""Timing: the dashboard's first answer with 10,000 tickets, cold and after a restart (ORCH-3569).

The owner's workspace has about 6,000 tickets (1.7 GB); after a dashboard restart the first load took minutes.
This builds a workspace of 10,000 realistic tickets (most finished with a long history, some open with questions)
and times /api/state on a fresh server: the very first start (no index yet), a restart (index kept) and a warm
answer. CI machines differ in speed, so every time is divided by the time this machine takes to read and parse the
same ticket files once (the "read" yardstick). The test fails only when a ratio grows more than 30 % over the
ratio in BASELINE, so a real slowdown shows and a slow runner does not. Every start runs in its own process (a
restart keeps only what is on disk, no in-memory copy). After a deliberate change of the state build, measure again
(`ORCH_STATE_SCALE_PRINT=1`) and write the new ratios here, with the reason."""

import json
import os
import subprocess
import sys
import time

import pytest

N = 10_000
HEADROOM = 1.3  # fail on more than 30 % slower than the baseline ratio
# ratio = best-of-3 seconds / best-of-3 seconds of the read yardstick. 10 Dec 2026, develop machine (12 cores,
# load 8-12), each start in its own process, answers gzipped: read 0.36-0.43 s, first start 3.4-3.8 s, restart
# 1.5-1.7 s, warm 0.22-0.27 s (gzipped whole each time: ORCH-3569 step 7 keeps the compressed bytes per revision).
BASELINE = {
    "first": 10.3,
    "restart": 4.5,
    "warm": 0.75,
}  # ratios measured 8.8-10.3, 3.9-4.5, 0.62-0.72 (4 runs)
FLOOR = (
    0.25  # seconds: an answer faster than this always passes, so scheduler noise cannot fail a fast answer
)


def _ticket(i: int) -> dict:
    open_one = i % 10 == 0
    t = {
        "id": f"t_s{i:07d}",
        "key": f"ORCH-{i}",
        "title": f"Ticket {i}: the dashboard page and its add-on",
        "status": ("waiting" if i % 20 == 0 else "active") if open_one else ("done" if i % 7 else "dropped"),
        "created_at": f"2026-{1 + i % 11:02d}-{1 + i % 27:02d}T09:00:00Z",
        "updated_at": f"2026-{1 + i % 11:02d}-{1 + i % 27:02d}T10:{i % 60:02d}:00Z",
        "note": f"Owner note {i}: the page should show the review cards and load fast over the private address.",
        "checklist": [
            {
                "id": f"c{n}",
                "text": f"Step {n} of ticket {i}",
                "done": not open_one or n < 3,
                "evidence": [
                    {
                        "type": "note",
                        "ref": f"ran the tests of step {n}, exit 0",
                        "by": "agent:claude",
                        "at": "2026-11-18T10:00:00Z",
                    }
                ]
                if n < 3
                else [],
            }
            for n in range(8)
        ],
        "questions": [],
        "history": [
            {
                "at": f"2026-11-{1 + n % 28:02d}T{n % 24:02d}:{i % 60:02d}:00Z",
                "by": "agent:claude",
                "text": f"Line {n} of ticket {i}: checked the page and ran the tests (exit 0).",
            }
            for n in range(30)
        ],
        "refs": [{"kind": "pr", "url": f"https://github.com/o/r/pull/{i}"}] if i % 3 == 0 else [],
    }
    if i % 20 == 0:
        t["questions"] = [
            {
                "id": "q1",
                "text": f"Which way for ticket {i}?",
                "options": ["A", "B"],
                "recommend": "A",
                "asked_at": "2026-12-01T10:00:00Z",
                "answer": None,
            }
        ]
    return t


@pytest.fixture(scope="module")
def big_ws(tmp_path_factory):
    root = tmp_path_factory.mktemp("scale") / "Big"
    tdir = root / ".orch" / "tickets"
    tdir.mkdir(parents=True)
    for i in range(N):
        (tdir / f"t_s{i:07d}.json").write_text(json.dumps(_ticket(i)))
    return root


def _read_yardstick(root) -> float:
    """Seconds to read and parse every ticket file once: the speed of this machine and its disk."""
    best = None
    for _ in range(3):
        t = time.perf_counter()
        for p in (root / ".orch" / "tickets").glob("*.json"):
            json.loads(p.read_bytes())
        d = time.perf_counter() - t
        best = d if best is None else min(best, d)
    return best


START = """
import gzip, json, sys, threading, time, urllib.request
from pathlib import Path
from orch_dashboard import server
from orch_dashboard.server import make_server
server.Handler._signed_in = lambda self: True  # as conftest: this test's own browser is signed in
srv = make_server(Path(sys.argv[1]), 0)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_address[1]}/api/state"
out = []
for _ in range(2):
    t = time.perf_counter()
    req = urllib.request.Request(url, headers={"Accept-Encoding": "gzip"})  # as a browser asks: compressed
    with urllib.request.urlopen(req, timeout=300) as r:
        body = r.read()
        json.loads(gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body)
    out.append(time.perf_counter() - t)
srv.shutdown()
srv.server_close()
print(json.dumps(out))
"""


def _start(root) -> tuple[float, float]:
    """A dashboard started in its own process: seconds to its first /api/state answer, then to a second (warm)."""
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))  # the same orch as this test
    done = subprocess.run(
        [sys.executable, "-c", START, str(root)],
        capture_output=True,
        text=True,
        timeout=600,
        env=env,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    first, warm = json.loads(done.stdout.strip().splitlines()[-1])
    return first, warm


def test_first_answer_with_ten_thousand_tickets(big_ws):
    index = big_ws / ".orch" / "run" / "ticket-index.json"  # the core's ticket index (orch.ticketindex)
    firsts, restarts, warms, yards = [], [], [], []
    for _ in range(3):  # best of 3 for each: a busy runner slows single runs, rarely all three
        yards.append(_read_yardstick(big_ws))
        index.unlink(missing_ok=True)
        firsts.append(_start(big_ws)[0])  # no index: the very first start in this workspace
        restart, warm = _start(big_ws)  # the index is kept: a dashboard restart
        restarts.append(restart)
        warms.append(warm)
    yard = min(yards)
    got = {"first": min(firsts), "restart": min(restarts), "warm": min(warms)}
    ratios = {k: v / yard for k, v in got.items()}
    if os.environ.get("ORCH_STATE_SCALE_PRINT"):
        print(
            f"\nread yardstick {yard:.2f} s ({os.cpu_count()} cores); "
            + ", ".join(f"{k} {got[k]:.2f} s = {ratios[k]:.2f}" for k in got)
        )
    slow = {k: round(ratios[k], 2) for k in got if got[k] > max(BASELINE[k] * HEADROOM * yard, FLOOR)}
    assert not slow, (
        f"/api/state with {N} tickets is more than 30 % slower than the baseline: {slow} vs {BASELINE} "
        f"(times {got}, read yardstick {yard:.2f} s, {os.cpu_count()} cores)"
    )
