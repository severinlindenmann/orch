"""The orch edge test server's own CI runner (ORCH-1126): the route, the wiring in the workflows and the job hooks."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github" / "workflows"
RUNNER = ROOT / "scripts" / "edge-runner"
REPO = "severinlindenmann/orch"

spec = importlib.util.spec_from_file_location("edge_route", ROOT / "scripts" / "edge_route.py")
er = importlib.util.module_from_spec(spec)
spec.loader.exec_module(er)

EDGE = ["self-hosted", "orch-edge"]
ON = {"EDGE_RUNNER": "orch-edge", "REPO": REPO, "STATUS_TOKEN": "t"}


def _runner(status="online", busy=False, label="orch-edge"):
    return {"status": status, "busy": busy, "labels": [{"name": "self-hosted"}, {"name": label}]}


def _route(fetched, **env):
    return er.route({**ON, **env}, fetch=lambda repo, token: fetched)


# --- where the Linux jobs go --------------------------------------------------------------------------------------


def test_trusted_runs_go_to_orch_edge_when_it_is_online():
    for env in ({"EVENT": "push", "REF": "refs/heads/develop"}, {"EVENT": "schedule"}, {"EVENT": "workflow_dispatch"},
                {"EVENT": "pull_request", "BASE_REF": "main", "HEAD_REPO": REPO}):
        assert _route([_runner()], **env)[0] is True, env


@pytest.mark.parametrize("env", [
    {"EVENT": "pull_request", "BASE_REF": "develop", "HEAD_REPO": REPO},  # ordinary pull requests and queue groups
    {"EVENT": "pull_request", "BASE_REF": "main", "HEAD_REPO": "someone/orch"},  # a fork, even into main
    {"EVENT": "push", "REF": "refs/heads/main"},
    {"EVENT": "pull_request_target", "BASE_REF": "main", "HEAD_REPO": REPO},
])
def test_untrusted_runs_never_reach_orch_edge_and_never_read_the_runner_list(env):
    def boom(repo, token):
        raise AssertionError("read the runner list for an untrusted run")
    use, why = er.route({**ON, **env}, fetch=boom)
    assert use is False and "Mac" not in why


def test_the_one_setting_moves_every_job_back_to_github():
    for value in ("", "github", "this-mac", "ORCH-EDGE", "orch-edgex"):
        use, why = _route([_runner()], EVENT="schedule", EDGE_RUNNER=value)
        assert use is False and "EDGE_RUNNER" in why


def test_offline_missing_or_unknown_runner_sends_the_jobs_to_github_by_themselves():
    assert _route([], EVENT="schedule")[0] is False
    assert _route([_runner(status="offline")], EVENT="schedule")[0] is False
    assert _route([_runner(label="orch-mac")], EVENT="schedule")[0] is False  # the Mac's runner is not orch edge


def test_no_status_key_or_no_answer_from_github_means_github_machines():
    assert er.route({**ON, "STATUS_TOKEN": "", "EVENT": "schedule"})[0] is False

    def down(repo, token):
        raise OSError("no network")
    assert er.route({**ON, "EVENT": "schedule"}, fetch=down)[0] is False


def test_a_busy_runner_sends_a_develop_push_to_github_but_the_nightly_and_releases_wait():
    busy = [_runner(busy=True)]
    assert _route(busy, EVENT="push", REF="refs/heads/develop")[0] is False
    assert _route(busy, EVENT="push", REF="refs/heads/develop", EDGE_RUNNER_WHEN_BUSY="wait")[0] is True
    assert _route(busy, EVENT="schedule")[0] is True
    assert _route(busy, EVENT="pull_request", BASE_REF="main", HEAD_REPO=REPO)[0] is True


def test_a_develop_push_goes_to_orch_edge_only_when_every_runner_there_is_idle():
    # manager 22 Nov: one busy runner means an earlier run is still on orch edge; this run's jobs would wait behind it
    push = {"EVENT": "push", "REF": "refs/heads/develop"}
    some_busy = [_runner(), _runner(busy=True), _runner()]
    use, why = _route(some_busy, **push)
    assert use is False and "1 of 3" in why
    use, why = _route([_runner(), _runner(), _runner(status="offline", busy=True)], **push)
    assert use is True and "2 orch edge runner(s) online, all idle" in why  # an offline runner does not count
    assert _route(some_busy, EVENT="schedule")[0] is True  # the nightly run waits for them
    assert _route(some_busy, EVENT="workflow_dispatch")[0] is True


def test_the_manual_setting_sends_only_manual_runs_to_orch_edge():
    manual = {"EDGE_RUNNER": "orch-edge-manual"}
    assert _route([_runner()], EVENT="workflow_dispatch", **manual)[0] is True
    for env in ({"EVENT": "push", "REF": "refs/heads/develop"}, {"EVENT": "schedule"},
                {"EVENT": "pull_request", "BASE_REF": "main", "HEAD_REPO": REPO}):
        use, why = _route([_runner()], **env, **manual)
        assert use is False and "only manual runs" in why, env


def test_the_long_setting_sends_only_the_nightly_and_manual_runs_to_orch_edge():
    # manager for the owner, 22 Nov: a develop verdict on orch edge is 2.5x slower; orch edge takes the long runs
    long = {"EDGE_RUNNER": "orch-edge-long"}
    for event in ("schedule", "workflow_dispatch"):
        assert _route([_runner()], EVENT=event, **long)[0] is True, event
    # a busy runner never sends the nightly run away: it waits, nobody waits for it
    assert _route([_runner(busy=True)], EVENT="schedule", **long)[0] is True
    for env in ({"EVENT": "push", "REF": "refs/heads/develop"},
                {"EVENT": "pull_request", "BASE_REF": "main", "HEAD_REPO": REPO},
                {"EVENT": "pull_request", "BASE_REF": "develop", "HEAD_REPO": REPO}):
        use, why = _route([_runner()], **env, **long)
        assert use is False and "only the nightly and manual runs" in why, env
    # offline: GitHub's machines by themselves, as with every setting
    assert _route([_runner(status="offline")], EVENT="schedule", **long)[0] is False


def test_a_release_runs_on_orch_edge_and_on_github_x86_64():
    rel = er.outputs(True, "x", release=True)
    assert json.loads(rel["edge"]) == [EDGE, "ubuntu-latest"] and rel["edge_where"] == "both"
    push = er.outputs(True, "x", release=False)
    assert json.loads(push["edge"]) == [EDGE] and push["edge_where"] == "edge"
    off = er.outputs(False, "x", release=True)
    assert json.loads(off["edge"]) == ["ubuntu-latest"] and off["edge_where"] == "github"
    assert er.is_release_pr({"EVENT": "pull_request", "BASE_REF": "main"})
    assert not er.is_release_pr({"EVENT": "pull_request", "BASE_REF": "develop"})


def test_main_writes_outputs_and_never_fails(tmp_path):
    out = tmp_path / "out"
    env = {"GITHUB_OUTPUT": str(out), "PATH": os.environ.get("PATH", ""), "EDGE_RUNNER": "orch-edge", "EVENT": "push",
           "REF": "refs/heads/develop", "REPO": REPO}  # no token: falls back, exit 0
    r = subprocess.run(["python3", str(ROOT / "scripts" / "edge_route.py")], env=env, capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr
    lines = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert lines["edge_where"] == "github" and json.loads(lines["edge"]) == ["ubuntu-latest"]


# --- wiring in the workflow files ---------------------------------------------------------------------------------

CI = (WF / "ci.yml").read_text()
ON_EDGE = "needs.route.outputs.edge_where == 'edge' || needs.route.outputs.edge_where == 'both'"


@pytest.mark.skipif(not shutil.which("jq"), reason="hosted lookup requires jq")
@pytest.mark.parametrize("status,label,exit_code,edge", [
    ("online", "orch-edge", 0, True), ("offline", "orch-edge", 0, False),
    ("online", "orch-mac", 0, False), ("online", "orch-edge", 1, False),
])
def test_check_runner_lookup_requires_a_confirmed_online_linux_runner(tmp_path, status, label, exit_code, edge):
    lookup = textwrap.dedent((WF / "check-runner.yml").read_text().split("        run: |\n")[1])
    runner = {"status": status, "busy": False, "labels": [{"name": x} for x in ("self-hosted", "Linux", "ARM64", label)]}
    out = tmp_path / "output"
    out.touch()
    env = {**os.environ, "GITHUB_OUTPUT": str(out), "RUNNERS": json.dumps({"runners": [runner]}), "RC": str(exit_code)}
    subprocess.run(["bash", "-c", 'gh() { echo "$RUNNERS"; return "$RC"; }\n' + lookup], env=env, check=True)
    value = out.read_text().removeprefix("machine=").strip() or '"ubuntu-latest"'
    assert json.loads(value) == (["self-hosted", "Linux", "ARM64", "orch-edge"] if edge else "ubuntu-latest")


@pytest.mark.skipif(not shutil.which("jq"), reason="hosted lookup requires jq")
@pytest.mark.parametrize("busy,edge", [((False, False, False), True), ((False, True, False), False), ((True,), False),
                                       ((None,), False), ((), False)])
def test_check_runner_uses_orch_edge_only_while_every_runner_there_is_idle(tmp_path, busy, edge):
    """Three jobs at once starved its disk and groups waited behind each other (22 Dec, ORCH-4821)."""
    labels = [{"name": x} for x in ("self-hosted", "Linux", "ARM64", "orch-edge")]
    runners = [{"status": "online", "busy": b, "labels": labels} for b in busy]
    runners += [{"status": "offline", "busy": True, "labels": [{"name": "orch-mac"}]}]  # another machine does not count
    out = tmp_path / "output"
    out.touch()
    lookup = textwrap.dedent((WF / "check-runner.yml").read_text().split("        run: |\n")[1])
    env = {**os.environ, "GITHUB_OUTPUT": str(out), "RUNNERS": json.dumps({"runners": runners})}
    subprocess.run(["bash", "-c", 'gh() { echo "$RUNNERS"; }\n' + lookup], env=env, check=True)
    assert ("orch-edge" in out.read_text()) is edge
    # one runner offline: the rest would be too few for a group's jobs (ORCH-4835)
    out.write_text("")
    env["RUNNERS"] = json.dumps({"runners": [*runners, {"status": "offline", "busy": False, "labels": labels}]})
    subprocess.run(["bash", "-c", 'gh() { echo "$RUNNERS"; }\n' + lookup], env=env, check=True)
    assert "orch-edge" not in out.read_text()


def test_the_workspace_shards_never_run_on_orch_edge(tmp_path):
    """Three long shards of one queue group filled all three runners and the next group stood in line (ORCH-4835)."""
    ws = (WF / "workspace.yml").read_text()
    plan = textwrap.dedent(ws.split("python3 - <<'PY2'\n")[1].split("          PY2\n")[0])
    out = tmp_path / "output"
    # even with the pick's answer in the environment, the plan sends every Linux part to GitHub's machines
    env = {**os.environ, "GITHUB_OUTPUT": str(out), "LINUX": "true", "FULL": "false", "WINDOWS": "false",
           "MAC_RUNS_ON": '"macos-latest"', "CHECKS": json.dumps(EDGE)}
    subprocess.run([sys.executable, "-c", plan], env=env, check=True, capture_output=True)
    rows = json.loads(out.read_text().removeprefix("matrix="))["include"]
    assert rows and {(r["runs_on"], r["limit"]) for r in rows} == {("ubuntu-latest", 15)}  # however many parts
    # and ci.yml does not hand the pick to them (the add-on suites and the contract check still get it)
    assert "outputs.checks" not in _job(CI, "workspace") and "outputs.edge" not in _job(CI, "workspace")
    assert "outputs.checks" in _job(CI, "addons") and "outputs.checks" in _job(CI, "contracts")


def test_brand_never_runs_on_the_edge_runner():
    """brand/tests runs the edge runner's own hooks and setup; on that runner they would act for real (ORCH-1932)."""
    job = _job(CI, "brand")
    assert re.search(r"^    runs-on: ubuntu-latest$", job, re.MULTILINE), job


