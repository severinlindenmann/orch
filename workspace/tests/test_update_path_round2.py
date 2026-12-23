"""The release and update path, second round of bugs found by reading (each test fails without its fix)."""

from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest
from test_releasekeeper import DEV, MAIN, ROLLUP_DONE, RUN_URL, UN3, gate, go, pr

from orch import addons, autoupdate, pagelaunch, relay, updateinfo, updaterequest
from orch import home as orch_home
from orch import releasekeeper as rk

OLD, NEW = "a" * 40, "b" * 40
RELEASE_34 = ["Merge pull request #9 from u/release/part34\n\nRelease 34: helpers start again"]


# ---- 1. the Update button's status: a runner that died must not stay "running" for ever


def _status_file(root):
    return orch_home.key_dir(root) / "update-status.json"


def _age_status(root, seconds):
    f = _status_file(root)
    d = json.loads(f.read_text(encoding="utf-8"))
    d["at"] = int(time.time() - seconds)
    orch_home._write_private(f, json.dumps(d))


def test_a_running_update_whose_runner_died_is_reported_failed_once(proj):
    """The runner writes "running" first. Ended without a result (the computer restarted, it was stopped):
    the page kept hearing "running", and Settings then shows no Update button any more."""
    pagelaunch.write_update_status(proj, "running")
    assert pagelaunch.take_update_status(proj)["state"] == "running"  # a live update, as before
    _age_status(proj, pagelaunch.UPDATE_TIMEOUT + 600)  # the runner stops a hung install after UPDATE_TIMEOUT
    got = pagelaunch.take_update_status(proj)
    # the page shows "The update did not finish: <reason>": the reason says why, not the same words again
    assert got == {"state": "failed", "reason": "the computer restarted or the update was stopped"}
    assert pagelaunch.take_update_status(proj) is None  # read once, like every result
    assert not _status_file(proj).exists()


def test_a_running_update_within_its_time_stays_running(proj):
    pagelaunch.write_update_status(proj, "running")
    _age_status(proj, pagelaunch.UPDATE_TIMEOUT - 60)
    assert pagelaunch.take_update_status(proj)["state"] == "running"
    assert _status_file(proj).exists()


# ---- 3. the release number of an install whose history GitHub did not answer


def _installed_file():
    return addons.home() / "installed.json"


def test_a_release_number_github_did_not_tell_is_looked_up_later(proj, monkeypatch):
    """After an update GitHub told the new commit but not its history: the commit is saved without a release
    number. Nothing looked it up again, so orch showed "orch main bbbbbbbb" until the next update."""
    monkeypatch.setattr(updateinfo, "_fetch_messages", lambda *a, **k: None)  # the history does not answer
    new_release, _ = updateinfo.after_update(OLD, 33, NEW)
    addons._save_installed(NEW, new_release)  # what the update's last step does
    assert json.loads(_installed_file().read_text()) == {"sha": NEW}
    monkeypatch.setattr(addons, "_source_sha", lambda: NEW)
    monkeypatch.setattr(updateinfo, "_fetch_messages", lambda kind, a, b=None: RELEASE_34)  # it answers again
    info = updateinfo.info(use_cache=False)
    assert info["installed"]["release"] == 34 and info["installed"]["label"] == "orch 34"
    assert json.loads(_installed_file().read_text()) == {"sha": NEW, "release": 34}


@pytest.mark.parametrize("answer", [None, [], ["Merge pull request #5 from u/x\n\nfix: no release here"]])
def test_no_release_number_to_find_leaves_the_record_alone(proj, monkeypatch, answer):
    addons._save_installed(NEW, None)
    before = _installed_file().read_text()
    monkeypatch.setattr(updateinfo, "_fetch_messages", lambda *a, **k: answer)
    updateinfo.resolve_pending()
    assert _installed_file().read_text() == before


def test_a_known_release_number_is_not_asked_again(proj, monkeypatch):
    addons._save_installed(NEW, 33)
    monkeypatch.setattr(updateinfo, "_fetch_messages", lambda *a, **k: 1 / 0)
    updateinfo.resolve_pending()
    assert json.loads(_installed_file().read_text()) == {"sha": NEW, "release": 33}


# ---- 4. an allowed update request while orch cannot tell whether it is up to date


