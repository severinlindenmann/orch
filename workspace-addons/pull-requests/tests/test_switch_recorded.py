"""ORCH-6687: with the sandbox on, "Merge when green" counts only when orch itself recorded who switched it on: a
helper in the sandbox writes ticket files."""

import json
from pathlib import Path

import pytest
from orch import addons, sandbox, startnote, tickets
from orch.errors import Refused
from test_queue import url
from test_queue_alone import SaidGitHub
from test_queue_card_forged import _edit, _on

import orch_pull_requests
from orch_pull_requests import store, switch

KEY = f"{switch.ADDON}.{switch.FIELD}"
ME = "human:severin"


@pytest.fixture(autouse=True)
def turned_on(monkeypatch):
    m = addons._installed_manifest(Path(orch_pull_requests.__file__).with_name("orch-addon.toml"))
    monkeypatch.setattr(addons, "discover", lambda: {switch.ADDON: m})
    monkeypatch.setattr(addons, "active", lambda root: [switch.ADDON])


def _ticket(ws, n=1, on=False):
    ext = {switch.ADDON: {switch.FIELD: switch.ON}} if on else None
    tid = tickets.create(ws, f"Change {n}", ME, ext=ext)["id"]
    tickets.ref_add(ws, tid, url(n), "agent:t")
    return tid


def _set(ws, tid, value="on", by=ME):
    schema = addons.active_ext_schema(ws, switch.ADDON)
    tickets.ext_set(ws, tid, switch.ADDON, json.dumps({switch.FIELD: value}), by, schema=schema)


def _forge(ws, tid, value="on"):
    _edit(
        ws, tid, lambda t: t.setdefault("ext", {}).setdefault(switch.ADDON, {}).update({switch.FIELD: value})
    )


def _tend(ws, gh=None):
    return switch.tend(ws, gh or SaidGitHub({n: {} for n in range(1, 5)}), log=lambda s: None)


def _said(ws, tid):
    return [h["text"] for h in tickets.load(ws, tid)["history"] if "did not put" in h["text"]]


def test_a_switch_a_helper_wrote_puts_nothing_in_line_and_the_ticket_says_why_once(ws):
    _on(ws)
    tid = _ticket(ws)
    _forge(ws, tid)
    for _ in range(3):
        assert _tend(ws)["added"] == []
    assert store.read(ws) == []
    [line] = _said(ws, tid)
    assert "Turn it off and on again" in line


@pytest.mark.parametrize("by", [ME, "agent:claude"])
def test_a_switch_orch_set_counts_as_before(ws, by):
    _on(ws)
    tid = _ticket(ws)
    _set(ws, tid, by=by)
    assert _tend(ws)["added"] == [url(1)] and not _said(ws, tid)


def test_a_new_ticket_made_with_the_switch_counts(ws):
    _on(ws)
    _ticket(ws, on=True)
    assert _tend(ws)["added"] == [url(1)]


def test_a_switch_from_before_the_sandbox_counts(ws):
    tid = _ticket(ws)
    _set(ws, tid)
    _on(ws)
    assert _tend(ws)["added"] == [url(1)]


def test_a_workspace_that_had_the_sandbox_on_before_the_update_keeps_its_switches_once(ws):
    _on(ws)
    old, new = _ticket(ws, 1), _ticket(ws, 2)
    sandbox._save(ws, lambda mine: mine.pop("fields", None))  # as an older orch left it
    _forge(ws, old)  # stands for a switch a person set before the update
    assert _tend(ws)["added"] == [url(1)]
    _forge(ws, new)
    assert _tend(ws)["added"] == []


@pytest.mark.parametrize("how", ["off", "unset", "block"])
def test_switched_off_by_a_person_it_does_not_come_back(ws, how):
    _on(ws)
    tid = _ticket(ws)
    _set(ws, tid)
    assert _tend(ws)["added"] == [url(1)]
    if how == "off":
        _set(ws, tid, "off")
    else:
        tickets.ext_unset(ws, tid, KEY if how == "unset" else switch.ADDON, ME)
    assert _tend(ws)["removed"] == [url(1)]
    _forge(ws, tid)
    assert _tend(ws)["added"] == []


def test_switched_off_on_another_computer_it_does_not_come_back(ws):
    """Sync puts the other computer's ticket in the file; nothing here recorded it."""
    _on(ws)
    tid = _ticket(ws)
    _set(ws, tid)
    _forge(ws, tid, "off")
    _tend(ws)
    _forge(ws, tid)
    assert _tend(ws)["added"] == []
    _set(ws, tid)  # said here again, on what the file already says
    assert _tend(ws)["added"] == [url(1)]


def test_another_write_to_the_add_ons_data_does_not_make_a_forged_switch_count(ws):
    _on(ws)
    tid = _ticket(ws)
    _forge(ws, tid)
    schema = addons.active_ext_schema(ws, switch.ADDON)
    tickets.ext_set(ws, tid, switch.ADDON, '{"checks": "Passed"}', "agent:pull-requests", schema=schema)
    tickets.log(ws, tid, "a line", ME)
    assert _tend(ws)["added"] == []


def test_what_a_helper_switched_on_stays_refused_when_the_sandbox_goes_off_and_on(ws):
    _on(ws)
    forged, real = _ticket(ws, 1), _ticket(ws, 2)
    _forge(ws, forged)
    _set(ws, real)
    for value in ("off", "on"):
        _on(ws, value)
        assert url(1) not in _tend(ws)["added"]
        assert store.find(store.read(ws), url(2))
    _on(ws, "off")
    _set(ws, forged)
    assert _tend(ws)["added"] == [url(1)]


def test_with_the_sandbox_off_the_file_counts_and_nothing_is_noted(ws):
    tid = _ticket(ws)
    _forge(ws, tid)
    _set(ws, _ticket(ws, 2))
    assert sorted(_tend(ws)["added"]) == [url(1), url(2)]
    assert not startnote._file().with_name(startnote.ANSWERS).exists()
    assert not sandbox._file().exists()


def test_a_note_nobody_can_read_puts_nothing_in_line_and_says_so_on_no_ticket(ws):
    _on(ws)
    tid = _ticket(ws)
    _set(ws, tid)
    note = startnote._file().with_name(startnote.ANSWERS)
    good = note.read_text(encoding="utf-8")
    note.write_text("{", encoding="utf-8")
    with pytest.raises(store.Refused, match="cannot be read"):
        _tend(ws)
    assert not _said(ws, tid)
    note.write_text(good, encoding="utf-8")
    assert _tend(ws)["added"] == [url(1)]


def test_a_switch_that_cannot_be_recorded_is_not_set(ws, monkeypatch):
    _on(ws)
    tid = _ticket(ws)

    def full(*a):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(startnote, "_answers_change", full)
    with pytest.raises(Refused, match="No space left"):
        _set(ws, tid)
    assert switch.ADDON not in (tickets.load(ws, tid).get("ext") or {})