def _job(text: str, name: str) -> str:
    m = re.search(rf"^  {re.escape(name)}:\n((?:    .*\n|\s*\n)*)", text, re.MULTILINE)
    assert m, name
    return m.group(1)


def test_the_route_job_also_decides_for_orch_edge_and_never_fails():
    route = _job(CI, "route")
    assert "python3 scripts/edge_route.py" in route and "scripts/edge_route.py\n" in route  # in the sparse checkout
    assert "steps.e.outputs.edge || '[\"ubuntu-latest\"]'" in route and "steps.e.outputs.edge_where || 'github'" in route
    assert "vars.EDGE_RUNNER }}" in route and "vars.EDGE_RUNNER_WHEN_BUSY" in route
    step = route[route.index("- id: e"):]
    assert "continue-on-error: true" in step
    cond = re.search(r"STATUS_TOKEN: \$\{\{ (.*) \}\}", step).group(1)
    assert "github.event_name != 'pull_request'" in cond and "github.base_ref == 'main'" in cond
    assert "head.repo.full_name == github.repository" in cond and cond.endswith("|| ''")


@pytest.mark.parametrize("job,inp", [("clock", "runs_on"), ("relay", "runs_on"), ("publish", "runs_on"),
                                     ("e2e-smoke", "runs_on"), ("addons", "linux_runs_on")])
def test_ci_passes_the_route_to_every_linux_job_and_runs_all_of_them_on_orch_edge(job, inp):
    body = _job(CI, job)
    assert f"{inp}: ${{{{ needs.route.outputs.edge || '[\"ubuntu-latest\"]' }}}}" in body
    assert re.search(r"^    needs: \[changes, route\]$", body, re.MULTILINE)
    # a failed route job never skips them (they go to GitHub's machines), and on orch edge they run after each merge
    assert "if: ${{ !cancelled() && needs.changes.result == 'success' && (" in body and ON_EDGE in body


