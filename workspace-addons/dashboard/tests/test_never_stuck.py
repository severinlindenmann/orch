"""ORCH-6428: no single part of the page build holds the page. On 27 Dec 2026 one read that asks the connected servers
took 15 s, was started a second time, and the dashboard did not load for minutes. Here one part after the other hangs
for good and the page still loads, with that part's last value, and says which part still loads."""

import contextlib
import json
import threading
import time
import urllib.request

import pytest

from orch_dashboard import data, parts, state_cache

ANSWER = 5.0  # seconds for a page while a part hangs: far over what it takes (0.3), far under "for ever"


def _late(state):
    """The late parts by name. On a busy machine another part can be over these short limits too: no fault."""
    return {p["part"]: p for p in state["late"]}


@pytest.fixture
def quick_limits(monkeypatch):
    monkeypatch.setattr(data, "copies_disk", lambda root: None)  # measured in the background: not stable
    monkeypatch.setattr(parts, "LIMIT", 0.4)
    monkeypatch.setattr(parts, "FIRST_LIMIT", 0.4)
    monkeypatch.setattr(parts, "TICKETS_FIRST_LIMIT", 0.4)
    monkeypatch.setattr(parts, "BESIDE_FIRST", 0.2)
    monkeypatch.setattr(parts, "BESIDE_TTL", 0.0)
    monkeypatch.setattr(parts, "SLOW", 0.5)


@pytest.fixture
def hang(monkeypatch):
    """hang(name): from now on this part never ends, until the test does."""
    release, real, names = threading.Event(), parts.Build.start, set()

    def start(self, name, fn, *args, **kw):
        if name in names:
            return real(self, name, lambda *a: release.wait(30), *args, **kw)
        return real(self, name, fn, *args, **kw)

    monkeypatch.setattr(parts.Build, "start", start)
    yield names
    release.set()


def _cache(ws):
    return state_cache.StateCache(ws, None)


@contextlib.contextmanager
def _warming(cache, go):
    """The server's warm build in its own thread. It has ended when the test ends: left running, it reads with the
    next test's stand-ins and its commands count as that test's (ORCH-6538)."""
    warm = threading.Thread(target=cache.warm, daemon=True)
    warm.start()
    try:
        yield
    finally:
        go.set()
        warm.join(30)
        cache.close()
    assert not warm.is_alive(), "the warm build did not end"


def _in_time(fn, seconds=ANSWER):
    got = {}

    def work():
        try:
            got["value"] = fn()
        except Exception as e:  # noqa: BLE001 - said by the assert
            got["error"] = e

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(seconds)
    assert got, f"no page after {seconds} s: a part holds it"
    assert "error" not in got, got["error"]
    return got["value"]


def _warm_copy(cache):
    """Every part has a value first, also on a busy machine."""
    _in_time(cache.get)
    until = time.monotonic() + 20
    while cache.state["late"] and time.monotonic() < until:
        time.sleep(0.05)
        cache.fresh()
    assert cache.state["late"] == []


def test_slow_tickets_do_not_hide_another_part_that_hangs(ws, hang, quick_limits, monkeypatch):
    """Group #7166 was red: with the tickets over their limit the build ended without a look at the parts beside
    them. The hanging one was not named, kept its working place and was started once more by every build."""
    # Only the builds of this test, from the start: on a busy machine a part of the warm-up ends late and starts a
    # background build. Running beside the test's build it started the hanging part once more, before that build had
    # left it (ORCH-7024).
    monkeypatch.setattr(state_cache.StateCache, "kick", lambda self, *a, **kw: None)
    cache = _cache(ws)
    try:
        _warm_copy(cache)
        hang.update({"tickets", "chat"})
        state, _age = _in_time(cache.fresh)
        assert {"tickets", "chat"} <= _late(state).keys()
        run = cache.parts.known["chat"].run
        state, _age = _in_time(cache.fresh)
        assert {"tickets", "chat"} <= _late(state).keys(), "still named while both hang"
        assert cache.parts.known["chat"].run is run, "not started a second time"
    finally:
        cache.close()


