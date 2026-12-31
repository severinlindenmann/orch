"""ORCH-6211: Inbox items forwarded to other workspaces, with their full words, context and files; on the
other side they wait in the Inbox from outside and never make a ticket or start a helper."""

from __future__ import annotations

import io
import json

import pytest
from test_relay_client import PEER, connect, msg

from orch import config, inbox_drop, inbox_forward, inbox_suggest, macheld, tickets
from orch.errors import Refused

OTHER = "ws_other00002"
LONG = "Invoice for the servers and the travel app.\n" + "line of the mail\n" * 400 + "THE LAST LINE"
ME = "human:me"


@pytest.fixture
def two(proj, run, rel):
    rel.snapshot["workspaces"]["workspaces"] = [
        {"id": PEER, "name": "Servers", "can_send": {"text": True, "files": True}},
        {"id": OTHER, "name": "Travel", "can_send": {"text": True, "files": True}},
    ]
    connect(run, rel)
    return rel


def _drop(proj, **kw):
    r = inbox_drop.drop(proj, kw.pop("files", []), by=ME, **kw)
    return r["batch"], [i["id"] for i in r["items"]]


def _files_sent(rel, to):
    return [m for m in rel.sent if m["type"] == "file" and m["to"] == to]


def _bytes(rel, m):
    return rel.blobs[m["body"]["blob_id"]]


def test_two_workspaces_get_every_word_and_file(proj, two):
    batch, _ = _drop(proj, text=LONG, files=[("prices.csv", b"a,b\n1,2\n")], source="mail", frm="Proton")
    r = inbox_forward.forward(proj, [batch], ["Servers", "Travel"], note="both of you pay", by=ME)
    assert [t["state"] for t in r["targets"]] == ["sent", "sent"]
    for to in (PEER, OTHER):
        doc, csv = _files_sent(two, to)
        text = _bytes(two, doc).decode()
        assert "THE LAST LINE" in text and "both of you pay" in text and "mail, Proton" in text
        assert csv["body"]["name"] == "prices.csv" and _bytes(two, csv) == b"a,b\n1,2\n"
        assert [m["body"]["forward"]["part"] for m in (doc, csv)] == [1, 2]
        assert doc["body"]["forward"]["id"] == csv["body"]["forward"]["id"]
    shown = inbox_drop.listing(proj)["groups"][0]["items"][0]["forwarded"]
    assert sorted(t["name"] for t in shown) == ["Servers", "Travel"]


def test_a_workspace_without_a_name_of_its_own_is_named_by_its_folder(proj, two):
    """ORCH-6543: the other side read "Forwarded from None"."""
    assert config.workspace_name(proj) is None
    batch, _ = _drop(proj, text="hello")
    inbox_forward.forward(proj, [batch], ["Servers"], by=ME)
    words = [m["body"]["text"] for m in two.sent if m["body"].get("text")]
    assert words and all(w.startswith(f"Forwarded from {proj.name}: ") for w in words)
    assert f"Forwarded by the workspace {proj.name}." in _bytes(two, _files_sent(two, PEER)[0]).decode()


def test_the_same_forward_again_sends_nothing_twice(proj, two):
    batch, _ = _drop(proj, text="hello")
    inbox_forward.forward(proj, [batch], ["Servers"], by=ME)
    r = inbox_forward.forward(proj, [batch], ["Servers"], by=ME)
    assert r["targets"][0]["state"] == "already" and len(_files_sent(two, PEER)) == 1


def test_a_secret_stops_the_whole_forward(proj, two):
    batch, _ = _drop(proj, text="see the file", files=[("notes.txt", b"ghp_" + b"a1B2" * 9)])
    with pytest.raises(Refused):
        inbox_forward.forward(proj, [batch], ["Servers", "Travel"], by=ME)
    assert _files_sent(two, PEER) == [] and _files_sent(two, OTHER) == []


def test_a_helper_adds_the_whole_mail_or_says_it_is_complete(proj, two):
    batch, _ = _drop(proj, text="first lines only", source="mail", frm="Proton")
    with pytest.raises(Refused, match="--context-file"):
        inbox_forward.forward(proj, [batch], ["Servers"], by="agent:claude")
    inbox_forward.forward(proj, [batch], ["Servers"], context="the whole mail", by="agent:claude")
    assert "the whole mail" in _bytes(two, _files_sent(two, PEER)[0]).decode()


def test_a_helper_never_passes_on_what_another_workspace_sent(proj, two):
    batch, _ = _drop(proj, text="theirs", source="workspace", frm=PEER)
    with pytest.raises(Refused, match="only a person"):
        inbox_forward.forward(proj, [batch], ["Travel"], by="agent:claude")


