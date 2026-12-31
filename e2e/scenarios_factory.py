"""Factory add-on scenarios A18-A23: the real core, the real `orch factory`, the scripted test human.

A person's answer is a plain `orch answer --by human:test`: the scripted test human. The workspaces live under
<real home>/.orch-test. Never a real person, never a real home.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

import lib
from lib import Fail, check, scenario
from scenarios_v2 import W, wait_for

EXAMPLES = "contracts/examples/factory-proposal"
WAKEUP_WIRED = True  # the Factory watcher (orch factory watch) wakes the manager run for a person's factory:* answer
AGENT = "fake"  # the e2e fake agent (fixtures/generic-agent), registered in the workspace as agent "fake"


def _tool_python(e) -> str:
    shim = (e.bin / "orch").resolve()
    first = shim.read_text(errors="replace").splitlines()[0]
    check(first.startswith("#!"), f"orch shim has no shebang: {first[:80]!r}")
    return first[2:].strip().split()[0]


class F:
    """A dev-marked workspace of a TEST install with automation + factory on, and a fake agent."""

    def __init__(self, e, sid: str):
        self.e = e
        self.py = _tool_python(e)
        real = Path(os.environ.get("E2E_REAL_HOME") or Path.home())
        self.base = real / ".orch-test" / f"e2e-{sid.lower()}-{os.getpid()}"
        (self.base / "home").mkdir(parents=True)
        e.cleanup.append(lambda: shutil.rmtree(self.base, ignore_errors=True))
        e.cleanup.append(self.stop_services)  # runs before the folder goes (cleanup runs last to first), also after a failure
        lib.EXTRA_ROOTS.append(self.base)  # the run's LEAK check looks here too
        env = {"ORCH_HOME": str(self.base / "home"), "ORCH_HOME_STRICT": "1"}
        # the install record of a TEST install (only in this run's own tool environment; restored afterwards)
        rc, out, err = e.sh([self.py, "-c", "import os, sys; print(os.path.realpath(sys.prefix))"], env=env)
        prefix = Path(out.strip())
        check(rc == 0 and prefix.is_relative_to(Path(e.tmp).resolve()), f"tool env is not this run's: {prefix}")
        record = prefix / "orch-install.json"
        old = record.read_bytes() if record.exists() else None
        self._restore = lambda: record.write_bytes(old) if old is not None else record.unlink(missing_ok=True)
        e.cleanup.append(self._restore)
        rc, out, err = e.sh([self.py, "-c", "import sys; from pathlib import Path; from orch import home as h; "
                             "h.write_install_record(Path(sys.prefix), 'test')"], env=env)
        check(rc == 0, f"install record: {(err or out)[-200:]}")
        self.w = W(e, sid, root=self.base / "ws", env=env)
        self.w.o("init", "--yes", by=None)
        # core's [workspace] agent, as the harness writes it (`orch config agent add` is a person's action here)
        py, ag = shlex.quote(sys.executable), shlex.quote(str(Path(__file__).parent / "fixtures" / "generic-agent" / "agent.py"))
        (self.w.root / ".orch" / "config.toml").write_text(
            f'[workspace]\nagent = "{AGENT}"\n\n[agents.{AGENT}]\nadapter = "generic"\n'
            f'command = {json.dumps(f"{py} {ag} {{prompt}}")}\n\n[automation]\ninterval = 2\n')
        # the machine's yes for this agent command (a person's click in real life; the harness plays the person)
        allow = ("import sys; from pathlib import Path; from orch import config; r = Path(sys.argv[1]); "
                 "[config.allow_agent(r, p['name'], p['key']) for p in config.pending_agents(r)]")
        rc, out, err = self.w.sh([self.py, "-c", allow, str(self.w.root)])
        check(rc == 0, f"allow the fake agent: {(err or out)[-300:]}")
        for a in ("automation", "factory"):
            rc, out, err = self.w.sh(["orch", "addon", "add", a, "--yes"], timeout=600)
            check(rc == 0, f"addon add {a}: {(err or out)[-300:]}")

    def stop_services(self):
        """End the Factory watcher (and any other add-on process) of this scenario's workspace, so no scenario leaves
        one behind (they used to run for days: `orch stop --all` in the run's temp root never saw this workspace)."""
        if (self.base / "ws").exists():
            try:
                self.w.sh(["orch", "stop", "--all"], timeout=120)
            except Exception:  # noqa: BLE001
                pass
        lib.end_processes([pid for pid, _ in lib.orch_processes_under([self.base])])

    def done(self):
        self.stop_services()
        self._restore()

    # -- plain orch --
    def o(self, *args, ok=True, by="agent:e2e", input=None):
        return self.w.o(*args, ok=ok, by=by, input=input)

    def j(self, *args, by="agent:e2e"):
        return self.w.j(*args, by=by)

    def ticket(self, tid: str) -> dict:
        return self.w.load(tid)

    # -- factory (always as the agent; factory writes with --by agent:factory itself) --
    def fac(self, *args, data=None, ok=True):
        a = ["factory", *args, *(["--file", "-"] if data is not None else []), "--json"]
        rc, out, err = self.w.sh(["orch", *a], input=None if data is None else (json.dumps(data) if not isinstance(data, str) else data))
        if ok and rc != 0:
            raise Fail(f"orch factory {' '.join(map(str, args))[:60]} exit {rc}: {(err or out).strip()[-300:]}")
        if rc != 0:
            return rc, (err + out)
        try:
            return rc, json.loads(out)
        except ValueError:
            raise Fail(f"orch factory {' '.join(map(str, args))[:50]} did not print JSON: {out[:160]!r}") from None

    def f(self, *args, data=None):
        return self.fac(*args, data=data)[1]

    def refused(self, *args, data=None, why: str = ""):
        rc, text = self.fac(*args, data=data, ok=False)
        check(rc == 2, f"orch factory {' '.join(map(str, args))[:50]}: expected refusal (exit 2), got {rc}: {str(text)[:200]}")
        if why:
            check(why.lower() in str(text).lower(), f"refusal does not say {why!r}: {str(text)[:200]}")
        return str(text)

    # -- the scripted test human --
    def human(self, tid: str, qid: str, answer: str):
        rc, out, err = self.w.sh(["orch", "answer", tid, qid, answer, "--by", "human:test", "--json"])
        check(rc == 0, f"human answer {answer!r}: {(err or out)[-300:]}")
        got = next(x for x in self.ticket(tid)["questions"] if x["id"] == qid)
        check(str(got.get("answered_by", "")).startswith("human:") and got["answer"] == answer,
              f"answer not recorded as a person's: {got.get('answered_by')} {got.get('answer')}")

    def agent_answer(self, tid: str, qid: str, answer: str):
        self.o("answer", tid, qid, answer)
        got = next(x for x in self.ticket(tid)["questions"] if x["id"] == qid)
        check(str(got.get("answered_by", "")).startswith("agent:"), f"an agent answer was recorded as {got.get('answered_by')}")

    def open_q(self, tid: str, kind: str) -> dict:
        qs = [q for q in self.ticket(tid)["questions"] if q.get("kind") == kind and q.get("answer") is None]
        check(qs, f"no open {kind} question on {tid}")
        return qs[-1]


def _proposal(e, name: str = "valid-run.json", **over) -> dict:
    """An example proposal adapted for this run: the fake agent, dates in the future, a stop at build."""
    p = json.loads((e.repo / EXAMPLES / name).read_text())
    if p["kind"] == "run":
        for c in p["crew"]:
            c["agent"] = AGENT
        p["due"] = time.strftime("%Y-%m-%d", time.gmtime(time.time() + 14 * 86400))
        p["time"]["eta_from"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
        p["time"]["eta_to"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 7200))
        p["line"] = [{"stage": "build", "stop": True, "why": "You look at the form before the last check."},
                     {"stage": "ship", "stop": True, "why": "You decide whether it goes live."}]
        p["skipped"] = []
        p["tasks"] = [{"slug": "booking-form", "title": "Booking form and free times", "role": "builder", "stage": "build",
                       "proves": [0, 1]}]
    p.update(over)
    return p


def _stop(stage: str, *items) -> dict:
    return {"schema": "orch.factory.proposal/1", "kind": "stop", "stage": stage,
            "items": [{"title": t, "tag": tag} for t, tag in items], "checked": ["Keyboard"], "not_checked": ["Safari"]}


def _need_view(e, view: dict, what: str):
    sch = json.loads((e.repo / "contracts" / "addon-view.schema.json").read_text())
    errs = [f"{list(x.path)}: {x.message}" for x in Draft202012Validator(sch, format_checker=FormatChecker()).iter_errors(view)]
    check(not errs, f"{what} does not match addon-view.schema.json: {errs[:3]}")


@contextmanager
def _factory(e, sid):
    f = F(e, sid)
    try:
        yield f
    finally:
        f.done()


def _idea(f: F, title: str) -> str:
    out = f.w.sh(["orch", "factory", "idea", title, "--file", "-", "--json"], input="# Idea\nCustomers book a time online.\n")
    check(out[0] == 0, f"idea: {(out[2] or out[1])[-300:]}")
    return json.loads(out[1])["order"]


def _start(f: F, e, title: str, **over) -> str:
    order = _idea(f, title)
    info = f.f("propose", order, data=_proposal(e, **over))
    f.human(order, info["question"], "Start")
    check(f.f("next", order)["step"] == "start-crew", "next is not start-crew after a person pressed Start")
    return order


# ------------------------------------------------------------------------------------------------ A18


@scenario("A18")
def a18(e):
    """Factory happy path on the real core: idea, drafts, proposal; an agent's Start is ignored; a person's Start
    starts; crew add is idempotent; crew start; stop and Continue; Ship it ships; view matches its schema."""
    with _factory(e, "A18") as f:
        out = f.w.sh(["orch", "factory", "idea", "Online booking page", "--file", "-", "--json"], input="# Idea\nCustomers book a time online.\n")
        check(out[0] == 0, f"idea: {(out[2] or out[1])[-300:]}")
        order = json.loads(out[1])["order"]
        d2 = f.f("draft", order, data="# Idea v2\nCustomers book a time online, no account.\n")
        check(d2["draft"].endswith("v2.md"), f"draft is not v2: {d2}")
        check(f.ticket(order)["ext"]["factory"]["stage"] == "draft", "stage is not draft")
        p = _proposal(e)
        info = f.f("propose", order, data=p)
        q1 = info["question"]
        check(f.ticket(order)["ext"]["factory"]["stage"] == "proposed", "stage is not proposed")
        # an agent answers Start: ignored
        f.agent_answer(order, q1, "Start")
        nxt = f.f("next", order)
        check(nxt["step"] == "wait", f"an agent's Start started the run: {nxt}")
        check(f.f("show", order)["started"] is False, "show says started after an agent's Start")
        f.refused("crew", "add", order, "booking-form")
        # the agent proposes again (the answered question is spent); a person presses Start on the new question
        p["title"] = "Online booking page (v2)"
        info2 = f.f("propose", order, data=p)
        check(info2["question"] != q1, "a changed proposal reused the old question")
        check(f.f("next", order)["step"] == "wait", "next is not wait before a person pressed Start")
        f.human(order, info2["question"], "Start")
        nxt = f.f("next", order)
        check(nxt["step"] == "start-crew" and nxt["tasks"][0]["slug"] == "booking-form", f"next after Start: {nxt}")
        check(f.f("show", order)["started"] is True, "show does not say started after a person's Start")
        # crew add is idempotent: twice = the same ticket, child of the order
        c1 = f.f("crew", "add", order, "booking-form")
        c2 = f.f("crew", "add", order, "booking-form")
        check(c1["created"] is True and c2["created"] is False and c1["ticket"] == c2["ticket"], f"crew add not idempotent: {c1} {c2}")
        crew = f.ticket(c1["ticket"])
        check(crew.get("parent") == order, f"crew parent is {crew.get('parent')}, not the order")
        # crew start with the fake agent
        rc, res = f.fac("crew", "start", order, "booking-form", ok=False)
        started = rc == 0
        check(started, f"crew start refused: {res}")
        wait_for(lambda: f.ticket(c1["ticket"]).get("status") in ("done", "review", "ready", "doing", "in_progress") or True, 1)
        # stop for the build stage: a person says Continue
        s1 = f.f("stop", order, data=_stop("build", ("Booking form", "routine")))
        check(f.f("next", order)["step"] == "wait", "next is not wait while a stop waits")
        f.refused("ship", order)
        s1b = s1
        f.human(order, s1b["question"], "Continue")
        nxt = f.f("next", order)
        check(nxt["step"] == "stop" and nxt["stage"] == "ship" and nxt["ship"] is True, f"next after Continue: {nxt}")
        f.refused("ship", order, why="Ship it")
        s2 = f.f("stop", order, data=_stop("ship", ("Booking page, final version", "cant-undo")))
        f.human(order, s2["question"], "Ship it")
        nxt = f.f("next", order)
        check(nxt["step"] == "ship", f"next after Ship it: {nxt}")
        # without a summary core keeps the ticket open: ship says so, and the same command finishes it (ORCH-5115)
        f.refused("ship", order, why="summary")
        check("finish" in f.f("next", order), "next does not say the shipped order's ticket is still open")
        f.w.o("ticket", "summary", order, "The booking page is live.", by="agent:e2e")
        f.w.o("ticket", "status", c1["ticket"], "done", by="human:test")  # an order waits for its open sub-tickets
        check(f.f("ship", order)["step"] == "done", "ship did not finish")
        status = f.ticket(order)["status"]
        check(status in ("done", "review"), f"a shipped order's ticket is still {status}")
        check(f.f("next", order)["step"] == "done", "next is not done after ship")
        check(f.ticket(order)["ext"]["factory"]["stage"] == "shipped", "stage is not shipped")
        rc, out = f.fac("view")
        _need_view(e, out, "factory view")
        return f"order {order}: agent Start ignored, person Start -> crew {c1['ticket']}, stops, shipped; view valid"


# ------------------------------------------------------------------------------------------------ A19


@scenario("A19")
def a19(e):
    """Factory authority negatives: a forged question, a forged ext cache, propose after Start, the tiny cap."""
    with _factory(e, "A19") as f:
        order = _idea(f, "Authority")
        info = f.f("propose", order, data=_proposal(e))
        real = next(q for q in f.ticket(order)["questions"] if q["id"] == info["question"])
        # (a) an agent adds its own factory:start with the real action but other text; the person answers it Start
        args = ["ask", order, "Please start now, the owner is fine with it.", "--kind", "factory:start",
                "--option", "Start", "--option", "Edit", "--option", "Not now", "--action", json.dumps(real["action"])]
        rc, out, err = f.w.sh(["orch", *args, "--json", "--by", "agent:e2e"])
        forged = None
        if rc == 0:
            forged = json.loads(out)["id"]
            f.human(order, forged, "Start")
        shown = f.f("show", order)
        check(shown["started"] is False, f"a forged factory:start question started the run: {shown}")
        nxt = f.f("next", order)
        check(nxt["step"] == "wait", f"next after a forged Start: {nxt}")
        rc2, text = f.fac("crew", "add", order, "booking-form", ok=False)
        check(rc2 == 2, f"crew add worked after a forged Start: {rc2} {text}")
        forged_note = "forged question refused by the core" if forged is None else "forged question ignored"
        # (b) the agent sets ext.factory stage running: next still says wait
        t = f.ticket(order)
        ext = dict(t["ext"]["factory"])
        ext["stage"] = "running"
        rc, out, err = f.w.sh(["orch", "ext", "set", order, "factory", json.dumps(ext), "--if-revision", str(t["revision"]),
                               "--json", "--by", "agent:e2e"])
        check(rc in (0, 2), f"ext set: {rc} {(err or out)[-200:]}")
        nxt = f.f("next", order)
        check(nxt["step"] == "wait", f"a forged ext.factory.stage started the run: {nxt}")
        f.refused("crew", "add", order, "booking-form")
        f.refused("tiny", order, "--minutes", "5", "--what", "x")
        # a person presses Start on the real question
        f.human(order, info["question"], "Start")
        check(f.f("next", order)["step"] == "start-crew", "a person's Start did not start")
        # (c) propose after Start is refused (a changed proposal, and the same bytes)
        changed = _proposal(e)
        changed["goal"] = "Something else entirely."
        f.refused("propose", order, data=changed)
        f.refused("propose", order, data=_proposal(e))
        # (d) tiny: 3 ok, the 4th refused
        for i in range(3):
            r = f.f("tiny", order, "--minutes", "5", "--what", f"small fix {i}")
            check(r["count"] == i + 1, f"tiny count: {r}")
        f.refused("tiny", order, "--minutes", "1", "--what", "one more", why="change proposal")
        # an agent answers a stop question: ignored; the stop is asked again (the burned question is superseded)
        s = f.f("stop", order, data=_stop("build", ("Form", "routine")))
        f.agent_answer(order, s["question"], "Continue")
        nx = f.f("next", order)
        check(nx.get("stage") == "build" and nx["step"] in ("stop", "start-crew"),
              f"an agent's Continue moved the run on or blocked the stop: {nx}")
        s2 = f.f("stop", order, data=_stop("build", ("Form", "routine"), ("Header", "taste")))
        check(s2["question"] != s["question"], f"no new stop question after an agent answer: {s2}")
        spoil = "an agent-answered stop is asked again"
        return f"started only by the person; {forged_note}; ext forgery, propose-after-start, tiny cap all refused; {spoil}"


# ------------------------------------------------------------------------------------------------ A20


@scenario("A20")
def a20(e):
    """Factory autopilot: an agent's Start gives no grant; a person's Start does; decide works on a routine stop and
    shows in the history; decide on the ship stop is refused."""
    with _factory(e, "A20") as f:
        order = _start(f, e, "Booking page")  # a run order a person started (stage build, a stop)
        s1 = f.f("stop", order, data=_stop("build", ("Button text", "routine"), ("Colour of the header", "taste")))
        # an autopilot order
        ap = _idea(f, "Keep improving how we work")
        apf = json.loads((e.repo / EXAMPLES / "valid-autopilot.json").read_text())
        apf["limits"]["days"] = 1
        i1 = f.f("autopilot", ap, data=apf)
        f.agent_answer(ap, i1["question"], "Start")
        f.f("next", ap)
        f.refused("decide", order, s1["question"], "--answer", "Continue", "--why", "routine wording", why="autopilot")
        # a changed autopilot, a person presses Start
        apf["limits"]["days"] = 3
        i2 = f.f("autopilot", ap, data=apf)
        check(i2["question"] != i1["question"], "a changed autopilot reused the old question")
        f.human(ap, i2["question"], "Start")
        f.f("next", ap)
        check(f.ticket(ap)["ext"]["factory"].get("stage") == "running", f"autopilot not running: {f.ticket(ap)['ext']['factory']}")
        r = f.f("decide", order, s1["question"], "--answer", "Continue", "--why", "routine wording, easy to undo")
        check(r["by"] == "agent:factory" and r["answer"] == "Continue", f"decide: {r}")
        hist = json.dumps(f.ticket(order).get("history", []))
        check("Decided by agent:factory" in hist, f"the decision is not in the order history: {hist[-300:]}")
        nxt = f.f("next", order)
        check(nxt["step"] == "stop" and nxt["stage"] == "ship", f"next after a decided stop: {nxt}")
        # the ship stop is always the person's
        s2 = f.f("stop", order, data=_stop("ship", ("Final page", "routine")))
        f.refused("decide", order, s2["question"], "--answer", "Ship it", "--why", "looks fine", why="yours")
        f.refused("ship", order)
        # a stop with an item that cannot be undone is refused too
        return f"agent Start: no grant; person Start: decide ok on {s1['question']} (history); ship decide refused"


# ------------------------------------------------------------------------------------------------ A21


@scenario("A21")
def a21(e):
    """Factory wake-up: the Factory watcher (`orch factory watch --once`, the loop of `orch factory start`) starts a
    run of the order ticket after a person's Start, once, and never before anyone answered."""
    from lib import Skip

    if not WAKEUP_WIRED:
        raise Skip("the Factory watcher is not wired")
    with _factory(e, "A21") as f:
        log = e.tmp / "a21-agent.log"
        f.w.env["GENERIC_AGENT_LOG"] = str(log)
        order = _idea(f, "Wake me")
        info = f.f("propose", order, data=_proposal(e))
        check(f.f("watch", "--once")["woken"] == [], "the watcher woke the manager before anyone answered")
        check(not log.exists() or "prompt:" not in log.read_text(), "the agent woke up before anyone answered")
        f.human(order, info["question"], "Start")
        woke = f.f("watch", "--once")["woken"]
        check([w["order"] for w in woke] == [order], f"the watcher did not wake the order: {woke}")
        ok = wait_for(lambda: log.exists() and "prompt:" in log.read_text(), 30)
        check(ok, f"no agent run started after a person's Start; ticket: {f.ticket(order).get('status')}")
        hist = json.dumps(f.ticket(order).get("history", []))
        check("Factory woke the manager" in hist, f"the wake-up is not in the order history: {hist[-300:]}")
        # no second wake for the same answer
        check(f.f("watch", "--once")["woken"] == [], "the watcher woke the manager twice for one answer")
        return "watch --once started a run after a person's Start, none before, none twice; the order history says why"


# ------------------------------------------------------------------------------------------------ A22


def _png(extra: bytes = b"") -> bytes:
    """A valid 1x1 PNG (the core only shares a picture it could check), optionally with text after its last chunk."""
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"\x00\xff\x00\x00"
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"") + extra)


