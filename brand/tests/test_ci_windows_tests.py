"""A pull request runs its new and changed test files once on Windows (scripts/ci_windows_tests.py, ORCH-4807)."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "brand" / "tests"))
import ci_windows_tests as w  # noqa: E402
import touches_os_code  # noqa: E402
from test_ci_queue_skip import CI, CI_JOBS, WORKFLOWS, jobs, line  # noqa: E402

NEW = "workspace/tests/test_resident.py"
LONG = "workspace/tests/test_bring_back.py"
TEXT = """import pytest

HELPER = 1

@pytest.mark.parametrize("n", [1, 2])
def test_one(n):
    assert n

def test_two():
    assert HELPER

class TestMore:
    def test_three(self):
        assert True
"""


def test_only_the_new_and_changed_test_files_run():
    files = [NEW, "workspace/src/orch/resident.py", "workspace/tests/conftest.py", "workspace/tests/fakes/test_x.py",
             "workspace-addons/factory/tests/test_store.py", "workspace-addons/sync/tests/test_windows.py",
             "workspace-addons/sync/tests/test_loop.py", "workspace-addons/usage/tests/test_routing.py"]  # fmt: skip
    steps, left = w.plan({}, dict.fromkeys(files, TEXT), {})
    assert left == [] and steps == [
        {"cwd": "workspace", "tests": ["tests/test_resident.py"]},
        {"cwd": "workspace-addons/factory", "tests": ["tests/test_store.py"]},
        {"cwd": "workspace-addons/sync", "tests": ["tests/test_windows.py"]},
    ]
    assert w.plan({}, {"workspace/src/orch/resident.py": ""}, {}) == ([], [])


def test_a_file_too_long_for_the_job_runs_only_its_changed_tests_and_is_named():
    times = {"tests/test_bring_back.py::test_one[1]": 60, "tests/test_bring_back.py::test_one[2]": 60,
             "tests/test_bring_back.py::test_one_more": 9000, "tests/test_bring_back.py::test_two": 2000}  # fmt: skip
    steps, left = w.plan({LONG: {5, 10, 14}}, {NEW: TEXT, LONG: TEXT}, times)
    assert steps == [{"cwd": "workspace", "tests": [
        "tests/test_resident.py", "tests/test_bring_back.py::TestMore::test_three", "tests/test_bring_back.py::test_one",
    ]}]  # fmt: skip
    assert left == [f"{LONG} is too long for this job: 2 of its changed tests run here, the rest in the group"]


def test_the_changed_lines_come_from_the_diff_and_a_deleted_file_is_none():
    diff = (
        "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -3 +3,2 @@ def x\n-old\n+new\n+++ b/not-a-file\n"
        "@@ -9,2 +10,0 @@\n-gone\n-gone\n"
        "diff --git a/b.py b/b.py\n--- a/b.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n"
    )
    assert w.touched_lines(diff) == {"a.py": {3, 4, 10}}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A small project: a base branch, then a pull request that adds one test file and deletes another."""

    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       cwd=tmp_path, check=True, capture_output=True)  # fmt: skip

    tests = tmp_path / "workspace" / "tests"
    tests.mkdir(parents=True)
    (tests / "ci_times_windows.json").write_text('{"tests": {}}')
    (tests / "test_old.py").write_text(TEXT)
    (tests / "test_gone.py").write_text(TEXT)
    git("init", "-q", "-b", "base")
    git("add", ".")
    git("commit", "-qm", "base")
    git("checkout", "-qb", "change")
    monkeypatch.setattr(w, "ROOT", tmp_path)
    monkeypatch.setattr(touches_os_code, "windows_known_red", lambda: False)

    def change():
        (tests / "test_new.py").write_text("def test_new():\n    assert True\n")
        (tests / "test_gone.py").unlink()
        git("add", ".")
        git("commit", "-qm", "change")

    return change


def test_a_red_test_file_turns_the_job_red(repo, monkeypatch, capsys):
    assert w.main(["--base", "base", "--any"]) == 0 and capsys.readouterr().out == "false\n"
    repo()
    assert w.main(["--base", "base", "--any"]) == 0 and capsys.readouterr().out == "true\n"
    ran = []
    code = [1]

    def run(cmd, **kw):
        ran.append(cmd)
        return subprocess.CompletedProcess(cmd, code[0])

    found = w.read("base")  # the diff is read before the runs are faked
    monkeypatch.setattr(w, "read", lambda base: found)
    monkeypatch.setattr(w.subprocess, "run", run)
    assert w.main(["--base", "base"]) == 1
    assert ran[0][-1] == "tests/test_new.py" and len(ran) == 1
    code[0] = 0
    assert w.main(["--base", "base"]) == 0


def test_nothing_runs_while_windows_is_known_red(repo, monkeypatch, capsys):
    repo()
    monkeypatch.setattr(touches_os_code, "windows_known_red", lambda: True)
    assert w.main(["--base", "base", "--any"]) == 0 and capsys.readouterr().out == "false\n"


def test_the_job_runs_on_the_pull_request_and_the_final_check_needs_it():
    job = CI_JOBS["windows-tests"]
    assert line(job, "if") == "needs.changes.outputs.wintests == 'true'"
    assert line(job, "runs-on") == "windows-latest" and "matrix" not in job  # one job
    assert "ci_windows_tests.py --base" in job
    asks = CI[CI.index("- id: win\n") : CI.index("- id: proven\n")]
    assert "if: steps.place.outputs.light == 'true'" in asks  # never in a queue group, on develop or main
    needs = line(list(CI_JOBS.values())[-1], "needs")
    assert "windows-tests" in [n.strip() for n in needs.strip("[]").split(",")]


def test_the_suites_are_the_ones_windows_runs_later():
    """A test file no Windows job runs could stop a pull request for nothing; one missing here is found too late."""
    windows = {n: b for n, b in jobs((WORKFLOWS / "addons.yml").read_text()).items() if "runs-on: windows-latest" in b}
    folders = {re.search(r"working-directory: (\S+)", b).group(1) for b in windows.values()}
    assert folders | {"workspace"} == set(w.SUITES)
    named = set(re.findall(r"tests/test_\w+\.py", windows["sync-windows"]))
    sync = ROOT / "workspace-addons" / "sync"
    ours = {f"tests/{p.name}" for p in (sync / "tests").glob("test_*.py") if w.SUITES["workspace-addons/sync"].match(f"tests/{p.name}")}
    assert ours == named


def test_the_tests_of_a_changed_module_run_too_and_never_push_out_the_changed_files():
    texts = {"test_store.py": "from orch import store\n", "test_other.py": "x = 1\n" * 50}
    assert w.picked_for(["workspace/src/orch/store.py"], texts) == ["workspace/tests/test_store.py"]
    assert w.picked_for(["workspace/tests/conftest.py"], texts) == []  # broad: the sample rule is the light job's
    assert w.picked_for(["docs/x.md"], texts) == []
    picked = "workspace/tests/test_store.py"
    times = {"tests/test_resident.py::test_one": w.BUDGET_S}
    steps, left = w.plan({NEW: {5}}, {NEW: TEXT, picked: ""}, times, frozenset([picked]))
    assert steps == [{"cwd": "workspace", "tests": ["tests/test_resident.py", "tests/test_store.py"]}] and left == []
    # a picked file that does not fit stays in the group, without a warning on every pull request
    steps, left = w.plan({}, {picked: ""}, {"tests/test_store.py::test_a": w.BUDGET_S + 1}, frozenset([picked]))
    assert steps == [] and left == []
