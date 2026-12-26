"""The Monitor page model (ORCH-3562 M2, page C, Lean numbers): what web/monitor.js draws, words included."""

import copy
import json
from pathlib import Path

import pytest

from orch_monitor import page, words

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def busy():
    return json.loads((FIX / "status-busy.json").read_text(encoding="utf-8"))


def test_one_sentence_first_names_the_cause_and_one_obvious_next_step(busy):
    s = page.build(busy)["views"]["this"]["sentence"]
    assert s["say"] == "2 helpers wait to start: memory is nearly full."
    assert s["more"].startswith("3 Simulators for ORCH-1234 use 9.2 GB of it.")
    assert "full in about 2 days" in s["more"] and "14 GB of finished helper folders can go" in s["more"]
    assert [(a["label"], a.get("verb"), a.get("primary")) for a in s["actions"]] == [
        ("Stop the 3 Simulators", "stop", True),
        ("See what can go (14 GB)", None, False),
    ]
    assert s["actions"][0]["target"] == "g_1234"  # the group of verified run-owned programs, never a pid


def test_lean_four_numbers_and_the_rest_behind_details(busy):
    v = page.build(busy)["views"]["this"]
    assert [n["label"] for n in v["numbers"]] == ["Processor", "Memory", "Disk", "Helpers"]
    cpu, mem, disk, helpers = v["numbers"]
    assert (cpu["value"], cpu["tone"]) == ("64%", "calm")
    assert (mem["value"], mem["tone"], mem["note"]) == ("18.4 of 20 GB", "full", "Memory is under pressure")
    assert (disk["value"], disk["note"]) == ("18 GB free", "Full in about 2 days at this pace")
    assert (helpers["value"], helpers["tone"]) == ("4 running, 2 wait", "full")
    labels = [f["label"] for f in v["details"]]
    assert labels[:3] == ["Load", "Swap in use", "Programs running"]
    assert "Backup (external)" in labels  # every disk of the computer, inside and external (q13)
    assert "Load" not in [n["label"] for n in v["numbers"]]


def test_memory_tone_comes_from_pressure_not_from_used(busy):
    c = busy["computers"][0]
    c["memory"] = {"used_gb": 19.5, "total_gb": 20, "pressure": "low"}  # used is not short (concept §11.2)
    mem = page.numbers(c)[1]
    assert mem["pct"] == 98 and mem["tone"] == "calm" and "note" not in mem


def test_helpers_by_ticket_stop_only_where_orch_can_prove_it_started_them(busy):
    hp = page.build(busy)["views"]["this"]["helpers"]
    assert [r["ticket"] for r in hp["rows"]] == ["ORCH-1234", "ORCH-3410", "ORCH-3502"]
    first = hp["rows"][0]
    assert first["programs"] == "Simulator ×3, xcodebuild"
    assert first["action"] == {"label": "Stop the Simulators", "verb": "stop", "target": "g_1234"}
    assert all("action" not in r for r in hp["rows"][1:])
    assert hp["other"] == {
        "title": "Not from orch",
        "text": "Xcode, Safari and 912 other programs · 4.1 GB memory",
        "tag": "yours",
    }
    assert hp["meta"] == "3 tickets"


def test_what_can_go_auto_only_for_finished_run_test_folders(busy):
    cg = page.build(busy)["views"]["this"]["can_go"]
    assert (
        cg[0]["text"] == "23 old test folders"
        and cg[0]["note"] == "Monitor removes these by itself"
        and "action" not in cg[0]
    )
    assert cg[1]["action"] == {"label": "Remove", "verb": "clean", "target": "this:helper-worktrees"}


def test_feed_newest_first_and_rules_with_their_last_action(busy):
    m = page.build(busy)
    assert [f["at"][11:16] for f in m["views"]["this"]["feed"]] == ["09:58", "09:31", "08:40", "07:15"]
    r = m["rules"]
    assert r["meta"] == "3 on, 1 trying"
    sim = next(x for x in r["rows"] if x["id"] == "r_sim2")
    assert (sim["pill"], sim["action"]["label"], sim["action"]["verb"]) == ("Trying", "Turn on", "on")
    assert sim["who"] == "Set up by the helper on ORCH-1234"
    busy_rule = next(x for x in r["rows"] if x["id"] == "busy")
    assert busy_rule["last"]["text"] == "New helper starts wait" and busy_rule["who"] == ""
    assert busy_rule["then"] == "When memory under pressure or load over 6 for 5 min: new helpers wait."


