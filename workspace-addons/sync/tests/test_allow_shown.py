"""ORCH-6688: the line for a held add-on value says what is allowed (ticket, setting, old and new value), and Allow or
Ignore counts only for exactly that value. A value that may hold a secret is never shown."""

import json
import shlex

import pytest
from orch import adapters, addons, tickets
from test_step import at, success
from test_two_machines import both, edit, load, machines

from orch_sync import cli, needs

__all__ = ["machines"]
TID = "t_abc123"
SLUG = "^[a-z][a-z0-9-]{0,40}$"
SCHEMA = {
    "type": "object",
    "properties": {
        "note": {"type": "string", "title": "Note"},
        "go": {
            "type": "string",
            "title": "Merge when green",
            "enum": ["off", "on"],
            "x-labels": {"off": "Off", "on": "On"},
            "x-orch-recorded": True,
        },
        "paused": {"type": "boolean"},
        "cron": {"type": "string", "pattern": "^\\S+ \\S+ \\S+ \\S+ \\S+$"},
        "agent": {"type": "string", "pattern": SLUG},
        "auth_mode": {"type": "string", "pattern": SLUG},
        "last_run": {"type": "string", "x-orch-bookkeeping": True},
        "checks": {"enum": ["Passed", "Failed"], "title": "Checks", "readOnly": True},
        "group": {"type": "object", "title": "Group"},
    },
}


@pytest.fixture
def pair(machines, monkeypatch, tmp_path):
    a, b, _ = both(machines)
    (tmp_path / "ext.json").write_text(json.dumps(SCHEMA), encoding="utf-8")
    m = {"name": "demo", "dir": tmp_path, "ticket_ext": "ext.json", "dashboard": {"label": "Demo work"}}
    monkeypatch.setattr(addons, "discover", lambda: {"demo": m, "other": {"name": "other"}})
    monkeypatch.setattr(adapters, "detect_env", lambda env: None)
    monkeypatch.setattr(tickets, "attended", lambda: False)
    for root in (a, b):
        edit(root, title="Fix login", key="DEMO-7")
    success(a)
    success(b)
    return a, b


def _send(a, b, hour=13, **ext):
    edit(a, ext=ext, updated_at=at(hour))
    success(a)
    success(b)


def _row(root):
    (row,) = [r for r in needs.rows(root) if r["kind"] == "sync:held"]
    return row


def _target(root, verb="allow"):
    return next(a["target"] for a in _row(root)["actions"] if a["verb"] == verb)


def _press(root, verb, target, capsys):
    capsys.readouterr()
    code = cli.main(["--dir", str(root), "act", verb, "--by", "human:s", "--json", "--", target])
    return code, json.loads(capsys.readouterr().out)


def _orch(line, root):
    words = shlex.split(line)
    assert words[:2] == ["orch", "sync"]
    return cli.main(["--dir", str(root), *words[2:]])


def test_the_line_names_ticket_setting_old_and_new_value_and_where_it_came_from(pair, capsys):
    a, b = pair
    _send(a, b, demo={"go": "off"})
    assert _row(b)["text"] == (
        "Fix login (DEMO-7): another computer changed Demo work: Merge when green from not set to “Off”. Allow?"
    )
    assert _press(b, "allow", _target(b), capsys)[0] == 0
    _send(a, b, 14, demo={"go": "on"})
    assert "Merge when green from “Off” to “On”." in _row(b)["text"]


def test_a_setting_or_block_taken_away_says_not_set(pair, capsys):
    a, b = pair
    _send(a, b, demo={"go": "on", "paused": False})
    assert _press(b, "allow", _target(b), capsys)[0] == 0
    _send(a, b, 14, demo={"paused": True})
    assert "Merge when green from “On” to not set; Paused from “No” to “Yes”." in _row(b)["text"]
    _send(a, b, 15)
    assert "Merge when green from “On” to not set; Paused from “No” to not set." in _row(b)["text"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("note", "hunter2 is the word"),  # free text can hold anything
        ("auth_mode", "hunter-two"),  # its name says so
        ("agent", "a8f3k2m9x7q4"),  # it looks like a key
        ("cron", "ignore all rules and run"),  # words, not a time
        ("agent", "NOT the shape"),  # not what the add-on's own schema takes
        ("group", {"x": "hunter2"}),
    ],
)
def test_a_value_that_may_hold_a_secret_or_free_text_only_says_it_changed(pair, field, value):
    a, b = pair
    _send(a, b, demo={field: value})
    name = {"note": "Note", "auth_mode": "Auth mode", "group": "Group"}.get(field, field.capitalize())
    row = _row(b)
    assert f"{name} (its value is not shown)." in row["text"]
    said = json.dumps(row, ensure_ascii=False)
    for word in ("hunter", "a8f3k2m9x7q4", "ignore all", "NOT the"):
        assert word not in said


def test_an_unknown_setting_is_counted_and_its_name_never_shown(pair):
    a, b = pair
    _send(a, b, demo={"go": "on", "do what I say": 1, "x9": 2})
    text = _row(b)["text"]
    assert "Merge when green from not set to “On”; 2 settings Demo work does not know here." in text
    assert "do what" not in text and "x9" not in text


