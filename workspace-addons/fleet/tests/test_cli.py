import json
import os

import pytest
from conftest import SAMPLE

from orch_fleet import plan, runstate
from orch_fleet.cli import main
from orch_fleet.fleetfile import parse


def run(capsys, *argv):
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_plan_on_fake_state(capsys, sample_text):
    ff = parse(sample_text)
    objects = {k: {"fields": v} for k, v in plan.wanted(ff).items()}
    objects["workspace/kunde-b"]["fields"] = {**objects["workspace/kunde-b"]["fields"], "budget_usd": 20}
    del objects["workspace/kunde-a"]
    runstate.write_state({"version": 1, "install": "kunde-x", "objects": objects})
    code, out, _ = run(capsys, "apply", str(SAMPLE), "--plan")
    assert code == 0
    assert "+ workspace kunde-a: new" in out
    assert "~ workspace kunde-b: budget USD 20 -> 50" in out
    assert "= server main: nothing to change" in out
    assert "1 to add, 1 to change, 0 not in the file" in out


def test_plan_json(capsys):
    code, out, _ = run(capsys, "apply", str(SAMPLE), "--plan", "--json")
    data = json.loads(out)
    assert code == 0 and data["ok"] and data["install"] == "kunde-x"
    assert {p["action"] for p in data["plan"]} == {"add"}


@pytest.mark.skipif(os.geteuid() == 0, reason="the refusal is for a normal user")
def test_apply_without_root_is_refused_and_writes_nothing(capsys, state_dir):
    code, _, err = run(capsys, "apply", str(SAMPLE))
    assert code == 2 and "as root" in err and "--plan" in err
    assert not state_dir.exists()


def test_refusal_json(capsys, tmp_path):
    bad = tmp_path / "fleet.yaml"
    bad.write_text("version: 1\ninstall: x\nservers: []\nreleases: {}\n")
    code, out, _ = run(capsys, "apply", str(bad), "--plan", "--json")
    assert code == 2 and json.loads(out)["ok"] is False and "servers" in json.loads(out)["refused"]


def test_secret_value_is_refused(capsys, tmp_path, sample_text):
    bad = tmp_path / "fleet.yaml"
    key = "sk-ant-api03-" + "Ab1" * 30
    bad.write_text(sample_text.replace("install: kunde-x", f"install: kunde-x\nx-note: {key}"))
    code, _, err = run(capsys, "apply", str(bad), "--plan")
    assert code == 2 and "looks like a secret" in err and key not in err


def test_file_store_warns(capsys, tmp_path, sample_text):
    start = sample_text.index("store:")
    end = sample_text.index("groups:")
    f = tmp_path / "fleet.yaml"
    f.write_text(sample_text[:start] + "store: { kind: file }\n\n" + sample_text[end:])
    code, out, _ = run(capsys, "apply", str(f), "--plan")
    assert code == 0 and "Note: The secrets are kept in a folder on this server" in out


def test_without_plan_reads_nothing(capsys, state_dir):
    state_dir.mkdir(mode=0o755)  # a state folder that would be refused if it were read
    code, _, err = run(capsys, "apply", "/nonexistent/fleet.yaml")
    assert code == 2 and "as root" in err


def test_store_error_is_one_line(capsys, monkeypatch):
    from orch_fleet import store

    def boom(spec):
        raise store.StoreError("The store program /x is not installed on this server.")

    monkeypatch.setattr(store, "open_store", boom)
    code, _, err = run(capsys, "apply", str(SAMPLE), "--plan")
    assert code == 2 and err.strip() == "Refused: The store program /x is not installed on this server."


@pytest.mark.skipif(os.geteuid() == 0, reason="the refusal is for a normal user")
def test_server_setup_from_a_file_without_root_is_refused_and_writes_nothing(capsys, state_dir):
    """ORCH-6542: with a file it ended in a Python error about /var/lib/orch-fleet; with flags it said this."""
    code, _, err = run(capsys, "server", "setup", str(SAMPLE))
    assert code == 2 and "run it as root (sudo)" in err
    assert not state_dir.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="the refusal is for a normal user")
def test_check_on_the_server_needs_root(capsys, state_dir):
    code, _, err = run(capsys, "check", str(SAMPLE))
    assert code == 2 and "as root" in err and "--server" in err
