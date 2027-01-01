"""ORCH-6815: fseventsd, the macOS service that notes file changes, grew to 7.4 GB in 5.5 days. One plain card tells."""

from orch_monitor import cli, rules
from orch_monitor.sample import Proc

from .test_engine import T0, env, smp, tick  # noqa: F401 - env is a fixture

REAL = "/System/Library/Frameworks/CoreServices.framework/Versions/A/Frameworks/FSEvents.framework/Versions/A/Support/fseventsd"


def _service(gb, args=REAL):
    return [Proc(105, 1, 0, gb * 1024, 95.0, 9e5, "fseventsd", args)]


def _cards(e):
    return [r for r in cli.needs_rows(e["root"]) if r["title"].startswith("A macOS service uses")]


def test_only_the_systems_own_service_is_measured():
    assert smp(T0, procs=_service(7.4)).file_events_gb == 7.4
    assert smp(T0, procs=_service(7.4, "/Users/me/fseventsd")).file_events_gb is None
    assert smp(T0, procs=_service(7.4, "tail -f " + REAL + ".log")).file_events_gb is None
    assert smp(T0).file_events_gb is None  # Linux, Windows


def test_over_1_gb_for_10_minutes_is_one_card_and_it_ends_after_a_restart(env):  # noqa: F811
    for i in range(9):
        tick(env, T0 + i * 60, procs=_service(1.5))
    assert not _cards(env)  # not yet 10 minutes
    for i in range(9, 40):
        doc = tick(env, T0 + i * 60, procs=_service(1.5))
    (card,) = _cards(env)
    assert card["text"] == (
        "This computer: 1.5 GB held by the macOS service that notes file changes. "
        "Restart it when it suits you: that frees the memory."
    )
    assert card["title"] == "A macOS service uses 1.5 GB of memory. Restart this computer when it suits you"
    assert card["own_line"] is True  # Home folds other alerts without a button as "nothing to do"
    assert "actions" not in card and "phone" not in card
    assert not doc["holding"] and not env["signals"]  # it holds no helper and stops nothing
    for i in range(40, 60):
        tick(env, T0 + i * 60, procs=_service(0.01))
    assert not _cards(env)


def test_normal_size_and_no_such_service_say_nothing(env):  # noqa: F811
    for i in range(20):
        tick(env, T0 + i * 60, procs=_service(0.02) if i % 2 else ())
    assert not _cards(env)


def test_the_rule_is_on_and_the_person_can_turn_it_off():
    assert {r["id"]: r["state"] for r in rules.builtins()}["b-file-events"] == "on"
    off = rules.builtins({"b-file-events": {"state": "off"}})
    assert {r["id"]: r["state"] for r in off}["b-file-events"] == "off"
