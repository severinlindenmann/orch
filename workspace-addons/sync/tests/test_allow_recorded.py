"""ORCH-6687: with the helper sandbox on, a field an add-on starts work on counts only when orch recorded who set it.
A person's own Allow of what came from another computer is such a record; what sync takes in by itself never is."""

import json

import pytest
from orch import adapters, addons, renew, sandbox, startnote, tickets
from test_step import at, save, success
from test_two_machines import both, edit, load, machines

from orch_sync import cli, needs

__all__ = ["machines"]
TID = "t_abc123"
SCHEMA = {"type": "object", "properties": {"go": {"type": "string", "x-orch-recorded": True}, "n": {}}}


@pytest.fixture
def pair(machines, monkeypatch, tmp_path):
    """Two computers with the add-on `demo`; the sandbox is on on the second."""
    a, b, _ = both(machines)
    (tmp_path / "ext.json").write_text(json.dumps(SCHEMA), encoding="utf-8")
    m = {"name": "demo", "dir": tmp_path, "ticket_ext": "ext.json"}
    monkeypatch.setattr(addons, "discover", lambda: {"demo": m})
    monkeypatch.setattr(addons, "active", lambda root: ["demo"])
    monkeypatch.setattr(adapters, "detect_env", lambda env: None)  # the suite may run under a helper
    for k in renew.RUN_MARKS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(tickets, "attended", lambda: False)
    sandbox.set_value(b, "sandbox.mode", "on", True)
    return a, b


def _from_a(a, b, **demo):
    edit(a, ext={"demo": demo})
    success(a)
    success(b)


def _held(root):
    return [r for r in needs.rows(root) if r["kind"] == "sync:held"]


def _shown(root):
    """What the button of the shown line carries: the ticket, the add-on and the code of exactly this change."""
    return _held(root)[0]["actions"][0]["target"]


def _counts(root):
    return startnote.field_here(root, load(root), "demo", "go")


def _click(root, monkeypatch, verb="allow", by="human:severin"):
    """The button on the signed-in page: the dashboard hands the command the person's one-time proof."""
    monkeypatch.setenv(renew.GRANT_ENV, renew.grant(root))
    assert cli.main(["--dir", str(root), "act", verb, "--by", by, "--json", "--", _shown(root)]) == 0


def test_a_persons_allow_is_recorded_and_counts(pair, monkeypatch):
    a, b = pair
    _from_a(a, b, go="on", n=1)
    assert "ext" not in load(b) and not startnote._answers(b).get(TID)  # held
    _click(b, monkeypatch)
    assert load(b)["ext"]["demo"] == {"go": "on", "n": 1} and _counts(b)
    noted = startnote._answers(b)[TID]
    assert list(noted) == ["+field:demo.go"] and noted["+field:demo.go"]["by"] == "human:severin"
    success(b)
    assert _counts(b)


def test_a_person_at_a_terminal_counts_too(pair, monkeypatch):
    a, b = pair
    _from_a(a, b, go="on")
    monkeypatch.setattr(tickets, "attended", lambda: True)
    assert cli.main(["--dir", str(b), "approve", TID, "demo", "--value", _shown(b).split(":")[2]]) == 0
    assert _counts(b)


@pytest.mark.parametrize("who", ["a name alone", "an agent's name", "a helper run", "an agent tool"])
def test_an_allow_no_person_is_proven_for_is_not_recorded(pair, monkeypatch, who):
    a, b = pair
    _from_a(a, b, go="on")
    by = "agent:claude" if who == "an agent's name" else "human:severin"
    value = _shown(b).split(":")[2]
    if who == "a name alone":
        assert cli.main(["--dir", str(b), "approve", TID, "demo", "--value", value, "--by", by]) == 0
    else:
        if who == "a helper run":
            monkeypatch.setenv("ORCH_RUN", "r_1")
        elif who == "an agent tool":
            monkeypatch.setattr(adapters, "detect_env", lambda env: "claude")
        _click(b, monkeypatch, by=by)
    assert load(b)["ext"]["demo"] == {"go": "on"} and not _counts(b)


def test_ignore_records_nothing_and_a_value_sent_again_is_held(pair, monkeypatch):
    a, b = pair
    _from_a(a, b, go="on")
    _click(b, monkeypatch, "ignore")
    assert "ext" not in load(b) and not startnote._answers(b).get(TID)
    _from_a(a, b, go="more")
    _click(b, monkeypatch)
    _from_a(a, b, go="other")
    assert load(b)["ext"]["demo"] == {"go": "more"} and _counts(b)  # the new one waits for its own Allow
    assert _held(b)


@pytest.mark.parametrize("left", [{"n": 2}, None], ids=["key gone", "block gone"])
def test_an_allowed_removal_ends_the_record(pair, monkeypatch, left):
    a, b = pair
    _from_a(a, b, go="on")
    _click(b, monkeypatch)
    doc = load(a)
    ext = {"ext": {"demo": left}} if left else {}
    save(a, value={**{k: v for k, v in doc.items() if k != "ext"}, **ext, "updated_at": at(14)})
    success(a)
    success(b)
    _click(b, monkeypatch)
    assert (load(b).get("ext") or {}).get("demo") == left and not startnote._answers(b).get(TID)


def test_an_allow_that_cannot_be_recorded_changes_nothing(pair, monkeypatch):
    a, b = pair
    _from_a(a, b, go="on")

    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(startnote, "_answers_change", full)
    monkeypatch.setenv(renew.GRANT_ENV, renew.grant(b))
    assert cli.main(["--dir", str(b), "act", "allow", "--json", "--by", "human:s", "--", _shown(b)]) == 2
    assert "ext" not in load(b) and _held(b) and not cli.read(b, "approved")
