"""One machine-wide GitHub look for updates (ORCH-3044): every workspace shares the answer, a release install
asks about once a day, answers by commit are kept, and GitHub's limit answer holds every process."""

from __future__ import annotations

import base64
import io
import json
from urllib.error import HTTPError

import pytest

from orch import addons, ghlook, updateinfo, updatenotes

OLD, NEW = "a" * 40, "b" * 40
API = "https://api.github.com/repos/severinlindenmann/orch"
REAL_FETCH = (
    updateinfo._fetch_messages
)  # conftest stubs it for every test; these use it against a fake GitHub


@pytest.fixture
def github(proj, monkeypatch):
    """A release install from the official GitHub source with a fake GitHub: counts the asks."""
    monkeypatch.setattr(addons, "repo", lambda: "https://github.com/severinlindenmann/orch")
    monkeypatch.setattr(addons, "ref", lambda: "main")
    monkeypatch.setattr(addons, "pinned", lambda: None)
    addons.home().mkdir(parents=True, exist_ok=True)
    (addons.home() / "installed.json").write_text(json.dumps({"sha": OLD, "release": 15}))
    calls: list[str] = []
    state = {"head": NEW, "refuse": None}

    def urlopen(req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else req
        calls.append(url)
        if state["refuse"]:
            code, headers = state["refuse"]
            raise HTTPError(url, code, "limit", headers, io.BytesIO(b"{}"))
        if url == f"{API}/commits/main":
            body = state["head"].encode()
        elif url.startswith(f"{API}/commits?sha="):
            body = json.dumps(
                [{"commit": {"message": "Merge pull request #9 from u/release/part16\n\nR"}}]
            ).encode()
        elif url.startswith(f"{API}/compare/"):
            body = json.dumps(
                {"commits": [{"commit": {"message": "Merge pull request #5 from u/x\n\nA fix"}}]}
            ).encode()
        elif url.startswith(f"{API}/contents/{updatenotes.IN_REPO}?ref="):  # the update notes at that commit
            body = json.dumps({"content": base64.b64encode(b"[]").decode()}).encode()
        else:
            raise AssertionError(url)
        return io.BytesIO(body)

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    monkeypatch.setattr(updateinfo, "_fetch_messages", REAL_FETCH)
    return calls, state


def test_every_workspace_shares_one_answer_for_a_day(github, monkeypatch):
    calls, _ = github
    first = updateinfo.info()
    assert first["newest"]["release"] == 16 and first["update_available"] is True
    n = len(calls)
    assert n == 4  # newest commit, its release, the changes, its update notes (kept by commit)
    # a second dashboard (another process) reads the same file: no ask
    assert updateinfo.info() == first and len(calls) == n
    # a day later: one look; the release of a known commit and the changes come from the file
    t = ghlook.time.time()
    monkeypatch.setattr(ghlook.time, "time", lambda: t + updateinfo.LOOK_EVERY + 1)
    monkeypatch.setattr(updateinfo.time, "time", lambda: t + updateinfo.LOOK_EVERY + 1)
    updateinfo.info()
    assert len(calls) == n + 1 and calls[-1] == f"{API}/commits/main"


def test_check_again_asks_at_most_every_five_minutes(github, monkeypatch):
    calls, _ = github
    updateinfo.info()
    n = len(calls)
    updateinfo.check_again()
    assert len(calls) == n  # just looked
    t = ghlook.time.time()
    monkeypatch.setattr(ghlook.time, "time", lambda: t + updateinfo.AGAIN_EVERY + 1)
    monkeypatch.setattr(updateinfo.time, "time", lambda: t + updateinfo.AGAIN_EVERY + 1)
    updateinfo.check_again()
    assert len(calls) == n + 1


def test_limit_answer_holds_every_process_and_keeps_the_last_good_answer(github, monkeypatch):
    calls, state = github
    good = updateinfo.info()
    t = ghlook.time.time()
    state["refuse"] = (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(t) + 1800)})
    monkeypatch.setattr(ghlook.time, "time", lambda: t + 400)
    monkeypatch.setattr(updateinfo.time, "time", lambda: t + 400)
    got = updateinfo.check_again()
    assert got == good  # the failed look shows the last good answer, not "could not check"
    assert ghlook.held() is not None
    n = len(calls)
    # held: nothing asks GitHub before the reset, also not Check again
    monkeypatch.setattr(ghlook.time, "time", lambda: t + 800)
    monkeypatch.setattr(updateinfo.time, "time", lambda: t + 800)
    assert updateinfo.check_again() == good
    assert len(calls) == n
    with pytest.raises(ghlook.Held):
        ghlook.open_api(f"{API}/commits/main")