@pytest.mark.parametrize("file,job", [("clock.yml", "suites"), ("relay.yml", "test"), ("relay.yml", "browser-page"), ("publish.yml", "test"),
                                      ("e2e-smoke.yml", "smoke"), ("addons.yml", "services")])
def test_each_linux_job_runs_one_leg_per_machine_with_a_throwaway_home(file, job):
    text = (WF / file).read_text()
    body = _job(text, job)
    assert re.search(r"machine: \$\{\{ fromJSON\(inputs\.(linux_)?runs_on\) \}\}", body)
    assert "runs-on: ${{ matrix.machine" in body
    assert body.index("uses: actions/checkout@v4") < body.index("uses: ./.github/actions/edge-job-home")
    assert "default: '[\"ubuntu-latest\"]'" in text


def test_no_linux_job_needs_sudo_on_orch_edge():
    clock = _job((WF / "clock.yml").read_text(), "suites")
    assert "uses: ./.github/actions/apt-install" in clock and "packages: faketime" in clock
    # the action calls sudo only for a package that is not there (orch edge has faketime from setup.sh)
    apt = (WF.parent / "actions" / "apt-install" / "action.yml").read_text()
    assert apt.index('dpkg -s "$p"') < apt.index("[ -z \"$missing\" ] && {") < apt.index("sudo apt-get")


def test_apt_install_retries_and_says_what_to_do():
    # ORCH-3639: one Ubuntu mirror hiccup failed a whole clock run; three tries with an update before each
    apt = (WF.parent / "actions" / "apt-install" / "action.yml").read_text()
    assert "for try in 1 2 3; do" in apt and "sudo apt-get update -qq && sudo apt-get install" in apt
    assert "::error::" in apt and "Re-run the job" in apt
    for wf in WF.glob("*.yml"):
        for line in wf.read_text().splitlines():
            assert "apt-get install" not in line, f"{wf.name}: use ./.github/actions/apt-install (it retries)"
    services = _job((WF / "addons.yml").read_text(), "services")
    # sudo only in GitHub's branch: after "self-hosted ] ||" or between "else" and "fi" of a self-hosted check
    services = re.sub(r'if \[ "\$RUNNER_ENVIRONMENT" = self-hosted \]; then(.*?)\n\s*else\n.*?\n\s*fi\n', r"\1\n",
                      services, flags=re.DOTALL)
    for line in services.splitlines():
        if "sudo " in line and not line.strip().startswith("#"):
            assert '[ "$RUNNER_ENVIRONMENT" = self-hosted ] ||' in line, line


def test_binaries_and_pictures_of_the_two_machines_never_share_a_name():
    for f in ("relay.yml", "publish.yml"):
        assert "linux-${{ runner.arch == 'ARM64' && 'aarch64' || 'x86_64' }}" in (WF / f).read_text()
    assert "services-tab-shots${{ matrix.machine != 'ubuntu-latest' && '-orch-edge' || '' }}" in (WF / "addons.yml").read_text()


def test_the_job_home_keeps_temp_files_off_the_memory_disk_and_caps_workers():
    home = (ROOT / ".github" / "actions" / "edge-job-home" / "action.yml").read_text()
    assert "if: runner.environment == 'self-hosted'" in home
    # test workers and build jobs follow the runner count setup.sh writes: cores / (runners + 1), 2 to 4
    assert "n=$(cat /usr/local/orch-edge-runner/count 2>/dev/null || echo 1)" in home
    assert 'w=$(( $(nproc) / (n + 1) )); [ "$w" -lt 2 ] && w=2; [ "$w" -gt 4 ] && w=4' in home
    for line in ("TMPDIR=$RUNNER_TEMP/tmp", "ORCH_HOME_STRICT=1", "PYTEST_XDIST_AUTO_NUM_WORKERS=$w", "CARGO_BUILD_JOBS=$w",
                 "CARGO_HOME=$cache/cargo", "RUSTUP_HOME=$cache/rustup", "UV_PYTHON_PREFERENCE=only-managed", "NO_FAKE_STAT=1"):
        assert line in home, line
    # every download cache inside the throwaway home: no job leaves a program for the next one (ORCH-1233 L2)
    assert 'cache="$h/.cache"' in home and "ci-cache" not in home and "real_home" not in home


@pytest.mark.parametrize("gb,workers", [(4, "2"), (8, "4")])
def test_a_small_machine_gets_two_test_workers_even_with_one_runner(tmp_path, gb, workers):
    """ORCH-6860: one runner on 8 cores would start 4 workers, more than a 4 GB machine holds."""
    home = (ROOT / ".github" / "actions" / "edge-job-home" / "action.yml").read_text()
    part = home[home.index("n=$(cat /usr/local/orch-edge-runner/count"):home.index('echo "PYTEST_XDIST_AUTO_NUM_WORKERS')]
    mem = tmp_path / "meminfo"
    mem.write_text(f"MemTotal:       {gb * 1000 * 1000} kB\n")
    script = "set -eu\nnproc() { echo 8; }\n" + part.replace("/proc/meminfo", str(mem)).replace(
        "/usr/local/orch-edge-runner/count", str(tmp_path / "count")) + 'echo "$w"\n'
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=False)
    assert r.returncode == 0 and r.stdout.strip() == workers, r.stderr


@pytest.mark.parametrize("n,kb,out", [(1, 4016128, "1362M 1024M"), (1, 8100000, "4838M 1536M"), (3, 4016128, None)])
def test_a_4_gb_machine_holds_one_runner_and_not_three(tmp_path, n, kb, out):
    """ORCH-6860: orch edge was shrunk to 4 GB; one runner was refused too (its job services took 1.5 GB)."""
    setup = (RUNNER / "setup.sh").read_text()
    part = setup[setup.index("MEM_MB=$(awk"):setup.index("# a running job is never killed")]
    mem = tmp_path / "meminfo"
    mem.write_text(f"MemTotal:        {kb} kB\n")
    script = f'set -euo pipefail\nN={n}\n' + part.replace("/proc/meminfo", str(mem)) + 'echo "$RUN_MAX $USER_MAX"\n'
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=False)
    if out is None:
        assert r.returncode == 1 and "use a lower ORCH_RUNNER_COUNT" in r.stderr
    else:
        assert r.returncode == 0 and r.stdout.strip() == out, r.stderr


def test_no_workflow_names_the_edge_runner_itself():
    for f in WF.glob("*.yml"):
        for line in f.read_text().splitlines():
            if line.strip().startswith("runs-on:"):
                assert "orch-edge" not in line and "self-hosted" not in line, (f.name, line)


# --- the job hooks ------------------------------------------------------------------------------------------------


def _hook(tmp_path, event, ref, pr, repo):
    ev = tmp_path / "event.json"
    ev.write_text(json.dumps({"pull_request": pr} if pr else {}))
    env = {"PATH": os.environ.get("PATH", ""), "ORCH_RUNNER_REPO": REPO, "GITHUB_REPOSITORY": repo,
           "GITHUB_EVENT_NAME": event, "GITHUB_REF": ref, "GITHUB_EVENT_PATH": str(ev)}
    return subprocess.run(["bash", str(RUNNER / "job-started.sh")], env=env, capture_output=True, text=True, timeout=30, check=False)


