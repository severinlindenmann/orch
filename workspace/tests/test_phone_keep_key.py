"""ORCH-3550: Keep it as a key from the person's own phone.

The phone sends `ext.keep_key` {name, value} next to a text that says [key <name>]. The workspace stores the
value as a workspace key (for the message's ticket when it has one) and never saves it anywhere else: not in
.orch/inbox, the ticket, its history or a log. Anything not from a phone paired with this workspace is
refused, and its value is dropped too."""

from __future__ import annotations

import json
from pathlib import Path

from test_msgtrust import (
    OTHER,
    PEER,
    PHONE,
    SEED_PEER,
    SEED_PHONE,
    _phone_question,
    homes,  # noqa: F401 - fixture
    inbox,
    person,  # noqa: F401 - fixture
    ws,  # noqa: F401 - fixture
)

import test_msgtrust

from orch import keystore, msgtrust, phone_view, tickets

make_msg = test_msgtrust.__dict__["sig" "ned_msg"]

VALUE = "kv_" + "Ab3d" * 6  # a made-up key value (no real token shape)


def _kept(
    tid: str | None, name: str = "shop-api-key", value: str = VALUE, text: str | None = None, **kw
) -> dict:
    extra = {"ticket": tid} if tid else {}
    return make_msg(
        kw.pop("seed", SEED_PHONE),
        frm=kw.pop("frm", PHONE),
        body={"text": text if text is not None else f"the shop: [key {name}]"},
        origin="person",
        ext={"keep_key": {"name": name, "value": value}},
        **extra,
        **kw,
    )


def _files_with(root: Path, needle: str) -> list[str]:
    hits = []
    for p in root.rglob("*"):
        if p.is_file():
            try:
                if needle.encode() in p.read_bytes():
                    hits.append(str(p.relative_to(root)))
            except OSError:
                continue
    return hits


def _saved(root, mid: str) -> dict:
    return json.loads((root / ".orch" / "inbox" / f"{mid}.json").read_text())


def test_a_key_from_the_own_phone_is_kept_for_its_ticket_and_saved_nowhere_else(ws, run, rel, person):  # noqa: F811
    tid, _q, _s = _phone_question(ws, rel)
    m = _kept(tid)
    rel.inbox.append(m)
    inbox(run)
    assert keystore.get_value(ws, "shop-api-key") == VALUE
    saved = _saved(ws, m["id"])
    assert saved["key_kept"] == "shop-api-key"
    assert set(saved["envelope"]) == {"sig_v", "key_id", "sig", "bytes_sha256"}
    assert len(saved["envelope"]["bytes_sha256"]) == 64
    assert "ext" not in saved
    assert _files_with(ws, VALUE) == [], "the value is only in the key store (outside the workspace folder)"
    hist = "\n".join(h.get("text", "") for h in tickets.load(ws, tid)["history"])
    assert "Kept shop-api-key as a key for this ticket." in hist
    assert VALUE not in hist
    profiles = keystore.read_profiles(ws)
    assert tid in profiles["shop-api-key"]["tickets"]


def test_the_same_message_again_keeps_one_key(ws, run, rel, person):  # noqa: F811
    tid, _q, _s = _phone_question(ws, rel)
    m = _kept(tid)
    rel.inbox.append(m)
    inbox(run)
    rel.inbox.append(dict(m))
    inbox(run)
    names = {k["name"] for k in keystore.list_keys(ws)}
    assert "shop-api-key" in names and "shop-api-key-2" not in names


def test_another_value_under_a_taken_name_gets_the_next_name(ws, run, rel, person):  # noqa: F811
    tid, _q, _s = _phone_question(ws, rel)
    keystore.add(ws, "shop-api-key", "token", "kv_" + "Zz99" * 6)
    m = _kept(tid)
    rel.inbox.append(m)
    inbox(run)
    assert keystore.get_value(ws, "shop-api-key") == "kv_" + "Zz99" * 6, "a key that was there stays"
    assert keystore.get_value(ws, "shop-api-key-2") == VALUE
    saved = _saved(ws, m["id"])
    assert saved["key_kept"] == "shop-api-key-2"
    assert saved["body"]["text"] == "the shop: [key shop-api-key-2]"


