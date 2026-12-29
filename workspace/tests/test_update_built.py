"""The installed code names its own commit and release (ORCH-6673): after an update whose install record is
stale or was never written (the release keeper's), `orch --version` and the dashboard still name the release
whose code runs."""

# ruff: noqa: F811 (pytest fixtures imported from other test files are named again as arguments)
import json
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest
from test_addons import run, uv_calls  # noqa: F401
from test_addons_upgrade import github  # noqa: F401
from test_update_text import A40, B40, source  # noqa: F401

from orch import addons, autoupdate, updateinfo

REPO = Path(__file__).resolve().parents[2]
SUBJECT = "Merge pull request #7267 from severinlindenmann/release/part111-1229"


@pytest.fixture
def built(tmp_path, monkeypatch):
    """Stand in for the stamp file of the installed package; write() is what an install does to it."""
    path = tmp_path / "built.txt"
    path.write_text("$Format:%H$\n$Format:%s$\n", encoding="utf-8")
    monkeypatch.setattr(updateinfo, "BUILT", path)

    def write(sha, subject=SUBJECT):
        path.write_text(f"{sha}\n{subject}\n", encoding="utf-8")

    return write


def _record(**kw):
    addons.home().mkdir(parents=True, exist_ok=True)
    (addons.home() / "installed.json").write_text(json.dumps(kw), encoding="utf-8")


def _stored():
    return json.loads((addons.home() / "installed.json").read_text(encoding="utf-8"))


def test_a_stale_record_never_names_the_code(proj, built):
    _record(sha=A40, release=110)
    built(B40)
    assert updateinfo.installed() == {"sha": B40, "release": 111}
    assert updateinfo.current_label(with_build=False) == "orch 111"  # --version, status and the dashboard


def test_a_stale_record_and_a_commit_that_is_no_release(proj, built):
    _record(sha=A40, release=110)
    built(B40, "A fix pushed straight to main")
    assert updateinfo.installed() == {"sha": B40, "release": None}


def test_the_record_keeps_the_release_of_the_same_commit(proj, built):
    _record(sha=B40, release=111)
    built(B40, "A development commit after release 111")
    assert updateinfo.installed() == {"sha": B40, "release": 111}


def test_without_a_stamp_the_record_counts(proj, built):
    _record(sha=A40, release=110)  # a git or folder install, a checkout: the placeholders stay
    assert updateinfo.installed() == {"sha": A40, "release": 110}


def test_update_records_the_installed_commit_not_the_sources_answer(
    proj,
    run,
    source,
    built,
    monkeypatch,
):
    # the release keeper's `orch update --json` just after the merge: the source still names the old commit
    built(A40, "Merge pull request #7227 from severinlindenmann/release/part110-1228")
    _record(sha=A40, release=110)
    monkeypatch.setattr(addons, "_source_sha", lambda: A40)
    install = addons.run_uv

    def install_111(args):
        install(args)
        built(B40)

    monkeypatch.setattr(addons, "run_uv", install_111)
    code, _out, err = run("update", "--json")
    assert code == 0, err
    assert _stored() == {"sha": B40, "release": 111}


def test_an_update_the_restart_ends_has_recorded_the_new_release(
    proj,
    run,
    source,
    built,
    monkeypatch,
):
    _record(sha=A40, release=110)
    install = addons.run_uv

    def install_111(args):
        install(args)
        built(B40)

    def killed(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(addons, "run_uv", install_111)
    monkeypatch.setattr(addons, "_restart_updated", killed)  # the restart took the updater with it
    with pytest.raises(KeyboardInterrupt):
        run("update", "--json")
    assert _stored() == {"sha": B40, "release": 111}  # written before the restart
    assert updateinfo.current_label(with_build=False) == "orch 111"


def test_a_failed_project_step_names_the_new_code_and_is_run_again(proj, built, monkeypatch):
    # the new code is in place, the step after it failed: not a success, the update is still offered
    _record(sha=A40, release=110)
    built(B40)
    monkeypatch.setattr(addons, "_source_sha", lambda: B40)
    monkeypatch.setattr(updateinfo, "_fetch_messages", lambda *a: [])
    assert updateinfo.current_label(with_build=False) == "orch 111"
    assert updateinfo.unfinished()
    assert updateinfo._compute()["update_available"] is True
    assert _settled(proj, from_sha=A40, to_sha=B40) == "failed"
    _record(sha=B40, release=111)  # the next run finishes it: from and to are the same commit by then
    assert updateinfo._compute()["update_available"] is False
    assert _settled(proj, from_sha=B40, to_sha=B40) == "updated"


def _settled(root, **attempt):
    return autoupdate._settle(root, {"attempt": {"at": 1, **attempt}}, 10_000.0)


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_source_zip_carries_the_commit_and_release(tmp_path, monkeypatch):
    # GitHub's zip download is `git archive`: the repository's attributes must fill the placeholders
    repo = tmp_path / "repo"
    (repo / "workspace/src/orch").mkdir(parents=True)
    for rel in (".gitattributes", "workspace/src/orch/built.txt"):
        shutil.copy(REPO / rel, repo / rel)

    def git(*args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-q")
    git("add", "-A")
    git("commit", "-q", "--no-verify", "-m", f"{SUBJECT}\n\nRelease 111")
    git("archive", "--format=zip", "-o", str(tmp_path / "a.zip"), "HEAD")
    with zipfile.ZipFile(tmp_path / "a.zip") as z:
        z.extract("workspace/src/orch/built.txt", tmp_path / "out")
    monkeypatch.setattr(updateinfo, "BUILT", tmp_path / "out/workspace/src/orch/built.txt")
    assert updateinfo.built() == {"sha": git("rev-parse", "HEAD"), "release": 111}