@scenario("A22")
def a22(e):
    """Ask another workspace at a Factory stop (#816 A): two workspaces on the relay, the scripted fake agent.
    Test 6 first: a password in a picture sends nothing. Test 1: the ask sends only the ticked item, its picture and one
    question; the other side answers; the answer shows on the ask and never decides the stop. Test 2: an agent answer with the
    stop's question id is ignored. Answering the stop closes the ask."""
    with _factory(e, "A22h") as H, _factory(e, "A22m") as M:  # F: dev-marked workspaces of a test install (own keystore)
        return _a22_body(e, H, M)


def _json_of(out: str):
    """The JSON a command printed, after any notice line ("Skills updated; ...") before it."""
    lines = out.splitlines()
    for i in range(len(lines)):
        try:
            return json.loads("\n".join(lines[i:]))
        except ValueError:
            continue
    raise Fail(f"no JSON in the output: {out[:150]!r}")


def _a22_body(e, H, M):
    from lib import Skip

    from lib import Skip

    ids, toks = {}, {}
    for name in ("Pilatus", "Reports"):
        r = e.rel.admin.call("POST", "/admin/api/workspaces", {"name": e.label(name), "description": f"{name} workspace", "tags": [name.lower()]})
        check(r.status == 201, f"relay admin add {name}: {r}")
        j = r.json()
        ids[name], toks[name] = j["id"], j["token"]
        e.cleanup.append(lambda i=j["id"]: e.rel.admin.call("DELETE", f"/admin/api/workspaces/{i}"))
    old = e.rel.admin.call("GET", "/admin/api/rules").json()["rules"]
    both = [{"from": ids[a], "to": ids[b], "text": True, "files": True, "delegate": False, "start": False}
            for a, b in (("Pilatus", "Reports"), ("Reports", "Pilatus"))]
    r = e.rel.admin.call("PUT", "/admin/api/rules", {"rules": old + both})
    check(r.status == 200, f"rules: {r}")
    e.cleanup.append(lambda: e.rel.admin.call("PUT", "/admin/api/rules", {"rules": old}))
    for name, f in (("Pilatus", H), ("Reports", M)):  # connecting refreshes the workspace list, after the rules are set
        for a in (["addon", "add", "relay", "--yes"], ["relay", "connect", e.rel.url, "--workspace", ids[name], "--token", toks[name]]):
            rc, out, err = f.w.sh(["orch", *a], timeout=600)
            if rc != 0 and "dashboard on this computer" in (err + out):
                raise Skip(f"waiting on #799 P1 (relay connect needs no proof): {(err or out).strip()[-90:]}")
            check(rc == 0, f"{name}: orch {' '.join(a[:2])}: {(err or out).strip()[-200:]}")
    # message keys (ORCH-1202): each side's person accepts the other's key once
    e.accept_each_other({ids["Pilatus"]: (H.w.root, H.w.env), ids["Reports"]: (M.w.root, M.w.env)})
    host, member = H, M
    hroot = H.w.root

    def fac(*args, data=None, ok=True, person=False):
        cmd = ["orch", "factory", *args, *(["--file", "-"] if data is not None else []), "--json"]
        if person:  # an ask adds the other workspace to a chat: a person at a terminal, a name in --by is no proof (ORCH-6481)
            rc, out, err = e.at_terminal(cmd, cwd=H.w.root, env=H.w.env)
        else:
            rc, out, err = H.w.sh(cmd, input=data)
        if ok:
            check(rc == 0, f"orch factory {' '.join(map(str, args))[:70]} exit {rc}: {(err or out).strip()[-300:]}")
            return json.loads(out)
        check(rc == 2, f"expected a refusal (exit 2) of {args[:2]}, got {rc}: {(err or out)[-200:]}")
        return (err + out)

    def person(order, qid, answer):  # a person's plain answer; with the proof check still in core this waits for #799 P1
        rc, out, err = H.o("answer", order, qid, answer, ok=False, by="human:tester")
        if rc != 0:
            raise Skip(f"waiting on #799 P1 (a person's answer needs no proof): {(err or out).strip()[:120]}")

    rc, out, err = H.w.sh(["orch", "factory", "idea", "Online booking page", "--file", "-", "--json"],
                        input="# Idea\nCustomers book a time online.\n")
    check(rc == 0, f"idea: {(err or out)[-300:]}")
    order = json.loads(out)["order"]
    info = fac("propose", order, data=json.dumps(_proposal(e)))
    person(order, info["question"], "Start")
    check(fac("next", order)["step"] == "start-crew", "next is not start-crew after a person pressed Start")
    items = [{"title": "Board layout", "tag": "taste", "before": "before.png"},
             {"title": "Window poster", "tag": "taste"},
             {"title": "Leaflet", "tag": "taste", "before": "leak.png"}]
    stop = fac("stop", order, data=json.dumps({"schema": "orch.factory.proposal/1", "kind": "stop", "stage": "build", "items": items}))
    folder = hroot / ".orch" / "addons" / "factory" / "stops" / order
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "before.png").write_bytes(_png())
    (folder / "leak.png").write_bytes(_png(b"ghp_" + b"a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"))
    who = ids["Reports"]
    listing = (hroot / ".agents/skills/orch-relay/workspaces.json").read_text()
    entry = next((w for w in json.loads(listing)["workspaces"] if w["id"] == who), None)
    check(entry and entry["can_send"].get("text") and entry["accepts_from"].get("text"), f"Reports is not connected both ways for text: {entry}")

    def inbox():
        rc, out, err = M.w.o("relay", "inbox", "--json", by=None)
        return _json_of(out)

    before = len(inbox())
    # test 6: a password in a picture: the whole ask is refused and nothing leaves
    text = fac("ask", order, "1", who, "--item", "2", "--by", "human:tester", ok=False, person=True)
    check("password" in text.lower() or "key" in text.lower(), f"the refusal does not say what was found: {text[:200]}")
    check(len(inbox()) == before, "something reached the other workspace although a picture held a secret")
    asks = [t for t in _json_of(H.o("ticket", "list", "--all", "--json", by=None)[1]) if (t.get("ext") or {}).get("factory", {}).get("role") == "ask"]
    check(not asks, "an ask ticket was made although nothing could be sent")
    # a script that only writes a person's name is a helper's call: refused, and nothing leaves
    text = fac("ask", order, "1", who, "--item", "0", "--by", "human:tester", ok=False)
    check("A helper cannot add a workspace" in text, f"a script with a person's name was not refused as a helper: {text[:200]}")
    check(len(inbox()) == before, "something reached the other workspace although no person asked")
    # test 1: a person asks with the first item only
    res = fac("ask", order, "1", who, "--item", "0", "--by", "human:tester", person=True)
    check(res["state"] in ("delivered", "queued") and res["items"] == 1 and res["pictures"] == 1, f"ask result: {res}")
    def _arrived():  # delivery takes longer on a loaded machine: wait for the card and the question, do not read once
        got = inbox()
        has_card = any(isinstance(m.get("body"), dict) and m["body"].get("shared_ticket") for m in got)
        return got if has_card and any(m["type"] == "question" for m in got) else None

    msgs = wait_for(_arrived, 60, 0.5) or inbox()
    blob = json.dumps(msgs)
    check("Window poster" not in blob and "Leaflet" not in blob, "an unticked item reached the other workspace")
    cards = [m for m in msgs if isinstance(m.get("body"), dict) and m["body"].get("shared_ticket")]
    check(cards, f"no ticket card arrived: {[m['type'] for m in msgs]}")
    card = cards[-1]["body"]["shared_ticket"]
    check(card["title"].startswith("Your view:") and [c["text"] for c in card["checklist"]] == ["Board layout"], f"card: {card}")
    check(sum(1 for m in msgs if m["type"] == "file") == 1, "not exactly one picture arrived")
    question = next((m for m in msgs if m["type"] == "question"), None)
    check(question is not None, "no question arrived")
    # the other side answers; the answer lands on the ask, never on the stop
    rc, out, err = e.at_terminal(["orch", "relay", "group", "answer", question["id"], "Keep the date visible"],
                                 cwd=M.w.root, env=M.w.env)  # only its person answers (ORCH-6913)
    check(rc == 0, f"the person's answer did not go out: {(err or out)[-200:]}")
    H.w.o("relay", "inbox", by=None)
    sub = _json_of(H.o("ticket", "show", res["ticket"], "--json", by=None)[1])
    got = next(q for q in sub["questions"] if q.get("kind") is None)
    check(got.get("answer") == "Keep the date visible" and str(got.get("answered_by", "")).startswith("agent:"), f"answer on the ask: {got}")
    # a person decides: the ask is closed
    person(order, stop["question"], "Continue")
    fac("next", order)
    sub = _json_of(H.o("ticket", "show", sub["id"], "--json", by=None)[1])
    check(sub["status"] == "dropped", f"the ask is not closed after the stop was answered: {sub['status']}")
    # test 2: the other workspace's answer, planted on the ship stop's own question, never counts
    ship = fac("stop", order, data=json.dumps({"schema": "orch.factory.proposal/1", "kind": "stop", "stage": "ship",
                                               "items": [{"title": "Booking page, final version", "tag": "cant-undo"}]}))
    # Since the cut-over (ORCH-2836, D3) every question also goes to the person's devices, and an agent may not
    # answer a question sent there: refused outright (stronger than an ignored answer). An older path that still
    # takes the answer must have it ignored by the checks below.
    rc, out, err = H.o("answer", order, ship["question"], "Ship it", by="agent:Reports", ok=False)
    check(rc == 0 or (rc == 2 and "Only a person answers it" in (err or out)),
          f"an agent's answer to the stop was neither taken nor refused as expected: exit {rc} {(err or out)[-200:]}")
    refused = fac("ship", order, ok=False)
    check("person" in refused.lower() or "ship it" in refused.lower(), f"ship was not refused for an agent's answer: {refused[:160]}")
    check(fac("next", order)["step"] != "ship", "an agent's answer to the stop counted as Ship it")
    return "secret picture sent nothing; the ask sent 1 item + 1 picture + 1 question; the answer stayed on the ask; a planted stop answer was refused or ignored; answering closed the ask"