def test_every_part_of_a_build_has_a_limit_and_a_name(ws, monkeypatch):
    seen, real = [], parts.Build.start
    monkeypatch.setattr(
        parts.Build, "start", lambda self, name, *a, **kw: (seen.append(name), real(self, name, *a, **kw))[1]
    )
    cache = _cache(ws)
    cache.get()
    cache.close()
    assert sorted(seen) == sorted(parts.WORDS), "each part once, and Health has words for it"


@pytest.mark.parametrize("name", sorted(parts.WORDS))
def test_the_page_loads_while_one_part_hangs(ws, hang, quick_limits, name):
    cache = _cache(ws)
    try:
        _warm_copy(cache)
        first = cache.state
        hang.add(name)
        state, _age = _in_time(cache.fresh)
        assert [t["id"] for t in state["tickets"]] == [t["id"] for t in first["tickets"]]
        same = {k for k in first if k not in ("now", "rev", "late")}
        assert {k: state[k] for k in same} == {k: first[k] for k in same}, "the last known values"
        if name != "look":  # read beside the build, its last value is no news
            # A busy machine: this build may not have asked for it. The parts read after the tickets wait for the
            # next build when the tickets are late, and one whose last reading was slow rests as long as that took.
            until = time.monotonic() + 20
            while name not in _late(state) and time.monotonic() < until:
                time.sleep(0.05)
                state, _age = _in_time(cache.fresh)
            assert name in _late(state)
        began = time.monotonic()
        _in_time(cache.fresh)  # it still hangs: the next build does not wait for it again
        assert time.monotonic() - began < parts.LIMIT + 2
    finally:
        cache.close()


@pytest.mark.parametrize("name", sorted(parts.WORDS))
def test_the_very_first_page_loads_while_one_part_hangs(ws, hang, quick_limits, name):
    hang.add(name)
    cache = _cache(ws)
    try:
        state, _age = _in_time(cache.get)
        assert _late(state)[name]["words"] == parts.WORDS[name]
        assert state["tickets"] or _late(state).keys() & {"tickets", "index"}
    finally:
        cache.close()


def test_the_real_server_answers_while_a_part_hangs(server, ws, monkeypatch):
    """With the real limits and the function itself hanging, as the page asks."""
    release = threading.Event()
    monkeypatch.setattr(data, "load_ticket_chats", lambda *a: release.wait(60))
    try:
        with urllib.request.urlopen(server + "/api/state", timeout=30) as r:
            assert json.loads(r.read())["tickets"]
    finally:
        release.set()


def test_the_build_never_waits_for_the_connected_servers(ws, monkeypatch, quick_limits):
    """The look asks the relay: its last value is shown, the new one comes with a build of its own."""
    answers = iter([{"icon": "a"}, {"icon": "b"}])
    slow = threading.Event()

    def load_look(root, orch_bin, fresh=False):
        got = next(answers, {"icon": "b"})
        if got["icon"] == "b":
            slow.wait(20)
        return got

    monkeypatch.setattr(data.look, "load_look", load_look)
    # The first answer comes from its own thread: a busy runner takes more than quick_limits gives it (ORCH-7030).
    monkeypatch.setattr(parts, "BESIDE_FIRST", 30.0)
    cache = _cache(ws)
    try:
        assert cache.get()[0]["look"] == {"icon": "a"}
        state, _age = _in_time(cache.fresh, 2.0)
        assert state["look"] == {"icon": "a"} and "look" not in _late(state)
        slow.set()
        until = time.monotonic() + 10
        while cache.state["look"] != {"icon": "b"} and time.monotonic() < until:
            time.sleep(0.02)
        assert cache.state["look"] == {"icon": "b"}, "the new answer reached the page by itself"
    finally:
        slow.set()
        cache.close()


def test_a_part_that_ends_late_reaches_the_page_by_itself(ws, monkeypatch, quick_limits):
    # The tickets are always in time here: when they are late too, the build ends before it asks for the spaces and
    # names only the tickets (a GitHub machine at its limit, ORCH-6690).
    seen = data.load_live_tickets(ws, None)
    monkeypatch.setattr(data, "load_live_tickets", lambda *a, **k: seen)
    cache = _cache(ws)
    go, real = threading.Event(), data.load_spaces
    try:
        cache.get()
        monkeypatch.setattr(data, "load_spaces", lambda root: (go.wait(20), [{"id": "new"}])[1])
        state, _age = cache.fresh()
        assert state["spaces"] == real(ws) and _late(state)["spaces"]["since"]
        go.set()
        until = time.monotonic() + 10
        # both: a build begun before the hang may be stored now, with the old spaces and nothing late
        while (cache.state["spaces"] != [{"id": "new"}] or cache.state["late"]) and time.monotonic() < until:
            time.sleep(0.02)
        assert cache.state["spaces"] == [{"id": "new"}] and cache.state["late"] == []
    finally:
        go.set()
        cache.close()


