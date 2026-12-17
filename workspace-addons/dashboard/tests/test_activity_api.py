"""ORCH-4231: GET /api/activity, the workspace's activity since a time (JSON) and live (server-sent events).
The refusal without the sign-in is covered for every /api/ read by test_signin_reads. Needs orch importable."""

import http.client
import json
import time

import pytest

pytest.importorskip("orch")
from orch import tickets

from orch_dashboard import activity

from .test_signin_reads import call, live, sign_in  # noqa: F401 - live is the fixture

pytestmark = pytest.mark.real_signin


def _h(port, ck):
    return {"Host": f"127.0.0.1:{port}", "Sec-Fetch-Site": "same-origin", "Cookie": ck}


def test_the_owner_reads_the_activity_since_a_time(live):  # noqa: F811
    root, port = live
    t = tickets.create(root, "Fix the login page", "human:Severin")
    tickets.set_status(root, t["id"], "active", "agent:claude")
    ck = sign_in(root, port)
    st, _, body = call(port, "GET", "/api/activity?since=10m", _h(port, ck))
    assert st == 200, body
    out = json.loads(body)
    assert out["schema"] == "orch.feed/1"
    texts = [e["text"] for e in out["events"]]
    assert "Claude moved it to Working" in texts and "Severin made the ticket" in texts
    st, _, body = call(port, "GET", f"/api/activity?since=10m&ticket={t['key']}", _h(port, ck))
    assert st == 200 and all(e["ticket"]["id"] == t["id"] for e in json.loads(body)["events"])


@pytest.mark.parametrize(
    "query", ["since=yesterday-ish", "since=" + "1" * 50, "ticket=../../etc", "ticket=t_ABC"]
)
def test_a_bad_time_or_ticket_is_refused_in_words(live, query):  # noqa: F811
    root, port = live
    ck = sign_in(root, port)
    st, _, body = call(port, "GET", "/api/activity?" + query, _h(port, ck))
    assert st == 400 and body.decode()[:1].isupper()


def test_follow_streams_new_lines_as_they_happen(live):  # noqa: F811
    root, port = live
    t = tickets.create(root, "Fix the login page", "human:Severin")
    ck = sign_in(root, port)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/api/activity?since=10m&follow=1", headers=_h(port, ck))
    r = conn.getresponse()
    assert r.status == 200 and r.getheader("Content-Type") == "text/event-stream"
    got = b""
    deadline = time.monotonic() + 8
    while b"made the ticket" not in got and time.monotonic() < deadline:
        got += r.fp.read1(4096)
    assert b"event: activity" in got and b"id: 20" in got  # the line's time: Last-Event-ID resumes there
    tickets.set_status(root, t["id"], "active", "agent:claude")
    while b"moved it to Working" not in got and time.monotonic() < deadline + 6:
        got += r.fp.read1(4096)
    assert got.count(b"made the ticket") == 1  # sent once, though every round reads two minutes back again
    assert b"moved it to Working" in got
    conn.close()


def test_others_never_see_phone_lines_and_only_their_own_signin_lines():
    answer = {
        "events": [
            {"id": "1", "kind": "step", "data": {}},
            {"id": "2", "kind": "phone", "data": {"about": "owner"}},
            {"id": "3", "kind": "signin", "data": {"about": "p_lea001"}},
            {"id": "4", "kind": "signin", "data": {"about": "p_max002"}},
        ]
    }
    assert [e["id"] for e in activity.for_viewer(answer, True, None)["events"]] == ["1", "2", "3", "4"]
    assert [e["id"] for e in activity.for_viewer(answer, False, None)["events"]] == ["1"]
    assert [e["id"] for e in activity.for_viewer(answer, False, "p_lea001")["events"]] == ["1", "3"]


def test_the_stream_sends_each_event_once_pings_and_says_a_problem(monkeypatch):
    calls = []
    answers = [
        {"events": [{"id": "a", "at": "2026-12-16T10:00:00Z", "kind": "step"}]},
        None,
        {
            "events": [
                {"id": "a", "at": "2026-12-16T10:00:00Z", "kind": "step"},
                {"id": "b", "at": "2026-12-16T10:00:05Z", "kind": "phone"},
            ]
        },
    ]

    def fake_read(orch_bin, root, since, ticket):
        calls.append(since)
        return answers[min(len(calls) - 1, 2)]

    monkeypatch.setattr(activity, "read", fake_read)
    out = []
    mono = {"t": 0.0}

    def sleep(s):
        mono["t"] += s

    activity.stream(
        "orch",
        "/w",
        "10m",
        None,
        lambda a: activity.for_viewer(a, False, None),
        out.append,
        lambda: len(calls) >= 12,
        sleep=sleep,
        clock=lambda: mono["t"],
    )
    text = b"".join(out).decode()
    assert text.count('"id": "a"') == 1  # once, though every round has it
    assert '"id": "b"' not in text  # a phone line: not for this viewer
    assert text.count("event: problem") == 1  # said once while it lasts
    assert ": ping" in text
    assert calls[0] == "10m" and calls[1].endswith("Z")  # after the first round: a time two minutes back


def test_parallel_followers_share_one_read(monkeypatch):
    n = {"reads": 0}

    def fake_run(orch_bin, args, root, timeout=5.0):
        n["reads"] += 1
        return {"events": []}

    monkeypatch.setattr(activity, "run_orch", fake_run)
    activity._shared.clear()
    for _ in range(5):
        activity.read("orch", "/w", "10m", None)
    assert n["reads"] == 1
