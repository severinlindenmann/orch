import json
import os
import stat
import subprocess
import sys

import pytest

from orch_fleet import runstate
from orch_fleet.fleetfile import Refused


def mode(p):
    return stat.S_IMODE(os.stat(p).st_mode)


def test_no_state_is_empty_and_creates_nothing(state_dir):
    assert runstate.read_state() == runstate.empty_state()
    assert not state_dir.exists()


def test_state_round_trip_is_private(state_dir):
    runstate.write_state({"version": 1, "install": "x", "objects": {"group/a": {"fields": {}}}})
    assert mode(state_dir) == 0o700 and mode(state_dir / "state.json") == 0o600
    assert runstate.read_state()["objects"] == {"group/a": {"fields": {}}}


def test_open_folder_is_refused(state_dir):
    runstate.write_state(runstate.empty_state())
    os.chmod(state_dir, 0o755)
    with pytest.raises(Refused, match="chmod go-rwx"):
        runstate.read_state()


def test_link_is_refused(state_dir, tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir(mode=0o700)
    state_dir.symlink_to(target)
    with pytest.raises(Refused, match="is a link"):
        runstate.ensure_dir()


def test_broken_state_says_move_it(state_dir):
    runstate.write_state(runstate.empty_state())
    (state_dir / "state.json").write_text("{nope")
    with pytest.raises(Refused, match="Move it away"):
        runstate.read_state()


def test_newer_state_is_refused(state_dir):
    runstate.write_state({"version": 9, "objects": {}})
    with pytest.raises(Refused, match="newer orch"):
        runstate.read_state()


def test_fingerprint_is_salted_and_stable(state_dir, tmp_path):
    a = runstate.fingerprint("value-one")
    assert a == runstate.fingerprint("value-one") != runstate.fingerprint("value-two")
    assert a.startswith("fp1:") and "value-one" not in a
    assert mode(state_dir / "salt") == 0o600
    other = tmp_path / "other"
    assert runstate.fingerprint("value-one", other) != a


def test_second_run_is_refused(state_dir):
    with runstate.lock():
        code = (
            "import sys; from orch_fleet import runstate\n"
            "try:\n    with runstate.lock(): print('got it')\n"
            "except runstate.Refused as e: print(e)\n"
        )
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}, check=True)  # fmt: skip
        assert f"process {os.getpid()}" in r.stdout and "Another fleet run" in r.stdout
    with runstate.lock():
        pass  # free again


def test_journal_and_result(state_dir):
    j = runstate.Journal("run-1")
    j.step("relay: install", "changed", "relay: installed 0.9.3")
    j.step("firewall", "failed", "firewall: rule 4 of 15 refused")
    res = j.finish("orch fleet apply /etc/orch/fleet.yaml")
    assert (
        res["ok"] is False and res["failed"] == ["firewall"] and res["again"].startswith("orch fleet apply")
    )
    lines = [json.loads(x) for x in (state_dir / "journal.jsonl").read_text().splitlines()]
    assert [x["outcome"] for x in lines] == ["changed", "failed"] and all(x["run"] == "run-1" for x in lines)
    assert mode(state_dir / "result.json") == 0o600 and mode(state_dir / "journal.jsonl") == 0o600
    with pytest.raises(ValueError):
        j.step("x", "maybe")


def test_good_run_has_no_again(state_dir):
    j = runstate.Journal()
    j.step("check", "ok")
    res = j.finish("orch fleet apply f")
    assert res["ok"] is True and res["again"] == "" and res["failed"] == []
    assert json.loads((state_dir / "result.json").read_text())["ok"] is True
