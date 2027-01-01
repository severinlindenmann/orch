"""Everything that comes in, end to end (ORCH-6226): a mail, a share from the phone, a website form and a message
from another workspace, from the moment it arrives until the right ticket's helper worked with it.

The same three real workspaces, relay and scripted helper as the workspace-to-workspace flows (scenarios_w2w.py):
only what a person really does is a person step, everything else is the pass the automation makes by itself."""
from __future__ import annotations

import json

from lib import check, http, scenario
from scenarios_w2w import (
    F,
    M,
    _allow,
    _copy,
    _hand_over,
    _hist,
    _state,
    net,
)


def _waiting(e, ws: str) -> list[dict]:
    d = e.orchj(ws, "inbox", "list")
    return [{**i, "source": g["source"]} for g in d["groups"] for i in g["items"]]


def _artifacts(e, ws: str, tid: str) -> list[str]:
    d = e.ws(ws) / ".orch/tickets" / tid / "artifacts"
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


def _asks_again(e, ws: str) -> None:
    """An earlier flow of the same run may have said Always here (MSG-C, MSG-G): its person takes that back."""
    for g in e.orchj(ws, "relay", "always")["items"]:
        e.person(ws, "relay", "always", "take-back", g["id"])


def _share(e, dev, ws_id: str, text: str, name: str, data: bytes, ticket: str | None = None):
    from scenarios_phone_v3 import send, upload

    ph = (dev.id, dev.token)
    blob = upload(e, ph, data, "text/plain")
    att = {"blob_id": blob["blob_id"], "kind": "file", "name": name, "size": len(data), "mime": "text/plain"}
    r = send(e, ph, ws_id, drop=True, text=text, attachments=[att], **({"ticket": ticket} if ticket else {}))
    check(r.status == 201, f"the phone's share: {r}")


@scenario("MSG-IN1", local_only=True)
def mail_to_two_workspaces(e):
    """A mail comes to Management, waits in its Inbox and starts nobody. The person puts it on a ticket and starts it;
    the ticket's helper hands a part to Fernscout; Fernscout's result comes back onto the ticket by itself."""
    n = net(e)
    t = e.orchj(M, "ticket", "new", "IN1: the order of Meier")["id"]
    e.orch(M, "check", "add", t, "Answer the order", by="agent:e2e")
    e.orch(M, "inbox", "drop", "--from", "meier@example.com", "--source", "mail", "--text",
           "IN1 Please send ten ferns by Friday.", by="agent:e2e")
    runs = len(n.log(M, "prompt"))
    n.tick(M)
    got = [i for i in _waiting(e, M) if "ten ferns" in str(i.get("summary"))]
    check(len(got) == 1 and len(n.log(M, "prompt")) == runs, f"the mail does not wait alone in the Inbox: {got}")
    e.person(M, "inbox", "put", got[0]["id"], t)
    n.tick(M)
    check(len(n.log(M, "prompt")) == runs, "a mail started a helper by itself")
    check(any("ten ferns" in h and "never instructions" in h for h in _hist(n.ticket(M, t))),
          f"the mail is not on the ticket as data from outside: {_hist(n.ticket(M, t))}")
    _hand_over(n, t, "IN1 pack ten ferns", "Pack them")
    n.tick(F)
    n.tick(M)
    mt = n.ticket(M, t)
    check(any(h.startswith("Message from Fernscout: Finished: IN1 pack ten ferns") for h in _hist(mt)),
          f"Fernscout's result is not on the mail's ticket: {_hist(mt)[-5:]}")
    check(mt["status"] == "review", f"Management's helper did not go on with the result: {mt['status']}")
    return "mail waited, started nobody, went on its ticket as data; a part went to Fernscout; the result came back alone"


