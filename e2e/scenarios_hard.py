"""Real-life trouble on the phone side, with a real workspace, a real relay and scripted phones that send as the iPhone
app does. The rule each scenario checks: nothing lost, nothing twice, the person sees the truth.

MSG-CLOCK  a clock is wrong: the phone an hour ahead or behind, the workspace's computer an hour behind for one pass
MSG-NIGHT  the workspace's computer sleeps for a night while 25 texts come in; then the phone and the computer answer the
           same question at the same second

A break found on 25 Dec 2026 is named in the result line with its ticket (scenarios_w2w.known) and does not turn the
run red; when it is fixed the line says "now works" and the marker goes. The bad-line half of this set runs in a
browser: relay/tests/browser-page/badline.mjs."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from lib import check
from scenarios_fanout import Device, Fan, accept_device, fan_scenario, fold
from scenarios_w2w import known

HOUR = 3600
TICKET, TIE_TICKET = "ORCH-5840", "ORCH-5371"


def _tickets(f: Fan, ws: str, words: str) -> list[str]:
    return [t["id"] for t in f.n.tickets(ws) if words in json.dumps(t, ensure_ascii=False)]


def _phone(e, f: Fan, ws: str, name: str) -> Device:
    d = Device(e, [f.ids[ws]], f"{f.tag} {name}")
    accept_device(e, ws, d.id)
    return d


class _SlowClock:
    """`orch` runs with a clock `off` seconds wrong, in this run's own tool folder only (e.tmp); the relay and the
    phones keep the right time."""

    def __init__(self, e, off: int):
        self.e, self.off = e, off
        self.files = [Path(p) / "e2e_clock.pth" for p in e.tmp.glob("uvtools/*/lib/python*/site-packages")]
        check(bool(self.files), "no installed orch found to run with another clock")

    def __enter__(self):
        line = ("import os,time; o=float(os.environ.get('E2E_CLOCK_OFF') or 0); t0=time.time; "
                "time.time=(lambda t0=t0,o=o: t0()+o) if o else t0\n")
        for p in self.files:
            p.write_text(line)
        self.e.env["E2E_CLOCK_OFF"] = str(self.off)

    def __exit__(self, *_):
        self.e.env.pop("E2E_CLOCK_OFF", None)
        for p in self.files:
            p.unlink(missing_ok=True)


@fan_scenario("MSG-CLOCK")
def msg_clock(e, f: Fan):
    phone, P = f.phone("phone"), f.ids[f.P]
    off = {"right": 0, "four minutes ahead": 240, "an hour behind": -HOUR, "an hour ahead": HOUR}
    sent = {name: phone.text(P, f"CLOCK {name}: order twelve trays", secs) for name, secs in off.items()}
    f.n.tick(f.P)
    got = {name: len(_tickets(f, f.P, f"CLOCK {name}:")) for name in off}
    for name in ("right", "four minutes ahead", "an hour behind"):
        check(sent[name][0].status == 201 and got[name] == 1, f"phone clock {name}: {sent[name][0].status}, {got[name]} tickets, not 1")
    check(got["an hour ahead"] <= 1, f"phone clock an hour ahead: {got['an hour ahead']} tickets")
    # the truth: work, or a phone that does not say Delivered
    r, mid = sent["an hour ahead"]
    honest = got["an hour ahead"] == 1 or r.status >= 400 or not phone.delivered(mid)
    note = known(e, honest, TICKET, "phone clock an hour ahead: the text is lost and the phone says Delivered")

    # the workspace's computer wakes with an old clock, reads its mail once, then the clock is right again
    r, mid = phone.text(P, "CLOCK computer: call the supplier")
    check(r.status == 201, f"send: {r}")
    with _SlowClock(e, -HOUR):
        f.n.tick(f.P)
    f.n.tick(f.P)
    n = len(_tickets(f, f.P, "CLOCK computer:"))
    check(n <= 1, f"computer clock an hour behind: {n} tickets")
    note += known(e, n == 1 or not phone.delivered(mid), TICKET,
                  "computer clock an hour behind for one pass: the text is lost and the phone says Delivered")

    # an answer counts whatever the phone's clock says
    tid = f.ticket("CLOCK question")
    q = f.ask(tid, "CLOCK which size?", "Large", "Small")
    it = f.asked(phone, tid, q["id"])
    o = it["request"]["options"][1]
    r = phone.answer(it, o["id"], o["label"], P)
    check(r.status in (200, 201), f"answer: {r}")
    f.n.tick(f.P)
    check(f.question(tid, q["id"]).get("answer") == "Small", f"the answer did not count: {f.question(tid, q['id'])}")
    return "a text of a phone 4 minutes ahead or an hour behind becomes one ticket" + note


@fan_scenario("MSG-NIGHT")
def msg_night(e, f: Fan):
    phone, F = _phone(e, f, f.F, "night phone"), f.ids[f.F]
    want = [f"NIGHT {i:02d}: do number {i:02d}" for i in range(1, 26)]
    sent = [phone.text(F, w) for w in want]
    check(all(r.status == 201 for r, _ in sent), f"the relay keeps them: {[r.status for r, _ in sent]}")
    check(not any(phone.delivered(mid) for _, mid in sent[:3]), "the phone says Delivered while the computer sleeps")
    f.n.tick(f.F)  # the computer wakes: one pass
    n = {w[:8]: len(_tickets(f, f.F, w)) for w in want}
    check(set(n.values()) == {1}, f"each text one ticket after the night, not {({k: v for k, v in n.items() if v != 1})}")
    late = [mid for _, mid in sent if not phone.delivered(mid)]
    check(not late, f"{len(late)} texts are work, but the phone does not say Delivered")

    # the phone and the computer answer the same question at the same second
    a, b, P, told = f.phone("phone one"), f.phone("phone two"), f.ids[f.P], []
    for k, pause in enumerate((0, 0.4)):
        tid = f.ticket(f"NIGHT tie {k}")
        q = f.ask(tid, f"NIGHT tie {k}: which?", "Red", "Blue")
        it = f.asked(a, tid, q["id"])
        red = it["request"]["options"][0]
        said = {}

        def computer(said=said, tid=tid, q=q):
            said["computer"] = e.person(f.P, "answer", tid, q["id"], "Blue", ok=False)[0]

        def on_phone(said=said, it=it, red=red):
            said["phone"] = a.answer(it, red["id"], red["label"], P).status

        ts = [threading.Thread(target=computer), threading.Thread(target=on_phone)]
        ts[0].start()
        time.sleep(pause)
        ts[1].start()
        for t in ts:
            t.join(60)
        f.n.tick(f.P)
        f.n.tick(f.P)
        stands = f.question(tid, q["id"]).get("answer")
        check(stands in ("Red", "Blue"), f"tie {k}: no answer stands ({said}): {f.question(tid, q['id'])}")
        ends = [fold(d.feed(), it["id"]) for d in (a, b)]
        check(all(s.get("value") == "answered" for s in ends), f"tie {k}: a phone still shows the question open: {ends}")
        check(ends[0].get("where") == ends[1].get("where"), f"tie {k}: the two phones differ: {ends}")
        if stands == "Blue" and said["phone"] in (200, 201):  # the phone's Red was taken, the computer's Blue counts
            told.append("Blue" in json.dumps([m for m in a.items if m.get("reply_to") == it["id"] or (m.get("state") or {}).get("of") == it["id"]]))
    note = known(e, all(told), TIE_TICKET, "the phone is never told that the computer's answer counts and not its own") if told else ""
    return f"25 texts of one night: one ticket each; two ties: one answer stands ({len(told)} won by the computer)" + note
