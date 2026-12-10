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
