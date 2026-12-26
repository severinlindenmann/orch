"""CI steps and checks that could not fail, found by reading (ORCH-5140).

1. ci.yml, step `os`: a crash of scripts/touches_os_code.py inside `echo "oscode=$(...)"` left the step green with an
   empty answer, so the Windows parts of that queue group were skipped without a word.
2. addons.yml, job services: the real Linux run and the SVC-1 click-through pipe into `tee` and then grep the copy;
   with no pipefail a red pytest ("1 failed, 2 passed") or a red run.sh that had printed its PASS line stayed green.
3. scripts/ci_light.py ci_addons: the factory-windows job (-n auto) overwrote the Linux factory job's -n 2, so the
   queue's local check ran the Factory suite with 8 workers.
4. scripts/ci_light.py pick_tests: a changed helper of the workspace tests (proc_guard.py, which conftest imports)
   ran no workspace test at all; the list of shared files named a file that is not there instead.
5. scripts/check_ci_timeouts.py: a comment at the start of a line inside `jobs:` ended the jobs section, and no job
   after it was checked for a time limit.
6. scripts/check_banned_words.py: git quotes a path with an umlaut ("b/\\303\\274ber.md"); the header was not read
   and every added line of that file was skipped. Its tests are in test_banned_words.py (the planted words).

Plain text over the workflow files (no YAML package); the steps run with GitHub's default shell, `bash -e`.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
needs_bash = pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="needs bash")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


light = _load("ci_light")
timeouts = _load("check_ci_timeouts")


def run_of(text: str, marker: str) -> str:
    """The script of the first step after `marker` (a `- id: x` or `- name: x` line): one line or a `run: |` block."""
    lines = text.splitlines()
    start = next(i for i, ln in enumerate(lines) if marker in ln)
    i = next(k for k in range(start, len(lines)) if re.match(r"\s+(- )?run:", lines[k]))
    first = lines[i].split("run:", 1)[1].strip()
    if first not in ("|", ">-", ">"):
        return first
    indent = len(lines[i]) - len(lines[i].lstrip())
    body = []
    for ln in lines[i + 1 :]:
        if ln.strip() and len(ln) - len(ln.lstrip()) <= indent:
            break
        body.append(ln)
    return "\n".join(x[indent + 2 :] for x in body) + "\n"


def stubs(folder: Path, **scripts: str) -> Path:
    """Stand-in programs for a step: {name: shell body}."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, body in scripts.items():
        p = folder / name
        p.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        p.chmod(0o755)
    return folder


def step(script: str, cwd: Path, bin_dir: Path, **env: str) -> subprocess.CompletedProcess:
    """Run a step's script as GitHub does when the step names no shell: bash -e, no pipefail."""
    full = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", **env}
    return subprocess.run(["bash", "-e", "-c", script], cwd=cwd, env=full, capture_output=True, text=True, timeout=60)


# -- 1. ci.yml: the Windows question ---------------------------------------------------------------------------


