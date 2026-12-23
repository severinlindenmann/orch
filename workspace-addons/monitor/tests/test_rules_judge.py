"""Rules (schema, plain-word refusals, built-ins) and the pure engine (for, hysteresis, trend, picks)."""

import json
from pathlib import Path

import jsonschema
import pytest

from orch_monitor import judge, rules
from orch_monitor.rules import RuleError

CONTRACT = Path(__file__).resolve().parents[3] / "contracts" / "addons" / "monitor"


def _rule(**kw):
    r = {
        "id": "r_ab12cd34",
        "title": "Sims",
        "watch": {"programs": "Simulator"},
        "when": {"metric": "count", "over": 2, "for": "10m"},
        "then": {"do": "stop", "pick": "oldest", "keep": 2},
    }
    r.update(kw)
    return r


def test_every_builtin_is_valid_and_matches_the_contract():
    schema = json.loads((CONTRACT / "rule.schema.json").read_text())
    for r in rules.builtins():
        jsonschema.validate(r, schema)
    ids = [r["id"] for r in rules.BUILTIN]
    assert len(ids) == len(set(ids))


def test_builtin_defaults_follow_the_owner_answers():
    by = {r["id"]: r for r in rules.builtins()}
    # q4: self-cleaning on only for finished-run test folders and temp
    on_clean = {i for i, r in by.items() if r["then"]["do"] == "clean" and r["state"] == "on"}
    assert on_clean == {"b-test-homes", "b-pytest-temp", "b-vm-run-logs"}
    assert by["b-uv-cache"]["state"] == "trying" and by["b-npm-cache"]["state"] == "trying"
    # holds: memory pressure, load, disk reserve
    assert {i for i, r in by.items() if r["then"]["do"] == "hold_starts"} == {
        "b-memory-busy",
        "b-load-busy",
        "b-disk-reserve",
    }
    # q3: no built-in stops programs by itself, but for one the owner asked for on 12 Dec (ORCH-4025): programs a
    # finished helper left behind (or that run from a deleted helper copy) are stopped gently and logged
    assert [i for i, r in by.items() if r["then"]["do"] == "stop"] == ["b-leftover-programs"]
    assert by["b-leftover-programs"]["state"] == "on"


def test_stop_and_clean_rules_start_as_a_try_run():
    assert rules.validate(_rule())["state"] == "trying"
    assert rules.validate(_rule(then={"do": "tell"}))["state"] == "on"


@pytest.mark.parametrize(
    "change, words",
    [
        ({"watch": {"programs": "("}}, "not valid"),
        ({"watch": {"nothing": 1}}, "Say what the rule watches"),
        ({"when": {"metric": "free_gb", "over": 1}}, "A programs rule measures one of"),
        ({"when": {"metric": "count", "over": 1, "under": 2}}, "exactly one threshold"),
        ({"when": {"metric": "count", "over": 1, "for": "10 minutes"}}, "not a duration"),
        ({"then": {"do": "hold_starts"}, "made_by": "agent:claude"}, "can:"),
        ({"then": {"do": "explode"}}, "then.do"),
        (
            {
                "watch": {"folders": "test-homes"},
                "when": {"metric": "count", "over": 0},
                "then": {"do": "clean", "entry": "/etc"},
            },
            "never a path",
        ),
        ({"limits": {"per_hour": 10}}, "at most 3 times an hour"),
        ({"watch": {"programs": "x", "started_by": "anyone"}}, "a person allows it wider"),
        ({"title": "<b>x</b>"}, "plain title"),
        ({"when": {"metric": "count", "over": 1, "and": 5}}, "a second number"),
        ({"when": {"metric": "count", "over": 1, "and": {"metric": "free_gb", "over": 1}}}, "measures one of"),
        ({"when": {"metric": "count", "over": 1, "and": {"metric": "cpu_pct"}}}, "exactly one threshold"),
        ({"when": {"metric": "count", "over": 1, "and": {"metric": "count", "over": 2}}}, "another number"),
        ({"when": {"metric": "count", "over": 1, "and": {"metric": "cpu_pct", "over": 2, "for": "1m"}}}, "belong"),
        ({"computer": "relay"}, "computer or its disks"),  # a program rule on another computer (ORCH-3578)
        ({"computer": "Relay Server"}, '"this", "others"'),
    ],
)
def test_bad_rules_are_refused_in_plain_words(change, words):
    with pytest.raises(RuleError, match=words):
        rules.validate(_rule(**change))


def test_helper_rules_never_hold_starts():
    r = _rule(
        watch={"computer": "this"},
        when={"metric": "memory_pct", "over": 50},
        then={"do": "hold_starts"},
        made_by="agent:claude",
    )
    with pytest.raises(RuleError, match="Only built-in rules hold"):
        rules.validate(r)


def test_wide_lets_one_rule_match_anyone():
    r = rules.validate(_rule(wide=True))
    assert r["watch"]["started_by"] == "anyone"