def test_calm_computer_says_all_fine_and_offers_nothing(busy):
    calm = copy.deepcopy(busy)
    calm["hold"] = {"on": False}
    c = calm["computers"][0]
    c["memory"]["pressure"] = "low"
    c["cpu"]["busy"] = 12
    c["disks"][0].update(free_gb=200, full_in_days=None)
    c["helpers"] = {"running": 1, "waiting": 0}
    s = page.build(calm)["views"]["this"]["sentence"]
    assert s["say"] == "All fine: nothing needs you." and s["tone"] == "calm" and s["actions"] == []
    assert s["more"].startswith("1 helper at work.")
    # ORCH-4161: with the core's working count the sentence says it (the number of Live and the menu), not the
    # helper programs open
    c["helpers"] = {"running": 5, "waiting": 0, "working": 4}
    assert page.build(calm)["views"]["this"]["sentence"]["more"].startswith("4 helpers at work.")


def test_overview_only_with_more_than_one_computer_and_down_computers_go_quiet(busy):
    assert page.build(busy)["overview"] == []
    more = copy.deepcopy(busy)
    more["computers"].append(
        {
            "id": "relay",
            "name": "Relay server",
            "kind": "server",
            "reach": "ssh:relay",
            "production": True,
            "up": True,
            "cpu": {"busy": 8},
            "memory": {"used_gb": 1.6, "total_gb": 4},
            "disks": [{"id": "relay:/", "label": "/", "mount": "/", "free_gb": 36, "total_gb": 400}],
        }
    )
    more["computers"].append(
        {
            "id": "win3",
            "name": "win-clone-3",
            "kind": "vm",
            "reach": "winvm:win-clone-3",
            "up": False,
            "last_seen": "2026-12-09T07:12:00Z",
        }
    )
    m = page.build(more)
    assert [c["id"] for c in m["computers"]] == ["this", "relay", "win3"]
    relay = next(c for c in m["overview"] if c["id"] == "relay")
    assert relay["line"] == "server · reached with SSH · production"
    assert relay["may"] == "Rules may: only warn and suggest"
    assert relay["pill"] == "Disk 91%" and relay["tone"] == "near"
    off = next(c for c in m["overview"] if c["id"] == "win3")
    assert (off["up"], off["pill"], "bars" not in off) == (False, "Off", True)
    assert m["views"]["win3"]["sentence"]["say"] == "win-clone-3 does not answer."
    assert m["views"]["win3"]["numbers"] == []
    rows = words.needs_rows(more)
    assert [r["id"] for r in rows if r["id"].endswith("win3")] == ["monitor:down:win3"]  # its disk rows stay quiet


def test_paused_says_so_in_the_sentence(busy):
    busy["paused"] = True
    s = page.build(busy)["views"]["this"]["sentence"]
    assert "orch pause is on: Monitor tells and suggests; it stops and removes nothing." in s["more"]


def test_page_model_is_plain_data_without_markup_or_paths(busy):
    m = page.build(busy)
    text = json.dumps(m)
    assert "<" not in text and "/Users/" not in text and "\\\\" not in text
    assert m["schema"] == "orch.monitor.page/1"


def test_empty_status_builds_an_empty_page():
    m = page.build({"schema": "orch.monitor.status/1", "generated_at": None})
    assert m["computers"] == [] and m["views"] == {} and m["rules"]["rows"] == [] and m["overview"] == []