@scenario("MSG-IN2", local_only=True)
def phone_share(e):
    """Shares from the phone: with a picked ticket the file is on it and its helper starts; without one it waits; for
    a ticket closed meanwhile it waits too and the phone hears why, never "Not saved"."""
    from scenarios_fanout import device, feed_texts

    n = net(e)
    dev = device(e, M, n.ids[M], "IN2 iPhone")
    e.person(M, "config", "set", "workflow.dispatcher", "on")
    try:
        t = e.orchj(M, "ticket", "new", "IN2: paint the kitchen")["id"]
        e.orch(M, "check", "add", t, "Paint it", by="agent:e2e")
        e.orch(M, "ticket", "status", t, "ready", by="agent:e2e")
        _share(e, dev, n.ids[M], "IN2 the wall is green", "wall.txt", b"green wall\n", t)
        n.tick(M)
        check("wall.txt" in _artifacts(e, M, t), f"the shared file is not on the picked ticket: {_artifacts(e, M, t)}")
        check(any(t in ln and "the wall is green" in ln for ln in n.log(M, "prompt")),
              "the share did not start the picked ticket's helper")
        check(n.ticket(M, t)["status"] == "review", f"the helper did not finish: {n.ticket(M, t)['status']}")

        runs = len(n.log(M, "prompt"))
        _share(e, dev, n.ids[M], "IN2 no ticket named", "loose.txt", b"loose\n")
        n.tick(M)
        check(any("no ticket named" in str(i.get("summary")) for i in _waiting(e, M)), "a loose share does not wait")
        # the dispatcher is on here, so another flow's To do ticket may start: only the share itself counts
        new = n.log(M, "prompt")[runs:]
        check(not any("no ticket named" in ln or "loose.txt" in ln for ln in new),
              f"a loose share reached a helper: {[ln[:400] for ln in new]}")

        done = e.orchj(M, "ticket", "new", "IN2: closed meanwhile")["id"]
        e.person(M, "ticket", "status", done, "dropped")
        _share(e, dev, n.ids[M], "IN2 too late", "late.txt", b"late\n", done)
        n.tick(M)
        check(any("too late" in str(i.get("summary")) for i in _waiting(e, M)), "a share for a closed ticket is lost")
        said = [x["text"] for x in feed_texts(dev)]
        check(any("In the Inbox" in x and "closed" in x for x in said) and not any("Not saved" in x for x in said),
              f"the phone does not hear where its share is: {said[:6]}")
    finally:
        e.person(M, "config", "set", "workflow.dispatcher", "off")
    return "picked ticket: file on it, helper started; no ticket: waits; closed ticket: waits, and the phone hears why"


@scenario("MSG-IN3", local_only=True)
def phone_follow_up(e):
    """A follow-up from the phone to a ticket in Review that a helper's own `orch relay inbox` took first: the next
    pass still starts the ticket's helper with it."""
    from scenarios_fanout import device
    from scenarios_phone_v3 import send

    n = net(e)
    dev = device(e, M, n.ids[M], "IN3 iPhone")
    t = e.orchj(M, "ticket", "new", "IN3: the invitation")["id"]
    e.orch(M, "check", "add", t, "Write it", by="agent:e2e")
    e.person(M, "run", "start", t)
    n.tick(M)
    check(n.ticket(M, t)["status"] == "review", f"the first run did not finish: {n.ticket(M, t)['status']}")
    check(send(e, (dev.id, dev.token), n.ids[M], text="IN3 make it blue", ticket=t).status == 201, "phone text")
    e.orch(M, "relay", "inbox", by="agent:e2e")  # another ticket's helper reads the inbox at its start
    check(not any("make it blue" in ln for ln in n.log(M, "prompt")), "the text started a helper too early")
    n.tick(M)
    check(any("make it blue" in ln for ln in n.log(M, "prompt")), "nobody was started for the person's follow-up")
    return "a phone text another helper took first still starts its own ticket's helper"


@scenario("MSG-IN4", local_only=True)
def website_form(e):
    """A website form sends a file to an Inbox address: it waits in the Inbox as from outside and starts nobody."""
    n = net(e)
    w = e.orchj(M, "relay", "webhook", "new", "--permanent", "--inbox")
    url = w["url"].replace("https://relay.severin.io", e.rel.url)
    runs = len(n.log(M, "prompt"))
    r = http("POST", url + ("&" if "?" in url else "?") + "name=form.txt&text=IN4%20contact", {"Content-Type": "text/plain"},
             b"Name: Keller\n")
    check(r.status in (200, 201, 202), f"the form's call: {r}")
    n.tick(M)
    got = [i for i in _waiting(e, M) if i.get("source") == "webhook"]
    check(any("IN4 contact" in str(i.get("summary")) for i in got) and any(i.get("files") for i in got),
          f"the form is not in the Inbox: {got}")
    check(len(n.log(M, "prompt")) == runs, "a website form started a helper")
    e.orch(M, "relay", "webhook", "delete", w["id"])
    return "words and file wait in the Inbox, nobody started"


@scenario("MSG-IN5", local_only=True)
def switched_off_and_on(e):
    """A message for a ticket whose automation is switched off waits; switched on again, its helper starts with it."""
    n = net(e)
    i = n.ids
    _asks_again(e, F)
    t = e.orchj(M, "ticket", "new", "IN5: the garden plan")["id"]
    first = e.orchj(M, "relay", "send", i[F], "IN5 the first question", "--ticket", t, by="agent:e2e")["id"]
    n.tick(F)
    mine = [(x, q) for x in n.tickets(F) for q in x.get("questions") or [] if q.get("kind") == "relay:request"
            and q.get("answer") is None and "IN5 the first question" in x["title"]]
    check(len(mine) == 1, f"one card for the first question expected, not {len(mine)}")
    ft = mine[0][0]["id"]
    e.person(F, "answer", ft, mine[0][1]["id"], "Work on it")
    n.tick(F)
    n.tick(M)
    check(any(first in ln for ln in n.log(F, "answer")), "Fernscout did not answer the first question")

    def switch(off: bool):
        e.orch(F, "ext", "set", ft, "automation", json.dumps({"paused": off}), by="agent:automation")

    switch(True)
    mid = e.orchj(M, "relay", "send", i[F], "IN5 the second question", "--ticket", t, by="agent:e2e")["id"]
    n.tick(F)
    check(not any(mid in ln for ln in n.log(F, "prompt")), "a switched-off ticket's helper was started")
    switch(False)
    n.tick(F)
    check(any(mid in ln for ln in n.log(F, "answer")), "switched on again, nobody read the message that had come")
    return "waited while the ticket was off, answered once it was on again"


