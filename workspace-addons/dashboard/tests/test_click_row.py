"""ORCH-5740: ten answers in a row on the Review page of a big workspace. Each click read the whole Review pile again, one
click after the other, and started a full build that the next click threw away: on a seeded workspace of 1,400 tickets and
61 cards the first click was answered after 0.9 s and the tenth after 10.9 s; on the owner's busy one after minutes."""

import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from orch_dashboard import actions, data, state_cache
from orch_dashboard.server import make_server

from .test_page_session import post, session

pytest.importorskip("orch")
SEED = Path(__file__).resolve().parents[3] / "e2e" / "perf" / "seed.py"
TICKETS, CARDS = 1400, 60


@pytest.fixture
def big(tmp_path, monkeypatch):
    """A seeded workspace with CARDS review cards, served by the real server. No child processes: the answer goes
    straight into the ticket's file (the click's own `orch` command is a process of its own, never what grew)."""
    from orch import addons, cli, net, pagesession

    acct = tmp_path / "acct"
    root = acct / ".orch-test" / "ws"
    root.mkdir(parents=True)
    (acct / ".orch-test" / "home").mkdir()
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    for k in list(os.environ):
        if k.startswith("CODEX_") or k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "ORCH_AGENT"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    monkeypatch.chdir(root)
    assert cli.main(["init"]) in (0, None)
    spec = importlib.util.spec_from_file_location("perf_seed", SEED)
    seed = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(seed)
    monkeypatch.setattr(seed, "allowed_bases", lambda: [tmp_path.resolve()])
    assert seed.main([str(root), "--tickets", str(TICKETS), "--live", "0", "--pictures", "link"]) == 0
    from orch import review

    more = CARDS - len(review.stack(root))
    for p in sorted((root / ".orch" / "tickets").glob("t_*.json")):
        t = json.loads(p.read_text(encoding="utf-8"))
        if more > 0 and t["status"] in ("ready", "open"):
            t["status"] = "active"
            t["questions"] = [
                {"id": "q1", "text": "Which colour?", "options": ["Blue", "Green"], "answer": None}
            ]
            p.write_text(json.dumps(t), encoding="utf-8")
            more -= 1

    def no_child(argv, *a, **k):
        return subprocess.CompletedProcess(argv, 1, "", "")

    def answer(root, orch_bin, op, args, session=False):
        p = root / ".orch" / "tickets" / f"{args['ticket']}.json"
        t = json.loads(p.read_text(encoding="utf-8"))
        q = next(q for q in t["questions"] if q["id"] == args["key"])
        q.update(answer=args["picked"], answered_by="human:Test", via="dashboard", at="2026-12-24T12:00:00Z")
        t["revision"] = t.get("revision", 0) + 1
        net.write_atomic(p, json.dumps(t).encode())
        return 200, "", None

    monkeypatch.setattr(actions, "_run", no_child)
    monkeypatch.setattr(data, "_run", no_child)
    monkeypatch.setattr(actions, "run_op", answer)
    srv = make_server(root, 0, orch_bin=pagesession.SELF)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv, root, srv.server_address[1]
    srv.shutdown()
    srv.server_close()


class _Work:
    """What the server reads while it is on, counted: how often a ticket's file is opened, and the bytes in them."""

    def __init__(self, root):
        self.folder, self.on = str((root / ".orch" / "tickets").resolve()), False
        self.lock = threading.Lock()
        # sees every open of every thread; it cannot be taken out again, only switched off
        sys.addaudithook(self._saw)

    def _saw(self, event, args):
        if not self.on or event != "open" or not isinstance(args[0], str) or not args[0].endswith(".json"):
            return
        folder, name = os.path.split(args[0])
        if name.startswith("t_") and os.path.realpath(folder) == self.folder:
            with self.lock:
                self.files.append(name[:-5])
                self.bytes += os.stat(args[0]).st_size

    def of(self, what):
        self.files, self.bytes, self.on = [], 0, True
        try:
            what()
        finally:
            self.on = False
        return list(self.files), self.bytes


