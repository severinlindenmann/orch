"""The Work part's Skills and connections used: rows from the counts answer, plain, and closed on a bad one."""

import copy
import json
import re
from importlib import resources
from pathlib import Path

import pytest

from orch_usage import counted, lists

CONTRACTS = Path(__file__).resolve().parents[3] / "contracts"
TABS = ("skills", "connections", "keys")
KIND = {"skill": "skills", "mcp": "connections", "key": "keys"}
PENDING = {"run": "r_abcdef12", "status": "ok", "reason": "pending", "message": "x", "pending": 3}


@pytest.fixture
def answer():
    return json.loads((CONTRACTS / "examples/counts/valid-answer.json").read_text())


@pytest.fixture
def nothing():
    return json.loads((CONTRACTS / "examples/counts/valid-nothing-yet.json").read_text())


def item(answer, **changes):
    return {**copy.deepcopy(answer["items"][0]), **changes}


def rows(answer, tab):
    view = lists.build(answer)
    assert "error" not in view, view
    return {r["name"]: r for r in view[tab]}


def test_the_three_choices_and_no_private_words(answer):
    answer["items"][2]["value"] = "s3cret"
    answer["inventory"]["connections"][1]["host"] = "mcp.slack.example/secret/path?token=x"
    view = lists.build(answer)
    assert {t: len(view[t]) for t in TABS} == {"skills": 3, "connections": 3, "keys": 2}
    assert view["connections_known"] is True and view["first_day"] is False and view["partial"] is None
    text = json.dumps(view)
    for word in ("s3cret", "sha256", "MCP", "NetBird", "VPN", "slack.example", "token"):
        assert word not in text
    assert not re.search(r"\b(?:ws_|t_|r_)[a-z0-9]{6,}", text)
    assert rows(answer, "skills")["Invoice export"]["state"] == "Working well"
    drive = rows(answer, "connections")["Google Drive"]
    assert drive["uses"] is None and drive["state"] == "Can't tell yet" and drive["last_seen"] is None


@pytest.mark.parametrize(
    "case", json.loads((CONTRACTS / "vectors/counts-v1.json").read_text())["denominators"]
)
def test_contract_vectors(case, nothing):
    answer = copy.deepcopy(nothing)
    answer["runs"] = len(case["runs"])
    answer["tickets"] = len({run["ticket"] for run in case["runs"]})
    empty = {"action": None, "first_seen": None, "last_seen": None, "versions": []}
    answer["items"] = [{**empty, **entry} for entry in case["items"]]
    answer["inventory"] = {**answer["inventory"], **{t: [] for t in TABS}}
    for entry in case["inventory"]:
        tab = KIND[entry["kind"]]
        template = next(x for x in nothing["inventory"][tab] if x["source"] == entry["source"])
        answer["inventory"][tab].append({**template, "name": entry["name"]})
    for entry in (e for e in case["items"] if e["kind"] in KIND):
        name = entry["name"] if entry["kind"] == "key" else entry["name"].replace("-", " ").capitalize()
        row = rows(answer, KIND[entry["kind"]])[name]
        assert (row["uses"] is None) is (entry["seen"] == "unknown")


def test_states_order_and_why_a_row_needs_a_look(answer):
    none = {"uses": 0, "ok": 0, "failed": 0}
    answer["items"] = [
        item(answer, name="working"),
        item(answer, name="failing", uses=5, ok=2, failed=2, refused=1),
        item(answer, name="idle", seen="not_seen", **none),
        item(answer, name="recent", first_seen="2026-11-15T00:00:00Z"),
        item(answer, name="uncertain", seen="unknown", **none),
        item(answer, kind="key", name="pay", uses=4, ok=3, failed=0, refused=1),
    ]
    got = rows(answer, "skills")
    assert next(iter(got)) == "Failing", "what needs a look comes first"
    assert got["Failing"]["note"] == "Failed 2 of 5 times, refused 1 of 5 times"
    words = {n: got[n]["state"] for n in ("Working", "Failing", "Idle", "Recent", "Uncertain")}
    assert list(words.values()) == ["Working well", "Needs a look", "Not used", "New", "Can't tell yet"]
    assert got["Working"]["note"] == "" and got["Uncertain"]["uses"] is None
    assert rows(answer, "keys")["pay"]["note"] == "Refused 1 of 4 times"


