"""ORCH-6348: the clock check runs in parts of about the same length (clock.yml). Every suite runs in exactly one
part: this test runs the workflow's own `case` block for each part over the folders of this tree."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WF = (ROOT / ".github" / "workflows" / "clock.yml").read_text(encoding="utf-8")
PARTS = [p.strip() for p in re.search(r"^        part: \[(.*)\]$", WF, re.MULTILINE).group(1).split(",")]
CASE = re.search(r"^          ws=\n          case \"\$PART\" in\n.*?^          esac$", WF, re.MULTILINE | re.DOTALL).group(0)


def plan(part: str) -> tuple[list[str], str]:
    """(add-on folders, workspace part K/N or "") of one part, as the workflow's shell picks them."""
    script = 'set -e\nPART="$1"\n' + CASE + '\nprintf "%s\\n" "$ws" $dirs\n'
    out = subprocess.run(["bash", "-c", script, "bash", part], cwd=ROOT, capture_output=True, text=True, check=True)
    ws, *dirs = out.stdout.split("\n")[:-1]
    return dirs, ws


pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="needs bash, as the workflow does")


def test_every_add_on_suite_runs_in_exactly_one_part():
    seen = [d for part in PARTS for d in plan(part)[0]]
    suites = sorted(f"workspace-addons/{p.parent.name}/" for p in (ROOT / "workspace-addons").glob("*/tests"))
    assert suites, "no add-on suites found"
    # the run step skips a folder without its own venv, without a word: every suite needs a pyproject.toml
    assert [d for d in suites if not (ROOT / d / "pyproject.toml").is_file()] == []
    assert sorted(d for d in seen if d in suites) == suites, "each add-on suite in one part, none twice"
    assert len(seen) == len(set(seen)), seen
    assert all((ROOT / d).is_dir() for d in seen), "a part names a folder that is not there"


def test_every_workspace_test_runs_in_exactly_one_part():
    ws = sorted(w for w in (plan(part)[1] for part in PARTS) if w)
    n = len(ws)
    assert n and ws == [f"{k}/{n}" for k in range(1, n + 1)], ws
    # workspace/tests/ci_parts.py puts every test in exactly one of the N parts
    assert '--part "$WS_PART" $files' in WF


def test_the_page_tests_run_in_exactly_one_part():
    step = WF.split("- name: Dashboard and master library page tests", 1)[1].split("- name:", 1)[0]
    (only,) = re.findall(r"if: matrix\.part == '([\w-]+)'", step)
    assert PARTS.count(only) == 1


def test_a_new_add_on_lands_in_the_last_part(tmp_path):
    for name in ("sync", "brand-new"):
        (tmp_path / "workspace-addons" / name / "tests").mkdir(parents=True)
    script = 'set -e\nPART="$1"\n' + CASE + '\necho $dirs\n'
    got = {p: subprocess.run(["bash", "-c", script, "bash", p], cwd=tmp_path, capture_output=True, text=True,
                             check=True).stdout.split() for p in PARTS}
    assert [p for p in PARTS if "workspace-addons/brand-new/" in got[p]] == ["rest"]
