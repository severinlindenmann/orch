"""Collectors from recorded tool output (macOS, Linux), launch records and the target model."""

import os
import time

import pytest

from orch_monitor import owned, rules, sample, targets
from orch_monitor.sample import Disk, Proc, Sample

MAC_DF = """Filesystem     1024-blocks      Used Available Capacity  Mounted on
/dev/disk4s1s1   413675520  13333504 179786720     7%    /
devfs                  216       216         0   100%    /dev
/dev/disk4s6     413675520        20 179786720     1%    /System/Volumes/VM
/dev/disk4s5     413675520 208463060 179786720    54%    /System/Volumes/Data
/dev/disk0       482746452 179004796 303741656    38%    /Volumes/My Shared Files
/dev/disk6s1          6144      2332      3468    41%    /System/Library/AssetsV2/x/.AssetData
map auto_home            0         0         0   100%    /System/Volumes/Data/home
/dev/disk8s1      17821696  17291928    484512    98%    /private/var/run/com.apple.security.cryptexd/mnt/sim
/dev/disk9s1     976762584 500000000 476762584    52%    /Volumes/Backup
"""
LINUX_DF = """Filesystem     1024-blocks     Used Available Capacity Mounted on
udev               4000000        0   4000000       0% /dev
tmpfs               800000     1000    799000       1% /run
/dev/sda1         41000000 20000000  21000000      49% /
/dev/sda15          106858     6186    100672       6% /boot/efi
/dev/loop0           65000    65000         0     100% /snap/core/1
/dev/sdb1        103000000 10000000  93000000      10% /data
/dev/sdc1         62000000  1000000  61000000       2% /media/usb stick
"""


def test_df_mac_keeps_real_disks_once():
    ds = sample.parse_df(MAC_DF)
    assert [(d.id, d.external) for d in ds] == [
        ("main", False),
        ("volumes-my-shared-files", True),
        ("volumes-backup", True),
    ]
    assert ds[0].label == "Main disk" and round(ds[0].free_gb) == 171
    assert ds[2].label == "Backup"


def test_df_linux_skips_pseudo_boot_and_snap():
    ds = sample.parse_df(LINUX_DF)
    assert [d.mount for d in ds] == ["/", "/data", "/media/usb stick"]
    assert [d.external for d in ds] == [False, False, True]


def test_disk_of_picks_the_longest_mount():
    ds = sample.parse_df(MAC_DF)
    assert sample.disk_of("/Volumes/Backup/work", ds).id == "volumes-backup"
    assert sample.disk_of("/Users/x/ws", ds).id == "main"


PS = """    1     0     0  23664   2.6 03-02:00:30 /sbin/launchd
  500     1   501 409600  55.0    01:02:03 /Applications/Simulator.app/Contents/MacOS/Simulator -x
  501   500   501   2048   0.1       00:05 /usr/bin/python3 -m pytest tests --token=abc
  bad line
"""


def test_ps_parse_keeps_names_not_arguments():
    ps = sample.parse_ps(PS)
    assert [p.pid for p in ps] == [1, 500, 501]
    assert ps[1].name == "Simulator" and ps[1].age_s == 3723 and ps[1].rss_mb == 400.0
    assert ps[2].name == "python3" and ps[2].age_s == 5
    assert "token" not in repr(ps[2])  # arguments are never in the repr / stored


def test_etime_forms():
    assert sample.parse_etime("05") is None
    assert sample.parse_etime("01:05") == 65
    assert sample.parse_etime("1-00:00:01") == 86401


def test_meminfo_and_psi():
    total, avail, level, swap = sample.parse_meminfo(
        "MemTotal: 16000000 kB\nMemFree: 1000000 kB\nMemAvailable: 4000000 kB\nSwapTotal: 2000000 kB\nSwapFree: 1000000 kB\n",
        "some avg10=12.50 avg60=1.0 avg300=0 total=1\n",
    )
    assert round(total, 1) == 15.3 and round(avail, 1) == 3.8 and level == "warn" and round(swap, 2) == 0.95