@pytest.fixture
def asked(proj, monkeypatch):
    """One allowed update request of another workspace, and an install whose commit is not recorded."""
    monkeypatch.setattr(updateinfo, "installed", lambda: {"sha": None, "release": None})
    monkeypatch.setattr(
        updateinfo,
        "info",
        lambda use_cache=True: {
            "installed": {"sha": None, "release": None, "label": "orch 0.1.0"},
            "newest": {"sha": NEW, "release": 17, "label": "orch 17"},
            "update_available": None,  # unknown: nothing recorded about the installed commit
            "changes": [],
        },
    )
    monkeypatch.setattr(autoupdate, "_update_under_way", lambda: False)
    sent = []
    monkeypatch.setattr(relay, "send_text", lambda root, to, text, **kw: sent.append(text) or {})
    item = {
        "id": "m_" + "a" * 16,
        "root": str(proj.resolve()),
        "from": "ws_mgmtwks001",
        "ticket": None,
        "at": int(time.time()),
        "by": "agent:claude",
        "state": "allowed",
        "decided_by": "human:Severin",
    }
    updaterequest._save([item])
    return SimpleNamespace(root=proj, sent=sent)


def test_an_update_request_is_not_answered_up_to_date_when_orch_cannot_tell(asked):
    """The installed commit is not recorded (GitHub did not answer at install time): orch does not know
    whether it is current. The sender was told "Already up to date" and the allowed update never ran."""
    calls = []
    out = autoupdate.tick(asked.root, lambda: calls.append(1) or 999_999, now=time.time())
    assert not any("Already up to date" in t for t in asked.sent)
    assert out == "started" and calls == [1]  # the person allowed it: the update itself settles the version
    assert updaterequest.waiting()  # still open: the sender hears the outcome of the update


def test_without_a_request_an_unknown_version_starts_nothing(asked):
    updaterequest._save([])
    autoupdate.set_enabled(True)
    calls = []
    assert autoupdate.tick(asked.root, lambda: calls.append(1) or 1, now=time.time()) == "current"
    assert calls == []


# ---- 5. the release keeper: a check's older failed try does not count once its newest try passed


def _check(name, conclusion, started, run_id):
    return {
        "name": name,
        "status": "COMPLETED",
        "conclusion": conclusion,
        "startedAt": started,
        "detailsUrl": RUN_URL.format(run_id),
    }


OLD_RED = _check("flaky", "FAILURE", "2026-11-17T01:00:00Z", 11)
NEW_GREEN = _check("flaky", "SUCCESS", "2026-11-17T02:00:00Z", 11)


def test_failed_checks_reads_the_newest_try_of_each_check():
    assert rk.checks_green([OLD_RED, NEW_GREEN, ROLLUP_DONE]) == "green"
    assert rk.failed_checks([OLD_RED, NEW_GREEN, ROLLUP_DONE]) == []
    assert rk.failed_checks([NEW_GREEN, OLD_RED, ROLLUP_DONE]) == []  # whatever the order
    still = _check("broken", "FAILURE", "2026-11-17T02:00:00Z", 12)
    assert rk.failed_checks([OLD_RED, NEW_GREEN, still]) == ["broken"]


def test_the_red_ticket_names_only_the_checks_that_are_still_red(tmp_path, capsys):
    """A flaky check went green on its second try, another one stayed red: the ticket (and the exception
    the keeper records for a linked fix) named both."""
    still = _check("broken", "FAILURE", "2026-11-17T02:00:00Z", 12)
    st = {"release": dict(gate(), reran={"runs": ["11", "12"], "at": "2000-01-01T00:00:00Z"})}
    out = go(
        tmp_path,
        capsys,
        state=st,
        open_release={"number": 9031},
        prs=pr(checks=[OLD_RED, NEW_GREEN, still, ROLLUP_DONE]),
        heads={"develop": DEV, "main": MAIN, "unreleased": UN3},
    )
    assert out["did"] == ["ticket:Release 31 checks are red: broken"]


def test_a_release_merged_after_a_green_second_try_has_no_proof_gap(tmp_path, capsys):
    """Merged while the keeper still watched its checks: "red checks with no recorded exception: flaky" was
    written on the role ticket although the check's newest try had passed."""
    out = go(
        tmp_path,
        capsys,
        state={"release": gate()},
        open_release=None,
        prs=pr("MERGED", checks=[OLD_RED, NEW_GREEN, ROLLUP_DONE]),
    )
    assert not any("no recorded exception" in text for text in out["did"] + out["lines"]), out
