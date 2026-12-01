"""ORCH-2550 (owner 29 Nov, break 7): a workspace with no paired phone is never told its message went "to
the phones". One plain line says no phone got it and how to pair one; the Relay page says the same."""

import json

from fakes import WS

PHONE = {"id": "ph_a1b2c3d4e5", "name": "My iPhone"}


def connect(run, srv, phones=()):
    srv.snapshot["workspaces"]["phones"] = list(phones)
    assert run("relay", "connect", srv.url, "--workspace", WS, "--token", srv.token)[0] == 0


def test_a_text_to_the_phones_with_no_phone_paired_says_so(proj, run, rel):
    connect(run, rel)
    code, out, _ = run("relay", "send", "phones", "hello phone")
    assert code == 0, "still sent: a subscriber the admin added may read it"
    first = out.splitlines()[0]
    assert first.startswith("No phone is paired with this workspace, so no phone got this message.")
    assert "ask your admin for a phone code" in first and "Message sent to the phones." not in out
    assert [m["to"] for m in rel.sent if m["type"] == "text"] == ["phones"]
    assert json.loads(run("relay", "send", "phones", "again", "--json")[1])["no_phone"] is True


def test_with_a_phone_paired_the_line_is_as_before(proj, run, rel):
    connect(run, rel, [PHONE])
    code, out, _ = run("relay", "send", "phones", "hello phone")
    assert code == 0 and out.splitlines()[0] == "Message sent to the phones."
    assert "no_phone" not in json.loads(run("relay", "send", "phones", "again", "--json")[1])


def test_a_phone_paired_a_moment_ago_counts(proj, run, rel):
    """The saved list is older than the phone: it is fetched once more before anybody is told "no phone"."""
    connect(run, rel)
    rel.snapshot["workspaces"]["phones"] = [PHONE]
    code, out, _ = run("relay", "send", "phones", "hello phone")
    assert code == 0 and out.splitlines()[0] == "Message sent to the phones."


def test_a_question_for_the_phone_with_no_phone_paired_says_so(proj, run, rel):
    connect(run, rel)
    tid = json.loads(run("ticket", "new", "Pick a colour", "--json")[1])["id"]
    code, out, err = run(
        "ask", tid, "Red or blue?", "--option", "Red", "--option", "Blue", "--recommend", "Red", "--phone"
    )
    assert code == 0, err
    assert "No phone is paired with this workspace, so no phone got this question." in out
    rel.snapshot["workspaces"]["phones"] = [PHONE]
    code, out, err = run(
        "ask", tid, "Big or small?", "--option", "Big", "--option", "Small", "--recommend", "Big", "--phone"
    )
    assert code == 0 and "No phone is paired" not in out


def test_the_relay_page_says_the_same(proj, run, rel):
    connect(run, rel)
    assert run("relay", "send", "phones", "hello phone")[0] == 0
    view = json.loads(run("relay", "view", "--json")[1])
    recent = next(b for b in view["blocks"] if b.get("title") == "Recent messages")
    (row,) = [i for i in recent["items"] if "hello phone" in (i.get("subtitle") or "")]
    assert {"label": "No phone is paired", "tone": "warn"} in row["chips"]
    assert row["detail"][0]["value"].startswith("No phone is paired with this workspace")
    # once a phone is paired, a new message has no such mark
    rel.snapshot["workspaces"]["phones"] = [PHONE]
    assert run("relay", "send", "phones", "second hello")[0] == 0
    view = json.loads(run("relay", "view", "--json")[1])
    recent = next(b for b in view["blocks"] if b.get("title") == "Recent messages")
    (row,) = [i for i in recent["items"] if "second hello" in (i.get("subtitle") or "")]
    assert not [c for c in row.get("chips") or [] if c["label"] == "No phone is paired"]
