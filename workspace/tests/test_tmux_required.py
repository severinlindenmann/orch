"""ORCH-2482: while the live view (Focus) is on, a Mac or Linux machine needs tmux. A start that would open a
live terminal is refused with the line that gets tmux, instead of working in one step with nothing to open;
`orch doctor` says the same. Windows, a tool that cannot run live and a workspace without the live view stay
as they were."""

import json
import os

import pytest
from test_run_wrap import gen  # noqa: F401 - the generic fake agent as the folder's agent

from orch import addons, config, runs, runs_live

LIVE_VIEW = {"focus": {"name": "focus", "page": {"path": "/", "live_session": True}}}
OTHER = {"notes": {"name": "notes", "page": {"path": "/"}}, "plain": {"name": "plain"}}


@pytest.fixture
def no_tmux(monkeypatch):
    monkeypatch.setattr(runs_live.shutil, "which", lambda n, *a, **k: None)
    monkeypatch.setattr(runs_live, "TMUX_DIRS", ())
    assert runs_live.tmux_bin() is None


@pytest.fixture
def live_view(monkeypatch):
    monkeypatch.setattr(addons, "active_manifests", lambda root: LIVE_VIEW)


def _ticket(run):
    return json.loads(run("ticket", "new", "Write the report", "--json", "--by", "human:t")[1])["id"]


def test_the_live_view_is_read_from_the_active_manifests(proj, monkeypatch):
    assert not runs_live.live_view_on(proj)  # nothing is on
    monkeypatch.setattr(addons, "active_manifests", lambda root: OTHER)
    assert not runs_live.live_view_on(proj)
    monkeypatch.setattr(addons, "active_manifests", lambda root: {**OTHER, **LIVE_VIEW})
    assert runs_live.live_view_on(proj)


def test_the_shipped_live_view_add_on_is_the_one_that_asks_for_tmux():
    from pathlib import Path

    folder = Path(__file__).resolve().parents[2] / "workspace-addons"
    on = [
        m["name"]
        for m in (addons.parse_manifest(f) for f in sorted(folder.glob("*/src/*/orch-addon.toml")))
        if (m.get("page") or {}).get("live_session") is True
    ]
    assert len(on) == 1  # Focus: the one page that shows a helper's live session


@pytest.mark.skipif(os.name == "nt", reason="Windows has no tmux and stays as it is")
def test_a_live_start_without_tmux_is_refused_with_the_line_that_gets_it(proj, run, no_tmux, live_view):
    assert run("init")[0] == 0
    config.set_key(proj, "workspace", "agent", "claude")
    tid = _ticket(run)
    for extra in ([], ["--mode", "live"]):
        code, out, err = run("run", "start", tid, "--by", "human:t", *extra)
        assert code == 2, out + err
        assert "No helper started" in err and "needs tmux" in err and "then start again" in err
        assert runs_live.tmux_how() in err
        assert runs.read(proj, tid) is None  # nothing was claimed or started


def test_without_the_live_view_no_tmux_is_needed(proj, no_tmux, monkeypatch):
    """The core alone (R1.1): no live view, so nothing is refused and a start is one step, as before."""
    assert runs_live.tmux_missing(proj) is None
    monkeypatch.setattr(addons, "active_manifests", lambda root: OTHER)
    assert runs_live.tmux_missing(proj) is None


@pytest.mark.skipif(os.name == "nt", reason="detached wrapper tests use shell stubs")
def test_a_tool_that_cannot_run_live_still_starts_with_the_live_view_on(proj, run, gen, no_tmux, live_view):  # noqa: F811
    """A tool with no interactive screen never uses tmux: it keeps working one step at a time (R1.5)."""
    gen("--silent 3")
    tid = _ticket(run)
    code, out, err = run("run", "start", tid, "--by", "human:t")
    assert code == 0, out + err
    rec = runs.read(proj, tid)
    assert rec["mode"] == "oneshot" and rec["no_live"] == "agent"
    run("run", "stop", tid)


def test_windows_is_never_refused_for_tmux(proj, no_tmux, live_view, monkeypatch):
    monkeypatch.setattr(runs_live.os, "name", "nt")
    assert runs_live.tmux_missing(proj) is None


def test_tmux_found_means_nothing_is_missing(proj, live_view, monkeypatch, tmp_path):
    monkeypatch.setattr(runs_live.shutil, "which", lambda n, *a, **k: str(tmp_path / n))
    assert runs_live.tmux_missing(proj) is None


@pytest.mark.parametrize(
    "platform, have, want",
    [
        ("darwin", (), "brew install tmux"),
        ("linux", ("brew",), "brew install tmux"),
        ("linux", ("apt-get",), "sudo apt-get install tmux"),
        ("linux", ("dnf",), "sudo dnf install tmux"),
        ("linux", (), "install tmux with your package manager"),
    ],
)
def test_the_install_line_fits_the_machine(monkeypatch, platform, have, want):
    import sys

    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(runs_live.shutil, "which", lambda n, *a, **k: f"/x/{n}" if n in have else None)
    assert runs_live.tmux_how() == want


@pytest.mark.skipif(os.name == "nt", reason="Windows has no tmux and stays as it is")
def test_doctor_names_a_missing_tmux_only_while_the_live_view_is_on(proj, run, no_tmux, monkeypatch):
    from orch import cli_leave

    assert run("init")[0] == 0
    assert not [r for r in cli_leave.install_checks(proj) if r["name"] == "tmux"]  # the core alone: no row
    monkeypatch.setattr(addons, "active_manifests", lambda root: LIVE_VIEW)
    [row] = [r for r in cli_leave.install_checks(proj) if r["name"] == "tmux"]
    assert row["ok"] is False and "tmux was not found" in row["fact"]
    assert runs_live.tmux_how() in row["next"] and "orch doctor again" in row["next"]
    monkeypatch.setattr(runs_live, "tmux_bin", lambda: "/usr/bin/tmux")
    [row] = [r for r in cli_leave.install_checks(proj) if r["name"] == "tmux"]
    assert row["ok"] is True and row["next"] is None
