"""ORCH-6304: "Disk full within 2 days" stayed for three days after the disk stopped filling."""

from orch_monitor import judge, rules, targets
from orch_monitor.sample import Disk

NOW = 1_800_000_000.0
RULE = next(r for r in rules.builtins() if r["id"] == "b-disk-full-soon")


def _look(free_at, total: float = 394.0, ep: dict | None = None, hours: int = 6):
    """One look of the built-in rule at a disk whose free GB `h` hours ago was free_at(h)."""
    history = [{"t": NOW - m * 60, "disks": {"main": free_at(m / 60)}} for m in range(hours * 60, 0, -1)]
    ctx = targets.Ctx(sample=None, now=NOW, history=history)
    d = Disk("main", "/", "Main disk", False, total, free_at(0))
    value = targets.disk_values(d, ctx)["days_to_full"]
    eased = targets.disk_eases(d, ctx, "main")["days_to_full"]
    return judge.step(RULE, value, ep, NOW, eased=eased)


def _warning() -> dict:
    return {"firing": True, "since": NOW - 90000, "fired_at": NOW - 90000, "value": 0.3, "spoke_value": 0.3}


def test_losing_2_gb_in_4_hours_shows_no_warning():
    for free in (142.0, 60.0):  # roomy (36 %) and tight (15 %)
        event, ep = _look(lambda h, free=free: free + h * 0.5)
        assert event is None and not ep["firing"] and ep["since"] is None


def test_really_filling_within_2_days_still_warns():
    event, ep = _look(lambda h: 40 + h * 2)  # 48 GB a day with 40 GB left
    assert event is None and ep["since"] == NOW
    ep["since"] = NOW - RULE["when"]["for"]
    event, ep = _look(lambda h: 40 + h * 2, ep=ep)
    assert event == "fire" and ep["firing"]


def test_an_old_warning_ends_once_the_disk_stops_filling():
    for free_at, total in (
        (lambda h: 142.0 + h * 0.5, 394.0),  # roomy again (the 26 Dec case)
        (lambda h: 40.0, 394.0),  # tight but flat
        (lambda h: 40.0 - h * 0.1, 394.0),  # tight, shrinking slowly and steadily
        (lambda h: 40.0 + (3 if int(h * 60) % 2 else -3), 394.0),  # tight and jumpy, going nowhere
    ):
        event, ep = _look(free_at, total, ep=_warning())
        assert event == "clear" and not ep["firing"] and "value" not in ep


def test_an_unsteady_line_near_the_limit_keeps_the_warning():
    event, ep = _look(lambda h: 3.0 + h * 0.03 + (2 if int(h * 60) % 2 else -2), ep=_warning())  # about 4 days
    assert event is None and ep["firing"]


def test_a_warning_stays_while_nothing_is_known():
    event, ep = _look(lambda h: 40.0, ep=_warning(), hours=0)  # a fresh start: no history yet
    assert event is None and ep["firing"]
