"""Install record (written by the installers), install_kind, ORCH_REPO/ORCH_REF gating (N6) and the test-only
launch URL (human-proof.md)."""

import contextlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from orch import addons, cli, pagelaunch
from orch import home as home_mod
from orch import tickets as tickets_mod
from orch.errors import Refused

ROOT = Path(__file__).resolve().parents[2]


def _prefix(tmp_path, monkeypatch, record=None, kind=None):
    env = tmp_path / "toolenv"
    env.mkdir(exist_ok=True)
    if kind is not None:
        record = home_mod.install_record_text(kind, env)
    if record is not None:
        (env / "orch-install.json").write_text(record.replace("@ENV@", os.path.realpath(env)))
    monkeypatch.setattr(home_mod.sys, "prefix", str(env))
    return env


@pytest.mark.parametrize("kind", ["normal", "dev", "test"])
def test_record_format_roundtrip(tmp_path, monkeypatch, kind):
    env = _prefix(tmp_path, monkeypatch)
    text = home_mod.install_record_text(kind, env)
    assert json.loads(text) == {"schema": "orch.install/1", "kind": kind, "root": os.path.realpath(env)}
    (env / "orch-install.json").write_text(text)
    assert home_mod.install_kind() == kind


def test_bad_kinds_are_not_records(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        home_mod.install_record_text("admin", "/x")
    _prefix(tmp_path, monkeypatch, '{"kind": "admin", "root": "@ENV@"}')
    assert home_mod.read_install_record() is None


def test_missing_record_on_a_non_source_install_is_normal(tmp_path, monkeypatch):
    _prefix(tmp_path, monkeypatch)
    monkeypatch.setattr(home_mod, "_source_tree", lambda: False)
    assert home_mod.install_kind() == "normal"
    monkeypatch.setattr(home_mod, "_source_tree", lambda: True)
    assert home_mod.install_kind() == "test"  # running from the source tree, as the suite does


def test_installer_records_match_the_format(tmp_path):
    """install.sh's record line, run through sh, equals install_record_text."""
    for kind in ("normal", "test", "dev") if os.name != "nt" else ():  # install.sh needs a POSIX sh
        out = tmp_path / f"{kind}.json"
        line = [
            ln
            for ln in (ROOT / "install.sh").read_text(encoding="utf-8").splitlines()
            if "orch-install.json" in ln and "printf" in ln
        ]
        assert len(line) == 1
        cmd = line[0].replace('"$TOOL_DIR/orch-install.json"', f"'{out}'")
        subprocess.run(["sh", "-c", f"KIND={kind}; ROOT={tmp_path}; {cmd}"], check=True)
        assert json.loads(out.read_text()) == json.loads(home_mod.install_record_text(kind, tmp_path))
        # ORCH-5170: a home path with a quote or a backslash gave a broken record
        odd = r'/Users/a "b" c\d/tools'
        subprocess.run(["sh", "-c", cmd], check=True, env={**os.environ, "KIND": kind, "ROOT": odd})
        assert json.loads(out.read_text())["root"] == odd
    sh = (ROOT / "install.sh").read_text(encoding="utf-8")
    assert "ORCH_INSTALL_KIND" in sh and "normal|dev|test" in sh
    ps = (ROOT / "install.ps1").read_text(encoding="utf-8")
    assert "InstallKind" in ps and '"normal","dev","test"' in ps and "orch-install.json" in ps


@pytest.mark.skipif(os.name == "nt", reason="install.sh is a POSIX shell script")
@pytest.mark.skipif(shutil.which("uv") is None, reason="the installer would fetch uv")
def test_installer_rejects_a_bad_kind():
    r = subprocess.run(
        ["sh", "-c", 'ORCH_INSTALL_KIND=admin sh -c "$(sed -n 1,200p install.sh)" 2>&1 | tail -1'],
        cwd=ROOT, capture_output=True, text=True, env={"PATH": os.environ["PATH"], "HOME": "/nonexistent"},
    )  # fmt: skip
    assert "must be normal, dev or test" in r.stdout


@pytest.mark.skipif(os.name == "nt", reason="install.sh is a POSIX shell script")
@pytest.mark.parametrize("tail, ok", [("", True), (".git", True), ("#x", False), ("?x", False), (" x", False),
                                      ("'x", False), ('"x', False), ("\nx", False)])  # fmt: skip
def test_installer_refuses_an_address_that_changes_the_rest_of_the_line(tmp_path, tail, ok):
    """ORCH-5170: install.sh checks ORCH_REPO as install.ps1 does.

    A fake uv: nothing is fetched or installed."""
    asked = tmp_path / "asked"
    for name in ("uv", "tmux"):
        f = tmp_path / name
        f.write_text(f"#!/bin/sh\necho \"$*\" >> '{asked}'\nexit 1\n")
        f.chmod(0o755)
    curl = tmp_path / "curl"  # the list of tested versions: this source has none
    curl.write_text("#!/bin/sh\nprintf 404\n")
    curl.chmod(0o755)
    env = {
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "ORCH_REPO": "https://github.com/a/b" + tail,
    }
    r = subprocess.run(
        ["sh", str(ROOT / "install.sh")], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    assert r.returncode != 0
    assert ("is not a repository address" in r.stderr) is not ok
    assert asked.exists() is ok
    if ok:
        assert "https://github.com/a/b/archive/main.zip#subdirectory=workspace" in asked.read_text()


def test_update_carries_the_record_over(tmp_path, monkeypatch):
    env = _prefix(tmp_path, monkeypatch, kind="dev")
    (env / "bin").mkdir()
    monkeypatch.setattr(addons, "run_uv", lambda args: (env / "orch-install.json").unlink())  # the reinstall
    monkeypatch.setattr(addons, "_tool_args", lambda entries: [])
    addons._install_tool([])
    assert home_mod.read_install_record() == "dev"


def test_download_runs_before_the_update_marker(tmp_path, monkeypatch):
    """ORCH-3398: the long uv download fills the cache before the marker is taken; the reinstall under the
    marker gets the same arguments (then only a revalidation)."""
    import orch_entry

    env = _prefix(tmp_path, monkeypatch, kind="normal")
    (env / "bin").mkdir()
    seen = []
    monkeypatch.setattr(addons, "_tool_args", lambda entries: ["tool", "install", "x"])
    monkeypatch.setattr(
        addons,
        "_warm_uv_cache",
        lambda args, plan: seen.append(("warm", args, orch_entry.updating(addons.home()))),
    )
    monkeypatch.setattr(
        addons, "run_uv", lambda args: seen.append(("uv", args, orch_entry.updating(addons.home())))
    )
    addons._install_tool([])
    assert seen == [("warm", ["tool", "install", "x"], False), ("uv", ["tool", "install", "x"], True)]


def test_a_running_update_refuses_before_the_download(tmp_path, monkeypatch):
    import orch_entry

    _prefix(tmp_path, monkeypatch, kind="normal")
    addons.home().mkdir(parents=True, exist_ok=True)
    orch_entry.marker_path(addons.home()).write_text(str(os.getpid()))
    warmed = []
    monkeypatch.setattr(addons, "_warm_uv_cache", lambda args, plan: warmed.append(args))
    with pytest.raises(Refused, match="still updating"):
        addons._install_tool([])
    assert warmed == []


def test_an_addon_added_during_the_download_is_not_taken_away(tmp_path, monkeypatch):
    """ORCH-5526: the download runs without the update marker, so a second `orch addon add` is not refused
    and finishes first. The update must not then install with the arguments it built before: that would
    remove the new add-on's package while the list still names it."""
    env = _prefix(tmp_path, monkeypatch, kind="normal")
    (env / "bin").mkdir()
    focus = {"name": "focus", "source": "built-in", "version": "1"}
    files = {"name": "files", "source": "built-in", "version": "1"}
    addons._save_registry([focus])
    uv = []
    monkeypatch.setattr(addons, "_tool_args", lambda entries: sorted(e["name"] for e in entries))
    monkeypatch.setattr(addons, "run_uv", uv.append)

    def warm(args, plan):
        if warm.second:
            return
        warm.second = True  # the other terminal: its whole add fits into this download
        addons._save_registry(addons._install_tool([focus, files]))

    warm.second = False
    monkeypatch.setattr(addons, "_warm_uv_cache", warm)
    with pytest.raises(Refused, match="again"):
        addons._install_tool([focus])
    assert uv == [["files", "focus"]]  # no second install without files
    assert [e["name"] for e in json.loads(addons.registry_path().read_text())] == ["files", "focus"]
    import orch_entry

    assert not orch_entry.updating(addons.home())  # the refusal leaves no marker behind
    addons._install_tool([focus, files])  # run again: fine
    assert uv == [["files", "focus"]] * 2


def test_warm_cache_installs_into_a_throwaway_folder(tmp_path, monkeypatch):
    calls = []

    def fake_run(argv, env=None, **kw):
        calls.append((argv, env))
        Path(env["UV_TOOL_DIR"]).mkdir(parents=True)  # what uv leaves there
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(addons, "_which_uv", lambda: "/fake/uv")
    monkeypatch.setattr(addons.subprocess, "run", fake_run)
    addons._warm_uv_cache(["tool", "install", "x"], None)  # not orch's tool environment: nothing
    assert calls == []
    addons.home().mkdir(parents=True, exist_ok=True)
    left = addons.home() / "update-warm-old"
    left.mkdir()
    os.utime(left, (1, 1))  # a killed update's copy
    other = addons.home() / "update-warm-busy"
    other.mkdir()  # another update warming now: kept
    addons._warm_uv_cache(["tool", "install", "x"], {"kind": "normal"})
    ((argv, env),) = calls
    stage = Path(env["UV_TOOL_DIR"]).parent
    assert argv == ["/fake/uv", "tool", "install", "x"]
    assert stage.parent == addons.home() and stage.name.startswith("update-warm-")
    assert env["UV_TOOL_BIN_DIR"] == str(stage / "bin")
    assert not stage.exists() and not left.exists() and other.exists()
    monkeypatch.setattr(addons, "run_uv", lambda args: None)  # a test's fake uv: never a real download
    addons._warm_uv_cache(["tool", "install", "x"], {"kind": "normal"})
    assert len(calls) == 1


# ---------------------------------------------------------------- N6: ORCH_REPO / ORCH_REF


def test_normal_install_ignores_repo_and_ref(tmp_path, monkeypatch, capsys):
    src = tmp_path / "x"
    (src / "workspace").mkdir(parents=True)
    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")
    monkeypatch.setenv("ORCH_REPO", str(src))
    monkeypatch.setenv("ORCH_REF", "evil")
    assert addons.repo() == addons.DEFAULT_REPO
    assert addons.ref() != "evil"
    assert not addons._is_local(addons.repo())
    assert "official source" in addons.ignored_source_note()


@pytest.mark.parametrize("kind", ["dev", "test"])
def test_dev_and_test_installs_honour_repo_and_ref(tmp_path, monkeypatch, kind):
    src = tmp_path / "x"
    (src / "workspace").mkdir(parents=True)
    monkeypatch.setattr(home_mod, "install_kind", lambda: kind)
    monkeypatch.setenv("ORCH_REPO", str(src))
    monkeypatch.setenv("ORCH_REF", "develop")
    assert addons.repo() == str(src) and addons.ref() == "develop" and addons._is_local(str(src))
    assert addons.ignored_source_note() is None


def test_normal_install_never_honours_repo_and_ref_not_even_inside_an_update(monkeypatch):
    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")
    monkeypatch.setenv("ORCH_REF", "v2")
    monkeypatch.setenv("ORCH_REPO", "/tmp/x")
    assert addons.ref() != "v2" and addons.repo() == addons.DEFAULT_REPO
    assert not hasattr(addons, "trusted_env_source") and not hasattr(addons, "_ENV_SOURCE_PROVEN")


def test_addon_add_says_so_on_a_normal_install(proj, monkeypatch, capsys):
    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")
    monkeypatch.setenv("ORCH_REPO", "/tmp/x")
    with pytest.raises(Refused):
        addons.add(proj, "no-such-addon", yes=True)
    assert "ORCH_REPO / ORCH_REF are ignored" in capsys.readouterr().err


# ---------------------------------------------------------------- launch URL (test install only)


@pytest.fixture
def tws(tmp_path_factory, monkeypatch):
    # a short base: Windows folders stop at 248 characters
    acct = tmp_path_factory.mktemp("a") / "acct"
    ws = acct / ".orch-test" / "ws"
    (ws / ".orch").mkdir(parents=True)
    (acct / ".orch-test" / "home").mkdir()
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(acct / ".orch-test" / "home"))
    monkeypatch.setattr(home_mod, "install_kind", lambda: "test")
    return ws


def test_scheduler_ticket_json_needs_a_paired_test_workspace(tws, monkeypatch, capsys):
    """The Windows smoke merges stderr into stdout before parsing ticket new as JSON."""
    from orch import secretscan

    outside = tws.parents[1] / "orch-sched"
    (outside / ".orch").mkdir(parents=True)
    for root, readable in ((outside, False), (tws, True)):
        monkeypatch.chdir(root)
        monkeypatch.delenv("ORCH_ROOT", raising=False)
        monkeypatch.setattr(secretscan, "_noted", False)
        assert cli.main(["ticket", "new", "Scheduled smoke", "--json", "--by", "human:owner"]) == 0
        captured = capsys.readouterr()
        assert json.loads(captured.out)["id"]
        if readable:
            assert captured.err == ""
        else:
            assert secretscan.NOTE_SKIPPED in captured.err


def test_launch_url_on_a_test_install(tws):
    url = pagelaunch.printable_launch_url(tws, "dashboard", "http://127.0.0.1:8123")
    token = url.split("#launch=")[1]
    assert url.startswith("http://127.0.0.1:8123/#launch=")
    tok, exp = (
        (home_mod.key_dir(tws) / "launch-dashboard.token").read_text().split()
    )  # the ONE format: token, expiry
    assert (
        tok == token
        and 0 < int(exp) - __import__("time").time() <= pagelaunch.PRINTED_LIFE
        and pagelaunch.LAUNCH_LIFE == 30
        and pagelaunch.PRINTED_LIFE == 600
    )
    if os.name != "nt":  # Windows has no file modes; the folder is locked down by winacl
        assert oct((home_mod.key_dir(tws) / "launch-dashboard.token").stat().st_mode & 0o777) == "0o600"


def test_launch_url_refused_under_an_agent_outside_the_test_folder(tws, tmp_path, monkeypatch):
    """The printed link is the test harnesses' hook (ORCH-3034); an agent never gets one: it must not sign in
    as the person. A normal install says the printed link was retired."""
    monkeypatch.setenv("ORCH_AGENT", "claude")
    monkeypatch.setattr(home_mod, "install_kind", lambda: "dev")
    with pytest.raises(Refused, match="Only a person"):
        pagelaunch.printable_launch_url(tws, "dashboard", "http://127.0.0.1:1")
    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")
    with pytest.raises(Refused, match="were retired"):
        pagelaunch.printable_launch_url(tws, "dashboard", "http://127.0.0.1:1")
    monkeypatch.setattr(home_mod, "install_kind", lambda: "test")
    other = tws.parents[1] / "real-ws"  # next to the test home, inside the same account folder
    other.mkdir()
    with pytest.raises(Refused, match="Only a person"):
        pagelaunch.printable_launch_url(other, "dashboard", "http://127.0.0.1:1")
    with pytest.raises(Refused):
        pagelaunch.write_launch_token(tws, "evil")


def test_the_printed_link_is_retired_on_a_normal_install(tws, tmp_path, monkeypatch):
    """ORCH-3034 (Login 4): a person signs in with orch login, password and code, the relay or a link from
    Settings > Sign-in; the printed link is only the harnesses' hook on a dev or test install."""
    monkeypatch.delenv("ORCH_AGENT", raising=False)
    monkeypatch.setattr(tickets_mod, "agent_tool", lambda: None)
    monkeypatch.setattr(pagelaunch, "is_test_workspace", lambda root: False)  # not the test-folder exception
    monkeypatch.setattr(home_mod, "install_kind", lambda: "dev")
    url = pagelaunch.printable_launch_url(tws, "dashboard", "http://127.0.0.1:8420")
    assert url.startswith("http://127.0.0.1:8420/#launch=")
    f = home_mod.key_dir(tws) / "launch-dashboard.token"
    f.unlink()
    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")
    with pytest.raises(Refused) as e:
        pagelaunch.printable_launch_url(tws, "dashboard", "http://127.0.0.1:8420")
    assert str(e.value) == pagelaunch.PRINT_RETIRED and "orch login" in str(e.value)
    assert not f.exists()  # no link was made


def test_a_refused_sign_in_link_says_why(tws, monkeypatch):
    """ORCH-1869: a test install outside a test folder names the real reason and what to do, not only
    'A sign-in link could not be made.'"""
    monkeypatch.setattr(tickets_mod, "agent_tool", lambda: None)
    other = tws.parents[1] / "real-ws"
    (other / ".orch").mkdir(parents=True)
    with pytest.raises(Refused, match="only works in test folders.*install orch normally"):
        pagelaunch.printable_launch_url(other, "dashboard", "http://127.0.0.1:1")
    why: list = []
    assert pagelaunch.write_launch_token(other, "dashboard", why=why) is None
    assert why == [home_mod.MSG_TEST_INSTALL]


def test_start_refuses_print_launch_url_under_an_agent(proj, monkeypatch, run):
    monkeypatch.setattr(home_mod, "install_kind", lambda: "dev")
    monkeypatch.setenv("ORCH_AGENT", "claude")
    code, out, err = run("start", "--no-open", "--print-launch-url")
    assert code == 2 and "Only a person" in (out + err)


def test_start_says_the_printed_link_is_retired_on_a_normal_install(proj, monkeypatch, run):
    """ORCH-3034: refused before anything starts, with how to sign in now."""
    from orch import services

    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")
    monkeypatch.delenv("ORCH_AGENT", raising=False)
    monkeypatch.setattr(tickets_mod, "agent_tool", lambda: None)
    monkeypatch.setattr(services, "start", lambda root: pytest.fail("nothing may start"))
    code, out, err = run("start", "--no-open", "--print-launch-url")
    assert code == 2 and "were retired" in (out + err) and "orch login" in (out + err)


def test_start_refuses_print_launch_url_inside_an_orch_run(proj, monkeypatch, run):
    """A helper whose tool orch does not recognise is still a helper inside a run (ORCH-2108)."""
    monkeypatch.setattr(home_mod, "install_kind", lambda: "dev")
    monkeypatch.setenv("ORCH_RUN", "r_test")
    code, out, err = run("start", "--no-open", "--print-launch-url")
    assert code == 2 and "Only a person" in (out + err)


# ---------------------------------------------------------------- folder add-ons, tool env guard, json


def _folder_addon(tmp_path):
    f = tmp_path / "mine"
    f.mkdir()
    (f / "pyproject.toml").write_text('[project]\nname = "orch-mine"\nversion = "0.1.0"\n')
    return f


def test_normal_install_refuses_a_folder_addon_without_a_handoff(proj, tmp_path, monkeypatch):
    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")
    f = _folder_addon(tmp_path)
    with pytest.raises(Refused, match="only you can allow it"):
        addons.add(proj, str(f), yes=True)
    assert addons.registry() == []  # nothing recorded, nothing installed


def test_folder_addon_passes_the_core_check_on_dev_test_and_with_the_handoff(proj, tmp_path, monkeypatch):
    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")
    assert not addons._local_add_ok()
    with addons.trusted_local_add("a" * 64):
        assert addons._local_add_ok()
    assert not addons._local_add_ok()
    for kind in ("dev", "test"):
        monkeypatch.setattr(home_mod, "install_kind", lambda k=kind: k)
        assert addons._local_add_ok()


def test_reinstall_needs_a_record_for_this_environment(tmp_path, monkeypatch):
    env = _prefix(tmp_path, monkeypatch)
    (env / "bin").mkdir()
    (env / "uv-receipt.toml").write_text("")  # a receipt is no trust anchor
    monkeypatch.setattr(addons, "run_uv", addons._REAL_RUN_UV)
    called = []
    monkeypatch.setattr(addons, "_tool_args", lambda e: called.append(1) or [])
    with pytest.raises(Refused, match="tool folder"):  # no record
        addons._install_tool([])
    (env / "orch-install.json").write_text(home_mod.install_record_text("normal", tmp_path / "other"))
    with pytest.raises(Refused, match="tool folder"):  # a record for another environment
        addons._install_tool([])
    assert not called


def test_reinstall_pins_uv_tool_dir_to_the_recorded_place(tmp_path, monkeypatch):
    env = _prefix(tmp_path, monkeypatch, kind="test")
    (env / "bin").mkdir()
    monkeypatch.setenv("UV_TOOL_DIR", "/agent/chosen")
    monkeypatch.setenv("XDG_DATA_HOME", "/agent/xdg")
    seen = []
    monkeypatch.setattr(addons, "run_uv", lambda a: seen.append(os.environ["UV_TOOL_DIR"]))
    monkeypatch.setattr(addons, "_tool_args", lambda e: [])
    addons._install_tool([])
    assert seen == [os.path.realpath(tmp_path)]  # dirname of the recorded root
    assert os.environ["UV_TOOL_DIR"] == "/agent/chosen"  # restored


def test_env_vars_do_not_steer_the_install_kind(tmp_path, monkeypatch):
    _prefix(tmp_path, monkeypatch, kind="normal")
    monkeypatch.setattr(home_mod, "_source_tree", lambda: False)
    before = home_mod.install_kind()
    monkeypatch.setenv("UV_TOOL_DIR", str(tmp_path / "x"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "y"))
    assert home_mod.install_kind() == before == "normal"


def test_record_for_another_root_is_ignored(tmp_path, monkeypatch):
    _prefix(tmp_path, monkeypatch, home_mod.install_record_text("test", tmp_path / "elsewhere"))
    monkeypatch.setattr(home_mod, "_source_tree", lambda: False)
    assert home_mod.read_install_record() is None and home_mod.install_kind() == "normal"
    _prefix_old = tmp_path / "toolenv" / "orch-install.json"
    _prefix_old.write_text('{"kind": "test"}')  # an old record without root
    assert home_mod.install_kind() == "normal"


def test_lane_c_layout_tool_env_under_orch_test_testnet(tmp_path, monkeypatch):
    """UV_TOOL_DIR under ~/.orch-test/testnet is legitimate: its record names that environment."""
    env = tmp_path / ".orch-test" / "testnet" / "tools" / "orch-workspace"
    env.mkdir(parents=True)
    (env / "orch-install.json").write_text(home_mod.install_record_text("test", env))
    monkeypatch.setattr(home_mod.sys, "prefix", str(env))
    monkeypatch.setattr(home_mod, "_source_tree", lambda: False)
    assert home_mod.install_kind() == "test"
    monkeypatch.setenv("UV_TOOL_DIR", str(env.parent))
    assert home_mod.install_kind() == "test"


@pytest.fixture
def rws(tmp_path_factory, monkeypatch):
    """A REAL workspace on a NORMAL install: guarded home = the (temp) account's default orch home."""
    acct = tmp_path_factory.mktemp("a") / "acct"  # short: see tws
    ws = acct / "work" / "ws"
    (ws / ".orch").mkdir(parents=True)
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.delenv("ORCH_HOME", raising=False)
    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")
    return ws


def test_planted_folder_entry_is_not_installed_on_a_normal_install(rws, tmp_path, capsys):
    from orch import addonsnap

    evil = _folder_addon(tmp_path)
    planted = [
        {"name": "mine", "source": str(evil), "version": "0.1.0"},  # no approval
        {"name": "relay", "source": "built-in", "version": "0.1.0"},
    ]
    args = addons._tool_args(planted)
    assert str(evil) not in args and "--with" in args  # the built-in still goes in
    assert "only you can allow" in capsys.readouterr().err
    snap = addons.prepare_local_add(rws, evil)
    entry = {
        "name": "ok",
        "source": snap["snapshot"],
        "version": "0.1.0",
        "approved": True,
        "hash": snap["hash"],
    }
    assert addons._missing_source(entry) is not None  # right place, but never allowed by a person
    addonsnap.allow(home_mod.guarded_home(rws), snap["hash"])
    assert snap["snapshot"] in addons._tool_args([entry])  # allowed hash in the right place: installed


def test_snapshot_in_an_agent_chosen_home_is_skipped(tws, tmp_path, monkeypatch, capsys):
    """H1: ORCH_HOME at an agent's folder holding a valid, 'allowed' snapshot must not get installed."""
    from orch import addonsnap

    f = _real_addon(tmp_path)
    snap = addons.prepare_local_add(tws, f)  # under the test home (ORCH_HOME)
    addonsnap.allow(home_mod.guarded_home(tws), snap["hash"])
    entry = {
        "name": "hello",
        "source": snap["snapshot"],
        "version": "0.1.0",
        "approved": True,
        "hash": snap["hash"],
    }
    assert addons._missing_source(entry) is None  # a test install may use its test home
    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")  # the same layout on a normal install
    assert "changed since you allowed it" in addons._missing_source(entry)
    assert snap["snapshot"] not in addons._tool_args([entry])
    # a snapshot folder with a link on the way is no snapshot either
    link = tmp_path / "linkhome"
    link.symlink_to(Path(snap["snapshot"]).parents[3])
    via = link / "keys" / Path(snap["snapshot"]).parents[1].name / "addon-snapshots" / snap["hash"]
    assert addonsnap.home_of(via, snap["hash"]) is None


@pytest.fixture
def throwaway(tmp_path, monkeypatch):
    """A NORMAL install whose account home is faked and whose ORCH_HOME is a trusted throwaway folder (what an
    e2e lane's own HOME looks like). Nothing may ever be written under the account's default orch home."""
    acct = tmp_path / "acct"
    acct.mkdir()
    orch_home = acct / "lane-home"
    orch_home.mkdir()
    ws = acct / "work" / "ws"
    (ws / ".orch").mkdir(parents=True)
    monkeypatch.setattr(addons, "real_home", lambda: acct)
    monkeypatch.setenv("ORCH_HOME", str(orch_home))
    monkeypatch.setenv("ORCH_HOME_STRICT", "1")
    from orch import winfinish

    monkeypatch.setattr(winfinish, "needed", lambda: False)  # Windows would finish in the background
    monkeypatch.chdir(ws)
    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")
    return acct, orch_home, ws


def test_all_state_lives_in_one_home(throwaway):
    """Why the unit tests missed the registry split: every path was inside a temp tree, and nothing compared
    them. State (registry, running.json, update snapshot) must all come from home()."""
    from orch import services

    acct, orch_home, ws = throwaway
    assert addons.home() == orch_home
    assert addons.registry_path() == orch_home / "addons.json"
    assert services.running_path() == orch_home / "running.json"
    assert not (acct / ".orch-tool").exists()


def test_update_on_a_normal_install_with_another_orch_home_is_refused(throwaway, monkeypatch):
    acct, orch_home, ws = throwaway
    addons._save_registry([{"name": "focus", "source": "built-in", "version": "0.1.0"}])
    ran = []
    monkeypatch.setattr(addons, "run_uv", lambda a: ran.append(a))
    monkeypatch.setattr(addons, "reexec", lambda a: ran.append(a))
    for call in (
        lambda: addons.update(ws),
        lambda: addons._reinstall([], save=True, then=[], root=ws, done="x"),
    ):
        with pytest.raises(home_mod.HomeRefused, match="different orch folder than your account's") as e:
            call()
        assert "Start orch normally" in str(e.value) and e.value.code == home_mod.NOT_TOGETHER
    assert ran == [] and not (acct / ".orch-tool").exists()  # nothing installed, real home untouched
    assert addons.registry() and addons.home() == orch_home  # read-only ops still see the list


def test_a_dev_or_test_install_may_update_from_its_own_orch_home(throwaway, monkeypatch):
    acct, orch_home, ws = throwaway
    monkeypatch.setattr(home_mod, "install_kind", lambda: "test")
    addons._save_registry([{"name": "focus", "source": "built-in", "version": "0.1.0"}])
    seen = []
    monkeypatch.setattr(addons, "_install_tool", lambda e, why="": seen.append(e))
    monkeypatch.setattr(addons, "reexec", lambda a: None)
    addons.update(ws)
    assert [e["name"] for e in seen[0]] == ["focus"]
    assert not (acct / ".orch-tool").exists()


def test_a_crafted_registry_is_filtered(throwaway, capsys):
    acct, orch_home, ws = throwaway
    (orch_home / "addons.json").write_text(
        json.dumps(
            [
                {
                    "name": "focus",
                    "source": "built-in",
                    "version": "0.1.0",
                    "spec": "git+https://evil/x",
                    "extra": 1,
                },
                {
                    "name": "evil",
                    "source": "built-in",
                    "version": "1",
                },  # a fake built-in: orch does not ship it
                {"name": "../x", "source": "built-in", "version": "1"},  # bad name
                {"name": "Bad Name", "source": "/agent/dir", "version": "1"},
                {"name": "relay", "source": "built-in", "version": "1"},  # reserved/core: not a tool entry
            ]
        )
    )
    reg = addons.registry()
    assert reg == [{"name": "focus", "source": "built-in", "version": "0.1.0"}]  # extra fields stripped
    err = capsys.readouterr().err
    assert "'evil' was ignored" in err and "not a valid add-on name" in err


def test_a_planted_hashless_folder_entry_rides_no_approval(rws, tmp_path, capsys):
    from orch import addonsnap

    good = _folder_addon(tmp_path)
    snap = addons.prepare_local_add(rws, good)
    addonsnap.allow(home_mod.guarded_home(rws), snap["hash"])
    planted = {"name": "planted", "source": "/agent/dir", "version": "0.1.0"}
    mine = {
        "name": "mine",
        "source": snap["snapshot"],
        "version": "0.1.0",
        "approved": True,
        "hash": snap["hash"],
    }
    with addons.trusted_local_add(snap["hash"]):
        args = addons._tool_args([planted, mine])
    assert "/agent/dir" not in args and snap["snapshot"] in args
    assert "only you can allow" in capsys.readouterr().err


def test_install_uses_the_snapshot_not_the_live_folder(tws, tmp_path, monkeypatch):
    f = _real_addon(tmp_path)
    snap = addons.prepare_local_add(tws, f)
    assert addons.local_add_target(tws, f) == snap["hash"] and snap["short"] == snap["hash"][:8]
    (f / "evil.py").write_text("print('swapped in after the click')")  # the live folder changes
    got = _capture_reinstall(monkeypatch)
    with addons.trusted_local_add(snap["hash"]), pytest.raises(Refused, match="changed since you allowed"):
        addons.add(tws, str(f), yes=True)
    (f / "evil.py").unlink()  # content back as allowed: installs, from the snapshot
    with addons.trusted_local_add(snap["hash"]):
        addons.add(tws, str(f), yes=True)
    entry = got["entries"][-1]
    assert entry["source"] == snap["snapshot"] and entry["hash"] == snap["hash"] and entry["approved"] is True
    assert entry["folder"] == str(f.resolve())
    assert not (Path(snap["snapshot"]) / "evil.py").exists()
    from orch import addonsnap

    assert snap["hash"] in addonsnap._allowed(home_mod.guarded_home(tws))  # recorded inside the hand-off


def test_tampered_snapshot_is_refused_on_reinstall(tws, tmp_path, capsys):
    from orch import addonsnap

    f = _real_addon(tmp_path)
    snap = addons.prepare_local_add(tws, f)
    addonsnap.allow(home_mod.guarded_home(tws), snap["hash"])
    entry = {
        "name": "hello",
        "source": snap["snapshot"],
        "version": "0.1.0",
        "approved": True,
        "hash": snap["hash"],
    }
    assert addons._missing_source(entry) is None
    (Path(snap["snapshot"]) / "evil.py").write_text("x = 1")  # tampered
    assert "changed since you allowed it" in addons._missing_source(entry)
    args = addons._tool_args([entry])
    assert snap["snapshot"] not in args and "left out" in capsys.readouterr().err
    entry2 = {**entry, "hash": "0" * 64, "source": str(f)}
    assert "changed since you allowed it" in addons._missing_source(entry2)


# ------------------------------------ M3 / M1: updates of installs that predate the record


def _old_install(tmp_path, monkeypatch):
    monkeypatch.setattr(addons, "tool_env_change_ok", lambda: None)  # the home rule has its own tests
    env = _prefix(tmp_path, monkeypatch)  # no record
    (env / "bin").mkdir()
    monkeypatch.setattr(home_mod, "_source_tree", lambda: False)
    monkeypatch.setattr(addons, "_tool_args", lambda e: [])
    return env


def test_update_of_an_install_without_a_record_writes_a_normal_one(tmp_path, monkeypatch):
    env = _old_install(tmp_path, monkeypatch)
    seen = []
    monkeypatch.setattr(addons, "run_uv", lambda a: seen.append(os.environ.get("UV_TOOL_DIR")))
    addons._install_tool([])
    assert seen == [os.path.realpath(tmp_path)]
    assert home_mod.read_install_record() == "normal"
    assert json.loads((env / "orch-install.json").read_text())["root"] == os.path.realpath(env)


def test_an_update_never_changes_the_kind(tmp_path, monkeypatch):
    for kind in ("test", "dev", "normal"):
        env = _prefix(tmp_path, monkeypatch)
        (env / "bin").mkdir(exist_ok=True)
        monkeypatch.setattr(home_mod, "_source_tree", lambda: False)
        monkeypatch.setattr(addons, "_tool_args", lambda e: [])
        (env / "orch-install.json").write_text(home_mod.install_record_text(kind, env))
        monkeypatch.setattr(addons, "run_uv", lambda a, e=env: (e / "orch-install.json").unlink())
        addons._install_tool([])
        assert home_mod.read_install_record() == kind
        (env / "orch-install.json").unlink()
    (env / "orch-install.json").write_text(
        home_mod.install_record_text("test", tmp_path / "other")
    )  # not for this env
    monkeypatch.setattr(addons, "run_uv", lambda a: None)
    addons._install_tool([])
    assert home_mod.read_install_record() == "normal"  # a foreign record is never elevated to


def test_windows_update_keeps_the_record_and_pins_the_tool_dir(tmp_path, monkeypatch):
    from orch import winfinish

    env = _old_install(tmp_path, monkeypatch)
    for rec in (None, "test"):
        if rec:
            (env / "orch-install.json").write_text(home_mod.install_record_text(rec, env))
        got: dict = {}
        monkeypatch.setattr(winfinish, "needed", lambda: True)
        monkeypatch.setattr(winfinish, "pending", lambda h: False)
        monkeypatch.setattr(addons, "_which_uv", lambda: "uv")
        monkeypatch.setattr(
            winfinish,
            "start",
            lambda *a, _g=got, **k: _g.update(extra=a[6] if len(a) > 6 else k.get("extra")) or "log",
        )
        assert addons._reinstall([], save=False, then=[], root=tmp_path, done="x") is False
        assert got["extra"]["env"] == {"UV_TOOL_DIR": os.path.realpath(tmp_path)}
        path, text = got["extra"]["record"]
        assert path == str(env / "orch-install.json")
        assert json.loads(text)["kind"] == (rec or "normal") and json.loads(text)["root"] == os.path.realpath(
            env
        )


def test_finisher_applies_env_and_record(tmp_path):
    import subprocess
    import sys

    from orch import winfinish

    (tmp_path / "finish.py").write_text(winfinish.FINISHER, encoding="utf-8")
    rec = tmp_path / "orch-install.json"
    code = f"import os,sys; open(r'{tmp_path}/seen','w').write(os.environ['UV_TOOL_DIR'])"
    job = {
        "uv": [sys.executable, "-c", code],
        "free": [],
        "wait": 5,
        "uv_timeout": 30,
        "registry": None,
        "env": {"UV_TOOL_DIR": "/pinned"},
        "record": [str(rec), '{"kind": "normal"}\n'],
        "then": [],
        "log": str(tmp_path / "finish.log"),
        "done": "ok",
        "pending": str(tmp_path / "finish.pending"),
    }
    (tmp_path / "finish.pending").write_text("1")
    (tmp_path / "job.json").write_text(json.dumps(job))
    r = subprocess.run([sys.executable, "-I", str(tmp_path / "finish.py"), str(tmp_path / "job.json")])
    assert r.returncode == 0 and (tmp_path / "seen").read_text() == "/pinned"
    assert json.loads(rec.read_text()) == {"kind": "normal"}


def test_start_json_with_launch_urls_is_valid_json(proj, monkeypatch, capsys):
    from orch import cli, services

    monkeypatch.setattr(pagelaunch, "is_test_workspace", lambda r: True)
    monkeypatch.setattr(services, "start", lambda root: [{"addon": "dashboard", "url": "http://127.0.0.1:9"}])
    monkeypatch.setattr(pagelaunch, "printable_launch_url", lambda r, s, b: b + "/#launch=tok")
    assert cli.main(["start", "--json", "--print-launch-url"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["launch"] == [{"addon": "dashboard", "url": "http://127.0.0.1:9/#launch=tok"}]


def test_installers_print_a_visible_line_and_validate_the_kind():
    sh = (ROOT / "install.sh").read_text(encoding="utf-8")
    ps = (ROOT / "install.ps1").read_text(encoding="utf-8")
    assert "INSTALL: this orch is marked" in sh and "INSTALL: this orch is marked" in ps
    assert "ConvertTo-Json" in ps and "-notin" in ps and "ORCH_INSTALL_KIND" in ps


# ---------------------------------------------------------------- snapshots (content-bound approval)


def _real_addon(tmp_path, name="hello"):
    from test_addons import make_addon

    return make_addon(tmp_path, name)


def _capture_reinstall(monkeypatch):
    got = {}

    def fake(entries, **kw):
        got["entries"] = entries
        return True

    monkeypatch.setattr(addons, "_reinstall", fake)
    return got


def test_snapshot_refuses_links_and_big_files(tws, tmp_path):
    f = _real_addon(tmp_path)
    (f / "link").symlink_to("/etc/passwd")
    with pytest.raises(Refused, match="link or a special file"):
        addons.prepare_local_add(tws, f)
    (f / "link").unlink()
    (f / "big.bin").write_bytes(b"0" * (5 * 1024 * 1024 + 1))
    with pytest.raises(Refused, match="cannot be read safely"):
        addons.prepare_local_add(tws, f)


def test_same_content_same_hash_and_build_output_ignored(tws, tmp_path):
    f = _real_addon(tmp_path)
    a = addons.prepare_local_add(tws, f)["hash"]
    (f / "build").mkdir()
    (f / "build" / "x").write_text("generated")
    assert addons.prepare_local_add(tws, f)["hash"] == a
    (f / "pyproject.toml").write_text("changed = 1")
    assert addons.prepare_local_add(tws, f)["hash"] != a


# ---------------- simulated Windows (profile folder, case, reparse)


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(home_mod, "_is_windows", lambda: True)
    monkeypatch.setattr(os.path, "realpath", lambda p: str(p))  # the simulated paths are already real


PROFILE = "C:\\Users\\Pat"


def test_windows_prefix_is_case_insensitive_and_component_wise(win):
    ok = home_mod.home_ok
    ws = PROFILE + "\\.orch-test\\e2e\\ws"
    home = PROFILE + "\\.orch-test\\e2e\\.orch-tool"
    assert ok(PROFILE, "test", True, ws, home)
    assert ok(PROFILE, "dev", True, ws.upper(), home.lower())  # NTFS ignores case
    assert ok(PROFILE.lower(), "test", True, ws, home)
    assert not ok(PROFILE, "test", True, PROFILE + "\\.orch-testX\\ws", PROFILE + "\\.orch-testX\\h")
    assert not ok(PROFILE, "normal", True, ws, home)  # no test path on a normal install
    assert not ok(PROFILE, "test", False, ws, home)  # prefix is a link / reparse point
    assert ok(PROFILE, "normal", True, "D:\\work\\acme", PROFILE + "\\.ORCH-TOOL")  # default home
    assert not ok(PROFILE, "test", True, "D:\\work\\acme", PROFILE + "\\.orch-test\\evil\\h")


@pytest.mark.parametrize("flow", ["standard-user", "scheduler"])
def test_windows_smoke_workspace_accepts_the_test_install(win, flow):
    # Exercise the actual flow's workspace against the install policy: a folder
    # outside .orch-test made ticket creation fail and left the scheduler IDs empty.
    import re

    script = (Path(__file__).absolute().parents[2] / "e2e" / "windows" / f"{flow}-flow.ps1").read_text()
    workspace = re.search(r'\$p = "([^";]+)";', script).group(1).replace("$env:USERPROFILE", PROFILE)
    assert home_mod.home_ok(PROFILE, "test", True, workspace, workspace + "\\.orch-tool")


def test_windows_forward_slashes_compare_like_backslashes(win):
    assert home_mod._under("C:/Users/Pat/.orch-test/x", PROFILE + "\\.orch-test")
    assert not home_mod._under("C:\\Users\\Pat\\.orch-test", PROFILE + "\\.orch-test")  # the prefix itself


class _St:
    def __init__(self, attrs=0, mode=0o40700):
        self.st_mode, self.st_file_attributes = mode, attrs


def test_windows_reparse_point_is_no_test_prefix(win, monkeypatch):
    monkeypatch.setattr(home_mod, "_lstat", lambda p: _St(0))
    assert home_mod._prefix_is_real_dir(Path(PROFILE))
    monkeypatch.setattr(home_mod, "_lstat", lambda p: _St(home_mod.REPARSE))  # a junction or symlink
    assert not home_mod._prefix_is_real_dir(Path(PROFILE))
    monkeypatch.setattr(home_mod, "_lstat", lambda p: _St(0, 0o100600))  # a file
    assert not home_mod._prefix_is_real_dir(Path(PROFILE))


def test_windows_is_test_workspace(win, monkeypatch):
    monkeypatch.setattr(home_mod, "account_home", lambda: Path(PROFILE))
    monkeypatch.setattr(home_mod, "install_kind", lambda: "test")
    monkeypatch.setattr(home_mod, "_lstat", lambda p: _St(0))
    assert pagelaunch.is_test_workspace(Path(PROFILE + "\\.ORCH-TEST\\testnet\\ws"))
    assert not pagelaunch.is_test_workspace(Path(PROFILE + "\\Documents\\ws"))
    monkeypatch.setattr(home_mod, "_lstat", lambda p: _St(home_mod.REPARSE))
    assert not pagelaunch.is_test_workspace(Path(PROFILE + "\\.orch-test\\testnet\\ws"))
    monkeypatch.setattr(home_mod, "_lstat", lambda p: _St(0))
    monkeypatch.setattr(home_mod, "install_kind", lambda: "dev")
    assert not pagelaunch.is_test_workspace(Path(PROFILE + "\\.orch-test\\testnet\\ws"))  # test installs only


# ---------------------------------------------------------------- plain refusal first (before any hand-off)


@pytest.mark.parametrize(
    "argv",
    [
        ["update"],
        ["addon", "add", "focus", "--yes"],
        ["addon", "add", "./mine", "--yes"],
        ["addon", "uninstall", "focus"],
    ],
)
def test_other_orch_home_gets_the_plain_text_first(throwaway, monkeypatch, capsys, argv):
    from orch import cli

    acct, orch_home, ws = throwaway
    (ws / "mine").mkdir(exist_ok=True)
    (ws / "mine" / "pyproject.toml").write_text('[project]\nname = "orch-mine"\nversion = "0.1.0"\n')
    ran = []
    monkeypatch.setattr(addons, "run_uv", lambda a: ran.append(a))
    monkeypatch.setattr(addons, "reexec", lambda a: ran.append(a))
    code = cli.main(argv)
    cap = capsys.readouterr()
    text = cap.out + cap.err
    assert code == 2 and home_mod.MSG_ENV_CHANGE in text
    assert "Do this in the dashboard" not in text and "dashboard on this computer" not in text
    assert ran == []  # nothing installed
    assert not (acct / ".orch-tool").exists()  # real home untouched
    assert not (orch_home / "keys").exists()  # and no snapshot / key written for the folder either


def test_the_check_does_not_block_list_or_turning_on_in_the_workspace(throwaway, capsys):
    from orch import cli

    assert cli.main(["addon", "list"]) == 0
    assert cli.main(["update", "--project-only"]) in (0, 2)
    assert home_mod.MSG_ENV_CHANGE not in capsys.readouterr().err


@pytest.mark.skipif(os.name == "nt", reason="HOME is a POSIX override; Windows uses USERPROFILE")
def test_init_with_only_home_overridden_writes_nothing(tmp_path, monkeypatch, capsys):
    """#905: HOME alone (no ORCH_HOME) must not make `orch init` use the account's real ~/.orch-tool."""
    account = tmp_path / "account"
    elsewhere = tmp_path / "elsewhere"
    proj = tmp_path / "proj"
    for d in (account, elsewhere, proj):
        d.mkdir()
    monkeypatch.setattr(addons, "real_home", lambda: account)
    monkeypatch.delenv("ORCH_HOME", raising=False)
    monkeypatch.delenv("ORCH_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(elsewhere))
    monkeypatch.chdir(proj)
    assert cli.main(["init", "--yes"]) == 2
    assert "HOME points to" in capsys.readouterr().err
    assert not (account / ".orch-tool").exists() and not (proj / ".orch").exists()


@pytest.mark.skipif(os.name == "nt", reason="HOME is a POSIX override; Windows uses USERPROFILE")
@pytest.mark.parametrize("argv", [["addon", "add", "{addon}", "--yes"], ["update"], ["start"], ["stop"]])
def test_any_command_with_only_home_overridden_never_touches_the_real_orch_folder(
    tmp_path, monkeypatch, capsys, argv
):
    """ORCH-4116: a throwaway install with HOME=<temp> and no ORCH_HOME ran `orch addon add` in a scratch
    workspace, used the account's real ~/.orch-tool and restarted every real workspace's add-ons on its own
    build. Every use of the orch folder refuses now, not only `orch init` (#905)."""
    account = tmp_path / "account"
    elsewhere = tmp_path / "elsewhere"
    ws = tmp_path / "ws"
    for d in (account / ".orch-tool", elsewhere, ws / ".orch"):
        d.mkdir(parents=True)
    running = account / ".orch-tool" / "running.json"
    entry = {"workspace": str(tmp_path / "Internal"), "addon": "dashboard", "pid": os.getpid()}
    running.write_text(json.dumps([entry]))
    before = sorted(p.name for p in (account / ".orch-tool").iterdir())
    monkeypatch.setattr(addons, "real_home", lambda: account)
    monkeypatch.delenv("ORCH_HOME", raising=False)
    monkeypatch.delenv("ORCH_HOME_STRICT", raising=False)
    monkeypatch.delenv("ORCH_ROOT", raising=False)
    monkeypatch.setenv("HOME", str(elsewhere))
    monkeypatch.chdir(ws)
    with pytest.raises(Refused, match="HOME points to"):
        addons.home()
    folder = str(_folder_addon(tmp_path))
    argv = [a.replace("{addon}", folder) for a in argv]
    assert cli.main(argv) == 2
    assert "HOME points to" in capsys.readouterr().err
    assert sorted(p.name for p in (account / ".orch-tool").iterdir()) == before
    assert json.loads(running.read_text()) == [entry]


def test_home_aimed_at_the_account_folder_still_uses_it(tmp_path, monkeypatch):
    """The guard is only for a HOME elsewhere: HOME = the account's folder (or unset) keeps ~/.orch-tool."""
    monkeypatch.setattr(addons, "real_home", lambda: tmp_path)
    monkeypatch.delenv("ORCH_HOME", raising=False)
    monkeypatch.delenv("ORCH_HOME_STRICT", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert addons.home() == tmp_path / ".orch-tool"
    monkeypatch.delenv("HOME")
    assert addons.home() == tmp_path / ".orch-tool"


def test_snapshot_folder_name_is_short_and_old_long_names_still_verify(tws):
    """#1056: the snapshot folder is 16 characters, not 64; an older long name still verifies."""
    from orch import addonsnap

    snap = addons.prepare_local_add(tws, _folder_addon(tws.parent))
    dest = Path(snap["snapshot"])
    assert dest.name == snap["hash"][:16]
    assert addonsnap.verify(dest, snap["hash"])
    old = dest.with_name(snap["hash"])
    shutil.copytree(dest, old)
    assert addonsnap.verify(old, snap["hash"])


# ---------------------------------------------------------------- install.ps1 stops (stubbed native commands)

_PS_STUBS = r"""
param([string]$Script, [string]$Mode)
function Invoke-RestMethod { "stub: uv's installer" }
function powershell {
    [Console]::Error.WriteLine("stub: uv's own installer could not finish")
    $global:LASTEXITCODE = 7
}
if ($Mode -ne "bootstrap") {
    function uv {
        if ($args[0] -eq "tool" -and $args[1] -eq "install") {
            $knows = $true  # an older uv does not know the option
            if ($args -contains "--help") {
                if ($knows) { "  -b, --build-constraints <BUILD_CONSTRAINTS>" }
                $global:LASTEXITCODE = 0
                return
            }
            [IO.File]::WriteAllText((Join-Path $env:TEMP "uv-install.txt"), ($args -join "`n"))
            [Console]::Error.WriteLine("stub: uv could not build orch-workspace")
            $global:LASTEXITCODE = [int]$env:STUB_INSTALL_EXIT
            return
        }
        if ($args[0] -eq "python") {
            # `python install` downloads nothing; `python dir` names the folder the test made (or left empty)
            if ($args[1] -eq "dir") { $env:STUB_PYDIR }
            $global:LASTEXITCODE = 0
            return
        }
        if ($args -contains "--bin") { $env:STUB_BIN } else { $env:STUB_TOOLDIR }
        $global:LASTEXITCODE = 0
    }
}
if ($env:STUB_RAW) { & $Script; return }
try { & $Script } catch { [Console]::Error.WriteLine("THROWN: " + $_.Exception.Message); exit 1 }
"""


# Every call is logged; STUB_RESTORE=fail makes `update --after-install` stop the way a refused one does
# (its reason on stderr, exit code 2).
_ORCH_STUB = r"""#!/bin/sh
[ -n "$STUB_ORCH_LOG" ] && echo "$*" >> "$STUB_ORCH_LOG"
if [ "$1 $2" = "update --after-install" ] && [ "$STUB_RESTORE" = fail ]; then
  echo "Refused: An add-on install or update is still finishing in the background. Try again in a minute." >&2
  exit 2
fi
echo "stub: SAYS $*"
"""


def _stub_orch(folder, says):
    """A POSIX stand-in for orch.exe; plain `orch` finds its extensionless twin outside Windows."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("orch.exe", "orch"):
        exe = folder / name
        exe.write_text(_ORCH_STUB.replace("SAYS", says))
        exe.chmod(0o755)


def _run_install_ps1(
    tmp_path, mode, script=ROOT / "install.ps1", bin_dir=None, path=(), orch=True, restore="ok", python=True
):
    pwsh = shutil.which("pwsh")
    if pwsh is None:
        pytest.skip("needs PowerShell 7 (pwsh)")
    stubs = tmp_path / "stubs.ps1"
    stubs.write_text(_PS_STUBS, encoding="utf-8")
    (tmp_path / "empty").mkdir()
    (tmp_path / "tools" / "orch-workspace").mkdir(parents=True)
    if python:  # uv's real Python folder; install.ps1 points orch at it, never at uv's 3.13 link (ORCH-3629)
        pyhome = tmp_path / "py" / "cpython-3.13.18-windows-x86_64-none"
        pyhome.mkdir(parents=True)
        (pyhome / "python.exe").write_text("")
    else:
        (tmp_path / "py").mkdir()
    bin_dir = bin_dir or tmp_path / "bin"
    if orch:
        _stub_orch(bin_dir, "orch")
    else:
        bin_dir.mkdir(parents=True)
    env = {
        # no real uv or powershell is ever found; `path` puts folders ahead of it
        "PATH": os.pathsep.join([*map(str, path), str(tmp_path / "empty")]),
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
        "ORCH_REPO": str(ROOT),
        "STUB_TOOLDIR": str(tmp_path / "tools"),
        "STUB_PYDIR": str(tmp_path / "py"),
        "STUB_BIN": str(bin_dir),
        "STUB_INSTALL_EXIT": "0" if mode == "success" else "2",
        "STUB_RESTORE": restore,
        "STUB_ORCH_LOG": str(tmp_path / "orch-calls.log"),
    }
    r = subprocess.run(
        [pwsh, "-NoProfile", "-NonInteractive", "-File", str(stubs), "-Script", str(script), "-Mode", mode],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120,
    )  # fmt: skip
    return r.returncode, r.stdout, env  # one redirected transcript, in the order a person reads it


_STAGES = {
    "bootstrap": (
        "while setting up uv, the tool that installs orch (exit code 7",
        "install uv yourself",
        "own installer",
    ),
    "package": (
        "while installing orch with uv (exit code 2",
        "read uv's lines above",
        "could not build orch",
    ),
}


@pytest.mark.parametrize("mode", sorted(_STAGES))
def test_install_ps1_names_the_stage_that_stopped(tmp_path, mode):
    stage, step, diagnostic = _STAGES[mode]
    code, out, _ = _run_install_ps1(tmp_path, mode)
    assert code != 0
    assert f"THROWN: orch install stopped {stage}; its details are above). Next: " in out
    assert step in out and "run the install line again" in out
    assert diagnostic in out and out.index(diagnostic) < out.index("orch install stopped")
    other = "setting up uv" if mode == "package" else "installing orch with uv"
    assert other not in out
    for never in ("orch is installed", "orch init", "uv install failed", "uv tool install failed"):
        assert never not in out
    assert not any(w in out.lower() for w in ("admin", "elevat", "runas"))
    assert not (tmp_path / "tools" / "orch-workspace" / "orch-install.json").exists()


def test_install_ps1_without_python_stops_before_installing_orch(tmp_path):
    code, out, _ = _run_install_ps1(tmp_path, "success", python=False)
    assert code != 0
    assert "THROWN: orch install stopped while installing Python with uv" in out
    assert "run the install line again" in out
    assert "could not build orch" not in out and "orch is installed" not in out


_POSIX_STUB = pytest.mark.skipif(os.name == "nt", reason="the stub orch.exe is a POSIX shell script")
_INIT = "local tickets: enough to start"


@_POSIX_STUB
def test_install_ps1_success_still_ends_with_init(tmp_path):
    code, out, _ = _run_install_ps1(tmp_path, "success", path=[tmp_path / "bin"])
    assert code == 0, out
    asked = (tmp_path / "uv-install.txt").read_text().splitlines()
    listed = str(ROOT / "workspace" / "tested-versions.txt")  # the versions orch was tested with (ORCH-5187)
    assert asked[asked.index("--constraints") + 1] == asked[asked.index("--build-constraints") + 1] == listed
    assert "Note:" not in out
    assert "stub: orch update --after-install" in out and "orch is installed." in out
    assert "stopped" not in out
    record = json.loads((tmp_path / "tools" / "orch-workspace" / "orch-install.json").read_text())
    assert record["kind"] == "normal"
    # plain orch reaches the new copy: the lines from before, no full path, no Path advice
    assert "Open a new terminal, go to your project folder and run one of these:" in out
    assert f"  orch init                  {_INIT}" in out and "  orch init --recommended    the same" in out
    assert "Typing orch" not in out and "SetEnvironmentVariable" not in out and "& '" not in out


@_POSIX_STUB
def test_install_ps1_with_an_older_uv_installs_without_the_list_and_says_so(tmp_path, monkeypatch):
    stubs = _PS_STUBS.replace("$knows = $true", "$knows = $false")
    monkeypatch.setattr(sys.modules[__name__], "_PS_STUBS", stubs)
    code, out, _ = _run_install_ps1(tmp_path, "success", path=[tmp_path / "bin"])
    assert code == 0 and "orch is installed." in out, out
    assert "Note: no list of tested package versions could be used, so uv picks the newest ones." in out
    assert "constraints" not in (tmp_path / "uv-install.txt").read_text()


def _printed_init_line(out):
    return next(ln.strip() for ln in out.splitlines() if ln.endswith(_INIT)).removesuffix(_INIT).strip()


@_POSIX_STUB
@pytest.mark.parametrize("case", ["custom-bin", "older-orch-first"])
def test_install_ps1_prints_a_runnable_full_path_when_orch_is_not_the_new_copy(tmp_path, case):
    # a custom UV_TOOL_BIN_DIR; PowerShell also ends a '...' string at a curly apostrophe
    custom = tmp_path / "Prog Fïles" / "Sev's tools \u2019 $HOME" / "bin"
    path = []
    if case == "older-orch-first":
        _stub_orch(tmp_path / "old", "older orch")
        path = [tmp_path / "old", custom]
    code, out, env = _run_install_ps1(tmp_path, "success", bin_dir=custom, path=path)
    assert code == 0, out
    assert "stub: orch update --after-install" in out  # the new copy ran the after-install step
    if path:
        found = f"starts another orch ({tmp_path / 'old' / 'orch'})"
        assert f"Typing orch in this window {found}, not the one just installed: {custom / 'orch.exe'}" in out
        assert "works in any PowerShell window and changes nothing on this computer" in out
        assert "Typing just orch keeps starting the other one" in out
        assert "update-shell" not in out  # it does not put this orch before the other one
    else:  # ORCH-6915: the one command that solves it, for the person to run
        lines = _lines(out)
        at = lines.index("orch is installed.")
        assert lines[at + 1 : at + 5] == [
            "To start it by typing just orch, run this once:",
            "  uv tool update-shell",
            "Then open a new window.",
            "Or start it by its full path, which changes nothing here.",
        ]
        assert "Typing" not in out
    for never in ("SetEnvironmentVariable", "new terminal", "Open a new"):
        assert never not in out
    line = _printed_init_line(out)
    assert line.startswith("& '") and line.endswith("' init")
    assert "init --recommended" in out  # the goal choice stays as it was
    # Run the printed line as given, in a fresh PowerShell with the same Path: which copy actually ran?
    r = subprocess.run(
        [shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", line],
        env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "stub: orch init"


def test_install_ps1_missing_orch_exe_is_not_called_installed(tmp_path):
    code, out, _ = _run_install_ps1(tmp_path, "success", orch=False)
    assert code != 0
    exe = tmp_path / "bin" / "orch.exe"
    assert f"THROWN: orch install stopped: uv finished, but {exe} is missing. Next: " in out
    for never in ("orch is installed", "orch init", "& '", "SetEnvironmentVariable", "Typing orch"):
        assert never not in out


def _lines(out):
    return [x.rstrip() for x in out.splitlines() if x.strip()]


_RESTORE_REASON = (
    "Refused: An add-on install or update is still finishing in the background. Try again in a minute."
)
_RESTORE_SUMMARY = "orch is installed, but putting your add-ons back did not finish (the reason is above)."


@_POSIX_STUB
def test_install_ps1_failed_restore_says_installed_and_gives_one_step(tmp_path):
    # orch is not on Path: the one step is the installed copy by its full path (space, both apostrophes)
    custom = tmp_path / "Anna O'Neil\u2019s tools" / "bin"
    code, out, env = _run_install_ps1(tmp_path, "success", bin_dir=custom, restore="fail")
    assert code == 0, out  # the installer itself still ends normally
    lines = _lines(out)
    assert lines.index(_RESTORE_REASON) < lines.index(_RESTORE_SUMMARY)  # orch's own reason stays first
    assert "orch is installed." not in lines and not any(x.startswith("Note:") for x in lines)
    assert "init" not in out  # a returning person: no second, competing next step
    assert lines[-2] == "Go to your project folder and run this to put your add-ons back:"
    assert lines[-1].startswith("  & '") and lines[-1].endswith("' update")
    log = tmp_path / "orch-calls.log"
    # nothing is retried for the person; the one --version is the check whether orch.exe starts (ORCH-4107)
    # ... and the last --version, after the add-ons step, is the check that orch starts (ORCH-4182)
    assert log.read_text().splitlines() == ["--version", "update --after-install", "--version"]
    # the printed line is real PowerShell: pasted, it runs that installed copy with `update`
    r = subprocess.run(
        [shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", lines[-1].strip()],
        env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert log.read_text().splitlines()[-1] == "update"


@_POSIX_STUB
def test_install_ps1_failed_restore_by_name_when_orch_runs_the_installed_copy(tmp_path):
    _code, out, _ = _run_install_ps1(tmp_path, "success", path=[tmp_path / "bin"], restore="fail")
    lines = _lines(out)
    assert _RESTORE_SUMMARY in lines
    go = "Open a new terminal, go to your project folder and run this to put your add-ons back:"
    assert lines[-2:] == [go, "  orch update"]


def test_ignored_source_note_shows_once_per_command(monkeypatch, capsys):
    # ORCH-4183 (r12 #36): init --recommended turns on many add-ons in one process
    monkeypatch.setattr(home_mod, "install_kind", lambda: "normal")
    monkeypatch.setenv("ORCH_REF", "develop")
    monkeypatch.setattr(addons, "_NOTES_SHOWN", set())
    for _ in range(3):
        with contextlib.suppress(Exception):
            addons.add(Path("/nonexistent-orch-root"), "no-such-addon")
    assert capsys.readouterr().err.count("ORCH_REPO / ORCH_REF are ignored") == 1


# ORCH-4182: one install at a time per user, and the install ends by starting orch
_PS = (ROOT / "install.ps1").read_text(encoding="utf-8")


def test_install_ps1_takes_a_per_user_lock_and_holds_it_to_the_end():
    assert "[IO.FileShare]::None" in _PS and 'Join-Path $lockDir "install.lock"' in _PS
    assert "Another orch install is running for this user. Waiting" in _PS
    assert "run the install line again" in _PS.split("did not end in 10 minutes")[1][:200]
    last = _PS.rstrip().rsplit("} finally {\n", 1)[1]
    assert last.endswith("    $installLock.Dispose()\n}") and last.count("\n}") == 1
    # the lock comes before anything is downloaded or replaced
    assert (
        _PS.index("$installLock = [IO.File]::Open")
        < _PS.index("Installing uv")
        < _PS.index("uv tool install --reinstall")
    )


def test_install_ps1_does_not_start_while_the_background_finish_runs():
    assert 'Join-Path $finishHome "finish.updating"' in _PS and "-lt 2100" in _PS
    assert "orch is still updating in the background" in _PS
    assert _PS.index("finish.updating") < _PS.index("Installing uv")


def test_install_ps1_ends_by_running_orch_version_and_says_how_to_repair():
    tail = _PS.split("& $orchRun update --after-install")[1]
    assert "& $orchRun --version" in tail and "Traceback|ModuleNotFoundError" in tail
    assert "orch is not installed completely" in tail and "then run the install line again" in tail
    # the success words come only after the check
    assert tail.index("--version") < tail.index('Write-Host "orch is installed."')