def test_a_late_part_read_by_a_build_that_is_thrown_away_still_reaches_the_page(
    ws, monkeypatch, quick_limits
):
    """ORCH-6983: a background build started a second reading while a request's build still waited for the first.
    The request's copy named the part late and was stored. The background build got the value in time, was thrown
    away as older than that copy, and neither reading called for another build: the page kept "still loading"."""
    seen = data.load_live_tickets(ws, None)
    monkeypatch.setattr(data, "load_live_tickets", lambda *a, **k: seen)
    monkeypatch.setattr(state_cache, "MIN_GAP", 0.0)
    cache = _cache(ws)
    go, second = threading.Event(), threading.Event()
    calls = []

    def load_spaces(root):
        calls.append(None)
        if len(calls) == 1:  # the request's build waits for it: now a background build starts beside it
            monkeypatch.setattr(parts, "LIMIT", 30.0)  # ... and waits for its own reading until it ends
            cache.kick(urgent=True)
        else:
            second.set()
        go.wait(20)
        return [{"id": "new"}]

    try:
        cache.get()
        until = time.monotonic() + 20
        while cache.busy and time.monotonic() < until:
            time.sleep(0.02)
        monkeypatch.setattr(data, "load_spaces", load_spaces)
        monkeypatch.setattr(parts, "LIMIT", 3.0)  # time for the background build to get to the spaces
        state, _age = cache.fresh()
        assert second.is_set() and "spaces" in _late(state)
        go.set()
        until = time.monotonic() + 10
        while (cache.state["spaces"] != [{"id": "new"}] or cache.state["late"]) and time.monotonic() < until:
            time.sleep(0.02)
        assert cache.state["spaces"] == [{"id": "new"}] and cache.state["late"] == []
    finally:
        go.set()
        cache.close()


def test_a_click_is_not_undone_by_an_older_reading(ws, monkeypatch, quick_limits):
    """The settings hang, the person changes one: the builds after it keep what the click left."""
    cache = _cache(ws)
    go, never = threading.Event(), threading.Event()
    try:
        cache.get()
        old = cache.state["settings"]
        waits = iter([go])  # the first reading ends after the click, the ones after it not in this test
        monkeypatch.setattr(data, "load_settings", lambda *a: (next(waits, never).wait(20), old)[1])
        cache.fresh()  # goes on without the settings; that reading began before the click
        cache.quick({**cache.state, "settings": {**old, "ws_name": "Clicked"}})
        go.set()
        until = time.monotonic() + 10
        while not cache.state["late"] and time.monotonic() < until:  # the build after the click
            time.sleep(0.02)
        cache.fresh()
        assert cache.state["settings"]["ws_name"] == "Clicked"
    finally:
        go.set()
        never.set()
        cache.close()


def test_health_names_the_slow_part_and_forgets_it(ws, hang, quick_limits):
    assert parts.health_doc(ws)["blocks"] == []
    cache = state_cache.StateCache(ws, "/no/such/orch")
    hang.add("settings")
    try:
        _in_time(cache.get)
        until = time.monotonic() + 10
        while not parts.read_note(ws) and time.monotonic() < until:
            time.sleep(0.02)
        (chip,) = parts.health_doc(ws)["blocks"][0]["items"]
        assert chip["label"].startswith("Slow: Settings, ") and chip["tone"] == "warn"
        later = time.time() + parts.SLOW_SHOWN + 60
        assert parts.health_doc(ws, later)["blocks"] == []
    finally:
        cache.close()