def test_m1_documents_draw_the_same_page():
    """M1's api.py documents (status + rules + actions) go through from_api into the same page."""
    status = json.loads((FIX / "m1-status.json").read_text(encoding="utf-8"))
    rules_doc = {
        "rules": [
            {
                "id": "b-busy",
                "title": "Busy computer: new helpers wait",
                "state": "on",
                "describe": "When memory is under pressure for 5 min: new helpers wait.",
            },
            {
                "id": "r_abc123",
                "title": "No more than 2 Simulators",
                "state": "trying",
                "describe": "When more than 2 Simulators for 10 min: stop the oldest.",
            },
        ]
    }
    actions_doc = {
        "actions": [
            {"at": "2026-12-09T09:58:00Z", "rule": "b-busy", "do": "hold_starts", "target": "this"},
            {"at": "2026-12-09T09:59:00Z", "rule": "b-busy", "do": "post-check", "target": "this"},
        ]
    }
    history = {
        "points": [
            {"t": 1, "cpu": 40, "mem": 80, "helpers": 3, "disk_free_gb": 20.0},
            {"t": 2, "cpu": 64, "mem": 92, "helpers": 4, "disk_free_gb": 18.0},
        ]
    }
    m = page.build(page.from_api(status, rules_doc, actions_doc, history))
    v = m["views"]["this"]
    assert v["sentence"]["say"] == "2 helpers wait to start: memory is nearly full."
    assert v["sentence"]["actions"][0] == {
        "label": "Stop the 3 Simulators",
        "verb": "stop",
        "target": "s_1a2b3c4d",
        "primary": True,
    }
    assert [(n["label"], n["value"]) for n in v["numbers"]] == [
        ("Processor", "64%"),
        ("Memory", "18.4 of 20 GB"),
        ("Disk", "18 GB free"),
        ("Helpers", "4 running, 2 wait"),
    ]
    assert v["numbers"][1]["tone"] == "full" and v["numbers"][2]["note"] == "Full in about 2 days at this pace"
    assert "Backup (external)" in [f["label"] for f in v["details"]]
    assert v["helpers"]["rows"][0]["ticket"] == "ORCH-1234"
    assert v["can_go"][0]["text"] == "23 old test folders" and v["can_go"][0]["id"] == "test-homes"
    assert v["numbers"][0]["trend"] == [40, 64] and v["numbers"][2]["trend"] == [374.0, 376.0]
    assert v["numbers"][3]["trend"] == [3, 4]
    # no suggestion for a ticket: no stop button (M1's stop takes a suggestion id)
    status["alerts"] = []
    bare = page.build(page.from_api(status, rules_doc, actions_doc))["views"]["this"]
    assert "action" not in bare["helpers"]["rows"][0] and not any(
        a.get("verb") == "stop" for a in bare["sentence"]["actions"]
    )
    # the rule's title already says what happens: no "New helper starts wait" after it; checks are left out
    assert [f["text"] for f in v["feed"]] == ["Busy computer: new helpers wait."]
    busy = next(r for r in m["rules"]["rows"] if r["id"] == "b-busy")
    assert busy["then"] == "When memory is under pressure for 5 min: new helpers wait." and busy["who"] == ""
    assert m["rules"]["meta"] == "1 on, 1 trying"


def test_live_tiles_have_a_big_number_a_state_word_and_what_their_chart_draws(busy):
    nums = page.build(busy)["views"]["this"]["numbers"]
    by = {n["label"]: n for n in nums}
    assert by["Processor"]["big"] == "64" and by["Processor"]["unit"] == "%"
    assert by["Processor"]["chart"] == {"key": "cpu", "max": 100, "limit": 90}
    assert by["Memory"]["state"] == "Nearly full" and by["Memory"]["sub"].endswith(" used")
    assert by["Disk"]["unit"] == "GB free" and by["Disk"]["chart"]["limit"] == 20
    assert by["Disk"]["chart"]["max"] > by["Disk"]["chart"]["limit"] and by["Disk"]["chart"]["now"] > 0
    assert by["Helpers"]["sub"] == "2 wait to start" and by["Helpers"]["state"] == "New ones wait"
    assert all(n["state"] for n in nums)


def test_history_ranges_belong_to_this_computer_only():
    status = json.loads((FIX / "m1-status.json").read_text(encoding="utf-8"))
    other = copy.deepcopy(status["computers"][0])
    other.update(id="orch-edge", name="orch-edge")
    status["computers"].append(other)
    hist = {"points": [{"t": 1, "cpu": 40, "mem": 50, "helpers": 3, "disk_free_gb": 20}]}
    ranges = {"hour": {"start": 0, "end": 3600, "step": 0, "first": 1, "points": []}}
    m = page.build(page.from_api(status, None, None, hist, ranges))
    assert m["views"]["this"]["ranges"] == ranges
    assert "ranges" not in m["views"]["orch-edge"]
    assert not any(n.get("trend") for n in m["views"]["orch-edge"]["numbers"])  # never this computer's line


def test_the_same_line_twice_in_a_row_is_one_row_with_a_count():
    st = {
        "computers": [],
        "actions": [
            {"at": "2026-12-10T13:40:00Z", "computer": "this", "text": "Clean old test temp folders: 0.1 GB freed."},
            {"at": "2026-12-10T13:40:01Z", "computer": "this", "text": "Clean old test temp folders: 0.1 GB freed."},
            {"at": "2026-12-10T13:38:00Z", "computer": "this", "text": "Processor overloaded: new helpers wait."},
        ],
    }
    f = page.feed(st, "this")
    assert [(x["text"], x.get("times", 1)) for x in f] == [
        ("Clean old test temp folders: 0.1 GB freed.", 2),
        ("Processor overloaded: new helpers wait.", 1),
    ]


