"""orch Companion card on About & updates (ORCH-1721): the newest release is picked like the app picks its update."""

from __future__ import annotations

from orch import addons  # noqa: F401 - imported first, so the isolation fixture fakes its real home

from orch_dashboard import update

BASE = "https://github.com/severinlindenmann/orch/releases"


def rel(v, draft=False, pre=False, asset=None, url=None):
    name = asset or f"orch-Companion-{v}.zip"
    return {
        "tag_name": f"companion-v{v}",
        "draft": draft,
        "prerelease": pre,
        "html_url": f"{BASE}/tag/companion-v{v}",
        "assets": [{"name": name, "browser_download_url": url or f"{BASE}/download/companion-v{v}/{name}"}],
    }


def test_newest_plain_release_with_its_zip():
    rows = [
        rel("0.1.10"),
        rel("0.2.0", draft=True),
        rel("0.3.0", pre=True),
        rel("0.1.9"),
        rel("0.4.0", asset="other.zip"),
        rel("0.5.0", url="https://evil.example/orch-Companion-0.5.0.zip"),
        {"tag_name": "release-41", "draft": False, "prerelease": False, "assets": []},
        {"tag_name": "companion-v01.0.0", "draft": False, "prerelease": False, "assets": []},
        "junk",
    ]
    assert update.pick_companion(rows) == {
        "version": "0.1.10",
        "url": f"{BASE}/download/companion-v0.1.10/orch-Companion-0.1.10.zip",
        "page": f"{BASE}/tag/companion-v0.1.10",
    }
    assert update.pick_companion([]) is None
    assert update.pick_companion({"message": "rate limited"}) is None


def test_offline_gives_the_release_list_and_asks_again_after_an_hour():
    calls = []

    def down():
        calls.append(1)
        raise OSError("offline")

    assert update.companion_download(fetch=down, now=1000) == {"page": update.COMPANION_PAGE}
    assert update.companion_download(fetch=down, now=1500) == {"page": update.COMPANION_PAGE}
    assert len(calls) == 1
    got = update.companion_download(fetch=lambda: [rel("0.1.1")], now=1000 + update.COMPANION_RETRY + 1)
    assert got["version"] == "0.1.1"
    # a good answer is kept a day for every workspace of this computer (ORCH-3044), also over a failed look
    later = 1000 + update.COMPANION_RETRY + 1 + 20 * 3600
    assert update.companion_download(fetch=down, now=later)["version"] == "0.1.1"
    assert len(calls) == 1
    assert update.companion_download(fetch=down, now=later + 5 * 3600)["version"] == "0.1.1"
    assert len(calls) == 2


def test_latest_file_shape():
    zip_ = f"{BASE}/download/companion-v0.2.0/orch-Companion-0.2.0.zip"
    assert update.pick_latest({"v": 1, "version": "0.2.0", "zip": zip_}) == {
        "version": "0.2.0",
        "url": zip_,
        "page": f"{BASE}/tag/companion-v0.2.0",
    }
    for bad in (
        {"v": 2, "version": "0.2.0", "zip": zip_},
        {"v": True, "version": "0.2.0", "zip": zip_},
        {"v": 1, "version": "0.3.0", "zip": zip_},
        {"v": 1, "version": "01.2.0", "zip": zip_.replace("0.2.0", "01.2.0")},
        {"v": 1, "version": "0.2.0", "zip": zip_.replace("severinlindenmann", "someone")},
        {"v": 1, "version": "0.2.0", "zip": zip_.replace("https", "http")},
        [],
        None,
    ):
        assert update.pick_latest(bad) is None


def test_the_small_file_first_and_the_api_list_once_a_week(monkeypatch):
    import io
    import json

    asked = []
    zip_ = f"{BASE}/download/companion-v0.2.0/orch-Companion-0.2.0.zip"
    listed = {"rows": [rel("0.1.9")]}

    def urlopen(req, timeout=None):
        asked.append(req.full_url)
        if req.full_url == update.COMPANION_LATEST:
            return io.BytesIO(json.dumps({"v": 1, "version": "0.2.0", "zip": zip_}).encode())
        if req.full_url == update.COMPANION_RELEASES:
            return io.BytesIO(json.dumps(listed["rows"]).encode())
        raise AssertionError(req.full_url)

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    t = 1_000_000.0
    assert update.companion_download(now=t)["version"] == "0.2.0"  # the file wins over an older list
    assert asked == [update.COMPANION_LATEST, update.COMPANION_RELEASES]  # the first look checks the list too
    asked.clear()
    assert update.companion_download(now=t + update.COMPANION_EVERY + 1)["version"] == "0.2.0"
    assert asked == [update.COMPANION_LATEST]  # a day later: only the file (no API ask)
    asked.clear()
    listed["rows"] = [rel("0.3.0")]  # the file was not updated, the list has a newer release
    assert update.companion_download(now=t + update.COMPANION_LIST_EVERY + 1)["version"] == "0.3.0"
    assert asked == [update.COMPANION_LATEST, update.COMPANION_RELEASES]


def test_a_refused_orch_folder_still_gets_an_answer(monkeypatch):
    """ORCH-3100: on our own Mac runner the job's orch folder lies outside the runner account's home, so orch
    refuses it (ORCH_HOME_STRICT). The card then links the release list and GitHub is not asked; before, the
    refusal ended the request with no answer at all (net::ERR_EMPTY_RESPONSE in page-smoke)."""
    from orch import ghlook
    from orch.errors import Refused

    def refused():
        raise Refused("ORCH_HOME is not a trusted folder")

    monkeypatch.setattr(ghlook, "_home", refused)
    calls = []
    got = update.companion_download(fetch=lambda: calls.append(1) or [rel("0.1.1")], now=1000)
    assert got == {"page": update.COMPANION_PAGE} and calls == []