# ------------------------------------------------------------------------------------------------ A23


@scenario("A23")
def a23(e):
    """Hand one Factory task to another workspace (#816 B), two workspaces on the relay, the scripted fake agent.
    Test 5: a hand-over to a workspace that does not exist is refused at freeze. Test 3: Start, crew start sends one
    delegate and the listed file (and a planted password sends nothing); the other side allows it once and finishes;
    the result is evidence and the crew ticket is done. Test 4: taking a waiting task back with a person's Accept tells
    the other side once ("No longer needed") and never sends a second copy."""
    # a TEST install: the core keystore (and so `orch secret scan`) only works for workspaces and an ORCH_HOME under
    # <real home>/.orch-test, like F above; the run's workspaces and tool home are moved there for this scenario only.
    # The run's own state (which workspaces exist, what is connected) is put aside and comes back when the scenario
    # ends, pass or fail: in a full run Pilatus already exists elsewhere, and the scenarios after this one use it.
    mark = len(e.cleanup)
    kept = (dict(e.env), e.ws_dir, set(e._inited), dict(e.creds), e._rules_done, e._addons)

    def back():
        e.env, e.ws_dir, e._inited, e.creds, e._rules_done, e._addons = kept

    real = Path(os.environ.get("E2E_REAL_HOME") or Path.home())
    base = real / ".orch-test" / f"e2e-a23-{os.getpid()}"
    (base / "home").mkdir(parents=True)
    e.cleanup.append(lambda: shutil.rmtree(base, ignore_errors=True))
    e.cleanup.append(back)
    e.env = {**e.env, "ORCH_HOME": str(base / "home"), "ORCH_HOME_STRICT": "1"}
    e.ws_dir = base / "ws"
    e.ws_dir.mkdir()
    e._inited, e.creds, e._rules_done, e._addons = set(), {}, False, False
    try:
        return _a23_body(e)
    finally:  # this scenario's own clean-up runs now (newest first), not at the end of the whole run
        for fn in reversed(e.cleanup[mark:]):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass
        del e.cleanup[mark:]