def test_content_hash_changes_with_what_the_rule_does():
    a = rules.validate(_rule())
    b = rules.validate(_rule(when={"metric": "count", "over": 1, "for": "10m"}))
    assert rules.content_hash(a) != rules.content_hash(b)
    assert rules.content_hash(a) == rules.content_hash({**a, "title": "other words"})


def test_cli_shorthand():
    assert rules.parse_watch("programs:Simulator|simctl") == {"programs": "Simulator|simctl"}
    assert rules.parse_watch("computer") == {"computer": "this"}
    assert rules.parse_when("count>2 for 10m") == {"metric": "count", "over": 2, "for": "10m"}
    assert rules.parse_when("free_gb<20 for 5m clear 25") == {
        "metric": "free_gb",
        "under": 20,
        "for": "5m",
        "clear": 25,
    }
    assert rules.parse_when("memory_pct>90.5 for 5m rising")["trend"] == "rising"
    with pytest.raises(RuleError):
        rules.parse_when("count is big")
    with pytest.raises(RuleError):
        rules.parse_watch("files:/etc")


def test_builtin_override_applies_and_a_bad_one_is_ignored():
    rs = {
        r["id"]: r
        for r in rules.builtins(
            {"b-disk-low": {"state": "off", "when": {"under": 22}}, "b-uv-cache": {"then": {"entry": "/"}}}
        )
    }
    assert rs["b-disk-low"]["state"] == "off" and rs["b-disk-low"]["when"]["under"] == 22
    assert rs["b-uv-cache"]["then"]["entry"] == "uv-cache"


def test_wrong_types_are_refused_in_plain_words():
    with pytest.raises(RuleError, match="limits is an object"):
        rules.validate(_rule(limits=5))
    with pytest.raises(RuleError, match="measures one of"):
        rules.validate(_rule(when={"metric": ["count"], "over": 2}))
    with pytest.raises(RuleError, match="known entries"):
        rules.validate(_rule(watch={"folders": "uv-cache"}, then={"do": "clean", "entry": ["uv-cache"]}))
    bad = []
    rs = {r["id"]: r for r in rules.builtins({"b-disk-reserve": {"limits": 5}}, bad)}
    assert rs["b-disk-reserve"]["limits"]["per_hour"] == rules.PER_HOUR_DEFAULT
    assert bad and bad[0]["file"] == "builtin.json (b-disk-reserve)"


# ---------------------------------------------------------------- judge

MEM = rules.validate(
    {
        "id": "b-mem-x",
        "title": "m",
        "watch": {"computer": "this"},
        "when": {"metric": "memory_pct", "over": 90, "for": "5m", "clear": 80},
        "then": {"do": "tell"},
    }
)


def _run(rule, seq, start=0.0, every=60.0):
    ep, events = None, []
    for i, v in enumerate(seq):
        ev, ep = judge.step(rule, v, ep, start + i * every)
        events.append(ev)
    return events, ep


def test_fires_only_after_for_and_once():
    events, ep = _run(MEM, [95, 95, 95, 95, 95, 95, 95])
    assert events[:5] == [None] * 5 and events[5] == "fire" and events[6] == "still"
    assert ep["firing"]


def test_a_blip_never_fires():
    events, _ = _run(MEM, [95, 95, 50, 95, 95, 50, 95])
    assert "fire" not in events


def test_hysteresis_clears_only_under_the_clear_level():
    events, _ = _run(MEM, [95] * 6 + [85, 85, 79])
    assert events[5] == "fire" and events[6:8] == ["still", "still"] and events[8] == "clear"


def test_missing_number_neither_fires_nor_clears():
    events, ep = _run(MEM, [95] * 6 + [None, None])
    assert events[-2:] == [None, None] and ep["firing"]


LOAD = next(r for r in rules.builtins() if r["id"] == "b-load-busy")


def _run2(seq):
    ep, events = None, []
    for i, (load, cpu) in enumerate(seq):
        ev, ep = judge.step(LOAD, load, ep, i * 60.0, cpu)
        events.append(ev)
    return events


def test_two_numbers_must_both_hold_the_whole_time():
    assert set(_run2([(2.0, 45)] * 8)) == {None}
    assert set(_run2([(0.9, 95)] * 8)) == {None}
    assert _run2([(2.0, 95)] * 6)[-1] == "fire"
    assert "fire" not in _run2([(2.0, 95)] * 4 + [(2.0, 45)] + [(2.0, 95)] * 5)  # a free minute starts the wait again


def test_either_number_back_under_its_clear_level_ends_it():
    busy = [(2.0, 95)] * 6
    assert _run2([*busy, (2.0, 60), (2.0, 50)])[-2:] == ["still", "clear"]
    assert _run2([*busy, (0.9, 95), (0.8, 95)])[-2:] == ["still", "clear"]


