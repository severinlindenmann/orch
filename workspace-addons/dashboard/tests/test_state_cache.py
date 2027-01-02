import json
import threading
import time
import urllib.request

import pytest

from orch_dashboard import data, state_cache
from orch_dashboard.data import load_state


def _get(url):
    with urllib.request.urlopen(url) as r:
        return json.loads(r.read()), r.headers


def _post(url, body):
    from .test_act import post

    code, text, _h = post(url, body)
    assert code == 200, text
    return json.loads(text)


@pytest.fixture
def counted(monkeypatch):
    calls = []
    real = state_cache.load_state

    def counting(*a, **kw):
        calls.append(time.monotonic())
        return real(*a, **kw)

    monkeypatch.setattr(state_cache, "load_state", counting)
    return calls


def test_two_quick_gets_build_once(server, counted):
    a, _h1 = _get(server + "/api/state")
    b, h2 = _get(server + "/api/state")
    assert len(counted) == 1
    assert a["rev"] == b["rev"] and int(h2["X-State-Age-Ms"]) >= 0


def test_state_shape_unchanged(server, ws):
    got, _h = _get(server + "/api/state")
    direct = load_state(ws, with_settings=True)
    assert got.keys() == direct.keys()
    # settings.copies_disk is measured in the background (it can arrive between two reads), so `rev` may differ
    assert got["settings"].keys() == direct["settings"].keys()
    for k in direct.keys() - {"now", "rev", "settings"}:
        assert got[k] == direct[k], k


