"""Other computers (ORCH-3578): fixed read-only probes over SSH and winvm, recorded answers, the same rules there,
down computers quiet their other alerts, production only warns, nothing is ever written on the other side."""

import json
import os
import sys
import time
from pathlib import Path

import jsonschema
import pytest

from orch_monitor import api, cli, loop, remote, rules, store
from orch_monitor.sample import Disk, Sample

FIX = Path(__file__).resolve().parent / "fixtures"
CONTRACTS = Path(__file__).resolve().parents[3] / "contracts" / "addons" / "monitor"
T0 = 2_000_000_000.0


# ---------------------------------------------------------------- parsing recorded answers


def test_linux_probe_answer_of_the_relay_server_reads_as_a_sample():
    s = remote.parse_linux((FIX / "probe-linux-vps.txt").read_text(), T0)
    assert s.cores == 4
    assert s.cpu_pct == 0.0  # two /proc/stat lines one second apart: idle the whole time
    assert s.load == (0.0, 0.04, 0.0)
    assert 15 < s.memory_total_gb < 16 and 13 < s.memory_available_gb < 14
    assert s.pressure_level == "normal"
    assert [d.mount for d in s.disks] == ["/"]  # /boot, tmpfs, container overlays are not disks a person means
    assert s.disks[0].id == "main" and round(s.disks[0].free_gb) == 110
    assert s.procs and all(p.args == "" for p in s.procs)  # names only, never command lines


def test_windows_probe_answer_of_a_clone_reads_as_a_sample():
    s = remote.parse_windows((FIX / "probe-windows-clone.txt").read_text(), T0)
    assert s.cores == 4 and s.cpu_pct == 100
    assert s.load is None  # Windows has no load average
    assert [(d.id, d.label, d.external) for d in s.disks] == [("main", "C:", False)]
    assert round(s.memory_total_gb) == 8 and s.memory_pct is not None
    assert len(s.procs) == 30


def test_windows_answer_with_one_volume_as_an_object_and_a_usb_stick():
    vol = {"letter": "C", "type": "Fixed", "label": "", "size": 64 * 1024**3, "free": 10 * 1024**3}
    usb = {"letter": "E", "type": "Removable", "label": "STICK", "size": 32 * 1024**3, "free": 30 * 1024**3}
    base = {"schema": "orch.monitor.probe.windows/1", "cores": 2, "cpu_pct": 5, "memory_total_kb": 4 * 1024**2,
            "memory_free_kb": 1024**2, "procs": {"pid": 4, "name": "System", "ws": 1024}}  # fmt: skip
    s = remote.parse_windows("@@json " + json.dumps({**base, "volumes": vol}), T0)
    assert [d.id for d in s.disks] == ["main"] and len(s.procs) == 1
    s = remote.parse_windows("@@json " + json.dumps({**base, "volumes": [vol, usb]}), T0)
    assert [(d.id, d.external) for d in s.disks] == [("main", False), ("e", True)]


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "1e999"])
def test_a_remote_nan_or_infinity_shows_as_unknown_and_the_status_json_stays_valid(bad, monkeypatch):
    # ORCH-3690: one remote computer's NaN broke /api/status and /api/page for every computer
    from orch_monitor import server

    win = (
        '@@json {"schema": "orch.monitor.probe.windows/1", "cores": 2, "cpu_pct": %s, "memory_total_kb": %s,'
        ' "memory_free_kb": 1024, "volumes": {"letter": "C", "type": "Fixed", "size": %s, "free": %s},'
        ' "procs": {"pid": 4, "name": "System", "ws": %s}}'
    ) % ((bad,) * 5)
    w = remote.parse_windows(win, T0)
    assert w.cpu_pct is None and w.memory_total_gb is None and w.disks == []
    assert w.procs[0].rss_mb == 0
    lin_text = (FIX / "probe-linux-vps.txt").read_text()
    sec = remote._sections(lin_text)
    swapped = lin_text.replace(sec["load"].strip(), f"{bad.lower()} {bad.lower()} {bad.lower()}", 1)
    assert remote.parse_linux(swapped, T0).load is None
    body = {"computers": [{"cpu_pct": float("nan"), "load": [float("inf"), 1.0]}], "x": float("-inf")}

    def refuse(tok):
        raise AssertionError(f"{tok} is not JSON")

    doc = json.loads(server._json(body), parse_constant=refuse)  # like the page's JSON.parse
    assert doc == {"computers": [{"cpu_pct": None, "load": [None, 1.0]}], "x": None}


