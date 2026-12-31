"""state.review: the cards that wait and the decisions made, from `orch review list [--answered] --json`."""

import sys

from orch_dashboard.data import load_review, load_state

CARD = {
    "id": "core:q:t_abcdef:q1",
    "ticket": "t_abcdef",
    "key": "q1",
    "digest": "a" * 64,
    "card": {"kind": "draft"},
}
DONE = {"id": "core:q:t_abcdef:q2", "ticket": "t_abcdef", "decision": {"action": "approve"}}


ACC = {"ticket": "t_abcdef", "key": "ORCH-7", "title": "Fix", "why": "merged.", "sent_back": False}


def fake(tmp_path, cards, answered, fail=False, accepted=None):
    script = tmp_path / "orch"
    script.write_text(f"""#!{sys.executable}
import json, sys
a = sys.argv[1:]
if a[:2] == ["review", "list"] and {fail!r}:
    sys.exit(2)
if a == ["review", "list", "--json"]:
    print(json.dumps({cards!r}))
elif a == ["review", "list", "--answered", "--json"]:
    print(json.dumps({answered!r}))
elif a == ["review", "accepted", "--json"] and {accepted!r} is not None:
    print(json.dumps({{"since": "today", "accepted": {accepted!r}}}))
else:
    sys.exit(2)
""")
    script.chmod(0o755)
    return str(script)


def test_review_cards_and_answered_come_from_orch(ws, tmp_path):
    orch = fake(tmp_path, {"workspace": "w", "cards": [CARD]}, [DONE, "junk"])
    assert load_review(ws, orch) == {"cards": [CARD], "answered": [DONE], "accepted": []}
    assert load_state(ws, orch_bin=orch, with_settings=True)["review"] == {
        "cards": [CARD],
        "answered": [DONE],
        "accepted": [],
    }


def test_review_is_empty_when_orch_cannot_say(ws, tmp_path):
    # ORCH-4161: and says it failed, so the page never reads a list that timed out as "You're up to date"
    orch = fake(tmp_path, [], [], fail=True)
    gone = {"failed": True, "cards": [], "answered": [], "accepted": []}
    assert load_review(ws, orch) == gone
    assert load_review(ws, None) == gone
    assert "failed" not in load_review(ws, fake(tmp_path, [], []))


def test_a_snapshot_carries_no_review(ws, tmp_path):
    orch = fake(tmp_path, [CARD], [DONE])
    assert load_state(ws, orch_bin=orch)["review"] == {"cards": [], "answered": [], "accepted": []}


def test_review_carries_what_the_reviewer_accepted(ws, tmp_path):
    orch = fake(tmp_path, {"workspace": "w", "cards": []}, [], accepted=[ACC, "junk"])
    assert load_review(ws, orch)["accepted"] == [ACC]


def test_w043_a_paused_automation_is_in_the_state_with_its_reason(ws, tmp_path):
    from orch import brake

    from orch_dashboard.data import load_paused

    assert load_paused(ws) is None
    brake.pause(ws, "human:s", "Disk almost full: 8 GB free")
    assert load_paused(ws) == {"reason": "Disk almost full: 8 GB free"}
    orch = fake(tmp_path, {"workspace": "w", "cards": []}, [])
    assert load_state(ws, orch_bin=orch, with_settings=True)["paused"] == {
        "reason": "Disk almost full: 8 GB free"
    }
    assert load_state(ws, orch_bin=orch)["paused"] is None  # a shared copy never says it
    brake.resume(ws)
    assert load_paused(ws) is None


# ORCH-2765: a review card's Open (and its Link line) keeps the key of a link this workspace shared. The ticket keeps
# the link as `#k=…` (R5.1); the live page gets the whole link back, so the shared page opens and a copy works.
PUB = "https://pub.example"
FILE_KEY = "Kk0123456789abcdefghijklmnopqrstuvwxyzABCDE"


def _link_card(url, extra=None):
    return {
        "id": "core:q:t_abcdef:q3",
        "ticket": "t_abcdef",
        "key": "q3",
        "digest": "b" * 64,
        "links": [{"label": "Page", "url": url}],
        "card": {
            "kind": "link",
            "title": "Page review",
            "open": url,
            "preview": {"type": "doc", "heading": "Link", "paras": [url, *(extra or [])]},
        },
    }


def _share(ws):
    from orch import net

    d = net.secrets_dir(ws)
    net.write_json(d / "publish.json", {"url": PUB, "workspace": "ws_x", "token": "pt_x"}, True)
    net.write_json(d / "files" / "keys.json", {"AbCdEf12": FILE_KEY}, True)


