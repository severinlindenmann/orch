"""Workspace-to-workspace messaging end to end (ORCH-2530): flows A-G of the owner's note of 29 Nov.

Three real local workspaces on the local relay, each with the automation add-on and a scripted helper
(e2e/fixtures/w2w-agent/agent.py) that does only what orch's prompt tells it:

  Management  the owner's manager workspace (hands work out, gets results back)
  Fernscout   a product workspace (reports bugs, takes tasks)
  Personal    the owner's private workspace (may write Fernscout, may not hand it tasks)

Nobody passes a message by hand: a person step is only what a person really does (write, allow once/always,
answer). Every other step is `orch automation run --once` in the workspace, the pass its automation makes by
itself. Their folders are ~/.orch-test/w2w-<run>-<name>, removed when the run ends."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import lib
from lib import add_phone, check, scenario, wait_for

M, F, P = "Management", "Fernscout", "Personal"
AGENT = Path(__file__).parent / "fixtures" / "w2w-agent" / "agent.py"


class Net:
    """The three workspaces of one run, connected and paired."""

    def __init__(self, e):
        self.e = e
        self.ids: dict[str, str] = {}
        self.logs: dict[str, Path] = {}
        for name in (M, F, P):
            d = e.tmp.parent / f"w2w-{e.run_id}-{name.lower()}"
            e.places[name] = d
            lib.EXTRA_ROOTS.append(d)
            e.cleanup.append(lambda d=d: shutil.rmtree(d, ignore_errors=True))
        desc = {M: "Plans the work and hands it out", F: "Builds the Fernscout plant app", P: "Private notes and errands"}
        for name in (M, F, P):
            self.ids[name] = e.connect_relay(name, tags=[name.lower(), "w2w"], desc=desc[name])[0]
            rc, out, err = e.addon_add(name, "automation")
            check(rc == 0, f"{name}: addon add automation: {(err or out)[-200:]}")
            e.sh(["orch", "automation", "stop"], cwd=e.ws(name))  # every pass is a step of the scenario
            self.logs[name] = e.tmp / f"w2w-agent-{name}.log"
            self.logs[name].write_text("")
            py = lib.tool_python(e.bin)
            e.sched_config(name, f'agent = "{py} {AGENT} --log {self.logs[name]} --name {name} {{prompt}}"')
        i = self.ids
        both = {"text": True, "files": True, "delegate": True, "start": True}
        text = {"text": True, "files": False, "delegate": False, "start": False}
        cur = e.rel.admin.call("GET", "/admin/api/rules").json() or {"rules": []}
        old = cur.get("rules", [])
        mine = [{"from": i[M], "to": i[F], **both}, {"from": i[F], "to": i[M], **both},
                {"from": i[P], "to": i[F], **text}, {"from": i[F], "to": i[P], **text},
                {"from": i[M], "to": i[P], **text}, {"from": i[P], "to": i[M], **text}]
        r = e.rel.admin.call("PUT", "/admin/api/rules", {"rules": old + mine})
        check(r.status == 200, f"set rules: {r}")
        e.cleanup.append(lambda: e.rel.admin.call("PUT", "/admin/api/rules", {"rules": old}))
        e.accept_relay_peers()

    # -- steps --
    def tick(self, ws: str, runs: int = 0) -> None:
        """One automation pass in `ws` (pull, pass on, start helpers), then wait until its helpers ended."""
        e = self.e
        rc, out, err = e.sh(["orch", "automation", "run", "--once"], cwd=e.ws(ws), timeout=180)
        check(rc == 0, f"{ws}: automation run --once: {(err or out)[-300:]}")
        wait_for(lambda: not list((e.ws(ws) / ".orch/run/tickets").glob("*.json")), 60, 0.3)

    def log(self, ws: str, kind: str | None = None) -> list[str]:
        lines = self.logs[ws].read_text().splitlines()
        return [ln for ln in lines if kind is None or ln.startswith(kind + ": ")]

    def ticket(self, ws: str, tid: str) -> dict:
        return json.loads((self.e.ws(ws) / ".orch/tickets" / f"{tid}.json").read_text())

    def tickets(self, ws: str) -> list[dict]:
        return [json.loads(p.read_text()) for p in sorted((self.e.ws(ws) / ".orch/tickets").glob("t_*.json"))]

    def thread(self, ws: str, peer: str) -> list[dict]:
        """The Chat conversation with `peer` as the person sees it (the dashboard reads the same)."""
        return self.e.orchj(ws, "chat", "thread", self.ids[peer], "--sync", by="human:e2e")["messages"]


# what the sender shows once the other side passed its message on (relay.receipt_label)
PASSED_ON = ("On their ticket ", "In their Chat", "On one of their tickets")


def net(e) -> Net:
    if not hasattr(e, "_w2w"):
        e._w2w = Net(e)
    return e._w2w


def known(e, ok: bool, ticket: str, what: str) -> str:
    """A break this suite found that has its own ticket: said in the scenario's result line, never red. When it
    works again the line says so, and the marker goes."""
    return "" if ok and not what else (f" [now works, drop the marker: {ticket} {what}]" if ok else f" [known break {ticket}: {what}]")


def _allow(n: Net, word: str, title: str = "") -> dict | None:
    """Fernscout's person answers the one waiting allow card (None: no card waits, the task was allowed
    before with Always). title: of this task alone; another flow may have left a card of its own open (MSG-N)."""
    waiting = [t for t in n.tickets(F) if t["status"] == "waiting" and title in t["title"]
               and any(q.get("kind") == "relay:allow" and q.get("answer") is None for q in t.get("questions") or [])]
    if not waiting:
        return None
    check(len(waiting) == 1, f"one allow card expected, not {len(waiting)}: {[t['title'] for t in waiting]}")
    n.e.person(F, "answer", waiting[0]["id"], "q1", word)
    return waiting[0]


def _work_on_it(n: Net, ws: str, word: str = "Work on it") -> dict:
    """ORCH-2575: a text that names no ticket here became a ticket of its own with one card (Work on it / No);
    the person of `ws` answers the one that waits. Until then no helper is started for it."""
    waiting = [(t, q) for t in n.tickets(ws) if t["status"] == "waiting" for q in t.get("questions") or []
               if q.get("kind") == "relay:request" and q.get("answer") is None]
    check(len(waiting) == 1, f"{ws}: one new-request card expected, not {len(waiting)}: {[t['title'] for t, _ in waiting]}")
    t, q = waiting[0]
    n.e.person(ws, "answer", t["id"], q["id"], word)
    return t


def _copy(n: Net, mid: str) -> dict:
    """Fernscout's ticket for the hand-over message `mid`."""
    got = [t for t in n.tickets(F) if ((t.get("ext") or {}).get("relay") or {}).get("message") == mid]
    check(len(got) == 1, f"one Fernscout ticket for the hand-over {mid} expected: {[t['title'] for t in got]}")
    return got[0]


def _hist(t: dict) -> list[str]:
    return [h["text"] for h in t["history"]]


def _state(item: dict) -> str:
    return (item.get("status") or {}).get("label") or item.get("note") or ""


def _went(item: dict) -> str:
    """Where a sent message went: its state, or under Read / Answered (ORCH-3017) / Working the Delivered line."""
    st = _state(item)
    if st in ("Read", "Answered", "Done") or st.startswith("Working"):  # ORCH-6261: where the request stands
        return next((d.get("value") or st for d in item.get("detail") or [] if d.get("label") == "Delivered"), st)
    return st


def _hand_over(n: Net, ticket: str, title: str, *checks: str, word: str = "Do it") -> tuple[str, dict]:
    """Management's helper hands a task to Fernscout from `ticket`; Fernscout's person allows it when asked;
    Fernscout's helper works it. Returns (hand-over message id, Fernscout's ticket)."""
    e, i = n.e, n.ids
    args = [x for c in checks for x in ("--check", c)]
    mid = e.orchj(M, "relay", "delegate", i[F], title, "--text", f"Details for: {title}", *args, "--ticket", ticket,
                  by="agent:e2e")["id"]
    n.tick(F)
    _allow(n, word, title)
    n.tick(F)  # the allowed task becomes Fernscout's ticket and its helper works it
    return mid, _copy(n, mid)


