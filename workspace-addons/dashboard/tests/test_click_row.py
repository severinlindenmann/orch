"""ORCH-5740: ten answers in a row on the Review page of a big workspace. Each click read the whole Review pile again, one
click after the other, and started a full build that the next click threw away: on a seeded workspace of 1,400 tickets and
61 cards the first click was answered after 0.9 s and the tenth after 10.9 s; on the owner's busy one after minutes."""

import importlib.util
import json
import os
import subprocess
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
GAP = 0.5  # seconds between two clicks: quicker than a person, so a row that grows grows here too
FLOOR = 0.25  # a first click quicker than this counts as this long: the rest is the noise of a busy computer


@pytest.fixture
def big(tmp_path, monkeypatch):
    """A seeded workspace with CARDS review cards, served by the real server. No child processes: the answer goes
    straight into the ticket's file (the click's own `orch` command is a process of its own, never what grew)."""
    from orch import addons, cli, pagesession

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
        new = p.with_suffix(".new")
        new.write_text(json.dumps(t), encoding="utf-8")
        os.replace(new, p)
        return 200, "", None

    monkeypatch.setattr(actions, "_run", no_child)
    monkeypatch.setattr(data, "_run", no_child)
    monkeypatch.setattr(actions, "run_op", answer)
    srv = make_server(root, 0, orch_bin=pagesession.SELF)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv, root, srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_the_tenth_answer_in_a_row_is_as_quick_as_the_first(big):
    srv, root, port = big
    cookie = session(root, port)
    cards = [c for c in srv.state_cache.get()[0]["review"]["cards"] if c["kind"] == "choice"]
    assert len(srv.state_cache.get()[0]["review"]["cards"]) >= CARDS and len(cards) >= 10
    took: dict[int, float] = {}
    left: dict[int, bool] = {}

    def click(n, card):
        args = {"ticket": card["ticket"], "key": card["key"], "verdict": "ok", "picked": card["options"][0]}
        t = time.monotonic()
        status, _, body = post(port, "/api/act", {"op": "review.answer", "args": args}, {"Cookie": cookie})
        took[n] = time.monotonic() - t
        assert status == 200, body
        left[n] = card["id"] not in {c["id"] for c in json.loads(body)["review"]["cards"]}

    row = [threading.Thread(target=click, args=(n, card)) for n, card in enumerate(cards[:10])]
    for t in row:
        t.start()
        time.sleep(GAP)
    for t in row:
        t.join(60)
    times = [round(took[n], 2) for n in range(10)]
    assert all(left.values()) and len(left) == 10, "the answer itself no longer holds the answered card"
    assert took[9] <= 2 * max(took[0], FLOOR), f"the row grows: {times} s"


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
    monkeypatch.setattr(cache, "_store", lambda state, *a, **k: stored.append(state) or real(state, *a, **k))
    with cache.clicking():
        cache.patch(lambda held: {**held, "clicked": True})
        go.set()
        assert _until(lambda: len(stored) == 2)
        assert (cache.state["other"], cache.state["clicked"]) == (2, True)
    cache.close()
