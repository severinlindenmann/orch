"""e2e/run.sh builds the relay and publish servers when any scenario of a comma list needs them, wherever it
stands in the list (ORCH-3147: "A0,A22,M1" got no build and main.py stopped with KeyError 'publish')."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

E2E = Path(__file__).resolve().parents[2] / "e2e"

pytestmark = pytest.mark.skipif(
    os.name == "nt" or shutil.which("sh") is None, reason="e2e/run.sh is a POSIX script"
)

WITH_SERVERS = [
    "all",
    "rest",
    "long",
    "A22",
    "A",  # the whole group: A22 and A23 are in it
    "M1",
    "P3",
    "R2,R5",
    "F1",
    "V2",
    "V3",
    "V3-P1",
    "V3-SIM",
    "LOOK-1",
    "MSG-A,MSG-B",
    "V2-P6",
    "V2-M1",
    # the server scenario is not the first id: these got no build before
    "A0,A22,M1",
    "W0,M1",
    "W0,MSG-A",
    "W0,F1",
    "A0,A22,A4",
    "W1,V3-P2,W2",
    "W0,V2-W2",
    "W0,LOOK-3,W1",
    "W0,P1",
]
WITHOUT = ["W", "W0,W1", "A0,A4,A7", "L1", "git-sync", "QUEUE-1", "V2-C1,V2-R1", "smoke-offline"]

# The ids main.py starts the servers for (its needs_servers rule), read from the scenario registry in a
# process of its own: the harness modules are called lib and main, names this test process must not take.
NEEDS = """
import json, sys
sys.path.insert(0, sys.argv[1])
import lib, main
import scenarios_ws, scenarios_addons, scenarios_pub, scenarios_rel, scenarios_misc, scenarios_v2
import scenarios_phone_v3, scenarios_look, scenarios_w2w, scenarios_fanout, scenarios_msgsig
print(json.dumps([s for s in lib.REGISTRY
                  if s[0] in "PRMF" or s in lib.V2_NEEDS_SERVERS or s.startswith(("V3-", "LOOK-"))]))
"""


def _choice(what: str, tmp_path, *more: str) -> str:
    # the script says its choice and ends before it makes a folder, builds or runs anything
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "E2E_BUILD_ONLY_PRINT": "1"}
    r = subprocess.run(
        ["sh", str(E2E / "run.sh"), what, *more], capture_output=True, text=True, env=env, timeout=60
    )
    assert r.returncode == 0, r.stderr
    return r.stdout.strip().splitlines()[-1]


@pytest.mark.parametrize("what", WITH_SERVERS)
def test_a_run_with_a_server_scenario_builds_the_servers(what, tmp_path):
    assert _choice(what, tmp_path) == "build=yes"


@pytest.mark.parametrize("what", WITHOUT)
def test_a_run_without_one_builds_nothing(what, tmp_path):
    assert _choice(what, tmp_path) == "build=no"


def test_a_live_run_never_builds(tmp_path):
    assert _choice("R2,M1", tmp_path, "--mode", "live") == "build=no"


def test_the_choice_makes_no_folder(tmp_path):
    _choice("A0,A22", tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_every_scenario_main_starts_the_servers_for_gets_a_build(tmp_path):
    r = subprocess.run(
        [sys.executable, "-c", NEEDS, str(E2E)], capture_output=True, text=True, cwd=tmp_path, timeout=60
    )
    if "ModuleNotFoundError" in r.stderr:
        pytest.skip("e2e harness modules not installed here")
    assert r.returncode == 0, r.stderr
    needs = json.loads(r.stdout.strip().splitlines()[-1])
    assert len(needs) > 40
    missed = [s for s in needs if _choice("W0," + s, tmp_path) != "build=yes"]
    assert missed == []
