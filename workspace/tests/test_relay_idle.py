"""ORCH-2798 / ORCH-2797: the relay warns before it removes a silent phone (7 days) or unlinks a silent
workspace (30 days); the workspace shows the warning in `orch relay status` and on the Relay page. A saved
message the relay refuses for a phone names the phone (name and id) and the message, and saved messages for a
phone that is no longer paired are taken out at the next refresh, once, with one line that names it."""

import json

from fakes import WS

PHONE = {"id": "ph_a1b2c3d4e5", "name": "My iPhone"}
OTHER = {"id": "ph_z9y8x7w6v5", "name": "Work iPhone"}
UNTIL = "2026-12-09T10:00:00Z"


def connect(run, srv, phones=(), workspaces=()):
    srv.snapshot["workspaces"]["phones"] = list(phones)
    srv.snapshot["workspaces"]["workspaces"] = list(workspaces)
    assert run("relay", "connect", srv.url, "--workspace", WS, "--token", srv.token)[0] == 0


def save(proj, mid, to, text):
    """A message saved in the outbox while the relay was away (as relay.send writes it)."""
    msg = {
        "schema": "orch.msg/1",
        "id": mid,
        "from": WS,
        "to": to,
        "type": "text",
        "created_at": "2026-12-01T10:00:00Z",
        "body": {"text": text},
    }
    d = proj / ".orch" / "outbox"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{mid}.json").write_text(json.dumps(msg), encoding="utf-8")


def outbox(proj):
    return sorted(p.stem for p in (proj / ".orch" / "outbox").glob("m_*.json"))


def test_status_and_page_show_the_warning(proj, run, rel):
    warned = {**PHONE, "idle_warning": True, "idle_until": UNTIL, "days_left": 2}
    ws = {
        "id": "ws_bern000001",
        "name": "Bern",
        "description": "d",
        "tags": [],
        "online": False,
        "last_seen": None,
        "idle_warning": True,
        "idle_until": UNTIL,
    }
    connect(run, rel, [warned, {**OTHER, "idle_warning": False, "idle_until": UNTIL}], [ws])
    code, out, _ = run("relay", "status")
    assert code == 0
    assert '"My iPhone" (ph_a1b2c3d4e5) has had no contact for a while: the relay removes it' in out
    assert "must be paired again" in out
    assert 'The workspace "Bern" has had no contact for a while: the relay unlinks it' in out
    assert not [x for x in out.splitlines() if "Work iPhone" in x and "no contact" in x], "no warning"
    st = json.loads(run("relay", "status", "--json")[1])
    assert [x["id"] for x in st["idle_notices"]] == ["ph_a1b2c3d4e5", "ws_bern000001"]
    view = json.loads(run("relay", "view", "--json")[1])
    # ORCH-4022: the page hides ids (empty brackets), cuts at 200 characters and a person needs no command
    n = view["notice"]
    assert n.startswith('The phone "My iPhone" has had no contact')
    assert view["notice_tone"] == "warn"
    assert "ph_" not in n and "()" not in n and "orch relay" not in n
    assert n.endswith("1 more is removed soon too.") and len(n) <= 200


def test_no_warning_no_notice(proj, run, rel):
    connect(run, rel, [PHONE])
    code, out, _ = run("relay", "status")
    assert code == 0 and "no contact" not in out
    assert "idle_notices" not in json.loads(run("relay", "status", "--json")[1])


def test_a_refused_saved_message_names_the_phone_and_the_message(proj, run, rel):
    connect(run, rel, [PHONE])

    def refuse(m, q, body):
        msg = json.loads(body)
        if msg["to"].startswith("ph_"):
            return 403, {"error": "not_allowed", "message": "The phone is not paired with Pilatus."}
        rel.sent.append(msg)
        return 201, {"id": msg["id"]}

    rel.routes.insert(0, ("POST", "/v1/messages", refuse))
    save(proj, "m_aaaaaaaaaaaaaaa1", PHONE["id"], "The build is green, ready to ship")
    code, out, err = run("relay", "inbox")
    assert code == 0
    line = next(x for x in err.splitlines() if "could not be sent" in x)
    assert 'to the phone "My iPhone" (ph_a1b2c3d4e5)' in line
    assert '"The build is green, ready to ship"' in line
    assert "The phone is not paired with Pilatus." in line and "[m_aaaaaaaaaaaaaaa1]" in line
    assert outbox(proj) == []


def test_refresh_takes_out_saved_messages_for_a_phone_that_is_gone(proj, run, rel):
    connect(run, rel, [PHONE, OTHER])
    rel.stop()  # nothing goes out while the messages are saved
    save(proj, "m_aaaaaaaaaaaaaaa1", PHONE["id"], "one")
    save(proj, "m_aaaaaaaaaaaaaaa2", PHONE["id"], "two")
    save(proj, "m_aaaaaaaaaaaaaaa3", OTHER["id"], "still paired")
    from fakes import make_relay

    # the relay removed My iPhone (a silent week); Work iPhone stays
    srv = make_relay().start()
    try:
        srv.snapshot["workspaces"]["phones"] = [OTHER]
        cfg = proj / ".orch" / "secrets" / "relay.json"
        if cfg.is_file():
            c = json.loads(cfg.read_text(encoding="utf-8"))
            c["url"] = srv.url
            cfg.write_text(json.dumps(c), encoding="utf-8")
        from orch import relay

        line = relay.refresh(proj)
        assert '2 saved messages for the phone "My iPhone" (ph_a1b2c3d4e5) removed' in line, line
        assert outbox(proj) == ["m_aaaaaaaaaaaaaaa3"]
        why = relay.not_sent(proj)
        assert "My iPhone" in why["m_aaaaaaaaaaaaaaa1"] and "m_aaaaaaaaaaaaaaa3" not in why
    finally:
        srv.stop()


def test_an_older_relay_without_a_phone_list_drops_nothing(proj, run, rel):
    connect(run, rel, [PHONE])
    rel.stop()
    save(proj, "m_aaaaaaaaaaaaaaa1", PHONE["id"], "one")
    from orch import relay

    snap = {"version": 2, "workspaces": {"schema": "orch.workspaces/1", "self": WS, "workspaces": []}}
    assert relay._drop_for_gone_phones(proj, snap, {PHONE["id"]: PHONE["name"]}) == ""
    assert outbox(proj) == ["m_aaaaaaaaaaaaaaa1"]


def test_page_notice_of_a_browser_with_a_long_name_fits_the_page(proj, run, rel):
    long = {"id": "ph_a1b2c3d4e5", "name": "Smoke r66 browser " * 6, "kind": "browser"}
    other = {"id": "ph_z9y8x7w6v5", "name": "Work", "idle_warning": True, "idle_until": UNTIL}
    connect(
        run,
        rel,
        [{**long, "idle_warning": True, "idle_until": UNTIL}, other, {**other, "id": "ph_q1w2e3r4t5"}],
    )
    n = json.loads(run("relay", "view", "--json")[1])["notice"]
    assert n.startswith('The browser "Smoke r66 browser') and "ph_" not in n and "()" not in n
    assert len(n) <= 200 and n.endswith("2 more are removed soon too.")