@pytest.mark.parametrize(
    "text",
    ["", "@@os\nLinux\n@@cores\n4\n", "Permission denied\n", "@@json {not json", '@@json {"schema": "other"}'],
)
def test_a_cut_or_foreign_answer_is_a_probe_error_never_numbers(text):
    with pytest.raises(remote.ProbeError):
        remote.parse_linux(text, T0) if not text.startswith("@@json") else remote.parse_windows(text, T0)


# ---------------------------------------------------------------- the fixed commands


def test_ssh_command_is_fixed_read_only_and_never_asks_for_a_password():
    argv = remote.ssh_argv("hostinger")
    joined = " ".join(argv)
    for opt in ("BatchMode=yes", "StrictHostKeyChecking=yes", "ConnectTimeout=10"):
        assert opt in joined
    assert argv[-3:-1] == ["--", "hostinger"]  # the alias can never be read as an ssh option
    assert argv[-1] == f"sh -c '{remote.LINUX_PROBE}'"
    assert "'" not in remote.LINUX_PROBE  # nothing in the probe can close the quote
    probe = remote.LINUX_PROBE.replace("2>/dev/null", "")  # the only redirect: errors thrown away
    for word in ("rm ", "kill", ">", "mv ", "tee", "curl", "wget"):
        assert word not in probe  # read only: no write, no signal, no network


def test_windows_probe_script_only_reads():
    text = (remote.PROBES / "windows.ps1").read_text()
    for word in (
        "Stop-Process",
        "Remove-Item",
        "Set-",
        "New-Item",
        "Invoke-WebRequest",
        "Start-Process",
        "CommandLine",
    ):
        assert word not in text


@pytest.mark.parametrize(
    "reach",
    ["ssh:-oProxyCommand=touch /tmp/x", "ssh:", "ssh:host name", "ftp:host", "ssh:host;rm", "winvm:$(x)", "ssh:a'b"],
)
def test_a_reach_that_could_be_an_option_or_a_shell_word_is_refused(reach):
    with pytest.raises(ValueError):
        remote.clean_entry({"name": "relay", "reach": reach})


@pytest.mark.parametrize("name", ["this", "others", "Relay", "", "-x", "a" * 41])
def test_bad_computer_names_are_refused(name):
    with pytest.raises(ValueError):
        remote.clean_entry({"name": name, "reach": "ssh:relay"})