def test_mac_memory():
    total, avail, level, swap = sample.parse_mac_memory(
        "21474836480\n26\n2\ntotal = 2048.00M  used = 1024.00M  free = 1024.00M  (encrypted)\n"
    )
    assert total == 20.0 and round(avail, 1) == 5.2 and level == "warn" and swap == 1.0
    s = Sample(
        t=0,
        cores=4,
        cpu_pct=1,
        load=(8, 1, 1),
        memory_total_gb=20,
        memory_available_gb=5.2,
        pressure_level=level,
        swap_used_gb=swap,
        disks=[],
        procs=[],
    )
    assert s.memory_pct == 74.0 and s.load_per_core == 2.0


def test_cpu_on_mac_sums_ps(monkeypatch):
    monkeypatch.setattr(sample, "MAC", True)
    m = sample.CpuMeter()
    procs = [Proc(1, 0, 0, 1, 150.0, 1, "a"), Proc(2, 0, 0, 1, 50.0, 1, "b")]
    assert m.read(procs, 4) == 50.0
    assert m.read([Proc(1, 0, 0, 1, 900.0, 1, "a")], 4) == 100.0


# ---------------------------------------------------------------- launch records

NOW = 1_000_000.0


def P(pid, ppid, name, age=100.0, uid=None, rss=100.0, args=""):
    import os

    return Proc(
        pid, ppid, os.getuid() if uid is None and hasattr(os, "getuid") else uid, rss, 1.0, age, name, args or name
    )


def test_programs_below_a_live_run_are_recorded_and_outlive_it():
    table = [P(10, 1, "claude"), P(11, 10, "bash"), P(12, 11, "Simulator"), P(20, 1, "Simulator")]
    runs = [{"ticket": "t_abc123", "run": "r1", "roots": [10]}]
    ow = owned.update({}, runs, table, NOW)
    assert {r["pid"] for r in ow.values()} == {11, 12}
    assert all(r["ticket"] == "t_abc123" for r in ow.values())
    # the run ends; its Simulator is now a child of launchd: still known, marked ended
    table2 = [P(12, 1, "Simulator", age=160.0), P(20, 1, "Simulator", age=160.0)]
    ow2 = owned.update(ow, [], table2, NOW + 60)
    assert [r["pid"] for r in ow2.values()] == [12] and next(iter(ow2.values()))["run_ended"] == NOW + 60


def test_a_reused_pid_is_not_the_same_program():
    table = [P(10, 1, "claude"), P(12, 10, "Simulator", age=100.0)]
    ow = owned.update({}, [{"ticket": "t_abc123", "run": "r1", "roots": [10]}], table, NOW)
    reused = [P(12, 1, "Simulator", age=5.0)]  # same pid, started much later
    assert owned.update(ow, [], reused, NOW + 60) == {}


def test_protected_programs():
    helpers = {10}
    assert owned.protected(P(1, 0, "launchd"), helpers)
    assert owned.protected(P(10, 1, "claude"), helpers).startswith("the helper itself")
    assert owned.protected(P(30, 1, "Finder"), helpers) == "on the never list"
    assert owned.protected(P(31, 1, "python3", args="python3 -m orch_monitor run"), helpers) == "orch itself"
    assert owned.protected(P(32, 1, "CoreSimulatorService"), helpers)
    assert owned.protected(P(33, 1, "Simulator", uid=12345), helpers) == "another user's"
    assert owned.protected(P(34, 1, "Simulator"), helpers) is None


# ---------------------------------------------------------------- targets


def _ctx(procs, ow, disks=(), history=(), helpers=1):
    s = Sample(
        t=NOW,
        cores=4,
        cpu_pct=10.0,
        load=(1, 1, 1),
        memory_total_gb=16,
        memory_available_gb=8,
        pressure_level="normal",
        swap_used_gb=0,
        disks=list(disks),
        procs=procs,
    )
    return targets.Ctx(
        sample=s, now=NOW, owned=ow, helper_pids={10}, helpers=helpers, history=list(history), orch_disk="main"
    )


