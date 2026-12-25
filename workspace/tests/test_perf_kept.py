"""The perf check's rows for what the browser keeps (e2e/perf/check_limits.py, ORCH-5752): a page that never
gives its rows back fails the check, although every page still opens fast. The numbers of LEAKS were measured
on 24 Dec."""

from __future__ import annotations

from test_perf_idle_cpu import _check_limits, _cmds, _limits

LEAKS = {
    "visits": 5,
    "before": {"nodes": 1600, "listeners": 317},
    "after": {"nodes": 61973, "listeners": 5670},
}
CLEAN = {"visits": 5, "before": {"nodes": 1600, "listeners": 317}, "after": {"nodes": 1920, "listeners": 330}}


def test_a_page_that_keeps_its_old_lists_fails_with_both_numbers():
    mod, lim = _check_limits(), _limits()
    assert mod.check(lim, _cmds(lim), {"rows": [], "kept": LEAKS})[1] == [
        "The page holds 38.7 times the nodes after 5 visits of Tickets: "
        "1600 before, 61973 after (limit 2 times)",
        "The page holds 17.9 times the listeners after 5 visits of Tickets: "
        "317 before, 5670 after (limit 2 times)",
    ]


def test_a_page_that_gives_them_back_passes_and_shows_its_rows():
    mod, lim = _check_limits(), _limits()
    lines, bad = mod.check(lim, _cmds(lim), {"rows": [], "kept": CLEAN})
    assert bad == []
    assert "| Nodes the page holds after 5 visits of Tickets | 1.2 times | 2 times |" in lines


def test_a_small_home_is_not_failed_for_little_and_one_kept_list_is():
    mod, lim = _check_limits(), _limits()
    home = {"nodes": 700, "listeners": 314}
    little = {"visits": 5, "before": home, "after": {"nodes": 1500, "listeners": 330}}
    one_list = {"visits": 5, "before": home, "after": {"nodes": 10531, "listeners": 512}}
    assert mod.check(lim, _cmds(lim), {"rows": [], "kept": little})[1] == []
    assert len(mod.check(lim, _cmds(lim), {"rows": [], "kept": one_list})[1]) == 1


def test_a_measurement_without_it_passes_and_one_that_failed_does_not():
    mod, lim = _check_limits(), _limits()
    assert mod.check(lim, _cmds(lim), {"rows": []})[1] == []
    failed = {"visits": 5, "err": "Timeout"}
    assert mod.check(lim, _cmds(lim), {"rows": [], "kept": failed})[1] == [
        "Kept after 5 visits of Tickets could not be measured: Timeout"
    ]


def test_the_better_of_two_measurements_counts():
    mod = _check_limits()
    for one, two in ((LEAKS, CLEAN), (CLEAN, LEAKS), ({"visits": 5, "err": "Timeout"}, CLEAN)):
        assert mod.better({}, {"rows": [], "kept": one}, {}, {"rows": [], "kept": two})[1]["kept"] == CLEAN