@needs_bash
def test_a_crash_of_the_windows_question_fails_its_step(tmp_path):
    script = run_of((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"), "- id: os")
    assert "touches_os_code.py" in script
    out = tmp_path / "out.txt"
    bad = stubs(tmp_path / "bad", python3="echo 'Traceback: git diff failed' >&2; exit 1")
    got = step(script, tmp_path, bad, BASE="origin/develop", GITHUB_OUTPUT=str(out))
    assert got.returncode != 0, "the script crashed and the step stayed green: no Windows parts, no word about it"

    good = stubs(tmp_path / "good", python3="echo true")
    got = step(script, tmp_path, good, BASE="origin/develop", GITHUB_OUTPUT=str(out))
    assert got.returncode == 0 and out.read_text(encoding="utf-8").splitlines()[-1] == "oscode=true"


# -- 2. addons.yml: the Services job's two real runs -----------------------------------------------------------


@needs_bash
def test_a_red_real_linux_run_of_services_fails_its_step(tmp_path):
    script = run_of((WORKFLOWS / "addons.yml").read_text(encoding="utf-8"), "- name: Real Linux run")
    assert "tee real.txt" in script
    quiet = {"systemctl": "exit 0", "sleep": "exit 0", "sudo": "exit 0"}
    red = stubs(tmp_path / "red", uv="echo '1 failed, 2 passed in 3.1s'; exit 1", **quiet)
    got = step(script, tmp_path, red, RUNNER_ENVIRONMENT="self-hosted")
    assert got.returncode != 0, "pytest ended red ('1 failed, 2 passed') and the step stayed green"

    green = stubs(tmp_path / "green", uv="echo '2 passed in 3.1s'", **quiet)
    assert step(script, tmp_path, green, RUNNER_ENVIRONMENT="self-hosted").returncode == 0


@needs_bash
def test_a_red_services_click_through_fails_its_step(tmp_path):
    script = run_of((WORKFLOWS / "addons.yml").read_text(encoding="utf-8"), "- name: Real Linux click-through")
    assert "tee svc1.txt" in script
    cwd = tmp_path / "e2e" / "walkthrough"
    cwd.mkdir(parents=True)
    quiet = stubs(tmp_path / "bin", npm="exit 0", npx="exit 0", sudo="exit 0")
    env = {"RUNNER_ENVIRONMENT": "self-hosted", "RUNNER_TEMP": str(tmp_path)}

    stubs(tmp_path / "e2e", **{"run.sh": "echo 'SVC-1 PASS'; echo 'could not stop the test servers'; exit 1"})
    got = step(script, cwd, quiet, **env)
    assert got.returncode != 0, "run.sh ended red after its PASS line and the step stayed green"

    stubs(tmp_path / "e2e", **{"run.sh": "echo 'SVC-1 PASS'"})
    assert step(script, cwd, quiet, **env).returncode == 0


# -- 3. ci_light.py: the add-on workers of the local group check -----------------------------------------------


def test_a_windows_job_never_sets_the_workers_of_the_local_check():
    text = (
        "jobs:\n"
        "  a:\n    runs-on: ${{ fromJSON(inputs.checks) }}\n    defaults:\n      run:\n"
        "        working-directory: workspace-addons/a\n    steps:\n      - run: uv run pytest -q -n 2\n"
        "  a-windows:\n    runs-on: windows-latest\n    defaults:\n      run:\n"
        "        working-directory: workspace-addons/a\n    steps:\n      - run: uv run pytest -q -n auto\n"
    )
    assert light.ci_addons(text) == {"a": 2}


def test_the_factory_suite_keeps_its_two_workers_in_the_local_check():
    """addons.yml: job factory runs `pytest -n 2`, job factory-windows `-n auto` on GitHub's Windows machine."""
    text = (WORKFLOWS / "addons.yml").read_text(encoding="utf-8")
    assert re.search(r"\n  factory:\n(?:    .*\n|\n)*?      - run: uv run pytest -q -n 2\n", text)
    assert light.ci_addons(text)["factory"] == 2


# -- 4. ci_light.py: a changed helper of the workspace tests ---------------------------------------------------

TEXTS = {"test_store.py": "from orch import store\n", "test_rest.py": "x" * 10_000}


def test_a_changed_test_helper_runs_the_sample_not_nothing():
    for helper in ("proc_guard.py", "agent_guard.py", "svc_guard.py", "diag_fixtures.py"):
        assert light.pick_tests([f"workspace/tests/{helper}"], TEXTS) == ([], True), helper
    steps = light.plan(["workspace/tests/proc_guard.py"], TEXTS, set())
    assert f"--part 1/{light.BROAD_PARTS}" in steps[-1]["cmd"]
    # a test file is still picked by its name, and the helpers of another folder are not the workspace's
    assert light.pick_tests(["workspace/tests/test_store.py"], TEXTS) == (["test_store.py"], False)
    assert not light.BROAD.match("workspace-addons/sync/tests/helper.py")


def test_every_helper_the_workspace_tests_share_is_known():
    helpers = [p.name for p in (ROOT / "workspace" / "tests").glob("*.py") if not p.name.startswith("test_")]
    assert "conftest.py" in helpers and len(helpers) > 3
    missed = [h for h in helpers if not light.BROAD.match(f"workspace/tests/{h}")]
    assert not missed, f"a change of {missed} would run no workspace test in the light check"


# -- 5. check_ci_timeouts.py: a comment at the start of a line -------------------------------------------------


def test_a_comment_at_the_line_start_does_not_end_the_jobs_section():
    text = (
        "name: x\non: push\njobs:\n"
        "  first:\n    runs-on: ubuntu-latest\n    timeout-minutes: 5\n    steps:\n      - run: echo hi\n"
        "# the jobs below wait for the first one\n"
        "\n"
        "  second:\n    runs-on: ubuntu-latest\n    steps:\n      - run: echo hi\n"
    )
    assert timeouts.jobs_without_limit(text) == ["second"]
    # a real top-level key still ends it
    assert timeouts.jobs_without_limit(text + "env:\n  third:\n    x: 1\n") == ["second"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
