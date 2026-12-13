"""ORCH-3692: a text to the person's own phone carries whole links (A1, ORCH-3539: the app view token, the
file key `#k=`). The push the relay builds from it says "link" instead, and the envelope (it carries the whole
message, which the phone reads for the lock screen) stays out of it. Replays the cases of
contracts/vectors/push-text-v1.json that relay/tests/push_text_vectors.rs replays too, and checks the message
a real send to an own phone gives."""

import json
from pathlib import Path

import pytest
from fakes import WS
from test_ticket_view import APP_TOKEN, PHONE, PUB, _shared

from orch import onesend, signkey

VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "contracts/vectors/push-text-v1.json").read_text("utf-8")
)


def _message(c: dict) -> bytes:
    if "message_raw" in c:
        return c["message_raw"].encode()
    return json.dumps(c["message"], separators=(",", ":"), ensure_ascii=False).encode()


@pytest.mark.parametrize("c", VECTORS["words"], ids=lambda c: c["name"])
def test_push_words(c):
    assert onesend.push_words(c["text"]) == c["push"]


@pytest.mark.parametrize("c", VECTORS["envelope"], ids=lambda c: c["name"])
def test_message_may_ride(c):
    assert onesend.message_may_ride(_message(c)) is c["ride"]


def _push_line(m: dict) -> str:
    """The relay's push text (phone.rs push_message): key, update title and first line, cut to 120."""
    b = m["body"]
    text = b["text"]
    if t := (b.get("update") or {}).get("title"):
        text = f"{t}: {text.splitlines()[0] if text else ''}"
    if m.get("key"):
        text = f"{m['key']} · {text}"
    return onesend.push_words(text)[:120]


@pytest.fixture
def conn(proj, run, rel):
    rel.snapshot["workspaces"]["phones"] = [
        {"id": PHONE, "name": "iPhone", "online": True, "last_seen": None}
    ]
    assert run("relay", "connect", rel.url, "--workspace", WS, "--token", rel.token)[0] == 0
    return rel


def test_a_planted_view_token_sent_to_an_own_phone_gives_a_push_without_it(proj, run, new_ticket, conn):
    _shared(proj)  # this workspace published the app `board` with APP_TOKEN (view-tokens.json)
    signkey.ensure(proj)
    tid = new_ticket("Demo")
    text = f"Page ready: {PUB}/a/board/ with the view token"
    code, _, err = run("relay", "send", PHONE, text, "--ticket", tid, "--update", "result")
    assert code == 0, err
    sent = [m for m in conn.sent if m.get("to") == PHONE and m["body"].get("text", "").startswith("Page")][-1]
    # A1 holds: the phone's own text has the whole link with its token ...
    assert f"{PUB}/a/board/?token={APP_TOKEN}" in sent["body"]["text"]
    # ... the push line built from it does not
    line = _push_line(sent)
    assert APP_TOKEN not in line and "apv_" not in line and "Page ready: link with the view token" in line
    # and its envelope, which carries the whole message, may not ride in the push
    assert sent.get("envelope"), "the workspace seals every message once it has a key"
    assert onesend.envelope_may_ride(sent["envelope"]) is False
    # (the update's ticket page holds that whole link too, so its envelope stays out for that reason as well)
    # a chat text without a link keeps its envelope in the push (the phone shows its words)
    assert run("relay", "send", PHONE, "Report is ready.")[0] == 0
    plain = [m for m in conn.sent if m.get("to") == PHONE and m["body"].get("text") == "Report is ready."][-1]
    assert onesend.envelope_may_ride(plain["envelope"]) is True