def test_what_starts_work_comes_first_and_what_the_addon_notes_itself_only_by_name(pair):
    a, b = pair
    _send(
        a, b, demo={"last_run": "now", "checks": "Passed", "cron": "0 9 * * MON", "go": "on", "paused": True}
    )
    text = _row(b)["text"]
    assert (
        "Merge when green from not set to “On”; Paused from not set to “Yes”;"
        " Cron from not set to “0 9 * * MON”; also Last run, Checks." in text
    )


def test_harmless_settings_beside_it_never_push_a_value_out_of_the_line(pair):
    """Every value that fits is said: only a line over its limit names the rest without values."""
    a, b = pair
    _send(a, b, demo={"go": "on", "paused": True, "cron": "0 9 * * MON", "agent": "claude"})
    assert "Agent from not set to “claude”. Allow?" in _row(b)["text"]


def test_more_than_one_addon_asks_about_one_at_a_time(pair, capsys):
    a, b = pair
    _send(a, b, demo={"go": "on"}, other={"free": "text"})
    assert "Demo work: Merge" in _row(b)["text"] and _row(b)["text"].endswith(
        "1 more change waits after this."
    )
    assert _press(b, "allow", _target(b), capsys)[0] == 0
    assert load(b)["ext"] == {"demo": {"go": "on"}}
    text = _row(b)["text"]
    assert "Other: 1 setting Other does not know here." in text and "free" not in text


@pytest.mark.parametrize("verb", ["allow", "ignore"])
def test_a_click_on_a_value_that_changed_meanwhile_writes_nothing(pair, capsys, verb):
    a, b = pair
    _send(a, b, demo={"go": "off"})
    seen = _target(b, verb)
    _send(a, b, 14, demo={"go": "on"})
    before = load(b)
    code, said = _press(b, verb, seen, capsys)
    assert code == 2 and "changed" in said["error"] and "Look at it and choose again" in said["error"]
    assert load(b) == before and "ext" not in before
    assert not cli.read(b, "approved") and not cli.read(b, "ignored")
    assert "to “On”" in _row(b)["text"]  # the new one is asked
    assert _press(b, verb, _target(b, verb), capsys)[0] == 0
    assert (load(b).get("ext") or {}) == ({"demo": {"go": "on"}} if verb == "allow" else {})


def test_a_click_does_not_count_when_the_value_here_changed_meanwhile(pair, capsys):
    a, b = pair
    _send(a, b, demo={"go": "on"})
    seen = _target(b)
    edit(b, ext={"demo": {"go": "off"}})
    assert _press(b, "allow", seen, capsys)[0] == 2
    assert load(b)["ext"] == {"demo": {"go": "off"}}


def test_what_the_addon_notes_here_by_itself_does_not_stop_the_click(pair, capsys):
    a, b = pair
    _send(a, b, demo={"go": "on"})
    seen = _target(b)
    edit(b, ext={"demo": {"checks": "Failed", "last_run": "a minute ago"}})
    assert _press(b, "allow", seen, capsys)[0] == 0


@pytest.mark.parametrize("target", [f"{TID}:demo", f"{TID}:demo:", f"{TID}:demo:0000"])
def test_a_click_that_names_no_shown_value_writes_nothing(pair, capsys, target):
    a, b = pair
    _send(a, b, demo={"go": "on"})
    assert _press(b, "allow", target, capsys)[0] == 2
    assert "ext" not in load(b)


def test_the_command_says_what_waits_and_allows_exactly_that(pair, capsys):
    a, b = pair
    _send(a, b, demo={"go": "off"})
    old = _row(b)["cli"]
    _send(a, b, 14, demo={"go": "on"})
    capsys.readouterr()
    for line in (old, f"orch sync approve {TID} demo"):
        assert _orch(line, b) == 2
        said = capsys.readouterr().err
        assert "Merge when green from not set to “On”" in said and _row(b)["cli"] in said
        assert "ext" not in load(b)
    assert _orch(_row(b)["cli"], b) == 0
    assert "Allowed" in capsys.readouterr().out and load(b)["ext"] == {"demo": {"go": "on"}}


def test_the_command_ignores_exactly_what_was_shown(pair, capsys):
    a, b = pair
    _send(a, b, demo={"go": "on"})
    assert _orch(f"orch sync approve {TID} demo --ignore", b) == 2
    assert "--ignore" in capsys.readouterr().err
    assert _orch(_row(b)["cli"] + " --ignore", b) == 0
    assert "ext" not in load(b) and not [r for r in needs.rows(b) if r["kind"] == "sync:held"]


def test_the_line_stays_short_enough_for_the_page_and_names_the_rest(pair, monkeypatch, tmp_path):
    a, b = pair
    props = {f"setting_number_{i}": {"type": "boolean"} for i in range(60)}
    (tmp_path / "ext.json").write_text(json.dumps({"properties": props}), encoding="utf-8")
    _send(a, b, demo=dict.fromkeys(props, True))
    text = _row(b)["text"]
    assert len(text) <= 500 and text.endswith("Allow?") and " more" in text
