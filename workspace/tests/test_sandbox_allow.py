"""Allow for this ticket (ORCH-4383): only a person opens a folder or an address, for one ticket, until it is
taken back or the ticket is over; nothing a helper can write opens anything."""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

from orch import sandbox, sandbox_allow, sandbox_proxy, sandboxrun, tickets
from orch.errors import Refused

pytestmark = pytest.mark.skipif(os.name == "nt", reason="no engine on Windows yet")
ME, HELPER = "human:anna", "agent:claude"


@pytest.fixture
def home(tmp_path_factory, monkeypatch):
    h = tmp_path_factory.mktemp("home") / "person"
    (h / "Pictures" / "Shop photos").mkdir(parents=True)
    monkeypatch.setattr(sandbox_allow, "_account", lambda: os.path.realpath(h))
    return Path(os.path.realpath(h))


@pytest.fixture
def tid(proj, new_ticket, home, monkeypatch):
    monkeypatch.setitem(
        sandbox.ENGINES[sys.platform if sys.platform == "darwin" else "linux"], "limits", True
    )
    sandbox.set_value(proj, "sandbox.mode", "on", person=True)
    sandbox.set_value(proj, "sandbox.network", "list", person=True)
    return new_ticket()


def ask(proj, tid, **kw):
    return sandbox_allow.ask(proj, tid, "Two photos for the first page.", HELPER, **kw)[1]


def say(proj, tid, q, text=sandbox_allow.YES, by=ME, person=True, via="dashboard"):
    return tickets.answer(
        proj, tid, q["id"], text, by, via, person=person, expected_question_digest=tickets.question_digest(q)
    )


def test_a_persons_yes_opens_the_folder_for_this_ticket_only(proj, tid, home, new_ticket):
    q = ask(proj, tid, path="~/Pictures/Shop photos")
    assert q["options"] == [sandbox_allow.YES, sandbox_allow.NO] and q["recommended"] is None
    assert "Pictures/Shop photos" in q["facts"][0] and "Two photos" in q["facts"][-1]
    assert sandbox_allow.folders(proj, tid) == []
    say(proj, tid, q)
    assert sandbox_allow.folders(proj, tid) == [home / "Pictures" / "Shop photos"]
    assert sandbox_allow.folders(proj, new_ticket()) == []
    assert "Shop photos" in sandbox.prompt_lines(proj, tid)[0]
    seen = sandbox_allow.view(proj, tickets.load(proj, tid))
    assert seen["stopped"] == [] and seen["allowed"][0]["shown"] == os.path.join("Pictures", "Shop photos")


@pytest.mark.parametrize(
    "who", [{"by": HELPER}, {"person": False}, {"by": HELPER, "via": "phone", "person": False}]
)
def test_only_a_person_allows(proj, tid, who):
    q = ask(proj, tid, host="photos.example.com")
    with pytest.raises(Refused):
        say(proj, tid, q, **who)
    assert not sandbox_allow.allowed(proj, tid)


def test_a_person_who_may_not_start_work_cannot_allow(proj, tid, monkeypatch):
    from orch import people

    q = ask(proj, tid, host="photos.example.com")
    monkeypatch.setattr(people, "person_may", lambda root, by, *r: "start" not in r)
    with pytest.raises(Refused, match="may not start work"):
        say(proj, tid, q)
    assert not sandbox_allow.allowed(proj, tid)
    say(proj, tid, q, sandbox_allow.NO)  # a no opens nothing: anyone who answers


def test_the_ticket_file_opens_nothing(proj, tid, home):
    """A helper writes its ticket's file: a yes put there, other words, another place."""
    q = ask(proj, tid, path="~/Pictures/Shop photos")
    (home / "Taxes").mkdir()
    p = tickets.tickets_dir(proj) / f"{tid}.json"

    def write(**change):
        doc = json.loads(p.read_text(encoding="utf-8"))
        doc["questions"][0].update(change)
        p.write_text(json.dumps(doc), encoding="utf-8")
        return tickets.load(proj, tid)["questions"][0]

    other = {"sandbox": {**q["action"]["sandbox"], "what": str(home / "Taxes")}}
    for change in ({"action": other}, {"action": q["action"], "text": "May I tidy up?"}):
        bad = write(**change)
        with pytest.raises(Refused, match="changed after"):
            say(proj, tid, bad)
        assert sandbox_allow.view(proj, tickets.load(proj, tid))["stopped"][0]["state"] == "changed"
    write(text=q["text"], answer=sandbox_allow.YES, answered_by=ME)
    assert sandbox_allow.allowed(proj, tid) == []