def test_a_processor_hold_says_processor_not_memory():
    status = json.loads((FIX / "m1-status.json").read_text(encoding="utf-8"))
    status["holding"] = [{"rule": "b-cpu-hold", "why": "Processor overloaded: new helpers wait", "since": None}]
    v = page.build(page.from_api(status))["views"]["this"]
    assert "processor is overloaded" in v["sentence"]["say"] and "memory" not in v["sentence"]["say"]


def test_a_memory_hold_with_download_in_its_words_stays_memory():
    status = json.loads((FIX / "m1-status.json").read_text(encoding="utf-8"))
    status["holding"] = [{"rule": "r_x", "why": "Memory short while a download runs", "since": None}]
    assert "memory" in page.build(page.from_api(status))["views"]["this"]["sentence"]["say"]


def test_a_processor_hold_marks_its_tile_and_offers_no_folder_cleaning(busy):
    busy["hold"] = {"on": True, "why": "processor", "waiting": 2}
    busy["computers"][0]["cpu"]["busy"] = 11
    busy["computers"][0]["memory"]["pressure"] = "low"
    busy["computers"][0]["disks"][0].update(free_gb=200, full_in_days=None)
    v = page.build(busy)["views"]["this"]
    cpu, mem = v["numbers"][:2]
    assert (cpu["state"], cpu["tone"]) == ("Helpers wait", "full")
    assert mem["state"] == "Fine"
    assert v["sentence"]["actions"] == []
    assert v["sentence"]["more"] == "They start by themselves when it calms down."


def _rules_page(*computers: str) -> dict:
    """The built-in rules as M1 hands them over, on a workspace with these computers beside its own."""
    from orch_monitor import rules

    status = json.loads((FIX / "m1-status.json").read_text(encoding="utf-8"))
    for name in computers:
        status["computers"].append({**copy.deepcopy(status["computers"][0]), "id": name, "name": name})
    docs = [{**r, "describe": rules.describe(r)} for r in rules.builtins()]
    return page.build(page.from_api(status, {"rules": docs}))["rules"]


def test_every_built_in_rule_is_one_plain_sentence_without_a_technical_line():
    rows = _rules_page("relay")["rows"]
    for r in rows:
        then = r["then"]
        assert then.startswith("When ") and then.endswith("."), r["id"]
        assert not any(x in then for x in ("->", "_", "|", ": ", "(")), then
    by = {r["id"]: r["then"] for r in rows}
    assert by["b-memory-busy"] == "When memory is over 90 % for 5 minutes, new helpers wait."
    assert (
        by["b-load-busy"]
        == "When processor load is over 100 % and the processor is over 70 % busy for 5 minutes, new helpers wait."
    )
    assert by["b-test-homes"] == "When there are finished test folders, Monitor removes them."
    assert by["b-leftover-programs"] == (
        "When programs a finished helper left behind still run after 10 minutes, Monitor stops them."
    )
    assert by["b-heavy-programs"] == (
        "When more than 12 heavy programs run for 10 minutes, Monitor suggests stopping them."
    )
    assert by["b-disk-full-soon"] == "When the disk will be full within 2 days, Monitor suggests what to do."
    assert by["b-others-down"] == "When another computer does not answer for 3 minutes, Monitor tells you."


def test_a_changed_number_changes_the_sentence():
    from orch_monitor import rules

    changed = rules.builtins({"b-disk-low": {"when": {"under": 15}}})
    r = next(r for r in changed if r["id"] == "b-disk-low")
    assert words.rule_sentence(r) == (
        "When less than 15 GB is free on the disk for 5 minutes, Monitor suggests what to do."
    )


def test_rules_for_another_computer_show_only_when_one_is_connected():
    alone = _rules_page()
    assert not [r for r in alone["rows"] if r["id"].startswith("b-others-")]
    assert alone["more"] == "5 more rules are for another computer. They show here once one is connected."
    assert alone["count"] == len(alone["rows"]) and alone["meta"] == "12 on, 3 trying"
    connected = _rules_page("relay")
    assert len([r for r in connected["rows"] if r["id"].startswith("b-others-")]) == 5
    assert "more" not in connected


def test_a_stop_rule_says_which_ones_go():
    rule = {"watch": {"programs": "node"}, "when": {"metric": "count", "over": 4, "for": "10m"},
            "then": {"do": "stop", "pick": "oldest", "keep": 2}}  # fmt: skip
    assert words.rule_sentence(rule) == (
        "When more than 4 node programs run for 10 minutes, Monitor stops the oldest until 2 are left."
    )