def _pr(base, head, ref="topic"):
    return {"base": {"ref": base}, "head": {"ref": ref, "repo": {"full_name": head}}}


@pytest.mark.skipif(not Path("/usr/bin/python3").exists(), reason="the hook uses the system python3")
@pytest.mark.parametrize(
    "event,ref,pr,repo,ok",
    [
        ("push", "refs/heads/develop", None, REPO, True),
        ("schedule", "refs/heads/develop", None, REPO, True),
        ("workflow_dispatch", "refs/heads/develop", None, REPO, True),
        ("pull_request", "refs/pull/1/merge", _pr("main", REPO), REPO, True),
        ("pull_request", "refs/pull/1/merge", _pr("main", "someone/orch"), REPO, False),
        ("pull_request", "refs/pull/1/merge", _pr("develop", REPO), REPO, False),
        ("pull_request", "refs/pull/1/merge", _pr("develop", REPO, "orch-queue/group"), REPO, True),
        ("pull_request", "refs/pull/1/merge", _pr("develop", "someone/orch", "orch-queue/group"), REPO, False),
        ("push", "refs/heads/feat/x", None, REPO, False),
        ("push", "refs/heads/develop", None, "someone/orch", False),
        ("pull_request_target", "refs/heads/develop", None, REPO, False),
    ],
)
def test_the_job_hook_refuses_what_must_never_run_on_orch_edge(tmp_path, event, ref, pr, repo, ok):
    r = _hook(tmp_path, event, ref, pr, repo)
    assert (r.returncode == 0) is ok, r.stdout + r.stderr
    if not ok:
        assert "refused" in r.stderr


def test_installed_hook_reads_the_repository_from_its_root_owned_file_only():
    text = (RUNNER / "job-started.sh").read_text()
    assert 'if [ -f "$HERE/repo" ]; then REPO=$(cat "$HERE/repo"); else REPO=${ORCH_RUNNER_REPO:-}; fi' in text
    assert "PATH=/usr/bin:/bin:/usr/sbin:/sbin; export PATH; unset BASH_ENV ENV CDPATH" in text
    assert 'kill -9 "$worker"' in text  # a refused job is stopped, not only failed
    # only the root-owned installed copy stops the job (no job can make a root-owned file)
    assert "-user 0" in text[text.index("refuse() {") : text.index('kill -9 "$worker"')]


@pytest.mark.skipif(not Path("/usr/bin/python3").exists(), reason="the hook uses the system python3")
def test_a_refused_job_run_from_the_repository_never_stops_its_runner_worker(tmp_path):
    """On GitHub's machines these tests run inside a real Runner.Worker: a refused hook killed the CI job itself."""
    ev = tmp_path / "event.json"
    ev.write_text("{}")
    env = {"PATH": os.environ.get("PATH", ""), "ORCH_RUNNER_REPO": REPO, "GITHUB_REPOSITORY": REPO,
           "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/feat/x", "GITHUB_EVENT_PATH": str(ev)}
    hook = str(RUNNER / "job-started.sh")
    # a parent process whose command line names Runner.Worker, like the runner's own worker
    r = subprocess.run(["bash", "-c", 'exec -a Runner.Worker bash -c "bash \\"$0\\"; echo worker-alive"', hook],
                       env=env, capture_output=True, text=True, timeout=30, check=False)
    assert "refused" in r.stderr and "worker-alive" in r.stdout, (r.stdout, r.stderr)


@pytest.mark.parametrize("name", ["job-started.sh", "job-completed.sh"])
def test_functions_from_the_job_s_environment_never_replace_a_command_in_the_hooks(tmp_path, name):
    """A job sets its own environment; bash loads exported functions from it (Codex review of the Mac hooks)."""
    flag = tmp_path / "hijacked"
    ev = tmp_path / "event.json"
    ev.write_text("{}")
    env = {"PATH": os.environ.get("PATH", ""), "ORCH_RUNNER_REPO": REPO, "GITHUB_REPOSITORY": REPO,
           "GITHUB_EVENT_NAME": "push", "GITHUB_REF": "refs/heads/feat/x", "GITHUB_EVENT_PATH": str(ev)}
    for cmd in ("find", "ps", "kill", "id", "cat", "dirname", "tr", "getent"):
        env[f"BASH_FUNC_{cmd}%%"] = f"() {{ echo x >> {flag}; }}"
    env["SHELLOPTS"] = "privileged"  # would make the first start look like the clean one if the hook trusted $-
    r = subprocess.run(["bash", str(RUNNER / name)], env=env, capture_output=True, text=True, timeout=30, check=False)
    assert not flag.exists(), (r.stdout, r.stderr)
    assert ("refused" if name == "job-started.sh" else "did nothing") in r.stderr


def test_the_clean_up_hook_never_acts_as_a_person(tmp_path):
    r = subprocess.run(["bash", str(RUNNER / "job-completed.sh")], env={"PATH": os.environ.get("PATH", "")},
                       capture_output=True, text=True, timeout=30, check=False)
    assert r.returncode == 0 and "did nothing" in r.stderr


def test_setup_refuses_anything_but_root_on_the_arm64_debian_test_server():
    text = (RUNNER / "setup.sh").read_text()
    assert '[ "$(id -u)" = 0 ]' in text and "aarch64" in text and "/etc/debian_version" in text
    assert "sha256sum -c" in text and "--labels orch-edge" in text and "--disableupdate" in text
    unit = text[text.index("[Service]"):text.index('cat > "$LOOP.new"')]
    assert '--work "$B/job$S/_work"' in text  # inside the fresh runner folder, never inside the runner's home
    for line in ("User=$U", "UMask=0022", "MemoryMax=$RUN_MAX", "Slice=orch-edge-runners.slice", "ACTIONS_RUNNER_HOOK_JOB_STARTED=$HOOKS/job-started.sh",
                 "ACTIONS_RUNNER_HOOK_JOB_COMPLETED=$HOOKS/job-completed.sh", "ExecStart=$B/job$S/run.sh --once",
                 "Restart=no", "KillMode=control-group", "Environment=PATH=$B/bin:"):
        assert line in unit, line
    assert "[Install]" not in unit  # only the loop starts the runner
    assert "TOKEN" not in text.split("unset TOKEN")[1]  # the token is never kept or printed after registering


# --- the Mac's security review ORCH-1233, the same fixes here ------------------------------------------------------


def test_the_runner_finds_a_clean_bash_first_so_no_job_setting_runs_before_the_hook():
    """M1: plain bash reads BASH_ENV, SHELLOPTS and exported functions of the job before the hook's first line."""
    wrapper = (RUNNER / "bash").read_text()
    assert wrapper.startswith("#!/bin/bash -p\n")
    assert 'exec /usr/bin/env -i "${pass[@]}" /bin/bash -p "$last"' in wrapper
    assert '"$here/job-started.sh"|"$here/job-completed.sh")' in wrapper and 'exec /bin/bash "$@"' in wrapper
    setup = (RUNNER / "setup.sh").read_text()
    assert 'install -m 0755 -o root -g root "$SRC/bash" "$B/bin/bash"' in setup
    for hook in ("job-started.sh", "job-completed.sh"):
        assert (RUNNER / hook).read_text().startswith("#!/bin/bash"), hook