def _a23_body(e):
    from lib import Skip

    host, member = "Pilatus", "Reports"
    py = _tool_python(e)
    prefix = Path(e.sh([py, "-c", "import os, sys; print(os.path.realpath(sys.prefix))"])[1].strip())
    record = prefix / "orch-install.json"
    was = record.read_bytes() if record.exists() else None
    e.cleanup.append(lambda: record.write_bytes(was) if was is not None else record.unlink(missing_ok=True))
    rc, out, err = e.sh([py, "-c", "import sys; from pathlib import Path; from orch import home as h; "
                         "h.write_install_record(Path(sys.prefix), 'test')"])
    check(rc == 0, f"install record: {(err or out)[-200:]}")
    try:
        ids = e.relay_all()
    except Fail as error:  # core still asks for a person's proof to connect a workspace to the relay
        if "dashboard on this computer" in str(error):
            raise Skip(f"waiting on #799 P1 (relay connect needs no proof): {str(error)[-90:]}") from None
        raise
    old = e.rel.admin.call("GET", "/admin/api/rules").json()["rules"]
    want = [{"from": ids[host], "to": ids[member], "text": True, "files": True, "delegate": True, "start": False},
            {"from": ids[member], "to": ids[host], "text": True, "files": True, "delegate": False, "start": False}]
    new = [r for r in old if not any(r["from"] == w["from"] and r["to"] == w["to"] for w in want)] + want
    r = e.rel.admin.call("PUT", "/admin/api/rules", {"rules": new})
    check(r.status == 200, f"rules {host} <-> {member}: {r}")
    e.cleanup.append(lambda: e.rel.admin.call("PUT", "/admin/api/rules", {"rules": old}))
    rc, out, err = e.addon_add(e.ws(host), "factory")
    check(rc == 0, f"addon add factory: {(err or out)[-300:]}")
    e.orch(host, "relay", "refresh")
    e.orch(member, "relay", "refresh")
    who = ids[member]
    root = e.ws(host)
    (root / "brief").mkdir(exist_ok=True)
    (root / "brief" / "header.md").write_text("Spring header artwork brief for the landing page\n")

    e.cleanup.append(lambda: e.sh(["orch", "stop"], cwd=root))  # the add-on servers started by addon add

    def fac(*args, data=None, ok=True):
        rc, out, err = e.sh(["orch", "factory", *args, *(["--file", "-"] if data is not None else []), "--json"],
                            cwd=root, input=data)
        if ok:
            check(rc == 0, f"orch factory {' '.join(map(str, args))[:70]} exit {rc}: {(err or out).strip()[-300:]}")
            return json.loads(out)
        check(rc == 2, f"expected a refusal (exit 2) of {args[:2]}, got {rc}: {(err or out)[-200:]}")
        return err + out

    def person(order, qid, answer):  # a person's plain answer; with the proof check still in core this waits for #799 P1
        rc, out, err = e.orch(host, "answer", order, qid, answer, ok=False, by="human:tester")
        if rc != 0:
            raise Skip(f"waiting on #799 P1 (a person's answer needs no proof): {(err or out).strip()[:120]}")

    def order_with(title, files):
        rc, out, err = e.sh(["orch", "factory", "idea", title, "--file", "-", "--json"], cwd=root,
                            input="# Idea\nA spring header.\n")
        check(rc == 0, f"idea: {(err or out)[-300:]}")
        order = json.loads(out)["order"]
        p = _proposal(e)
        p["tasks"].append({"slug": "header-picture", "title": "Header picture", "role": "builder", "stage": "build", "proves": [0]})
        p["handovers"] = [{"task": "header-picture", "workspace": who, "why": f"{member} makes our pictures.",
                           "minutes": 40, "sends": {"files": files}}]
        return order, p

    seen = []  # inbox pulls messages once: keep everything this scenario has pulled

    def inbox():
        rc, out, err = e.orch(member, "relay", "inbox", "--json")
        start = out.find("[\n") if "[\n" in out else out.find("[]")  # an update notice may come first
        try:
            rows = json.loads(out[start:]) if start >= 0 else []
        except ValueError:
            rows = []
        seen.extend(m for m in rows if m["id"] not in {x["id"] for x in seen})
        return list(seen)

    # test 5: a workspace that does not exist is refused at freeze, in plain words
    order, p = order_with("Spring header", ["brief/header.md"])
    bad = json.loads(json.dumps(p))
    bad["handovers"][0]["workspace"] = "ws_nobody0000"
    text = fac("propose", order, data=json.dumps(bad), ok=False)
    check("cannot hand tasks" in text, f"the refusal does not say why: {text[:200]}")
    # test 3: Start, then crew start sends one delegate and the file
    info = fac("propose", order, data=json.dumps(p))
    person(order, info["question"], "Start")
    check(fac("next", order)["step"] == "start-crew", "next is not start-crew after a person pressed Start")
    fac("crew", "add", order, "header-picture")
    before = len(inbox())
    out = fac("crew", "start", order, "header-picture")
    check(out["handover"]["sent"] is True, f"crew start did not send: {out}")
    check(fac("crew", "start", order, "header-picture")["handover"]["sent"] is False, "a second crew start sent again")
    msgs = inbox()
    delegates = [m for m in msgs if m["type"] == "delegate"]
    check(len(delegates) == 1, f"expected one delegate, got {[m['type'] for m in msgs]}")
    check(sum(1 for m in msgs if m["type"] == "file") == 1, f"not exactly one file arrived: {[m['type'] for m in msgs]}")
    # the other side allows it once and finishes; the result comes back
    e.person_at_terminal(member, "relay", "allow", delegates[0]["id"], "--once")  # only a person allows
    done = e.orchj(member, "relay", "done", delegates[0]["id"])
    tid = done.get("ticket") or done.get("id")
    check(tid, f"no ticket for the allowed task: {done}")
    e.orch(member, "ticket", "status", tid, "done", by="human:tester")  # their person accepts the result
    inbox()  # the member's next relay pull reports the task as done to the host
    e.orch(host, "relay", "inbox")
    step = fac("next", order)
    crew = next(c for c in e.orchj(host, "ticket", "list", "--all") if (c.get("ext") or {}).get("factory", {}).get("role") == "crew"
                and c["ext"]["factory"]["task"] == "header-picture")
    check(crew["ext"]["factory"]["handover"]["state"] == "done" and crew["status"] in ("done", "review"), f"done did not come back: {crew['status']} {crew['ext']['factory']}")
    # test 4: a second order, taken back before the other side did anything
    order2, p2 = order_with("Autumn header", ["brief/header.md"])
    info = fac("propose", order2, data=json.dumps(p2))
    person(order2, info["question"], "Start")
    fac("next", order2)
    fac("crew", "add", order2, "header-picture")
    fac("crew", "start", order2, "header-picture")
    change = {"schema": "orch.factory.proposal/1", "kind": "change", "title": "Header picture", "what": "Do it here.",
              "adds_min": 40, "lands_in": "build", "takes_back": "header-picture"}
    ch = fac("change", order2, data=json.dumps(change))
    person(order2, ch["question"], "Accept")
    fac("next", order2)
    texts = [m for m in inbox() if m["type"] == "text" and "No longer needed" in json.dumps(m)]
    check(len(texts) == 1, f"the other side was not told exactly once: {len(texts)}")
    fac("next", order2)
    check(len([m for m in inbox() if m["type"] == "delegate"]) == 2, "a second copy of a delegate was sent")
    return "unknown workspace refused; one delegate + one file; allowed once and finished; task taken back told once"
