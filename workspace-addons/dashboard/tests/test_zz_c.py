"""Scratch probe: delivery mark with a sent log larger than 1 MB."""

import json

from orch_dashboard.data import load_tickets


def question(ws):
    return next(t for t in load_tickets(ws)[0] if t["id"] == "t_7k3f9q")["questions"][0]


def test_newest_question_is_marked_with_a_big_sent_log(ws):
    qid = question(ws)["id"]
    old = json.dumps({"id": "m_old", "type": "text", "to": "ws_x", "text": "x" * 20000})
    new = json.dumps({"id": "m_new", "type": "question", "to": "phones"})
    log = ws / ".orch" / "run" / "relay" / "sent.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join([old] * 60 + [new]) + "\n")  # the newest line is last, as record_sent writes it
    asked = ws / ".orch" / "secrets" / "questions-sent.json"
    asked.parent.mkdir(parents=True, exist_ok=True)
    asked.write_text(json.dumps({"m_new": {"ticket": "t_7k3f9q", "question_id": qid, "to": "phones"}}))
    assert question(ws)["sent_to_phone"] is True