def test_places_no_ticket_may_open(proj, tid, home):
    for p in (".ssh", ".config/gh", "Library/Keychains", "Documents/.keys"):
        (home / p).mkdir(parents=True)
        with pytest.raises(Refused, match="keys or settings"):
            ask(proj, tid, path=str(home / p))
    for p in (home, home.parent, "/", "/etc", "/Users/somebody-else/Documents", home / "Library"):
        with pytest.raises(Refused):
            ask(proj, tid, path=str(p))
    for p in ("Pictures", "~/a\u202eb", "~/a\nb", "~/" + "x" * 200):
        with pytest.raises(Refused):
            ask(proj, tid, path=p)
    assert sandbox_allow.never(proj, str(home / "Library/CloudStorage/OneDrive/Shop")) is None
    for a in (
        "localhost",
        "127.0.0.1",
        "169.254.169.254",
        "0.0.0.0",
        "https://x.example",
        "a b",
        "x.example:0",
    ):
        with pytest.raises(Refused):
            ask(proj, tid, host=a)
    assert not tickets.load(proj, tid)["questions"]


@pytest.mark.parametrize(
    "spelled",
    # ORCH-6767: the computer reads all of these as itself: refused in the same words as 127.0.0.1
    "127.1 127.0.1 2130706433 0x7f000001 0x7f.0.0.1 0177.0.0.1 127.1:8000 0 0xa9fea9fe".split(),
)
def test_every_spelling_of_this_computers_own_address_is_refused(spelled):
    with pytest.raises(Refused, match="^That address is this computer itself"):
        sandbox_allow.address(spelled)


def test_another_computers_address_is_still_one_to_ask_for():
    for a in ("8.8.8.8", "134744072", "1password.com", "0x.example.com", "photos.example.com:8443"):
        assert sandbox_allow.address(a) == a


def test_a_folder_that_is_gone_a_link_or_a_workspace_stays_closed(proj, tid, home):
    pics = home / "Pictures"
    (pics / "way").symlink_to(home / "Pictures" / "Shop photos")
    (pics / "other" / "ws" / ".orch").mkdir(parents=True)
    for name, said in (("gone", "can't find"), ("way", "another folder"), ("other", "workspace")):
        with pytest.raises(Refused, match=said):
            say(proj, tid, ask(proj, tid, path=str(pics / name)))
    assert not sandbox_allow.allowed(proj, tid)
    shop = pics / "Shop photos"
    say(proj, tid, ask(proj, tid, path=str(shop)))
    shop.rename(pics / "kept")
    shop.symlink_to(home)  # swapped after the yes
    assert sandbox_allow.folders(proj, tid) == []


def test_no_is_not_asked_again_and_the_same_question_waits_once(proj, tid):
    q = ask(proj, tid, host="Photos.example.com")
    assert ask(proj, tid, host="photos.example.com")["id"] == q["id"]
    say(proj, tid, q, sandbox_allow.NO)
    with pytest.raises(Refused, match="said no"):
        ask(proj, tid, host="photos.example.com")
    with pytest.raises(Refused, match="one of its answers"):
        say(proj, tid, ask(proj, tid, host="b.example.com"), "sure")


def test_take_back_and_the_end_of_the_ticket(proj, tid):
    q = ask(proj, tid, host="photos.example.com")
    say(proj, tid, q)
    assert sandbox_allow.addresses(proj, tid) == {("photos.example.com", 80), ("photos.example.com", 443)}
    sandbox_allow.close_again(proj, tid, q["id"], ME)
    assert not sandbox_allow.addresses(proj, tid)
    with pytest.raises(Refused, match="allows nothing"):
        sandbox_allow.close_again(proj, tid, q["id"], ME)
    say(proj, tid, ask(proj, tid, host="b.example.com"))
    tickets.set_status(proj, tid, "dropped", ME)
    tickets.set_status(proj, tid, "open", ME)
    assert not sandbox_allow.allowed(proj, tid)  # opened again: it asks again


def test_with_the_sandbox_off_there_is_nothing_to_ask(proj, tid):
    sandbox.set_value(proj, "sandbox.mode", "off", person=True)
    with pytest.raises(Refused, match="sandbox is off"):
        ask(proj, tid, host="photos.example.com")


def test_what_is_allowed_shows_only_while_the_sandbox_is_on(proj, tid):
    """ORCH-6781: with the sandbox off nothing is closed, so no list says what is open."""
    q = ask(proj, tid, host="photos.example.com")
    say(proj, tid, q)

    def shown():
        seen = sandbox_allow.view(proj, tickets.load(proj, tid))
        return [r["what"] for r in (seen or {}).get("allowed", [])]

    assert shown() == ["photos.example.com"]
    sandbox.set_value(proj, "sandbox.mode", "off", person=True)
    assert shown() == []
    sandbox.set_value(proj, "sandbox.mode", "on", person=True)
    assert shown() == ["photos.example.com"]


