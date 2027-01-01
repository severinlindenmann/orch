"""Our own lines in a group another workspace leads (ORCH-6634): kept as we sent them, so the page of the group
shows them as "You". The host's stub only gives a line its number: its words are the host's and are never shown.
Kept beside the group's log (`mine`), not in it: the log is what came in, and order and state are read from that."""

from __future__ import annotations

from orch.text import clean_untrusted

SHOWN_LINES = 50  # the newest lines of a joined group our page shows


def keep(j: dict, msg: dict) -> None:
    """Keep a message we sent to the host: a text, an answer or a file."""
    from orch import chat_groups as cg

    b = msg.get("body") if isinstance(msg.get("body"), dict) else {}
    typ = msg.get("type")
    item = {
        "id": msg["id"],
        "seq": None,
        "type": typ,
        "at": cg._opt(cg.TIME_RE, msg.get("created_at")),
        "by": msg.get("from"),
        "shown": "You",
        "you": True,
        "authority": False,
        "text": clean_untrusted(str(b.get("answer" if typ == "answer" else "text") or ""), cg.TEXT_MAX),
    }
    if isinstance(b.get("task"), dict):
        item["task"] = cg._c_task(b["task"])
    if typ == "file":
        title = (b.get("share") or {}).get("title")
        item["file"] = {**{k: b.get(k) for k in ("blob_id", "name", "size", "sha256")}, "title": title}
    j["mine"] = [*(x for x in j.get("mine", []) if x["id"] != msg["id"]), item][-SHOWN_LINES:]


def numbered(j: dict, mid: str | None, seq: int) -> None:
    """The host gave our message `mid` the number `seq`."""
    if "mine" in j:
        j["mine"] = [{**x, "seq": seq} if x["id"] == mid else x for x in j["mine"]]


def shown(j: dict, came: list[dict], unsent=()) -> list[dict]:
    """The newest lines of the group for our page: `came` (the log as it is shown here) with our own lines in
    their place. One the host has not numbered yet stands by its time. `unsent`: ids that never went out; the
    group did not hear them."""
    out = list(came)
    for mine in (x for x in j.get("mine", []) if x["id"] not in unsent):
        at, seq = str(mine.get("at") or ""), mine.get("seq")

        def later(x, at=at, seq=seq):
            if isinstance(seq, int) and isinstance(x.get("seq"), int):
                return x["seq"] > seq
            return str(x.get("at") or "") > at

        out.insert(next((i for i, x in enumerate(out) if later(x)), len(out)), mine)
    return out[-SHOWN_LINES:]
