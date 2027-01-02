"""Windows checks on our own Windows VM after the merge (ORCH-1127).

The repository variable WINDOWS_RUNNER=winvm takes the Windows parts of develop pushes and of the nightly run off
GitHub's machines (e2e/winvm/dispatch.py runs them in a fresh winvm clone); unset or any other value brings them
back. Release checks and pull requests keep GitHub's x86-64 Windows run. Plain text over ci.yml, like
test_ci_queue_skip.py, plus the dispatcher's pick order.
"""

import datetime as dt
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")


def _dispatch():
    spec = importlib.util.spec_from_file_location("winvm_dispatch", ROOT / "e2e" / "winvm" / "dispatch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_variable_moves_only_develop_pushes_and_the_nightly_run():
    windows = re.search(r"^      windows: (.+)$", CI, re.MULTILINE).group(1)
    assert (
        "(vars.WINDOWS_RUNNER != 'winvm' && ((github.event_name == 'schedule' || inputs.nightly) || "
        "(github.event_name == 'push' && github.ref == 'refs/heads/develop')))"
    ) in windows
    # the release check (manual run with windows=true) and pull requests that change OS code keep GitHub's run
    assert "(github.event_name == 'workflow_dispatch' && inputs.windows)" in windows
    assert "needs.changes.outputs.oscode == 'true'" in windows
    assert windows.count("WINDOWS_RUNNER") == 1


def test_a_proven_push_with_windows_on_the_vm_runs_no_empty_workspace_job():
    # the whole condition is guarded, so no other branch (workspace files changed, ...) starts an empty matrix
    cond = re.search(r"^  workspace:\n(?:    #.*\n)*    needs: (?:changes|\[changes, route\])\n(?:    #.*\n)*    if: (.+)$", CI,
                     re.MULTILINE).group(1)
    # wrapped so a failed Mac route still runs it (ORCH-1125)
    wrap = "${{ !cancelled() && needs.changes.result == 'success' && ("
    if cond.startswith(wrap):
        cond = cond[len(wrap) : -len(") }}")]
    assert cond.startswith("(needs.changes.outputs.proven != 'true' || vars.WINDOWS_RUNNER != 'winvm') && (")
    assert cond.endswith(")") and cond.count("(") == cond.count(")")


NOW = dt.datetime(2026, 11, 21, 9, 0, tzinfo=dt.timezone.utc)


def test_pick_order_release_then_nightly_then_newest_develop():
    pick = _dispatch().pick
    assert pick("github", ["r"], "d", {}, None, NOW) is None  # the switch back: nothing runs on the VM
    assert pick("winvm", ["r"], "d", {}, None, NOW) == ("r", "release pull request")
    assert pick("winvm", ["r"], "d", {"r": "success"}, None, NOW) == ("d", "nightly")
    assert pick("winvm", [], "d", {}, "2026-11-21", NOW) == ("d", "develop push")
    assert pick("winvm", [], "d", {"d": "failure"}, "2026-11-21", NOW) is None


def test_nightly_waits_for_its_hour_and_runs_once_a_day():
    pick = _dispatch().pick
    early = NOW.replace(hour=0, minute=30)
    assert pick("winvm", [], "d", {"d": "success"}, "2026-11-20", early) is None
    assert pick("winvm", [], "d", {"d": "success"}, "2026-11-20", NOW) == ("d", "nightly")
    assert pick("winvm", [], "d", {"d": "success"}, "2026-11-21", NOW) is None


def test_a_pending_status_counts_as_not_run():
    pick = _dispatch().pick
    assert pick("winvm", ["r"], "d", {"r": "pending", "d": "success"}, "2026-11-21", NOW) == ("r", "release pull request")


def test_the_vm_run_keeps_the_standard_user_install_and_the_junction_check():
    run_sh = (ROOT / "e2e" / "winvm" / "run.sh").read_text(encoding="utf-8")
    assert "standard-user.ps1" in run_sh and "smoke.ps1" in run_sh and "tests.ps1" in run_sh
    assert "junction" in (ROOT / "e2e" / "winvm" / "smoke.ps1").read_text(encoding="utf-8")


def test_the_vm_smoke_never_cuts_uv_short_when_it_looks_for_python():
    # ORCH-2206: "uv python find ... | Select-Object -First 1" ends uv early; PowerShell then gives exit code -1
    # and the smoke stopped with "no python" although uv had named one. The smoke takes all of uv's answer.
    smoke = (ROOT / "e2e" / "winvm" / "smoke.ps1").read_text(encoding="utf-8")
    find = [line for line in smoke.splitlines() if "uv python find" in line and not line.lstrip().startswith("#")]
    assert find and all("Select-Object" not in line for line in find)


def test_only_own_develop_release_pull_requests_reach_the_mac():
    ok = _dispatch().trusted_release
    assert ok({"headRefName": "develop", "isCrossRepository": False, "isDraft": False})
    assert not ok({"headRefName": "develop", "isCrossRepository": True, "isDraft": False})  # a fork's "develop"
    assert not ok({"headRefName": "feature", "isCrossRepository": False, "isDraft": False})
    assert not ok({"headRefName": "develop", "isDraft": False})  # unknown = not trusted


def test_the_host_scripts_never_come_from_the_tested_commit():
    src = (ROOT / "e2e" / "winvm" / "dispatch.py").read_text(encoding="utf-8")
    assert "tarfile" not in src and '"archive", "--format=tar"' not in src
    assert 'HERE / "run.sh"' in src and "TOKEN_VARS" in src


FAKE_WINVM = r"""#!/usr/bin/env bash
# Fake winvm: every call is logged; the first two waits lose the ssh connection (255), the third finds the job done.
echo "$*" >> "$HOME/calls"
case $1 in
  ls) exit 0 ;;
  run) case " $* " in *" --detach "*) echo "job j42 started" ;; esac; exit 0 ;;
  wait) n=$(cat "$HOME/waits" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$HOME/waits"
        if [ $n -le 2 ]; then echo "Connection timed out during banner exchange" >&2; exit 255; fi
        echo "42 passed"; exit 0 ;;
  *) exit 0 ;;
esac
"""


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_dropped_ssh_connection_keeps_waiting_for_the_tests(tmp_path):
    # ORCH-1653: a busy clone missed the ssh banner once, run.sh counted the tests as failed and started the smoke
    # beside the still-running tests ("still in use"). A 255 from winvm wait now waits again.
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    fake = bin_dir / "winvm"
    fake.write_text(FAKE_WINVM, encoding="utf-8")
    fake.chmod(0o755)
    out = tmp_path / "out"
    env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", "HOME": str(tmp_path),
           "WINVM_SLOT_DIR": str(tmp_path / "slot"), "WINVM_DROP_PAUSE": "0", "WINVM_REPO": str(ROOT)}
    r = subprocess.run(["bash", str(ROOT / "e2e" / "winvm" / "run.sh"), "HEAD", str(out)],
                       env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "tests rc=0 smoke rc=0 standard-user rc=0" in (out / "timings.txt").read_text()
    assert (tmp_path / "waits").read_text().strip() == "3"
    log = (out / "tests.log").read_text()
    assert "42 passed" in log and "connection drops while waiting for the tests: 2" in log
    # ORCH-4198: the clone boots 1 h behind (hardware clock read as local time); its clock is set from the Mac's
    # before setup downloads anything, or https to PyPI can fail as "not valid yet".
    calls = (tmp_path / "calls").read_text().splitlines()
    clock = next(i for i, c in enumerate(calls) if c.startswith("ssh ") and "Set-Date" in c)
    setup = next(i for i, c in enumerate(calls) if c.startswith("run ") and "setup.ps1" in c)
    assert clock < setup and "[DateTimeKind]::Utc" in calls[clock] and "ToLocalTime()" in calls[clock]


def test_setup_retries_a_download_on_a_fresh_clone():
    setup = (ROOT / "e2e" / "winvm" / "setup.ps1").read_text(encoding="utf-8")
    body = setup.split("function Get-Checked", 1)[1].split("function Step", 1)[0]
    assert "for ($try = 1;" in body and "Start-Sleep" in body and "if ($try -ge 5) { throw }" in body


def test_a_short_github_failure_never_ends_the_dispatcher(monkeypatch):
    """ORCH-3864: one failed 'gh pr list' (network or GitHub hiccup) ended the service; it now waits and asks again."""
    d = _dispatch()

    def failing_gh(*args, check=True):
        if check:
            raise subprocess.CalledProcessError(1, ["gh", *args])
        return subprocess.CompletedProcess(["gh", *args], 1, stdout="", stderr="could not connect")

    monkeypatch.setattr(d, "gh", failing_gh)
    assert d.release_heads() is None

    monkeypatch.setattr(d, "gh", lambda *a, check=True: subprocess.CompletedProcess(a, 0, stdout="not json", stderr=""))
    assert d.release_heads() is None

    ok = '[{"headRefOid": "abc", "headRefName": "develop", "isCrossRepository": false, "isDraft": false}]'
    monkeypatch.setattr(d, "gh", lambda *a, check=True: subprocess.CompletedProcess(a, 0, stdout=ok, stderr=""))
    assert d.release_heads() == ["abc"]


def test_the_loop_waits_instead_of_picking_when_github_did_not_answer(monkeypatch, tmp_path):
    d = _dispatch()
    monkeypatch.setenv("WINVM_OUT", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["dispatch.py", "--once"])
    monkeypatch.setattr(d, "runner_mode", lambda: "winvm")
    monkeypatch.setattr(d, "release_heads", lambda: None)
    monkeypatch.setattr(d, "develop_head", lambda: pytest.fail("no pick without the release pull requests"))
    assert d.main() == 1


def test_a_failed_status_read_is_never_no_status(monkeypatch, tmp_path):
    """ORCH-4097: GitHub did not answer the status read, the dispatcher took the green d5a519ff for unchecked, ran it
    again and posted red. A failed read is None (unknown), and the loop waits instead of picking."""
    d = _dispatch()
    monkeypatch.setattr(d, "gh", lambda *a, check=True: subprocess.CompletedProcess(a, 1, stdout="", stderr="502"))
    assert d.status_of("abc") is None
    monkeypatch.setattr(d, "gh", lambda *a, check=True: subprocess.CompletedProcess(a, 0, stdout="\n", stderr=""))
    assert d.status_of("abc") == ""
    monkeypatch.setattr(d, "gh", lambda *a, check=True: subprocess.CompletedProcess(a, 0, stdout="success\n", stderr=""))
    assert d.status_of("abc") == "success"

    monkeypatch.setenv("WINVM_OUT", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["dispatch.py", "--once"])
    monkeypatch.setattr(d, "runner_mode", lambda: "winvm")
    monkeypatch.setattr(d, "release_heads", lambda: [])
    monkeypatch.setattr(d, "develop_head", lambda: "d5a519ff")
    monkeypatch.setattr(d, "status_of", lambda sha: None)
    monkeypatch.setattr(d, "post", lambda *a: pytest.fail("no run while a status read failed"))
    assert d.main() == 1


FAKE_WINVM_SLOT = r"""#!/usr/bin/env bash
# Fake winvm: the first two creates find the one remote slot taken by another clone, the third gets it.
echo "$*" >> "$HOME/calls"
case $1 in
  ls) exit 0 ;;
  create) n=$(cat "$HOME/creates" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$HOME/creates"
          if [ $n -le 2 ]; then echo "winvm-remote: limit of 1 remotely created VM(s) reached (w82 ); rm it first" >&2; exit 1; fi
          exit 0 ;;
  run) case " $* " in *" --detach "*) echo "job j42 started" ;; esac; exit 0 ;;
  wait) echo "42 passed"; exit 0 ;;
  *) exit 0 ;;
esac
"""


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_taken_vm_slot_waits_instead_of_failing_the_commit(tmp_path):
    # ORCH-4097: another clone held the only remote slot and both tries of d5a519ff failed in 0 min.
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    fake = bin_dir / "winvm"
    fake.write_text(FAKE_WINVM_SLOT, encoding="utf-8")
    fake.chmod(0o755)
    out = tmp_path / "out"
    env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", "HOME": str(tmp_path),
           "WINVM_SLOT_DIR": str(tmp_path / "slot"), "WINVM_SLOT_PAUSE": "0", "WINVM_REPO": str(ROOT)}
    r = subprocess.run(["bash", str(ROOT / "e2e" / "winvm" / "run.sh"), "HEAD", str(out)],
                       env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "creates").read_text().strip() == "3"
    assert r.stdout.count("the Windows VM slot is taken by another clone: waiting") == 2

    # Any other create failure still fails at once, and so does a slot that stays taken past WINVM_SLOT_WAIT.
    (tmp_path / "creates").write_text("-100")
    r = subprocess.run(["bash", str(ROOT / "e2e" / "winvm" / "run.sh"), "HEAD", str(tmp_path / "out2")],
                       env={**env, "WINVM_SLOT_WAIT": "0"}, capture_output=True, text=True, timeout=120)
    assert r.returncode == 75 and "no free Windows VM slot" in r.stdout  # busy, not a failed commit (ORCH-6493)


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_the_dispatchers_own_copy_keeps_itself_on_develop(tmp_path, monkeypatch):
    """ORCH-4185: the service ran from a copy left on 8fd3bd6a0, without the merged wait for a taken VM slot
    (ORCH-4097), and 36f1c433 went red in 0 min. A detached, clean copy now moves to the newest develop by itself;
    a branch, local changes or WINVM_SELF_UPDATE=0 are left alone."""
    d = _dispatch()

    def g(repo, *args):
        r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    origin, copy = tmp_path / "origin", tmp_path / "copy"
    origin.mkdir()
    g(origin, "init", "-q", "-b", "develop")
    for k, v in {"user.name": "t", "user.email": "t@t", "commit.gpgsign": "false"}.items():
        g(origin, "config", k, v)
    (origin / "f").write_text("1")
    (origin / "e2e" / "winvm").mkdir(parents=True)
    (origin / "e2e" / "winvm" / "dispatch.py").write_text("x = 1\n")
    g(origin, "add", "-A")
    g(origin, "commit", "-q", "-m", "one")
    old = g(origin, "rev-parse", "HEAD")
    subprocess.run(["git", "clone", "-q", str(origin), str(copy)], check=True)
    g(copy, "checkout", "-q", "--detach", old)
    (origin / "f").write_text("2")
    g(origin, "commit", "-q", "-am", "two")
    new = g(origin, "rev-parse", "HEAD")

    monkeypatch.setenv("WINVM_SELF_UPDATE", "0")
    assert d.keep_current(copy) is False and g(copy, "rev-parse", "HEAD") == old
    monkeypatch.delenv("WINVM_SELF_UPDATE")
    (copy / "f").write_text("local change")
    assert d.keep_current(copy) is False and g(copy, "rev-parse", "HEAD") == old
    g(copy, "checkout", "-q", "--", "f")
    assert d.keep_current(copy) is True and g(copy, "rev-parse", "HEAD") == new
    assert d.keep_current(copy) is False  # already on the newest develop

    # a develop whose dispatch.py does not compile is not taken
    (origin / "e2e" / "winvm" / "dispatch.py").write_text("def broken(:\n")
    g(origin, "add", "-A")
    g(origin, "commit", "-q", "-m", "broken")
    assert d.keep_current(copy) is False and g(copy, "rev-parse", "HEAD") == new

    g(copy, "checkout", "-q", "-b", "mine", old)  # someone's branch is never moved
    assert d.keep_current(copy) is False and g(copy, "rev-parse", "HEAD") == old