def test_program_rule_groups_by_starter_ticket_and_skips_unowned():
    table = [P(10, 1, "claude"), P(12, 10, "Simulator"), P(13, 10, "Simulator"), P(20, 1, "Simulator")]
    ow = owned.update({}, [{"ticket": "t_abc123", "run": "r1", "roots": [10]}], table, NOW)
    r = rules.validate(
        {
            "id": "r_aaaaaa11",
            "title": "s",
            "watch": {"programs": "Simulator"},
            "when": {"metric": "count", "over": 1},
            "then": {"do": "stop"},
        }
    )
    tg = targets.build(r, _ctx(table, ow))
    assert len(tg) == 1 and tg[0]["ticket"] == "t_abc123" and tg[0]["values"]["count"] == 2
    assert {m["pid"] for m in tg[0]["members"]} == {12, 13}  # pid 20 is the person's own Simulator


def test_leftover_counts_only_after_ten_minutes():
    table = [P(12, 1, "Simulator")]
    ow = {
        "12:x": {
            "pid": 12,
            "start": NOW - 100,
            "ticket": "t_abc123",
            "run": "r1",
            "name": "Simulator",
            "run_ended": NOW - 60,
        }
    }
    r = next(x for x in rules.builtins() if x["id"] == "b-leftover-programs")
    assert targets.build(r, _ctx(table, ow)) == []  # ended a minute ago: not yet
    ow["12:x"]["run_ended"] = NOW - 700
    tg = targets.build(r, _ctx(table, ow))
    assert tg[0]["values"]["leftover"] == 1 and tg[0]["ticket"] == "t_abc123"


def test_days_to_full_only_when_steady():
    hist = [{"t": NOW - 3600 * 5 + i * 600, "disks": {"main": 50 - i * 0.05}} for i in range(30)]
    d = targets.days_to_full(hist, "main", 48.5, NOW)  # 0.3 GB an hour: about 6.7 days
    assert d is not None and 5 < d < 9
    noisy = [{"t": NOW - 3600 * 5 + i * 600, "disks": {"main": 50 + (5 if i % 2 else -5)}} for i in range(30)]
    assert targets.days_to_full(noisy, "main", 50.0, NOW) is None
    assert targets.days_to_full(hist[:5], "main", 35.0, NOW) is None  # too few points
    growing = [{"t": NOW - 3600 * 5 + i * 600, "disks": {"main": 30 + i}} for i in range(30)]
    assert targets.days_to_full(growing, "main", 60.0, NOW) is None


def test_disk_targets_orch_external_all():
    ds = [Disk("main", "/", "Main disk", False, 400, 30), Disk("volumes-b", "/Volumes/B", "B", True, 900, 100)]
    r = rules.validate(
        {
            "id": "r_aaaaaa12",
            "title": "d",
            "watch": {"disk": "external"},
            "when": {"metric": "free_gb", "under": 200},
            "then": {"do": "tell"},
        }
    )
    assert [t["key"] for t in targets.build(r, _ctx([], {}, ds))] == ["disk:volumes-b"]
    r["watch"] = {"disk": "*"}
    assert len(targets.build(r, _ctx([], {}, ds))) == 2
    r["watch"] = {"disk": "orch"}
    assert targets.build(r, _ctx([], {}, ds))[0]["values"]["free_gb"] == 30


@pytest.mark.skipif(os.name == "nt", reason="ps etime is the macOS/Linux path")
def test_still_same_holds_when_the_clock_is_moved(monkeypatch):
    """The start seen in the sample and the start checked before a signal use the same clock (clock jobs, NTP)."""
    shifted = time.time() + 3 * 86400
    monkeypatch.setattr(owned.time, "time", lambda: shifted)
    me = next(p for p in sample.processes() if p.pid == os.getpid())
    start = owned.started_at(me, shifted)
    assert owned.still_same(os.getpid(), start)
    assert not owned.still_same(os.getpid(), start - 3600)


def test_a_failed_program_list_is_unknown_not_empty(monkeypatch):
    """ps failing or taking too long gives no output: the sample says the list is unknown."""
    if sample.WINDOWS:
        pytest.skip("ps is not used on Windows")
    monkeypatch.setattr(sample, "_out", lambda argv, timeout=10: "")
    assert sample.read_processes() is None and sample.processes() == []
    smp = sample.take()
    assert smp.procs == [] and smp.procs_ok is False
    assert sample.take(with_procs=False).procs_ok is True  # not asked for is not a failure
