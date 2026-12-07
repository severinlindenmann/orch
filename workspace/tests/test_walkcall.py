"""ORCH-3320 / ORCH-3321: release walk tickets start on Sonnet; with github.release_walk_call a walk runs as a
script first and a helper starts only when the script found something or could not run."""

import json
import os
import stat

import pytest

from orch import modelpick, runs, tickets, walkcall
from orch import releasekeeper as rk
from orch.errors import Refused

SHA = "a1b2c3d4e5f6" + "0" * 28
POSIX = pytest.mark.skipif(os.name == "nt", reason="the fake walk scripts are shell scripts")


def _script(tmp_path, name, body):
    p = tmp_path / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


@pytest.fixture
def keeper(proj, run, new_ticket, monkeypatch):
    role = new_ticket("Release keeper role")
    assert run("config", "set", "github.release_keeper", role, "--by", "human:t")[0] == 0
    assert (
        run("config", "set", "github.release_walks", "install=release-walk,clickthrough", "--by", "human:t")[
            0
        ]
        == 0
    )
    helpers = []
    monkeypatch.setattr(runs, "start", lambda root, tid, by, **k: helpers.append(tid) or {})
    return {"root": proj, "role": role, "helpers": helpers, "run": run}


def _rel():
    return {"n": 31, "sha": SHA, "url": "https://github.com/acme/app/pull/9031", "phase": "cut"}


def test_a_new_release_walk_ticket_starts_on_sonnet_and_can_move_up(keeper):
    """ORCH-3320: walk tickets sit under the role ticket ("part of a bigger plan" picked Opus); they are
    orch's own routine tickets now. Without a walk script the helper starts with the ticket, as before."""
    root = keeper["root"]
    rel = _rel()
    out = rk.start_walks(rk.World(root, rk.Cfg(root)), rel)
    assert out == [
        f"release 31: started the {k} walk ({rel['walks'][k]['ticket']})" for k in ("install", "clickthrough")
    ]
    for k in ("install", "clickthrough"):
        t = tickets.load(root, tickets.resolve(root, rel["walks"][k]["ticket"]))
        assert t.get("parent") and t[modelpick.HINT] == "small"
        model, why = modelpick.pick(t)
        assert model == "sonnet" and "moves up" in why
        assert "call" not in rel["walks"][k]
    assert len(keeper["helpers"]) == 2
    assert "sonnet" in modelpick.SMALL  # the helper's "up" (and two failed checks) still move it to Opus


@POSIX
def test_with_a_walk_script_no_helper_starts_and_one_walk_runs_at_a_time(keeper, tmp_path, monkeypatch):
    root, run = keeper["root"], keeper["run"]
    cmd = _script(tmp_path, "walk.sh", "exit 0\n")
    assert (
        run("config", "set", "github.release_walk_call", f"{cmd} {{commit}} {{out}}", "--by", "human:t")[0]
        == 0
    )
    spawned = []
    monkeypatch.setattr(
        walkcall, "spawn", lambda r, tid, n, walk, sha: spawned.append((walk, sha)) or "started"
    )
    rel = _rel()
    w = rk.World(root, rk.Cfg(root))
    out = rk.start_walks(w, rel)
    assert keeper["helpers"] == [] and spawned == [("install", SHA)]
    assert rel["walks"]["install"]["call"] == "started" and rel["walks"]["clickthrough"]["call"] == "waiting"
    assert "runs as a script" in out[-1]
    note = tickets.load(root, tickets.resolve(root, rel["walks"]["install"]["ticket"]))["note"]
    assert "ran the walk script first" in note
    # still running: the next walk waits
    monkeypatch.setattr(rk.World, "walk_call_state", lambda self, n, walk: {"sha": SHA, "alive": True})
    assert rk.start_walks(w, rel) == [] and len(spawned) == 1
    # passed: the next walk starts, the first is never started again
    monkeypatch.setattr(
        rk.World,
        "walk_call_state",
        lambda self, n, walk: {"sha": SHA, "alive": False, "state": "pass"} if walk == "install" else {},
    )
    rk.start_walks(w, rel)
    assert spawned == [("install", SHA), ("clickthrough", SHA)] and rel["walks"]["install"]["call"] == "pass"
    # the second died without an answer: its helper takes over, once
    monkeypatch.setattr(
        rk.World, "walk_call_state", lambda self, n, walk: {"sha": SHA, "alive": False, "state": "running"}
    )
    out = rk.start_walks(w, rel)
    assert keeper["helpers"] == [rel["walks"]["clickthrough"]["ticket"]]
    assert "ended without an answer" in out[0] and rel["walks"]["clickthrough"]["call"] == "helper"
    assert rk.start_walks(w, rel) == [] and len(keeper["helpers"]) == 1


WALK_OK = (
    'out="$2"; mkdir -p "$out/evidence"\n'
    'printf "# Steps (16 PASS / 0 FAIL of 16)\\n" > "$out/steps.md"\n'
    'printf "%s" "$FINDINGS" > "$out/findings.json"\n'
    'printf "=== orch-run\\nhelper screen\\n" > "$out/evidence/test-home-pane.txt"\n'
    'test -z "$GH_TOKEN" || exit 9\n'
    'echo "GUARD OK: real orch install untouched"\n'
    'exit "${WALK_EXIT:-0}"\n'
)