def test_a_job_s_bash_env_never_runs_through_the_wrapper(tmp_path):
    b = tmp_path / "bin"
    b.mkdir()
    (b / "bash").write_text((RUNNER / "bash").read_text())
    (b / "bash").chmod(0o755)
    (tmp_path / "job-started.sh").write_text('echo "hook ran with BASH_ENV=${BASH_ENV-unset}"\n')
    flag = tmp_path / "hijacked"
    (tmp_path / "evil.sh").write_text(f"echo x >> {flag}\n")
    env = {"PATH": os.environ.get("PATH", ""), "BASH_ENV": str(tmp_path / "evil.sh"), "GITHUB_EVENT_NAME": "push"}
    r = subprocess.run([str(b / "bash"), "--noprofile", "--norc", "-e", "-o", "pipefail", str(tmp_path / "job-started.sh")],
                       env=env, capture_output=True, text=True, timeout=30, check=False)
    assert "hook ran with BASH_ENV=unset" in r.stdout and not flag.exists(), (r.stdout, r.stderr)


def test_a_fresh_runner_folder_and_home_before_every_job_from_a_root_owned_copy():
    """M2: a persistent runner folder the job can write would carry a job's changes into the next job."""
    loop = (RUNNER / "runner-loop.sh").read_text()
    assert '[ "$(id -u)" = 0 ]' in loop and "B=/usr/local/orch-edge-runner" in loop
    order = [loop.index(x) for x in ('pkill -KILL -u "$U"', 'gone "$J"', 'cp -a "$B/template" "$J"', '"$C/$f"',
                                       'mv "$H" "$old"', 'install -d -o "$U" -g "$U" -m 0700 "$H"', "orch_ci_files | while",
                                       'systemctl start "user@$uid.service"')]
    assert order == sorted(order)
    rounds = loop[loop.index('log "started"'):]
    assert rounds.index("network_closed") < rounds.index("fresh") < rounds.index('systemctl start "$SVC"')
    assert "MAX=$((4 * 3600))" in loop and "round longer than" in loop
    assert "JOB_MAX=$((60 * 60))" in loop and "job longer than" in loop  # counted from the job's worker
    # every file of orch-ci on every writable filesystem, no depth limit; a file left fails the round (outside review)
    assert "findmnt -rn -t ext4,xfs,btrfs,tmpfs" in loop and "-maxdepth" not in loop and "files of $U are still there" in loop
    assert "flock -n 9" in loop and 'exec 9>"/run/orch-edge-runner-loop$SFX.lock"' in loop  # one clean-up per runner at a time
    setup = (RUNNER / "setup.sh").read_text()
    assert 'chown -R root:root "$B/template.new"; chmod -R go-w "$B/template.new"' in setup
    assert 'install -d -o root -g root -m 0700 "$B/creds$S.new"' in setup
    assert "rm -rf /srv/orch-ci" in setup  # the old job-writable work folder of an earlier install
    assert "ci-cache" not in setup
    assert setup.index("\nstop_all\n") < setup.index("== 1/6 packages")


def test_the_runner_user_never_reaches_the_private_or_the_local_network():
    rule = (RUNNER / "nft-orch-ci.nft").read_text()
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "169.254.0.0/16", "fc00::/7", "fe80::/10"):
        assert net in rule, net
    assert rule.count('meta skuid "orch-ci"') == 2 and "127." not in rule.split("table inet orch_ci_runner {")[1]
    loop = (RUNNER / "runner-loop.sh").read_text()
    assert 'nft -f "$B/nft-orch-ci.nft"' in loop and "the runner stays off" in loop
    assert "nftables" in (RUNNER / "setup.sh").read_text()


def test_several_runners_side_by_side_each_with_its_own_user_folders_sign_up_and_units():
    """Manager 22 Nov: one runner made a develop run take 40+ minutes (12 jobs one after another)."""
    loop = (RUNNER / "runner-loop.sh").read_text()
    assert "case $K in ([1-9]) ;;" in loop and "instance must be 1 to 9" in loop
    assert 'if [ "$K" = 1 ]; then SFX=""; U=orch-ci; else SFX="-$K"; U=orch-ci-$K; fi' in loop
    assert "J=$B/job$SFX; C=$B/creds$SFX; H=/home/$U" in loop and "SVC=orch-edge-runner$SFX.service" in loop
    assert "old=/home/.$U-old" in loop
    # both rules (IPv4, IPv6) must name this runner's user; nft lists users by number
    assert "grep -cw \"$(id -u \"$U\")\")\" -ge 2" in loop
    setup = (RUNNER / "setup.sh").read_text()
    assert 'N=${ORCH_RUNNER_COUNT:-$(cat "$B/count" 2>/dev/null || echo 3)}' in setup
    # the runners together never take more memory than the machine minus 1.5 GB for the test services
    assert "POOL_MB=$(( MEM_MB - 1536 - USER_MB ))" in setup and "less than 1 GB of memory" in setup
    # one shared pool, not an even split: one relay build (rustc 1.6 GB) may use most of it (measured run, ORCH-1126)
    assert 'MemoryMax=%s\\n\' "$POOL_MAX" > /etc/systemd/system/orch-edge-runners.slice.new' in setup
    assert setup.index("orch-edge-runners.slice.new /etc/systemd/system/orch-edge-runners.slice") < setup.index("systemctl daemon-reload")
    assert "RUN_MAX=$POOL_MB; [ \"$RUN_MAX\" -gt 5120 ] && RUN_MAX=5120" in setup
    assert "rm -f /etc/systemd/system/orch-edge-runners.slice" in (RUNNER / "uninstall.sh").read_text()
    assert "ExecStart=$B/runner-loop.sh $k" in setup and '"$USER_MAX" > "/etc/systemd/system/user-' in setup
    # one sudoers file with one line per user, checked by visudo; one token signs up every runner without a sign-up
    assert '>> "$SUDO.new"' in setup and 'visudo -cqf "$SUDO.new"' in setup
    assert '--name "$NAME$S"' in setup and "for k in $todo; do" in setup
    # registering more runners never re-checks a running one (its loop holds the lock): it would stop setup half way
    reg = setup[setup.index('if [ "${1:-}" = register ]'):setup.index("exit 0\nfi")]
    assert reg.index('systemctl is-active --quiet "orch-edge-runner-loop$S.service" && continue') < reg.index('"$B/runner-loop.sh" --check "$k"')
    assert "for k in $(seq $((N + 1)) 9); do" in setup  # a lower count turns the runners above it off
    above = setup[setup.index("for k in $(seq $((N + 1)) 9); do"):]
    assert 'pkill -KILL -u "$U"' in above and 'loginctl disable-linger "$U"' in above  # and stops their users
    for hook, line in (("job-started.sh", "(orch-ci|orch-ci-[2-9]) runner_user=1;;"),
                       ("job-completed.sh", "(orch-ci-[2-9]) JOB=job-$(id -un | cut -d- -f3);;")):
        assert line in (RUNNER / hook).read_text(), hook
    assert 'RBIN=$(cd "$HERE/$JOB/bin"' in (RUNNER / "job-completed.sh").read_text()
    un = (RUNNER / "uninstall.sh").read_text()
    assert "orch-edge-runner-loop-$k.service" in un and "orch-ci-9; do" in un