def test_an_allowed_address_opens_and_closes_while_the_helper_works(proj, tid, monkeypatch):
    srv = socket.create_server(("127.0.0.1", 0))
    port = srv.getsockname()[1]

    def serve():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=lambda c=c: [c.sendall(d) for d in iter(lambda: c.recv(99), b"")]).start()

    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setattr(sandbox_proxy, "LOOK", 0.05)
    limits = {"mode": "on", "network": "list", "hosts": []}
    box = sandboxrun.Box(proj, proj, "r_1", tid, "none", limits, Path.home())
    door = sandbox_proxy.start(sandbox_proxy.Rules(), box=box)
    # the test's far end is this computer: only for this check it counts as another one
    monkeypatch.setattr(
        sandbox_proxy.Proxy, "_connect", lambda self, h, p: socket.create_connection(("127.0.0.1", p), 5)
    )

    def go():
        c = socket.create_connection(("127.0.0.1", door.port), 5)
        c.sendall(f"CONNECT echo.example:{port} HTTP/1.1\r\n\r\n".encode())
        return c, c.recv(900)

    try:
        c, said = go()
        assert b" 403 " in said and f"--address echo.example:{port}".encode() in said
        q = ask(proj, tid, host=f"echo.example:{port}")
        say(proj, tid, q)
        time.sleep(0.1)
        c, said = go()
        assert b" 200 " in said
        c.sendall(b"hello")
        assert c.recv(99) == b"hello"
        sandbox_allow.close_again(proj, tid, q["id"], ME)
        time.sleep(0.1)
        c.sendall(b"more")
        assert c.recv(99) == b""  # the open connection ends too
        assert b" 403 " in go()[1]
    finally:
        door.close()
        srv.close()


def test_the_box_gets_the_allowed_folders(proj, tid, home, monkeypatch):
    say(proj, tid, ask(proj, tid, path="~/Pictures/Shop photos"))
    monkeypatch.setattr(sandboxrun, "engine_module", lambda platform=None: object())
    box = sandboxrun.box_for(proj, "r_allow1", tid, "claude", proj)
    try:
        assert box.looks == (home / "Pictures" / "Shop photos",)
    finally:
        box.end()


def test_a_word_that_says_phone_is_no_proof(proj, tid):
    from orch import review

    q = ask(proj, tid, host="photos.example.com")
    with pytest.raises(Refused, match="only a person"):
        say(proj, tid, q, via="phone", person=False)
    with pytest.raises(Refused, match="only a person"):
        review.decide(proj, tid, q["id"], "ok", sandbox_allow.YES, by=ME, via="phone")
    assert not sandbox_allow.allowed(proj, tid)


def test_the_review_card_answers_and_changes_it_too(proj, tid):
    from orch import review

    def hosts():
        return [r["what"] for r in sandbox_allow.allowed(proj, tid)]

    q = ask(proj, tid, host="photos.example.com")
    review.decide(proj, tid, q["id"], "ok", sandbox_allow.YES, by=ME, via="dashboard", person=True)
    assert hosts() == ["photos.example.com"]
    with pytest.raises(Refused, match="only a person"):
        review.change(proj, tid, q["id"], "no", by=ME, via="phone")
    no = review.change(proj, tid, q["id"], "no", by=ME, via="dashboard", person=True)
    assert no["answer"] == sandbox_allow.NO and hosts() == []
    with pytest.raises(Refused, match="said no"):
        ask(proj, tid, host="photos.example.com")
    again = review.change(proj, tid, no["id"], "ok", sandbox_allow.YES, by=ME, via="dashboard", person=True)
    assert hosts() == ["photos.example.com"]
    sandbox_allow.close_again(proj, tid, again["id"], ME)
    assert hosts() == []


def test_from_outside_only_a_paired_phone_answers_it(proj, tid, monkeypatch):
    from orch import relay

    q = ask(proj, tid, host="photos.example.com")
    asked = {"ticket": tid, "question_id": q["id"], "question_digest": tickets.question_digest(q)}
    assert relay._phone_action(proj, asked) == "allow"  # the people list asks for "start work"
    monkeypatch.setattr(relay, "_answer_asked", lambda root, msg: (asked, ""))

    def sent(frm):
        msg = {"id": "m1", "from": frm, "body": {"answer": sandbox_allow.YES, "answered_by": f"human:{frm}"}}
        return relay._apply_answer(proj, msg)[0]

    for frm in ("sub_1", "ws_other"):
        assert "only a person" in sent(frm) and not sandbox_allow.allowed(proj, tid)
    assert "answered" in sent("ph_1") and sandbox_allow.allowed(proj, tid)


def test_the_ticket_names_the_person_who_allowed_it(proj, tid):
    """ORCH-6683: a person signed in with their own password acts under an id; the page shows the name."""
    from orch import personid

    personid.remember(proj, "pw.p_1a2b3c4d5e6f", "Anna Müller")
    say(proj, tid, ask(proj, tid, host="a.example.com"), by="human:pw.p_1a2b3c4d5e6f")
    say(proj, tid, ask(proj, tid, host="b.example.com"))
    held = sandbox_allow.view(proj, tickets.load(proj, tid))["allowed"]
    assert [r["by"].removeprefix("human:") for r in held] == ["Anna Müller", "anna"]


def test_asking_for_a_place_gives_no_tip_about_answers_it_has(proj, tid, run):
    from orch import cardkinds

    code, out, err = run("ask", tid, "The pictures are there.", "--address", "a.example.com", "--by", HELPER)
    assert code == 0 and "Asked q1" in out and cardkinds.ASK_HINT not in out, out + err
