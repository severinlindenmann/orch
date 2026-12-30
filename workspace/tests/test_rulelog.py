"""ORCH-4334: one log of who changed what helpers may do (orch.rulelog, `orch config changes`)."""

from __future__ import annotations

import json

import pytest

from orch import addons, rulelog

P = ("--by", "human:Severin")
H = ("--by", "agent:claude")


def changes(run, *extra):
    code, out, err = run("config", "changes", "--json", *extra)
    assert code == 0, err
    return json.loads(out)


def test_review_and_protected_machines_record_who_and_before_after(proj, run):
    assert run("config", "set", "workspace.protected_machines", "prod1,prod2", *P)[0] == 0
    assert run("config", "set", "workflow.away", "on", *P)[0] == 0
    assert run("config", "set", "workflow.away", "on", *P)[0] == 0  # no change: no line
    d = changes(run)
    rows = d["changes"]
    assert [(r["area"], r["after"]) for r in rows] == [("review", "on"), ("protected", "prod1, prod2")]
    assert rows[0]["before"] == "off" and rows[0]["who_kind"] == "person" and rows[0]["who_name"] == "Severin"
    assert d["started"] and {a["id"] for a in d["areas"]} >= {"ask", "review", "protected", "contacts"}
    last = {a["id"]: a["last"] for a in d["areas"]}
    assert last["contacts"] is None and last["review"]["what"] == "Away mode: on"


def test_a_refused_helper_change_records_nothing(proj, run):
    assert run("config", "set", "workspace.protected_machines", "x", *H)[0] == 2
    assert changes(run)["changes"] == []


def test_ask_list_set_and_reset_name_the_person(proj, run):
    assert run("config", "ask-when", "set", *P, "--", "Ask before paying")[0] == 0
    assert run("config", "ask-when", "reset", "--by", "human:Anna")[0] == 0
    rows = changes(run)["changes"]
    assert [r["who_name"] for r in rows] == ["Anna", "Severin"]
    assert rows[0]["what"] == "Ask list set back to orch's own list"
    assert rows[1]["before"].endswith("(orch's own list)") and rows[1]["after"] == "1 point"


def test_filters_did_rows_and_paging(proj, run):
    rulelog.record(proj, "review", "Away mode: on", "human:Severin")
    rulelog.record(proj, "review", "Reviewer: on", "agent:claude")
    rulelog.record(proj, "spending", "Switched to ALTYCA", "orch:spending", kind="did")
    assert [r["who_kind"] for r in rulelog.read(proj)] == ["helper", "person"]
    assert [r["what"] for r in rulelog.read(proj, who="people")] == ["Away mode: on"]
    assert len(rulelog.read(proj, did=True)) == 3
    assert (
        proj / ".orch" / "run" / rulelog.ACTIONS
    ).exists()  # what rules did never goes in the changes file
    first = rulelog.read(proj)[0]
    assert rulelog.read(proj, before=first["at"])  # the same second again; the page drops what it has
    assert rulelog.read(proj, before="2000-01-01T00:00:00Z") == []
    assert changes(run, "--who", "helpers")["changes"][0]["what"] == "Reviewer: on"


def test_many_did_rows_never_push_a_change_out(proj, run):
    """ORCH-5446: the limit counts changes and what the rules did each for themselves."""
    did = [
        rulelog.row(
            "computer",
            f"Held {i}",
            "orch:computer",
            kind="did",
            at=f"2026-12-20T10:{i // 60:02}:{i % 60:02}Z",
        )
        for i in range(210)
    ]
    rulelog._append(rulelog.actions_path(proj), did)
    old = rulelog.row("review", "Away mode: on", "human:Severin", at="2026-12-20T09:00:00Z")
    rulelog._append(rulelog.changes_path(proj), [old], header=True)
    rows = changes(run, "--did", "--limit", "200")["changes"]
    assert [r["what"] for r in rows if r["kind"] == "change"] == ["Away mode: on"]
    assert len([r for r in rows if r["kind"] == "did"]) == 200
    assert rows[0]["what"] == "Held 209" and rows[-1]["what"] == "Away mode: on"  # still newest first
    assert len(rulelog.read(proj, did=True, limit=5)) == 6


