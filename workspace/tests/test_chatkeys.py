"""ORCH-4590: a password or key a helper made is kept in the key store and shown in Chat as a card; the chat
text, the chat files, the workspace and the CLI's own output never hold the value."""

import io
import json
import sys
import time

import pytest

from orch import brake, chat, chatkeys, chatlist, keystore, secretscan, tend, tickets
from orch.errors import Refused

PW = "not-a-real-password-4590"


def _helper(proj, monkeypatch):
    gid = tickets.ensure_general(proj, "x")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ORCH_TICKET", gid)
    monkeypatch.setenv("ORCH_RUN", "r_helper0001")
    return gid


def _person(monkeypatch):
    for k in ("CLAUDECODE", "ORCH_TICKET", "ORCH_RUN", "ORCH_AGENT"):
        monkeypatch.delenv(k, raising=False)


def _keep(run, monkeypatch, value=PW, *extra):
    monkeypatch.setattr(sys, "stdin", io.StringIO(value + "\n"))
    code, out, err = run(
        "chat", "keep", "Remote screen for the test machine", "--kind", "screen",
        "--row", "Address=vnc://test-machine.example:5901", "--row", "User=demo-user", "--json", *extra,
    )  # fmt: skip
    assert code == 0, (out, err)
    return json.loads(out)


def _nowhere_in(path, value):
    for p in path.rglob("*"):
        if p.is_file():
            assert value not in p.read_text(errors="ignore"), p


def test_a_helper_keeps_a_password_and_answers_with_its_card(proj, run, monkeypatch):
    gid = _helper(proj, monkeypatch)
    kept = _keep(run, monkeypatch)
    assert kept["ref"] == "connection:" + kept["id"] and PW not in json.dumps(kept)
    code, out, err = run(
        "chat", "reply", "Done. Open the address and sign in.", "--ticket", gid, "--ref", kept["ref"]
    )
    assert code == 0, (out, err)
    msg = chat.read_day(proj, chat.day_key(proj))["messages"][-1]
    card = msg["refs"][0]
    assert card["kind"] == "connection" and card["state"] == "ready" and card["card"] == "screen"
    assert card["rows"] == [["Address", "vnc://test-machine.example:5901"], ["User", "demo-user"]]
    assert card["label"] == "Password" and "value" not in card
    _nowhere_in(proj, PW)  # not in the chat files, the ticket, the logs: the workspace never holds it
    assert keystore.all_needles(proj)["chat-" + kept["id"]] == PW  # hidden by every writer


def test_the_value_in_chat_text_is_saved_and_still_refused_elsewhere(proj, run, monkeypatch):
    gid = _helper(proj, monkeypatch)
    _keep(run, monkeypatch)
    code, out, err = run("chat", "reply", f"The password is {PW}", "--ticket", gid)
    assert code == 0, out + err  # ORCH-4718: a chat is saved with no password check
    with pytest.raises(Refused):
        secretscan.refuse_if_secret_in(proj, {"text": f"pw {PW}"}, "Chat text", verb="saved")


def test_the_value_only_on_stdin_and_never_in_shown_rows(proj, run, monkeypatch):
    _helper(proj, monkeypatch)
    monkeypatch.setattr(sys, "stdin", io.StringIO("short"))
    assert run("chat", "keep", "T", "--json")[0] == 2  # too short to hide safely
    monkeypatch.setattr(sys, "stdin", io.StringIO(PW))
    code, out, err = run("chat", "keep", "T", "--row", f"Address=vnc://u:{PW}@host", "--json")
    assert code == 2 and PW not in out + err


