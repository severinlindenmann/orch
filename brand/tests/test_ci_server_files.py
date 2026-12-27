"""What a server program holds starts that server's CI job (ORCH-5182), and its page tests run there (ORCH-5358)."""

import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import ci_light  # noqa: E402

CI = (REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8")
HELD = re.compile(r'include_(?:str|bytes)!\(\s*"((?:\.\./)+[^"]+)"')


def paths_of(part: str) -> list[str]:
    line = re.search(rf"^ {{12}}{part}: \[(.+)\]$", CI, re.M)
    assert line, part
    return re.findall(r"'([^']+)'", line[1])


def held_by(part: str) -> set[str]:
    held = {
        (f.parent / m[1]).resolve().relative_to(REPO).as_posix()
        for f in (REPO / part / "src").rglob("*.rs")
        for m in HELD.finditer(f.read_text(encoding="utf-8"))
    }
    assert held, part
    return held


@pytest.mark.parametrize("part", ["relay", "publish"])
def test_every_file_a_server_holds_starts_its_job(part):
    held = held_by(part)
    paths = paths_of(part)
    folders = tuple(p[:-2] for p in paths if p.endswith("/**"))
    missing = [h for h in held if h not in paths and not h.startswith(folders)]
    assert not missing, f"{part} holds {sorted(missing)}: add them to its line in ci.yml"


@pytest.mark.parametrize("part", ["relay", "publish"])
def test_a_group_that_changes_a_file_a_server_holds_is_checked_on_github(part):
    # the queue's local check runs no Rust: it may not pass such a group alone
    held = sorted(held_by(part))
    missing = [h for h in held if not ci_light.github_only([h])]
    assert not missing, f"{part} holds {missing}: add them to GITHUB_ONLY in scripts/ci_light.py"


@pytest.mark.parametrize(
    "part, test", [("relay", "tests/signin-setup.test.cjs"), ("publish", "web/portal.test.cjs")]
)
def test_the_page_tests_of_a_server_run_in_its_job(part, test):
    assert (REPO / part / test).is_file()
    assert f"node --test {test}" in (REPO / f".github/workflows/{part}.yml").read_text(encoding="utf-8")
