"""A merge queue group runs on Windows only the tests its change can break (scripts/ci_windows_group.py, ORCH-6235)."""

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "brand" / "tests"))
import ci_light  # noqa: E402
import ci_windows_group as g  # noqa: E402
from test_ci_queue_skip import CI, CI_JOBS, WORKFLOWS, line  # noqa: E402

TEXTS = {
    "test_runs.py": "from orch import runs, tickets\ndef test_a(): pass\n",
    "test_home.py": "import orch.home\ndef test_b(): pass\n",
    "test_addon.py": "D = 'workspace-addons/usage'\ndef test_c(): pass\n",
    "test_usage_cli.py": "import orch_usage\n",
    "test_docs.py": "P = ROOT / 'docs' / 'wording.md'\n",
    "test_no_scan.py": "def test_rule(): pass\n",
    "test_far.py": "def test_d(): pass\n",
}
WORKSPACE = (WORKFLOWS / "workspace.yml").read_text(encoding="utf-8")


def picked(*files):
    return g.pick(list(files), TEXTS)[0]


def test_the_files_that_read_a_changed_module_run_and_the_rule_tests_always():
    assert picked("workspace/src/orch/runs.py") == ["test_no_scan.py", "test_runs.py"]
    assert picked("workspace/tests/test_far.py", "workspace/src/orch/home.py") == [
        "test_far.py", "test_home.py", "test_no_scan.py",
    ]  # fmt: skip
    assert picked("workspace-addons/usage/src/orch_usage/x.py") == [
        "test_addon.py", "test_no_scan.py", "test_usage_cli.py",
    ]  # fmt: skip
    assert picked("docs/x.md") == ["test_docs.py", "test_no_scan.py"]
    assert picked("relay/src/main.rs", "workspace/tests/test_deleted.py") == ["test_no_scan.py"]
    assert picked("workspace/src/orch/builtin/relay/skills/orch-relay/SKILL.md") == ["test_no_scan.py"]


def test_a_change_read_by_most_tests_is_still_picked_there_is_no_size_limit():
    texts = {f"test_{i}.py": "from orch import runs\n" for i in range(9)} | {"test_far.py": ""}
    assert ci_light.pick_tests(["workspace/src/orch/runs.py"], texts) == ([], True)
    assert g.pick(["workspace/src/orch/runs.py"], texts)[0] == [f"test_{i}.py" for i in range(9)]


@pytest.mark.parametrize("path", [
    "workspace/tests/conftest.py", "workspace/tests/agent_guard.py", "workspace/tests/fixtures/a.json",
    "workspace/pyproject.toml", "workspace/src/orch/nobodyreads.py", "workspace/src/orch/agents/claude.json",
    "workspace/src/orch/builtin/relay/x.py", "contracts/message.schema.json", ".github/workflows/workspace.yml",
    ".github/workflows/ci.yml", ".github/actions/setup-uv/action.yml", ".github/pytest/orch_aside.py",
    "workspace/tests/fixtures/a.md", "workspace/src/orch/templates/x.md", "uv.lock", "pyproject.toml",
    "scripts/ci_windows_group.py", "scripts/ci_light.py", "scripts/touches_os_code.py",
])  # fmt: skip
def test_what_it_cannot_place_runs_the_whole_suite(path):
    assert picked("workspace/src/orch/runs.py", path) is None


def test_a_file_name_that_is_not_plain_never_reaches_a_command_line():
    assert g.pick(["workspace/tests/test_a;b.py"], {**TEXTS, "test_a;b.py": ""})[0] is None


def test_the_parts_follow_the_measured_time():
    times = {"tests/test_runs.py::test_a": 100.0, "tests/test_home.py::test_b[1]": 250.0, "tests/test_home.py::test_b[2]": 50.0}
    assert g.parts(["test_no_scan.py"], TEXTS, times, 0.1) == 1
    assert g.parts(["test_runs.py"], TEXTS, times, 0.1) == 4  # a quarter of the time
    assert g.parts(sorted(TEXTS), TEXTS, times, 0.1) == g.PARTS


def test_when_it_breaks_the_whole_suite_runs(monkeypatch, capsys):
    monkeypatch.setattr(g.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no git")))
    assert g.main(["--base", "origin/develop"]) == 0
    out = capsys.readouterr()
    assert out.out == "\n" and "the whole Windows suite runs" in out.err


def test_a_real_change_gives_one_line_of_json(monkeypatch, capsys):
    done = subprocess.CompletedProcess([], 0, "workspace/src/orch/workcheck.py\0", "")
    monkeypatch.setattr(g.subprocess, "run", lambda *a, **k: done)
    assert g.main(["--base", "origin/develop"]) == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert out.count("\n") == 1 and 1 <= data["parts"] < g.PARTS
    assert "tests/test_work_check.py" in data["tests"] and "tests/test_cli_seams.py" in data["tests"]
    assert all((ROOT / "workspace" / t.split("::")[0]).is_file() for t in data["tests"])


def test_only_a_queue_group_asks_and_every_other_run_has_the_whole_suite():
    step = next(s for s in CI.split("\n      - ") if s.startswith("id: pick\n"))
    assert "if: github.base_ref == 'develop' && steps.place.outputs.queue == 'true' && steps.os.outputs.oscode == 'true'" in step
    assert CI.count("ci_windows_group.py") == 1
    assert line(CI_JOBS["workspace"], "windows_pick") == "${{ needs.changes.outputs.winpick }}"
    # empty = all: the step is skipped, pytest gets no names, the plan has every part
    assert re.search(r'windows_pick:\n.*\n        type: string\n        default: ""\n', WORKSPACE)
    assert f'json.loads(pick)["parts"] if pick else {g.PARTS}\n' in WORKSPACE
    assert "if: runner.os == 'Windows' && inputs.windows_pick != ''" in WORKSPACE
    assert "run: uv run pytest ${{ steps.picked.outputs.arg }} -q -n auto --part" in WORKSPACE