def test_health_names_a_page_that_does_not_answer(monkeypatch):
    monkeypatch.setattr(parts, "SLOW", 0.05)
    said = []
    waiting = parts.Waiting(lambda words, took: said.append(words))
    with waiting.on("/api/tickets"), waiting.on("/api/events"):  # a stream stays open: not counted
        time.sleep(0.1)
        with waiting.on("/api/state"):  # the next request sees that the one before still has no answer
            pass
        assert said == ["Tickets page"]


def test_the_first_look_after_a_rest_shows_the_old_copy_and_says_since_when(ws, monkeypatch):
    from orch_dashboard import events

    cache = state_cache.StateCache(ws, None, events.Revisions(ws))
    go, real = threading.Event(), state_cache.load_state
    try:
        cache.get(request=False)
        (ws / ".orch" / "chat").mkdir(exist_ok=True)
        for i in range(state_cache.REST_PATCH + 2):  # more than the quick reading takes in
            t = json.loads((ws / ".orch" / "tickets" / "t_weekly01.json").read_text())
            t.update(id=f"t_since{i:03d}", title="Made meanwhile")
            (ws / ".orch" / "tickets" / f"{t['id']}.json").write_text(json.dumps(t))
        monkeypatch.setattr(state_cache, "load_state", lambda *a, **kw: (go.wait(30), real(*a, **kw))[1])
        state, _age = _in_time(cache.get, state_cache.REST_WAIT + 2)
        assert state["late"][0]["part"] == "all" and state["late"][0]["since"].endswith("Z")
        assert state["rev"] != cache.state["rev"]
        go.set()
        until = time.monotonic() + 10
        while (
            not any(t["title"] == "Made meanwhile" for t in cache.state["tickets"])
            and time.monotonic() < until
        ):
            time.sleep(0.02)
        assert cache.get()[0]["late"] == []
    finally:
        go.set()
        cache.close()


@pytest.mark.parametrize("changed", ["update", "addon"])
def test_after_an_update_or_an_addon_change_the_last_page_shows_at_once(ws, monkeypatch, changed):
    state_cache.write_saved(ws, {"tickets": [{"id": "t_old", "title": "Before"}], "rev": "old", "addons": []})
    if changed == "update":
        monkeypatch.setattr(state_cache, "_code_mark", lambda: "the new version")
    else:
        (ws / ".orch" / "addons.json").write_text('{"active": {"fleet": {}}}', encoding="utf-8")
    go = threading.Event()
    # the add-on list hangs too
    monkeypatch.setattr(data, "corrected_addons", lambda *a: go.wait(30))
    monkeypatch.setattr(
        state_cache, "load_state", lambda *a, **kw: (go.wait(30), {"tickets": [], "rev": "n"})[1]
    )
    cache = state_cache.StateCache(ws, "/no/such/orch")
    cache.expect_saved()
    with _warming(cache, go):
        state, _age = _in_time(cache.get, 3.0)
        assert [t["title"] for t in state["tickets"]] == ["Before"]
        assert state["late"][0]["part"] == "all" and state["rev"] != "old"


def test_a_copy_kept_because_the_tickets_are_late_is_not_a_full_build(ws, hang, quick_limits, monkeypatch):
    """It is the copy from before: not saved for the next start, and no request takes it for a new build."""
    cache, saved = _cache(ws), []
    try:
        _in_time(cache.get)
        monkeypatch.setattr(cache, "_save_soon", lambda *a: saved.append(a))
        hang.add("tickets")
        built = cache.built_began
        state, _age = _in_time(cache.fresh)
        assert "tickets" in _late(state)
        assert cache.built_began == built and saved == []
    finally:
        cache.close()


@pytest.mark.parametrize("name", ["settings", "tickets"])
def test_a_clicks_answer_leaves_a_late_reading_running(ws, hang, quick_limits, name):
    """The late part's value in that answer is the old one: its reading still counts, none is started beside it."""
    cache = _cache(ws)
    try:
        _in_time(cache.get)
        hang.add(name)
        _in_time(cache.fresh)
        run = cache.parts.known[name].run
        assert run is not None and not run.done.is_set()
        state = _in_time(
            lambda: data.load_state(ws, None, with_settings=True, parts=cache.parts_now(fresh=True))
        )
        cache.invalidate(state)
        assert cache.parts.known[name].run is run
    finally:
        cache.close()