def test_failed_look_without_a_good_one_tries_again_after_an_hour(github, monkeypatch):
    calls, state = github
    state["refuse"] = (500, {})
    assert updateinfo.info()["newest"] is None
    n = len(calls)
    t = ghlook.time.time()
    monkeypatch.setattr(ghlook.time, "time", lambda: t + 1800)
    monkeypatch.setattr(updateinfo.time, "time", lambda: t + 1800)
    updateinfo.info()
    assert len(calls) == n  # not yet
    state["refuse"] = None
    monkeypatch.setattr(ghlook.time, "time", lambda: t + updateinfo.RETRY_FAILED + 1)
    monkeypatch.setattr(updateinfo.time, "time", lambda: t + updateinfo.RETRY_FAILED + 1)
    assert updateinfo.info()["newest"]["release"] == 16


def test_development_build_looks_every_fifteen_minutes(github, monkeypatch):
    monkeypatch.setattr(addons, "ref", lambda: "develop")
    assert updateinfo.look_every() == updateinfo.BRANCH_LOOK_EVERY
    monkeypatch.setattr(addons, "ref", lambda: "main")
    assert updateinfo.look_every() == updateinfo.LOOK_EVERY == 24 * 3600


def test_forget_asks_again(github):
    calls, _ = github
    updateinfo.info()
    n = len(calls)
    updateinfo.forget()
    updateinfo.info()
    assert len(calls) > n


@pytest.mark.parametrize(
    ("code", "headers", "held"),
    [
        (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "2000"}, 2005),
        (429, {"Retry-After": "120"}, 1125),
        (429, {}, 1000 + ghlook.HOLD_DEFAULT + 5),
        (403, {"X-RateLimit-Remaining": "12"}, None),  # a private repository, not the limit
        (404, {"X-RateLimit-Remaining": "0"}, None),
        (403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(10**9)}, 1000 + ghlook.HOLD_MAX),
        (403, {"X-RateLimit-Remaining": "x", "Retry-After": "nope"}, None),
    ],
)
def test_hold_from_limit_answers(code, headers, held):
    assert ghlook.hold_for(code, headers, now=1000) == held


def test_broken_file_is_an_empty_one(proj):
    addons.home().mkdir(parents=True, exist_ok=True)
    (addons.home() / ghlook.FILE).write_text("{not json")
    assert ghlook.held() is None and ghlook.shared_get("orch", 1) is None and ghlook.fixed_get("x") is None
    ghlook.shared_put("orch", 1, {"a": 1})
    assert ghlook.shared_get("orch", 1)["value"] == {"a": 1}


def test_fixed_answers_are_capped(proj):
    for i in range(ghlook.FIXED_MAX + 5):
        ghlook.fixed_put(f"k{i}", [str(i)])
    fixed = json.loads((addons.home() / ghlook.FILE).read_text())["fixed"]
    assert len(fixed) == ghlook.FIXED_MAX


def test_only_github_api_addresses(proj):
    with pytest.raises(ValueError):
        ghlook.open_api("https://example.com/x")


def test_a_look_in_the_future_counts_as_old(proj):
    assert ghlook.age({"at": 5000}, now=1000) == float("inf")
    assert ghlook.age({"at": 900, "tried_at": 950}, now=1000) == 50


def test_no_write_without_the_lock(proj, monkeypatch):
    import contextlib

    from orch import procs

    @contextlib.contextmanager
    def busy(path, wait=0):
        yield False

    monkeypatch.setattr(procs, "file_lock", busy)
    ghlook.shared_put("orch", 1, {"a": 1})
    assert ghlook.shared_get("orch", 1) is None