@scenario("MSG-A", local_only=True)
def flow_a(e):
    """A. Message: Management writes Fernscout (text of several lines with quoted code, then a file). The helper's
    long text needs a summary (ORCH-2539); at Fernscout it is a new request with a ticket of its own that waits for
    the person's Work on it (ORCH-2575). Fernscout's person sees the full text in Chat, the helper gets every line in its session, its answer comes back into the
    same conversation and onto Management's ticket; a message on a named ticket reaches that ticket's helper;
    an update note is noted on the ticket it belongs to."""
    n = net(e)
    i = n.ids
    notes = ""
    t = e.orchj(M, "ticket", "new", "A: plan the Fernscout release")["id"]
    text = "A1 Hello Fernscout.\nSecond line: look at `scan(path)` in scan.py, it returns None.\nThird line: thanks."
    # ORCH-2539: a helper's text of more than two lines is refused without a summary, and says how to fix it
    rc, out, err = e.orch(M, "relay", "send", i[F], text, "--ticket", t, by="agent:e2e", ok=False)
    check(rc != 0 and "--summary" in (err or out), f"a helper's long text went out with no summary: {rc} {(err or out)[-200:]}")
    short = "A1 Hello Fernscout: scan() returns None, please look."
    mid = e.orchj(M, "relay", "send", i[F], text, "--summary", short, "--ticket", t, by="agent:e2e")["id"]
    text = f"{short}\n\n{text}"  # what goes out: the summary first, then the text as it was
    n.tick(F)
    # ORCH-2575: it names no ticket at Fernscout, so it is a ticket of its own there and waits for the person
    check(not [ln for ln in n.log(F, "prompt") if mid in ln], "a helper took Management's new request before the person's OK")
    asked = _work_on_it(n, F)
    check(asked["title"].startswith("From Management: A1 Hello Fernscout"), f"the new request's ticket: {asked['title']}")
    n.tick(F)
    # the person: the whole text in Chat, with where it went
    got = [m for m in n.thread(F, M) if m["id"] == mid]
    check(len(got) == 1 and got[0].get("text") == text, f"Fernscout's Chat lacks the full text: {got}")
    check(_state(got[0]).startswith("Picked up"), f"Fernscout's Chat does not say it was picked up: {got[0]}")
    # the helper: every line in its session, and it answered
    seen = [ln for ln in n.log(F, "prompt") if mid in ln]
    check(seen and all(part in seen[-1] for part in ("A1 Hello Fernscout.", "scan(path)", "Third line: thanks.")),
          f"Fernscout's helper did not get every line of {mid}: {[s[-300:] for s in seen]}")
    ans = [ln for ln in n.log(F, "answer") if mid in ln]
    check(ans and ans[-1].startswith("answer: 0 "), f"Fernscout's helper could not answer {mid}: {ans}")
    n.tick(M)
    th = n.thread(M, F)
    mine = [m for m in th if m["id"] == mid]
    back = [m for m in th if str(m.get("text", "")).startswith("Answer from Fernscout") and "A1 Hello" in m["text"]]
    check(mine and _went(mine[0]).startswith(PASSED_ON), f"Management does not see what happened to {mid}: {mine}")
    check(len(back) == 1 and th.index(back[0]) > th.index(mine[0]),
          f"the answer is not in the same conversation, below the message: {[m.get('text') for m in th]}")
    check(any("Answer from Fernscout" in h for h in _hist(n.ticket(M, t))),
          f"the answer did not reach Management's ticket {t}: {_hist(n.ticket(M, t))}")
    check(any(ln.startswith("continue: ") and "Answer from Fernscout" in ln for ln in n.log(M)),
          "Management's helper did not get the answer in its session")

    # ORCH-5735: a new question from ANOTHER ticket of Management's. Fernscout's first request ticket wrote to
    # Management (its answer), so it "waits on them"; the new question is still a new request with its own
    # card, and no helper takes it before the person's OK (the person said Work on it, not Always)
    t2 = e.orchj(M, "ticket", "new", "A: plan the Fernscout tests")["id"]
    mid2 = e.orchj(M, "relay", "send", i[F], "A1b Another one: which tests cover scan()?", "--ticket", t2,
                   by="agent:e2e")["id"]
    n.tick(F)
    check(not [ln for ln in n.log(F, "prompt") if mid2 in ln],
          "a helper took a question from Management's second ticket with no card (ORCH-5735)")
    asked2 = _work_on_it(n, F)
    check(asked2["id"] != asked["id"] and asked2["title"].startswith("From Management: A1b Another one"),
          f"the second ticket's question did not get a ticket of its own: {asked2['title']}")
    n.tick(F)
    check([ln for ln in n.log(F, "answer") if mid2 in ln], f"Fernscout's helper did not answer {mid2} after the OK")
    n.tick(M)
    check(any("Answer from Fernscout" in h and "A1b Another" in h for h in _hist(n.ticket(M, t2))),
          f"the answer did not reach Management's second ticket {t2}: {_hist(n.ticket(M, t2))}")

    # a named ticket: Fernscout's own ticket asks Management; the answer reaches that ticket's helper
    f2 = e.orchj(F, "ticket", "new", "A: scan fix")["id"]
    q = e.orchj(F, "relay", "send", i[M], "A2 Which scan mode do you want?\nFast or exact?", "--ticket", f2,
                by="agent:e2e")["id"]
    n.tick(M)
    # Management has not heard of f2, and two of its own tickets wait on Fernscout now: the question is a new
    # request with its own card there, not an answer to either of them (R3.2)
    check(not [ln for ln in n.log(M, "prompt") if q in ln],
          "a helper took a question from a new ticket of Fernscout's with no card")
    asked_m = _work_on_it(n, M)
    check(asked_m["id"] not in (t, t2) and asked_m["title"].startswith("From Fernscout: A2 Which scan mode"),
          f"the question from Fernscout's ticket did not get a ticket of its own: {asked_m['title']}")
    n.tick(M)
    n.tick(F)
    check(any("Answer from Management" in h and "A2 Which scan mode" in h for h in _hist(n.ticket(F, f2))),
          f"Management's answer did not reach Fernscout's ticket {f2}: {_hist(n.ticket(F, f2))}")
    run = [ln for ln in n.log(F, "prompt") if f2 in ln and "Answer from Management" in ln]
    check(run, f"the helper of {f2} did not get Management's answer in its session")
    row = [m for m in n.thread(F, M) if m["id"] == q]
    check(row and _went(row[0]).startswith(PASSED_ON), f"Fernscout does not see where {q} went: {row}")

    # a file
    f = e.ws(M) / "a-plan.md"
    f.write_text("# Plan\n\nShip on Friday.\n")
    fid = e.orchj(M, "relay", "send", i[F], "A3 the plan", "--file", str(f), "--ticket", t, by="agent:e2e")["id"]
    n.tick(F)
    row = [m for m in n.thread(F, M) if m["id"] == fid]
    check(row and (row[0].get("file") or {}).get("name") == "a-plan.md", f"the file is not in Fernscout's Chat: {row}")
    saved = Path(e.orchj(F, "relay", "download", fid)["path"])
    check(saved.read_text() == f.read_text(), "the file Fernscout saved is not the file Management sent")
    # ORCH-5126: a file that lands on a ticket is put on it, and the helper is told its name there
    check(any(fid in ln and "It is on this ticket as 'a-plan.md'" in ln for ln in n.log(F, "prompt")),
          "Fernscout's helper was not told about the file and where it is")
    on = [x["id"] for x in n.tickets(F) if (e.ws(F) / ".orch/tickets" / x["id"] / "artifacts/a-plan.md").is_file()]
    check(len(on) == 1 and (e.ws(F) / ".orch/tickets" / on[0] / "artifacts/a-plan.md").read_text() == f.read_text(),
          f"the file is not on the one Fernscout ticket it landed on: {on}")

    # an update note: one line on the ticket it belongs to, no helper run for it
    n.tick(M)  # what is still on its way (the answer to the file) arrives first
    runs = len(n.log(M, "prompt"))
    note = e.orchj(F, "relay", "send", i[M], "A4 half way: the scan is fixed, tests run.", "--ticket", f2, "--update",
                   "note", by="agent:e2e")["id"]
    n.tick(M)
    where = [x for x in n.tickets(M) if any("A4 half way" in h for h in _hist(x))]
    check(len(where) == 1, f"the update note is on no ticket of Management ({len(where)})")
    check(len(n.log(M, "prompt")) == runs, "an update note started a helper run")
    # ORCH-2519 (fixed on develop, 29 Nov): the note shows in both conversations
    check(any(m["id"] == note for m in n.thread(F, M)), "the update note is not in the sender's conversation")
    check(any(m["id"] == note for m in n.thread(M, F)), "the update note is not in the receiver's conversation")
    return ("text (3 lines, quoted code, with its summary) waited for Work on it, a question from a second ticket got "
            "its own card, then answer, named ticket, file and update note all arrived by themselves") + notes


@scenario("MSG-B", local_only=True)
def flow_b(e):
    """B. A task on an existing ticket: Management hands a task to Fernscout from its ticket; Fernscout's person
    allows it once; its helper works it; the result (summary and file) comes back to Management's ticket by
    itself and Management's helper goes on. A later message on the same, already allowed ticket goes straight to
    Fernscout's helper, with no person."""
    n = net(e)
    i = n.ids
    t = e.orchj(M, "ticket", "new", "B: release notes")["id"]
    e.orch(M, "check", "add", t, "Use what Fernscout wrote", by="agent:e2e")
    mid, ft = _hand_over(n, t, "B write the release notes", "Draft the notes", "List the fixes")
    ft = n.ticket(F, ft["id"])
    check(ft["status"] == "review" and all(c.get("done") for c in ft["checklist"]) and len(ft["checklist"]) == 2,
          f"Fernscout's helper did not finish the task: {ft['status']} {ft['checklist']}")
    n.tick(F)  # Fernscout's next pass tells the result
    check("Result sent to Management" in _hist(n.ticket(F, ft["id"])),
          f"Fernscout did not send the result: {_hist(n.ticket(F, ft['id']))[-4:]}")
    n.tick(M)
    mt = n.ticket(M, t)
    hist = _hist(mt)
    check(any(h.startswith("Message from Fernscout: Finished: B write the release notes") and "finished 2 tasks" in h
              for h in hist), f"the result did not come back to Management's ticket: {hist}")
    check(any(h.startswith("File from Fernscout: result.md") for h in hist), f"the result file did not come back: {hist}")
    cont = [ln for ln in n.log(M) if ln.startswith("continue: ") and "result: Finished: B write the release notes" in ln]
    check(cont, "Management's helper was not started with the result")
    check(mt["status"] == "review" and all(c.get("done") for c in mt["checklist"]),
          f"Management's helper did not go on with its own task: {mt['status']} {mt['checklist']}")
    files = [m for m in n.thread(M, F) if (m.get("file") or {}).get("name") == "result.md"]
    check(files, "the result file is not in Management's conversation")
    saved = Path(e.orchj(M, "relay", "download", files[-1]["id"])["path"])
    check("Result from Fernscout" in saved.read_text(), f"the result file's content is wrong: {saved.read_text()[:80]!r}")
    task = [m for m in n.thread(M, F) if m["id"] == mid]
    check(task and _state(task[0]) == "Finished", f"Management's conversation does not say the task is finished: {task}")
    check(sum(1 for h in _hist(n.ticket(F, ft["id"])) if h == "Result sent to Management") == 1 and
          not [ln for ln in n.log(F, "answer") if "Finished: B write" in ln], "the result was sent or answered twice")

    # more on the same ticket, already allowed: no card, no person
    cards = sum(1 for x in n.tickets(F) for q in x.get("questions") or [] if q.get("kind") == "relay:allow")
    more = e.orchj(M, "relay", "send", i[F], "B2 one more thing: add the scan fix to the notes.", "--ticket", t,
                   by="agent:e2e")["id"]
    n.tick(F)
    ft = n.ticket(F, ft["id"])
    check(any("B2 one more thing" in h for h in _hist(ft)), f"the later message did not reach Fernscout's ticket: {_hist(ft)[-4:]}")
    check(any(more in ln for ln in n.log(F, "answer")), "Fernscout's helper did not get the later message")
    check(sum(1 for x in n.tickets(F) for q in x.get("questions") or [] if q.get("kind") == "relay:allow") == cards,
          "a message on an allowed ticket asked the person again")
    n.tick(M)
    check(any("B2 one more thing" in h and "Answer from Fernscout" in h for h in _hist(n.ticket(M, t))),
          "the answer to the later message did not come back to Management's ticket")
    return "allowed once, worked, summary and file back on Management's ticket, its helper went on; later message with no person"