def test_the_tenth_answer_in_a_row_costs_no_more_than_the_first(big, monkeypatch):
    """Counted, not timed: on GitHub's two processors ten clicks at once took over twice one click alone although each
    did the same work. That clicks do not wait for each other is test_clicks_that_wait_share_one_copy."""
    srv, root, port = big
    cookie = session(root, port)
    cards = [c for c in srv.state_cache.get()[0]["review"]["cards"] if c["kind"] == "choice"]
    assert len(srv.state_cache.get()[0]["review"]["cards"]) >= CARDS and len(cards) >= 23
    # only the answers are counted here; the full builds that follow a click have their own tests below
    monkeypatch.setattr(srv.state_cache, "kick", lambda *a, **k: None)
    monkeypatch.setattr(srv.state_cache.parts, "again", lambda: None)
    assert _until(lambda: not _still_reads(srv.state_cache), 60), "the build of the first page load is over"
    from orch import needs, review

    whole, stack, every = [], review.stack, needs.needs
    monkeypatch.setattr(
        review,
        "stack",
        lambda root, only=None: whole.append("cards") or stack(root) if only is None else stack(root, only),
    )
    monkeypatch.setattr(needs, "needs", lambda root: whole.append("needs") or every(root))
    taken = []

    def click(card):
        args = {"ticket": card["ticket"], "key": card["key"], "verdict": "ok", "picked": card["options"][0]}
        # not timed (above): on a busy CI runner the answers to ten clicks at once took over post()'s 10 s
        status, _, body = post(
            port, "/api/act", {"op": "review.answer", "args": args}, {"Cookie": cookie}, timeout=60
        )
        if status == 200 and card["id"] not in {c["id"] for c in json.loads(body)["review"]["cards"]}:
            taken.append(card["id"])

    work = _Work(root)
    alone = [work.of(lambda card=card: click(card)) for card in cards[:3]]
    row = [work.of(lambda card=card: click(card)) for card in cards[3:13]]
    clicks = [threading.Thread(target=click, args=(card,)) for card in cards[13:23]]

    def at_once():
        for t in clicks:
            t.start()
        for t in clicks:
            t.join(60)

    together = work.of(at_once)
    assert len(taken) == 23, "every answer is taken and no longer holds the answered card"
    assert not whole, f"a click on one ticket read whole lists again: {whole}"
    assert all(files for files, _ in alone), "the count sees what a click reads"
    counts = [(len(files), size) for files, size in alone + row]
    # its own ticket and a few near it (6 or 7 on this workspace), never the pile of CARDS
    assert max(len(set(files)) for files, _ in alone + row) <= 15, f"a click reads many tickets: {counts}"
    files, size = max(n for n, _ in counts[:3]), max(b for _, b in counts[:3])
    # twice: tickets differ in size and in how many others they name; a row that grows passes it
    assert all(n <= 2 * files and b <= 2 * size for n, b in counts[3:]), (
        f"the row grows (files, bytes): {counts}"
    )
    assert len(together[0]) <= 10 * files and together[1] <= 10 * size, (
        f"ten at once read more than ten alone: {len(together[0])} files, {together[1]} bytes; alone {counts[:3]}"
    )


def _still_reads(cache):
    """The first page load reads on after its answer: its build, the parts that build went on without (over their
    limit on a slow machine) and the range before Start. What they read is not a click's (ORCH-6690)."""
    names = ("part-", "beside-", "orch-range")
    return cache.busy or any(t.name.startswith(names) for t in threading.enumerate())


def _cache(monkeypatch, build):
    cache = state_cache.StateCache(Path("/nowhere"), None)
    monkeypatch.setattr(state_cache, "load_state", build)
    monkeypatch.setattr(state_cache, "MIN_GAP", 0.0)
    return cache


def _until(what, seconds=5.0):
    end = time.monotonic() + seconds
    while not what() and time.monotonic() < end:
        time.sleep(0.01)
    return what()


def test_a_full_build_waits_while_a_click_is_answered(monkeypatch):
    builds = []
    cache = _cache(monkeypatch, lambda *a, **k: builds.append(1) or {"tickets": [], "rev": f"b{len(builds)}"})
    cache.get()
    with cache.clicking():
        cache.patch(lambda held: {**held, "rev": "click"})
        time.sleep(0.2)
        assert len(builds) == 1, "the click has the processor for itself"
    assert _until(lambda: len(builds) == 2), "one click alone: the build follows at once"
    cache.close()


def test_clicks_in_a_row_put_the_build_off_but_not_for_ever(monkeypatch):
    builds = []
    cache = _cache(monkeypatch, lambda *a, **k: builds.append(1) or {"tickets": [], "rev": f"b{len(builds)}"})
    monkeypatch.setattr(state_cache, "CLICK_ROW", 0.4)
    monkeypatch.setattr(state_cache, "CLICK_MOST", 1.0)
    cache.get()
    start, seen = time.monotonic(), None
    with cache.clicking():
        pass
    while seen is None and time.monotonic() - start < 5:
        with cache.clicking():
            cache.patch(lambda held: {**held, "rev": "click"})
        time.sleep(0.1)
        seen = time.monotonic() - start if len(builds) > 1 else None
    assert seen is not None and seen >= 0.9
    cache.close()


