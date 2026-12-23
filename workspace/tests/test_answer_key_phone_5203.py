"""ORCH-5203: a key in an answer from a phone is kept like one typed here, and the saved relay message and
the printed inbox list drop it too. Key values are built at run time."""

import pytest
from test_onesend import PHONE, _answer, _asked, _phone_key, _qstate, _relay_state, _serve, _sign
from test_phone_proposal import conn  # noqa: F401  (the fixture)

from orch import keepkey, keystore, msgtrust, relay

KEY = "sk-ant-" + "oat01-hXcAF5KQxgYUNzxtdje0KeKAF" + "BMYuQ7gJ79yy99aPv3GpIK"


def _files(proj) -> str:
    return "".join(p.read_text(encoding="utf-8") for p in (proj / ".orch").rglob("*") if p.is_file())


@pytest.mark.parametrize("helper", [False, True])  # `orch relay inbox` at a helper's session start too
def test_a_key_in_a_phone_answer_leaves_the_saved_message(proj, run, conn, new_ticket, monkeypatch, helper):  # noqa: F811
    monkeypatch.setattr(msgtrust, "SIGNED_ONLY_DEFAULT", True)
    _serve(proj, conn, run, "fanout")
    signer = _phone_key(proj, conn, run)
    tid, req = _asked(proj, run, conn, new_ticket)
    m = _answer(req, "other")
    m["answer"] = {k: v for k, v in m["answer"].items() if k != "by"}
    m["answer"]["text"] = f"here is the key {KEY} thanks"
    signed = _sign(signer, m)
    signed["answer"] = {**signed["answer"], "by": f"human:{PHONE}"}
    conn.inbox += [signed, _relay_state(req["id"], "answered", 3)]
    if helper:
        monkeypatch.setenv("ORCH_RUN", "r_1")
    out = relay.inbox(proj)
    assert _qstate(proj, tid)["answer"] == "here is the key [key api-key] thanks"
    assert keystore.read_profiles(proj)["api-key"]["tickets"] == [tid]
    assert KEY not in _files(proj) and KEY not in str(out)
    saved = (proj / ".orch" / "inbox" / f"{signed['id']}.json").read_text(encoding="utf-8")
    assert "[key api-key]" in saved and '"signed"' not in saved


def test_the_older_answer_shape_and_only_the_answer_on_the_ticket_is_rewritten():
    def msg(text):
        return {"type": "answer", "body": {"question_id": "q1", "answer": text}}

    def cut(text, kept):
        got = keepkey.without_answer_key(msg(text), kept, str.strip)
        return got and got["body"]["answer"]

    assert cut(f"{KEY} thanks", "[key api-key] thanks") == "[key api-key] thanks"
    assert cut(f"replace [key old] with {KEY}", "replace [key old] with [key api-key]") == (
        "replace [key old] with [key api-key]"
    )
    assert cut(f"{KEY} thanks", f"{KEY} thanks") is None  # the key could not be kept: never lost
    other = KEY[:-4] + "Zz9q"
    assert cut(f"a later one {other}", "[key api-key] thanks") is None  # not applied: stays as sent