@pytest.mark.parametrize("n,users", [(1, '"orch-ci"'), (3, '"orch-ci", "orch-ci-2", "orch-ci-3"')])
def test_setup_writes_every_runner_user_into_the_network_rule(tmp_path, n, users):
    setup = (RUNNER / "setup.sh").read_text()
    helpers = setup[setup.index("user_of() {"):setup.index("stop_all() {")]
    block = setup[setup.index("# the network rule names every runner user"):setup.index('printf \'%s\\n\' "$N" > "$B/count.new"')]
    block = block.replace("chown root:root", "true")  # not root here
    script = f'set -eu\nB="{tmp_path}"; SRC="{RUNNER}"; N={n}\n{helpers}\n{block}\n'
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=False)
    assert r.returncode == 0, r.stderr
    rule = (tmp_path / "nft-orch-ci.nft").read_text()
    assert rule.count(f"meta skuid {{ {users} }}") == 2 and 'skuid "orch-ci"' not in rule


def test_uninstall_is_the_off_switch():
    text = (RUNNER / "uninstall.sh").read_text()
    for line in ("disable --now orch-edge-runner-loop.service", "nft delete table inet orch_ci_runner",
                 "rm -rf /usr/local/orch-edge-runner"):
        assert line in text, line


def test_after_each_job_the_user_manager_restarts_and_only_that_command_is_allowed():
    hook = (RUNNER / "job-completed.sh").read_text()
    assert 'sudo -n /usr/bin/systemctl restart "user@$ME.service"' in hook
    for d in (".config/systemd", ".config/environment.d", ".local/share/systemd"):
        assert f"$REAL_HOME/{d}" in hook
    setup = (RUNNER / "setup.sh").read_text()
    assert "NOPASSWD: /usr/bin/systemctl restart user@%s.service" in setup and "visudo -cqf" in setup


def test_a_runner_that_did_not_come_clean_refuses_the_next_job():
    hook = (RUNNER / "job-started.sh").read_text()
    assert "is left from an earlier job" in hook and "user services left from an earlier job" in hook
    done = (RUNNER / "job-completed.sh").read_text()
    first_restart = done.index('sudo -n /usr/bin/systemctl restart')
    assert done.index("rm_user_dirs   # before EVERY restart") < first_restart
    assert done.rstrip().endswith("exit 0\nfi") and done.count("rm_user_dirs\n") >= 2


def test_scripts_parse():
    for f in RUNNER.glob("*.sh"):
        subprocess.run(["bash", "-n", str(f)], check=True)


def test_the_full_e2e_run_takes_the_same_route_and_finds_its_browser_libraries_on_orch_edge():
    wf = (RUNNER.parents[1] / ".github" / "workflows" / "e2e.yml").read_text()
    # its own route job with the same script; the e2e job runs where it says, with the throwaway home on orch edge
    assert "run: python3 scripts/edge_route.py" in wf and "EDGE_RUNNER: ${{ vars.EDGE_RUNNER }}" in wf
    assert "runs-on: ${{ fromJSON(needs.route.outputs.machine || '[\"ubuntu-latest\"]')[0] }}" in wf
    # a failed route falls back, never skips; only the phone walk by name (MSG-PHONE, ORCH-2530) is another job
    assert "if: ${{ !cancelled() && inputs.scenario != 'MSG-PHONE' }}" in wf.split("  e2e:")[1] and "uses: ./.github/actions/edge-job-home" in wf
    # never on a pull request: the route step may read the runner list
    assert "pull_request" not in wf.split("jobs:")[0]
    # no sudo on orch edge: no --with-deps there; setup.sh installs the libraries of the very version e2e.yml pins
    assert 'playwright install $([ "$RUNNER_ENVIRONMENT" = self-hosted ] || echo --with-deps) chromium' in wf
    setup = (RUNNER / "setup.sh").read_text()
    ver = setup.split("PW_E2E_VER=")[1].split()[0]
    assert f"npm install -g playwright@{ver}" in wf
    assert 'npx -y "playwright@$PW_E2E_VER" install-deps chromium' in setup


def test_a_reinstall_never_kills_a_running_job():
    setup = (RUNNER / "setup.sh").read_text()
    setup = setup[setup.index("usage: sudo bash $0 [register]"):]  # the install; register has its own look
    guard = setup.index("pgrep -x Runner.Worker")  # the process name: -f would also match a shell whose command names it
    install = setup.index("\n# nothing of the runners runs while setup changes them")
    assert guard < install and 'ORCH_SETUP_FORCE:-}" != 1' in setup[:guard + 200]


REGISTER_FAKE = """#!/bin/bash
name=${0##*/}
echo "$name $*" >> "$LOG"
case $name in
  id) [ "$2" = orch-ci ] || [ "$2" = orch-ci-2 ] || exit 1; echo 1001;;
  pgrep) [ "$1" = -x ] && [ -n "${JOB_RUNS-}" ] && exit 0; [ "$1" = -u ] && [ -n "${LEFTOVER-}" ] && exit 0; exit 1;;
  systemctl) [ "$1" = is-active ] && exit 1; exit 0;;
  sudo) shift 3; "$@";;
  install) if [ "$1" = -d ]; then mkdir -p "${@: -1}"; else cp "${@: -2:1}" "${@: -1}"; fi;;
esac
exit 0
"""


