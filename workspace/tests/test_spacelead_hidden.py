"""ORCH-4225: the hidden lead ticket of a space never shows on any surface (counts, search, Needs you, the
dashboard's tickets and calendar, Usage, the phone), even when it has an open question, a due day and history,
while the normal ticket of the same space does."""

import json

import pytest
from test_phone_load import conn  # noqa: F401  (fixture: a connected fake relay with one paired phone)

from orch import counts, needs, phone_view, spacelead, spaces, ticketindex, tickets

BY = ("--by", "human:tester")


def ok(run, *argv):
    code, out, err = run(*argv, "--json", *BY)
    assert code == 0, err
    return json.loads(out)


def path(proj, tid):
    return proj / ".orch" / "tickets" / f"{tid}.json"


@pytest.fixture
def world(proj, run, new_ticket):
    """A space, a normal ticket in it (with a question and a due day) and its hidden lead ticket given every
    reason to show: an open question, a due day, history lines, a Review-like title word."""
    sid = spaces.create(proj, "Quokka Expedition", "human:tester")["id"]
    normal = new_ticket("Pelican itinerary")
    t = tickets.load(proj, normal)
    t["space"] = sid
    t["due"] = "2026-12-20"
    tickets.save(proj, t)
    ok(run, "ask", normal, "Which pelican route?", "--option", "North", "--option", "South")
    lead = spacelead.ensure(proj, sid, "orch")
    assert tickets.hidden_kind(tickets.load(proj, lead)) == "space"
    real_q = tickets.load(proj, normal)["questions"][0]
    doc = json.loads(path(proj, lead).read_text(encoding="utf-8"))
    doc["questions"] = [{**real_q, "id": real_q["id"], "text": "Lead question about quokkas?"}]
    doc["due"] = "2026-12-20"
    doc["status"] = "active"
    doc["history"] = [
        *(doc.get("history") or []),
        {"at": "2026-12-15T10:00:00Z", "by": "orch", "what": "report", "report": "Quokka report line"},
    ]
    path(proj, lead).write_text(json.dumps(doc, indent=2), encoding="utf-8")
    ticketindex.rows(proj)  # the index sees the edit
    assert tickets.is_hidden(tickets.load(proj, lead))
    lead_title = tickets.load(proj, lead)["title"]
    assert "Quokka" in lead_title
    return {"sid": sid, "normal": normal, "lead": lead, "title": lead_title}


def test_counts_leave_the_lead_out(proj, run, world):
    listed = ok(run, "ticket", "list", "--all")
    rows = listed["tickets"] if isinstance(listed, dict) else listed
    ids = {r["id"] for r in rows}
    assert world["normal"] in ids
    assert world["lead"] not in ids
    assert world["lead"] not in {r["id"] for r in ticketindex.rows(proj)}
    assert world["normal"] in {r["id"] for r in ticketindex.rows(proj)}
    assert world["lead"] not in {t["id"] for t in tickets.list_all(proj)}
    c = counts.needs_you(tickets.list_all(proj))
    assert world["normal"] in c["tickets"]
    assert world["lead"] not in c["tickets"]


def test_search_leaves_the_lead_out(run, world):
    def found(word):
        out = ok(run, "ticket", "list", "--all", "--search", word)
        rows = out["tickets"] if isinstance(out, dict) else out
        return {r["id"] for r in rows}

    assert world["normal"] in found("Pelican")
    assert world["lead"] not in found("Quokka")
    assert world["lead"] not in found("Lead of")
    assert found("Quokka") == set()


def test_needs_you_leaves_the_lead_out(proj, run, world):
    rows = needs.core_rows(proj)
    tix = {r.get("ticket") for r in rows}
    assert world["normal"] in tix
    assert world["lead"] not in tix
    assert "Lead question about quokkas?" not in json.dumps(rows)
    out = ok(run, "needs")
    blob = json.dumps(out)
    assert world["normal"] in blob
    assert world["lead"] not in blob
    assert "quokkas" not in blob


@pytest.fixture
def dashboard(monkeypatch):
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "workspace-addons" / "dashboard" / "src"
    monkeypatch.syspath_prepend(str(src))
    from orch_dashboard import data

    return data


def test_board_leaves_the_lead_out(proj, world, dashboard):
    for load in (dashboard.load_tickets, dashboard.load_live_tickets):
        got = load(proj, dashboard.SELF)[0]
        ids = {t["id"] for t in got}
        assert world["normal"] in ids, load.__name__
        assert world["lead"] not in ids, load.__name__


def test_calendar_leaves_the_lead_out(proj, world, dashboard):
    """The calendar page puts every ticket with a due day on its day: it draws from these tickets."""
    for tix in (
        dashboard.load_tickets(proj, dashboard.SELF)[0],
        dashboard.load_live_tickets(proj, dashboard.SELF)[0],
    ):
        dated = {t["id"] for t in tix if t.get("due")}
        assert world["normal"] in dated
        assert world["lead"] not in dated
        assert world["title"] not in json.dumps(tix)


def test_usage_never_puts_a_card_on_the_lead(proj, world, monkeypatch):
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "workspace-addons" / "usage" / "src"
    monkeypatch.syspath_prepend(str(src))
    from orch_usage import sentence

    assert sentence.card_ticket(proj, world["normal"]) == world["normal"]
    card = sentence.card_ticket(proj, world["lead"])
    assert card != world["lead"]
    assert not tickets.is_hidden(tickets.load(proj, card))


def test_phone_leaves_the_lead_out(proj, run, conn, world):  # noqa: F811
    sent = phone_view.sync_open(proj)
    assert world["lead"] not in sent
    assert [m for m in conn.sent if m.get("ticket") == world["normal"]], "the normal ticket reaches the phone"
    assert not [m for m in conn.sent if m.get("ticket") == world["lead"]]
    assert world["title"] not in json.dumps(conn.sent)
    assert "quokkas" not in json.dumps(conn.sent)
    phone_view.queue_load(proj, world["lead"], "ph_" + "x" * 8, "m_lead")
    assert world["lead"] not in phone_view.sync_loads(proj)
