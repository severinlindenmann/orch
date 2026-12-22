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
    assert busy_rule["last"]["text"] == "New helper starts wait" and busy_rule["who"] == "Built in"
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
    assert busy["then"] == "When memory is under pressure for 5 min: new helpers wait." and busy["who"] == "Built in"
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


def test_rules_are_sentences_and_the_folder_rules_are_one_group():
    from orch_monitor import rules

    said = {r["id"]: rules.describe(r) for r in rules.builtins()}
    assert said["b-memory-busy"] == "When memory is over 90 % for 5 minutes, new helpers wait."
    assert said["b-load-busy"] == "When the load is over 1 per processor core for 5 minutes, new helpers wait."
    assert said["b-disk-low"] == "When the disk has under 20 GB free for 5 minutes, Monitor suggests what to do."
    assert said["b-uv-cache"] == "When unused Python packages take more than 5 GB for 1 hour, Monitor removes them."
    assert said["b-others-down"].endswith("on another computer for 3 minutes, Monitor tells you.")
    assert not any("_" in s or "->" in s for s in said.values())
    doc = [{**r, "builtin": True, "describe": said[r["id"]]} for r in rules.builtins()]
    got = page.rules({"rules": doc})
    tidy = {r["id"] for r in got["rows"] if r.get("tidy")}
    assert {"b-test-homes", "b-uv-cache", "b-npm-cache"} <= tidy and "b-memory-busy" not in tidy
    assert got["tidy_title"] == "Tidies old test and cache folders"


def test_every_kind_and_metric_reads_as_a_sentence_and_no_rule_breaks_it():
    from orch_monitor import rules

    values = {"computer": "this", "disk": "orch", "folders": "test-homes", "programs": "node|pytest", "service": "shop"}
    for kind, metrics in rules.METRICS.items():
        for metric in metrics:
            for side in ("over", "under"):
                for do in rules.ALLOWED_DO[kind]:
                    rule = {
                        "title": "T",
                        "watch": {kind: values[kind]},
                        "when": {"metric": metric, side: 2, "for": 600},
                        "then": {"do": do},
                    }
                    said = rules.describe(rule)
                    assert said.startswith("When ") and said.endswith("."), (kind, metric, side, do, said)
                    assert "_" not in said, said
    odd = [
        {"watch": {"disk": "orch"}, "when": {"metric": "down", "over": 1}, "then": {"do": "tell"}},
        {"watch": {"computer": "this"}, "when": {"metric": "cpu_pct", "over": "ninety"}, "then": {"do": "tell"}},
        {"watch": {"printer": "x"}, "when": {"metric": "count", "over": 1}, "then": {"do": "tell"}},
        {"watch": {"programs": 3}, "when": {"metric": "count", "over": 1}, "then": {"do": "tell"}},
        {"watch": {"computer": "this"}, "when": {"metric": "cpu_pct"}, "then": {"do": "later"}},
        {},
    ]
    for rule in odd:
        assert rules.describe({**rule, "title": "My rule"}) == "My rule", rule
        assert rules.describe(rule) == "A rule of this computer.", rule