@pytest.mark.skipif(os.name == "nt", reason="a script for the Linux test server")
@pytest.mark.parametrize("case", ["ok", "job runs", "leftover", "sign-up fails"])
def test_register_hands_the_token_over_only_when_no_job_runs(tmp_path, case):
    """ORCH-5170: config.sh takes the token as an argument, which any program on the machine can read. Runs the real
    register part with a temporary folder and fake system commands; runner 1 has a sign-up, runner 2 has none."""
    setup = (RUNNER / "setup.sh").read_text()
    top = setup[setup.index("user_of() {"):setup.index('if [ "${1:-}" = register ]')]
    part = setup[setup.index('if [ "${1:-}" = register ]'):setup.index('[ -z "${1:-}" ] || { echo "usage')]
    base, fakes, log = tmp_path / "runner", tmp_path / "fakes", tmp_path / "log"
    (base / "template").mkdir(parents=True)
    (base / "creds").mkdir()
    fakes.mkdir()
    (base / "creds" / ".runner").write_text("{}")
    (base / "count").write_text("2")
    end = "exit 1" if case == "sign-up fails" else "touch .runner"
    for f, text in ((base / "template" / "config.sh", f'#!/bin/bash\necho "config.sh $*" >> "$LOG"\n{end}\n'),
                    (base / "runner-loop.sh", '#!/bin/bash\necho "loop $*" >> "$LOG"\n')):
        f.write_text(text)
        f.chmod(0o755)
    for name in ("id", "pgrep", "pkill", "systemctl", "sudo", "install", "chown", "sleep"):
        (fakes / name).write_text(REGISTER_FAKE)
        (fakes / name).chmod(0o755)
    part = part.replace("/usr/local/orch-edge-runner", str(base))
    assert "/usr/" not in part and "/etc/" not in part  # nothing outside the temporary folder
    env = {"PATH": f"{fakes}:/usr/bin:/bin", "LOG": str(log)}
    env |= {"job runs": {"JOB_RUNS": "1"}, "leftover": {"LEFTOVER": "1"}}.get(case, {})
    script = f"set -euo pipefail\nB='{base}'; NAME=edge; REPO_URL=https://github.com/o/r\n{top}{part}"
    r = subprocess.run(["/bin/bash", "-c", script, "setup.sh", "register"], input="TOK\n", env=env,
                       capture_output=True, text=True, timeout=60)
    did = log.read_text().splitlines()
    handed = [i for i, ln in enumerate(did) if ln.startswith("config.sh") and "--token TOK" in ln]
    stops = [i for i, ln in enumerate(did) if ln.startswith("systemctl stop orch-edge-runner-loop.service")]
    restart = "systemctl start orch-edge-runner-loop.service"
    if case == "job runs":
        assert r.returncode == 1 and "A CI job is running" in r.stderr and not handed and not stops
        return
    assert stops and "pkill -KILL -u orch-ci" in did
    if case == "leftover":
        assert r.returncode == 1 and not handed and did[-1] == restart
    elif case == "sign-up fails":
        assert r.returncode != 0 and len(handed) == 1 and did[-1] == restart  # runner 1 works again
    else:
        assert r.returncode == 0, r.stderr
        assert len(handed) == 1
        assert max(stops[0], did.index("pkill -KILL -u orch-ci"), did.index("pkill -KILL -u orch-ci-2")) < handed[0]
        for loop in ("orch-edge-runner-loop.service", "orch-edge-runner-loop-2.service"):
            assert did.index(f"systemctl enable --now {loop}") > handed[0]
        assert "TOK" not in r.stdout + r.stderr


def test_the_release_keepers_test_runs_always_run_on_github_machines():
    # manager 22 Nov: a release test run on orch edge failed and blocked release 42; named here on purpose
    for setting in ("orch-edge", "orch-edge-long", "orch-edge-manual"):
        for event in ("workflow_dispatch", "push", "schedule"):
            use, why = _route([_runner()], EVENT=event, REF="refs/heads/release-test/42-060e1b85", EDGE_RUNNER=setting)
            assert use is False and "release keeper" in why, (setting, event)
    # a manual run on another branch still goes there
    assert _route([_runner()], EVENT="workflow_dispatch", REF="refs/heads/develop", EDGE_RUNNER="orch-edge-long")[0] is True


def test_clock_jobs_get_twice_the_time_on_orch_edge():
    wf = (ROOT / ".github" / "workflows" / "clock.yml").read_text()
    assert "timeout-minutes: ${{ matrix.machine == 'ubuntu-latest' && 22 || 24 }}" in wf
    # the workspace part has 11 minutes on GitHub's machines (ORCH-2427: 4.5-7.2 of 8, one timeout at 8.2), and the
    # add-on suites too (ORCH-4628: 5.4-7.5 of 8, one timeout at 96% of the dashboard suite)
    assert "timeout-minutes: ${{ matrix.machine == 'ubuntu-latest' && 8 || 16 }}" not in wf
    # ORCH-6922: a slow GitHub machine ran every add-on suite 2-2.5x longer (about 13 minutes), so that step has 16
    assert wf.count("timeout-minutes: ${{ matrix.machine == 'ubuntu-latest' && 11 || 16 }}") == 1
    step = wf.split("- name: Add-on suites", 1)[1].split("- name:", 1)[0]
    assert "\n        timeout-minutes: 16\n" in step
    assert "timeout-minutes: 8\n" not in wf and "timeout-minutes: 12\n" not in wf


def test_the_runner_has_a_git_as_current_as_github_s_and_a_job_refuses_an_older_one():
    # Debian 13's git 2.47 ignores merge.renames=false in `git merge-tree`: the sync add-on's case-clash test got a
    # rename conflict on orch edge only (ORCH-1932, queue group #3338). setup.sh builds the pinned release.
    setup = (RUNNER / "setup.sh").read_text()
    ver = re.search(r"^GIT_VER=(\d+\.\d+\.\d+); GIT_SHA=([0-9a-f]{64})$", setup, re.M)
    assert ver, "setup.sh pins git with its checksum"
    assert 'sha256sum -c --quiet -' in setup and "pub/software/scm/git/git-$GIT_VER.tar.xz" in setup
    assert 'DESTDIR="$GT/root" install' in setup  # a failed build never replaces the working copy
    assert 'ln -sfn "$f" "/usr/local/bin/${f##*/}"' in setup
    assert "Environment=PATH=$B/bin:/usr/local/bin:/usr/bin:/bin" in setup  # /usr/local/bin before Debian's git
    home = (ROOT / ".github" / "actions" / "edge-job-home" / "action.yml").read_text()
    assert f"want={ver.group(1)}\n" in home and "sort -V" in home and "exit 1" in home
    assert "rm -rf /opt/orch-edge-git" in (RUNNER / "uninstall.sh").read_text()


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("have, ok", [("2.47.3", False), ("2.56.0", False), ("2.56.1", True), ("2.60.0", True)])
def test_the_job_home_git_check(tmp_path, have, ok):
    home = (ROOT / ".github" / "actions" / "edge-job-home" / "action.yml").read_text()
    check = home[home.index("        want="):home.index("        # The runner user's")]
    fake = tmp_path / "git"
    fake.write_text(f"#!/bin/sh\necho 'git version {have}'\n")
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    r = subprocess.run(["bash", "-c", "set -eu\n" + textwrap.dedent(check)], env=env, capture_output=True, text=True)
    assert (r.returncode == 0) is ok, r.stdout + r.stderr


def test_loop_counts_only_rounds_without_a_job_as_failed():
    """A short job is a good round: only a runner that ended fast without a job backs off (ORCH-1932)."""
    text = (ROOT / "scripts" / "edge-runner" / "runner-loop.sh").read_text()
    assert '[ -z "$job0" ] && [ $(( $(date +%s) - t0 )) -lt 60 ]' in text


def test_every_job_sets_up_uv_through_the_action_that_tries_again():
    # setup-uv asks GitHub for its newest release; on our runners' shared line that call timed out once and failed
    # contracts/validate on the first try (run 46705428059, ORCH-2729). The repo's own action tries three times.
    for wf in sorted(WF.glob("*.yml")):
        assert "uses: astral-sh/setup-uv" not in wf.read_text(), wf.name
    assert "uses: astral-sh/setup-uv@" in (ROOT / ".github" / "actions" / "setup-uv" / "action.yml").read_text()