def test_record_never_raises_and_says_so(proj, monkeypatch, capsys):
    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(rulelog, "_append", boom)
    assert rulelog.record(proj, "ask", "x", "human:a") is False
    assert "could not be written down" in capsys.readouterr().err


def test_texts_are_short_lines_and_keys_are_hidden(proj):
    rulelog.record(
        proj, "ask", "line one\nline two " + "x" * 400, "human:a", after="sk-ant-api03-" + "A" * 80
    )
    r = rulelog.read(proj)[0]
    assert "\n" not in r["what"] and len(r["what"]) <= rulelog.TEXT_MAX
    assert "sk-ant" not in r["after"]


def test_actions_rotate_but_changes_never(proj, monkeypatch):
    monkeypatch.setattr(rulelog, "ROTATE_BYTES", 200)
    rulelog.record(proj, "ask", "a person's change", "human:a")
    for i in range(20):
        rulelog.record(proj, "computer", f"Held helper starts {i}", "orch:computer", kind="did")
    assert (proj / ".orch" / "run" / (rulelog.ACTIONS + ".1")).exists()
    assert [r["what"] for r in rulelog.read(proj)] == ["a person's change"]


def test_a_broken_line_is_skipped(proj):
    rulelog.record(proj, "ask", "kept", "human:a")
    with open(rulelog.changes_path(proj), "a", encoding="utf-8") as f:
        f.write("{not json\n")
    assert [r["what"] for r in rulelog.read(proj)] == ["kept"]


@pytest.mark.parametrize(
    "area,ok",
    [
        (
            {"id": "web", "label": "Web pages helpers may read", "page": "#browse", "now": ["rules", "now"]},
            True,
        ),
        ({"id": "web"}, False),
        ({"id": "Web!", "label": "x"}, False),
        ({"id": "web", "label": "x", "page": "https://example.com"}, False),
        ({"id": "web", "label": "x", "now": "rules now"}, False),
        ({"id": "web", "label": "x", "extra": 1}, False),
    ],
)
def test_manifest_rule_area_is_checked(area, ok):
    if ok:
        addons._check_rule_area({"rule_area": area})
    else:
        with pytest.raises(addons.Refused):
            addons._check_rule_area({"rule_area": area})


def test_addon_past_is_imported_once(proj, monkeypatch):
    area = {"id": "skills", "label": "Skills", "addon": "x", "run": "x", "past": ["rules", "past"]}
    monkeypatch.setattr(rulelog, "addon_areas", lambda root: {"skills": area})
    calls = []

    def fake(root, a, args):
        calls.append(args)
        return json.dumps(
            [{"at": "2026-12-08T09:30:00Z", "what": "Skill “windows-vm” turned off", "by": "human:Severin"}]
        )

    monkeypatch.setattr(rulelog, "_run_addon", fake)
    rows = rulelog.read(proj)
    rulelog.read(proj)
    assert calls == [["rules", "past"]]
    assert [(r["area"], r.get("imported")) for r in rows] == [("skills", True)]


def test_import_skips_rows_already_written_here(proj, monkeypatch):
    rulelog.record(proj, "skills", "Skill “a” turned off", "human:Severin")
    since = rulelog.started(proj)
    area = {"id": "skills", "label": "Skills", "addon": "x", "run": "x", "past": ["rules", "past"]}
    monkeypatch.setattr(rulelog, "addon_areas", lambda root: {"skills": area})
    old = {"at": "2026-12-01T09:30:00Z", "what": "Skill “b” turned off", "by": "human:Severin"}
    new = {"at": since, "what": "Skill “a” turned off", "by": "human:Severin"}
    monkeypatch.setattr(rulelog, "_run_addon", lambda root, a, args: json.dumps([old, new]))
    assert [r["what"] for r in rulelog.read(proj)] == ["Skill “a” turned off", "Skill “b” turned off"]