def test_show_and_copy_need_the_signed_in_person(proj, run, monkeypatch, person_grant):
    gid = _helper(proj, monkeypatch)
    cid = _keep(run, monkeypatch)["id"]
    for how in ("show", "copy", "delete"):  # the helper never reads it back nor deletes it
        code, out, err = run("chat", "kept", cid, how, "--json")
        assert code == 2 and PW not in out + err
    _person(monkeypatch)
    code, out, err = run("chat", "kept", cid, "show", "--json")  # a terminal without the page's grant
    assert code == 2 and PW not in out + err
    code, out, err = run("chat", "kept", cid, "show")  # never printed for a person to read off a screen
    assert code == 2 and PW not in out + err
    person_grant(proj)
    code, out, err = run("chat", "kept", cid, "copy", "--json")
    assert code == 0 and json.loads(out) == {"id": cid, "value": PW}
    lines = [e["text"] for e in tickets.load(proj, gid)["history"]]
    assert any("copied the password of the chat card" in t for t in lines)
    assert not any(PW in t for t in lines)


def test_delete_with_undo_then_gone_for_good(proj, run, monkeypatch, person_grant):
    _helper(proj, monkeypatch)
    cid = _keep(run, monkeypatch)["id"]
    _person(monkeypatch)
    person_grant(proj)
    assert run("chat", "kept", cid, "delete", "--json")[0] == 0
    assert chatkeys.live(proj, {"id": cid})["state"] == "deleted"
    person_grant(proj)
    assert run("chat", "kept", cid, "show", "--json")[0] == 2
    person_grant(proj)
    assert run("chat", "kept", cid, "undo", "--json")[0] == 0
    assert chatkeys.live(proj, {"id": cid})["state"] == "ready"
    person_grant(proj)
    assert run("chat", "kept", cid, "delete", "--json")[0] == 0
    later = time.time() + chatkeys.UNDO_S + 1
    assert chatkeys.live(proj, {"id": cid}, now=later)["state"] == "deleted"
    assert "chat-" + cid not in keystore.all_needles(proj)  # the value is gone from the store
    person_grant(proj)
    code, out, err = run("chat", "kept", cid, "undo", "--json")
    assert code == 2 and "Too late" in out + err


def test_the_line_after_delete_names_no_command_a_terminal_refuses(proj, run, monkeypatch, person_grant):
    """ORCH-4839: undo is the person's click on the card; the line says so, with no command and no <id>."""
    _helper(proj, monkeypatch)
    cid = _keep(run, monkeypatch)["id"]
    _person(monkeypatch)
    person_grant(proj)
    code, out, _err = run("chat", "kept", cid, "delete")
    assert code == 0 and "Deleted" in out and "Undo is on its card" in out
    assert "<id>" not in out and "chat kept" not in out


def test_a_connection_ends_by_its_time_or_by_the_helper(proj, run, monkeypatch):
    _helper(proj, monkeypatch)
    cid = _keep(run, monkeypatch, PW, "--until", "2099-01-01T18:00")["id"]
    assert chatkeys.live(proj, {"id": cid}, now=4100000000.0)["state"] == "ended"
    assert "chat-" + cid not in keystore.all_needles(proj)
    other = _keep(run, monkeypatch, PW + "-2")["id"]
    assert run("chat", "kept", other, "end", "--json")[0] == 0
    assert chatkeys.live(proj, {"id": other})["state"] == "ended"


def test_a_key_card_and_a_past_time(proj, run, monkeypatch):
    _helper(proj, monkeypatch)
    monkeypatch.setattr(sys, "stdin", io.StringIO("key-EXAMPLE-0123456789"))
    code, out, _ = run(
        "chat",
        "keep",
        "Key for the mail service",
        "--kind",
        "key",
        "--used-by",
        "Helper · ORCH-612",
        "--json",
    )
    card = chatkeys.card(proj, json.loads(out)["id"])
    assert code == 0 and card["label"] == "Key" and card["used_by"] == "Helper · ORCH-612"
    monkeypatch.setattr(sys, "stdin", io.StringIO(PW))
    assert run("chat", "keep", "T", "--until", "2001-01-01T00:00", "--json")[0] == 2


