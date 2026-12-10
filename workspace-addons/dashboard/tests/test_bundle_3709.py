"""ORCH-3709: the small findings of the 10 Dec dashboard bug hunt, one test each."""

import json
import math

import pytest

from orch_dashboard import data, diagapi, mobile, remote, service

from .conftest import VIEW


def test_1_a_digit_that_int_cannot_read_is_not_a_number(monkeypatch):
    with pytest.raises(remote.Invalid):
        remote._port("²")
    monkeypatch.setenv("ORCH_PREFERRED_PORT", "8²")
    assert service._preferred_port() is None
    monkeypatch.setenv("ORCH_PREFERRED_PORT", "8430")
    assert service._preferred_port() == 8430


def test_2_an_event_name_that_is_not_text_is_dropped():
    for ev in ([], {}, 3, None):
        assert diagapi.clean_event({"ev": ev}) is None


@pytest.mark.parametrize("name", ["Übersicht Q3.pdf", "Preisliste 2026.xlsx", "a..b.txt", "_notes.md"])
def test_3_group_share_takes_names_with_umlauts_and_spaces(name):
    words, _flags, _ = mobile._group_share({"ticket": "t_abcdef", "file": name})
    assert words[-1] == f".orch/tickets/t_abcdef/artifacts/{name}"


@pytest.mark.parametrize(
    "name",
    ["", "..", "../x", "a/b", "a\\b", "c:x", "-rf", ".hidden", " lead", "trail.", "trail ", "a\x00b", "a\nb"],
)
def test_3_group_share_still_refuses_paths_and_odd_names(name):
    with pytest.raises(Exception, match="Choose a file"):
        mobile._group_share({"ticket": "t_abcdef", "file": name})


def test_4_a_file_saved_with_a_bom_is_read(tmp_path):
    f = tmp_path / "x.json"
    f.write_bytes(b"\xef\xbb\xbf" + json.dumps({"a": 1}).encode())
    assert data._load(f) == {"a": 1}


def test_5_the_review_cache_is_trimmed_under_its_lock(monkeypatch, tmp_path):
    monkeypatch.setattr(
        data, "_REVIEW_CACHE", {("old", str(i), "h", "t"): {} for i in range(data._REVIEW_CACHE_MAX)}
    )
    monkeypatch.setattr(data, "_review_key", lambda root, tid: ("r", tid, "h", "tip1"))
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: {"tip": "tip1", "files": 1})
    assert data._copy_review("orch", tmp_path, "t_abcdef") == {"tip": "tip1", "files": 1}
    assert len(data._REVIEW_CACHE) == data._REVIEW_CACHE_MAX
    assert data._REVIEW_LOCK.acquire(timeout=1)  # never left held
    data._REVIEW_LOCK.release()


def test_6_a_failed_run_status_call_keeps_the_runs_that_were_known(monkeypatch, tmp_path):
    (tmp_path / ".orch").mkdir()
    monkeypatch.setattr(data, "_RUNS", {})
    monkeypatch.setattr(data, "_RUN_SIGNATURES", {})
    tickets = [{"id": "t_aaaaaa", "status": "doing"}, {"id": "t_bbbbbb", "status": "doing"}]
    answers = [{"runs": {"t_aaaaaa": {"running": True}, "t_bbbbbb": {"running": True}}}, None]
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: answers.pop(0))
    first = data.load_runs(tmp_path, "orch", tickets, fresh=True)
    assert set(first) == {"t_aaaaaa", "t_bbbbbb"}
    again = data.load_runs(tmp_path, "orch", tickets, fresh=True)  # timed out: no answer
    assert again == first  # the runs never vanish from the page
    monkeypatch.setattr(data, "run_orch", lambda *a, **k: {"runs": {}})
    assert data.load_runs(tmp_path, "orch", tickets, fresh=True) == {}  # a real answer still counts


def test_7_invalidate_keeps_the_look_taken_before_the_read(tmp_path):
    from orch_dashboard.state_cache import StateCache

    class Rev:
        n = 0

        def fingerprint(self, **k):
            return f"look{self.n}"

    cache = StateCache(tmp_path, None, Rev())
    before = cache.look()
    Rev.n = 1  # a change while the state was read
    cache.invalidate({"rev": "r", "tickets": []}, before)
    assert cache.sig == "look0"  # so the change is still seen as new
    cache.invalidate({"rev": "r", "tickets": []})
    assert cache.sig is None  # no look given: counts as changed, a build follows


def _view(**block):
    v = json.loads(VIEW.read_text())
    v["blocks"] = [block]
    return v