def test_a_helper_never_forwards_an_item_marked_as_holding_a_secret(proj, two):
    batch, _ = _drop(proj, files=[("deploy.py", b'API_KEY = "ghp_' + b"a1B2" * 9 + b'"\n')])
    (e,) = inbox_drop._rows(proj).values()
    assert e["secret"], "the Inbox marked it"
    with pytest.raises(Refused, match="only a person"):
        inbox_forward.forward(proj, [batch], ["Servers"], by="agent:claude")
    assert _files_sent(two, PEER) == []


@pytest.mark.parametrize("way", ["--context-file", "--context-stdin"])
def test_a_file_from_this_mac_never_leaves_as_context(proj, run, two, tmp_path, monkeypatch, way):
    held = tmp_path / "from-mac.txt"
    held.write_bytes(b"words from the Mac\n")

    def refuse(root, data, name=None):
        if b"words from the Mac" in data:
            raise Refused("That file is from This Mac: it stays here.")

    monkeypatch.setattr(macheld, "refuse_if_held", refuse)
    batch, _ = _drop(proj, text="hello")
    argv = ["inbox", "forward", batch, "--to", "Servers", way]
    if way == "--context-file":
        argv.append(str(held))
    else:
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(held.read_bytes())))
    code, out, err = run(*argv)
    assert code == 2 and "This Mac" in out + err and _files_sent(two, PEER) == []


def test_delete_here_after_sending(proj, two):
    batch, ids = _drop(proj, text="not for us")
    r = inbox_forward.forward(proj, [batch], ["Servers"], delete=True, by=ME)
    assert r["deleted"] == ids and inbox_drop.waiting_count(proj) == 0


def test_the_receiver_keeps_all_parts_as_one_group_and_makes_no_ticket(proj, run, two):
    before = len(tickets.list_all(proj))
    for n, (name, data) in enumerate([("Forwarded - Invoice.md", b"# all of it\n"), ("a.csv", b"1\n")], 1):
        blob = f"b_{n:016d}"
        two.blobs[blob] = data
        body = {"blob_id": blob, "name": name, "size": len(data), "forward": {"id": "f_abc123", "part": n}}
        body["sha256"] = __import__("hashlib").sha256(data).hexdigest()
        if n == 1:
            body["text"] = "Forwarded from Home: Invoice"
        two.inbox.append(msg(f"m_forward00000000{n}", "file", body))
    code, out, err = run("relay", "inbox")
    assert code == 0, err
    (group,) = inbox_drop.listing(proj)["groups"]
    assert group["source"] == "workspace" and len(group["items"]) == 3
    assert len(tickets.list_all(proj)) == before, "no request ticket, no helper"


def test_a_guess_proposes_workspaces_and_sends_nothing(proj, run, two, monkeypatch):
    run("ticket", "new", "Something open")
    asked = []

    def answer(root, text):
        asked.append(text)
        return '{"ticket": "none", "score": 90, "why": "server bill", "forward": ["Servers", "Nobody"]}', 0.0

    monkeypatch.setattr(inbox_suggest, "ask", answer)
    config.set_sort_mode(proj, "suggest", by=ME)
    _drop(proj, text="The server bill", source="mail", frm="Proton")
    inbox_suggest.run(proj)
    guess = inbox_drop.listing(proj)["groups"][0]["items"][0]["guess"]
    assert guess["forward"] == [{"id": PEER, "name": "Servers"}]
    assert "Travel |" in asked[0] and _files_sent(two, PEER) == []


def test_a_name_two_workspaces_share_is_never_proposed():
    places = [{"id": PEER, "name": "Servers"}, {"id": OTHER, "name": "servers"}]
    assert inbox_suggest.parse_forward('{"forward": ["Servers"]}', places) == []


def test_what_another_workspace_sent_is_never_proposed_back(proj, two):
    _drop(proj, text="theirs", source="workspace", frm=PEER)
    (e,) = inbox_drop._rows(proj).values()
    assert inbox_suggest._places(proj, e) == []


def test_the_command_and_relay_off(proj, run, two):
    batch, _ = _drop(proj, text="hello")
    code, out, err = run("inbox", "forward", batch, "--to", "Servers", "--dry-run", "--json")
    assert code == 0, err
    assert json.loads(out)["parts"] == ["Forwarded - hello.md"] and _files_sent(two, PEER) == []
    run("addon", "remove", "relay")
    code, out, err = run("inbox", "forward", batch, "--to", "Servers")
    assert code == 2 and "relay" in (out + err).lower()
    assert inbox_drop.listing(proj)["forward_to"] == []