def test_run_capped_cuts_long_answers_and_slow_ones():
    rc, out, err = remote.run_capped([sys.executable, "-c", "print('x' * 5000)"], timeout=10, cap=1000)
    assert (rc, out) == (-2, "") and "too long" in err
    rc, out, err = remote.run_capped([sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.5)
    assert rc == -3 and "in time" in err
    rc, out, _ = remote.run_capped([sys.executable, "-c", "print('ok')"], timeout=10)
    assert rc == 0 and out.strip() == "ok"


@pytest.mark.skipif(os.name == "nt", reason="winvm is a bash script, used on macOS and Linux")
def test_run_capped_also_ends_what_the_command_started():
    """ORCH-5503: a killed script left its child with the output open, and the look waited for that child."""
    t0 = time.monotonic()
    rc, _, err = remote.run_capped(["sh", "-c", "sleep 8; echo x"], timeout=0.5)
    assert rc == -3 and "in time" in err
    assert time.monotonic() - t0 < 4


def test_a_stopped_vm_is_never_started_or_run(monkeypatch):
    calls = []
    monkeypatch.setattr(remote, "winvm_state", lambda clone: "stopped")
    monkeypatch.setattr(remote, "run_capped", lambda *a, **k: calls.append(a) or (0, "", ""))
    look = remote.probe({"name": "win", "reach": "winvm:win-develop", "kind": "vm", "production": False}, T0)
    assert look["state"] == "stopped" and "never starts" in look["error"]
    assert calls == []


def test_a_running_clone_is_read_with_the_fixed_script(monkeypatch):
    calls = []
    monkeypatch.setattr(remote, "winvm_state", lambda clone: "running")
    monkeypatch.setattr(remote.shutil, "which", lambda n: f"/bin/{n}")
    answer = (FIX / "probe-windows-clone.txt").read_text()
    monkeypatch.setattr(remote, "run_capped", lambda argv, t, **k: calls.append(argv) or (0, answer, ""))
    look = remote.probe({"name": "win", "reach": "winvm:o1127", "kind": "vm", "production": False}, T0)
    assert look["state"] == "up" and look["os"] == "Windows"
    assert calls == [["/bin/winvm", "run", "o1127", str(remote.PROBES / "windows.ps1")]]


def test_ssh_errors_are_one_short_line_through_the_secret_hider(monkeypatch):
    monkeypatch.setattr(remote.shutil, "which", lambda n: f"/usr/bin/{n}")
    secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    monkeypatch.setattr(
        remote, "run_capped", lambda argv, t, **k: (255, "", f"debug\nHost key verification failed {secret}\n")
    )
    look = remote.probe({"name": "relay", "reach": "ssh:relay", "kind": "server", "production": True}, T0)
    assert look["state"] == "down" and "Host key verification failed" in look["error"]
    assert secret not in look["error"]


# ---------------------------------------------------------------- rules on other computers


def _rule(**kw):
    base = {"id": "r_abcdef12", "title": "t", "computer": "relay", "watch": {"computer": "this"},
            "when": {"metric": "memory_pct", "over": 90}, "then": {"do": "tell"}}  # fmt: skip
    return {**base, **kw}


def test_rules_on_other_computers_warn_and_suggest_only():
    assert rules.validate(_rule())["computer"] == "relay"
    assert rules.validate(_rule(computer="others", watch={"disk": "*"}, when={"metric": "free_pct", "under": 10}))
    with pytest.raises(rules.RuleError, match="warn and suggest"):
        rules.validate(_rule(then={"do": "hold_starts"}))
    with pytest.raises(rules.RuleError, match="computer or its disks"):
        rules.validate(_rule(watch={"programs": "python", "started_by": "anyone"}, when={"metric": "count", "over": 9},
                            then={"do": "stop"}, wide=True))  # fmt: skip
    with pytest.raises(rules.RuleError):
        rules.validate(_rule(computer="Bad Name"))


def test_builtin_rules_for_other_computers_only_tell_and_fit_the_contract():
    schema = json.loads((CONTRACTS / "rule.schema.json").read_text())
    others = [r for r in rules.builtins() if r["computer"] != "this"]
    assert {r["id"] for r in others} >= {"b-others-down", "b-others-memory", "b-others-disk"}
    for r in others:
        assert r["then"]["do"] == "tell"
        jsonschema.validate(r, schema)


# ---------------------------------------------------------------- the loop with fake computers


def here(t):
    return Sample(t, 4, 20.0, (1.0, 1.0, 1.0), 16.0, 8.0, "normal", 0.0,
                  [Disk("main", "/", "Main disk", False, 400.0, 200.0)], [])  # fmt: skip


def there(t, free=100.0, mem_avail=8.0):
    return Sample(t, 4, 10.0, (0.2, 0.2, 0.2), 16.0, mem_avail, "normal", 0.0,
                  [Disk("main", "/", "Main disk", False, 200.0, free), Disk("data", "/data", "data", False, 500.0, 400.0)],
                  [])  # fmt: skip


@pytest.fixture
def two(ws, monkeypatch):
    """This computer plus the relay server (production) and a Windows clone, all answers faked."""
    root, _ = ws
    notices = []
    from orch_monitor import act

    monkeypatch.setattr(act, "orch_call", lambda r, a, timeout=30: notices.append(a) or (0, "{}"))
    monkeypatch.setattr(act, "_send", lambda pid, force: pytest.fail("no signal may be sent"))
    monkeypatch.setattr(loop.owned, "live_runs", lambda r: [])
    monkeypatch.setattr(loop.sample, "orch_disk", lambda r, ds: ds[0] if ds else None)
    remote.add(root, {"name": "relay", "reach": "ssh:hostinger", "production": True})
    remote.add(root, {"name": "win", "reach": "winvm:o1127"})
    answers = {"relay": {"state": "up", "free": 100.0}, "win": {"state": "stopped"}}

    def fake_probe(c, now):
        a = answers[c["name"]]
        look = {"name": c["name"], "at": now, "state": a["state"]}
        if a["state"] == "up":
            look.update(sample=there(now, free=a["free"], mem_avail=a.get("mem", 8.0)), os="Linux")
        elif a["state"] == "down":
            look["error"] = "Connection timed out"
        else:
            look["error"] = "The VM is stopped; Monitor never starts it."
        return look

    mem = loop.Memory()
    mem.board = remote.Board(probe_fn=fake_probe, every_s=0)
    mem.folders = {e: {"size_gb": 0.0, "count": 0, "can_go_gb": 0.0, "measured_at": T0} for e in loop.catalogue.ALL}
    mem.folders_at = T0 + 10**6

    def tick(t):
        return loop.tick(root, mem, now=t, smp=here(t), wait_remote=True)

    return {"root": root, "answers": answers, "tick": tick, "notices": notices}


def test_every_computer_shows_its_numbers_and_every_disk(two):
    doc = two["tick"](T0)
    ids = [c["id"] for c in doc["computers"]]
    assert ids == ["this", "relay", "win"]
    relay = doc["computers"][1]
    assert relay["up"] and relay["production"] and relay["may"] == "tell" and relay["kind"] == "server"
    assert relay["reach"] == "ssh:hostinger"
    assert [d["mount"] for d in relay["disks"]] == ["/", "/data"]
    assert relay["four"]["disk_free_gb"] == 100.0 and relay["four"]["helpers"] is None
    win = doc["computers"][2]
    assert not win["up"] and win["state"] == "stopped" and win["kind"] == "vm" and win["disks"] == []
    jsonschema.validate(doc, json.loads((CONTRACTS / "status.schema.json").read_text()))
    looks = json.loads((store.base(two["root"]) / "remote.json").read_text())["looks"]
    assert "procs" not in json.dumps(looks)  # the process table is never kept, only its size
    assert not any(a["rule"].startswith("b-others") for a in doc["alerts"])  # a stopped VM is not an alarm


def test_a_nearly_full_disk_on_the_production_server_warns_and_never_acts(two):
    two["answers"]["relay"]["free"] = 10.0  # 5 % of 200 GB
    for i in range(7):
        doc = two["tick"](T0 + i * 60)
    alerts = [a for a in doc["alerts"] if a["rule"] == "b-others-disk"]
    assert [a["target"] for a in alerts] == ["disk:relay/main"]
    assert alerts[0]["do"] == "tell" and alerts[0]["computer"] == "relay" and "proposal" not in alerts[0]
    assert "relay Main disk" in doc["sentence"] or "another computer" in doc["sentence"]
    assert not doc["holding"]  # another computer never holds this computer's helpers
    two["answers"]["relay"]["free"] = 50.0
    doc = two["tick"](T0 + 8 * 60)
    assert not [a for a in doc["alerts"] if a["rule"] == "b-others-disk"]


def test_a_down_computer_quiets_its_other_alerts_and_says_it_does_not_answer(two):
    two["answers"]["relay"].update(free=10.0, mem=0.5)
    for i in range(7):
        doc = two["tick"](T0 + i * 60)
    assert {a["rule"] for a in doc["alerts"]} >= {"b-others-disk", "b-others-memory"}
    two["answers"]["relay"] = {"state": "down"}
    doc = two["tick"](T0 + 7 * 60)
    assert not [a for a in doc["alerts"] if a["rule"] in ("b-others-disk", "b-others-memory")]
    relay = doc["computers"][1]
    assert not relay["up"] and relay["problem"] == "Connection timed out" and relay["last_seen"] == api.iso(T0 + 360)
    for i in range(8, 12):
        doc = two["tick"](T0 + i * 60)
    down = [a for a in doc["alerts"] if a["rule"] == "b-others-down"]
    assert [a["target"] for a in down] == ["computer:relay"]
    two["answers"]["relay"] = {"state": "up", "free": 100.0}
    doc = two["tick"](T0 + 13 * 60)
    assert not [a for a in doc["alerts"] if a["rule"] == "b-others-down"]


def test_days_to_full_works_on_another_computers_disk(two):
    for i in range(20):
        two["answers"]["relay"]["free"] = 60.0 - i * 2.0  # 2 GB a 5 minutes, under 25% free of 200 GB at the end
        doc = two["tick"](T0 + i * 300)
    d = doc["computers"][1]["disks"][0]
    assert d["days_to_full"] is not None and d["days_to_full"] < 2


def test_a_read_only_look_shows_the_last_looks_without_reaching_out(two, monkeypatch):
    import time

    two["tick"](time.time() - 30)
    monkeypatch.setattr(remote, "probe", lambda *a, **k: pytest.fail("a read-only look never probes"))
    monkeypatch.setattr(api.store, "now_doc", lambda r: None)
    doc = api.snapshot(two["root"])
    assert [c["id"] for c in doc["computers"]] == ["this", "relay", "win"]
    assert doc["computers"][1]["up"]


def test_an_old_look_shows_no_numbers_as_if_they_were_live(two, monkeypatch):
    import time

    two["tick"](time.time() - 3600)
    monkeypatch.setattr(api.store, "now_doc", lambda r: None)
    relay = api.snapshot(two["root"])["computers"][1]  # an hour old
    assert not relay["up"] and relay["state"] == "unknown" and relay["disks"] == []
    assert "orch monitor start" in relay["problem"]


# ---------------------------------------------------------------- CLI


def test_cli_add_check_list_remove(ws, monkeypatch, capsys):
    root, _ = ws
    monkeypatch.setattr(
        remote, "probe", lambda c, now=None: {"name": c["name"], "at": T0, "state": "up", "sample": there(T0)}
    )
    assert cli.main(["computer", "add", "relay", "--ssh", "hostinger", "--production", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["computer"] == {"name": "relay", "reach": "ssh:hostinger", "kind": "server", "production": True}
    assert "procs" not in json.dumps(out)
    assert cli.main(["computer", "add", "relay", "--ssh", "other"]) == 2
    assert "already" in capsys.readouterr().err
    assert cli.main(["computer", "add", "bad", "--ssh=-oProxyCommand=x"]) == 2
    capsys.readouterr()
    jsonschema.validate(
        json.loads(remote.path(root).read_text()), json.loads((CONTRACTS / "computers.schema.json").read_text())
    )
    assert cli.main(["computer", "check", "relay"]) == 0
    assert "It answers" in capsys.readouterr().out
    assert cli.main(["computers"]) == 0
    assert "relay (production): Processor" in capsys.readouterr().out
    assert cli.main(["rule", "add", "--computer", "relay", "--watch", "disk:*", "--when", "free_pct<15 for 5m",
                     "--then", "tell", "--by", "human:test"]) == 0  # fmt: skip
    assert cli.main(["rule", "add", "--computer", "relay", "--watch", "computer", "--when", "memory_pct>90",
                     "--then", "hold_starts", "--by", "human:test"]) == 2  # fmt: skip
    assert "warn and suggest" in capsys.readouterr().err
    assert cli.main(["computer", "remove", "relay"]) == 0
    assert remote.load(root)[0] == []
    assert cli.main(["computer", "check", "relay"]) == 2


def test_a_broken_computers_file_is_plain_words_not_a_crash(ws):
    root, _ = ws
    store.write_json(
        remote.path(root), {"computers": [{"name": "ok", "reach": "ssh:ok"}, {"name": "x", "reach": "nope"}]}
    )
    comps, bad = remote.load(root)
    assert [c["name"] for c in comps] == ["ok"] and bad and "Say how Monitor reaches it" in bad[0]


# ---------------------------------------------------------------- Home: its own line and the Health chip (ORCH-4922)


def _chip(root, now):
    blocks = cli.health_doc(root, now=now)["blocks"]
    return (blocks[0]["items"][0]["label"], blocks[0]["items"][0]["tone"]) if blocks else None


@pytest.fixture
def home(two, monkeypatch):
    """`two` with Home reading the document of the last look."""
    last = {}

    def look(minute):
        last["doc"] = two["tick"](T0 + minute * 60)
        return last["doc"]

    monkeypatch.setattr(api, "status", lambda r, every_s=None: last["doc"])
    return {**two, "look": look}


def test_home_names_the_computer_that_does_not_answer_and_since_when(home):
    root = home["root"]
    home["look"](0)
    assert _chip(root, T0) == ("Computers: 1 of 1 answers, 1 off", "good")  # the switched-off VM is not counted
    home["answers"]["relay"] = {"state": "down"}
    home["look"](1)
    assert cli.needs_rows(root) == [] and _chip(root, T0 + 60)[1] == "good"  # one missed look is no news
    for i in range(2, 6):
        home["look"](i)
    (row,) = cli.needs_rows(root)
    assert row["title"] == "relay does not answer" and row["own_line"] is True and "actions" not in row
    assert row["since"] == api.iso(T0 + 60)  # the first look without an answer, not when the rule spoke
    schema = json.loads((CONTRACTS.parents[1] / "needs.schema.json").read_text())
    jsonschema.validate([row], schema)
    assert _chip(root, T0 + 300) == ("Computers: 0 of 1 answer, 1 off", "warn")
    home["answers"]["relay"] = {"state": "up", "free": 100.0}
    doc = home["look"](7)
    assert cli.needs_rows(root) == [] and _chip(root, T0 + 420) == ("Computers: 1 of 1 answers, 1 off", "good")
    assert "down_since" not in doc["computers"][1]


def test_since_when_goes_on_when_monitor_starts_again(home, monkeypatch):
    home["answers"]["relay"] = {"state": "down"}
    for i in range(5):
        home["look"](i)
    mem = loop.Memory()
    mem.board = remote.Board(probe_fn=lambda c, now: {"name": c["name"], "at": now, "state": "down"}, every_s=0)
    doc = loop.tick(home["root"], mem, now=T0 + 400, smp=here(T0 + 400), wait_remote=True)
    assert doc["computers"][1]["down_since"] == api.iso(T0)
    later = T0 + 400 + 86400  # Monitor was off for a day: it says only what it saw itself
    mem2 = loop.Memory()
    mem2.board = remote.Board(probe_fn=mem.board.probe_fn, every_s=0)
    doc = loop.tick(home["root"], mem2, now=later, smp=here(later), wait_remote=True)
    assert doc["computers"][1]["down_since"] == api.iso(later)


def test_the_chip_waits_as_long_as_the_built_in_rule():
    rule = next(r for r in rules.builtins() if r["id"] == "b-others-down")
    assert rule["when"]["for"] == cli.HEALTH_AFTER_S


def test_two_rules_on_one_silent_computer_give_one_row(home):
    home["answers"]["relay"] = {"state": "down"}
    for i in range(5):
        doc = home["look"](i)
    (a,) = [a for a in doc["alerts"] if a["rule"] == "b-others-down"]
    doc["alerts"].append({**a, "id": "mine|computer:relay", "rule": "mine", "title": "My own"})
    assert [r["title"] for r in cli.needs_rows(home["root"])] == ["relay does not answer"]


def test_the_health_chip_says_nothing_without_other_computers_and_not_known_without_looks(ws, monkeypatch):
    root, _ = ws
    monkeypatch.setattr(api, "status", lambda r, every_s=None: pytest.fail("nothing to read"))
    assert cli.health_doc(root)["blocks"] == []
    remote.add(root, {"name": "relay", "reach": "ssh:hostinger"})
    seen = {"computers": [{"id": "this"}, {"id": "relay", "state": "unknown"}]}
    monkeypatch.setattr(api, "status", lambda r, every_s=None: seen)
    assert _chip(root, T0) == ("Computers: not known", "neutral")
    seen["computers"][1]["state"] = "stopped"
    assert _chip(root, T0) == ("Computers: off", "neutral")


def test_a_computer_shows_at_once_and_is_gone_at_once_while_the_loop_runs(ws, monkeypatch, capsys):
    """ORCH-6527: `computers` read the loop's last look only: "no other computer yet. Add one", right after adding one."""
    _root, _ = ws
    now = time.time()
    monkeypatch.setattr(
        remote, "probe", lambda c, now_=None: {"name": c["name"], "at": now, "state": "up", "sample": there(now)}
    )
    old = {"computers": [{"name": "This computer"}]}  # the loop looked before the computer was added
    monkeypatch.setattr(api, "status", lambda r, every_s=None: old)
    assert cli.main(["computer", "add", "office", "--ssh", "office"]) == 0
    capsys.readouterr()
    assert cli.main(["computers"]) == 0
    assert "office: Processor" in capsys.readouterr().out
    old["computers"].append({"name": "office", "up": False})  # it looked, and then the computer was removed
    assert cli.main(["computer", "remove", "office"]) == 0
    capsys.readouterr()
    assert cli.main(["computers"]) == 0
    assert "no other computer yet" in capsys.readouterr().out


def test_what_ssh_said_ends_with_a_full_stop_before_the_next_step():
    look = {"state": "down", "error": "ssh: Could not resolve hostname web: not known"}
    assert "not known. Check that `ssh <host>` works" in cli._look_words(look)
    assert "over SSH. Check that" in cli._look_words({**look, "error": "It did not answer over SSH."})
