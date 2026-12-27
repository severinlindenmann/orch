"""Bugs found by reading (third round): each test fails on develop without its fix."""

import json
import subprocess
import time

import pytest

from orch_monitor import cli, remote, sample, store


def test_a_damaged_byte_in_the_sample_file_never_stops_the_look_or_the_chart(tmp_path):
    """A line cut by a crash can end inside a letter: the file is then no valid UTF-8. The next look (it appends
    and reads the file back) and the chart went down with UnicodeDecodeError, every time."""
    now = time.time()
    p = store.base(tmp_path) / "minutes.jsonl"
    p.write_bytes(json.dumps({"t": now - 120, "cpu_pct": 1}).encode() + b"\n" + b'{"t": 1, "x": "\xc3\n')
    store.add_sample(tmp_path, {"t": now, "cpu_pct": 2}, {})
    assert [r["cpu_pct"] for r in store.series(tmp_path, 3600)] == [1, 2]


def test_a_damaged_byte_in_the_action_log_costs_one_line_not_the_list(tmp_path):
    p = store.base(tmp_path) / "actions.jsonl"
    p.write_bytes(b'{"rule": "a", "do": "stop"}\n{"rule": "b", "do": "\xff\xfe\n{"rule": "c", "do": "clean"}\n')
    assert [r["rule"] for r in store.actions(tmp_path)] == ["c", "a"]


@pytest.mark.parametrize("key", ["episodes", "alerts", "holds", "machine_stops"])
def test_a_state_key_of_the_wrong_shape_counts_as_not_there(tmp_path, key):
    """state.json fixed by hand (R1.3) with `"alerts": null`: the loop asked None for its values and stopped."""
    store.write_json(store.base(tmp_path) / "state.json", {key: None, "rules": {"r": {"tries": 1}}})
    s = store.state(tmp_path)
    assert s["rules"] == {"r": {"tries": 1}}
    shape = list if key == "machine_stops" else dict
    assert isinstance(s.get(key, shape()), shape)
    assert isinstance(s.setdefault(key, shape()), shape)  # what the loop does with it


@pytest.mark.parametrize("value", [None, "spare-mac", {"name": "spare-mac"}, 3])
def test_computers_json_with_no_list_is_no_crash(tmp_path, value):
    store.write_json(remote.path(tmp_path), {"computers": value})
    computers, bad = remote.load(tmp_path)
    assert computers == []
    assert bad == ([] if value is None else ['computers.json: "computers" is a list of computers.'])


DF = """Filesystem 1024-blocks Used Available Capacity Mounted on
/dev/disk3s1s1 482797652 11000000 300000000 4% /
/dev/disk5s1 976762584 500000000 400000000 56% /Volumes/Backup
"""


def test_df_that_could_not_read_one_mount_still_shows_the_other_disks(monkeypatch):
    """df ends with 1 when one mount can not be read (a network disk that went away) and still lists the others;
    every disk was dropped, so the page had no disk at all and the disk rules saw nothing."""
    if sample.WINDOWS:
        pytest.skip("df is not used on Windows")

    def run(argv, **kw):
        return subprocess.CompletedProcess(argv, 1, DF, "df: /Volumes/gone: Operation timed out\n")

    monkeypatch.setattr(sample, "_run", run)
    monkeypatch.setattr(sample.shutil, "which", lambda name, path=None: "/bin/" + name)
    assert [d.mount for d in sample.disks()] == ["/", "/Volumes/Backup"]
    assert sample._out(["sysctl", "-n", "vm.loadavg"]) == ""  # every other tool: a failed call still says nothing


def test_rule_add_per_hour_0_is_refused_not_turned_into_the_default(monkeypatch, ws, capsys):
    root, _t = ws
    for k in ("ORCH_RUN", "ORCH_TICKET", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("ORCH_ROOT", str(root))
    monkeypatch.setattr(cli, "helper_run", lambda: False)
    before = sorted(p.name for p in store.rules_dir(root).glob("*.json"))
    rc = cli.main(["rule", "add", "--watch", "programs:Simulator", "--when", "count>2 for 10m", "--then", "tell",
                   "--per-hour", "0", "--json"])  # fmt: skip
    out = capsys.readouterr()
    assert rc != 0 and "times an hour" in out.out + out.err
    assert sorted(p.name for p in store.rules_dir(root).glob("*.json")) == before
