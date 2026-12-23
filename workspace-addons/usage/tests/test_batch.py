"""One Save for many changes from the Usage page (ORCH-83, draft C): the page sends every change at once."""

import io
import json

import pytest

from orch_usage import batch, page, store
from orch_usage import cli as usage_cli


def _model(ws):
    return page.build(usage_cli.gather(ws), ws)


@pytest.fixture
def save(cli, ws, monkeypatch):
    monkeypatch.delenv("ORCH_RUN", raising=False)
    monkeypatch.delenv("ORCH_AGENT", raising=False)
    monkeypatch.setattr("orch.tickets.agent_tool", lambda: None)  # a person in a terminal, not a helper

    def run(changes, revision=None, by="human:owner"):
        m = _model(ws)
        form = json.dumps({"changes": changes})
        monkeypatch.setattr("sys.stdin", io.StringIO(form))
        rev = revision if revision is not None else m["rules_save"]["revision"]
        code, out, err = cli("act", "save", m["rules_save"]["item"], "--value", rev, "--by", by)
        return code, out, err

    return run


def _error(out, err):
    """A refusal: the JSON answer with --json, else the plain line on stderr."""
    try:
        return json.loads(out)["error"]
    except (ValueError, KeyError):
        return err


def _subs(ws):
    return sorted(
        (a for a in store.load(ws)["accounts"] if a["type"] == "subscription"), key=lambda a: a["order"]
    )


def test_every_change_is_saved_with_one_save(fake_switcher, ws, save):
    _model(ws)  # the readers list the three subscriptions once
    first, second, _ = _subs(ws)
    code, out, err = save(
        [["limit", f"{first['id']}:5h:95"], ["order", f"{second['id']}:1"], ["off", first["id"]]]
    )
    assert code == 0, err
    lines = out.strip().splitlines()
    assert len(lines) == 1  # one answer for the dashboard, not one per change
    answer = json.loads(lines[0])
    assert (
        answer["saved"] == 3 and answer["of"] == 3 and answer["refused"] is None and answer["changed"] is True
    )
    subs = _subs(ws)
    assert subs[0]["id"] == second["id"]
    moved = store.find(store.load(ws)["accounts"], first["id"])
    assert moved["on"] is False
    assert any(lim["period"] == "5h" and lim["value"] == 95 for lim in moved["rule"]["limits"])
    assert answer["revision"] == batch.revision(ws) == _model(ws)["rules_save"]["revision"]
    whats = [r for r in store.history(ws) if r.get("who") == "human:owner"]
    assert len(whats) >= 3


def test_a_model_stop_is_saved_with_the_rest(fake_switcher, ws, save):
    """ORCH-4914: Change rules is the one place for every stop, so its one Save takes a model's stop too."""
    _model(ws)
    first = _subs(ws)[0]
    code, out, err = save([["limit", f"{first['id']}:week:80"], ["stop", f"{first['id']}:fable:48"]])
    assert code == 0 and json.loads(out)["saved"] == 2, err
    rule = store.find(store.load(ws)["accounts"], first["id"])["rule"]
    assert rule["model_stops"] == {"fable": 48} and rule["limits"][0]["value"] == 80
    whats = [r["what"] for r in store.history(ws)]
    assert "stops at 80% (week)" in whats and "stops at 48% (Fable week)" in whats
    acc = next(a for a in _model(ws)["accounts"] if a["id"] == first["id"])
    assert acc["model_stops"] == {"fable": 48} and acc["default_stops"] == {"5h": 90.0}


def test_a_save_from_an_older_page_changes_nothing(fake_switcher, ws, save, cli):
    _model(ws)
    first = _subs(ws)[0]
    before = json.dumps(store.load(ws)["accounts"], sort_keys=True)
    code, out, err = save([["off", first["id"]]], revision="0" * 64)
    assert code == 2 and "changed since the page was opened" in _error(out, err)
    assert json.dumps(store.load(ws)["accounts"], sort_keys=True) == before


def test_reading_the_use_again_does_not_make_the_page_old(fake_switcher, ws):
    _model(ws)
    rev = batch.revision(ws)
    _model(ws)  # the readers sync again (use, fetched time)
    assert batch.revision(ws) == rev


@pytest.mark.parametrize(
    "change",
    [
        ["remove", "a_aaaaaa"],  # removing stays its own click
        ["limit", "a_zzzzzz:5h:90"],  # no such account
        ["limit", "not a target"],
        ["limit"],
    ],
)
def test_a_wrong_change_is_refused_before_any_runs(fake_switcher, ws, save, change):
    _model(ws)
    first = _subs(ws)[0]
    before = json.dumps(store.load(ws)["accounts"], sort_keys=True)
    code, out, err = save([["off", first["id"]], change])
    assert code == 2 and _error(out, err)
    assert json.dumps(store.load(ws)["accounts"], sort_keys=True) == before


def test_a_refused_change_stops_the_rest_and_says_which(fake_switcher, ws, save):
    _model(ws)
    first, second, _ = _subs(ws)
    code, out, err = save([["off", second["id"]], ["limit", f"{first['id']}:5h:150"], ["off", first["id"]]])
    assert code == 0, err
    answer = json.loads(out)
    assert answer["saved"] == 1 and answer["of"] == 3
    assert answer["refused"]["index"] == 1 and answer["refused"]["error"]
    accounts = store.load(ws)["accounts"]
    assert store.find(accounts, second["id"])["on"] is False  # saved before the refusal
    assert store.find(accounts, first["id"])["on"] is True  # after it: not run


def test_nothing_to_save_and_too_many_are_refused(fake_switcher, ws, save):
    _model(ws)
    first = _subs(ws)[0]
    assert save([])[0] == 2
    assert save([["off", first["id"]]] * (batch.MAX_CHANGES + 1))[0] == 2


def test_a_helper_cannot_save_the_page(fake_switcher, ws, save):
    _model(ws)
    first = _subs(ws)[0]
    code, out, err = save([["off", first["id"]]], by="agent:claude")
    assert code == 2 and "A person saves" in _error(out, err)
    assert store.find(store.load(ws)["accounts"], first["id"])["on"] is True
