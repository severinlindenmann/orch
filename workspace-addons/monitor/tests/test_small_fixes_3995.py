"""ORCH-3995: the small Monitor bugs of bug hunt round 2, one test each."""

import json
import threading
import time

import pytest

from orch_monitor import cli, remote, rules, sample, server, service, store, targets
from orch_monitor.rules import RuleError


def test_a_big_state_is_read_whole_and_trimmed_before_it_is_saved(ws):
    """1: a state.json over 2 MB was read as empty: hour limits, owned programs and pending stops were lost."""
    root, _ = ws
    vals = [[float(i), float(i)] for i in range(40)]
    st = {
        "machine_stops": [1.0, 2.0],
        "pending_stops": {"5:1": {"pid": 5, "start": 1.0, "name": "node", "force_at": 9.0}},
        "owned": {"5:1": {"ticket": "t_abcdef"}},
        "episodes": {f"r_x|k{i}": {"firing": False, "since": float(i), "vals": vals} for i in range(4000)},
        "proposals": {},
    }
    st["episodes"]["r_hot|k"] = {"firing": True, "since": 1.0, "vals": vals}
    big = json.dumps(st)
    assert len(big) > store.STATE_MAX
    (store.base(root) / "state.json").write_text(big)
    got = store.state(root)
    assert got["machine_stops"] == [1.0, 2.0] and got["pending_stops"] and got["owned"]
    store.save_state(root, got)
    p = store.base(root) / "state.json"
    assert p.stat().st_size <= store.STATE_MAX
    back = store.state(root)
    assert back["machine_stops"] == [1.0, 2.0] and back["pending_stops"] and back["owned"]
    assert back["episodes"]["r_hot|k"]["vals"] == vals, "a firing episode keeps its values"


def test_a_hand_entry_with_a_typo_survives_add_and_remove(ws):
    """4: add/remove saved only the entries load() could read: a person's entry with a typo was deleted."""
    root, _ = ws
    typo = {"name": "build", "reach": "ftp:box"}
    remote.path(root).write_text(json.dumps({"computers": [typo]}))
    remote.add(root, {"name": "relay", "reach": "ssh:hostinger"})
    assert typo in json.loads(remote.path(root).read_text())["computers"]
    assert remote.remove(root, "relay") is True
    assert json.loads(remote.path(root).read_text())["computers"] == [typo]


def test_two_adds_at_once_keep_both(ws):
    root, _ = ws
    errors = []

    def add(n):
        try:
            remote.add(root, {"name": f"box{n}", "reach": f"ssh:box{n}"})
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=add, args=(n,)) for n in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors
    assert sorted(c["name"] for c in remote.load(root)[0]) == ["box0", "box1", "box2", "box3"]


def test_a_one_shot_look_reads_the_processor(monkeypatch):
    """5: without the loop's meter the first read on Linux and Windows was always None."""
    ticks = iter([(100.0, 1000.0), (100.0, 1000.0), (150.0, 1200.0)])
    monkeypatch.setattr(sample, "MAC", False)
    monkeypatch.setattr(sample, "WINDOWS", True)
    monkeypatch.setattr(sample, "ONE_SHOT_WAIT_S", 0)
    monkeypatch.setattr(sample.CpuMeter, "_times", lambda self: next(ticks))
    m = sample.CpuMeter()
    m.prime()
    assert m.read_now([], 4) == 75.0  # the counters had not moved: read once more after the wait


def test_a_second_start_waits_for_the_first_and_takes_its_loop(ws, monkeypatch):
    """6: two starts at once spawned two loops."""
    root, _ = ws
    from orch.procs import file_lock

    seen = {"pid": None}
    monkeypatch.setattr(service, "running_pid", lambda r, clean=True: seen["pid"])
    import orch.procs

    monkeypatch.setattr(orch.procs, "service_start", lambda *a, **k: pytest.fail("the second start spawns nothing"))
    held = threading.Event()

    def first():
        with file_lock(service._dir(root.resolve()) / "start.lock", 5) as got:
            assert got
            held.set()
            time.sleep(0.3)
            seen["pid"] = 4242  # the first start's loop is up

    t = threading.Thread(target=first)
    t.start()
    held.wait(5)
    assert service.start(root) == 4242
    t.join()


def test_a_bad_api_question_gets_a_400(ws):
    """7: too many fields or a digit that is not a number raised ValueError: no answer at all."""
    root, _ = ws
    assert server.answer(root, "/api/actions", "&".join(f"a{i}=1" for i in range(9)))[0] == 400
    assert server.answer(root, "/api/actions", "limit=%C2%B2")[0] == 400
    assert server.answer(root, "/api/actions", "limit=5")[0] == 200


def test_no_free_disk_space_shows_the_warning(ws, monkeypatch):
    """8: 0.0 GB free counted as unknown (0.0 or 1e9) and showed the normal tone."""
    root, _ = ws
    four = {"cpu_pct": 1, "memory_pct": 1, "disk_free_gb": 0.0, "days_to_full": None, "helpers": 0}
    monkeypatch.setattr(cli.api, "status", lambda r: {"computers": [{"four": four}], "alerts": [], "generated_at": "2026-12-11T10:00:00Z",
                                                       "sentence": "", "tone": "ok"})  # fmt: skip
    disk = next(b for b in cli.view_doc(root)["blocks"] if b.get("label", "").startswith("Disk free"))
    assert disk.get("tone") == "warn"


def test_an_act_target_never_starts_with_a_dash(capsys):
    """9: the "--" was removed before argparse, so a target like --dir=/ was read as an option."""
    assert cli.main(["act", "stop", "--json", "--", "--dir=/"]) == 2
    assert "never starts with -" in capsys.readouterr().err


def test_a_slow_program_pattern_is_refused_and_args_are_capped():
    """10: a helper's pattern runs on every command line each tick; (a+)+$ could stall the loop."""
    base = {"id": "r_slow0001", "title": "x", "when": {"metric": "count", "over": 2}, "then": {"do": "tell"}}
    for pat in (
        "(a+)+$",
        "(x*)*",
        r"(a)\1",
        "((a+))+",
        "(a|aa)+",
        "(a?)+",
        ".*.*.*x",
        "(?x)(a+) +",
        "(?x)( (a+) ) *",
        "(?P<n>a)(?P=n)",
    ):
        with pytest.raises(RuleError):
            rules.validate({**base, "watch": {"programs": pat}})
    for pat in (
        "Simulator|simctl",
        "Simulator.*app",
        "[(+*]+x",
        r"\(a+\)+",
        "node (dev|test)",
        "(?:node|python)",
        "colou?r",
        ".",
    ):
        rules.validate({**base, "watch": {"programs": pat}})
    assert targets.ARGS_SEARCHED <= 1000


def test_the_settings_are_read_past_a_byte_order_mark(tmp_path):
    """ORCH-5500: Notepad and Windows PowerShell 5 put a byte order mark first in config.toml."""
    from orch_monitor import config

    (tmp_path / ".orch").mkdir()
    (tmp_path / ".orch" / "config.toml").write_text("[monitor]\nevery_s = 60\n", encoding="utf-8-sig")
    got, problems = config.read(tmp_path)
    assert got["every_s"] == 60 and problems == []