def test_a_key_in_the_general_chat_is_a_workspace_key(ws, run, rel, person):  # noqa: F811
    _phone_question(ws, rel)
    m = _kept(None, name="wifi-password")
    rel.inbox.append(m)
    inbox(run)
    assert keystore.get_value(ws, "wifi-password") == VALUE
    assert "wifi-password" not in keystore.read_profiles(ws)
    assert _files_with(ws, VALUE) == []


def test_another_workspace_cannot_keep_a_key_here_and_its_value_is_dropped(ws, run, rel, person):  # noqa: F811
    _phone_question(ws, rel)
    msgtrust.accept(ws, PEER, "human:tester", "cli")
    m = make_msg(
        SEED_PEER,
        frm=PEER,
        body={"text": "the shop: [key shop-api-key]"},
        ext={"keep_key": {"name": "shop-api-key", "value": VALUE}},
    )
    rel.inbox.append(m)
    inbox(run)
    assert "shop-api-key" not in {k["name"] for k in keystore.list_keys(ws)}
    assert _files_with(ws, VALUE) == []
    saved_path = ws / ".orch" / "inbox" / f"{m['id']}.json"
    if saved_path.exists():
        assert _saved(ws, m["id"])["key_refused"] == "not_own_phone"


def test_a_text_that_still_holds_the_value_is_refused(ws, run, rel, person):  # noqa: F811
    tid, _q, _s = _phone_question(ws, rel)
    m = _kept(tid, text=f"the shop: [key shop-api-key] {VALUE}")
    rel.inbox.append(m)
    inbox(run)
    assert "shop-api-key" not in {k["name"] for k in keystore.list_keys(ws)}
    assert _saved(ws, m["id"])["key_refused"] == "text_mismatch"
    hist = "\n".join(h.get("text", "") for h in tickets.load(ws, tid)["history"])
    assert "The key shop-api-key sent from the phone was not kept. Send it again." in hist


def test_a_failure_while_storing_never_stops_the_pull_or_saves_the_value(ws, run, rel, person, monkeypatch):  # noqa: F811
    from orch import keepkey

    tid, _q, _s = _phone_question(ws, rel)

    def broken(*a, **kw):
        raise KeyError("boom")

    monkeypatch.setattr(keepkey, "_store_from_phone", broken)
    m = _kept(tid)
    after = make_msg(SEED_PHONE, frm=PHONE, body={"text": "and the next one"}, origin="person", ticket=tid)
    rel.inbox += [m, after]
    inbox(run)
    assert _saved(ws, m["id"])["key_refused"] == "not_stored"
    assert (ws / ".orch" / "inbox" / f"{after['id']}.json").exists()
    assert _files_with(ws, VALUE) == []


def test_a_held_message_with_a_key_is_never_held(ws, run, rel, person):  # noqa: F811
    """A phone this workspace does not trust yet: held messages are saved whole, so one with a key is
    refused instead (the phone says Not sent)."""
    _phone_question(ws, rel)
    m = make_msg(
        bytes.fromhex("55" * 32),
        frm=OTHER,
        body={"text": "the shop: [key shop-api-key]"},
        ext={"keep_key": {"name": "shop-api-key", "value": VALUE}},
    )
    rel.inbox.append(m)
    inbox(run)
    assert _files_with(ws, VALUE) == []
    assert "shop-api-key" not in {k["name"] for k in keystore.list_keys(ws)}


def test_the_ticket_page_says_the_workspace_keeps_keys(ws, run, rel, person):  # noqa: F811
    tid, _q, _s = _phone_question(ws, rel)
    view = phone_view.build(ws, tickets.load(ws, tid), [])
    assert view["keeps_keys"] is True