def test_the_loop_moves_its_copy_but_once_and_dry_run_never_do(monkeypatch, tmp_path):
    src = (ROOT / "e2e" / "winvm" / "dispatch.py").read_text(encoding="utf-8")
    assert "if not (a.once or a.dry_run) and keep_current(HERE.parents[1]):" in src
    d = _dispatch()
    monkeypatch.setenv("WINVM_OUT", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["dispatch.py", "--once"])
    monkeypatch.setattr(d, "keep_current", lambda repo: pytest.fail("--once never moves the copy"))
    monkeypatch.setattr(d, "runner_mode", lambda: "github")
    assert d.main() == 0


def test_the_windows_waits_never_count_on_the_clock():
    """ORCH-4185: a fresh clone boots one hour behind and Windows corrects its clock mid-run; the scheduler flow's
    420 s wait and the 1800 s task wait both ended at once (the flow log stopped after 271 s). Waits use a
    Stopwatch, and the setup syncs the clock before anything is timed."""
    for name in ("scheduler-flow.ps1", "standard-user-flow.ps1", "run-as-standard-user.ps1"):
        src = (ROOT / "e2e" / "windows" / name).read_text(encoding="utf-8")
        assert "(Get-Date) - $t0" not in src, name
        assert "[Diagnostics.Stopwatch]::StartNew()" in src, name
    setup = (ROOT / "e2e" / "winvm" / "setup.ps1").read_text(encoding="utf-8")
    assert setup.index('Step "clock"') < setup.index('Step "uv"') and "w32tm /resync /force" in setup


