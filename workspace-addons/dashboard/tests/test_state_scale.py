"""Timing: the dashboard's first answer with 10,000 tickets, cold and after a restart (ORCH-3569).

The owner's workspace has about 6,000 tickets (1.7 GB); after a dashboard restart the first load took minutes.
This builds a workspace of 10,000 realistic tickets (most finished with a long history, some open with questions)
and times /api/state on a fresh server: the very first start (no index yet), a restart (index kept) and a warm
answer. CI machines differ in speed, so every time is divided by the time this machine takes to read and parse the
same ticket files once (the "read" yardstick).

Two bars. In every test run (CI runs it next to other test workers and in the clock jobs, where one start took 6 s
at a read yardstick of 0.2 s) it fails only on fixed CEILINGS that catch the class of bug the owner hit (a first
load of minutes), never on runner noise. The strict bar, a ratio more than 30 % over BASELINE, only runs alone:
`ORCH_STATE_SCALE_STRICT=1` (by hand, before and after a change of the state build); shared CI runners swung
3.7 -> 30 on the same code (13 Dec). Every start runs in its own process (a restart keeps only what is on disk, no
in-memory copy). After a deliberate change of the state build, measure again (`ORCH_STATE_SCALE_PRINT=1`) and
write the new ratios here, with the reason."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

# Not at CI's fake clock (clock.yml, ORCH-6826): these measure time, no date decides them, and libfaketime 0.9.10
# slows every clock call and can hang a child for good (ORCH-3225). Once at 22:30 the hang test outlived the job's
# 120 s per test, which kills the worker and hides where it stood. They run at the real clock in addons.yml.
pytestmark = pytest.mark.skipif(
    "faketime" in os.environ.get("LD_PRELOAD", ""), reason="a timing test, not run at the fake clock"
)

N = 10_000
HEADROOM = 1.3  # fail on more than 30 % slower than the baseline ratio
# A start reads ticket files on several threads, the yardstick on one: on a runner with few cores the start gains
# less, so its ratio is higher and swings between runs (4-core CI: restart 7.3 on 10 Dec, 9.0 on 13 Dec with the
# same code as 3.7-4.2 here; first 11.5-12.2 against 7.7). Below 8 cores the start ratios get this much more room;
# the bar still catches the minutes-long first load of 9 Dec (a ratio in the hundreds).
FEW_CORES_HEADROOM = 3.0
# ratio = best-of-2 seconds / best-of-3 seconds of the read yardstick. 10 Dec 2026, develop machine (12 cores,
# load 6-9), the core in the server's process as in a real start, each start its own process, answers gzipped:
# read 0.34-0.44 s, first start 2.6-3.4 s, restart 1.4-1.6 s, warm 0.04-0.05 s (live state 620 KB).
BASELINE = {
    "first": 7.7,
    "restart": 4.2,
    "warm": 0.12,
}  # ratios measured 6.8-7.7, 3.7-4.15, 0.10-0.11 (6 runs)
# seconds at 10,000 tickets, the bar of every test run: about 2.5x the slowest shared CI run seen (27 Dec, 4 cores
# next to other test workers: first 17.6 s, restart 15.4 s at a read yardstick of 0.39 s; warm 0.06 s), far under
# the minutes of 9 Dec.
CEILING = {"first": 45.0, "restart": 40.0, "warm": 1.0}
STRICT = os.environ.get("ORCH_STATE_SCALE_STRICT") == "1"
FLOOR = (
    0.25  # seconds: an answer faster than this always passes, so scheduler noise cannot fail a fast answer
)


EXAMPLE = Path(__file__).resolve().parents[3] / "contracts" / "review" / "ticket.example.json"


def _ticket(i: int, base: dict) -> dict:
    """A ticket in the shape `orch` writes (the contract's example), varied like the owner's workspace (6,000
    tickets, about 90 open, 300 in the live state): 1 in 50 open, 1 in 100 asks a question, the rest closed."""
    open_one = i % 50 == 0
    t = json.loads(json.dumps(base))
    t.update(
        id=f"t_s{i:07d}",
        title=f"Ticket {i}: the dashboard page and its add-on",
        status=("waiting" if i % 100 == 0 else "active") if open_one else ("done" if i % 7 else "dropped"),
        revision=1 + i % 9,
        created_at=f"2026-{1 + i % 11:02d}-{1 + i % 27:02d}T09:00:00Z",
        updated_at=f"2026-{1 + i % 11:02d}-{1 + i % 27:02d}T10:{i % 60:02d}:00Z",
        waiting_on={"kind": "question", "ref": "q1"} if i % 100 == 0 else None,
        ext={},
    )
    t["checklist"] = [
        {
            "id": f"c{n}",
            "text": f"Step {n} of ticket {i}",
            "done": not open_one or n < 3,
            "evidence": [{"type": "note", "ref": f"ran the tests of step {n}, exit 0"}] if n < 3 else [],
        }
        for n in range(8)
    ]
    t["questions"] = [{**base["questions"][0], "text": f"Which way for ticket {i}?"}] if i % 100 == 0 else []
    if not open_one:
        t["closed_at"] = t["updated_at"]
    t["history"] = [
        {
            "at": f"2026-11-{1 + n % 28:02d}T{n % 24:02d}:{i % 60:02d}:00Z",
            "by": "agent:claude",
            "text": f"Line {n} of ticket {i}: checked the page and ran the tests (exit 0).",
        }
        for n in range(30)
    ]
    return t


@pytest.fixture(scope="module")
def big_ws(tmp_path_factory):
    root = tmp_path_factory.mktemp("scale") / "Big"
    tdir = root / ".orch" / "tickets"
    tdir.mkdir(parents=True)
    base = json.loads(EXAMPLE.read_text())
    for i in range(N):
        (tdir / f"t_s{i:07d}.json").write_text(json.dumps(_ticket(i, base)))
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
from orch_dashboard.data import SELF
from orch_dashboard.server import make_server
server.Handler._signed_in = lambda self: True  # as conftest: this test's own browser is signed in
srv = make_server(Path(sys.argv[1]), 0, SELF)  # as the real server: the core in this process
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_address[1]}/api/state"
out = []
for n in range(4):  # the first answer, then three warm ones as a page asks again a moment later
    if n:
        time.sleep(0.3)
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
    """A dashboard started in its own process: seconds to its first /api/state answer, then the best of three warm
    answers a moment later."""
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
    first, *warm = json.loads(done.stdout.strip().splitlines()[-1])
    return first, min(warm)


def test_first_answer_with_ten_thousand_tickets(big_ws):
    index = big_ws / ".orch" / "run" / "ticket-index.json"  # the core's ticket index (orch.ticketindex)
    firsts, restarts, warms, yards = [], [], [], []
    for _ in range(2):  # best of 2 for each: a busy runner slows single runs, rarely both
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
    if not STRICT:  # a shared runner: only the fixed ceilings
        slow = {k: round(got[k], 2) for k in got if got[k] > CEILING[k]}
        assert not slow, (
            f"/api/state with {N} tickets took longer than the ceiling: {slow} s vs {CEILING} "
            f"(times {got}, ratios {ratios}, read yardstick {yard:.2f} s, {os.cpu_count()} cores)"
        )
        return
    room = {k: HEADROOM for k in got}
    if (os.cpu_count() or 1) < 8:
        room.update(first=FEW_CORES_HEADROOM, restart=FEW_CORES_HEADROOM)
    slow = {k: round(ratios[k], 2) for k in got if got[k] > max(BASELINE[k] * room[k] * yard, FLOOR)}
    assert not slow, (
        f"/api/state with {N} tickets is slower than the baseline allows: {slow} vs {BASELINE} (room {room}) "
        f"(times {got}, read yardstick {yard:.2f} s, {os.cpu_count()} cores)"
    )


NEVER_STUCK = """
import json, sys, threading, time, urllib.request
from pathlib import Path
from orch_dashboard import look, server
from orch_dashboard.data import SELF
server.Handler._signed_in = lambda self: True
if sys.argv[2] == "hangs":  # a connected server that never answers, for good
    look.load_look = lambda *a, **kw: time.sleep(3600)
srv = server.make_server(Path(sys.argv[1]), 0, SELF)
server.warm(srv)  # as the real start: the last run's copy first, then the build
threading.Thread(target=srv.serve_forever, daemon=True).start()
t = time.perf_counter()
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/state", timeout=60) as r:
        state = json.loads(r.read())
except OSError:  # no page within a minute
    print(json.dumps({"first": 60, "tickets": 0, "built": False}), flush=True)
    import os
    os._exit(0)
first = time.perf_counter() - t
while not srv.state_cache.built_began and time.perf_counter() - t < 100:
    time.sleep(0.05)
built = bool(srv.state_cache.built_began)
saved = Path(sys.argv[1]) / ".orch" / "run" / "dashboard" / "last-state.gz"
while not saved.is_file() and time.perf_counter() - t < 110:  # kept beside the page, for the next start
    time.sleep(0.05)
print(json.dumps({"first": first, "tickets": len(state["tickets"]), "built": built}), flush=True)
import os
os._exit(0)  # the part still hangs
"""


def _first_page(root, part: str) -> dict:
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
    done = subprocess.run(
        [sys.executable, "-c", NEVER_STUCK, str(root), part],
        capture_output=True,
        text=True,
        timeout=240,
        env=env,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


# ORCH-6428: the owner's limit is 2 s; measured 0.2-0.5 s with 6,300 tickets. The bar leaves a slow shared runner 40x of
# that. It is no matter of speed: without the limits the page never comes while a part hangs (the request gives up after 60 s).
FIRST_PAGE_CEILING = 20.0


def test_the_first_page_comes_after_a_restart_an_update_and_an_addon_change_while_a_part_hangs(big_ws):
    import gzip

    saved = big_ws / ".orch" / "run" / "dashboard" / "last-state.gz"
    on = big_ws / ".orch" / "addons.json"
    assert _first_page(big_ws, "works")["built"]
    took = {}
    took["restart"] = _first_page(big_ws, "hangs")
    doc = json.loads(gzip.decompress(saved.read_bytes()))
    saved.write_bytes(gzip.compress(json.dumps({**doc, "code": "the version before"}).encode()))
    took["update"] = _first_page(big_ws, "hangs")
    on.write_text('{"active": {}}\n')
    took["add-on change"] = _first_page(big_ws, "hangs")
    assert all(x["tickets"] and x["built"] for x in took.values()), took
    assert max(x["first"] for x in took.values()) < FIRST_PAGE_CEILING, took
    if os.environ.get("ORCH_STATE_SCALE_PRINT"):
        print(f"\nfirst page: { {k: round(v['first'], 2) for k, v in took.items()} }")