def test_a_connection_without_its_key_needs_a_look(answer):
    answer["inventory"]["connections"][0]["state"] = "missing-key"
    row = lists.build(answer)["connections"][0]
    assert (row["name"], row["state"], row["note"]) == ("Google Drive", "Needs a look", "Its key is missing")


def test_every_action_of_a_name_adds_up(answer):
    """ORCH-3805: the counts give one row per action; the list adds them up per name."""
    answer["items"] = [
        item(answer, kind="mcp", name="github", action="read", uses=5, ok=5, failed=0, refused=0),
        item(answer, kind="mcp", name="github", action="write", uses=3, ok=0, failed=0, refused=3),
        item(answer, name="newsletter-writing", action="Skill", source="harness", uses=3, ok=0, failed=3),
        item(answer, name="newsletter-writing", action=None, source="workspace", uses=3, ok=3, failed=0),
    ]
    github = rows(answer, "connections")["GitHub"]
    assert github["uses"] == 8 and github["note"] == "Refused 3 of 8 times"
    skill = rows(answer, "skills")["Newsletter writing"]
    assert skill["uses"] == 6 and skill["from"] == "This workspace"  # the inventory's place wins


def test_first_day_and_unmeasured_connections(answer, nothing):
    assert lists.build(nothing)["first_day"] is True
    answer["inventory"]["connections"] = []
    assert lists.build(answer)["connections_known"] is False  # never a false "none" (ORCH-72)


@pytest.mark.parametrize(
    "change",
    [
        {"schema": "orch.counts/2"},
        {"runs": -1},
        {"items": [None]},
        {"inventory": []},
        {"since": "yesterdayZ"},
    ],
)
def test_an_unreadable_answer_is_an_error_never_zeros(answer, change):
    assert lists.build({**answer, **change}) == {"error": counted.ERROR}
    for bad in (None, [], {}):
        assert lists.build(bad) == {"error": counted.ERROR}


def test_partly_read_counts(answer):
    """ORCH-3657: a run that still writes shows the numbers with a line; any other problem shows no numbers."""
    answer["complete"] = False
    answer["unavailable"] = [PENDING]
    assert lists.build(answer)["partial"] == counted.PARTIAL
    answer["unavailable"].append({"run": None, "status": "unavailable", "reason": "io", "message": "x"})
    assert lists.build(answer) == {"error": counted.PARTIAL}


def test_a_field_a_newer_orch_adds_never_blanks_the_list(answer):
    assert "error" not in lists.build({**answer, "something_new": {"x": 1}})


def test_lost_helper_actions_are_said(answer):
    """ORCH-189, ORCH-3487: the counts are too low, and since when."""

    def lost(**more):
        entry = {"lines": 5212, "reasons": {"hider_off": 5212}, "errors": {}, **more}
        return lists.build({**answer, "lost": entry})["lost"]

    assert lists.build(answer)["lost"] is None and lost(lines=0) is None
    assert lost().startswith("5,212 helper actions in the last 30 days were not recorded")
    assert "from 16 Nov to 18 Nov" in lost(first="2026-11-16", last="2026-11-18")
    assert "actions on 16 Nov were" in lost(first="2026-11-16", last="2026-11-16")
    assert "in the last 30 days" in lost(first="2026-11-20", last="2026-11-18")  # reversed


@pytest.mark.parametrize(
    "name,shown",
    [
        ("openai-api-credit", "OpenAI API credit"),
        ("orch-ux-checklist", "orch UX checklist"),
        ("orch-diagnose", "Finding problems"),
        ("ios-build", "iOS build"),
    ],
)
def test_names_keep_their_own_casing(name, shown):
    assert counted._name({"kind": "skill", "name": name}, {}) == shown


def test_bundled_counts_contract_matches_repository():
    def expand(node, filename):
        if isinstance(node, list):
            return [expand(value, filename) for value in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            file, pointer = node["$ref"].split("#")
            value = json.loads((CONTRACTS / (file or filename)).read_text())
            for part in pointer.strip("/").split("/"):
                value = value[part]
            return expand(value, file or filename)
        return {key: expand(value, filename) for key, value in node.items()}

    schema = json.loads((CONTRACTS / "counts.schema.json").read_text())["$defs"]["answer"]
    bundled = resources.files("orch_usage").joinpath("counts-answer.schema.json").read_text()
    assert json.loads(bundled) == expand(schema, "counts.schema.json")