@scenario("MSG-P", local_only=True)
def flow_p(e):
    """P. ORCH-5126: a handed-over task comes back, and the asking ticket's own page shows it. Management hands
    a task to Fernscout from a ticket, Fernscout's helper finishes it, the result text and result.md come back.
    The file is then on Management's ticket (not only a line in its history), the hand-over line names who
    handed it over, and the helper-start line has no empty bracket. In the dashboard, with real clicks
    (dash_hand_over_result.cjs): the ticket's Conversation shows the hand-over, Fernscout's words and its file,
    Files lists the file, and the file chip in Chat saves the file with one click."""
    import os

    from scenarios_look import browser_half, find_node, find_pw_dir

    n = net(e)
    t = e.orchj(M, "ticket", "new", "P: plant list for the catalogue")["id"]
    mid, ft = _hand_over(n, t, "O make the plant list", "List the plants")
    n.tick(F)  # Fernscout tells its result
    n.tick(M)  # the result text and its file arrive
    mt = n.ticket(M, t)
    hand = [h for h in mt["history"] if h["text"] == "Handed to Fernscout"]
    check(len(hand) == 1 and hand[0]["by"] == "agent:e2e", f"the hand-over line does not name who handed it over: {hand}")
    hist = _hist(mt)
    check(any(h.startswith("Message from Fernscout: Finished: O make the plant list") for h in hist),
          f"the result did not come back to Management's ticket: {hist}")
    files = sorted(p.name for p in (e.ws(M) / ".orch/tickets" / t / "artifacts").glob("*"))
    check(files == ["result.md"], f"the result file is not on Management's ticket: {files}; {hist[-4:]}")
    kept = (e.ws(M) / ".orch/tickets" / t / "artifacts/result.md").read_text()
    check("Result from Fernscout" in kept, f"the file on the ticket is not Fernscout's: {kept[:80]!r}")
    # the line of the helper start names no message id (a page takes ids out: it read "(..., )"). Management's
    # helper starts in this pass; when its automation holds the start back (another scenario's leftovers), the
    # line is checked where it stands on any of Management's tickets
    lines = [h for x in n.tickets(M) for h in _hist(x) if h.startswith("Automation started a helper (a message from")]
    check(all(h == "Automation started a helper (a message from another workspace)." for h in lines),
          f"the helper-start line: {lines}")
    if not find_pw_dir() or not find_node(e.path):
        return "result file on the asking ticket, hand-over names its helper; dashboard not checked (no browser here)"
    rc, out, err = e.addon_add(M, "dashboard")
    check(rc == 0, f"addon add dashboard: {(err or out)[-300:]}")
    try:
        e.orch(M, "start", "--no-open")
        url = next((a["url"] for r in e.orchj(M, "status") for a in r["addons"] if a["addon"] == "dashboard"), "")
        launch = next((x["url"] for x in e.orchj(M, "start", "--print-launch-url").get("launch") or []
                       if x.get("addon") == "dashboard"), "")
        check(url and "#launch=" in launch, "the dashboard did not start with a sign-in link")
        got = browser_half(e, "dash_hand_over_result.cjs", url, launch, t, n.ids[F], os.environ.get("E2E_SHOTS", ""))
        check(not got["errors"] and got["noOverflow"], f"dashboard: errors or a cut-off layout: {got}")
        check("Result from Fernscout" in got.get("saved", ""), f"the chip saved another file: {got.get('saved', '')[:80]!r}")
    finally:
        e.sh(["orch", "stop", "--all"], cwd=e.path_of(M))
    return (f"result file on the asking ticket and in its Conversation and Files, the chip in Chat saves it "
            f"({len(got['shots'])} pictures)")


@scenario("MSG-CTX", local_only=True)
def flow_ctx(e):
    """ORCH-3521 (owner 9 Dec: "short line always"): Management writes Fernscout about one of its tickets. The
    ticket's short line (key, title, status, summary) goes with the text; Fernscout keeps it as a copy, its
    helper is told what the ticket is about and whom to ask, and `orch ticket show <Management's key>` there
    prints that copy instead of a bare "not found", so nobody asks Fernscout's person how to open it."""
    n = net(e)
    i = n.ids
    t = e.orchj(M, "ticket", "new", "CTX: stop the scanner inventing plants")
    e.orch(M, "ticket", "summary", t["id"], "Fixed the empty-photo case; release 80 carries it.", by="agent:e2e")
    key = n.ticket(M, t["id"]).get("key")
    check(bool(key), "Management's ticket has no key")
    e.orchj(M, "relay", "send", i[F], f"CTX please ship the scanner fix ({key}) in your next release.", "--ticket",
            t["id"], by="agent:e2e")
    n.tick(F)
    # alone it is a new request with a card; after other flows it can land on a ticket that already talks to
    # Management (no card): the line must be kept and told either way
    if any(q.get("kind") == "relay:request" and q.get("answer") is None
           for x in n.tickets(F) for q in x.get("questions") or []):
        _work_on_it(n, F)
        n.tick(F)
    got = [x for x in n.tickets(F) if any((ln or {}).get("key") == key for ln in
           (((x.get("ext") or {}).get("relay") or {}).get("peer_lines") or {}).values())]
    check(len(got) == 1, f"Fernscout kept no copy of {key}: {[x['title'] for x in n.tickets(F)]}")
    line = next(ln for ln in got[0]["ext"]["relay"]["peer_lines"].values() if ln.get("key") == key)
    check(line.get("summary") == "Fixed the empty-photo case; release 80 carries it." and "scanner" in line["title"],
          f"the copy is not Management's line: {line}")
    prompts = [ln for ln in n.log(F, "prompt") if "CTX please ship" in ln]
    check(prompts and any("What they sent about their ticket" in p and "not your person" in p for p in prompts),
          "Fernscout's helper was not told what the ticket is about and whom to ask")
    rc, out, err = e.orch(F, "ticket", "show", key, ok=False)
    check(rc == 2 and "ticket of another workspace" in out + err and "scanner" in out + err,
          f"ticket show {key} in Fernscout did not print the copy: {(out + err)[-200:]}")
    return f"{key}'s short line went with the text; Fernscout kept the copy, told its helper whom to ask, ticket show prints it"


@scenario("MSG-C", local_only=True)
def flow_c(e):
    """C. A NEW ticket in the other workspace. Not allowed by the admin: one clear line, nothing sent. Allowed by
    the admin: Fernscout's person gets one card (once / always / decline); a declined task says Declined at
    Management; after Always, Management's next new task is worked with no person and its result comes back."""
    n = net(e)
    i = n.ids
    rc, out, err = e.orch(P, "relay", "delegate", i[F], "C water the plants", "--check", "Do it", by="agent:e2e", ok=False)
    line = (err or out).strip()
    # and where to read more, the last line of every refusal without a command of its own (ORCH-6599)
    check(rc != 0 and line == "Refused: Personal may not send delegate to Fernscout.\nMore: orch relay delegate --help",
          f"Personal's refused task is not one clear line: {rc} {line!r}")
    check(not [x for x in n.tickets(F) if "C water the plants" in json.dumps(x)], "the refused task reached Fernscout")

    # declined
    t0 = e.orchj(M, "ticket", "new", "C: a task Fernscout declines")["id"]
    always = e.orchj(M, "relay", "delegate", i[F], "C0 probe", "--ticket", t0, by="agent:e2e")
    e.orch(M, "wait", t0, "--on", "external:Fernscout does C0 probe", by="agent:e2e")  # its helper waits for it
    n.tick(F)
    card = [x for x in n.tickets(F) if ((x.get("ext") or {}).get("relay") or {}).get("allow_message") == always["id"]
            and x["status"] == "waiting"]
    if card:  # no Always yet: the person sees exactly one card with the three choices
        q = card[0]["questions"][0]
        check(len(card) == 1 and q["options"] == ["Do it", "Decline"],
              f"the allow card: {q.get('options')}")
        check("C0 probe" in q["text"] and "Management" in q["text"], f"the card does not say what is asked: {q['text']!r}")
        e.person(F, "answer", card[0]["id"], "q1", "Decline")
        n.tick(F)
        n.tick(M)
        row = [m for m in n.thread(M, F) if m["id"] == always["id"]]
        check(row and _state(row[0]) == "Declined", f"Management does not see that the task was declined: {row}")
        check(n.ticket(F, card[0]["id"])["status"] == "dropped", "the declined task's ticket is not dropped")
        # ORCH-5722: the ticket that asked gets the task back, it does not just keep waiting with one history line

        def handed_back():
            return any("Declined: C0 probe" in ln for ln in n.log(M, "prompt"))

        if not handed_back():
            n.tick(M)  # the pass after the one that pulled the receipt
        check("Message to Fernscout: Declined" in _hist(n.ticket(M, t0)), f"the asking ticket does not say Declined: {_hist(n.ticket(M, t0))[-4:]}")
        check(handed_back(), "after Decline the asking ticket's helper was not started with 'Declined: <task>'")
        took = [r for r in e.orchj(M, "relay", "pickups") if r["ticket"] == t0]
        check(len(took) == 1 and took[0].get("run"), f"the declined task was not taken by one run of the asking ticket: {took}")

    # always
    t1 = e.orchj(M, "ticket", "new", "C: first new task")["id"]
    mid1, ft1 = _hand_over(n, t1, "C1 count the plants", "Count them", word="Always allow tasks from Management")
    n.tick(M)  # Management gets the standing allow
    row = [m for m in n.thread(M, F) if m["id"] == mid1]
    check(row and _state(row[0]) in ("Allowed", f"Working in {F}", "Finished"), f"Management does not see that its task was allowed: {row}")
    cards = sum(1 for x in n.tickets(F) for q in x.get("questions") or [] if q.get("kind") == "relay:allow")
    t2 = e.orchj(M, "ticket", "new", "C: second new task")["id"]
    mid2 = e.orchj(M, "relay", "delegate", i[F], "C2 photograph the plants", "--check", "Take the photos", "--ticket",
                   t2, by="agent:e2e")["id"]
    n.tick(F)
    n.tick(M)  # ORCH-2549: no card and no allow goes back for a standing allow; Management still hears it is there
    row = [m for m in n.thread(M, F) if m["id"] == mid2]
    check(row and _state(row[0]) in ("Delivered", "Allowed", f"Working in {F}", "Finished"),
          f"under a standing allow Management's new task still says: {row and _state(row[0])!r}")
    ft2 = _copy(n, mid2)
    check(sum(1 for x in n.tickets(F) for q in x.get("questions") or [] if q.get("kind") == "relay:allow") == cards,
          "after Always, a new task asked Fernscout's person again")
    check(n.ticket(F, ft2["id"])["status"] == "review", f"after Always, the new task was not worked: {ft2['status']}")
    check(ft2["title"] == "From Management: C2 photograph the plants", f"the new ticket's title: {ft2['title']!r}")
    n.tick(F)
    n.tick(M)
    for t, title in ((t1, "C1 count the plants"), (t2, "C2 photograph the plants")):
        check(any(h.startswith(f"Message from Fernscout: Finished: {title}") for h in _hist(n.ticket(M, t))),
              f"the result of '{title}' did not come back: {_hist(n.ticket(M, t))}")
    row = [m for m in n.thread(M, F) if m["id"] == mid2]
    check(row and _state(row[0]) == "Finished", f"Management's conversation does not say the new task is finished: {row}")

    # ORCH-5722: Fernscout's ticket waits for Personal's answer; the answer comes as a new request of its own and
    # Fernscout's person moves it onto the waiting ticket (Move in Chat): the next pass starts that ticket's helper
    wf = e.orchj(F, "ticket", "new", "C: which pot for the fern")
    e.orch(F, "relay", "send", i[P], "C5 which pot does the fern get?", "--ticket", wf["id"], by="agent:e2e")
    e.orch(F, "wait", wf["id"], "--on", "external:Personal's answer", by="agent:e2e")
    # Personal reads the question here and says No to it: the scenarios share these workspaces, and a message left
    # unread would become a new ticket at Personal in the middle of MSG-CHAT
    n.tick(P)
    _work_on_it(n, P, "No")
    before = {x["id"] for x in n.tickets(F)}
    ans = e.orchj(P, "relay", "send", i[F], "C5 the blue pot", "--no-ticket", by="agent:e2e")["id"]
    n.tick(F)
    made = [x for x in n.tickets(F) if x["id"] not in before]
    check(len(made) == 1 and made[0]["status"] == "waiting" and ans in ((made[0].get("ext") or {}).get("relay") or {}).get("messages", []),
          f"Personal's answer did not become one new request that waits for Fernscout's person: {[(x['title'], x['status']) for x in made]}")
    check(not any(ans in ln for ln in n.log(F, "answer")), "the request was worked before Fernscout's person said so")
    rc, out, err = e.person(F, "chat", "move", ans, wf["key"])
    check(f"{wf['key']} was waiting: its helper gets this next." in out, f"what the person is told after the move: {out[-300:]!r}")
    n.tick(F)
    got = [ln for ln in n.log(F, "prompt") if "C5 the blue pot" in ln]
    check(got, "the pass after the move did not start the waiting ticket's helper with the moved answer")
    took = [r for r in e.orchj(F, "relay", "pickups") if r["id"] == ans]
    check(len(took) == 1 and took[0]["ticket"] == wf["id"] and took[0].get("run"),
          f"the moved answer was not taken by a run of the waiting ticket: {took}")
    check(n.ticket(F, made[0]["id"])["status"] == "dropped", "the ticket made only for the moved answer is still open")
    return "not allowed: one line; one card (once / always / decline); Declined shown and handed back to the asking ticket's helper; after Always a new task runs and reports back alone; an answer moved onto the waiting ticket starts its helper"