def test_an_unknown_card_is_dropped_from_a_reply(proj, run, monkeypatch):
    gid = _helper(proj, monkeypatch)
    assert run("chat", "reply", "Here.", "--ticket", gid, "--ref", "connection:ck_0000000000000000")[0] == 0
    assert "refs" not in chat.read_day(proj, chat.day_key(proj))["messages"][-1]


def test_the_value_hidden_in_a_row_in_another_form_is_refused(proj, run, monkeypatch):
    _helper(proj, monkeypatch)
    for row in (
        f"Address=vnc://u:{PW.replace('-', '%2D')}@host",
        f"Note={PW.upper()}",
        "User=" + " ".join(PW),
    ):
        monkeypatch.setattr(sys, "stdin", io.StringIO(PW))
        code, out, err = run("chat", "keep", "T", "--row", row, "--json")
        assert code == 2 and PW not in out + err, row


def test_no_history_line_no_value(proj, run, monkeypatch, person_grant):
    _helper(proj, monkeypatch)
    cid = _keep(run, monkeypatch)["id"]
    _person(monkeypatch)
    monkeypatch.setattr(tickets, "apply_op", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    person_grant(proj)
    code, out, err = run("chat", "kept", cid, "show", "--json")
    assert code == 2 and PW not in out + err


def test_a_card_read_back_keeps_only_its_own_fields(proj, run, monkeypatch):
    _helper(proj, monkeypatch)
    cid = _keep(run, monkeypatch)["id"]
    got = chatkeys.live(proj, {"kind": "connection", "id": cid, "title": "T", "value": PW, "extra": "x"})
    assert "value" not in got and "extra" not in got and got["state"] == "ready"


def test_an_older_chat_says_how_its_card_is_now(proj, run, monkeypatch):
    """ORCH-4845: one chat read alone (any chat not started today) has the card's state."""
    _helper(proj, monkeypatch)
    cid = _keep(run, monkeypatch)["id"]
    ref = [{"kind": "connection", "id": cid}]
    at = "2026-01-05T10:00:00Z"
    first = chat.record(
        proj, "m_" + "a" * 16, "you", "dashboard", "A screen, please", at=at, convo_start=True
    )
    chat.record(proj, "m_" + "b" * 16, "helper", "helper", "Here", at=at, reply_to=first["id"], refs=ref)

    def card():
        return chatlist.messages(proj, first["chat"])["messages"][-1]["refs"][0]

    today = chat.live_cards(proj, chat._read_day(proj, first["day"])["messages"])[-1]["refs"][0]
    assert card() == today and card()["state"] == "ready" and "value" not in card()
    chatkeys.end(proj, cid, "agent:helper")
    assert card()["state"] == "ended"


def _file(proj, cid):
    return (chatkeys._dir(proj, create=False) / f"{cid}.json").read_text()


def test_the_watcher_drops_values_whose_time_is_over(proj, run, monkeypatch):
    """ORCH-4845: nobody opens the chat again; the next watcher pass still takes the value out of the store,
    also while automation is paused."""
    _helper(proj, monkeypatch)
    ended = _keep(run, monkeypatch, PW + "-1", "--until", "2099-01-01T18:00")["id"]
    deleted = _keep(run, monkeypatch, PW + "-2")["id"]
    kept = _keep(run, monkeypatch, PW + "-3")["id"]
    _person(monkeypatch)
    chatkeys.delete(proj, deleted, "human:marco")
    brake.pause(proj, "human:marco")
    tend.run(proj)  # within the minute for Undo: nothing goes
    assert PW in _file(proj, deleted) and PW in _file(proj, ended)
    later = time.time() + chatkeys.UNDO_S + 1
    tend.run(proj, dry_run=True, now=later)
    assert PW in _file(proj, deleted)  # a dry run changes nothing
    tend.run(proj, now=later)
    assert PW not in _file(proj, deleted) and PW in _file(proj, ended)
    tend.run(proj, now=4100000000.0)
    assert PW not in _file(proj, ended) and PW in _file(proj, kept)