def test_first_build_is_single_flight(ws, counted):
    cache = state_cache.StateCache(ws, None)
    threads = [threading.Thread(target=cache.get) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(counted) == 1


def test_ticket_change_triggers_rebuild(server, ws):
    first, _h = _get(server + "/api/state")
    f = ws / ".orch" / "tickets" / "t_7k3f9q.json"
    t = json.loads(f.read_text())
    t["title"] = "Changed on disk"
    f.write_text(json.dumps(t))
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        s, _h = _get(server + "/api/state")
        if any(x["title"] == "Changed on disk" for x in s["tickets"]):
            assert s["rev"] != first["rev"]
            return
        time.sleep(0.1)
    pytest.fail("the ticket change never reached /api/state")


def test_failed_rebuild_keeps_old_copy(ws, monkeypatch):
    cache = state_cache.StateCache(ws, None)
    old, _age = cache.get()
    monkeypatch.setattr(state_cache, "load_state", lambda *a, **kw: 1 / 0)
    cache.at -= 10
    cache.get()
    deadline = time.monotonic() + 2
    while cache.busy and time.monotonic() < deadline:
        time.sleep(0.01)
    s, age = cache.get()
    assert s["rev"] == old["rev"] and age >= 10


def test_post_act_replaces_the_copy(act_server, monkeypatch):
    _get(act_server + "/api/state")
    marker = {"n": 0}
    real = load_state

    def fresh(*a, **kw):
        s = real(*a, **kw)
        if kw.get("fresh"):
            marker["n"] += 1
            s["skipped"] = 100 + marker["n"]
        return s

    import orch_dashboard.server as server_mod

    monkeypatch.setattr(server_mod, "load_state", fresh)
    reply = _post(act_server, {"op": "log", "args": {"ticket": "t_7k3f9q", "text": "hi"}})
    after, _h = _get(act_server + "/api/state")
    assert after["skipped"] == reply["skipped"] == 101


def test_parallel_load_state_matches_serial(ws, monkeypatch):
    from concurrent.futures import Future

    class Serial:  # runs each job at submit time: the old, one-after-the-other order
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def submit(self, fn, *a, **kw):
            f = Future()
            try:
                f.set_result(fn(*a, **kw))
            except Exception as e:  # noqa: BLE001 - handed to the Future, as the pool does
                f.set_exception(e)
            return f

    monkeypatch.setattr(data, "copies_disk", lambda root: None)  # measured in the background: not stable
    parallel = load_state(ws, with_settings=True)
    monkeypatch.setattr(data, "ThreadPoolExecutor", Serial)
    serial = load_state(ws, with_settings=True)
    assert parallel["rev"] == serial["rev"]
    assert {k: v for k, v in parallel.items() if k != "now"} == {
        k: v for k, v in serial.items() if k != "now"
    }


def test_worker_exception_propagates(ws, monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError("chat broke")

    monkeypatch.setattr(data, "load_chat", boom)
    with pytest.raises(RuntimeError, match="chat broke"):
        load_state(ws, with_settings=True)


def test_changed_ticket_file_is_rebuilt_in_the_background(server, ws, counted):
    """A changed file never makes the request wait for a build: the answer comes from the copy at once and one
    background build follows (report r-1116-1940-ws: every answer was built in its request, 3 to 20 s)."""
    _get(server + "/api/state")
    n = len(counted)
    tickets = ws / ".orch" / "tickets"
    (tickets / "t_zzzzzz.json").write_text("{}")
    _get(server + "/api/state")
    deadline = time.monotonic() + 5
    while len(counted) == n and time.monotonic() < deadline:
        time.sleep(0.02)
    assert len(counted) == n + 1, "one background build after the change"


def test_pages_are_told_only_when_the_new_copy_is_ready(ws, monkeypatch):
    """The event stream announces a change once the copy holds it, so the one fetch it causes gets the change."""
    from orch_dashboard import events

    revisions = events.Revisions(ws)
    cache = state_cache.StateCache(ws, None, revisions)
    cache.get()
    told = []
    real_publish = revisions.publish

    def publish(rev):
        told.append(any(t.get("title") == "Changed on disk" for t in cache.state["tickets"]))
        real_publish(rev)

    monkeypatch.setattr(revisions, "publish", publish)
    # The watcher rests a multiple of what one look took: on a busy computer a change made just after the first
    # look was seen only after more than 5 s (red clock job on develop 34115a6b). This test is about the order,
    # not the speed: the shortest rest, and a long limit that only a broken watcher reaches.
    monkeypatch.setattr(events, "REST_FACTOR", 0)
    monkeypatch.setattr(events, "QUIET_FACTOR", 0)
    assert revisions.join()
    try:
        f = ws / ".orch" / "tickets" / "t_7k3f9q.json"
        t = json.loads(f.read_text())
        t["title"] = "Changed on disk"
        f.write_text(json.dumps(t))
        deadline = time.monotonic() + 30
        while not told and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        revisions.leave()
        revisions.close()
        cache.close()
    assert told, "the stream never spoke about the change"
    assert all(told), "the stream spoke before the copy held the change"


def test_fresh_flag_always_rebuilds(server, counted):
    _get(server + "/api/state")
    n = len(counted)
    _get(server + "/api/state?fresh=1")
    assert len(counted) == n + 1


@pytest.mark.parametrize("change", ["question", "run"])
def test_outside_change_reaches_open_page_before_slow_full_build(act_server, ws, monkeypatch, change):
    tid = "t_7k3f9q"
    claim = ws / ".orch/run/tickets" / f"{tid}.json"
    path = ws / ".orch/tickets" / f"{tid}.json"
    claim.parent.mkdir(parents=True, exist_ok=True)

    def read(_bin, args, root, **kw):
        if args[:2] == ["ticket", "show"]:
            return json.loads(path.read_text())
        if args[:2] == ["run", "status"]:
            return {"runs": {tid: json.loads(claim.read_text())} if claim.exists() else {}}
        if args == ["needs", "--json"]:
            return [{"ticket": tid, "text": q["text"]} for q in json.loads(path.read_text())["questions"]]
        return None

    monkeypatch.setattr(data, "run_orch", read)
    _get(act_server + "/api/state")
    release, finished = threading.Event(), threading.Event()
    real = data.load_settings

    def slow_settings(*args):
        release.wait(7)
        finished.set()
        return real(*args)

    monkeypatch.setattr(data, "load_settings", slow_settings)
    with urllib.request.urlopen(act_server + "/api/events", timeout=12) as stream:

        def revision():
            assert stream.readline() == b"event: rev\n"
            line = stream.readline()
            assert stream.readline() == b"\n"
            return line

        initial = revision()
        began = time.monotonic()
        if change == "run":
            claim.write_text(json.dumps({"running": True, "claim": {"mode": "live"}}))
        else:
            ticket = json.loads(path.read_text())
            ticket["questions"].append({"id": "q2", "text": "New outside question?", "answer": None})
            path.write_text(json.dumps(ticket))
        try:
            quick = revision()
            assert quick != initial
            state, _ = _get(act_server + "/api/state")
            if change == "run":
                assert state["runs"][tid]["running"]
            else:
                row = next(t for t in state["tickets"] if t["id"] == tid)
                assert row["questions"][-1]["text"] == state["needs"][-1]["text"] == "New outside question?"
            assert not finished.is_set(), f"change waited {time.monotonic() - began:.2f}s for Settings"
        finally:
            release.set()
        assert revision() != quick and finished.is_set()


def test_two_clicks_at_once_keep_both_quick_changes(ws):
    """ORCH-2034: several tickets changed together from the list: each click's quick copy builds on the other's."""
    cache = state_cache.StateCache(ws, None)
    ids = [t["id"] for t in cache.get()[0]["tickets"][:2]]
    cache.kick = lambda *a, **kw: None  # no full build in between: only the two quick copies count
    both = threading.Barrier(2, timeout=5)

    def change(tid):
        def apply(held):
            try:
                both.wait(0.3)  # without the lock both read the same old copy here
            except threading.BrokenBarrierError:
                pass
            return {
                **held,
                "tickets": [{**t, "seen": True} if t["id"] == tid else t for t in held["tickets"]],
            }

        cache.patch(apply)

    threads = [threading.Thread(target=change, args=(tid,)) for tid in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    held = {t["id"]: t for t in cache.state["tickets"]}
    assert all(held[tid].get("seen") for tid in ids)
    cache.close()


def test_the_safety_refresh_comes_less_often_after_a_costly_build(ws, monkeypatch):
    """ORCH-2687: with a page open, a 10,000-ticket workspace rebuilt its whole state every 120 s (30 processor
    seconds each). The refresh nobody asked for now waits SAFETY_COST times the last build; a small workspace
    keeps the 120 s, and a changed file still builds at once."""

    class Watcher:
        mark = "a"

        def fingerprint(self):
            return self.mark

        current = fingerprint

    cache = state_cache.StateCache(ws, None, Watcher())
    kicks = []
    monkeypatch.setattr(cache, "kick", lambda *a, **kw: kicks.append(kw))
    try:
        cache.get()
        assert cache.took >= 0 and cache._safety_age() == state_cache.SAFETY_AGE  # a quick build: as before
        cache.at -= state_cache.SAFETY_AGE + 1
        cache.get()
        assert len(kicks) == 1
        cache.took = 30.0  # the build of a big workspace
        assert cache._safety_age() == 30.0 * state_cache.SAFETY_COST > state_cache.SAFETY_AGE
        cache.get()
        assert len(kicks) == 1, "an old copy within the longer limit must not start a build"
        cache.revisions.mark = "b"  # a file changed: the build starts whatever the copy's age
        cache.get()
        assert len(kicks) == 2
        cache.revisions.mark = "a"
        cache.at -= 30.0 * state_cache.SAFETY_COST
        cache.get()
        assert len(kicks) == 3
    finally:
        cache.close()


def test_a_page_nobody_uses_is_refreshed_less_often_until_the_next_click(ws, monkeypatch):
    """ORCH-5790: at rest the refresh nobody asked for was nearly all the dashboard did."""

    class Watcher:
        mark = "a"

        def fingerprint(self):
            return self.mark

        current = fingerprint

    cache = state_cache.StateCache(ws, None, Watcher())
    kicks = []
    monkeypatch.setattr(cache, "kick", lambda *a, **kw: kicks.append(kw))
    try:
        cache.get()
        cache.took = 0.5
        cache.clicked -= state_cache.IDLE_AFTER + 1
        assert cache._safety_age() == state_cache.SAFETY_AGE  # a small workspace: as before
        cache.took = 30.0
        cache.at -= 30.0 * state_cache.SAFETY_COST + 1
        cache.get()
        assert not kicks, "nobody uses the page and nothing changed: no build yet"
        cache.revisions.mark = "b"  # a changed file does not wait for it
        cache.get()
        assert len(kicks) == 1
        cache.revisions.mark = "a"
        cache.active()  # a click: the old copy is due at once
        cache.get()
        assert len(kicks) == 2
    finally:
        cache.close()


def _new_ticket(ws, tid, title):
    src = json.loads((ws / ".orch" / "tickets" / "t_7k3f9q.json").read_text())
    src.update(id=tid, title=title)
    (ws / ".orch" / "tickets" / f"{tid}.json").write_text(json.dumps(src))


def _titles(state):
    return {t.get("title") for t in state["tickets"]}


def test_first_request_after_the_warm_build_holds_a_ticket_made_since(ws, monkeypatch):
    """ORCH-3504 (Windows walk R75): `orch init --recommended` started the dashboard, its warm build ran before the
    first ticket existed, and the first page request got that old copy (No tickets yet for 3-5 s). The first
    request waits for one build when the files changed since the warm copy."""
    from orch_dashboard import events

    revisions = events.Revisions(ws)
    cache = state_cache.StateCache(ws, None, revisions)
    try:
        cache.get(request=False)  # the start's warm build (server.warm)
        real, patched = state_cache.load_state, []
        real_patch = state_cache.patch_ticket
        monkeypatch.setattr(state_cache, "load_state", lambda *a, **kw: (time.sleep(2), real(*a, **kw))[1])
        monkeypatch.setattr(state_cache, "patch_ticket", lambda *a: patched.append(a[-1]) or real_patch(*a))
        _new_ticket(ws, "t_madelater1", "Made after init")
        began = time.monotonic()
        state, _age = cache.get()
        again, _age = cache.get()  # a second request at once
        assert "Made after init" in _titles(state) and "Made after init" in _titles(again)
        # neither waited for a whole build, and the ticket was read once (ORCH-4802)
        assert time.monotonic() - began < 1.5 and patched == ["t_madelater1"]
    finally:
        revisions.close()
        cache.close()


def test_first_request_after_a_rest_holds_a_ticket_made_while_it_rested(ws, monkeypatch):
    from orch_dashboard import events

    revisions = events.Revisions(ws)
    cache = state_cache.StateCache(ws, None, revisions)
    try:
        cache.get()
        cache.requested -= events.ATTENTION + 1  # nobody asked for longer than the watcher's attention
        _new_ticket(ws, "t_madelater2", "Made while it rested")
        state, _age = cache.get()
        assert "Made while it rested" in _titles(state)
    finally:
        revisions.close()
        cache.close()


def test_first_request_after_a_rest_with_nothing_changed_waits_for_no_build(ws, counted):
    from orch_dashboard import events

    revisions = events.Revisions(ws)
    cache = state_cache.StateCache(ws, None, revisions)
    try:
        cache.get(request=False)
        n = len(counted)
        cache.get()
        assert len(counted) == n
    finally:
        revisions.close()
        cache.close()


def test_a_slow_build_after_a_rest_is_waited_for_at_most_rest_wait(ws, monkeypatch):
    from orch_dashboard import events

    revisions = events.Revisions(ws)
    cache = state_cache.StateCache(ws, None, revisions)
    try:
        cache.get(request=False)
        real = state_cache.load_state
        monkeypatch.setattr(state_cache, "load_state", lambda *a, **kw: (time.sleep(2), real(*a, **kw))[1])
        monkeypatch.setattr(state_cache, "REST_WAIT", 0.2)
        for n in range(state_cache.REST_PATCH + 1):  # too many to read into the copy: the whole build
            _new_ticket(ws, f"t_madeslow{n}", "Slow")
        began = time.monotonic()
        state, _age = cache.get()
        assert time.monotonic() - began < 1.5, "the old copy after REST_WAIT, not the whole build"
        assert "Slow" not in _titles(state)
    finally:
        revisions.close()
        cache.close()


def test_a_few_changed_tickets_after_a_rest_are_on_the_first_page_without_a_whole_build(ws, monkeypatch):
    """ORCH-4802: the first page after a rest waited for a whole build (10-18 s on a big, busy computer). The
    few tickets that changed are read into the copy instead; the whole build follows on the event stream."""
    from orch_dashboard import events

    revisions = events.Revisions(ws)
    cache = state_cache.StateCache(ws, None, revisions)
    try:
        cache.get(request=False)
        real, built = state_cache.load_state, threading.Event()
        monkeypatch.setattr(
            state_cache, "load_state", lambda *a, **kw: (time.sleep(2), real(*a, **kw), built.set())[1]
        )
        _new_ticket(ws, "t_madelater6", "Made while away")
        src = ws / ".orch" / "tickets" / "t_7k3f9q.json"
        doc = json.loads(src.read_text())
        doc["title"] = "Renamed while away"
        src.write_text(json.dumps(doc))
        began = time.monotonic()
        state, _age = cache.get()
        assert time.monotonic() - began < 1.5 and not built.is_set()
        assert {"Made while away", "Renamed while away"} <= _titles(state)
        assert built.wait(10), "the whole build follows"
    finally:
        revisions.close()
        cache.close()


def test_a_changed_chat_after_a_rest_still_waits_for_the_whole_build(ws):
    from orch_dashboard import events

    revisions = events.Revisions(ws)
    cache = state_cache.StateCache(ws, None, revisions)
    try:
        cache.get(request=False)
        src = json.loads((ws / ".orch" / "tickets" / "t_7k3f9q.json").read_text())
        src.update(id="t_chatchat", title="Chat", general=True)
        (ws / ".orch" / "tickets" / "t_chatchat.json").write_text(json.dumps(src))
        state, _age = cache.get()
        assert "Chat" not in _titles(state)
    finally:
        revisions.close()
        cache.close()


def test_both_requests_of_a_loading_page_after_a_rest_hold_the_new_ticket(ws):
    """A page asks twice as it loads: the second request, a moment after the first, waits for the same build."""
    from orch_dashboard import events

    revisions = events.Revisions(ws)
    cache = state_cache.StateCache(ws, None, revisions)
    try:
        cache.get(request=False)
        _new_ticket(ws, "t_madelater4", "Asked twice")
        got = []
        threads = [threading.Thread(target=lambda: got.append(cache.get()[0])) for _ in range(2)]
        for t in threads:
            t.start()
            time.sleep(0.01)
        for t in threads:
            t.join(10)
        assert len(got) == 2 and all("Asked twice" in _titles(s) for s in got)
    finally:
        revisions.close()
        cache.close()


def test_a_failed_build_after_a_rest_does_not_hold_the_request(ws, monkeypatch):
    from orch_dashboard import events

    revisions = events.Revisions(ws)
    cache = state_cache.StateCache(ws, None, revisions)
    try:
        cache.get(request=False)

        def broken(*a, **kw):
            raise RuntimeError("build broke")

        monkeypatch.setattr(state_cache, "load_state", broken)
        _new_ticket(ws, "t_madelater5", "Broken build")
        began = time.monotonic()
        cache.get()  # the old copy, as soon as the build failed
        assert time.monotonic() - began < 5
    finally:
        revisions.close()
        cache.close()


def test_the_pause_line_follows_resume_without_a_new_build(ws, monkeypatch):
    """ORCH-3569: the Review page kept 'Automation is paused' hours after `orch resume`: the line came only with a
    full build, and on a busy workspace those were minutes apart. Now each served copy reads the one small file."""
    from orch import brake

    cache = state_cache.StateCache(ws, None, revisions=None)
    brake.pause(ws, "human:Owner", "Disk almost full: 10 GB free")
    cache._store(load_state(ws, with_settings=True), "sig")
    built = []
    monkeypatch.setattr(state_cache, "load_state", lambda *a, **k: built.append(1) or {})
    out, _ = cache._served()
    assert out["paused"] == {"reason": "Disk almost full: 10 GB free"}
    rev = out["rev"]
    brake.resume(ws, "human:Owner")
    out, _ = cache._served()
    assert out["paused"] is None and out["rev"] != rev  # a new revision: the open page takes the new copy
    brake.pause(ws, "human:Owner", "Again")
    out, _ = cache._served()
    assert out["paused"] == {"reason": "Again"}
    assert built == []  # no build was needed for any of it


def test_the_pause_line_goes_on_the_open_page_when_automation_is_resumed(server, ws):
    from orch import brake

    brake.pause(ws, "human:Owner", "Disk almost full: 10 GB free")
    got, _ = _get(server + "/api/state")
    assert got["paused"] == {"reason": "Disk almost full: 10 GB free"}
    brake.resume(ws, "human:Owner")
    got, _ = _get(server + f"/api/state?have={got['rev']}")
    assert got.get("paused", got.get("set", {}).get("paused")) is None
    full, _ = _get(server + "/api/state")
    assert full["paused"] is None


def test_a_snapshot_never_reads_the_pause_line(ws):
    from orch import brake

    cache = state_cache.StateCache(ws, None, revisions=None)
    cache._store(load_state(ws), "sig")  # a shared copy: no review, no pause line
    brake.pause(ws, "human:Owner", "x")
    out, _ = cache._served()
    assert out["paused"] is None


def test_a_poll_that_holds_the_paused_copy_gets_the_resume_in_its_delta(ws):
    """The served copy adds `-p...` to the revision; a delta is made against the stored one (base_rev), so the
    pause line must be sent with every delta (state_delta.VOLATILE), or the page keeps the old line."""
    from orch import brake

    cache = state_cache.StateCache(ws, None, revisions=None)
    cache._store(load_state(ws, with_settings=True), "sig")
    first, _ = cache._served()
    cache.answer(first, "")  # the page got the whole copy (not paused)
    brake.pause(ws, "human:Owner", "Disk almost full")
    paused, _ = cache._served()
    d = cache.answer(paused, first["rev"])
    assert d.get("delta") and d["set"]["paused"] == {"reason": "Disk almost full"}
    brake.resume(ws, "human:Owner")
    resumed, _ = cache._served()
    d = cache.answer(resumed, paused["rev"])
    assert d.get("delta") and "paused" in d["set"] and d["set"]["paused"] is None


# ---- the first open right after a start (ORCH-3652) -------------------------------------------------------------


def _held_build(monkeypatch, ws):
    """The warm build waits for `release`; the real state of `ws` once it is let go."""
    release, began = threading.Event(), threading.Event()
    real = state_cache.load_state

    def slow(*a, **kw):
        kw["orch_bin"] = None  # the files only: no orch process in a unit test
        began.set()
        assert release.wait(10)
        return real(*a, **kw)

    monkeypatch.setattr(state_cache, "load_state", slow)
    return release, began


def _warm(cache):
    cache.expect_saved()  # what server.warm does before the server answers
    t = threading.Thread(target=cache.warm, daemon=True)
    t.start()
    return t


def test_the_first_page_after_a_start_gets_the_last_runs_copy_while_the_warm_build_runs(ws, monkeypatch):
    """6,000 tickets: the first page waited 2.7 s for the warm build. The last run's copy answers it at once; the
    build's copy replaces it when stored, and is kept for the next start."""
    state_cache.write_saved(ws, {"tickets": [{"id": "t_old", "title": "From the last run"}], "rev": "old"})
    release, began = _held_build(monkeypatch, ws)
    cache = state_cache.StateCache(ws, "orch")
    try:
        t = _warm(cache)
        assert began.wait(5)
        t0 = time.monotonic()
        early, age = cache.get()
        assert time.monotonic() - t0 < 1.0
        assert early["late"][0]["since"] and _titles(early) == {"From the last run"}
        assert "now" in early and 0 <= age < 60
        release.set()
        t.join(10)
        now, _age = cache.get()
        assert now["rev"] != "old" and "From the last run" not in _titles(now)
        assert cache.saved is None
        for _ in range(100):  # the build is kept in a thread of its own
            kept = state_cache.read_saved(ws)
            if kept and kept["state"]["rev"] == now["rev"]:
                break
            time.sleep(0.05)
        assert kept["state"]["rev"] == now["rev"]
    finally:
        release.set()
        cache.close()


def test_a_copy_from_other_code_is_never_read_without_orch_and_one_too_old_never(ws, monkeypatch):
    """After `orch update` the page may read the state differently; a copy older than a day misleads more than a
    short wait. Either way the first page waits for the build, as before."""
    state_cache.write_saved(ws, {"tickets": [], "rev": "old"})
    monkeypatch.setattr(state_cache, "_code_mark", lambda: "another install")
    assert state_cache.read_saved(ws) is None
    monkeypatch.undo()
    state_cache.write_saved(ws, {"tickets": [], "rev": "old"})
    assert state_cache.read_saved(ws) is not None
    real_time = time.time
    monkeypatch.setattr(state_cache.time, "time", lambda: real_time() + state_cache.SAVED_MAX_AGE + 60)
    assert state_cache.read_saved(ws) is None
    monkeypatch.undo()
    (ws / ".orch" / "run" / "dashboard" / state_cache.SAVED).write_bytes(b"not gzip")
    assert state_cache.read_saved(ws) is None


def test_a_copy_kept_before_an_add_on_was_added_or_removed_is_never_served(ws):
    """`orch addon remove` while the page was stopped: the last run's copy still lists the add-on's tab, and the
    first page after the start showed it until the build was stored (e2e A8, nightly 17 Dec, ORCH-4369)."""
    from orch import addons

    state_cache.write_saved(ws, {"tickets": [], "rev": "old", "addons": [{"name": "automation"}]})
    assert state_cache.read_saved(ws) is not None
    act = addons.activation_path(ws)
    act.parent.mkdir(parents=True, exist_ok=True)
    act.write_text(json.dumps({"active": []}))
    assert state_cache.read_saved(ws) is None
    state_cache.write_saved(ws, {"tickets": [], "rev": "new", "addons": []})
    assert state_cache.read_saved(ws)["state"]["rev"] == "new"


@pytest.mark.parametrize("in_background", [False, True])
def test_a_copy_built_before_an_add_on_was_added_is_never_served(ws, monkeypatch, in_background):
    """`orch addon add dashboard` starts the dashboard, and `orch addon add automation` comes while its first build
    runs or before the copy is written: the copy has the old tabs, so it carries the add-ons of its build (e2e A8)."""
    on = ws / ".orch" / "addons.json"
    on.write_text(json.dumps({"active": {"dashboard": {}}}), encoding="utf-8")

    def build(root, **k):
        on.write_text(json.dumps({"active": {"dashboard": {}, "automation": {}}}), encoding="utf-8")
        return {"tickets": [], "rev": "old", "addons": []}

    monkeypatch.setattr(state_cache, "load_state", build)
    cache = state_cache.StateCache(ws, "orch")
    if in_background:
        cache.kick()  # the builder's own way to store a build (_store_build)
    else:
        cache.get(request=False)
    until = time.monotonic() + 5
    while (cache.saving or not state_cache._saved_path(ws).is_file()) and time.monotonic() < until:
        time.sleep(0.01)
    assert state_cache._saved_path(ws).is_file()
    assert state_cache.read_saved(ws) is None
    cache.close()


def test_without_a_kept_copy_the_first_page_waits_for_the_warm_build(ws, monkeypatch):
    release, began = _held_build(monkeypatch, ws)
    cache = state_cache.StateCache(ws, "orch")
    try:
        t = _warm(cache)
        assert began.wait(5)
        got = {}
        req = threading.Thread(target=lambda: got.update(state=cache.get()[0]))
        req.start()
        req.join(0.3)
        assert req.is_alive()  # waits for the build: there is nothing older to show
        release.set()
        req.join(10)
        t.join(10)
        assert "Weekly report" in _titles(got["state"])
    finally:
        release.set()
        cache.close()


def test_the_copy_is_kept_at_most_once_a_minute_and_never_looks_like_a_change(ws, monkeypatch):
    """A save on every build would write megabytes every few seconds while helpers work; the file is no .json, so
    the change watcher does not count it (a save would start the next build)."""
    from orch_dashboard import events

    writes = []
    monkeypatch.setattr(
        state_cache, "write_saved", lambda root, state, addons=None: writes.append(state["rev"])
    )
    cache = state_cache.StateCache(ws, "orch")
    state = load_state(ws)
    cache._store(state, "a", began=time.monotonic())
    cache._store({**state, "rev": "second"}, "b", began=time.monotonic())
    for _ in range(100):
        if not cache.saving:
            break
        time.sleep(0.02)
    assert writes == [state["rev"]]
    monkeypatch.undo()
    before = events.Revisions(ws).fingerprint()
    state_cache.write_saved(ws, state)
    assert events.Revisions(ws).fingerprint() == before
    cache.close()


def test_the_first_request_after_start_does_not_wait_for_add_ons_that_started_later(ws, monkeypatch):
    """CI (2,000 tickets): the warm build was done when the page asked, but the add-ons that started after the
    dashboard had written their run files, so the first request waited for a whole new build (2.5 s). Only a ticket
    file or run record changed since makes it wait (ORCH-3504); anything else gets the copy at once and the build
    it starts reaches the page on its stream."""
    from orch_dashboard import events

    revisions = events.Revisions(ws)
    cache = state_cache.StateCache(ws, None, revisions)
    try:
        cache.get(request=False)  # the start's warm build
        warm_rev = cache.state["rev"]
        release, began = _held_build(monkeypatch, ws)
        run = ws / ".orch" / "run" / "services"
        run.mkdir(parents=True, exist_ok=True)
        (run / "insights.json").write_text('{"pid": 4242}')  # an add-on that started after the dashboard
        t0 = time.monotonic()
        state, _age = cache.get()
        assert time.monotonic() - t0 < 1.0 and state["rev"] == warm_rev
        assert began.wait(5)  # ... and a build of the new files started in the background
        release.set()
        _new_ticket(ws, "t_madelater9", "Made after the warm build")  # a ticket still waits (ORCH-3504)
        cache.requested -= events.ATTENTION + 1
        state, _age = cache.get()
        assert "Made after the warm build" in _titles(state)
    finally:
        release.set()
        revisions.close()
        cache.close()


def test_state_answer_names_where_its_time_went(server):
    """ORCH-3569: the browser's waterfall shows the server's part of /api/state (wait for a build, diff, encode,
    gzip only when the answer was compressed)."""
    import gzip
    import re

    def timing(enc):
        req = urllib.request.Request(server + "/api/state", headers={"Accept-Encoding": enc})
        with urllib.request.urlopen(req) as r:
            body = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            assert json.loads(body)["rev"]
            return r.headers["Server-Timing"], r.headers.get("Content-Encoding")

    zipped, how = timing("gzip")
    assert how == "gzip"
    for part in ("wait", "diff", "json", "gzip"):
        assert re.search(part + r";dur=\d+\.\d", zipped), zipped
    assert int(re.search(r'raw;desc="(\d+) bytes"', zipped).group(1)) > 1024
    plain, how = timing("identity")
    assert how is None and "gzip;" not in plain and "json;dur=" in plain, plain


def test_whole_state_bytes_are_made_once_per_copy(ws, monkeypatch):
    """ORCH-3569: every page load got the whole state encoded and gzipped again (0.2-0.7 s for 17 MB). The stored
    copy is encoded and compressed once; each page's copy adds its own `now` at the end, and a new stored copy (a
    change) is encoded again. Plain and gzipped answers decode to the page's copy."""
    import gzip as gz

    cache = state_cache.StateCache(ws, None)
    try:
        cache.get()
        monkeypatch.setattr(
            cache, "kick", lambda *a, **kw: None
        )  # no background build stores a new copy meanwhile
        end = time.monotonic() + 30
        while cache.busy and time.monotonic() < end:  # one the first get started may still run: let it store
            time.sleep(0.05)
        made = []
        real = state_cache.zlib.compressobj
        monkeypatch.setattr(state_cache.zlib, "compressobj", lambda *a: made.append(1) or real(*a))
        one = cache.get()[0]
        two = {**cache.get()[0], "now": "2030-01-01T00:00:00Z"}  # a later second: only `now` differs
        for page in (one, two):
            packed, size = cache.body(page, True)
            plain, size2 = cache.body(page, False)
            assert json.loads(gz.decompress(packed)) == page == json.loads(plain)
            assert size == size2 == len(plain)
        assert len(made) == 1
        cache.invalidate({**one, "rev": "changed"})
        newer = cache.get()[0]
        assert json.loads(gz.decompress(cache.body(newer, True)[0]))["rev"] == "changed" and len(made) == 2
        alone = {"rev": "x", "other": 1}  # not a copy of the stored state: encoded whole, still right
        assert json.loads(cache.body(alone, False)[0]) == alone
        assert json.loads(gz.decompress(cache.body(alone, True)[0])) == alone
        noted = {
            **newer,
            "auto_update_note": {"at": 1},
            "rev": newer["rev"] + "-u1",
        }  # a page's own keys change
        assert json.loads(gz.decompress(cache.body(noted, True)[0])) == noted and len(made) == 2
    finally:
        cache.close()


def test_page_loads_get_valid_gzip_of_the_state(server):
    """Whole-state answers over HTTP are valid gzip of the state (the kept stream plus each page's own keys)."""
    import gzip as gz

    def load():
        req = urllib.request.Request(server + "/api/state", headers={"Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req) as r:
            return r.read(), r.headers

    a, ha = load()
    b, _hb = load()
    assert ha["Content-Encoding"] == "gzip"
    assert json.loads(gz.decompress(a))["rev"] and json.loads(gz.decompress(b))["rev"]


def test_ping_answers_tiny_with_its_time_in_the_dashboard(server):
    """ORCH-3592: the speed chip's ping every 5 s is a few bytes, never kept, and says in Server-Timing how long it
    was in the dashboard, so the page splits the delay into "on the way" and "workspace"."""
    import re

    from orch_dashboard import server as srv

    with urllib.request.urlopen(server + srv.PING_PATH) as r:
        body = r.read()
        assert json.loads(body) == {"ok": True} and len(body) < 32
        assert r.headers["Cache-Control"] == "no-store"
        assert re.fullmatch(r"app;dur=\d+\.\d", r.headers["Server-Timing"]), r.headers["Server-Timing"]
    assert srv.ping_timing(1.0, 1.25) == "app;dur=250.0"
    assert srv.ping_timing(2.0, 1.0) == "app;dur=0.0"  # never below zero


def test_page_scripts_include_the_speed_chip(server):
    """ORCH-3592: speed.js is served and the page loads it after session.js and before any script that fetches, so
    its fetch wrapper sees every request the page sends; it opens the kit's script run, so it adds no file to load."""
    with urllib.request.urlopen(server + "/speed.js") as r:
        assert b"OrchSpeed" in r.read()
    from orch_dashboard.server import web_file

    page = web_file("index.html").decode()
    assert page.index('src="session.js"') < page.index('src="speed.js"') < page.index('src="kit/icons.js"')
    assert 'id="speed-chip"' in page and page.index('id="topbar-build"') < page.index('id="speed-chip"')


def test_after_a_rest_the_open_page_is_told_when_the_whole_state_is_there(ws, monkeypatch):
    """ORCH-4802: the first view holds the changed ticket; what else changed (a run, say) comes with the whole
    build, which the event stream announces without anybody doing anything."""
    from orch_dashboard import events
    from orch_dashboard.server import make_server

    srv = make_server(ws, 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    server, cache = f"http://127.0.0.1:{srv.server_address[1]}", srv.state_cache

    def get():
        return _get(server + "/api/state")[0]

    get()
    real = state_cache.load_state
    hold = threading.Event()

    def slow(*a, **kw):
        hold.wait(10)
        state = real(*a, **kw)
        return {**state, "rev": state["rev"] + "-whole", "whole": True}

    monkeypatch.setattr(state_cache, "load_state", slow)
    with urllib.request.urlopen(server + "/api/events", timeout=15) as stream:

        def next_rev():
            while True:
                line = stream.readline()
                if line.startswith(b"data: "):
                    return line[6:].strip().decode()

        next_rev()
        cache.requested -= events.ATTENTION + 1
        _new_ticket(ws, "t_madelater8", "Made while away")
        first = get()
        assert "Made while away" in _titles(first) and not first.get("whole")
        hold.set()
        deadline = time.monotonic() + 10
        while not get().get("whole"):
            assert next_rev() and time.monotonic() < deadline
    srv.shutdown()
    srv.server_close()


def test_a_copy_written_after_an_update_by_the_old_code_is_never_served(ws, monkeypatch):
    """ORCH-5775: a dashboard that still ran after `orch update` stamped its copy with the new file's mark, so the
    new dashboard took the old shape for its own."""
    monkeypatch.setattr(state_cache, "_code_mark", lambda: "the new install")  # the files changed under it
    state_cache.write_saved(ws, {"tickets": [], "rev": "old"})
    assert state_cache.read_saved(ws) is None


# ORCH-6431: Review follows every answer, whatever a slow page build holds


ASKED = "t_7k3f9q"


def _card_state(rev, answered):
    """A copy with one question's card; `answered`: as a build reads it once the question has its answer."""
    q = {"id": "q1", "text": "Which?", "answer": "A" if answered else None}
    cards = [] if answered else [{"id": f"core:q:{ASKED}:q1", "ticket": ASKED}]
    return {
        "tickets": [{"id": ASKED, "status": "active", "questions": [q]}],
        "review": {"cards": cards},
        "rev": rev,
    }


def _write_question(ws, answer):
    path = ws / ".orch" / "tickets" / f"{ASKED}.json"
    t = json.loads(path.read_text())
    t["questions"] = [{"id": "q1", "text": "Which?", "answer": answer}]
    path.write_text(json.dumps(t))


@pytest.fixture
def one_card(ws, monkeypatch):
    _write_question(ws, None)

    def again(root, orch_bin, state, tids, beside=None):
        return (_card_state(str(state["rev"]) + "+", True) if ASKED in tids else state), set()

    monkeypatch.setattr(state_cache, "patch_tickets", again)
    return ws


def _cards(cache):
    return len(cache.state["review"]["cards"])


@pytest.mark.parametrize("way", ["background", "fresh", "invalidate"])
def test_a_copy_read_before_an_answer_never_brings_the_card_back(one_card, monkeypatch, way):
    cache = state_cache.StateCache(one_card, None)
    cache.state = _card_state("held", True)

    def build(*a, **kw):  # it read the files, then the person answered, then its copy is stored
        old = _card_state("built", False)
        _write_question(one_card, "A")
        return old

    monkeypatch.setattr(state_cache, "load_state", build)
    if way == "background":
        cache._store_build(cache.gen, *cache._build())
    elif way == "fresh":
        cache.fresh()
    else:
        cache.invalidate(build())
    assert cache.state["rev"].startswith("built") and _cards(cache) == 0


def test_answers_elsewhere_leave_the_copy_one_after_the_other_without_a_build(one_card):
    """After one quick copy (sig None) the next change waited for the whole build."""
    cache = state_cache.StateCache(one_card, None)
    cache.kick = lambda *a, **kw: None
    cache.state, cache.sig = _card_state("held", False), None
    cache._changed(ASKED)
    assert _cards(cache) == 1  # still open: nothing to do
    _write_question(one_card, "A")
    cache._changed(ASKED)
    assert _cards(cache) == 0


def test_the_last_runs_copy_shows_no_card_answered_since(one_card, monkeypatch):
    state_cache.write_saved(one_card, _card_state("old", False))
    _write_question(one_card, "A")
    seen = {}

    def build(root, **kw):
        seen["saved"] = cache.saved["state"]
        return _card_state("new", True)

    monkeypatch.setattr(state_cache, "load_state", build)
    cache = state_cache.StateCache(one_card, "orch")
    cache.expect_saved()
    cache.warm()
    assert seen["saved"]["review"]["cards"] == []


def test_the_watcher_sees_an_answered_card_between_two_looks_at_every_file(one_card):
    from orch_dashboard.events import Revisions

    told, revs = [], Revisions(one_card)
    looks = []

    def cards():  # the first look is the one below, the second the first in the rest
        looks.append(None)
        if len(looks) == 3:
            _write_question(one_card, "A")
        return [ASKED]

    revs.cards, revs.on_cards, revs.clients = cards, told.extend, 1
    revs._cards_moved()
    began = time.monotonic()
    revs._pause(2.0)  # the rest a big workspace takes
    assert ASKED in told and time.monotonic() - began >= 1.9


def test_the_copy_says_how_long_it_misses_a_change(one_card):
    cache = state_cache.StateCache(one_card, None)
    cache.state = _card_state("held", True)
    assert cache.behind() == 0
    began = time.monotonic()
    time.sleep(0.05)
    cache._fell_behind()
    cache._store(_card_state("a", True), "s", began)  # a build that began before the change
    assert cache.behind() > 0
    cache._store(_card_state("b", True), "s", time.monotonic())
    assert cache.behind() == 0
    cache._fell_behind()
    cache.invalidate(_card_state("c", True), "look")
    assert cache.behind() == 0


def test_a_card_look_that_failed_is_tried_again(one_card):
    from orch_dashboard.events import Revisions

    told, revs = [], Revisions(one_card)

    def once_broken(tids):
        told.append(list(tids))
        if len(told) == 1:
            raise OSError("cannot read it just now")

    revs.cards, revs.on_cards, revs.clients = (lambda: [ASKED]), once_broken, 1
    revs._pause(1.2)
    assert told == [[ASKED], [ASKED]]


# ORCH-6693: an answer given in the terminal reached the open windows seconds late while other tickets were read


def _many(n):
    """A copy with a card for ASKED and `n` other tickets, all older than their files."""
    state = _card_state("held", False)
    state["tickets"] += [{"id": f"t_other{i:03d}", "status": "active", "n": 0} for i in range(n)]
    return state


@pytest.fixture
def slow_reads(ws, monkeypatch):
    """data.patch_tickets with each ticket read taking 0.1 s; `reads` says which, in order."""
    _write_question(ws, None)
    reads: list[str] = []

    def one(root, orch_bin, state, tid):
        reads.append(tid)
        time.sleep(0.1 * bool(state.get("slow", True)))
        rows = [{**t, "n": t.get("n", 0) + 1} if t["id"] == tid else t for t in state["tickets"]]
        out = {**state, "tickets": rows}
        if tid == ASKED and data.card_closed(root, tid, "q1"):
            out["review"] = {"cards": []}
        return out, None

    def behind(rows, state, first):
        return [t["id"] for t in state["tickets"] if t.get("n") == 0]

    monkeypatch.setattr(data, "_patch_one", one)
    monkeypatch.setattr(data, "_behind", behind)
    monkeypatch.setattr(data, "_index_rows", lambda root: [])
    monkeypatch.setattr(data, "load_counts", lambda *a, **k: {})
    monkeypatch.setattr(data, "load_sessions", lambda *a, **k: [])
    monkeypatch.setattr(data, "shape_sessions", lambda *a, **k: [])
    return ws, reads


def _slow_cache(ws, state):
    cache = state_cache.StateCache(ws, data.SELF)
    cache.kick = lambda *a, **kw: None
    cache.state = {"runs": {}, "needs": [], **state}
    return cache


def test_an_answered_card_is_read_alone(slow_reads):
    """Its quick copy read three other changed tickets first, and the answer waited for all four."""
    ws, reads = slow_reads
    cache = _slow_cache(ws, _many(5))
    _write_question(ws, "A")
    cache.follow_cards([ASKED])
    assert _cards(cache) == 0 and reads == [ASKED]


def test_a_card_a_click_read_in_meanwhile_is_not_read_again(slow_reads):
    """The watcher saw the clicked ticket's file, waited for the click's copy and then read the same ticket once more."""
    ws, reads = slow_reads
    cache = _slow_cache(ws, _many(0))
    _write_question(ws, "A")
    with cache.patching:  # a click's copy is being made
        looks = threading.Thread(target=cache.follow_cards, args=([ASKED],))
        looks.start()
        time.sleep(0.2)
        cache.state = {**cache.state, "review": {"cards": []}}
    looks.join(5)
    assert reads == []


def test_an_answer_goes_before_the_other_changed_tickets(slow_reads, monkeypatch):
    """While clicks hold the full build back the watcher reads what else changed, and looks at the cards in between."""
    from orch_dashboard.events import Revisions

    ws, reads = slow_reads
    revs = Revisions(ws)
    cache = state_cache.StateCache(ws, data.SELF, revs)
    cache.kick = lambda *a, **kw: None
    cache.state = {"runs": {}, "needs": [], **_many(5)}
    cache.click_at, cache.in_row = time.monotonic() + 60, True  # clicks follow each other
    revs._cards_moved()
    one = data._patch_one

    def answered_during_the_first_read(*a):
        got = one(*a)
        if len(reads) == 1:
            _write_question(ws, "A")
        return got

    monkeypatch.setattr(data, "_patch_one", answered_during_the_first_read)
    cache._changed(None)
    assert reads[0] != ASKED and reads.index(ASKED) == 1, reads
    assert _cards(cache) == 0
    assert len(reads) == 4, "the other tickets are still read in"


def test_an_answer_does_not_wait_until_every_click_is_read_into_a_slow_build(slow_reads):
    """The clicks answered while a build ran are read into it when it ends: with 20 of them no answer reached a
    page for as long as that took."""
    ws, reads = slow_reads
    held = _many(20)
    clicked = [t["id"] for t in held["tickets"] if t["id"] != ASKED]
    cache = _slow_cache(ws, {**held, "slow": False})  # the clicks themselves need no time here
    gen = cache.gen
    for tid in clicked:
        assert cache.patch_click(tid)
    reads.clear()
    built = {"runs": {}, "needs": [], **_many(20), "rev": "built"}
    landing = threading.Thread(target=cache._store_build, args=(gen, built, "s", time.monotonic()))
    landing.start()
    assert _wait(lambda: len(reads) >= 2)
    _write_question(ws, "A")
    began = time.monotonic()
    cache.follow_cards([ASKED])
    took = time.monotonic() - began
    assert _cards(cache) == 0 and landing.is_alive() and took < 1, f"the answer waited {took:.1f} s"
    landing.join(20)
    assert cache.sig == "s", "the build is stored, not thrown away"
    assert _cards(cache) == 0, "and does not bring the card back"
    assert all(t["n"] for t in cache.state["tickets"]), "it holds every click"
    assert max(reads.count(tid) for tid in clicked) == 1, "each clicked ticket is read once"


def _wait(ok, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if ok():
            return True
        time.sleep(0.01)
    return False


def test_a_copy_made_before_monitor_started_does_not_say_it_stopped(ws, monkeypatch):
    """ORCH-6950: `orch start` starts the dashboard first, so its first copy says Monitor is not running. Served
    once Monitor runs (also as the saved copy of the next start), that copy must not say so any more."""
    from orch import services

    up: list[dict] = []
    monkeypatch.setattr(services, "running", lambda strict=False: up)
    stopped = {"addon": "monitor", "running": False, "last_seen": "2027-01-01T00:00:00Z"}
    held = {
        "rev": "1.a",
        "tickets": [],
        "runs": {},
        "services": [stopped],
        "needs": [{"id": "core:down:monitor", "kind": "addon:not-running", "ticket": None}],
    }
    cache = state_cache.StateCache(ws, "orch")

    before, _age = cache._served(held, time.monotonic())
    assert before["services"] == [stopped] and before["rev"] == "1.a"  # really stopped: it says so

    up.append({"workspace": str(ws.resolve()), "addon": "monitor", "pid": 4242})
    after, _age = cache._served(held, time.monotonic())
    assert [s["running"] for s in after["services"]] == [True]
    assert after["needs"] == []
    assert state_cache.state_delta.base_rev(after["rev"]) != "1.a"  # the page takes it, also as a delta
    assert held["services"] == [stopped]  # the stored copy is never changed