@scenario("MSG-D", local_only=True)
def flow_d(e):
    """D. Phone (the relay's phone API; the app itself runs in the iOS Simulator job, W2WPhoneE2ETests): the person
    writes Management from the phone and gets the helper's answer; a topic from the phone becomes a ticket whose
    task Management hands to Fernscout; the person answers a question on the phone; the result of the handed-over
    task comes back and the ticket's result shows on the phone."""
    from scenarios_fanout import device, feed_texts
    from scenarios_phone_v3 import send

    n = net(e)
    i = n.ids
    dev = device(e, M, i[M], "Owner iPhone")  # since the cut-over (ORCH-2836) the phone reads the one feed
    ph = (dev.id, dev.token)

    def texts(tid=None):
        return [(x["ticket"], x["text"], x["update"]) for x in feed_texts(dev)
                if x["from"] == i[M] and (tid is None or x["ticket"] == tid)]

    check(send(e, ph, i[M], text="D1 are you there?", general=True).status == 201, "phone text to Management")
    n.tick(M)
    check(any(str(x[1]).startswith("Answer from Management") and "D1 are you there?" in x[1] for x in texts()),
          f"the phone did not get the helper's answer: {texts()[:6]}")

    before = {x["id"] for x in n.tickets(M)}
    check(send(e, ph, i[M], text="D2 please get the plant list from Fernscout").status == 201, "phone topic")
    n.tick(M)
    made = [x for x in n.tickets(M) if x["id"] not in before and not x.get("general")]
    check(len(made) == 1, f"the phone topic did not become one ticket: {[x['title'] for x in made]}")
    t = made[0]["id"]
    e.orch(M, "check", "add", t, "Send the person the plant list", by="agent:e2e")
    mid, ft = _hand_over(n, t, "D make the plant list", "List the plants")
    e.orch(M, "ask", t, "D3 send the list to the team too?", "--option", "Yes", "--option", "No", "--recommend", "Yes",
           "--phone", by="agent:e2e")
    req = _request_on(dev, t, "D3")
    a = _answer_on(dev, req, "Yes", i[M])
    check(a.status in (200, 201), f"the phone's answer: {a}")
    n.tick(F)  # Fernscout tells its result
    n.tick(M)  # the answer and the result arrive; Management's helper goes on
    mt = n.ticket(M, t)
    q = mt["questions"][0]
    check(q.get("answer") == "Yes" and q.get("via") == "phone", f"the phone's answer is not on the ticket: {q}")
    check(any(h.startswith("Message from Fernscout: Finished: D make the plant list") for h in _hist(mt)),
          f"the handed-over task's result did not come back: {_hist(mt)[-6:]}")
    check(mt["status"] == "review", f"Management's ticket is not in Review after the result: {mt['status']}")
    def told():
        n.tick(M)  # a pass after the finish tells the phone
        return any(k == "result" for _, _, k in texts(t))

    check(wait_for(told, 60, 2), f"the ticket's result did not reach the phone: {texts(t)[:8]}")
    return "phone text answered; phone topic -> ticket -> task for Fernscout -> result back -> result on the phone; question answered on the phone"


@scenario("MSG-E", local_only=True)
def flow_e(e):
    """E. People: two people in Fernscout, Lea with a phone and a tablet, Max with a phone. Lea may only write:
    her text starts no helper. Once she may start work, the waiting text is
    answered to the person (every device of the workspace, D3), with her question (ORCH-2551: the helper's one way to answer in Chat,
    orch chat reply); a question on a task from Management is refused from Lea (she may only write) and
    counts from Max (he may decide); the task then finishes and its result goes back to Management."""
    from scenarios_fanout import device, feed_texts
    from scenarios_phone_v3 import send

    n = net(e)
    i = n.ids
    devs = {k: device(e, F, i[F], k) for k in ("Lea phone", "Max phone", "Lea tablet")}
    lea, mx, tab = ((devs[k].id, devs[k].token) for k in ("Lea phone", "Max phone", "Lea tablet"))
    e.person(F, "people", "on", "--name", "Sev")
    e.person(F, "people", "add", "Lea")
    e.person(F, "people", "add", "Max", "--rights", "write,decide")
    e.person(F, "people", "tie", lea[0], "Lea")
    e.person(F, "people", "tie", mx[0], "Max")
    e.person(F, "people", "tie", tab[0], "Lea")
    people = {p["name"]: p["id"] for p in json.loads((e.ws(F) / ".orch/local/people.json").read_text())["people"]}

    def texts(ph):
        return [x["text"] for x in feed_texts(next(d for d in devs.values() if d.id == ph[0]))]

    check(send(e, lea, i[F], text="E1 Lea here: how many plants are checked?", general=True).status == 201, "Lea's text")
    n.tick(F)
    check(not any("E1 Lea here" in ln for ln in n.log(F, "prompt")), "Lea may only write, but a helper started")
    e.person(F, "people", "rights", "Lea", "write,start")
    n.tick(F)
    check(any(x.startswith("Answer from Fernscout") and "E1 Lea here" in x for x in texts(lea)),
          f"Lea did not get the answer on her phone: {texts(lea)[:5]}")
    # D3 (message-standard.md §12.1): the answer goes once, to the person: every device of the workspace has it
    # ORCH-2551: the helper answered with the one line its prompt names, and orch sent it to Lea alone; her
    # other device gets the answer with the question it answers
    said = [ln for ln in n.log(F, "prompt") if "E1 Lea here" in ln]
    check(said and all("To answer in Chat: orch chat reply" in ln and "orch relay send ph_" not in ln for ln in said),
          f"the helper's prompt does not name the one way to answer in Chat: {said[-1][-400:] if said else said}")
    check(any(x.startswith('You asked: "E1 Lea here') and "Answer from Fernscout" in x for x in texts(tab)),
          f"Lea's tablet did not get the answer with her question: {texts(tab)[:5]}")

    e.person(F, "people", "rights", "Lea", "write")
    t = e.orchj(M, "ticket", "new", "E: plant report")["id"]
    mid, ft = _hand_over(n, t, "E write the plant report", "Write it")
    fid = ft["id"]
    e.orch(F, "ticket", "status", fid, "active", by="agent:e2e")  # the helper has a question after all
    e.orch(F, "ask", fid, "E2 include the sick plants?", "--option", "Yes", "--option", "No", "--recommend", "Yes",
           "--phone", by="agent:e2e")

    lea_d, mx_d = devs["Lea phone"], devs["Max phone"]
    a = _answer_on(lea_d, _request_on(lea_d, fid, "E2"), "No", i[F])
    n.tick(F)
    q = [x for x in n.ticket(F, fid)["questions"] if x["text"].startswith("E2")][0]
    check(q.get("answer") is None, f"Lea may only write, but her answer was taken ({a}): {q}")
    a = _answer_on(mx_d, _request_on(mx_d, fid, "E2"), "Yes", i[F])
    check(a.status in (200, 201), f"Max's answer: {a}")
    n.tick(F)
    q = [x for x in n.ticket(F, fid)["questions"] if x["text"].startswith("E2")][0]
    check((q.get("answer"), q.get("answered_by"), q.get("via")) == ("Yes", "human:" + people["Max"], "phone"),
          f"Max's answer did not count as Max's: {q}")
    e.orch(F, "ticket", "status", fid, "review", by="agent:e2e")  # the helper finishes with the answer
    n.tick(F)
    n.tick(M)
    check(any(h.startswith("Message from Fernscout: Finished: E write the plant report") for h in _hist(n.ticket(M, t))),
          f"the result did not go back to Management: {_hist(n.ticket(M, t))[-5:]}")
    return "Lea's text answered to the person (all devices, D3), with the question; her answer refused, Max's counts; the result went back to Management"