def test_a_card_link_this_workspace_shared_opens_with_its_key(ws, tmp_path):
    kept = f"{PUB}/f/AbCdEf12#k=…"
    text = f"See {PUB}/f/AbCdEf12#k=… please"  # inside a sentence too (ORCH-6867)
    other = "https://other.example/f/AbCdEf12#k=…"  # another server never gets this workspace's key
    unknown = f"{PUB}/f/Unknown1#k=…"  # a file this workspace did not share
    card = _link_card(kept, [text, other, unknown])
    orch = fake(tmp_path, {"workspace": "w", "cards": [card]}, [_link_card(kept)])
    assert load_review(ws, orch)["cards"] == [card]  # nothing shared here: as it is
    _share(ws)
    got = load_review(ws, orch)
    full = f"{PUB}/f/AbCdEf12#k={FILE_KEY}"
    c = got["cards"][0]
    assert c["card"]["open"] == full and c["links"][0]["url"] == full
    assert c["card"]["preview"]["paras"] == [full, f"See {full} please", other, unknown]
    assert got["answered"][0]["card"]["open"] == full
    assert card["card"]["open"] == kept  # a copy: what orch said is not changed
    assert load_state(ws, orch_bin=orch, with_settings=True)["review"]["cards"][0]["card"]["open"] == full
    assert FILE_KEY not in str(load_state(ws, orch_bin=orch))  # a snapshot never carries a key


# ORCH-3339: a helper's history line, question or note names a link this workspace shared ("page: …#k=…"). The ticket
# keeps it without the key (R5.1); the live page (state and the ticket page) reads the whole link, so it opens.
SEVERIN = "https://publish.severin.io"
EX_ID = "f_9q2w7e4r1t8y5u3i"  # the shared file of contracts/review/ticket.example.json
EX_KEY = "Ex0123456789abcdefghijklmnopqrstuvwxyzABCDE"


def test_a_kept_link_inside_ticket_text_opens_with_its_key_on_the_live_page(ws):
    import json

    from orch import net

    from orch_dashboard.data import read_ticket

    p = ws / ".orch" / "tickets" / "t_7k3f9q.json"
    t = json.loads(p.read_text())
    kept = f"{SEVERIN}/f/{EX_ID}#k=…"
    t["history"].append(
        {"at": "2026-11-04T09:00:00Z", "by": "agent:x", "event": "note", "text": f"Page: {kept} ok"}
    )
    p.write_text(json.dumps(t))
    assert kept in str(read_ticket(ws, None, "t_7k3f9q"))  # nothing shared here: as it is
    d = net.secrets_dir(ws)
    net.write_json(d / "publish.json", {"url": SEVERIN, "workspace": "ws_x", "token": "pt_x"}, True)
    net.write_json(d / "files" / "keys.json", {EX_ID: EX_KEY}, True)
    full = f"{SEVERIN}/f/{EX_ID}#k={EX_KEY}"
    page = read_ticket(ws, None, "t_7k3f9q")
    assert f"Page: {full} ok" in [h.get("text") for h in page["history"]]
    assert full in [r.get("url") for r in page["refs"]]
    live = next(x for x in load_state(ws, with_settings=True)["tickets"] if x["id"] == "t_7k3f9q")
    assert f"Page: {full} ok" in str(live)
    assert EX_KEY not in str(load_state(ws))  # a snapshot never carries a key
    assert EX_KEY not in p.read_text()  # the ticket file never holds it


# ORCH-3593 (owner): the same for a link to an app this workspace published: a chat line keeps `?token=…`, the
# live page reads the whole link with its view token, so the page opens from the chat.
APP_TOKEN = "apv_" + "Zq3" * 7 + "x"


def test_a_kept_app_link_in_a_chat_line_opens_with_its_token_on_the_live_page(ws):
    import json

    from orch import net

    from orch_dashboard.data import read_ticket

    p = ws / ".orch" / "tickets" / "t_7k3f9q.json"
    t = json.loads(p.read_text())
    kept = f"{SEVERIN}/a/family-tree/?token=…"
    t["history"].append(
        {"at": "2026-11-04T09:00:00Z", "by": "agent:x", "chat_message": True, "id": "m_0123456789abcdef",
         "text": f"The fill-in page: {kept}"}
    )  # fmt: skip
    p.write_text(json.dumps(t))
    d = net.secrets_dir(ws)
    net.write_json(d / "publish.json", {"url": SEVERIN, "workspace": "ws_x", "token": "pt_x"}, True)
    net.write_json(d / "apps" / "view-tokens.json", {"family-tree": APP_TOKEN}, True)
    full = f"{SEVERIN}/a/family-tree/?token={APP_TOKEN}"
    page = read_ticket(ws, None, "t_7k3f9q")
    assert f"The fill-in page: {full}" in [h.get("text") for h in page["history"]]
    assert APP_TOKEN not in str(load_state(ws))  # a snapshot never carries a token
    assert APP_TOKEN not in p.read_text()  # the ticket file never holds it


def test_a_question_brought_from_another_computer_carries_the_line(tmp_path):
    """ORCH-5833: after the digest, so an answer is bound to what it always was."""
    from orch import arrived
    from orch.tickets import question_digest

    from orch_dashboard import data

    act = {"merge": "https://example.org/pull/1", "head": "a" * 40}
    came, own = (
        {"id": i, "text": "Merge it?", "options": [], "answer": None, "action": act} for i in ("q1", "q2")
    )
    arrived.note(tmp_path, "t_abcdef", None, {"questions": [came]})
    t = {"id": "t_abcdef", "questions": [dict(came), dict(own)]}
    data._add_question_digests(t, tmp_path)
    assert [q.get("arrived") for q in t["questions"]] == [arrived.WORDS, None]
    assert t["questions"][0]["digest"] == question_digest(came)
