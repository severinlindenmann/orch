"""e2e V2-U1 (upgrade from an old orch) needs an old commit that a CI checkout does not have (ORCH-4802): the
scenario fetches that one commit, and in CI a commit it cannot get is a failure, never a skip."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

E2E = Path(__file__).resolve().parents[2] / "e2e"

pytestmark = pytest.mark.skipif(
    os.name == "nt" or shutil.which("git") is None, reason="the e2e harness is POSIX only"
)

# a process of its own: the harness modules are called lib and main, names this test process must not take
RUN = """
import sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
import lib, scenarios_v2 as v2
if sys.argv[3] == "have":
    print(v2.fetch_commit(Path(sys.argv[2]), sys.argv[4]) or "there")
else:
    try:
        v2.u1_upgrade_from_old_orch(SimpleNamespace(repo=Path(sys.argv[2])))
    except lib.Skip:
        print("skip")
    except lib.Fail as ex:
        print("fail", ex)
"""


def _git(cwd, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    r = subprocess.run(["git", "-C", str(cwd), *who, *args], env=env, capture_output=True, text=True, check=True)
    return r.stdout.strip()


def _harness(repo, *what, ci=""):
    r = subprocess.run(
        [sys.executable, "-c", RUN, str(E2E), str(repo), *what],
        env={**os.environ, "CI": ci}, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    if "ModuleNotFoundError" in r.stderr:
        pytest.skip("e2e harness modules not installed here")
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def clones(tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "old")
    old = _git(origin, "rev-parse", "HEAD")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "new")
    shallow = tmp_path / "shallow"
    _git(tmp_path, "clone", "-q", "--depth", "1", origin.as_uri(), str(shallow))
    return shallow, old


def test_a_shallow_checkout_gets_the_old_commit_from_origin(clones):
    shallow, old = clones
    assert _harness(shallow, "have", old) == "there"
    assert _git(shallow, "cat-file", "-t", old) == "commit"


def test_a_commit_nobody_has_is_not_there(clones):
    assert _harness(clones[0], "have", "0" * 40) != "there"


@pytest.mark.parametrize("ci, said", [("true", "fail"), ("", "skip")])
def test_an_origin_that_cannot_be_reached_fails_in_ci_and_skips_outside(clones, tmp_path, ci, said):
    shallow = clones[0]
    _git(shallow, "remote", "set-url", "origin", (tmp_path / "gone").as_uri())
    out = _harness(shallow, "run", ci=ci)
    assert out.split()[0] == said
    if said == "fail":  # it names the fetch and gives git's own words, so nobody takes it for an upgrade fault
        assert "not an upgrade fault" in out and "could not fetch" in out and "gone" in out