@scenario("MSG-F", local_only=True)
def flow_f(e):
    """F. Failure, nothing lost: Fernscout offline (messages wait and arrive in order, Management sees Sent, then
    where they went); the relay down (Not sent yet, in the outbox, goes out by itself, once); Fernscout's helper
    dead (its person is told, Management hears Not started, and the result still comes after a new start)."""
    import subprocess

    from scenarios_v2 import _restart_relay

    n = net(e)
    i = n.ids
    notes = ""
    t = e.orchj(M, "ticket", "new", "F: things that go wrong")["id"]

    # 1. Fernscout offline: nothing pulls there
    ids = [e.orchj(M, "relay", "send", i[F], f"F1 offline message {k}", "--ticket", t, by="agent:e2e")["id"] for k in (1, 2, 3)]
    n.tick(M)
    rows = {m["id"]: _state(m) for m in n.thread(M, F)}
    check(all(rows.get(x) == "Sent" for x in ids), f"while Fernscout is offline its messages do not say Sent: {[rows.get(x) for x in ids]}")
    n.tick(F)
    got = [m.get("text") for m in n.thread(F, M) if str(m.get("text", "")).startswith("F1 offline message")]
    check(got == [f"F1 offline message {k}" for k in (1, 2, 3)], f"after Fernscout came back: {got}")
    n.tick(M)
    rows = {m["id"]: _went(m) for m in n.thread(M, F)}
    check(all(str(rows.get(x)).startswith(PASSED_ON) for x in ids), f"Management does not see where they went: {[rows.get(x) for x in ids]}")

    # 2. the relay is down
    binary, env = _restart_relay(e)
    e.rel.proc.terminate()
    e.rel.proc.wait(timeout=15)
    try:
        rc, out, err = e.orch(M, "relay", "send", i[F], "F2 sent while the relay is down", "--ticket", t, by="agent:e2e", ok=False)
        check(rc == 0 and out.startswith("Not sent yet - the relay can't be reached."), f"what Management is told: {rc} {out[:160]!r} {err[:160]!r}")
        down = [m for m in n.thread(M, F) if m.get("text") == "F2 sent while the relay is down"]
        check(down and _state(down[0]) == "Not sent yet", f"the conversation does not say Not sent yet: {down}")
        def waits():
            return [m for m in e.orchj(M, "relay", "outbox")["waiting"] if m["to"] == i[F] and m["type"] == "text"]

        check(len(waits()) == 1, f"the message is not in the outbox: {waits()}")
        rc, out, err = e.sh(["orch", "automation", "run", "--once"], cwd=e.ws(M), timeout=180)
        check(rc == 0, f"Management's automation pass fails while the relay is down: {(err or out)[-200:]}")
        check(len(waits()) == 1, f"the message left the outbox while the relay was down: {waits()}")
    finally:
        log = open(e.tmp / "relay-w2w.log", "w")
        e.rel.proc = subprocess.Popen([binary], env=env, stdout=log, stderr=log, cwd=e.tmp)
        e.pids.append(e.rel.proc.pid)
    check(lib.wait_http(e.rel.url + "/health", 30), "the relay did not come back")
    n.tick(M)
    check(not waits(), "the message did not go out by itself when the relay was back")
    n.tick(F)
    got = [m for m in n.thread(F, M) if m.get("text") == "F2 sent while the relay is down"]
    check(len(got) == 1, f"the message arrived {len(got)} times")

    # 3. Fernscout's helper is dead
    die = e.tmp / "w2w-helper-dead"
    die.write_text("x")
    t3 = e.orchj(M, "ticket", "new", "F: a task while the helper is dead")["id"]
    mid = e.orchj(M, "relay", "delegate", i[F], "F3 repot the fern", "--check", "Repot it", "--ticket", t3, by="agent:e2e")["id"]
    try:
        for step in range(3):  # pull (card), the person allows, the helper cannot start, Fernscout tells
            rc, out, err = e.sh(["orch", "automation", "run", "--once"], cwd=e.ws(F), env={"W2W_AGENT_DIE": str(die)}, timeout=180)
            check(rc == 0, f"Fernscout's pass with a dead helper: {(err or out)[-200:]}")
            wait_for(lambda: not list((e.ws(F) / ".orch/run/tickets").glob("*.json")), 60, 0.3)
            if step == 0:
                _allow(n, "Do it")
        ft = _copy(n, mid)
        check(ft["status"] == "waiting" and (ft.get("waiting_on") or {}).get("start") is True,
              f"Fernscout's ticket does not say its helper could not start: {ft['status']} {ft.get('waiting_on')}")
        needs = e.orch(F, "needs", ok=False)[1]
        check("Helper could not start: From Management: F3 repot the fern" in needs, f"Fernscout's person is not told: {needs[-400:]}")
        check("Told Management: the helper could not start" in _hist(ft), f"Fernscout did not tell Management: {_hist(ft)[-4:]}")
        n.tick(M)
        check(any(h.startswith("Message from Fernscout: Not started: F3 repot the fern") for h in _hist(n.ticket(M, t3))),
              f"Management's ticket does not say the task was not started: {_hist(n.ticket(M, t3))}")
        row = [m for m in n.thread(M, F) if m["id"] == mid]
        check(row and _state(row[0]) == "Not started", f"Management's conversation does not say Not started: {row}")
        check(any(ln.startswith("continue: ") and "failure: Not started: F3" in ln for ln in n.log(M)),
              "Management's helper was not started with the news (the task is handed back to it)")
    finally:
        die.unlink(missing_ok=True)
    # the person starts it again: the result still comes
    e.person(F, "run", "start", ft["id"])
    wait_for(lambda: not list((e.ws(F) / ".orch/run/tickets").glob("*.json")), 60, 0.3)
    check(n.ticket(F, ft["id"])["status"] == "review", f"after a new start the task was not worked: {n.ticket(F, ft['id'])['status']}")
    n.tick(F)
    n.tick(M)
    check(any(h.startswith("Message from Fernscout: Finished: F3 repot the fern") for h in _hist(n.ticket(M, t3))),
          f"the result did not come after the new start: {_hist(n.ticket(M, t3))[-4:]}")
    row = [m for m in n.thread(M, F) if m["id"] == mid]
    check(row and _state(row[0]) == "Finished", f"Management's conversation does not say Finished after the new start: {row}")
    # 4. no phone is paired with Personal: a message "to the phones" reaches nobody
    # (ORCH-2550: it was told "Message sent to the phones.")
    line = "No phone is paired with this workspace, so no phone got this {}. To pair one: ask your admin"
    rc, out, err = e.orch(P, "relay", "send", "phones", "F4 hello phone", by="agent:e2e", ok=False)
    check(rc == 0 and out.startswith(line.format("message")) and "Message sent to the phones." not in out,
          f"with no paired phone, Personal is not told that no phone got its message: {rc} {out[:200]!r} {err[:200]!r}")
    tp = e.orchj(P, "ticket", "new", "F: a question with no phone")["id"]
    rc, out, err = e.orch(P, "ask", tp, "F4 go on?", "--option", "Yes", "--option", "No", "--recommend", "Yes", "--phone",
                          by="agent:e2e", ok=False)
    check(rc == 0 and line.format("question") in out, f"ask --phone with no paired phone: {rc} {out[:300]!r} {err[:200]!r}")
    return "offline: waits, in order; relay down: Not sent yet, then once; dead helper: person told, Management hears Not started, result after a new start; no phone paired: said in one line" + notes


@scenario("MSG-G", local_only=True)
def flow_g(e):
    """G. Visible: after a text, its answer, a file, a hand-over and its result, the conversation in Chat (what
    the dashboard's Chat and Relay tab read) lists each one on both sides, oldest first and newest at the bottom,
    each saying what happened to it; the Relay tab's recent messages say the same."""
    n = net(e)
    i = n.ids
    notes = ""
    t = e.orchj(M, "ticket", "new", "G: everything in one conversation")["id"]
    e.orch(M, "check", "add", t, "Read the result", by="agent:e2e")
    m1 = e.orchj(M, "relay", "send", i[F], "G1 the first message", "--ticket", t, by="agent:e2e")["id"]
    n.tick(F)
    if any(q.get("kind") == "relay:request" and q.get("answer") is None for x in n.tickets(F) if x["status"] == "waiting"
           for q in x.get("questions") or []):  # run on its own: no earlier flow said Always start theirs (ORCH-5760)
        _work_on_it(n, F)
        n.tick(F)
    n.tick(M)
    f = e.ws(M) / "g-list.md"
    f.write_text("# List\n\n- fern\n- moss\n")
    m2 = e.orchj(M, "relay", "send", i[F], "G2 the list", "--file", str(f), "--ticket", t, by="agent:e2e")["id"]
    n.tick(F)
    n.tick(M)
    # ORCH-6254: question, answer, file, answer, and no person said a word: the second answer waits for them
    held = [q for q in n.ticket(M, t).get("questions") or [] if q.get("kind") == "relay:loop" and q.get("answer") is None]
    check(len(held) == 1 and held[0]["options"] == ["Go on", "Stop here"], f"the talk does not wait for Management's person: {held}")
    rc, _, err = e.orch(M, "relay", "send", i[F], "G2b one more", "--ticket", t, by="agent:e2e", ok=False)
    check(rc != 0 and "waits for your person" in err, f"a helper went on past the card: {rc} {err[-200:]}")
    e.person(M, "answer", t, held[0]["id"], "Go on")
    n.tick(M)
    m3, ft = _hand_over(n, t, "G3 sort the list", "Sort it")
    n.tick(F)
    n.tick(M)
    n.tick(F)

    def rows(ws, peer):
        return [m for m in n.thread(ws, peer) if m["id"] in want or "G1 the first" in str(m.get("text")) or "G2 the list" in str(m.get("text"))]

    want = {m1, m2, m3}
    mth, fth = n.thread(M, F), n.thread(F, M)
    for name, th in (("Management", mth), ("Fernscout", fth)):
        ids = [m["id"] for m in th]
        check(want <= set(ids), f"{name}'s conversation lacks {sorted(want - set(ids))}")
        pos = [ids.index(x) for x in (m1, m2, m3)]
        check(pos == sorted(pos), f"{name}'s conversation is not oldest first, newest at the bottom: {pos}")
        ans = [k for k, m in enumerate(th) if str(m.get("text", "")).startswith("Answer from Fernscout") and "G1 the first" in m["text"]]
        check(len(ans) == 1 and ids.index(m1) < ans[0] < ids.index(m3), f"{name}: the answer is not between its message and the later ones: {ans}")
        stamps = [m.get("at") for m in th]  # when it was sent here or arrived here: the order a person reads
        bad = [(th[k - 1].get("at"), th[k - 1].get("shown_at"), str(th[k - 1].get("text"))[:30], th[k].get("at"),
                th[k].get("shown_at"), str(th[k].get("text") or th[k].get("task") or th[k].get("file"))[:40])
               for k in range(1, len(th)) if stamps[k] < stamps[k - 1]]
        check(not bad, f"{name}'s conversation is not in time order: {bad}")
    by = {m["id"]: m for m in mth}
    check(_went(by[m1]).startswith(PASSED_ON), f"G1 at Management: {by[m1]}")
    check(_went(by[m2]).startswith(PASSED_ON), f"G2 (file) at Management: {by[m2]}")
    g1 = [m["id"] for m in mth if str(m.get("text", "")).startswith("Answer from Fernscout") and "G1 the first" in m["text"]]
    check(_state(by[m1]) != "Answered" or by[m1].get("answer") in g1,
          f"G1 at Management says Answered but does not link the answer {g1}: {by[m1]}")
    check(_state(by[m3]) == "Finished", f"G3 (hand-over) at Management: {by[m3]}")
    back = [m for m in mth if (m.get("file") or {}).get("name") == "result.md" and m.get("at") >= by[m3]["at"]]
    check(back and _state(back[-1]).startswith("Picked up"), f"the result file is not in Management's conversation with where it went: {back}")
    fby = {m["id"]: m for m in fth}
    for mid, what in ((m1, "G1"), (m2, "G2 (file)")):
        st = fby[mid]
        check(_state(st).startswith("Picked up") and any(d.get("label") == "Helper" and str(d.get("value", "")).startswith("Run ")
                                                         for d in st.get("detail") or []) or _state(st).startswith("Picked up · Chat"),
              f"{what} at Fernscout does not say which ticket and helper run took it: {st}")
    # ORCH-2549: the result's own words are in both conversations, and Fernscout's says what became of the task
    for name, th in (("Management", mth), ("Fernscout", fth)):
        res = [k for k, m in enumerate(th) if str(m.get("text", "")).startswith("Finished: G3 sort the list")]
        check(len(res) == 1 and res[0] > [m["id"] for m in th].index(m3),
              f"{name}'s conversation does not show the result's text after the task: {res}")
    check(_state(fby[m3]) == "Finished" and "went back to Management" in str(fby[m3]["task"].get("note")),
          f"Fernscout's conversation does not say what became of the task it got: {fby[m3]}")
    return "text, answer, file, hand-over, result text and result file on both sides, in order, each with what happened to it" + notes


