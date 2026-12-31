"""ORCH-5816: two finished tickets stood in Needs you as two equal cards, "Is this done?", with no ticket and
no result. The one message to the person's devices names the ticket and says its one-line result."""

from __future__ import annotations

import pytest
from conftest import ensure_keys
from fakes import WS

from orch import net, onesend, phone_view, tickets

SECRET = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" + "k1L2m3N4o5P6"


@pytest.fixture
def phone(proj, run, rel):
    ensure_keys(proj)
    rel.snapshot["workspaces"]["phones"] = [
        {"id": "ph_iphone0001", "name": "iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def _sent(proj, monkeypatch, title, summary=None):
    """The v2 item of the review question of a ticket that goes to Review."""
    t = tickets.create(proj, title, "human:me")
    if summary:
        tickets.set_summary(proj, t["id"], summary, "agent:helper")
    tickets.set_status(proj, t["id"], "review", "human:me")
    out = []
    monkeypatch.setattr(onesend, "wire", lambda root, m: out.append(onesend.to_person(root, m)) or m)
    phone_view.sync_reviews(proj)
    (m,) = [x for x in out if x and x.get("subtype") == "review"]
    return m


def test_the_question_names_its_ticket_and_the_result(proj, phone, monkeypatch):
    m = _sent(proj, monkeypatch, "Leaflet for the market", "Leaflet written with three prices.")
    assert m["summary"] == "Is this done? Leaflet for the market"
    assert m["details"] == "Leaflet written with three prices."
    assert [o["label"] for o in m["request"]["options"]] == ["accept", "changes"], "the wire words stay"
    assert m["body"]["review"] is True


def test_without_a_result_only_the_ticket_is_named(proj, phone, monkeypatch):
    m = _sent(proj, monkeypatch, "Poster")
    assert m["summary"] == "Is this done? Poster" and "details" not in m


def test_a_long_title_stays_within_the_summary_limit(proj, phone, monkeypatch):
    m = _sent(proj, monkeypatch, "Poster " * 28)
    assert m["summary"].startswith("Is this done? Poster Poster") and len(m["summary"]) <= 200


def test_a_result_that_cannot_be_shown_safely_is_left_out(proj, phone, monkeypatch):
    t = tickets.create(proj, "Poster", "human:me")
    f = tickets.ticket_path(proj, t["id"])
    doc = net.read_json(f, {})
    doc["summary"] = f"The key is {SECRET}"  # by hand: orch itself refuses to save it
    net.write_json(f, doc)
    tickets.set_status(proj, t["id"], "review", "human:me")
    out = []
    monkeypatch.setattr(onesend, "wire", lambda root, m: out.append(onesend.to_person(root, m)) or m)
    phone_view.sync_reviews(proj)
    (m,) = [x for x in out if x and x.get("subtype") == "review"]
    assert SECRET not in str(m)