def test_a_missing_second_number_neither_starts_nor_breaks_nor_keeps():
    assert set(_run2([(2.0, None)] * 8)) == {None}
    assert _run2([(2.0, 95)] * 3 + [(2.0, None)] + [(2.0, 95)] * 2)[-1] == "fire"
    assert _run2([(2.0, 95)] * 6 + [(2.0, None), (0.4, None)])[-2:] == ["still", "clear"]
    # the load calm while the second number is missing: the wait starts again
    assert set(_run2([(2.0, 95)] * 3 + [(0.4, None)] + [(2.0, 95)] * 3)) == {None}


def test_the_load_rule_says_both_numbers_it_watches():
    line = rules.describe(LOAD)
    assert line == "this computer: load_per_core over 1.0 and cpu_pct over 70 for 5m -> hold_starts"
    over = {r["id"]: r for r in rules.builtins({"b-load-busy": {"when": {"over": 2}}})}["b-load-busy"]
    assert over["when"]["over"] == 2 and over["when"]["and"]["over"] == 70  # a person's own line keeps the second


def test_under_threshold_and_zero_for():
    r = rules.validate(
        {
            "id": "b-d-x",
            "title": "d",
            "watch": {"disk": "orch"},
            "when": {"metric": "free_gb", "under": 10, "clear": 12},
            "then": {"do": "tell"},
        }
    )
    events, _ = _run(r, [20, 9, 11, 12.5])
    assert events == [None, "fire", "still", "clear"]


def test_trend_rising_needed():
    r = rules.validate(
        {
            "id": "b-t-x",
            "title": "t",
            "watch": {"computer": "this"},
            "when": {"metric": "memory_pct", "over": 50, "trend": "rising"},
            "then": {"do": "tell"},
        }
    )
    events, _ = _run(r, [70, 70, 70, 70])
    assert "fire" not in events
    events, _ = _run(r, [60, 65, 70, 75])
    assert "fire" in events


def test_pick_and_keep():
    ms = [
        {"pid": 1, "start": 30, "memory_gb": 1},
        {"pid": 2, "start": 10, "memory_gb": 5},
        {"pid": 3, "start": 20, "memory_gb": 2},
    ]
    assert [m["pid"] for m in judge.pick(ms, "oldest", 2)] == [2]
    assert [m["pid"] for m in judge.pick(ms, "newest", 0)] == [1]
    assert [m["pid"] for m in judge.pick(ms, "biggest", 0)] == [2]
    assert [m["pid"] for m in judge.pick(ms, "all", 1)] == [2, 3]
    assert judge.pick(ms, "oldest", 3) == []


def test_worse_speaks_again_only_when_clearly_worse():
    _events, ep = _run(MEM, [95] * 6)
    assert not judge.worse(MEM, ep, 96)
    assert judge.worse(MEM, ep, 99.9) or judge.worse(MEM, ep, 120)


# ---------------------------------------------------------------- ORCH-3808: a wrong kind of value is a RuleError


@pytest.mark.parametrize(
    "change",
    [
        {"when": {"metric": ["x"], "over": 1}},
        {"when": {"metric": "count", "over": 1, "for": float("nan")}},
        {"when": {"metric": "count", "over": 1, "for": float("inf")}},
        {"when": {"metric": "count", "over": float("nan")}},
        {"when": {"metric": "count", "over": 5, "clear": float("nan")}},
        {"limits": 5},
        {"limits": ["per_hour"]},
        {"watch": {"programs": "Simulator", "started_by": ["anyone"]}},
        {"then": {"do": ["stop"]}},
        {"then": {"do": "stop", "pick": {"a": 1}}},
        {"state": ["on"]},
        {"tell": ["home"]},
        {"ends": {"x": 1}},
    ],
)
def test_a_wrong_kind_of_value_is_refused_in_plain_words(change):
    with pytest.raises(RuleError):
        rules.validate(_rule(**change))


def test_a_wrong_kind_in_a_builtin_change_keeps_the_builtin():
    good = {r["id"]: r for r in rules.builtins()}
    rs = {
        r["id"]: r
        for r in rules.builtins(
            {
                "b-disk-low": {"when": {"metric": ["x"]}, "limits": 5},
                "b-uv-cache": {"tell": {"x": 1}, "when": {"for": float("inf")}},
            }
        )
    }
    assert rs["b-disk-low"] == good["b-disk-low"] and rs["b-uv-cache"] == good["b-uv-cache"]


def test_worse_compares_with_the_value_monitor_last_spoke_at():
    _events, ep = _run(MEM, [95] * 6)
    assert judge.worse(MEM, ep, 120)
    ep["spoke_value"] = 120  # spoke at 120: 120 again is not worse, only clearly further is (ORCH-3809)
    assert not judge.worse(MEM, ep, 120)
    assert judge.worse(MEM, ep, 150)
    ev, ep2 = judge.step(MEM, 70, ep, 10_000)  # cleared: the next episode starts without it
    assert ev == "clear" and "spoke_value" not in ep2
