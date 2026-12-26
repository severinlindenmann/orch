"""ORCH-5547: a workspace moved to another computer with a connect code. The old computer says so on
Home, and the other workspace has a row on Home for the messages that wait until its new key is accepted."""

import json

from test_relay_client import PEER, connect

from orch import msgtrust, relay_view


def needs(run) -> list[dict]:
    code, out, _ = run("relay", "needs", "--json")
    assert code == 0
    got = json.loads(out)
    return got["items"] if isinstance(got, dict) else got


def test_home_of_the_old_computer_says_the_relay_refuses_it(proj, run, rel):
    connect(run, rel)
    assert not [r for r in needs(run) if r["kind"] == "relay:key-refused"]
    good, rel.token = rel.token, "orn_" + "Z" * 43  # another computer used the connect code
    assert run("relay", "inbox")[0] == 2  # any look at the relay finds out; `needs` itself asks nobody
    calls = len(rel.calls)
    (row,) = [r for r in needs(run) if r["kind"] == "relay:key-refused"]
    assert len(rel.calls) == calls, "Home asks the relay nothing"
    assert "no longer accepts" in row["text"] and "another computer" in row["text"]
    assert "Settings, Relay" in row["text"] and row["tone"] == "warn"
    assert row["actions"] == [{"label": "Later", "later": True}]
    rel.token = good  # connected again: the row leaves with the first call that goes through
    assert run("relay", "inbox")[0] == 0
    assert not [r for r in needs(run) if r["kind"] == "relay:key-refused"]


def test_the_open_relay_page_finds_out_by_itself(proj, run, rel):
    """Nothing waits to be sent and no `orch relay` command runs: the page itself hears the refusal."""
    connect(run, rel)
    assert relay_view.view(proj)["header"]["status"]["label"] == "Connected"
    rel.token = "orn_" + "Z" * 43
    v = relay_view.view(proj)
    assert v["header"]["status"] == {"label": "Not connected", "tone": "warn"}
    assert v["header"]["link"] == {"label": "Connect Relay", "to": "app:settings/phone"}
    assert "no longer accepts" in v["notice"]
    assert next(b for b in v["blocks"] if b["type"] == "workspaces")["unreachable"] is True
    assert [r["kind"] for r in needs(run)] == ["relay:key-refused"]
    rel.stop()  # refused, and then no answer at all: the refusal is still what the person must know
    assert relay_view.view(proj)["header"]["status"]["label"] == "Not connected"


def contact(**kw):
    return {
        "id": PEER,
        "name": "Shop",
        "kind": "workspace",
        "state": "changed",
        "accepted_by": "human:tester",
        "accepted_at": "2026-11-26T09:00:00Z",
        "held": 2,
        **kw,
    }


def test_home_has_a_row_for_a_changed_key_with_held_messages(proj, monkeypatch):
    rows = {}

    def of(**kw):
        monkeypatch.setattr(msgtrust, "contacts", lambda root: [contact(**kw)])
        return [r for r in relay_view.needs(proj) if r["kind"] == "relay:workspace-key"]

    (rows["two"],) = of()
    assert (
        rows["two"]["id"] == f"relay:workspace-key:{PEER}"
        and rows["two"]["title"] == "Check Shop in Contacts"
    )
    assert "2 messages from Shop wait" in rows["two"]["text"] and "If it moved" in rows["two"]["text"]
    assert rows["two"]["actions"] == [{"label": "Later", "later": True}] and rows["two"]["tone"] == "warn"
    (one,) = of(held=1, accepted_by="relay-pairing")
    assert "1 message from Shop waits" in one["text"]
    assert of(held=0) == [], "nothing waits: Contacts shows the changed key, Home stays quiet"
    assert of(state="accepted") == [] and of(state="withdrawn") == [], "taken back by a person: no news"