@pytest.mark.parametrize(
    ("watch", "when", "then", "says"),
    [
        ({"programs": "node"}, {"metric": "count", "under": 1}, {"do": "tell"}, "When fewer than 1 node programs run,"),
        ({"computer": "this"}, {"metric": "memory_pct", "under": 20}, {"do": "tell"}, "When memory is under 20 %,"),
        ({"disk": "orch"}, {"metric": "free_gb", "over": 50}, {"do": "tell"}, "When more than 50 GB is free"),
        (
            {"folders": "test-homes"},
            {"metric": "count", "over": 0},
            {"do": "clean", "entry": "pytest-temp"},
            "Monitor removes old test temp folders.",
        ),
        (
            {"programs": "node|python|ruby"},
            {"metric": "count", "over": 2},
            {"do": "stop"},
            "more than 2 node, python or ruby programs run,",
        ),
        (
            {"programs": "no.*de", "started_by": "anyone"},
            {"metric": "count", "over": 2},
            {"do": "stop"},
            'programs matching "no.*de" (also ones helpers did not start) run,',
        ),
    ],
)
def test_a_sentence_never_says_something_else_than_the_rule_does(watch, when, then, says):
    assert says in words.rule_sentence({"id": "r_abc123", "watch": watch, "when": when, "then": then})


@pytest.mark.parametrize(("state", "by_itself"), [("on", True), ("off", False), ("trying", False)])
@pytest.mark.parametrize("entry", ["pytest-temp", "vm-run-logs"])
def test_what_can_go_follows_the_state_of_its_rule(entry, state, by_itself):
    """ORCH-5503: the words came from a fixed list, so a rule turned off still "removes these by itself"."""
    status = {"folders": [{"entry": entry, "count": 2, "can_go_gb": 1.0, "cleanable": True}]}
    rule = {"id": "b-x", "state": state, "then": {"do": "clean", "entry": entry}}
    row = page.from_api(status, {"rules": [rule]})["can_go"][0]
    assert row["auto"] is by_itself
    shown = page.can_go({"can_go": [row]}, "this")[0]
    assert ("action" in shown) is not by_itself


def test_a_computer_without_processor_and_memory_numbers_is_not_shown_as_zero_or_fine():
    """ORCH-5503: a Mac over ssh answers, but the probe reads /proc: unknown must not look calm."""
    four = {"cpu_pct": None, "memory_pct": None, "disk_free_gb": 300}
    mac = {"id": "mac", "name": "Old Mac", "kind": "server", "reach": "ssh:mac", "up": True, "four": four,
           "details": {}, "disks": [{"id": "main", "label": "/", "free_gb": 300, "total_gb": 500}]}  # fmt: skip
    m = page.build(page.from_api({"computers": [{"id": "this"}, mac]}))
    view = m["views"]["mac"]
    for n in view["numbers"][:2]:
        assert (n["value"], n["big"], n["unit"], n["state"]) == ("—", "—", "", "Not known")
        assert "sub" not in n
    assert view["sentence"]["say"] == "Old Mac gives no processor or memory numbers."
    card = next(c for c in m["overview"] if c["id"] == "mac")
    assert [(b["value"], b["pct"]) for b in card["bars"][:2]] == [("Not known", None)] * 2
    assert (card["pill"], card["tone"]) == ("Numbers missing", "unknown")


def test_a_warning_still_shows_when_another_number_is_unknown(busy):
    other = copy.deepcopy(busy["computers"][0]) | {"id": "vm", "name": "vm", "cpu": {"busy": None}}
    busy["computers"].append(other)  # memory is under pressure there, the processor number is missing
    m = page.build(busy)
    card = next(c for c in m["overview"] if c["id"] == "vm")
    assert card["tone"] == "full" and card["pill"] != "Numbers missing"
    assert m["views"]["vm"]["sentence"]["say"] == "Memory is under pressure."


def test_a_hold_for_another_computers_disk_marks_that_disk_only():
    status = json.loads((FIX / "m1-status.json").read_text(encoding="utf-8"))
    status["computers"].append({**copy.deepcopy(status["computers"][0]), "id": "relay", "name": "relay"})
    disk = status["computers"][0]["disks"][0]["id"]
    status["holding"] = [{"rule": "r_x", "target": f"disk:relay/{disk}", "why": "Disk low on relay", "since": None}]
    this, relay = page.from_api(status)["computers"]
    assert not this["disks"][0]["held"] and relay["disks"][0]["held"]