def _request_on(dev, tid: str, starts: str) -> dict:
    """The request item of a question (its text starts with `starts`) on ticket `tid` in a device's feed."""
    got: list = []

    def find():
        got[:] = [m for m in dev.feed() if m.get("kind") == "request" and str(m.get("summary", "")).startswith(starts)
                  and ((m.get("ticket") or {}).get("id") if isinstance(m.get("ticket"), dict) else m.get("ticket")) == tid]
        return bool(got)

    check(wait_for(find, 20, 0.5), f"the question {starts!r} is not in {dev.name}'s feed")
    return got[-1]


def _answer_on(dev, req: dict, label: str, ws_id: str):
    """The device answers with the option labelled `label`, with its own device key (§12.3)."""
    opt = next(o for o in req["request"]["options"] if o.get("label") == label)
    return dev.answer(req, opt["id"], label, ws_id)


def _phone_command(ph: tuple, to: str, sub: str, title: str, task: str, chat: str) -> dict:
    """One orch.msg/2 command as a phone sends it (message-standard.md 5.3: the hash binds the Allow)."""
    import hashlib
    import secrets

    cmd = {"target": to, "title": title, "task": task, "limits": {"money": False}}
    canon = json.dumps({"subtype": sub, "target": to, "chat": chat, **{k: cmd[k] for k in ("title", "task", "limits")}},
                       sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    cmd["params_sha256"] = hashlib.sha256(canon.encode()).hexdigest()
    return {"schema": "orch.msg/2", "id": "m_" + secrets.token_hex(8), "from": ph[0], "to": to, "chat": chat,
            "created_at": "2026-12-01T09:00:00Z", "kind": "command", "subtype": sub, "summary": f"Start: {title}"[:200],
            "command": cmd}


@scenario("MSG-H", local_only=True)
def flow_h(e):
    """H. The new message format to phones (ORCH-2622, message-standard.md): Personal's phone tells the relay it
    reads the new format and starts a ticket there with a command. Personal asks its person (Allow this phone);
    the card and its state are in the phone's list; Always on the phone gives the phone that right for this chat,
    the helper works the ticket and the phone hears started and finished. The next command runs with no question.
    Take back from the phone ends the Always, and the command after that asks again; No ends it.
    (Personal, not Fernscout: flow E turns Fernscout's people list on, which this phone is not part of.)"""
    import uuid

    from scenarios_fanout import device

    n = net(e)
    i = n.ids
    dev = device(e, P, i[P], "Personal iPhone")  # the one feed and device-key writes (§12, cut-over ORCH-2836)
    ph = (dev.id, dev.token)
    chat = "c_" + uuid.uuid4().hex[:16]
    feed = dev.feed

    def states(mid: str) -> list[str]:
        """The values the phone shows in turn: the relay settles first and the owner confirms the same value
        (§12.3), which shows once."""
        out: list[str] = []
        for m in feed():
            if m["kind"] == "state" and m["subtype"] == "item" and m["state"]["of"] == mid and out[-1:] != [m["state"]["value"]]:
                out.append(m["state"]["value"])
        return out

    def grants() -> list[dict]:
        """Every Always the workspace told this phone about (not the phone's own Take back request)."""
        return [m["state"]["grant"] for m in feed() if m["kind"] == "state" and m["subtype"] == "grant" and m["from"] == i[P]]

    def start(title: str) -> dict:
        cmd = _phone_command(ph, i[P], "start_ticket", title, f"Do this for the owner: {title}", chat)
        sent = None
        for _ in range(4):  # Personal tells the relay what it takes with its first pulls after the phone paired
            sent = dev.write(cmd)
            if sent.status != 422:
                break
            n.tick(P)
        check(sent.status == 201, f"the phone's command was not taken: {sent}")
        return cmd

    def decide(cmd: dict, choice: str) -> None:
        d = {"schema": "orch.msg/2", "id": "m_" + uuid.uuid4().hex[:16], "from": ph[0], "to": i[P], "chat": chat,
             "created_at": "2026-12-01T09:01:00Z", "kind": "message", "subtype": "decision", "reply_to": cmd["id"],
             "summary": "Decided on the phone",
             "decision": {"choice": choice, "params_sha256": cmd["command"]["params_sha256"], "client_id": str(uuid.uuid4())}}
        if choice == "always":  # the Always names its scope before the tap (§5.5), as the apps build it
            d["decision"]["grant"] = {"id": "g_" + uuid.uuid4().hex[:14], "sender": ph[0], "receiver": i[P],
                                      "action": cmd["subtype"], "scope": {"of": "chat", "chat": chat},
                                      "created_at": "2026-12-01T09:01:00Z", "created_by": "human:" + ph[0]}
        got = dev.write(d)
        check(got.status in (200, 201), f"the phone's decision ({choice}): {got}")

    def ticket_of(cmd: dict) -> dict | None:
        got = [t for t in n.tickets(P) if ((t.get("ext") or {}).get("relay") or {}).get("message") == cmd["id"]]
        return got[0] if got else None

    def card(cmd: dict) -> dict | None:
        """The ticket that asks the person about this command (it carries the allow question)."""
        got = [t for t in n.tickets(P) if ((t.get("ext") or {}).get("relay") or {}).get("allow_message") == cmd["id"]
               and any(q.get("kind") == "relay:allow" for q in t.get("questions") or [])]
        return got[0] if got else None

    # 1. the first command asks: nothing runs, the card is on Personal's dashboard and in the phone's list
    c1 = start("H1 water the ferns")
    n.tick(P)
    t1 = card(c1)
    check(t1 is not None and t1["status"] == "waiting", f"Personal did not ask its person: {[t['title'] for t in n.tickets(P)][-4:]}")
    q = t1["questions"][0]
    check(q["options"][1] == "Always allow tasks from this phone in this chat" and "wants to start a ticket here: H1 water the ferns" in q["text"],
          f"the card does not say Allow this phone with its scope: {q}")
    check(ticket_of(c1) is None, "the command became a ticket before the Allow")
    n.tick(P)  # the pass that tells the phones
    check(any(m["id"] == c1["id"] and m["kind"] == "command" for m in feed()), "the command's card is not in the phone's list")
    check(states(c1["id"]) == ["open"], f"the phone does not hear that the command waits: {states(c1['id'])}")

    # 2. Always on the phone: a grant for this phone, this action, this chat; the helper works; the phone hears it
    decide(c1, "always")
    n.tick(P)
    n.tick(P)
    made = ticket_of(c1)
    check(made is not None and made["id"] == t1["id"], f"the allowed command did not become the card's ticket: {made and made['title']}")
    check(made["questions"][0].get("via") == "phone", f"the Allow is not recorded as given on the phone: {made['questions'][0]}")

    def finished(cmd):
        """The helper's work on the command's ticket ends (the scripted helper finishes only tickets with a
        task, a command carries none: the helper's last step, Review, is done here), then the pass that tells."""
        def heard_start():
            n.tick(P)  # a pass tells the phones what the pass before did
            return "started" in states(cmd["id"])

        check(wait_for(heard_start, 60, 1), f"the phone did not hear that {cmd['command']['title']} started: "
              f"{states(cmd['id'])}; its ticket: {(ticket_of(cmd) or {}).get('status')}; "
              f"{[(t['title'], t['status']) for t in n.tickets(P)][-4:]}")
        e.orch(P, "ticket", "status", ticket_of(cmd)["id"], "review", by="agent:e2e")
        n.tick(P)
        return states(cmd["id"])[-1:] == ["finished"]

    check(finished(c1), f"the phone did not hear the end of H1: {states(c1['id'])}")
    got = states(c1["id"])
    check(got == ["open", "allowed", "started", "finished"], f"H1's states on the phone: {got}")
    live = [g for g in grants() if not g.get("taken_back_at")]
    check(len(live) == 1 and live[0]["sender"] == ph[0] and live[0]["action"] == "start_ticket"
          and live[0]["scope"] == {"of": "chat", "chat": chat}, f"the Always is not on the phone as a grant for this chat: {grants()}")

    # 3. the next command in this chat runs with no question
    c2 = start("H2 count the moss")
    n.tick(P)
    check(card(c2) is None, "the second command asked although the phone has an Always for this chat")
    n.tick(P)
    check(finished(c2), f"the phone did not hear the end of H2: {states(c2['id'])}")
    check("open" not in states(c2["id"]), f"H2 was shown as waiting: {states(c2['id'])}")

    # 4. Take back from the phone: Personal keeps the grant and ends it; the phone hears it
    back = dict(live[0], taken_back_at="2026-12-01T10:00:00Z", taken_back_by="human:someone else")
    tb = {"schema": "orch.msg/2", "id": "m_" + uuid.uuid4().hex[:16], "from": ph[0], "to": i[P], "chat": chat,
          "created_at": "2026-12-01T10:00:00Z", "kind": "state", "subtype": "grant",
          "state": {"grant": back, "at": "2026-12-01T10:00:00Z"}}
    got = dev.write(tb)
    check(got.status == 201, f"Take back from the phone: {got}")
    forged = dict(tb, id="m_" + uuid.uuid4().hex[:16], state={"grant": dict(back, id="g_" + "0" * 16), "at": "2026-12-01T10:00:00Z"})
    check(dev.write(forged).status == 403, "the relay took a Take back for an Always that is not there")
    n.tick(P)
    n.tick(P)
    ended = [g for g in grants() if g.get("taken_back_at")]
    check(len(ended) == 1 and ended[0]["id"] == live[0]["id"] and ended[0]["taken_back_by"] == live[0]["created_by"]
          and ended[0]["taken_back_by"].startswith("human:relay.rp_"),  # the relay says whose phone it is (ORCH-6954)
          f"the phone did not hear the Take back (by the phone's own person): {ended}; Personal's list: "
          f"{e.orch(P, 'relay', 'always', '--all')[1][-300:]}")
    rc, out, _ = e.orch(P, "relay", "always")
    check(live[0]["id"] not in out, f"Personal still lists the Always: {out[-300:]}")

    # 5. so the command after that asks again, and No on the phone ends it
    c3 = start("H3 prune the ivy")
    n.tick(P)
    t3 = card(c3)
    check(t3 is not None and t3["status"] == "waiting", "after Take back the next command did not ask again")
    decide(c3, "no")
    n.tick(P)
    n.tick(P)
    check(states(c3["id"])[-1:] == ["refused"], f"the phone did not hear Not allowed: {states(c3['id'])}")
    check(ticket_of(c3) is None and n.ticket(P, t3["id"])["status"] == "dropped", "the refused command still has a live ticket")
    return "phone command -> Allow this phone card -> Always on the phone -> worked, states on the phone; next one with no question; Take back from the phone; then asks again; No"


def _real(n: Net, ws: str) -> set[str]:
    """The ids of the tickets of `ws` a person sees (never the hidden Chat ticket)."""
    return {t["id"] for t in n.tickets(ws) if not t.get("general")}


def _request_cards(n: Net, ws: str) -> list[str]:
    return [t["title"] for t in n.tickets(ws) for q in t.get("questions") or []
            if q.get("kind") == "relay:request" and q.get("answer") is None]


def _picked(n: Net, ws: str) -> dict:
    p = n.e.ws(ws) / ".orch/run/relay/pickups.json"
    return json.loads(p.read_text()) if p.is_file() else {}


@scenario("MSG-CHAT", local_only=True)
def flow_chat(e):
    """ORCH-5124: a chat between two workspaces stays a chat (Personal and Fernscout).
    1. For everyone: the answer to a text sent for no ticket lands in the asking side's Chat, as the answer, and
       makes no new request ticket and no Work on it card there: a text Personal's person typed in Chat, and one
       its helper sent with `orch relay send --no-ticket`.
    2. A line a person types stays a chat line on the other side (no ticket, no
       card, no helper, Move under it), in both directions; and while one ticket there waits for an answer from
       that workspace, the typed line lands on that ticket and its helper gets it."""
    n = net(e)
    i = n.ids

    # 1a. Personal's person types in Chat; Fernscout's helper answers that line (its reply link)
    before = _real(n, P)
    q1 = e.orchj(P, "chat", "send", i[F], "CHAT1 The plant scan shows no ferns since Monday.", by="human:e2e")
    check(q1.get("state") == "delivered" and q1.get("relay_id"), f"the typed text did not go out: {q1}")
    n.tick(F)
    check(not _request_cards(n, F), f"the typed question is a request at Fernscout: {_request_cards(n, F)}")
    e.orchj(F, "relay", "send", i[P], "Answer from Fernscout: CHAT1 the scanner was off.", "--reply-to", q1["relay_id"],
            "--no-ticket", by="agent:e2e")
    n.tick(P)
    th = n.thread(P, F)
    back = [m for m in th if m.get("reply_to") == q1["relay_id"] and "CHAT1" in str(m.get("text"))]
    check(len(back) == 1 and str(back[0]["text"]).startswith("Answer from Fernscout"),
          f"the answer is not in Personal's conversation as the answer: {[(m.get('reply_to'), m.get('text')) for m in th]}")
    check(_real(n, P) == before, f"the answer made a ticket at Personal: {[t['title'] for t in n.tickets(P)]}")
    check(not _request_cards(n, P), f"the answer made a New request card at Personal: {_request_cards(n, P)}")
    check(back[0]["id"] not in _picked(n, P), "the answer to what the person typed was given to a helper")
    check((back[0].get("sorted") or {}).get("where") == {"kind": "chat"},
          f"the answer has no Move line in Personal's conversation: {back[0].get('sorted')}")

    # 1b. the same from `orch relay send` with no ticket (a helper asked): the answer goes to the Chat helper
    q2 = e.orchj(P, "relay", "send", i[F], "CHAT2 The moss count is 14 this week.", "--no-ticket", by="agent:e2e")["id"]
    n.tick(F)
    _work_on_it(n, F)
    n.tick(F)
    n.tick(P)
    th = n.thread(P, F)
    back = [m for m in th if m.get("reply_to") == q2 and "CHAT2" in str(m.get("text"))]
    check(len(back) == 1, f"the answer to the helper's text is not in Personal's conversation: {[m.get('text') for m in th]}")
    check(_real(n, P) == before and not _request_cards(n, P),
          f"the answer to a text sent with --no-ticket made a ticket or a card at Personal: {_request_cards(n, P)}")
    rec = _picked(n, P).get(back[0]["id"]) or {}
    check(rec.get("general") is True, f"the answer to the helper's text was not picked up in Chat: {rec}")

    # 2. typed lines
    try:
        at_f, runs_f = _real(n, F), len(n.log(F, "prompt"))
        l3 = e.orchj(P, "chat", "send", i[F], "CHAT3 The moss photos are in the shared folder now.", by="human:e2e")
        n.tick(F)
        row = [m for m in n.thread(F, P) if m["id"] == l3["relay_id"]]
        check(len(row) == 1 and "CHAT3" in row[0]["text"], f"the typed line is not in Fernscout's conversation: {row}")
        check(_real(n, F) == at_f and not _request_cards(n, F),
              f"a typed line made a ticket or a card at Fernscout: {_request_cards(n, F)}")
        check(l3["relay_id"] not in _picked(n, F) and len(n.log(F, "prompt")) == runs_f,
              "a typed line started a helper at Fernscout")
        check((row[0].get("sorted") or {}).get("where") == {"kind": "chat"}, f"the chat line has no Move: {row[0].get('sorted')}")

        # the reply Fernscout's person types (no reply link) is a chat line at Personal
        at_p, runs_p = _real(n, P), len(n.log(P, "prompt"))
        l4 = e.orchj(F, "chat", "send", i[P], "CHAT4 Got them, they look good.", by="human:e2e")
        n.tick(P)
        row = [m for m in n.thread(P, F) if m["id"] == l4["relay_id"]]
        check(len(row) == 1 and "CHAT4" in row[0]["text"], f"the typed reply is not in Personal's conversation: {row}")
        check(_real(n, P) == at_p and not _request_cards(n, P) and len(n.log(P, "prompt")) == runs_p,
              f"a typed reply made a ticket, a card or a helper run at Personal: {_request_cards(n, P)}")
        mine = [m for m in n.thread(F, P) if m.get("relay_id") == l4["relay_id"] or m["id"] == l4["id"]]
        check(mine and mine[0].get("state") == "delivered", f"Fernscout does not see its line as delivered: {mine}")

        # Move: Personal's person makes a ticket of the chat line when it is work
        moved = e.orchj(P, "chat", "move", l4["relay_id"], "new", "--title", "CHAT4 look at the photos", by="human:e2e")
        check(moved.get("changed") and moved["to"]["kind"] == "ticket", f"Move made no ticket of the chat line: {moved}")
        check(not _request_cards(n, P), "the ticket the person made by Move asks Work on it")

        # the ticket that waits takes the typed answer: Fernscout's helper asks from a ticket, Personal's person
        # answers by typing in Chat
        # Fernscout's person closes the request its helper answered: an open ticket whose last text to
        # Personal asks for something would wait for an answer too, and two waiting tickets are a guess
        for t in n.tickets(F):
            if t["title"].startswith(("From Personal: CHAT1", "From Personal: CHAT2")) and t["status"] not in ("done", "dropped"):
                e.person(F, "ticket", "status", t["id"], "done")
        f2 = e.orchj(F, "ticket", "new", "CHAT: which plants to scan first")["id"]
        e.orchj(F, "relay", "send", i[P], "CHAT5 Which plants do you want scanned first?", "--ticket", f2, by="agent:e2e")
        n.tick(P)  # a helper's text for no ticket of Personal: a request there, as before
        check(len(_request_cards(n, P)) == 1, f"a helper's text is no request any more: {_request_cards(n, P)}")
        at_f = _real(n, F)
        l6 = e.orchj(P, "chat", "send", i[F], "CHAT6 The ferns first.", by="human:e2e")
        n.tick(F)
        check(any("CHAT6 The ferns first." in h for h in _hist(n.ticket(F, f2))),
              f"the typed answer did not reach the ticket that waits ({f2}): {_hist(n.ticket(F, f2))[-3:]}")
        check(_real(n, F) == at_f and not _request_cards(n, F),
              f"the typed answer made a ticket or a card at Fernscout: {_request_cards(n, F)}")
        check(any(f2 in ln and "CHAT6" in ln for ln in n.log(F, "prompt")), f"the helper of {f2} did not get the typed answer")
        rec = _picked(n, F).get(l6["relay_id"]) or {}
        check(rec.get("ticket") == f2 and rec.get("rule") == "waiting", f"where the typed answer went: {rec}")
    finally:
        # Personal's person says No to the one request that is left, so no card waits for a later flow
        for t in n.tickets(P):
            for q in t.get("questions") or []:
                if q.get("kind") == "relay:request" and q.get("answer") is None:
                    e.person(P, "answer", t["id"], q["id"], "No, just answer them", ok=False)
        n.tick(P)
    return ("the answer to a text with no ticket (typed in Chat, and relay send --no-ticket) is in Chat with no ticket "
            "and no card; a typed line stays a chat line both ways, Move makes a ticket, and the "
            "typed answer reaches the one ticket that waits")


@scenario("MSG-CHAT-UI", local_only=True)
def flow_chat_ui(e):
    """ORCH-5124, the click-through: two people talk in the Chat of two real dashboards (Personal and Fernscout)
    over the local relay. Personal's person types a line, Fernscout's person reads it and types back, Personal
    answers. Both conversations show the three lines and nothing else: no ticket,
    no New request card on Home, no helper run; then Fernscout's person presses Move > New ticket under the first
    line and it becomes a ticket with no card. Pictures at 1280, 1920 and 390 go to $E2E_SHOTS (after-*.png). Needs node
    and Playwright."""
    import os

    from scenarios_look import browser_half, find_node, find_pw_dir

    if not find_pw_dir() or not find_node(e.path):
        raise lib.Skip("node + playwright not available (set PW_DIR to a node_modules folder)")
    n = net(e)
    i = n.ids
    shots, mode = os.environ.get("E2E_SHOTS", ""), "after"
    if shots:
        Path(shots).mkdir(parents=True, exist_ok=True)
    lines = ["UI1 Is the plant scan ready by Friday?", "UI2 Yes, Friday at noon.", "UI3 Good, I will tell the garden team."]
    urls: dict[str, str] = {}

    def visit(ws: str, peer: str, action: str, text: str, name: str = "") -> dict:
        launch = next((x["url"] for x in e.orchj(ws, "start", "--print-launch-url").get("launch") or []
                       if x.get("addon") == "dashboard"), "")
        check("#launch=" in launch, f"{ws}: no sign-in link for the dashboard")
        got = browser_half(e, "dash_chat_lines.cjs", urls[ws], launch, i[peer], action, text, shots,
                           f"{mode}-{name}" if name else "")
        check(not got["errors"] and got["noOverflow"], f"{ws} dashboard: errors or a cut-off layout: {got['errors']}")
        return got

    try:
        for ws in (P, F):
            rc, out, err = e.addon_add(ws, "dashboard")
            check(rc == 0, f"{ws}: addon add dashboard: {(err or out)[-300:]}")
            e.orch(ws, "start", "--no-open")
            e.sh(["orch", "automation", "stop"], cwd=e.ws(ws))  # every pass stays a step of the scenario
            urls[ws] = next((a["url"] for r in e.orchj(ws, "status") for a in r["addons"] if a["addon"] == "dashboard"), "")
            check(urls[ws], f"{ws}: the dashboard did not start")
        at = {ws: _real(n, ws) for ws in (P, F)}
        runs = {ws: len(n.log(ws, "prompt")) for ws in (P, F)}
        visit(P, F, "send", lines[0])
        n.tick(F)
        got = visit(F, P, "look", lines[0])
        visit(F, P, "send", lines[1])
        n.tick(P)
        visit(P, F, "look", lines[1])
        visit(P, F, "send", lines[2])
        n.tick(F)
        a, b = visit(P, F, "look", lines[2], "a"), visit(F, P, "look", lines[2], "b")
        for who, seen in (("Personal", a), ("Fernscout", b)):
            said = [ln["text"] for ln in seen["lines"] if ln["text"] in lines]
            check(said == lines, f"{who}'s conversation is not the three lines in order: {[ln['text'] for ln in seen['lines']]}")
        made = {ws: sorted(t["title"] for t in n.tickets(ws) if t["id"] in _real(n, ws) - at[ws]) for ws in (P, F)}
        check(not made[P] and not made[F], f"typed lines made tickets: {made}")
        check(not _request_cards(n, P) and not _request_cards(n, F), "typed lines made a New request card")
        ran = {ws: [ln[-600:] for ln in n.log(ws, "prompt")[runs[ws]:]] for ws in (P, F)}
        check(not ran[P] and not ran[F], f"a typed line started a helper: {ran}")  # the end says what it was for
        check("New request" not in a["home"] and "New request" not in b["home"], "Home shows a New request card")
        theirs = [ln for ln in b["lines"] if ln["text"] in (lines[0], lines[2])]
        check(all("Chat" in ln["sorted"] and "Move" in ln["sorted"] for ln in theirs),
              f"Fernscout's conversation does not offer Move under Personal's lines: {theirs}")
        check(not any("Not picked up" in ln["state"] for ln in a["lines"] + b["lines"]), "a chat line says Not picked up yet")
        moved = visit(F, P, "move", lines[0], "b-moved")
        new = [t for t in n.tickets(F) if t["id"] in _real(n, F) - at[F]]
        check(len(new) == 1 and "UI1" in new[0]["title"] and not _request_cards(n, F),
              f"Move > New ticket did not make one ticket with no card: {[t['title'] for t in new]}")
        check(any(ln["text"] == lines[0] and "Added to" in ln["sorted"] for ln in moved["lines"]),
              "the moved line does not say where it went")
        return (f"two dashboards: three typed lines both ways, no ticket, no card, no helper; Move made {new[0].get('key') or 'a ticket'} "
                f"({len(a['shots']) + len(b['shots']) + len(moved['shots'])} pictures)")
    finally:
        for ws in (P, F):
            e.sh(["orch", "stop", "--all"], cwd=e.ws(ws))
            for t in n.tickets(ws):  # no card waits for a later flow
                for q in t.get("questions") or []:
                    if q.get("kind") == "relay:request" and q.get("answer") is None:
                        e.person(ws, "answer", t["id"], q["id"], "No, just answer them", ok=False)


@scenario("MSG-SIM", local_only=True)
def sim(e):
    """The harness of the phone run in the iOS Simulator (W2WPhoneE2ETests, the w2w-phone workflow; never a
    pass/fail test and only by name). The three workspaces on the local relay plus an invitation for a phone
    paired with Management, then host steps from the control folder until ctl/stop (scenarios_sim.serve).
    Host steps see: e, S, n (the Net), ids, M, F, P, tick(ws), hand_over(ticket, title, *checks), info."""
    import os

    from scenarios_sim import serve

    ctl = Path(os.environ.get("E2E_SIM_CTL") or e.tmp / "ctl")
    ctl.mkdir(parents=True, exist_ok=True)
    n = net(e)
    r = add_phone(e.rel.admin, "Simulator phone", [n.ids[M]])
    check(r.status == 201, f"add phone: {r}")
    info = {"link": r.json()["link"], "relay": e.rel.url, "ws": n.ids[M], "ids": n.ids, "tmp": str(e.tmp),
            "pid": os.getpid()}
    (ctl / "info.json").write_text(json.dumps(info))

    def diag(ws: str = M) -> str:
        """What a failed step of the walk needs to be understood from its message alone: the workspace's
        tickets, its contacts (accepted or not), what its last pull said and the newest messages at the relay."""
        d: dict = {"tickets": [(t["id"], t.get("title"), t.get("status"), bool(t.get("general"))) for t in n.tickets(ws)]}
        for key, args in (("inbox", ("relay", "inbox")), ("contacts", ("relay", "contacts", "list", "--json"))):
            try:
                rc, out, err = e.orch(ws, *args)
                d[key] = (out + err)[-900:]
            except Exception as x:  # noqa: BLE001 - a diagnosis never fails the step that asks for it
                d[key] = f"failed: {x}"
        try:
            items = e.rel.admin.call("GET", "/admin/api/messages").json()
            items = items.get("items", items) if isinstance(items, dict) else items
            d["relay"] = [{k: m.get(k) for k in ("id", "from", "to", "type", "ticket", "state", "status") if m.get(k)}
                          | {"text": str((m.get("body") or {}).get("text"))[:60]} for m in (list(items)[:6] + list(items)[6:][-6:])]
        except Exception as x:  # noqa: BLE001
            d["relay"] = f"failed: {x}"
        return json.dumps(d)[:4000]

    scope = {"e": e, "S": {}, "n": n, "ids": n.ids, "M": M, "F": F, "P": P, "info": info, "tick": n.tick, "json": json,
             "diag": diag,
             "hand_over": lambda ticket, title, *checks: _hand_over(n, ticket, title, *checks)}
    return serve(ctl, scope)


@scenario("MSG-MOVE", local_only=True)
def flow_move(e):
    """ORCH-5541: Management's person moves Fernscout's message to the right ticket, then to a wrong newer one,
    then back. The helper of the right ticket gets it, the wrong one's never does, and Fernscout's next message
    about the same ticket of theirs lands on the right ticket by itself."""
    import time

    n = net(e)
    i = n.ids
    right = e.orchj(M, "ticket", "new", "MOVE: the right ticket")["id"]
    time.sleep(1.1)  # tickets carry whole seconds: the wrong one is the newer one
    wrong = e.orchj(M, "ticket", "new", "MOVE: the wrong ticket")["id"]
    theirs = e.orchj(F, "ticket", "new", "MOVE: Fernscout's own ticket")["id"]
    mid = e.orchj(F, "relay", "send", i[M], "MOVE1 The scan is ready.", "--ticket", theirs, by="agent:e2e")["id"]
    e.orch(M, "relay", "inbox")
    for to in (right, wrong, right):
        got = e.orchj(M, "relay", "move", mid, "--ticket", to, by="human:e2e")
        check(got["moved"] is True and got["ticket"] == to, f"the move to {to} did not happen: {got}")
    check(e.orchj(M, "relay", "move", mid, "--ticket", right, by="human:e2e")["moved"] is False,
          "a move to where the message is says it moved")

    def place(m: str) -> dict:
        return next((r for r in e.orchj(M, "relay", "pickups") if r["id"] == m), {})

    check(place(mid).get("ticket") == right, f"after right, wrong, right the message is on {place(mid)}")
    n.tick(M)
    took = [ln for ln in n.log(M, "prompt") if mid in ln]
    check(took and all(right in ln and wrong not in ln for ln in took), f"which helper got {mid}: {[t[:200] for t in took]}")
    nxt = e.orchj(F, "relay", "send", i[M], "MOVE2 One more scan.", "--ticket", theirs, by="agent:e2e")["id"]
    n.tick(M)
    check(place(nxt).get("ticket") == right, f"Fernscout's next message landed on {place(nxt)}, not on {right}")
    check(not any("MOVE2" in h for h in _hist(n.ticket(M, wrong))), "the wrong ticket got the next message")
    return "right, wrong, right: the right ticket's helper got it, and the next message lands there by itself"


@scenario("MSG-WEB-APP", local_only=True)
def flow_web_app(e):
    """ORCH-5464: the relay admin turns the Web app on for Management; Management turns it off for itself and on
    again. What the real relay answers is read as off, with the address, both in the answer and in whoami."""
    n = net(e)
    code = ("import json, sys; from pathlib import Path; from orch import relay; r = Path(sys.argv[1]); "
            "a = relay.web_app_off(r, sys.argv[2] == 'off') if sys.argv[2] != 'look' else None; "
            "relay.whoami(r); print(json.dumps([a, relay.web_app_state(r)]))")

    def ask(what: str) -> list:
        rc, out, err = e.sh([lib.tool_python(e.bin), "-c", code, str(e.ws(M)), what], cwd=e.ws(M))
        check(rc == 0, f"web app {what}: {(err or out)[-300:]}")
        return json.loads(out)

    path = f"/admin/api/workspaces/{n.ids[M]}/web-app"
    try:
        r = e.rel.admin.call("PUT", path, {"on": True})
        check(r.status == 200, f"the admin's switch: {r}")
        state = ask("look")[1]
        check(state["on"] and not state["off_here"] and state["url"] == e.rel.url + "/app", f"turned on: {state}")
        for what, off in (("off", True), ("on", False)):
            answer, state = ask(what)
            check(answer == state and state["on"] and state["off_here"] is off and state["url"] == e.rel.url + "/app",
                  f"after {what}: the answer {answer}, whoami {state}")
    finally:
        e.rel.admin.call("PUT", path, {"on": False})
    return "the relay's own answer: on with its address, off for this workspace, on again"