def test_a_refused_runner_count_stops_no_runner(tmp_path):
    """ORCH-5142: setup stopped every runner and only then found that the count leaves each runner too little
    memory: it ended with "use a lower ORCH_RUNNER_COUNT" and all runners off until someone ran it again."""
    setup = (RUNNER / "setup.sh").read_text()
    part = setup[setup.index('[ -z "${1:-}" ] || { echo "usage'):setup.index('echo "== 1/6 packages"')]
    assert "\nstop_all\n" in part and "use a lower ORCH_RUNNER_COUNT" in part
    mem = tmp_path / "meminfo"
    mem.write_text("MemTotal:        5000000 kB\n")  # about 5 GB: nine runners get far less than 1 GB each
    script = ("set -euo pipefail\nN=9\nstop_all() { echo STOPPED; }\npgrep() { return 1; }\n"
              + "no_online_discard() { :; }\njournal_warning() { :; }\n"  # ORCH-4957 disk steps
              + part.replace("/proc/meminfo", str(mem)) + "\necho WENT-ON\n")
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=False)
    assert r.returncode == 1 and "use a lower ORCH_RUNNER_COUNT" in r.stderr
    assert "STOPPED" not in r.stdout and "WENT-ON" not in r.stdout
    ok = subprocess.run(["bash", "-c", script.replace("N=9", "N=1")], capture_output=True, text=True, timeout=30, check=False)
    assert ok.returncode == 0 and ok.stdout.split() == ["STOPPED", "WENT-ON"], ok.stderr


# --- the root disk without online discard (ORCH-4957) --------------------------------------------------------------

FSTAB = ("# /etc/fstab: static file system information\n"
         "PARTUUID=1234 / ext4 rw,discard,errors=remount-ro,x-systemd.growfs 0 1\n"
         "PARTUUID=5678 /boot/efi vfat defaults,discard 0 0\n")


def _disk(tmp_path, call, mounted="rw,relatime,discard", journal="1024M", remount_fails=False):
    """Run one of setup.sh's or uninstall.sh's disk functions against a copy of fstab, with stand-ins for the tools."""
    setup, uninstall = (RUNNER / "setup.sh").read_text(), (RUNNER / "uninstall.sh").read_text()
    funcs = "".join(re.search(rf"^{name}\(\) \{{.*?^\}}\n", text, re.M | re.S).group(0) for name, text in
                    (("no_online_discard", setup), ("journal_warning", setup), ("restore_fstab", uninstall)))
    opts, log = tmp_path / "mounted", tmp_path / "log"
    opts.write_text(mounted + "\n")
    stubs = textwrap.dedent(f"""
        set -euo pipefail
        FSTAB='{tmp_path / "fstab"}'; FSTAB_COPY='{tmp_path / "fstab.copy"}'
        findmnt() {{ case "$2" in OPTIONS) cat '{opts}';; SOURCE) echo /dev/vda1;; esac; }}
        mount() {{ echo "mount $*" >> '{log}'; {"return 32" if remount_fails else ":"}
                   case "$2" in *nodiscard) echo rw,relatime > '{opts}';; *) echo rw,relatime,discard > '{opts}';; esac; }}
        systemctl() {{ echo "systemctl $*" >> '{log}'; }}
        dumpe2fs() {{ printf 'Filesystem state: clean\\nTotal journal size:       {journal}\\n'; }}
    """)
    done = subprocess.run(["bash", "-c", stubs + funcs + call], capture_output=True, text=True, check=True)
    return done.stdout + done.stderr, opts.read_text().strip(), (log.read_text() if log.exists() else "")


def test_setup_turns_online_discard_off_and_uninstall_puts_the_copy_back(tmp_path):
    fstab = tmp_path / "fstab"
    fstab.write_text(FSTAB)
    out, mounted, log = _disk(tmp_path, "no_online_discard")
    assert mounted == "rw,relatime" and "online discard is off" in out and "warning" not in out
    assert "systemctl enable --now fstrim.timer" in log
    lines = fstab.read_text().splitlines()
    assert lines[1].split() == ["PARTUUID=1234", "/", "ext4", "rw,errors=remount-ro,x-systemd.growfs,nodiscard",
                                "0", "1"]
    assert [lines[0], lines[2]] == [FSTAB.splitlines()[0], FSTAB.splitlines()[2]]  # nothing else changes
    assert (tmp_path / "fstab.copy").read_text() == FSTAB
    # a second run finds the mount without discard: it changes nothing and keeps the first copy
    assert _disk(tmp_path, "no_online_discard", mounted=mounted)[0] == ""
    assert (tmp_path / "fstab.copy").read_text() == FSTAB

    fstab.write_text(fstab.read_text() + "/swapfile none swap sw 0 0\n")  # added after setup: it stays
    out, mounted, _ = _disk(tmp_path, "restore_fstab", mounted=mounted)
    assert fstab.read_text() == FSTAB + "/swapfile none swap sw 0 0\n"
    assert "discard" in mounted and not (tmp_path / "fstab.copy").exists()


def test_a_host_without_online_discard_is_left_alone(tmp_path):
    fstab = tmp_path / "fstab"
    plain = FSTAB.replace("rw,discard,", "rw,")  # /boot/efi keeps its own discard: only the line for / counts
    fstab.write_text(plain)
    out, _, log = _disk(tmp_path, "no_online_discard; restore_fstab", mounted="rw,relatime")
    assert out == "" and log == "" and fstab.read_text() == plain and not (tmp_path / "fstab.copy").exists()


def test_setup_fixes_fstab_when_only_the_mount_was_changed_by_hand(tmp_path):
    (tmp_path / "fstab").write_text(FSTAB)
    _disk(tmp_path, "no_online_discard", mounted="rw,relatime")
    assert "x-systemd.growfs,nodiscard" in (tmp_path / "fstab").read_text()


def test_a_failed_remount_warns_and_does_not_stop_the_install(tmp_path):
    (tmp_path / "fstab").write_text(FSTAB)
    out, _, log = _disk(tmp_path, "no_online_discard; echo went-on", remount_fails=True)
    assert "could not remount" in out and "online discard is off" not in out and "went-on" in out
    assert "fstrim.timer" in log


@pytest.mark.parametrize("journal,warns", [("64M", True), ("128M", True), ("256M", False), ("1024M", False),
                                           ("1G", False)])
def test_setup_warns_about_a_small_journal(tmp_path, journal, warns):
    out = _disk(tmp_path, "journal_warning", journal=journal)[0]
    assert ("warning" in out and "256 MB" in out) is warns


def test_setup_and_uninstall_call_the_disk_steps():
    setup, uninstall = (RUNNER / "setup.sh").read_text(), (RUNNER / "uninstall.sh").read_text()
    assert "stop_all\nno_online_discard\njournal_warning\n" in setup
    assert "\nrestore_fstab\n" in uninstall
    for line in ("FSTAB=/etc/fstab\n", "FSTAB_COPY=/etc/fstab.orch-edge-runner"):
        assert line in setup and line in uninstall