def test_a_build_keeps_the_click_that_was_answered_while_it_ran(monkeypatch):
    """The build was thrown away for the click's newer copy, so while somebody clicked on none ever landed."""
    go, running, builds = threading.Event(), threading.Event(), []

    def build(*a, **k):
        builds.append(1)
        if len(builds) == 2:
            running.set()
            go.wait(5)
        return {"tickets": [], "rev": f"b{len(builds)}", "other": len(builds), "clicked": False}

    cache = _cache(monkeypatch, build)
    cache.get()
    cache.kick()
    assert running.wait(5)
    stored = []
    real = cache._store

    def store(state, *a, **k):
        done = real(state, *a, **k)
        if done:  # a copy that came too late is not stored
            stored.append(state)
        return done

    monkeypatch.setattr(cache, "_store", store)
    with cache.clicking():
        cache.patch(lambda held: {**held, "clicked": True})
        go.set()
        assert _until(lambda: len(stored) == 2)
        assert (cache.state["other"], cache.state["clicked"]) == (2, True)
    cache.close()


def _shared(monkeypatch, patch):
    cache = _cache(monkeypatch, lambda *a, **k: {"tickets": [], "rev": "b", "clicked": []})
    monkeypatch.setattr(state_cache, "patch_tickets", patch)
    cache.get()
    monkeypatch.setattr(cache, "kick", lambda *a, **k: None)
    return cache


def _nine_behind_one(cache, running, go):
    """Ten clicks: the copy of the first is being made (until `go`) when the other nine arrive."""
    got: dict[str, object] = {}

    def click(tid):
        try:
            got[tid] = cache.patch_click(tid)
        except ValueError as e:
            got[tid] = e

    clicks = [threading.Thread(target=click, args=(f"t{n}",), daemon=True) for n in range(10)]
    clicks[0].start()
    assert running.wait(5)
    for t in clicks[1:]:
        t.start()
    assert _until(lambda: len(cache.waiting) == 9)
    go.set()
    for t in clicks:
        t.join(5)
    assert len(got) == 10, "no click waits for ever"
    return got


def test_clicks_that_wait_share_one_copy(monkeypatch):
    """One copy per click, one after the other: on a computer where a copy takes longer than the time between two
    clicks each click of a row waited longer (GitHub's 2 processors: 0.43 s for the first, 1.33 s for the tenth)."""
    running, go, copies = threading.Event(), threading.Event(), []

    def patch(root, orch_bin, held, tids):
        copies.append(list(tids))
        running.set()
        go.wait(5)
        read = [t for t in tids if t != "t5"]  # one of them cannot be read
        return {**held, "clicked": held["clicked"] + read}, set(tids) - set(read)

    cache = _shared(monkeypatch, patch)
    got = _nine_behind_one(cache, running, go)
    assert [len(c) for c in copies] == [1, 9], "the nine that waited are answered by one copy"
    assert got.pop("t5") is None, "only the click whose ticket cannot be read asks for the full build"
    assert all(tid in state["clicked"] for tid, state in got.items()), "each answer holds its own click"
    assert sorted(cache.state["clicked"]) == sorted(got)
    cache.close()


def test_a_shared_copy_that_fails_is_said_to_each_click(monkeypatch):
    running, go = threading.Event(), threading.Event()

    def patch(root, orch_bin, held, tids):
        running.set()
        go.wait(5)
        if len(tids) > 1:
            raise ValueError("broken")
        return {**held, "clicked": tids}, set()

    cache = _shared(monkeypatch, patch)
    got = _nine_behind_one(cache, running, go)
    assert got.pop("t0")["clicked"] == ["t0"]
    assert all(isinstance(e, ValueError) for e in got.values())
    cache.close()


def test_one_copy_for_several_tickets_equals_one_after_the_other(big):
    srv, root, _port = big
    held = srv.state_cache.get()[0]
    tids = [c["ticket"] for c in held["review"]["cards"] if c["kind"] == "choice"][:3]
    for tid in tids:
        p = root / ".orch" / "tickets" / f"{tid}.json"
        t = json.loads(p.read_text(encoding="utf-8"))
        t["questions"][0].update(answer="Blue", answered_by="human:Test", at="2026-12-24T12:00:00Z")
        t.update(status="open", revision=t.get("revision", 0) + 1)
        p.write_text(json.dumps(t), encoding="utf-8")
    one = held
    for tid in tids:
        one = data.patch_ticket(root, srv.state_cache.orch_bin, one, tid)
    all_, unread = data.patch_tickets(root, srv.state_cache.orch_bin, held, [*tids, "t_missing1"])
    assert unread == {"t_missing1"}
    assert set(one) == set(all_)
    for state in (one, all_):
        for run in state["runs"].values():  # counts the seconds since: another number a moment later
            (run.get("last_activity") or {}).pop("seconds", None)
    assert {k for k in one if one[k] != all_[k]} <= {"now", "rev"}