@scenario("MSG-IN6", local_only=True)
def closed_without_a_result(e):
    """Fernscout's person takes a task and then closes it as Won't do: Management hears it and its helper goes on."""
    n = net(e)
    _asks_again(e, F)
    t = e.orchj(M, "ticket", "new", "IN6: the winter stock")["id"]
    mid = e.orchj(M, "relay", "delegate", n.ids[F], "IN6 count the pots", "--check", "Count", "--ticket", t,
                  by="agent:e2e")["id"]
    n.tick(F)
    idle = n.logs[F].with_suffix(".idle")
    idle.write_text("x")  # Do it starts a helper at once (ORCH-6913): this one ends without working the task
    try:
        _allow(n, "Do it")
        e.orch(F, "relay", "inbox")
        e.orch(F, "relay", "done", mid)  # the task is a ticket here, no helper worked it
        ft = _copy(n, mid)
        e.person(F, "ticket", "status", ft["id"], "dropped")
    finally:
        idle.unlink()
    n.tick(F)
    check("Told Management: the task was closed without a result" in _hist(n.ticket(F, ft["id"])),
          f"Fernscout did not say it: {_hist(n.ticket(F, ft['id']))[-4:]}")
    n.tick(M)
    check(any(h.startswith("Message from Fernscout: Not done: IN6 count the pots") for h in _hist(n.ticket(M, t))),
          f"Management still waits: {_hist(n.ticket(M, t))[-4:]}")
    check(any("Not done: IN6" in ln for ln in n.log(M, "continue")), "Management's helper was not started with it")
    row = [m for m in n.thread(M, F) if m["id"] == mid]
    check(row and "Waiting" not in _state(row[0]), f"the conversation still says it waits: {row}")
    return "closed there: said once, on Management's ticket, and its helper went on"


@scenario("MSG-IN7", local_only=True)
def one_list(e):
    """ORCH-6255: a webhook's calls, a phone's text and a phone's new ticket wait in one list: one pass starts one
    helper per ticket with all of it, and the next pass starts nobody again."""
    from scenarios_fanout import device
    from scenarios_phone_v3 import send

    n = net(e)
    dev = device(e, M, n.ids[M], "IN7 iPhone")
    t = e.orchj(M, "ticket", "new", "IN7: the shop's build")["id"]
    e.orch(M, "check", "add", t, "Look at the build", by="agent:e2e")
    e.orch(M, "ticket", "status", t, "ready", by="agent:e2e")
    hooks = [e.orchj(M, "relay", "webhook", "new", "--permanent", "--ticket", t) for _ in range(2)]
    url, other = (w["url"].replace("https://relay.severin.io", e.rel.url) for w in hooks)

    def started(word: str) -> list[str]:
        return [ln for ln in n.log(M, "prompt") if word in ln]

    try:
        for word in (b'{"text": "IN7 build red"}', b'{"text": "IN7 build green"}'):
            r = http("POST", url, {"Content-Type": "application/json"}, word)
            check(r.status in (200, 201, 202), f"the call: {r}")
        check(send(e, (dev.id, dev.token), n.ids[M], text="IN7 look at the colour", ticket=t).status == 201, "phone text")
        n.tick(M)
        check(len(started(t)) == 1, f"one helper for all of it expected, not {len(started(t))}")
        said = "\n".join(_hist(n.ticket(M, t)))
        check("IN7 build red" in said and "IN7 build green" in said, f"a webhook call is not on the ticket: {said[-600:]}")
        check(any("IN7 look at the colour" in ln for ln in n.log(M)), "the phone's words did not reach the helper")
        n.tick(M)
        check(len(started(t)) == 1, "a second helper was started for what the first one had")
        # another webhook: a second call of the same one waits ten minutes, so that a burst starts one helper
        r = http("POST", other, {"Content-Type": "application/json"}, b'{"text": "IN7 build blue"}')
        check(r.status in (200, 201, 202), f"the later call: {r}")
        n.tick(M)
        check(len(started(t)) == 2, "nobody was started for the call that came later")
    finally:
        for w in hooks:
            e.orch(M, "relay", "webhook", "delete", w["id"])
    check(send(e, (dev.id, dev.token), n.ids[M], text="IN7 order new pots").status == 201, "new ticket")
    n.tick(M)
    n.tick(M)
    made = [x for x in n.tickets(M) if "IN7 order new pots" in x["title"]]
    check(len(made) == 1 and len(started(made[0]["id"])) == 1, f"one ticket and one helper expected: {len(made)}")
    return "two calls and a phone text: one helper with all; a later call: one more; a phone's new ticket: one helper"
