"""Timing: the dashboard's first answer with 10,000 tickets, cold and after a restart (ORCH-3569).

The owner's workspace has about 6,000 tickets (1.7 GB); after a dashboard restart the first load took minutes.
This builds a workspace of 10,000 realistic tickets (most finished with a long history, some open with questions)
and times /api/state on a fresh server: the very first start (no index yet), a restart (index kept) and a warm
answer. CI machines differ in speed, so every time is divided by the time this machine takes to read and parse the
same ticket files once (the "read" yardstick). The test fails only when a ratio grows more than 30 % over the
ratio in BASELINE, so a real slowdown shows and a slow runner does not. After a deliberate change of the state
build, measure again (`ORCH_STATE_SCALE_PRINT=1`) and write the new ratios here, with the reason."""

import json
import os
import threading
import time
import urllib.request

import pytest

N = 10_000
HEADROOM = 1.3  # fail on more than 30 % slower than the baseline ratio
# ratio = seconds / seconds of the read yardstick (10 Dec 2026, develop machine, load 6-10: read 0.4-0.6 s,
# first start 3.5-4.7 s, restart 1.3-1.5 s, warm 0.04-0.07 s)
BASELINE = {"first": 9.0, "restart": 3.3, "warm": 0.1}  # measured 7.0-9.0, 2.2-3.3, 0.07-0.09 (4 runs)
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
    for _ in range(2):
        t = time.perf_counter()
        for p in (root / ".orch" / "tickets").glob("*.json"):
            json.loads(p.read_bytes())
        d = time.perf_counter() - t
        best = d if best is None else min(best, d)
    return best


def _first_answer(root) -> tuple[float, float]:
    """A fresh server: seconds to its first /api/state answer, then to a second (warm) one."""
    from orch_dashboard.server import make_server

    srv = make_server(root, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/api/state"
    try:
        out = []
        for _ in range(2):
            t = time.perf_counter()
            with urllib.request.urlopen(url, timeout=300) as r:
                json.loads(r.read())
            out.append(time.perf_counter() - t)
        return out[0], out[1]
    finally:
        srv.shutdown()
        srv.server_close()


def test_first_answer_with_ten_thousand_tickets(big_ws):
    yard = _read_yardstick(big_ws)
    first, _ = _first_answer(big_ws)  # no index yet: the very first start in this workspace
    restart, warm = min(_first_answer(big_ws) for _ in range(2))  # the index is kept: a dashboard restart
    got = {"first": first, "restart": restart, "warm": warm}
    ratios = {k: v / yard for k, v in got.items()}
    if os.environ.get("ORCH_STATE_SCALE_PRINT"):
        print(
            f"\nread yardstick {yard:.2f} s; "
            + ", ".join(f"{k} {got[k]:.2f} s = {ratios[k]:.2f}" for k in got)
        )
    allowed = {k: max(BASELINE[k] * HEADROOM * yard, FLOOR) for k in got}
    slow = {k: round(ratios[k], 2) for k in got if got[k] > allowed[k]}
    assert not slow, (
        f"/api/state with {N} tickets is more than 30 % slower than the baseline: {slow} vs {BASELINE} "
        f"(times {got}, read yardstick {yard:.2f} s)"
    )