# ORCH-4373: the host guard (vm-guard on BATTLEBOX) refuses a start that would book too much, pauses test clones at
# 15 % free memory and stops them at 5 %. A full host is "host full, try later", never a red develop.
FAKE_WINVM_GUARD = r"""#!/usr/bin/env bash
# Fake winvm: GUARD_REFUSE starts are refused by the guard; GUARD_TESTS says what the guard does during the tests
# (stop: the clone is stopped; pause: it is paused for two waits, then runs on; slow: the tests run on and on, their
# log growing; stuck: they run on with a log that stands still).
echo "$*" >> "$HOME/calls"
bump() { n=$(cat "$HOME/$1" 2>/dev/null || echo 0); n=$((n + 1)); echo $n > "$HOME/$1"; echo $n; }
state=running
[ -f "$HOME/state" ] && state=$(cat "$HOME/state")
case $1 in
  ls) echo "NAME STATUS CPUS MEM"; echo "o1127 $state 4 8G" ;;
  start) n=$(bump starts)
         if [ $n -le "${GUARD_REFUSE:-0}" ]; then
           echo "vm-guard: no room to start o1127: memory: VMs book 36 GB, o1127 needs 8, budget is 40 GB. Stop a test VM first: w82 (4 GB)." >&2
           echo "winvm: not started: no room on the host (see above)" >&2; exit 1; fi
         if [ -n "${SLOW_BOOT:-}" ]; then echo "winvm: sshd not reachable on port 2202 after 300s" >&2; exit 1; fi
         if [ $n -le "${OTHER_FAIL:-0}" ]; then echo "winvm: vm-guard log: ssh did not come up" >&2; exit 1; fi
         echo "o1127 started" ;;
  run) case " $* " in *" --detach "*) echo "job j42 started" ;; *setup.ps1*) if [ $(bump setups) -le "${SETUP_DROPS:-0}" ]; then
                   echo "winvm: could not prepare C:/Users/Public/winvm-run" >&2; exit 1; fi
                 exit ${SETUP_RC:-0} ;; esac; exit 0 ;;
  wait) n=$(bump waits)
        case "${GUARD_TESTS:-}" in
          stop) echo stopped > "$HOME/state"; echo "ssh: connect to host: Connection refused" >&2; exit 255 ;;
          pause) if [ $n -le 2 ]; then echo paused > "$HOME/state"; exit 255; fi; echo running > "$HOME/state" ;;
          slow) printf '%*s\n' "$n" '' | tr ' ' .; echo "winvm: job j42 still running after 540s"; exit 124 ;;
          stuck) sleep 1; echo "....... [ 91%]"; echo "winvm: job j42 still running after 540s"; exit 124 ;;
        esac
        echo "42 passed"; exit 0 ;;
  ssh) if [ "$3" = exit ] && [ $(bump pings) -le "${SLOW_BOOT:-0}" ]; then exit 255; fi; exit 0 ;;
  *) exit 0 ;;
esac
"""