def _walk_ticket(keeper, tmp_path, monkeypatch, body=WALK_OK):
    root, run = keeper["root"], keeper["run"]
    cmd = _script(tmp_path, "walk.sh", body)
    assert (
        run("config", "set", "github.release_walk_call", f"{cmd} {{commit}} {{out}}", "--by", "human:t")[0]
        == 0
    )
    monkeypatch.setattr(walkcall, "spawn", lambda *a: "started")
    rel = _rel()
    rk.start_walks(rk.World(root, rk.Cfg(root)), rel)
    return tickets.resolve(root, rel["walks"]["install"]["ticket"])


@POSIX
def test_a_walk_with_no_findings_records_pass_with_its_evidence_and_no_helper(keeper, tmp_path, monkeypatch):
    monkeypatch.setenv("FINDINGS", '[{"severity": "good", "now": "fast"}]')
    monkeypatch.setenv("GH_TOKEN", "x")
    tid = _walk_ticket(keeper, tmp_path, monkeypatch)
    root = keeper["root"]
    assert walkcall.main(root, tid, 31, "install", SHA) == 0
    assert keeper["helpers"] == [] and walkcall.state(root, 31, "install")["state"] == "pass"
    got = json.loads((runs.run_dir(root) / "release-walks.json").read_text())["31"]["install"]
    assert got["verdict"] == "pass" and got["commit"] == SHA[:12] and got["by"] == walkcall.BY
    assert "16 of 16 steps pass" in got["line"] and "GUARD OK" in got["line"]
    t = tickets.load(root, tid)
    # finished as any agent finishes here: Done, or Review where agents may not finish (config)
    assert t["status"] in ("done", "review") and all(c["done"] and c["evidence"] for c in t["checklist"])
    arts = tickets.artifacts_dir(root, tid)
    assert "16 PASS" in (arts / "walk-steps.md").read_text()
    assert (arts / "walk-findings.json").exists() and "GUARD OK" in (arts / "walk.log").read_text()
    assert "helper screen" in (arts / "walk-evidence-test-home-pane.txt").read_text()


@POSIX
def test_a_walk_that_finds_something_starts_the_helper_and_records_nothing(keeper, tmp_path, monkeypatch):
    monkeypatch.setenv("FINDINGS", '[{"severity": "blocker", "title": "Factory refuses every order"}]')
    tid = _walk_ticket(keeper, tmp_path, monkeypatch)
    root = keeper["root"]
    walkcall.main(root, tid, 31, "install", SHA)
    assert keeper["helpers"] == [tid] and walkcall.state(root, 31, "install")["state"] == "helper"
    assert not (runs.run_dir(root) / "release-walks.json").exists()
    t = tickets.load(root, tid)
    assert t["status"] not in ("done", "review")
    assert any("Factory refuses every order" in h["text"] for h in t["history"])
    assert (tickets.artifacts_dir(root, tid) / "walk-findings.json").exists()


@POSIX
def test_a_walk_that_could_not_run_starts_the_helper(keeper, tmp_path, monkeypatch):
    monkeypatch.setenv("FINDINGS", "[]")
    monkeypatch.setenv("WALK_EXIT", "1")
    tid = _walk_ticket(keeper, tmp_path, monkeypatch, WALK_OK.replace("GUARD OK", "GUARD FAIL"))
    root = keeper["root"]
    walkcall.main(root, tid, 31, "install", SHA)
    assert keeper["helpers"] == [tid]
    assert any(
        "exit 1" in h["text"] and "GUARD FAIL" in h["text"] for h in tickets.load(root, tid)["history"]
    )
    # no results at all
    keeper["helpers"].clear()
    tid = _walk_ticket(keeper, tmp_path, monkeypatch, "exit 0\n")
    walkcall.main(root, tid, 31, "install", SHA)
    assert keeper["helpers"] == [tid] and walkcall.state(root, 31, "install")["state"] == "helper"


@POSIX
def test_a_walk_of_a_dropped_release_does_nothing(keeper, tmp_path, monkeypatch):
    monkeypatch.setenv("FINDINGS", "[]")
    tid = _walk_ticket(keeper, tmp_path, monkeypatch)
    root = keeper["root"]
    tickets.set_status(root, tid, "dropped", "agent:release-keeper")
    walkcall.main(root, tid, 31, "install", SHA)
    assert keeper["helpers"] == [] and walkcall.state(root, 31, "install")["state"] == "dropped"
    assert not (runs.run_dir(root) / "release-walks.json").exists()


@POSIX
def test_a_walk_that_runs_too_long_is_stopped(tmp_path):
    cmd = _script(tmp_path, "slow.sh", "sleep 30\n")
    rc, _ = walkcall.run_command([cmd], tmp_path, timeout=1)
    assert rc is None


@POSIX
def test_the_walk_script_is_a_full_path_with_its_results_folder_and_set_by_a_person(
    keeper, tmp_path, monkeypatch
):
    from orch import worktrees

    good = _script(tmp_path, "walk.sh", "exit 0\n")
    assert walkcall.check_command(f" {good}  {{commit}} {{out}}") == f"{good} {{commit}} {{out}}"
    for bad in (
        f"{good} {{commit}}",
        "owner-walk.sh {out}",
        "",
        str(tmp_path / "missing") + " {out}",
        "'x {out}",
    ):
        with pytest.raises(Refused):
            walkcall.check_command(bad)
    monkeypatch.setattr(worktrees, "_agent_ticket", lambda r: "t_helper")
    with pytest.raises(Refused, match="Only a person"):
        rk.set_setting(keeper["root"], "github.release_walk_call", f"{good} {{out}}")