def test_8_view_values_with_a_trailing_newline_are_refused():
    from orch_dashboard import views

    assert views._LINK.fullmatch("t_abcdef") and not views._LINK.fullmatch("t_abcdef\n")
    assert views._LINK.fullmatch("https://x.y/") and not views._LINK.fullmatch("https://x.y/\n")
    for rx in (views._KEY, views._TIME, views._DATE, views._TAG, views._ICON):
        assert not any(rx.fullmatch(s + "\n") for s in ("a", "2026-12-10", "2026-12-10T10:00:00Z"))


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_9_nan_and_infinity_never_reach_the_page(bad):
    from orch_dashboard.views import _finite, _num, check_view

    assert not _finite(bad) and not _num(bad)
    out = check_view(_view(type="stat", label="Open", value=bad))
    text = json.dumps(out, allow_nan=False)  # raises if a NaN or Infinity got through
    assert "NaN" not in text and "Infinity" not in text


def test_13_the_screens_seen_stay_few_and_are_kept_as_a_hash(monkeypatch):
    from orch_dashboard import termsession

    monkeypatch.setattr(termsession, "_SEEN", {})
    monkeypatch.setattr(termsession, "_SEEN_MAX", 5)
    for i in range(20):
        termsession.waiting_input(("sock", f"s{i}"), "x" * 10_000 + str(i), now=float(i))
    assert len(termsession._SEEN) == 5 and ("sock", "s19") in termsession._SEEN
    assert all(len(v[0]) == 32 for v in termsession._SEEN.values())  # never the whole screen text
    key = ("sock", "q")
    screen = "Do you want to proceed? (y/n)"
    termsession.waiting_input(key, screen, now=0.0)
    assert (
        termsession.waiting_input(key, screen, now=termsession.QUIET + 1) is True
    )  # the quiet rule still works


def test_14_other_workspaces_are_asked_side_by_side_and_capped(monkeypatch, tmp_path):
    import threading
    import time

    from orch_dashboard import look

    others = []
    for i in range(look.MAX_WORKSPACES + 10):
        d = tmp_path / f"w{i}"
        (d / ".orch").mkdir(parents=True)
        others.append(
            {
                "workspace": str(d),
                "name": f"W{i}",
                "addons": [{"addon": "dashboard", "url": "http://127.0.0.1:9/"}],
            }
        )
    asked, busy, most = [], [0], [0]
    mem = threading.Lock()

    def run_orch(orch_bin, args, root, timeout=5.0):
        if args[:1] == ["status"]:
            return others
        with mem:
            asked.append(root)
            busy[0] += 1
            most[0] = max(most[0], busy[0])
        time.sleep(0.02)
        with mem:
            busy[0] -= 1
        return [1, 2]

    monkeypatch.setattr(data, "run_orch", run_orch)
    out = look._workspaces(tmp_path, "orch")
    assert len(out) == look.MAX_WORKSPACES and len(asked) == look.MAX_WORKSPACES
    assert [w["name"] for w in out] == [f"W{i}" for i in range(look.MAX_WORKSPACES)]  # the order is kept
    assert all(w["needs"] == 2 for w in out)
    assert 1 < most[0] <= look.NEEDS_WORKERS


def test_17_a_reader_holding_the_file_on_windows_is_waited_out(monkeypatch, tmp_path):
    import os

    from orch import procs

    from orch_dashboard import runfiles, sessionprefs

    real, fails = os.replace, [2]

    def busy_replace(src, dst):
        if fails[0]:
            fails[0] -= 1
            raise PermissionError(13, "in use")
        return real(src, dst)

    monkeypatch.setattr(procs, "_FILE_BUSY", True)
    monkeypatch.setattr(os, "replace", busy_replace)
    (tmp_path / ".orch").mkdir()
    assert sessionprefs.set_pin(tmp_path, "t_abcdef", True)["pins"] == {"t_abcdef": True}
    fails[0] = 2
    runfiles.write_json(tmp_path / "x.json", {"a": 1})
    assert json.loads((tmp_path / "x.json").read_text()) == {"a": 1}


def test_18_a_click_moves_the_ticket_in_the_per_status_totals(ws):
    from .conftest import _ticket

    tid = "t_count0001"
    before = _ticket(tid, "Counts", "open", checklist=[], ext={}, questions=[])
    (ws / ".orch" / "tickets" / f"{tid}.json").write_text(json.dumps({**before, "status": "active"}))
    state = {
        "tickets": [before],
        "needs": [],
        "runs": {},
        "ticket_counts": {"total": 3, "by_status": {"open": 2, "done": 1}},
    }
    out = data.patch_ticket(ws, None, state, tid)
    assert out["ticket_counts"] == {"total": 3, "by_status": {"open": 1, "done": 1, "active": 1}}
    assert state["ticket_counts"]["by_status"]["open"] == 2  # the held state itself is not changed