def _guard_run(tmp_path, **extra):
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    fake = bin_dir / "winvm"
    fake.write_text(FAKE_WINVM_GUARD, encoding="utf-8")
    fake.chmod(0o755)
    out = tmp_path / "out"
    env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", "HOME": str(tmp_path),
           "WINVM_SLOT_DIR": str(tmp_path / "slot"), "WINVM_SLOT_PAUSE": "0", "WINVM_DROP_PAUSE": "0",
           "WINVM_REPO": str(ROOT), **extra}
    r = subprocess.run(["bash", str(ROOT / "e2e" / "winvm" / "run.sh"), "HEAD", str(out)],
                       env=env, capture_output=True, text=True, timeout=120)
    return r, out


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_start_the_host_guard_refuses_waits_for_room(tmp_path):
    r, out = _guard_run(tmp_path, GUARD_REFUSE="2")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("the host is full (host guard): waiting for room") == 1  # the first one: smaller clone
    assert not (out / "host-full.txt").exists()


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_full_size_clone_the_guard_refuses_runs_as_a_small_one(tmp_path):
    # ORCH-6529: the host had 4 GB left for days; the 8 GB clone was refused every time and nothing was tested.
    r, out = _guard_run(tmp_path, GUARD_REFUSE="1")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = (tmp_path / "calls").read_text().splitlines()
    first, second = calls.index("create o1127 6 8G"), calls.index("create o1127 2 4G")
    assert "rm o1127" in calls[first:second]
    assert any("--detach" in c and c.endswith("tests.ps1 1/1 2 short") for c in calls)  # as many workers as CPUs
    assert "waiting for room" not in r.stdout
    assert "SHORT SET only" in (out / "short-set.txt").read_text()
    assert not any("smoke.ps1" in c or "standard-user.ps1" in c for c in calls)


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_full_size_clone_runs_everything(tmp_path):
    r, out = _guard_run(tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    calls = (tmp_path / "calls").read_text()
    assert "tests.ps1 1/1 6 full" in calls and "smoke.ps1" in calls and "standard-user.ps1" in calls
    assert not (out / "short-set.txt").exists()
    # ORCH-6951: the tested source is as committed, not stamped by git archive like a downloaded release
    with zipfile.ZipFile(out / "src.zip") as z:
        assert z.read("workspace/src/orch/built.txt").startswith(b"$Format:")


def test_a_short_set_result_says_so():
    d = _dispatch()
    outcome, text = d.outcome_of(0, "release pull request", 100, True)
    assert outcome == d.NOT_FULL and text.startswith("Not fully checked: too little memory")
    assert len(text + " (after one re-run)") <= 140  # GitHub cuts the text there
    outcome, text = d.outcome_of(1, "nightly", 9, True)
    assert outcome == "failure" and "SHORT SET only failed" in text
    assert d.outcome_of(0, "nightly", 9) == ("success", "nightly: passed in 9 min on a fresh Windows VM")


def test_a_passed_short_set_is_yellow_with_its_reason_and_is_not_run_again(monkeypatch):
    """ORCH-6645: it was green, so it looked like a full pass. GitHub has no yellow end result: a pending status with
    the link to its reason, which the dispatcher reads back as final."""
    d = _dispatch()
    sent = []
    answer = subprocess.CompletedProcess([], 0, stdout="", stderr="")
    monkeypatch.setattr(d, "gh", lambda *a, check=True: sent.append(a) or answer)
    d.post("abc", d.NOT_FULL, "Not fully checked: x")
    d.post("abc", "pending", "running")
    d.post("abc", "success", "passed")
    link = f"target_url={d.NOT_FULL_URL}"
    assert "state=pending" in sent[0] and link in sent[0]
    assert "state=pending" in sent[1] and "state=success" in sent[2]
    assert not any(str(x).startswith("target_url") for call in sent[1:] for x in call)

    answer.stdout = f"pending {d.NOT_FULL_URL}\n"
    assert d.status_of("abc") == d.NOT_FULL
    answer.stdout = "pending \n"
    assert d.status_of("abc") == "pending"
    assert d.pick("winvm", [], "d", {"d": d.NOT_FULL}, "2026-11-21", NOW) is None
    assert d.pick("winvm", ["r"], "d", {"r": d.NOT_FULL, "d": "success"}, "2026-11-21", NOW) is None
    assert d.pick("winvm", [], "d", {"d": "pending"}, "2026-11-21", NOW) == ("d", "develop push")


@pytest.mark.skipif(not shutil.which("jq"), reason="gh's --jq is tried with jq")
@pytest.mark.parametrize("rows,want", [
    ([], " "),
    ([{"context": "other", "state": "failure", "target_url": "u"}], " "),
    ([{"context": "windows (winvm)", "state": "success", "target_url": None}], "success "),
    ([{"context": "windows (winvm)", "state": "pending", "target_url": "u"},
      {"context": "windows (winvm)", "state": "success", "target_url": None}], "pending u"),
])
def test_the_status_read_gives_the_newest_state_and_its_link(monkeypatch, rows, want):
    d = _dispatch()
    seen = []
    monkeypatch.setattr(d, "gh", lambda *a, check=True: seen.append(a) or subprocess.CompletedProcess(a, 0, "", ""))
    d.status_of("abc")
    r = subprocess.run(["jq", "-r", seen[0][-1]], input=json.dumps(rows), capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout.rstrip("\n") == want, r.stderr


def test_the_short_set_names_tests_that_exist():
    ps = (ROOT / "e2e" / "winvm" / "tests.ps1").read_text(encoding="utf-8")
    names = re.findall(r'"(test_\w+\.py)"', ps)
    assert len(names) == 7 and all((ROOT / "workspace" / "tests" / n).is_file() for n in names)


def test_a_slow_clone_is_given_room_in_both_sets():
    # ORCH-6728: two workers on a 2 CPU, 4 GB clone of a busy host ran into the 300 s hang guard, which on Windows
    # kills the worker ("node down"), and develop went red with no product change. ORCH-7034: the full set too
    # (a12a5478, setups of 283 s and 325 s on the full-size clone).
    ps = (ROOT / "e2e" / "winvm" / "tests.ps1").read_text(encoding="utf-8")
    short = ps.split('if ($Set -eq "short") {', 1)[1].split("\n}", 1)[0]
    assert "$Workers = 1" in short and "$Limit" not in short  # one limit, set before, for both sets
    assert "--timeout $Limit" in ps and "--budget $Limit" in ps and re.findall(r"\$Limit = (\d+)", ps) == ["900"]
    run_sh = (ROOT / "e2e" / "winvm" / "run.sh").read_text(encoding="utf-8")
    assert 'SET=short; max="${WINVM_TEST_MAX:-3600}"' in run_sh


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_clone_asked_for_small_is_never_made_bigger(tmp_path):
    r, _ = _guard_run(tmp_path, GUARD_REFUSE="1", WINVM_MEM="2G", WINVM_CPUS="1")
    assert r.returncode == 0, r.stdout + r.stderr
    assert [c for c in (tmp_path / "calls").read_text().splitlines() if c.startswith("create")] == ["create o1127 1 2G"]


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_clone_that_boots_slowly_is_waited_for(tmp_path):
    r, _ = _guard_run(tmp_path, SLOW_BOOT="2")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("o1127 is still booting: waiting") == 2


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_clone_that_never_finishes_booting_is_host_busy_not_a_failure(tmp_path):
    r, out = _guard_run(tmp_path, SLOW_BOOT="99", WINVM_BOOT_WAIT="0")
    assert r.returncode == 78, r.stdout + r.stderr
    assert "did not finish booting" in (out / "host-full.txt").read_text()
    assert "setup.ps1" not in (tmp_path / "calls").read_text()


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_dropped_connection_before_the_tests_is_tried_again(tmp_path):
    r, _ = _guard_run(tmp_path, SETUP_DROPS="2")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("connection to o1127 failed") == 2


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_clone_that_stays_unreachable_is_host_busy_not_a_failure(tmp_path):
    r, out = _guard_run(tmp_path, SETUP_DROPS="99", WINVM_SSH_DROPS="1")
    assert r.returncode == 78, r.stdout + r.stderr
    assert "could not be reached" in (out / "host-full.txt").read_text()


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_start_still_refused_after_the_wait_is_host_full_not_a_failure(tmp_path):
    r, out = _guard_run(tmp_path, GUARD_REFUSE="99", WINVM_HOST_WAIT="0")
    assert r.returncode == 76, r.stdout + r.stderr
    assert "host full, try later" in r.stdout and "VMs book 36 GB, o1127 needs 8" in (out / "host-full.txt").read_text()
    calls = (tmp_path / "calls").read_text()
    assert "setup.ps1" not in calls and "rm o1127" in calls  # nothing ran in it, and the clone is removed


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_clone_the_host_guard_stops_during_the_tests_is_host_full(tmp_path):
    r, out = _guard_run(tmp_path, GUARD_TESTS="stop")
    assert r.returncode == 77, r.stdout + r.stderr
    assert "the host guard stopped the clone o1127 during tests" in (out / "host-full.txt").read_text()
    assert "smoke.ps1" not in (tmp_path / "calls").read_text()


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_paused_clone_is_waited_for_and_not_counted_as_a_drop(tmp_path):
    r, out = _guard_run(tmp_path, GUARD_TESTS="pause", WINVM_SSH_DROPS="0")
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.count("the clone o1127 is paused (host guard): waiting") == 2
    assert "connection drops" not in (out / "tests.log").read_text()


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_tests_still_moving_at_the_time_limit_are_host_busy_not_a_failure(tmp_path):
    # ORCH-4532: faf5d2f7 went red twice at 77-91 % after 3 h on a busy host (the clone at background priority).
    r, out = _guard_run(tmp_path, GUARD_TESTS="slow", WINVM_TEST_MAX="0")
    assert r.returncode == 78, r.stdout + r.stderr
    assert "host full, try later: the tests were still running" in (out / "host-full.txt").read_text()
    assert "smoke.ps1" not in (tmp_path / "calls").read_text()


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_stuck_tests_are_stopped_before_the_smoke_and_count_as_failed(tmp_path):
    # ORCH-4532: the smoke ran beside the still-running tests and found orch in use.
    r, out = _guard_run(tmp_path, GUARD_TESTS="stuck", WINVM_TEST_MAX="3")
    assert r.returncode == 1, r.stdout + r.stderr
    assert not (out / "host-full.txt").exists()
    calls = (tmp_path / "calls").read_text().splitlines()
    stop = next(i for i, c in enumerate(calls) if c.startswith("ssh o1127") and "Stop-Process" in c)
    smoke = next(i for i, c in enumerate(calls) if "smoke.ps1" in c)
    assert stop < smoke
    assert "tests rc=124" in r.stdout


def test_host_full_is_pending_try_later_never_a_failure_or_a_rerun(monkeypatch, tmp_path):
    d = _dispatch()
    assert d.outcome_of(76, "develop push", 3)[0] == d.HOST_FULL
    assert "host full, try later" in d.outcome_of(76, "develop push", 3)[1]
    assert d.outcome_of(77, "develop push", 3)[0] == d.HOST_STOPPED
    assert d.outcome_of(78, "develop push", 3)[0] == d.HOST_SLOW
    assert "host busy, try later" in d.outcome_of(78, "develop push", 3)[1]
    assert d.outcome_of(1, "develop push", 3)[0] == "failure" and d.outcome_of(0, "nightly", 3)[0] == "success"

    monkeypatch.setenv("WINVM_OUT", str(tmp_path))
    monkeypatch.setenv("WINVM_SELF_UPDATE", "0")
    monkeypatch.setattr(sys, "argv", ["dispatch.py", "--once"])
    monkeypatch.setattr(d, "runner_mode", lambda: "winvm")
    monkeypatch.setattr(d, "release_heads", lambda: [])
    monkeypatch.setattr(d, "develop_head", lambda: "abc123")
    monkeypatch.setattr(d, "status_of", lambda sha: "")
    monkeypatch.setattr(d, "others_waiting", lambda: False)
    posts, runs = [], []
    monkeypatch.setattr(d, "post", lambda sha, state, text: posts.append((state, text)))
    monkeypatch.setattr(d, "attempt", lambda *a: runs.append(a) or d.outcome_of(76, a[1], 0))
    assert d.main() == 0
    assert len(runs) == 1  # no re-run of a full host
    assert [s for s, _ in posts] == ["pending", "pending"] and "host full, try later" in posts[-1][1]
    st = __import__("json").loads((tmp_path / "dispatch-state.json").read_text())
    assert st["host_full_until"] > __import__("time").time() + 1000 and "nightly_done" not in st
    assert not st.get("host_stopped")  # a refused start is never counted against the commit

    # During the pause the dispatcher picks nothing.
    monkeypatch.setattr(d, "runner_mode", lambda: pytest.fail("no pick while the host was full"))
    assert d.main() == 0


def test_a_commit_whose_clone_stops_again_and_again_counts_as_failed(monkeypatch, tmp_path):
    """A clone stopped from inside Windows (the tested code shut it down) looks like a guard stop in winvm ls: after
    WINVM_HOST_FULL_MAX such results on one commit it counts as failed, so it can never hide a red. Another commit
    in between does not reset the count; a refused start (76) is never counted; a real failure stays a failure."""
    import json
    d = _dispatch()
    monkeypatch.setenv("WINVM_OUT", str(tmp_path))
    monkeypatch.setenv("WINVM_SELF_UPDATE", "0")
    monkeypatch.setenv("WINVM_HOST_FULL_PAUSE", "0")
    monkeypatch.setenv("WINVM_HOST_FULL_MAX", "3")
    monkeypatch.setattr(sys, "argv", ["dispatch.py", "--once"])
    monkeypatch.setattr(d, "runner_mode", lambda: "winvm")
    monkeypatch.setattr(d, "release_heads", lambda: [])
    head = ["abc123"]
    monkeypatch.setattr(d, "develop_head", lambda: head[0])
    monkeypatch.setattr(d, "status_of", lambda sha: "")
    monkeypatch.setattr(d, "others_waiting", lambda: False)
    posts = []
    monkeypatch.setattr(d, "post", lambda sha, state, text: posts.append((sha, state, text)))
    rcs = []
    monkeypatch.setattr(d, "attempt", lambda *a: d.outcome_of(rcs.pop(0), a[1], 0))
    state = lambda: json.loads((tmp_path / "dispatch-state.json").read_text())

    for rc in (77, 76, 76, 78):  # a slow run (78) counts like a stop
        rcs[:] = [rc]
        assert d.main() == 0
    head[0] = "def456"  # another commit in between, stopped too
    rcs[:] = [77]
    assert d.main() == 0
    assert all(s != "failure" for _, s, _ in posts)
    head[0] = "abc123"
    rcs[:] = [77]
    assert d.main() == 0
    assert posts[-1][:2] == ("abc123", "failure") and "3 times on this commit" in posts[-1][2]
    assert state()["host_stopped"] == {"def456": 1}

    # A real failure, then host full on the re-run: the failure stands.
    posts.clear()
    head[0] = "fff000"
    rcs[:] = [1, 76]
    assert d.main() == 0
    assert posts[-1][:2] == ("fff000", "failure") and "re-run found the host full" in posts[-1][2]


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_start_that_fails_for_another_reason_is_a_failure_not_host_full(tmp_path):
    # exit 1 is every winvm error: only the guard's words make it host full (a log line naming vm-guard does not).
    r, out = _guard_run(tmp_path, OTHER_FAIL="1")
    assert r.returncode == 1, r.stdout + r.stderr
    assert not (out / "host-full.txt").exists() and "waiting for room" not in r.stdout


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_slot_held_past_the_wait_ends_with_the_busy_exit_code(tmp_path):
    # ORCH-6493: 6dd098a8 waited 2 h for the slot, no test ran, and it went red.
    held = tmp_path / "slot" / "holder"
    held.mkdir(parents=True)
    (held / "holder.json").write_text('{"who": "a helper", "pid": %d, "since": 0}' % os.getpid())
    r, _ = _guard_run(tmp_path, WINVM_KIND="develop", WINVM_SLOT_WAIT="0")
    assert r.returncode == 75, r.stdout + r.stderr
    assert "the Windows VM slot is busy" in r.stdout
    assert not (tmp_path / "calls").exists()  # nothing was started


@pytest.mark.parametrize("rcs", [[75], [1, 75]])
def test_a_busy_vm_slot_is_try_later_and_never_hides_a_real_failure(monkeypatch, tmp_path, rcs):
    d = _dispatch()
    monkeypatch.setenv("WINVM_OUT", str(tmp_path))
    monkeypatch.setenv("WINVM_SELF_UPDATE", "0")
    monkeypatch.setenv("WINVM_HOST_FULL_MAX", "1")  # a busy slot is never counted against the commit
    monkeypatch.setattr(sys, "argv", ["dispatch.py", "--once"])
    monkeypatch.setattr(d, "runner_mode", lambda: "winvm")
    monkeypatch.setattr(d, "release_heads", lambda: [])
    monkeypatch.setattr(d, "develop_head", lambda: "abc123")
    monkeypatch.setattr(d, "status_of", lambda sha: "")
    monkeypatch.setattr(d, "others_waiting", lambda: False)
    posts, left = [], list(rcs)
    monkeypatch.setattr(d, "post", lambda sha, state, text: posts.append((state, text)))
    monkeypatch.setattr(d, "attempt", lambda *a: d.outcome_of(left.pop(0), a[1], 0))
    assert d.main() == 0
    assert not left
    state, text = posts[-1]
    if rcs == [75]:
        assert state == "pending" and "VM busy, try later" in text
    else:
        assert state == "failure" and "the re-run found the Windows VM busy" in text


@pytest.mark.parametrize("first_short,state", [(False, "failure"), (True, "not fully checked")])
def test_a_short_re_run_never_hides_a_full_runs_failure(monkeypatch, tmp_path, first_short, state):
    d = _dispatch()
    monkeypatch.setenv("WINVM_OUT", str(tmp_path))
    monkeypatch.setenv("WINVM_SELF_UPDATE", "0")
    monkeypatch.setattr(sys, "argv", ["dispatch.py", "--once"])
    monkeypatch.setattr(d, "runner_mode", lambda: "winvm")
    monkeypatch.setattr(d, "release_heads", lambda: [])
    monkeypatch.setattr(d, "develop_head", lambda: "abc123")
    monkeypatch.setattr(d, "status_of", lambda sha: "")
    monkeypatch.setattr(d, "others_waiting", lambda: False)
    posts, runs = [], [(1, first_short), (0, True)]
    monkeypatch.setattr(d, "post", lambda sha, st, text: posts.append((st, text)))

    def attempt(sha, why, *a):
        rc, short = runs.pop(0)
        return d.outcome_of(rc, why, 0, short)

    monkeypatch.setattr(d, "attempt", attempt)
    assert d.main() == 0
    assert posts[-1][0] == state


@pytest.mark.parametrize("before", ["success", "failure"])
@pytest.mark.parametrize("rc,short", [(0, True), (75, False)])
def test_a_nightly_that_could_not_check_everything_keeps_the_earlier_result(
    monkeypatch, tmp_path, before, rc, short
):
    """ORCH-6645: the nightly runs a commit again. A short pass turned its full red (or green) yellow."""
    d = _dispatch()
    monkeypatch.setenv("WINVM_OUT", str(tmp_path))
    monkeypatch.setenv("WINVM_SELF_UPDATE", "0")
    monkeypatch.setattr(sys, "argv", ["dispatch.py", "--once"])
    monkeypatch.setattr(d, "runner_mode", lambda: "winvm")
    monkeypatch.setattr(d, "release_heads", lambda: [])
    monkeypatch.setattr(d, "develop_head", lambda: "abc123")
    monkeypatch.setattr(d, "status_of", lambda sha: before)
    monkeypatch.setattr(d, "others_waiting", lambda: False)
    monkeypatch.setattr(d, "pick", lambda *a: ("abc123", "nightly"))
    posts = []
    monkeypatch.setattr(d, "post", lambda sha, state, text: posts.append((state, text)))
    monkeypatch.setattr(d, "attempt", lambda sha, why, *a: d.outcome_of(rc, why, 0, short))
    assert d.main() == 0
    state, text = posts[-1]
    assert state == before and "earlier on this commit" in text and len(text) <= 140


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
def test_a_setup_that_exits_with_a_try_later_code_is_still_a_failure(tmp_path):
    # ORCH-6493: setup runs the tested source in the VM; its exit code never reaches the dispatcher as 75-78.
    r, _ = _guard_run(tmp_path, SETUP_RC="75")
    assert r.returncode == 1, r.stdout + r.stderr


FAKE_WINVM_HANG = r"""#!/usr/bin/env bash
# Fake winvm: the call named in HANG never returns; its child (like winvm's ssh) holds the output open.
echo "$*" >> "$HOME/calls"
case "$HANG:$*" in
  create:create\ *|start:start\ *|push:push\ *|setup:run\ *setup.ps1*) sleep 60; exit 0 ;;
  wait:wait\ *|pull:pull\ *|smoke:run\ *smoke.ps1*|standard-user:run\ *standard-user.ps1*) sleep 60; exit 0 ;;
  stop-tests:ssh\ *Stop-Process*) sleep 60; exit 0 ;;
  stop-tests:wait\ *) sleep 1; echo "....... [ 91%]"; exit 124 ;;
esac
case $1 in
  ls) [ "$HANG" != ls ] || sleep 60
      [ -z "${KEPT:-}" ] || ! grep -q "^start " "$HOME/calls" || echo "o1127 ${KEPT} 4 8G" ;;
  rm) [ -z "${KEPT:-}" ] || exit 1 ;;
  run) case " $* " in *" --detach "*) echo "job j42 started" ;; esac ;;
  wait) echo "42 passed" ;;
esac
exit 0
"""


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
@pytest.mark.parametrize(
    "hang, limit", [("create", "WINVM_CLONE_MAX"), ("start", "WINVM_CLONE_MAX"),
                    ("push", "WINVM_SETUP_MAX"), ("setup", "WINVM_SETUP_MAX")]
)
def test_a_hung_step_before_the_tests_ends_as_host_busy_and_frees_the_slot(tmp_path, hang, limit):
    # ORCH-6848: only the tests had a time limit; a setup that hung held the only clone slot without end.
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    fake = bin_dir / "winvm"
    fake.write_text(FAKE_WINVM_HANG, encoding="utf-8")
    fake.chmod(0o755)
    out = tmp_path / "out"
    env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", "HOME": str(tmp_path), "HANG": hang, limit: "3",
           "WINVM_SLOT_DIR": str(tmp_path / "slot"), "WINVM_REPO": str(ROOT)}
    r = subprocess.run(["bash", str(ROOT / "e2e" / "winvm" / "run.sh"), "HEAD", str(out)],
                       env=env, capture_output=True, text=True, timeout=40)
    assert r.returncode == 78, r.stdout + r.stderr
    assert "still running at its time limit" in (out / "host-full.txt").read_text()
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls[-1] == "rm o1127" and "clone o1127 removed" in r.stdout
    assert not any("tests.ps1" in c for c in calls)


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
@pytest.mark.parametrize(
    "extra", [{"HANG": "ls", "WINVM_LS_MAX": "2"},  # the host does not answer at all
              {"HANG": "setup", "WINVM_SETUP_MAX": "3", "KEPT": "running"},  # and the clone cannot be removed
              {"HANG": "start", "WINVM_CLONE_MAX": "3", "KEPT": "stopped"}]  # not started is not "guard stopped"
)
def test_a_time_limit_stays_try_later_on_a_host_that_answers_badly(tmp_path, extra):
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    fake = bin_dir / "winvm"
    fake.write_text(FAKE_WINVM_HANG, encoding="utf-8")
    fake.chmod(0o755)
    out = tmp_path / "out"
    env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", "HOME": str(tmp_path),
           "WINVM_SLOT_DIR": str(tmp_path / "slot"), "WINVM_REPO": str(ROOT), **extra}
    r = subprocess.run(["bash", str(ROOT / "e2e" / "winvm" / "run.sh"), "HEAD", str(out)],
                       env=env, capture_output=True, text=True, timeout=40)
    assert r.returncode == 78, r.stdout + r.stderr
    assert ("could not be removed" in r.stdout) == ("KEPT" in extra)


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"), reason="run.sh is a bash script")
@pytest.mark.parametrize(
    "hang, extra",
    [("wait", {"WINVM_WAIT_CALL_MAX": "2", "WINVM_SSH_DROPS": "1"}),
     ("stop-tests", {"WINVM_CLONE_MAX": "3", "WINVM_TEST_MAX": "3"}),
     ("pull", {"WINVM_CLONE_MAX": "3"}),
     ("smoke", {"WINVM_SMOKE_MAX": "3"}),
     ("standard-user", {"WINVM_STANDARD_USER_MAX": "3"})],
)
def test_a_hung_step_from_the_tests_on_ends_as_host_busy_and_frees_the_slot(tmp_path, hang, extra):
    # ORCH-6899: waiting for the tests, stopping them, pull, smoke and standard user could still hang without end.
    bin_dir = tmp_path / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    fake = bin_dir / "winvm"
    fake.write_text(FAKE_WINVM_HANG, encoding="utf-8")
    fake.chmod(0o755)
    out = tmp_path / "out"
    env = {"PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin", "HOME": str(tmp_path), "HANG": hang,
           "WINVM_SLOT_DIR": str(tmp_path / "slot"), "WINVM_DROP_PAUSE": "0", "WINVM_REPO": str(ROOT), **extra}
    r = subprocess.run(["bash", str(ROOT / "e2e" / "winvm" / "run.sh"), "HEAD", str(out)],
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 78, r.stdout + r.stderr
    assert "at its time limit" in (out / "host-full.txt").read_text()
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls[-1] == "rm o1127" and "clone o1127 removed" in r.stdout
    if hang == "wait":
        assert sum(c.startswith("wait ") for c in calls) == 2  # tried again once, as after a dropped connection


def test_the_clone_stops_updating_itself_and_scanning_the_test_folders():
    """A fresh clone of the aging golden image updated Edge and Defender during the run: 6 h instead of 70 min
    (ORCH-6923). no-updates.ps1 runs before setup and turns that off."""
    ps = (ROOT / "e2e" / "winvm" / "no-updates.ps1").read_text(encoding="utf-8")
    code = "\n".join(line for line in ps.splitlines() if not line.lstrip().startswith("#"))
    # Edge: its update services and scheduled tasks, not only Windows Update's
    for words in ('"edgeupdate", "edgeupdatem"', '-TaskName "MicrosoftEdgeUpdate*"', "Stop-Process"):
        assert words in code
    # Windows Update service gets re-enabled by Windows: it also gets no server to ask
    for words in ("UseWUServer", "WUServer", "DoNotConnectToWindowsUpdateInternetLocations"):
        assert words in code
    # Defender: the source, the venv (C:\ci) and the test temp files and uv cache (C:\Users) are not scanned
    assert 'Add-MpPreference -ExclusionPath "C:\\ci", "C:\\Users"' in code
    # best effort: a refused step never fails the run
    assert code.rstrip().endswith("exit 0")
    run = (ROOT / "e2e" / "winvm" / "run.sh").read_text(encoding="utf-8")
    assert run.index("$HERE/no-updates.ps1") < run.index("$HERE/setup.ps1\" || prc")


def test_a_full_clone_has_the_processors_that_keep_the_run_under_90_minutes():
    """ORCH-6923: setup and tests took 109 minutes with 4 CPUs and 73 with 6 on the same commit (1 Jan)."""
    run = (ROOT / "e2e" / "winvm" / "run.sh").read_text(encoding="utf-8")
    assert 'CPUS="${WINVM_CPUS:-6}"' in run
