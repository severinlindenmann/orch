"""Release and update path, third round of bugs found by reading: each test failed on develop."""

import json

from orch import releasekeeper as rk

DEV, MAIN = "d" * 40, "m" * 40


def cfg(tmp_path, **over):
    base = dict(
        keeper="ORCH-79",
        repo="severinlindenmann/orch",
        workflows="ci.yml:windows=true,e2e.yml",
        servers="relay,publish",
        clone=str(tmp_path / "clone"),
        run_dir=tmp_path,
    )
    return rk.Cfg(None, **{**base, **over})


def test_an_urgent_pull_request_merged_in_a_queue_group_releases_at_once(tmp_path):
    """The merge queue merges pull requests as a group: the merge commit names the group's own pull request
    (#900), its title the members. The urgent label sits on a member, so it was never seen and the release
    waited out the pace."""
    group = {
        "sha": "1" * 40,
        "at": "2026-11-17T00:00:00+00:00",
        "subject": "Merge pull request #900 from severinlindenmann/orch-queue/develop-1798020490-505a95",
        "title": "Merge queue: #5, #6",
    }
    sim = {
        "heads": {"develop": DEV, "main": MAIN, "unreleased": [group]},
        "last_release": 30,
        "last_release_at": rk.now().isoformat(),
        "urgent": [6],
    }
    w = rk.World(None, cfg(tmp_path), json.loads(json.dumps(sim)))
    st: dict = {}
    lines = rk.pass_once(w, st, "ORCH-79", None)
    assert "dispatch:ci.yml" in w.did, lines
    assert any("urgent" in ln and "#6" in ln for ln in lines), lines
    assert st["release"]["phase"] == "testing"


def test_an_urgent_label_on_the_group_of_older_work_still_does_not_count(tmp_path):
    group = {
        "sha": "1" * 40,
        "at": "2026-11-17T00:00:00+00:00",
        "subject": "Merge pull request #900 from severinlindenmann/orch-queue/develop-1798020490-505a95",
        "title": "Merge queue: #5, #6",
    }
    sim = {
        "heads": {"develop": DEV, "main": MAIN, "unreleased": [group]},
        "last_release": 30,
        "last_release_at": rk.now().isoformat(),
        "urgent": [77],
    }
    w = rk.World(None, cfg(tmp_path), json.loads(json.dumps(sim)))
    rk.pass_once(w, {}, "ORCH-79", None)
    assert w.did == []


def test_the_prepared_programs_of_fix_releases_are_cleaned_up_too(tmp_path):
    """A fix release is numbered 33.1: its prepared server program lands in <server>-r33.1, a name the
    cleanup did not know, so every fix release left its program on disk for good."""
    c = cfg(tmp_path)
    names = ["relay-r31", "relay-r32", "relay-r32.1", "relay-r33.1", "publish-r32.1", "relay-notes"]
    for name in names:
        (c.stage_dir / name).mkdir(parents=True)
        (c.stage_dir / name / "orch-relay").write_text("program")
    w = rk.World(None, c)  # the real world: only its own folder is touched
    w.drop_old_stages("relay")
    left = sorted(p.name for p in c.stage_dir.iterdir())
    assert left == ["publish-r32.1", "relay-notes", "relay-r32.1", "relay-r33.1"]


def test_a_fix_release_is_newer_than_its_release_when_staged_programs_are_kept(tmp_path):
    c = cfg(tmp_path)
    for name in ("relay-r9", "relay-r10", "relay-r10.2", "relay-r10.10"):
        (c.stage_dir / name).mkdir(parents=True)
    rk.World(None, c).drop_old_stages("relay")
    assert sorted(p.name for p in c.stage_dir.iterdir()) == ["relay-r10.10", "relay-r10.2"]