# With Review live (ORCH-6431): a limit never hides that something is missing, and never brings a card back


@pytest.mark.parametrize("name", ["tickets", "review"])
def test_a_build_without_the_cards_says_it_misses_changes(ws, hang, quick_limits, name):
    cache = _cache(ws)
    try:
        _in_time(cache.get)
        until = time.monotonic() + 20
        while cache.state["late"] and time.monotonic() < until:
            time.sleep(0.05)
            cache.fresh()
        assert cache.behind() == 0
        hang.add(name)
        _in_time(cache.fresh)
        assert cache.behind() > 0
        state = _in_time(
            lambda: data.load_state(ws, None, with_settings=True, parts=cache.parts_now(fresh=True))
        )
        cache.invalidate(state, "look")
        assert cache.behind() > 0
    finally:
        cache.close()


def test_a_copy_from_before_a_rest_says_how_old_it_is(ws):
    cache = _cache(ws)
    cache.state, cache.old_at = {"tickets": [], "rev": "r"}, time.time() - 40
    assert cache.behind() >= 40


def test_a_late_review_does_not_undo_a_card_that_came_live(ws, hang, quick_limits, monkeypatch):
    cache = _cache(ws)
    try:
        _in_time(cache.get)
        hang.add("review")
        _in_time(cache.fresh)
        card = {"id": "core:q:t_newcard1:q1", "ticket": "t_newcard1"}

        def with_card(root, orch_bin, s, tids, beside=None):
            return {**s, "review": {**s["review"], "cards": [card]}}, set()

        monkeypatch.setattr(state_cache, "patch_tickets", with_card)
        assert cache._read_in(lambda held: ["t_newcard1"])
        state, _age = _in_time(cache.fresh)
        assert state["review"]["cards"] == [card]
    finally:
        cache.close()


def test_the_last_copy_shows_at_once_and_without_decided_cards_when_a_ticket_reads_slowly(ws, monkeypatch):
    path = ws / ".orch" / "tickets" / "t_7k3f9q.json"
    t = json.loads(path.read_text())
    t["questions"] = [{"id": "q1", "text": "Which?", "answer": "A"}]
    path.write_text(json.dumps(t))
    cards = [{"id": "core:q:t_7k3f9q:q1"}, {"id": "core:q:t_other001:q1"}]
    state_cache.write_saved(ws, {"tickets": [], "rev": "old", "review": {"cards": cards}})
    go = threading.Event()
    monkeypatch.setattr(state_cache, "patch_tickets", lambda r, o, s, ids, **k: (go.wait(30), (s, set()))[1])
    monkeypatch.setattr(
        state_cache, "load_state", lambda *a, **kw: (go.wait(30), {"tickets": [], "rev": "n"})[1]
    )
    cache = state_cache.StateCache(ws, "/no/such/orch")
    cache.expect_saved()
    with _warming(cache, go):
        state, _age = _in_time(cache.get, 4.0)
        assert state["review"]["cards"] == cards[1:]


def test_a_page_answer_never_waits_for_the_places_of_a_running_build(ws, monkeypatch, quick_limits):
    """On a busy computer every page waited 10 to 20 s for its copy while a build ran: the one part an answer reads
    itself (why the line does not move) stood in the queue behind the build's parts."""
    now = {"waiting": ["t_7k3f9q"], "why": "The computer is busy.", "limit": 2, "stands": None}
    monkeypatch.setattr(state_cache, "start_line", lambda root: now)
    cache, release = _cache(ws), threading.Event()
    try:
        build = cache.parts_now()
        for i in range(parts.SIDE):
            build.start(f"slow{i}", release.wait, 30)
        copy = {"tickets": [], "rev": "r", "start_line": {**now, "why": "before"}}
        out, _age = _in_time(lambda: cache._served(copy, time.monotonic()))
        assert out["start_line"] == now
        # it hangs: the last one shows
        monkeypatch.setattr(state_cache, "start_line", lambda root: release.wait(30))
        out, _age = _in_time(lambda: cache._served(copy, time.monotonic()))
        assert out["start_line"] == now
        assert not cache.parts.places.acquire(blocking=False)  # it gave no place back that it never took
    finally:
        release.set()
        cache.close()
