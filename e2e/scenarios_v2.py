"""v2 scenarios (V2-*): the core alone, runs (claim, resume, live in tmux), needs, relay outbox, servers alone.

Everything here uses the generic fake agent (fixtures/generic-agent/agent.py), or a fake `claude` script, so no real
Claude or Codex is needed. Real-agent variants live in agents/scenarios_v2.py (opt-in). Each scenario makes its own
workspace folder and runs with a private PATH that names no claude, codex or tmux unless the scenario asks for it.
"""
from __future__ import annotations

import hashlib
import json
import os
import pty
import select
import shlex
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from lib import Fail, Skip, check, free_port, http, page_signin, scenario, wait_for, wait_http

AGENT = Path(__file__).parent / "fixtures" / "generic-agent" / "agent.py"
NEEDS_FIXTURE = Path(__file__).parent / "fixtures" / "needs-addon"
ESSENTIALS = ("uv", "node", "git", "python3", "ps", "sh", "env", "sleep", "cat", "date", "ls", "head", "tail", "kill", "mkdir", "rm", "cp", "tr", "grep", "true")


class W:
    """One workspace folder for one scenario, and the way to run orch in it."""

    def __init__(self, e, sid: str, tmux: bool = False, extra_bin: Path | None = None, env: dict | None = None,
                 root: Path | None = None):
        self.e = e
        self.root = root or e.tmp / "v2" / sid.lower()
        self.root.mkdir(parents=True)
        self.log = e.tmp / f"{sid.lower()}-agent.log"
        self.bindir = e.tmp / "v2bin" / sid.lower()
        self.bindir.mkdir(parents=True)
        want = list(ESSENTIALS) + (["tmux"] if tmux else [])
        for tool in want:
            p = shutil.which(tool, path=e.path)
            if p and not (self.bindir / tool).exists():
                (self.bindir / tool).symlink_to(p)
        parts = ([str(extra_bin)] if extra_bin else []) + [str(e.bin), str(self.bindir)]
        # ORCH_NO_PERSON_DIRS: the private PATH is all orch may look in. Without it orch also finds a Homebrew tmux
        # or Codex in /opt/homebrew/bin on a developer's Mac, and "no tmux / no such tool" is not true (ORCH-3161).
        self.env = {"PATH": os.pathsep.join(parts), "GENERIC_AGENT_LOG": str(self.log), "ORCH_CMD": "orch",
                    "ORCH_NO_PERSON_DIRS": "1", **(env or {})}
        e.sh(["git", "init", "-q", "-b", "main"], cwd=self.root, env=self.env, check_rc=True)
        # registered now, so a failing scenario still kills the tmux server it started (socket = hash of the folder)
        self.tmux_sockets: list[str] = (
            ["orch-" + hashlib.sha256(str(self.root.resolve()).encode("utf-8")).hexdigest()[:8]] if tmux else []
        )
        e.cleanup.append(self.close)
        # `orch start` (or a scenario's own dashboard) leaves background servers: always stop them, even when the scenario fails
        e.cleanup.append(lambda: self.e.sh(["orch", "stop"], cwd=self.root, env=self.env))

    def close(self):
        for s in self.tmux_sockets:
            subprocess.run(["tmux", "-L", s, "kill-server"], capture_output=True, env={"PATH": self.env["PATH"] + ":/opt/homebrew/bin:/usr/bin"})

    def sh(self, cmd, **kw):
        kw["env"] = {**self.env, **kw.get("env", {})}
        return self.e.sh(cmd, cwd=self.root, **kw)

    def o(self, *args, ok=True, by: str | None = "human:e2e", env=None, input=None):
        a = list(args) + (["--by", by] if by and "--by" not in args else [])
        rc, out, err = self.sh(["orch", *a], env=env or {}, input=input)
        if ok and rc != 0:
            raise Fail(f"orch {' '.join(args)[:70]} exit {rc}: {(err or out).strip()[-240:]}")
        return rc, out, err

    def j(self, *args, **kw):
        rc, out, err = self.o(*args, "--json", **kw)
        try:
            return json.loads(out)
        except ValueError:
            raise Fail(f"orch {' '.join(args)[:60]} did not print JSON: {out[:160]!r}") from None

    def init(self):
        self.o("init", "--yes", by=None)
        return self

    def person(self, *args, ok=True, env=None, input=None):
        """A person's action (answer, ticket done, relay connect ...): no --by, at a terminal (an unattended
        caller is a helper, ORCH-2108). With `input` the text goes on stdin instead (no terminal)."""
        if input is not None:
            return self.o(*args, ok=ok, by=None, env=env, input=input)
        rc, out, err = self.e.at_terminal(["orch", *args], cwd=self.root, env={**self.env, **(env or {})})
        if ok and rc != 0:
            raise Fail(f"orch {' '.join(args)[:70]} (as the person) exit {rc}: {(err or out).strip()[-240:]}")
        return rc, out, err

    def add_agent(self, name: str, command: str, interactive: str | None = None):
        """`orch config agent add` and `config set workspace.agent` are a person's actions with no test-human proof:
        the harness plays the person at the library level (the agent command it types is the one it approves)."""
        from lib import tool_python
        code = ("import sys; from pathlib import Path; from orch import config; r = Path(sys.argv[1]); "
                "config.add_agent(r, sys.argv[2], sys.argv[3], sys.argv[4] or None, approve=True, by='human:e2e'); "
                "config.select_agent(r, sys.argv[2], 'human:e2e')")
        rc, out, err = self.sh([tool_python(self.e.bin), "-c", code, str(self.root), name, command, interactive or ""])
        if rc != 0:
            raise Fail(f"add agent {name}: {(err or out).strip()[-240:]}")

    def agent(self, extra: str = "", name: str = "fake", interactive: bool = False):
        py, ag = shlex.quote(sys.executable), shlex.quote(str(AGENT))
        cmd = f"{py} {ag} {extra} {{prompt}}".replace("  ", " ")
        self.add_agent(name, cmd, f"{py} {ag} --interactive" if interactive else None)

    def ticket(self, title: str, *checks: str, parent: str | None = None) -> str:
        extra = ["--parent", parent] if parent else []
        tid = self.j("ticket", "new", title, *extra)["id"]
        for c in checks:
            self.o("check", "add", tid, c)
        return tid

    def load(self, tid: str) -> dict:
        return json.loads((self.root / ".orch" / "tickets" / f"{tid}.json").read_text())

    def claim_file(self, tid: str) -> Path:
        return self.root / ".orch" / "run" / "tickets" / f"{tid}.json"

    def claim(self, tid: str) -> dict | None:
        try:
            return json.loads(self.claim_file(tid).read_text())
        except (OSError, ValueError):
            return None

    def wait_done(self, tid: str, secs: float = 40):
        """The claim is gone: the detached run finished (or was stopped)."""
        check(wait_for(lambda: not self.claim_file(tid).exists(), secs), f"run on {tid} did not finish: {self.claim(tid)}")

    def wait_claim(self, tid: str, secs: float = 15) -> dict:
        c = wait_for(lambda: (self.claim(tid) or {}).get("agent_pid") and self.claim(tid), secs)
        check(c, f"no running agent on {tid}")
        return c

    def lines(self, kind: str) -> list[str]:
        if not self.log.exists():
            return []
        return [ln.split(": ", 1)[1] for ln in self.log.read_text().splitlines() if ln.startswith(kind + ":")]

    def history(self, tid: str) -> list[dict]:
        return self.load(tid)["history"]


def pty_run(cmd: list[str], cwd: Path, env: dict, answers: list[str], secs: float = 30) -> tuple[int, str]:
    """Run a command that asks questions on a terminal; answers go in one line each."""
    master, slave = pty.openpty()
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=slave, stdout=slave, stderr=slave, close_fds=True)
    os.close(slave)
    for a in answers:
        os.write(master, (a + "\n").encode())
    out = b""
    end = time.time() + secs
    while time.time() < end:
        r, _, _ = select.select([master], [], [], 0.2)
        if r:
            try:
                d = os.read(master, 4096)
            except OSError:
                break
            if not d:
                break
            out += d
        if p.poll() is not None and not r:
            break
    try:
        rc = p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        p.kill()
        rc = -9
    os.close(master)
    return rc, out.decode("utf-8", "replace")


def attach_watch(w: W, tid: str, needle: bytes, secs: float = 15) -> bytes:
    """`orch run attach --watch` on a terminal; returns what it showed until `needle` appeared."""
    master, slave = pty.openpty()
    p = subprocess.Popen(["orch", "run", "attach", tid, "--watch"], cwd=w.root, env={**w.e.env, **w.env, "TERM": "xterm"},
                         stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)
    seen = b""
    end = time.time() + secs
    while time.time() < end and needle not in seen:
        if select.select([master], [], [], 0.3)[0]:
            try:
                seen += os.read(master, 8192)
            except OSError:
                break
    p.kill()
    p.wait()
    os.close(master)
    return seen


# ------------------------------------------------------------------------------------------------ core alone


@scenario("V2-I1")
def i1_init_recommended(e):
    """`orch init --recommended --yes` turns on the dashboard, automation and focus add-ons, and not relay or publish."""
    w = W(e, "V2-I1")
    out = w.j("init", "--recommended", "--yes", by=None)
    base = {"automation", "dashboard", "focus"}  # the recommended set grows (lessons since 15 Nov); relay and publish never
    got = set(out.get("recommended") or [])
    check(base <= got and not got & {"relay", "publish"}, f"init turned on {sorted(got)}")
    rows = w.j("addon", "list", by=None)
    on = sorted(r["name"] for r in rows if r["active"])
    check(base <= set(on) and not set(on) & {"relay", "publish"} and set(on) == got, f"active add-ons after init --recommended: {on}")


@scenario("V2-C1")
def c1(e):
    """Core alone (no add-on): owner/due/note, summary, task ops, --file proof (gitignored), sub-ticket + warning, needs."""
    w = W(e, "V2-C1").init()
    check(not (w.root / ".orch" / "addons.json").exists() and not (w.root / ".orch" / "addons").exists(), "an add-on is installed")
    tid = w.ticket("Invoice export", "first", "second", "third")
    w.o("ticket", "edit", tid, "--owner", "anna", "--due", "2026-12-01", "--note", "see the finance sheet")
    w.o("ticket", "summary", tid, "Export works for one customer.")
    t = w.load(tid)
    check((t["owner"], t["due"], t["note"], t["summary"]) == ("anna", "2026-12-01", "see the finance sheet", "Export works for one customer."), f"fields: {t}")
    check(w.j("ticket", "show", tid)["summary"].startswith("Export works"), "summary not in show --json")
    # task edit / move / remove / reopen
    w.o("check", "edit", tid, "c1", "first renamed")
    w.o("check", "move", tid, "c1", "--after", "c3")
    check([c["id"] for c in w.load(tid)["checklist"]] == ["c2", "c3", "c1"], f"order after move: {[c['id'] for c in w.load(tid)['checklist']]}")
    check(w.load(tid)["checklist"][2]["text"] == "first renamed", "rename lost")
    w.o("check", "remove", tid, "c2")
    check([c["id"] for c in w.load(tid)["checklist"]] == ["c3", "c1"], "remove did not remove")
    # proof file: copied into the ticket folder, not tracked by git
    (w.root / "export.csv").write_text("id,total\n1,10\n")
    ev = w.j("check", "done", tid, "c3", "--file", "export.csv", "--title", "Export")["evidence"][0]
    check(ev["type"] == "file" and ev["title"] == "Export", f"evidence {ev}")
    copy = w.root / ev["ref"]
    check(copy.is_file() and copy.read_text() == "id,total\n1,10\n", f"proof copy missing at {ev['ref']}")
    rc, out, _ = w.sh(["git", "check-ignore", ev["ref"]])
    check(rc == 0, "proof copy is not ignored by git")
    w.o("check", "reopen", tid, "c3")
    check(not w.load(tid)["checklist"][0]["done"], "reopen did not reopen")
    # sub-ticket and the close warning (saved anyway)
    kid = w.ticket("Column order", parent=tid)
    check(w.load(kid).get("parent") == tid, f"sub-ticket parent: {w.load(kid)}")
    w.o("check", "done", tid, "c3", "--note", "checked")
    w.o("check", "done", tid, "c1", "--note", "checked")
    rc, out, err = w.person("ticket", "status", tid, "done")
    check("sub-tickets are still open" in err and "Column order" in err, f"no close warning on stderr: {err!r}")
    check(w.load(tid)["status"] == "done", "the parent was not closed (warning only)")
    # needs: nothing, then a question, then nothing again
    check("Nothing needs you" in w.o("needs")[1], "needs not empty")
    w.o("ask", kid, "Which order?", "--option", "A", "--option", "B", "--recommend", "A")
    rows = w.j("needs")
    check(len(rows) == 1 and rows[0]["source"] == "core" and rows[0]["kind"] == "question" and rows[0]["ticket"] == kid, f"needs rows {rows}")
    qid = w.load(kid)["questions"][0]["id"]
    w.person("answer", kid, qid, "A")
    check(w.j("needs") == [], "needs still lists an answered question")


@scenario("V2-C2")
def c2(e):
    """Two writer processes on one ticket both land; a stale --if-revision edit gets exit 2."""
    w = W(e, "V2-C2").init()
    tid = w.ticket("Shared ticket")
    rev0 = w.load(tid)["revision"]
    procs = []
    for who in ("a", "b"):
        script = "; ".join(f"orch check add {tid} {who}{i} --by human:{who}" for i in range(6))
        procs.append(subprocess.Popen(["sh", "-c", script], cwd=w.root, env={**e.env, **w.env}, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
    for p in procs:
        out, err = p.communicate(timeout=120)
        check(p.returncode == 0, f"a writer failed: {err.decode()[-200:]}")
    texts = sorted(c["text"] for c in w.load(tid)["checklist"])
    check(texts == sorted(f"{x}{i}" for x in "ab" for i in range(6)), f"lost writes: {texts}")
    check(w.load(tid)["revision"] >= rev0 + 12, "revision did not count every write")
    rc, out, err = w.o("ticket", "edit", tid, "--note", "mine", "--if-revision", str(rev0), ok=False)
    check(rc == 2 and "was changed by" in err, f"stale edit: rc={rc} {err!r}")
    check(not w.load(tid).get("note"), "stale edit was written")
    cur = w.load(tid)["revision"]
    rc, out, err = w.o("ticket", "edit", tid, "--note", "mine", "--if-revision", str(cur), ok=False)
    check(rc == 0 and w.load(tid)["note"] == "mine", f"edit on the revision just seen: rc={rc} {err!r}")


@scenario("V2-C3")
def c3(e):
    """A clone shows proof 'on another computer'; orch run argv does not resume another computer's session."""
    d, _ = fake_claude(e, "c3")  # `orch run argv --agent claude` wants a claude it can probe
    w = W(e, "V2-C3", extra_bin=d).init()
    tid = w.ticket("Report", "make the file")
    (w.root / "out.txt").write_text("proof\n")
    w.o("check", "done", tid, "c1", "--file", "out.txt")
    # tickets are personal by default: a team that wants them in the repo adds the ticket file itself
    w.sh(["git", "add", "-f", f".orch/tickets/{tid}.json"], check_rc=True)
    w.sh(["git", "-c", "user.name=e2e", "-c", "user.email=e2e@example.invalid", "commit", "-q", "-m", "ws"], check_rc=True)
    clone = e.tmp / "v2" / "v2-c3-clone"
    w.sh(["git", "clone", "-q", str(w.root), str(clone)], check_rc=True)
    rc, out, err = e.sh(["orch", "ticket", "show", tid], cwd=clone, env=w.env)
    check(rc == 0 and "on another computer" in out, f"clone does not say proof is on another computer: {out[-300:]!r}")
    check(not list((clone / ".orch" / "tickets" / tid).glob("evidence/*")), "proof file came with the clone")
    # sessions are per computer: this one resumes, a session recorded on another host does not
    sid = "0b3a4c6e-1111-4222-8333-444455556666"
    w.o("run", "claim", tid, "--agent", "claude", "--session", sid)
    w.o("run", "release", tid)
    argv = w.j("run", "argv", tid, "--agent", "claude")["argv"]
    check("--resume" in argv and sid in argv, f"same computer should resume: {argv}")
    p = w.root / ".orch" / "tickets" / f"{tid}.json"
    d = json.loads(p.read_text())
    for s in d["sessions"]:
        s["host"] = "some-other-computer"
    p.write_text(json.dumps(d, indent=2))
    argv = w.j("run", "argv", tid, "--agent", "claude")["argv"]
    check("--resume" not in argv and sid not in argv and "--session-id" in argv, f"another computer's session must not be resumed: {argv}")


@scenario("V2-C4")
def c4(e):
    """The documented manual core run path: no add-on, generic agent, `orch run start <tid>` finishes the ticket."""
    w = W(e, "V2-C4").init()
    w.agent()
    tid = w.ticket("Write the summary", "do the step")
    r = w.j("run", "start", tid)
    check(r["agent"] == "fake" and r["resumed"] is False and r["mode"] == "oneshot", f"start result {r}")
    w.wait_done(tid)
    t = w.load(tid)
    check(t["checklist"][0]["done"], f"the agent did not finish the task: {t['checklist']}")
    check(any(h["by"] == "agent:fake" for h in t["history"]), f"no entry by agent:fake: {[h['by'] for h in t['history']]}")
    check((w.root / r["log"]).is_file(), "run log missing")
    check(len(w.lines("prompt")) == 1 and tid in w.lines("prompt")[0], f"prompts {w.lines('prompt')}")
    check(not (w.root / ".orch" / "addons").exists(), "an add-on appeared")


@scenario("V2-C5")
def c5(e):
    """ORCH-1760: a helper's last reply asks the person something the ticket does not hold: the turn ends with one
    history line on the ticket. A question already asked with `orch ask`, or a reply that asks nothing, gets none."""
    w = W(e, "V2-C5").init()
    nudge = "last reply asked"
    w.agent("--reply " + shlex.quote("Draft is ready. Should the KW47 report use CHF or EUR? And who reviews it?"))
    tid = w.ticket("KW47 report draft", "write the draft", "send it")
    w.j("run", "start", tid)
    w.wait_done(tid)
    lines = [h["text"] for h in w.history(tid) if nudge in h["text"]]
    check(len(lines) == 1 and "2 questions" in lines[0] and "orch ask" in lines[0], f"no nudge on the ticket: {lines}")

    asked = w.ticket("KW47 report with its question", "write the draft", "send it")
    w.o("ask", asked, "Should the KW47 report use CHF or EUR?", "--option", "CHF", "--option", "EUR", "--recommend", "CHF")
    w.j("run", "start", asked)
    w.wait_done(asked)
    check(not [h for h in w.history(asked) if nudge in h["text"]], "nudged although the question is on the ticket")

    w2 = W(e, "V2-C5b").init()
    w2.agent("--reply " + shlex.quote("Done: the draft is written. Anything else?"))
    plain = w2.ticket("KW47 report, no question", "write the draft", "send it")
    w2.j("run", "start", plain)
    w2.wait_done(plain)
    check(not [h for h in w2.history(plain) if nudge in h["text"]], "nudged for a reply that asks nothing")
    return "nudge once for 2 questions; none with an open question; none for a plain reply"


# ------------------------------------------------------------------------------------------------ runs


@scenario("V2-R1")
def r1(e):
    """Busy ticket: start saves the request (exit 2); footer on stderr, --json stdout parses; drained once, never two agents."""
    w = W(e, "V2-R1").init()
    w.agent("--silent 5")
    tid = w.ticket("Busy one", "step")
    first = w.j("run", "start", tid)
    rc, out, err = w.o("run", "start", tid, "--text", "please also use CHF", "--json", ok=False)
    j = json.loads(out)
    check(rc == 2 and j.get("pending") is True and j["holder"]["run"] == first["run"], f"busy start: rc={rc} {out!r}")
    # a person edits the ticket; the running agent's next orch command shows it on stderr, stdout stays clean JSON
    w.o("log", tid, "Marco says: ship on Friday")
    run_env = {"ORCH_RUN": first["run"], "ORCH_TICKET": tid, "ORCH_AGENT": "fake"}
    rc, out, err = w.o("ticket", "show", tid, "--json", env=run_env, by=None)
    check(isinstance(json.loads(out), dict), "stdout of a run command is not JSON")
    check("New on" in err and "ship on Friday" in err, f"no footer on stderr: {err!r}")
    check("New on" not in out, "footer leaked into stdout")
    rc, out, err = w.o("ticket", "show", tid, "--json", env=run_env, by=None)
    check("New on" not in err, "footer shown twice")
    w.wait_done(tid, 60)
    prompts = w.lines("prompt")
    check(len(prompts) == 2, f"expected two agent runs (one at a time), got {len(prompts)}")
    check(sum("please also use CHF" in p for p in prompts) == 1, "the saved request must reach exactly one run")
    check("please also use CHF" in prompts[1], "the saved request must come in the second run")
    pend = w.root / ".orch" / "run" / "pending" / f"{tid}.jsonl"
    items = [json.loads(x) for x in pend.read_text().splitlines()]
    check(len(items) == 1 and items[0].get("delivered_at"), f"pending items: {items}")


@scenario("V2-R2")
def r2(e):
    """Generic agent only: PATH without claude/codex; init -> Other -> fake; fresh runs; agent:<name>."""
    w = W(e, "V2-R2")
    for tool in ("claude", "codex"):
        check(not shutil.which(tool, path=w.env["PATH"]), f"{tool} is on the test PATH")
    py, ag = shlex.quote(sys.executable), shlex.quote(str(AGENT))
    # none found: yes to adding one, its name, its command (a plain init asks no name since ORCH-1862)
    rc, out = pty_run(["orch", "init"], w.root, {**e.env, **w.env}, ["y", "fake", f"{py} {ag} {{prompt}}"])
    check(rc == 0 and "fake" in out, f"orch init with Other: rc={rc} {out[-300:]!r}")
    got = w.o("config", "get", "workspace.agent", by=None)[1].strip()
    check(got == "fake", f"fake is not the chosen agent: {got!r}; init said {out[:900]!r}")
    rows = w.j("agents", by=None)
    chosen = [r for r in rows if r["chosen"]]
    check(len(chosen) == 1 and chosen[0]["name"] == "fake" and chosen[0]["adapter"] == "generic", f"agents: {chosen}")
    tid = w.ticket("Two runs", "a", "b")
    runs_ = []
    for _ in range(2):
        r = w.j("run", "start", tid)
        runs_.append(r)
        w.wait_done(tid)
    check(all(r["agent"] == "fake" and r["resumed"] is False and r["session"] is None for r in runs_), f"runs {runs_}")
    check(len(w.lines("prompt")) == 2 and all("Work on orch ticket" in p for p in w.lines("prompt")), "each run must start fresh from the ticket")
    t = w.load(tid)
    check(all(c["done"] for c in t["checklist"]), "the two runs did not finish the tasks")
    agent_by = {h["by"] for h in t["history"] if h["by"].startswith("agent:")}
    check(agent_by == {"agent:fake"}, f"agent actors: {agent_by}")
    check(not t.get("sessions"), f"a generic agent must leave no session: {t.get('sessions')}")
    argv = w.j("run", "argv", tid)["argv"]
    check("--resume" not in argv, f"argv {argv}")


@scenario("V2-R6")
def r6(e):
    """No tmux: --mode live falls back to one turn at a time, with the same run record."""
    w = W(e, "V2-R6", tmux=False).init()
    check(not shutil.which("tmux", path=w.env["PATH"]), "tmux is on the test PATH")
    w.agent("--silent 2", interactive=True)
    tid = w.ticket("No tmux here", "step")
    rc, out, err = w.o("run", "start", tid, "--mode", "live", "--json")
    r = json.loads(out)
    check(r["mode"] == "oneshot" and r["tmux"] is None, f"fallback result {r}")
    check("tmux" in err, f"no plain notice about tmux on stderr: {err!r}")
    c = w.wait_claim(tid)
    check(c["mode"] == "oneshot" and c["agent"] == "fake" and c["run"] == r["run"] and c["tmux"] is None, f"claim {c}")
    check(w.j("run", "status", tid)["running"] is True, "status does not show the run")
    w.wait_done(tid, 60)
    check(len(w.lines("prompt")) == 1, "one run expected")


@scenario("V2-R8")
def r8(e):
    """A silent agent past the lease keeps its claim; two takeovers of a dead claim -> one winner; pid-less never auto-taken."""
    w = W(e, "V2-R8", env={"ORCH_RUN_LEASE_SECONDS": "2"}).init()
    w.agent("--silent 9")
    tid = w.ticket("Quiet agent", "step")
    r = w.j("run", "start", tid)
    w.wait_claim(tid)
    time.sleep(4)  # the lease (2 s) has run out; the agent is still alive and silent
    st = w.j("run", "status", tid)
    check(st["state"] == "alive" and st["running"] is True, f"a silent live agent lost its claim: {st}")
    rc, out, err = w.o("run", "start", tid, "--json", ok=False)
    check(rc == 2 and len(w.lines("prompt")) == 1, f"a second agent started on a quiet ticket: rc={rc} prompts={len(w.lines('prompt'))}")
    check(w.claim(tid)["run"] == r["run"], "claim changed hands")
    w.wait_done(tid, 60)
    base = len(w.lines("prompt"))  # the request saved by the busy start above makes a second turn
    # a dead claim: two simultaneous takeovers, one winner
    dead = subprocess.Popen(["sh", "-c", "exit 0"])
    dead.wait()
    tid2 = w.ticket("Dead claim")
    w.o("run", "claim", tid2, "--pid", str(dead.pid), "--agent", "fake")
    check(w.j("run", "status", tid2)["state"] == "dead", "claim of a finished process should be dead")
    procs = [subprocess.Popen(["orch", "run", "claim", tid2, "--agent", "fake", "--by", f"agent:t{i}", "--json"], cwd=w.root,
                              env={**e.env, **w.env}, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for i in range(2)]
    codes = []
    for p in procs:
        p.communicate(timeout=60)
        codes.append(p.returncode)
    check(sorted(codes) == [0, 2], f"takeover of a dead claim: exit codes {codes} (want one winner)")
    # a claim without a process is only ever taken on request
    tid3 = w.ticket("Hand started")
    w.o("run", "claim", tid3, "--agent", "fake")
    st = wait_for(lambda: (s := w.j("run", "status", tid3))["state"] == "maybe-stale" and s, 20) or w.j("run", "status", tid3)
    check(st["state"] == "maybe-stale", f"pid-less claim after the lease: {st['state']}")
    rc, out, err = w.o("run", "claim", tid3, "--agent", "fake", "--json", ok=False)
    check(rc == 2, f"a pid-less claim was taken without --take-over (rc {rc})")
    rc, out, err = w.o("run", "start", tid3, "--json", ok=False)
    check(rc == 2 and len(w.lines("prompt")) == base, "run start must not take over a maybe-stale claim")
    rc, out, err = w.o("run", "claim", tid3, "--agent", "fake", "--take-over", "--json", ok=False)
    check(rc == 0, f"--take-over refused: {err!r}")


@scenario("V2-N1")
def n1(e):
    """orch needs rows: a core question, a fixture add-on row, the same row stale, a background add-on not running."""
    w = W(e, "V2-N1").init()
    addon = e.tmp / "addons" / "needs-addon"
    if addon.exists():
        shutil.rmtree(addon)
    shutil.copytree(NEEDS_FIXTURE, addon)
    rc, out, err = w.sh(["orch", "addon", "add", str(addon), "--yes"], timeout=600)
    check(rc == 0, f"addon add: {(err or out)[-300:]}")
    tid = w.ticket("Needs a person")
    w.o("ask", tid, "Go ahead?", "--option", "Yes", "--option", "No", "--recommend", "Yes")
    row = {"id": "needs-addon:r1", "source": "needs-addon", "kind": "needs-addon:thing", "ticket": None, "title": "Fixture",
           "text": "Look at this", "tone": "warn", "since": "2026-11-05T08:00:00Z"}
    (w.root / "rows.json").write_text(json.dumps([row]))
    rows = {r["id"]: r for r in w.j("needs", by=None)}
    ids = sorted(rows)
    check(any(i.startswith("core:q:") for i in ids), f"no core question row: {ids}")
    check(rows["needs-addon:r1"]["stale"] is False, "fresh row marked stale")
    check("core:down:needs-addon" in rows and rows["core:down:needs-addon"]["tone"] == "bad", f"no 'not running' row: {ids}")
    (w.root / "mode.txt").write_text("broken")
    # an answer a moment old stands while nothing it is about changed (ORCH-5741): the add-on's own folder changes
    own = w.root / ".orch" / "addons" / "needs-addon"
    own.mkdir(parents=True, exist_ok=True)
    (own / "changed").write_text("")
    rows = {r["id"]: r for r in w.j("needs", by=None)}
    check(rows["needs-addon:r1"]["stale"] is True, "a failing add-on's last rows must come back marked stale")
    text = w.o("needs", by=None)[1]
    check("not up to date" in text and "Needs you" in text, f"plain text of needs: {text!r}")


# ------------------------------------------------------------------------------------------------ sessions, live, crash


def fake_claude(e, w_name: str) -> tuple[Path, Path]:
    """A `claude` script that logs its arguments; it says 'no conversation' for --resume while the file `gone` exists."""
    d = e.tmp / "fakeclaude" / w_name
    d.mkdir(parents=True)
    calls = d / "calls.txt"
    f = d / "claude"
    f.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "--version" ]; then echo "2.0.0 (fake)"; exit 0; fi\n'
        f'printf "%s " "$@" | tr "\\n\\r" "  " >> {shlex.quote(str(calls))}; echo >> {shlex.quote(str(calls))}\n'
        f'if [ -e {shlex.quote(str(d / "gone"))} ] && printf "%s " "$@" | grep -q -- "--resume"; then\n'
        '  echo "No conversation found with session ID: x"; exit 1\nfi\n'
        'echo "ok"\n'
    )
    f.chmod(0o755)
    return d, calls


def _runs(calls) -> list[str]:
    """The fake tool's calls that were runs: `claude --help` (orch probes it for the permission flags) is not one."""
    return [ln for ln in calls.read_text().splitlines() if ln.strip() and not ln.startswith("--help")]


@scenario("V2-S1")
def s1(e):
    """Session resume and --fresh (fake claude): second run resumes by id, --fresh starts a new one, a vanished session starts fresh."""
    d, calls = fake_claude(e, "s1")
    w = W(e, "V2-S1", extra_bin=d).init()
    w.o("config", "set", "workspace.agent", "claude", by=None)
    tid = w.ticket("Continue me", "step")

    def last_call() -> list[str]:
        return _runs(calls)[-1].split()

    def run_once(*flags):
        n = len(_runs(calls)) if calls.exists() else 0
        r = w.j("run", "start", tid, *flags)
        w.wait_done(tid)
        return r, n

    r1_, _ = run_once()
    a = last_call()
    check(r1_["agent"] == "claude" and r1_["resumed"] is False and "--session-id" in a, f"first run: {' '.join(a)[:200]} ... {' '.join(a)[-300:]}")
    sid1 = a[a.index("--session-id") + 1]
    check(w.j("ticket", "show", tid)["sessions"][0]["id"] == sid1, "the session id was not recorded on the ticket")
    r2_, _ = run_once()
    a = last_call()
    check(r2_["resumed"] is True and a[:2] == ["-p", "--resume"] and a[2] == sid1, f"second run must resume {sid1}: {a}")
    r3_, _ = run_once("--fresh")
    a = last_call()
    check(r3_["resumed"] is False and "--session-id" in a and sid1 not in a, f"--fresh must not resume: {a}")
    sid2 = a[a.index("--session-id") + 1]
    check(sid2 != sid1 and w.j("ticket", "show", tid)["sessions"][0]["id"] == sid2, "the fresh session did not replace the old id")
    # the tool no longer knows the session: one fresh run with the same input, not a failure
    (d / "gone").write_text("")
    n = len(_runs(calls))
    w.j("run", "start", tid)
    w.wait_done(tid)
    new = _runs(calls)[n:]
    check(len(new) == 2 and "--resume" in new[0] and "--session-id" in new[1], f"lost session did not fall back to fresh: {new}")


@scenario("V2-L1")
def l1(e):
    """Live run in tmux (generic agent): prompt in, input pasted once when idle, attach shows it, stop ends it."""
    if not shutil.which("tmux", path=e.path):
        from lib import Skip
        raise Skip("tmux is not installed")
    w = W(e, "V2-L1", tmux=True).init()
    w.agent(interactive=True)
    tid = w.ticket("Live work", "step")
    r = w.j("run", "start", tid, "--mode", "live")
    check(r["mode"] == "live" and r["tmux"]["session"] == tid, f"live start: {r}")
    check(r["tmux"]["socket"] in w.tmux_sockets, f"tmux socket {r['tmux']['socket']} is not the one W cleans up")
    check(wait_for(lambda: w.lines("input"), 30), "the first prompt never reached the live agent")
    check("Live work" in w.lines("input")[0], f"first input {w.lines('input')[0]!r}")
    check(wait_for(lambda: (w.claim(tid) or {}).get("live", {}).get("state") == "idle", 20), "agent did not become idle (orch run done)")
    sent = json.loads(w.person("run", "send", tid, "Use CHF please", "--json")[1])
    check(wait_for(lambda: len(w.lines("input")) == 2, 20), f"sent text never arrived (send result {sent})")
    check("human:" in w.lines("input")[1] and w.lines("input")[1].endswith("Use CHF please"), f"second input {w.lines('input')[1]!r}")
    time.sleep(1.5)
    check(len(w.lines("input")) == 2, f"input arrived more than once: {w.lines('input')}")
    pend = (w.root / ".orch/run/pending" / f"{tid}.jsonl").read_text().splitlines()
    check(all(json.loads(x).get("delivered_at") for x in pend), "an input is still marked as waiting")
    seen = attach_watch(w, tid, b"Use CHF")
    check(b"Use CHF" in seen or b"got:" in seen, f"attach did not show the live session: {seen[-200:]!r}")
    st = w.o("run", "status", tid)[1]
    check("live session" in st, f"status of a live run: {st!r}")
    # stop ends the agent, the tmux session and the claim; the ticket stays
    w.o("run", "stop", tid)
    check(w.claim(tid) is None, "claim still there after stop")
    rc = subprocess.run(["tmux", "-L", r["tmux"]["socket"], "has-session", "-t", f"={tid}:"], capture_output=True, env=w.env).returncode
    check(rc != 0, "tmux session still exists after stop")
    check(not w.j("run", "status", tid)["running"], "status says running after stop")


@scenario("V2-T1")
def t1(e):
    """Crash recovery: a killed run leaves a dead claim; the next start takes it, input saved meanwhile arrives once."""
    w = W(e, "V2-T1").init()
    w.agent("--silent 60")
    tid = w.ticket("Survives a crash", "step")
    w.j("run", "start", tid)
    c = w.wait_claim(tid)
    w.person("run", "send", tid, "remember the VAT")
    for pid in (c["pid"], c["agent_pid"]):
        try:
            os.killpg(pid, signal.SIGKILL)
        except OSError:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    check(wait_for(lambda: w.j("run", "status", tid).get("state") == "dead", 15), f"claim of a killed run is not dead: {w.j('run', 'status', tid)}")
    text = w.o("run", "status", tid)[1]
    key = w.load(tid).get("key") or tid  # the next line names the ticket key, not the t_ id (ORCH-1876)
    check("ended without finishing" in text and f"orch run start {key}" in text, f"status text {text!r}")
    w.agent("", name="fake2")  # a working agent now
    r = w.j("run", "start", tid)  # no --take-over needed for a dead claim
    w.wait_done(tid)
    check(r["run"] != c["run"], "same run id after restart")
    check(w.load(tid)["checklist"][0]["done"], "the restarted run did not finish the task")
    prompts = [p for p in w.lines("prompt")]
    check(sum("remember the VAT" in p for p in prompts) == 1, f"saved input must arrive exactly once: {len(prompts)} prompts")


@scenario("V2-T2")
def t2(e):
    """Sub-ticket tree: children listed under the parent with counts; an agent finishes a child alone."""
    w = W(e, "V2-T2").init()
    w.agent()
    parent = w.ticket("Release 2")
    k1 = w.ticket("Write notes", "draft", parent=parent)
    k2 = w.ticket("Tag it", "tag", parent=parent)
    tree = w.o("ticket", "tree", parent)[1]
    check("Write notes" in tree and "Tag it" in tree and tree.index("Release 2") < tree.index("Write notes"), f"tree: {tree!r}")
    check("Sub-tickets: 0 of 2 closed" in w.o("ticket", "show", parent)[1], "ticket show lacks the sub-ticket count")
    w.j("run", "start", k1)
    w.wait_done(k1)
    check(w.load(k1)["checklist"][0]["done"] and not w.load(k2)["checklist"][0]["done"], "the agent touched the wrong ticket")
    check(w.load(k1).get("parent") == parent, "child lost its parent")
    rows = w.j("ticket", "list", "--all")
    kids = [t for t in rows if t.get("parent") == parent]
    check(len(kids) == 2, f"list does not show both children: {rows}")
    check(next(t for t in rows if t["id"] == parent)["children"] == {"total": 2, "closed": 0, "open": 2}, "list counts of the parent")


@scenario("V2-E1")
def e1_f2(e):
    """F2 end to end with the fake agent, in a folder with spaces and umlauts (R3.4, R2.1-R2.6, ORCH-2069): every
    `orch check done` evidence flag and the refusal without one; then ticket -> checklist -> the agent asks and works on
    while it waits (waiting_on) -> the person's answer starts it again -> it finishes with the answer -> Check -> Done."""
    w = W(e, "V2-E1", root=e.tmp / "v2" / "F2 Büro Übung").init()
    # evidence flags: no evidence is refused; each kind is kept on its item; a file in a spaced umlaut folder is copied
    flags = w.ticket("Belege prüfen", *(f"item {i}" for i in range(1, 8)))
    rc, _, err = w.o("check", "done", flags, "c1", ok=False, by="agent:fake")
    check(rc == 2 and err.startswith("Refused:") and "evidence" in err, f"done without evidence: rc={rc} {err!r}")
    check(not w.load(flags)["checklist"][0]["done"], "an item was checked without evidence")
    (w.root / "Berichte Ü").mkdir()
    (w.root / "Berichte Ü" / "Q4 Bericht.txt").write_text("Umsatz ok\n", encoding="utf-8")
    kinds = {"c1": ("--note", "read it twice"), "c2": ("--commit", "abc1234"), "c3": ("--url", "https://example.com/ü"),
             "c4": ("--pr", "https://github.com/o/r/pull/7"), "c5": ("--command", "pytest -q"),
             "c6": ("--file", "Berichte Ü/Q4 Bericht.txt")}
    for cid, (flag, value) in kinds.items():
        w.o("check", "done", flags, cid, flag, value, by="agent:fake")
    w.o("check", "record", flags, "c7", "--cmd", "echo ok", "--exit", "0", by="agent:fake")
    items = {c["id"]: c for c in w.load(flags)["checklist"]}
    for cid, (flag, value) in kinds.items():
        ev = items[cid]["evidence"]
        check(items[cid]["done"] and len(ev) == 1 and ev[0]["type"] == flag[2:], f"{flag} evidence on {cid}: {items[cid]}")
        check(flag == "--file" or ev[0]["ref"] == value, f"{flag} ref: {ev[0]}")
    copy = w.root / items["c6"]["evidence"][0]["ref"]
    check(copy.read_text(encoding="utf-8") == "Umsatz ok\n", f"evidence file not copied to {copy}")
    check(items["c7"]["evidence"][0]["type"] == "command" and not items["c7"]["done"], f"record: {items['c7']}")
    w.o("check", "done", flags, "c7", "--note", "the recorded run is it", by="agent:fake")
    check(all(c["done"] and c["evidence"] for c in w.load(flags)["checklist"]), "an item has no evidence")

    # the loop: the fake agent asks, finishes what does not wait for the answer, and stops (R2.6)
    question = "Soll der Brief heute raus?"
    w.agent(f"--ask {shlex.quote(question)}")
    tid = w.ticket("Kundenbrief Übersicht", "Entwurf schreiben", "nach der Antwort senden")
    w.j("run", "start", tid)
    w.wait_done(tid)
    t = w.load(tid)
    check(t["status"] == "waiting" and t["waiting_on"] == {"kind": "question", "ref": "q1"}, f"not waiting: {t['status']} {t.get('waiting_on')}")
    q = t["questions"][0]
    check(q["text"] == question and q["options"] == ["yes", "no"] and q["recommended"] == "yes" and q["answer"] is None, f"question {q}")
    c1, c2 = t["checklist"]
    check(c1["done"] and c1["evidence"] and not c2["done"], f"the agent did not work on while waiting: {t['checklist']}")
    rows = w.j("needs")
    check([(r["ticket"], r["kind"]) for r in rows] == [(tid, "question")], f"needs rows {rows}")
    rc, _, err = w.o("ticket", "status", tid, "review", ok=False, by="agent:fake")
    check(rc != 0, "the agent sent a ticket with an open question to Check")
    # the person's answer clears waiting_on and starts the agent again; it picks the answer up and finishes
    w.person("answer", tid, "q1", "no")
    check(w.load(tid)["waiting_on"] is None, "waiting_on not cleared by the answer")
    check(wait_for(lambda: w.load(tid)["status"] == "review" and not w.claim_file(tid).exists(), 40),
          f"the agent did not finish after the answer: {w.load(tid)['status']} {w.claim(tid)}")
    t = w.load(tid)
    check(all(c["done"] for c in t["checklist"]) and t["checklist"][1]["evidence"][0]["ref"] == "answer was no",
          f"the answer is not in the evidence: {t['checklist']}")
    check(len(w.lines("prompt")) == 2, f"two runs expected: {w.lines('prompt')}")
    w.person("ticket", "status", tid, "done")
    t = w.load(tid)
    texts = [h["text"] for h in t["history"]]
    check(t["status"] == "done" and "Asked q1, waiting" in texts and "Answered q1: no" in texts, f"history {texts}")
    return f"{len(kinds) + 1} evidence kinds; ask -> waiting -> answer -> 2nd run -> Check -> Done in {w.root.name!r}"


# ------------------------------------------------------------------------------------------------ servers


def _restart_relay(e):
    """Stop the local relay and start it again on the same port and data (what 'relay down for a while' is)."""
    rel = e.rel
    binary = rel.proc.args[0] if isinstance(rel.proc.args, list) else rel.proc.args
    port, aport = rel.url.rsplit(":", 1)[1], rel.admin_url.rsplit(":", 1)[1]
    env = {"PATH": e.path, "HOME": str(e.tmp / "home"), "LANG": "C.UTF-8", "ORCH_RELAY_DATA_DIR": str(rel.data),
           "ORCH_RELAY_MASTER_KEY_FILE": str(e.tmp / "relay-master.key"), "ORCH_RELAY_LISTEN": f"127.0.0.1:{port}",
           "ORCH_RELAY_ADMIN_LISTEN": f"127.0.0.1:{aport}", "ORCH_RELAY_ADMIN_TOKEN": rel.admin.token, "ORCH_RELAY_PUBLIC_ORIGIN": rel.url}
    return binary, env


@scenario("V2-P6", local_only=True)
def p6(e):
    """Relay down -> outbox -> resend the same bytes; billing and reports start keys -> two tickets (local relay)."""
    ids = e.relay_all()
    pil, rep = e.ws("Pilatus"), e.ws("Reports")
    binary, env = _restart_relay(e)
    old = e.rel.proc
    old.terminate()
    old.wait(timeout=15)
    try:
        r = e.orchj("Pilatus", "relay", "start", ids["Reports"], "billing-v2", "run the billing job")
        check(r.get("sent") is False, f"a start with the relay down must report sent=false: {r}")
        r2 = e.orchj("Pilatus", "relay", "start", ids["Reports"], "reports-v2", "run the weekly reports")
        check(len(e.orchj("Pilatus", "relay", "outbox")["waiting"]) == 2, "orch relay outbox does not list the waiting messages")
        files = sorted((pil / ".orch" / "outbox").glob("m_*.json"))
        check(len(files) == 2, f"outbox files: {[f.name for f in files]}")
        saved = {f.stem: f.read_bytes() for f in files}
        check(r["id"] in saved and r2["id"] in saved, "outbox lacks the message ids that were reported")
    finally:
        log = open(e.tmp / "relay2.log", "w")
        e.rel.proc = subprocess.Popen([binary], env=env, stdout=log, stderr=log, cwd=e.tmp)
        e.pids.append(e.rel.proc.pid)
    check(wait_http(e.rel.url + "/health", 30), "relay did not come back")
    res = e.orchj("Pilatus", "relay", "outbox", "--resend")
    check(sorted(res.get("sent", [])) == sorted(saved), f"resend result {res}")
    left = list((pil / ".orch" / "outbox").glob("m_*.json"))
    check(not left, f"outbox not empty after resend: {[f.name for f in left]} ({res})")
    got = {m["id"]: m for m in e.orchj("Reports", "relay", "inbox") if m["type"] == "start"}
    check(set(saved) <= set(got), f"Reports did not get both messages (same ids): {sorted(got)} vs {sorted(saved)}")
    for mid, raw in saved.items():
        sent_msg = json.loads(raw)
        check(got[mid]["body"] == sent_msg["body"] and got[mid]["created_at"] == sent_msg["created_at"], f"{mid}: resent bytes differ")
    again = e.orchj("Pilatus", "relay", "outbox", "--resend")
    check(not again.get("sent"), f"resend sent something twice: {again}")
    # allow both keys, then the two keys make two tickets
    for mid in saved:
        e.person_at_terminal("Reports", "relay", "allow", mid, "--once")
    made = {}
    for mid, raw in saved.items():
        done = e.orchj("Reports", "relay", "done", mid)
        made[json.loads(raw)["body"]["key"]] = done.get("ticket")
    check(all(made.values()) and len(set(made.values())) == 2, f"two start keys must make two tickets: {made}")
    for key, tid in made.items():
        t = json.loads((rep / ".orch" / "tickets" / f"{tid}.json").read_text())
        check((t.get("ext", {}).get("relay") or {}).get("start_key") == key, f"{tid} start_key: {t.get('ext')}")


def _stop(p) -> None:
    p.terminate()
    try:
        p.wait(timeout=15)
    except subprocess.TimeoutExpired:
        p.kill()


def _spawn(e, binary: str, env: dict, name: str):
    log = open(e.tmp / f"{name}.log", "w")
    p = subprocess.Popen([binary], env=env, stdout=log, stderr=log, cwd=e.tmp)
    e.pids.append(p.pid)
    return p


@scenario("V2-W2", local_only=True)
def w2(e):
    """Relay server alone and publish server alone each start from nothing and pass a smoke test, the other one absent."""
    bins = getattr(e, "bins", {})
    if not bins.get("relay") or not bins.get("publish"):
        from lib import Skip
        raise Skip("server binaries were not built for this run")
    base_env = {"PATH": e.path, "HOME": str(e.tmp / "home"), "LANG": "C.UTF-8"}
    # relay alone
    rd = e.tmp / "w2-relay"
    rd.mkdir()
    (e.tmp / "w2-relay.key").write_bytes(os.urandom(32))
    rp, ra = free_port(e.used_ports), free_port(e.used_ports)
    tok = "r" * 8 + os.urandom(12).hex()
    p = _spawn(e, bins["relay"], {**base_env, "ORCH_RELAY_DATA_DIR": str(rd), "ORCH_RELAY_MASTER_KEY_FILE": str(e.tmp / "w2-relay.key"),
                                   "ORCH_RELAY_LISTEN": f"127.0.0.1:{rp}", "ORCH_RELAY_ADMIN_LISTEN": f"127.0.0.1:{ra}",
                                   "ORCH_RELAY_ADMIN_TOKEN": tok, "ORCH_RELAY_PUBLIC_ORIGIN": f"http://127.0.0.1:{rp}"}, "w2-relay")
    try:
        check(wait_http(f"http://127.0.0.1:{rp}/health", 30), "relay alone did not start")
        w = W(e, "V2-W2R").init()
        a = http("POST", f"http://127.0.0.1:{ra}/admin/api/workspaces", {"X-Orch-Admin": tok}, {"name": "w2-alone", "description": "alone", "tags": ["w2"]})
        check(a.status == 201, f"relay admin add: {a}")
        j = a.json()
        w.o("addon", "add", "relay", "--yes", by=None, env={})
        w.person("relay", "connect", f"http://127.0.0.1:{rp}", "--workspace", j["id"], "--token", j["token"])
        who = w.j("relay", "whoami", by=None)
        check(who["id"] == j["id"], f"relay whoami {who}")
        act = {a["name"] for a in w.j("addon", "list", by=None) if a.get("active")}
        check("relay" in act and "publish" not in act, f"active add-ons in the relay-only workspace: {act}")
    finally:
        _stop(p)
    # publish alone
    pd = e.tmp / "w2-publish"
    pd.mkdir()
    pp, pa = free_port(e.used_ports), free_port(e.used_ports)
    tokp = "p" * 8 + os.urandom(12).hex()
    base = None
    for _ in range(100):
        b = free_port(e.used_ports)
        if b < 18980:
            base = b
            break
    q = _spawn(e, bins["publish"], {**base_env, "ORCH_PUBLISH_DATA_DIR": str(pd), "ORCH_PUBLISH_LISTEN": f"127.0.0.1:{pp}",
                                     "ORCH_PUBLISH_ADMIN_LISTEN": f"127.0.0.1:{pa}", "ORCH_PUBLISH_ADMIN_TOKEN": tokp,
                                     "ORCH_PUBLISH_PUBLIC_ORIGIN": f"http://127.0.0.1:{pp}", "ORCH_PUBLISH_MAX_FILE_MB": "2",
                                     "ORCH_PUBLISH_APP_PORTS": f"{base}-{base}"}, "w2-publish")
    try:
        check(wait_http(f"http://127.0.0.1:{pp}/health", 30), "publish alone did not start")
        w2_ = W(e, "V2-W2P").init()
        a = http("POST", f"http://127.0.0.1:{pa}/admin/api/workspaces", {"X-Orch-Admin": tokp},
                 {"name": "w2-pub-alone", "description": "alone", "tags": ["w2"], "rights": {"files": True, "apps": False, "permanent": False, "public": False}})
        check(a.status == 201, f"publish admin add: {a}")
        j = a.json()
        w2_.o("addon", "add", "publish", "--yes", by=None)
        w2_.o("publish", "connect", f"http://127.0.0.1:{pp}", "--workspace", j["id"], "--token", j["token"], by=None)
        (w2_.root / "hello.txt").write_text("hello from publish alone\n")
        act = {a["name"] for a in w2_.j("addon", "list", by=None) if a.get("active")}
        check("publish" in act and "relay" not in act, f"active add-ons in the publish-only workspace: {act}")
        r = w2_.j("publish", "file", str(w2_.root / "hello.txt"), by=None)
        check(r.get("link") or r.get("url"), f"publish file result {r}")
    finally:
        _stop(q)


# ------------------------------------------------------------------------------------------------ Focus
# Focus is the live page of every helper session, drawn by the dashboard. Its own add-on is thin: `orch focus open`
# prints the dashboard address of one ticket's session, `orch focus needs` gives the rows for `orch needs`.


def _focus_on(w: W, dashboard: bool = True):
    for name in ("focus", "dashboard") if dashboard else ("focus",):
        rc, out, err = w.sh(["orch", "addon", "add", name, "--yes"], timeout=600)
        check(rc == 0, f"addon add {name}: {(err or out)[-300:]}")
    if dashboard:
        w.e.cleanup.append(lambda: w.sh(["orch", "stop"]))
        w.o("start", by=None)  # core starts the dashboard, the page Focus shows in


@scenario("V2-F1")
def f1_focus_open(e):
    """`orch focus open <id> --no-open` prints the dashboard address of that ticket's session; nothing else is started."""
    w = W(e, "V2-F1").init()
    tid = w.ticket("Invoice export", "first step")
    _focus_on(w)
    dbase = w.j("dashboard", "status", by=None)["url"].rstrip("/")
    check(wait_http(dbase + "/"), "the dashboard did not come up")
    out = w.o("focus", "open", tid, "--no-open", by=None)[1].strip()
    check(out == f"{dbase}/#addon/focus/t/{tid}", f"focus open printed {out!r}, not the dashboard address of {tid}")
    as_json = w.j("focus", "open", tid, "--no-open", "--json", by=None)
    check(as_json == {"url": out}, f"focus open --json: {as_json}")
    key = w.load(tid)["key"]
    check(w.o("focus", "open", key.lower(), "--no-open", by=None)[1].strip() == out, "a ticket key does not open the same address")
    check(w.claim(tid) is None, "opening Focus started a run")
    for gone in ("start", "stop", "status", "serve", "view"):
        rc, _out, _err = w.o("focus", gone, by=None, ok=False)
        check(rc != 0, f"`orch focus {gone}` still exists")


@scenario("V2-F2")
def f2_focus_open_refusals(e):
    """`orch focus open` refuses a bad ticket id, and says how to turn the dashboard on when it is off."""
    w = W(e, "V2-F2").init()
    tid = w.ticket("Fence", "step")
    _focus_on(w, dashboard=False)
    rc, out, err = w.o("focus", "open", tid, "--no-open", by=None, ok=False)
    check(rc == 2 and "orch addon add dashboard" in (out + err), f"dashboard off: rc {rc} {(out + err)!r}")
    rc, out, err = w.sh(["orch", "addon", "add", "dashboard", "--yes"], timeout=600)
    check(rc == 0, f"addon add dashboard: {(err or out)[-300:]}")
    for bad in ("../../etc", "t_nope", "rm -rf"):
        rc, out, err = w.o("focus", "open", bad, "--no-open", by=None, ok=False)
        check(rc == 2 and "ticket id" in (out + err), f"{bad!r} was not refused: rc {rc} {(out + err)!r}")


@scenario("V2-F3")
def f3_focus_needs(e):
    """A live helper that waits for the person's OK shows as a focus:waiting row (and in `orch needs`); idle clears it."""
    from jsonschema import Draft202012Validator, FormatChecker

    if not shutil.which("tmux", path=e.path):
        raise Skip("tmux is not installed")
    w = W(e, "V2-F3", tmux=True).init()
    w.agent(interactive=True)
    tid = w.ticket("Live work", "step")
    _focus_on(w, dashboard=False)
    check(w.j("focus", "needs", by=None) == [], "a row without a waiting helper")
    r = w.j("run", "start", tid, "--mode", "live")
    check(r["mode"] == "live", f"live start: {r}")
    check(wait_for(lambda: (w.claim(tid) or {}).get("live", {}).get("state") == "idle", 40), "the live agent never became idle")
    run = w.claim(tid)["run"]
    w.o("run", "event", "--run", run, "--kind", "attention", by=None)
    rows = w.j("focus", "needs", by=None)
    check(any(x["kind"] == "focus:waiting" and x["ticket"] == tid for x in rows), f"focus needs rows {rows}")
    allneeds = w.j("needs", by=None)
    check(any(x["kind"] == "focus:waiting" and x["ticket"] == tid for x in allneeds), f"orch needs lacks the waiting helper: {allneeds}")
    sch = json.loads((e.repo / "contracts" / "needs.schema.json").read_text())
    errs = [f"{list(x.path)}: {x.message}" for x in Draft202012Validator(sch, format_checker=FormatChecker()).iter_errors(allneeds)]
    check(not errs, f"orch needs does not match needs.schema.json: {errs[:3]}")
    w.o("run", "event", "--run", run, "--kind", "idle", by=None)
    check(wait_for(lambda: not w.j("focus", "needs", by=None), 10), "the row did not clear on idle")
    w.o("run", "stop", tid)


@scenario("V2-F4")
def f4_type_into_the_terminal(e):
    """ORCH-2508: a person opens a live helper in the dashboard, shows its Terminal, clicks into the screen and types;
    the helper receives exactly that line, once. A real browser, the real sign-in, the real terminal bridge."""
    from scenarios_look import browser_half, find_node, find_pw_dir

    if not shutil.which("tmux", path=e.path):
        raise Skip("tmux is not installed")
    if not find_pw_dir() or not find_node(e.path):
        raise Skip("node + playwright not available (set PW_DIR to a node_modules folder)")
    w = W(e, "V2-F4", tmux=True).init()
    w.agent(interactive=True)
    tid = w.ticket("Live work", "step")
    _focus_on(w)
    r = w.j("run", "start", tid, "--mode", "live")
    check(r["mode"] == "live", f"live start: {r}")
    # The agent says idle as it starts, but orch types the start notice only once the screen is calm (runs_live
    # CALM_SECONDS): keys typed before it read the task can land on the notice's own line and be lost (ORCH-2697,
    # nightly 1 Dec). Wait until the task was read and the agent is idle again, as V2-L1 does.
    check(wait_for(lambda: w.lines("input"), 40), "the task never reached the live agent")
    check(wait_for(lambda: (w.claim(tid) or {}).get("live", {}).get("state") == "idle", 40), "the live agent never became idle")
    before = len(w.lines("input"))
    url = w.j("dashboard", "status", by=None)["url"].rstrip("/")
    launch = next((x["url"] for x in w.j("start", "--print-launch-url", by=None).get("launch") or [] if x.get("addon") == "dashboard"), "")
    check(url and "#launch=" in launch, "the dashboard did not start with a sign-in link")
    words = "typed in the browser 4711"
    got = browser_half(e, "dash_term_type.cjs", url, launch, tid, words)
    check(not got["errors"], f"typing into the terminal: {got}")
    check(wait_for(lambda: any(x.endswith(words) for x in w.lines("input")[before:]), 20),
          f"the helper never received what was typed: {w.lines('input')[before:]} ({got})")
    time.sleep(1.0)
    hits = [x for x in w.lines("input")[before:] if words in x]
    check(hits == [words], f"the typed line arrived changed or more than once: {hits}")
    w.o("run", "stop", tid)
    return "a click into the terminal types; the helper received the line once"


@scenario("V2-F5")
def f5_watch_only_sizes_the_terminal(e):
    """ORCH-2461: with typing off in Settings (watch only) the Terminal of a live helper still sizes the helper's
    screen to its pane, so the helper's wide screen (200 columns) is drawn for the pane and does not wrap there; no key
    goes. At 1440 (the pane beside the page) and at phone width. A real browser, sign-in and terminal bridge."""
    from scenarios_look import browser_half, find_node, find_pw_dir

    if not shutil.which("tmux", path=e.path):
        raise Skip("tmux is not installed")
    if not find_pw_dir() or not find_node(e.path):
        raise Skip("node + playwright not available (set PW_DIR to a node_modules folder)")
    w = W(e, "V2-F5", tmux=True).init()
    w.agent(interactive=True)
    tid = w.ticket("Live work", "step")
    _focus_on(w)
    w.o("config", "set", "focus.session_typing", "off", by=None)
    r = w.j("run", "start", tid, "--mode", "live")
    check(r["mode"] == "live", f"live start: {r}")
    check(wait_for(lambda: (w.claim(tid) or {}).get("live", {}).get("state") == "idle", 40), "the live agent never became idle")
    sock = (w.claim(tid) or {}).get("tmux", {}).get("socket") or w.tmux_sockets[0]

    def size_now() -> str:
        got = subprocess.run(["tmux", "-L", sock, "display-message", "-p", "-t", f"={tid}:", "#{window_width}x#{window_height}"],
                             capture_output=True, text=True, env=w.env, check=False)
        return got.stdout.strip()

    own = size_now()
    url = w.j("dashboard", "status", by=None)["url"].rstrip("/")
    seen, shots = [], os.environ.get("E2E_SHOTS", "")  # pictures of both widths for the PR (ORCH-2461)
    for width, height in ((1440, 900), (390, 844)):
        # a sign-in link works once: each browser gets its own
        launch = next((x["url"] for x in w.j("start", "--print-launch-url", by=None).get("launch") or [] if x.get("addon") == "dashboard"), "")
        check(url and "#launch=" in launch, "the dashboard did not start with a sign-in link")
        got = browser_half(e, "dash_term_watch.cjs", url, launch, tid, str(width), str(height), *([shots] if shots else []))
        check(not got["errors"], f"watching the terminal at {width}: {got}")
        last = got["sizes"][-1]
        check(last["cols"] < 200, f"the pane at {width} asked for the helper's own width or more: {got}")
        # the page closed: the window keeps the size until the bridge gives the helper its own size back
        now = size_now()
        check(now in (f"{last['cols']}x{last['rows']}", own), f"the helper's window is {now}, the page sized it {last} ({got})")
        seen.append(f"{width}: {last['cols']}x{last['rows']}")
    w.o("run", "stop", tid)
    return f"watch only sized the helper's screen to the pane (own {own}; {', '.join(seen)}); no key went"


# ------------------------------------------------------------------------------------------------ demo bugs (6 Nov)


@scenario("V2-S2")
def s2_dashboard_start_makes_tasks(e):
    """A dashboard `run.start` with a fake one-shot agent finishes at least one task (#135: Start used to stay 'working' forever)."""
    w = W(e, "V2-S2").init()
    w.agent()
    tid = w.ticket("Start from the dashboard", "first step", "second step")
    rc, out, err = w.sh(["orch", "addon", "add", "dashboard", "--yes"], timeout=600)
    check(rc == 0, f"addon add dashboard: {(err or out)[-300:]}")
    started = w.j("start", "--print-launch-url", by=None)
    w.e.cleanup.append(lambda: w.sh(["orch", "stop"]))
    dbase = w.j("dashboard", "status", by=None)["url"].rstrip("/")
    check(wait_http(dbase + "/"), "the dashboard did not come up")
    base, auth = page_signin(started, "dashboard")  # Start is the person's click: signed in, like a browser
    check(base == dbase, f"the sign-in link is not the dashboard: {base} vs {dbase}")
    r = http("POST", dbase + "/api/act", auth, {"op": "run.start", "args": {"ticket": tid}})
    check(r.status == 200, f"dashboard run.start: {r}")
    done = wait_for(lambda: [c for c in w.load(tid)["checklist"] if c.get("done")], 45)
    check(done, f"no task done 45 s after Start: {w.load(tid)['checklist']}; agent log: {w.lines('prompt')}")
    check(w.lines("prompt"), "the fake agent never got a prompt")
    w.wait_done(tid, 40)


OLD_REF = "142ec615ba554aae0f29efde8d9fcdcde794d1f8"  # the last orch before the add-on registry fixes of 6 Nov: add-ons dashboard + scheduler


def fetch_commit(repo: Path, ref: str) -> str:
    """"" when `ref` is in the clone, else why not, with git's own words. A CI checkout has no history, so a
    missing commit is fetched from origin."""

    def git(*args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}  # no password question: without a sign-in the fetch fails
        return subprocess.run(["git", "-C", str(repo), *args], env=env, capture_output=True, text=True, timeout=300)

    def there() -> bool:
        return git("cat-file", "-e", ref + "^{commit}").returncode == 0

    try:
        if there():
            return ""
        # --depth only in a clone that is already shallow: in a full clone it would cut that clone's history
        depth = ["--depth", "1"] if git("rev-parse", "--is-shallow-repository").stdout.strip() == "true" else []
        got = git("fetch", "--quiet", "--no-tags", *depth, "origin", ref)
        if there():
            return ""
    except (OSError, subprocess.TimeoutExpired) as ex:
        return str(ex)
    return " ".join(got.stderr.split())[-300:] or f"git fetch ended with {got.returncode}"


@scenario("V2-U1", slow=True, local_only=True)
def u1_upgrade_from_old_orch(e):
    """Old orch (pinned commit, installed the way the old installer did) with dashboard + scheduler, then the current install.sh:
    `orch start` starts the add-ons, `orch update` works, `orch addon add focus --yes` works, and the old scheduler entry
    is skipped plainly (automation is added with `orch addon add automation --yes`)."""
    why = fetch_commit(e.repo, OLD_REF)
    if why:
        why = f"not an upgrade fault: the old commit {OLD_REF} is not in this clone and git could not fetch it: {why}"
        check(not os.environ.get("CI"), why)  # in CI a skip would turn the run green without the upgrade check
        raise Skip(why)
    real = os.environ.get("E2E_REAL_HOME") or str(Path.home())
    # a TEST install: workspace + ORCH_HOME under <real home>/.orch-test (like lane C's test network), outside any git folder
    ubase = Path(real) / ".orch-test" / f"e2e-u1-{os.getpid()}"
    ohome = ubase / "home"
    ohome.mkdir(parents=True)
    import shutil as _sh
    e.cleanup.append(lambda: _sh.rmtree(ubase, ignore_errors=True))
    tools, ubin = e.tmp / "u1-uvtools", e.tmp / "u1-bin"
    ubin.mkdir()
    old_env = {"UV_TOOL_DIR": str(tools), "UV_TOOL_BIN_DIR": str(ubin), "ORCH_HOME": str(ohome),
               "ORCH_REPO": "file://" + str(e.repo), "ORCH_REF": OLD_REF}
    w = W(e, "V2-U1", extra_bin=ubin, env=old_env, root=ubase / "ws")
    w.env["PATH"] += os.pathsep + "/usr/bin" + os.pathsep + "/bin"  # git's submodule scripts and install.sh need uname, sed, curl ...
    # 1) the old install.sh does exactly this: uv tool install --reinstall git+<repo>@<ref>#subdirectory=workspace
    rc, out, err = w.sh(["uv", "tool", "install", "--reinstall", f"git+file://{e.repo}@{OLD_REF}#subdirectory=workspace"], timeout=900)
    check(rc == 0, f"old orch install: {(err or out)[-300:]}")
    rc, out, err = w.sh(["orch", "init"])  # the old orch has no --yes
    check(rc == 0, f"old orch init: {(err or out)[-300:]}")
    for name in ("dashboard", "scheduler"):
        rc, out, err = w.sh(["orch", "addon", "add", name, "--yes"], timeout=900)
        check(rc == 0, f"old orch: addon add {name}: {(err or out)[-300:]}")
    # 2) the current installer, from this checkout (the way a user upgrades), same machine folders
    new_env = {"ORCH_REPO": str(e.repo), "ORCH_INSTALL_KIND": "test"}
    new_env_all = {**new_env, "ORCH_REF": ""}
    rc, out, err = w.sh(["sh", str(e.repo / "install.sh")], env=new_env_all, timeout=900)
    check(rc == 0, f"current install.sh: {(err or out)[-400:]}")
    text = out + err
    check("Traceback" not in text, f"install.sh printed a traceback: {text[-400:]}")
    # 3) the work folder starts, updates and gets a new add-on
    rc, out, err = w.sh(["orch", "start"], env=new_env_all, timeout=300)
    check(rc == 0, f"orch start after the upgrade: {(err or out)[-300:]}")
    dbase = w.j("dashboard", "status", by=None, env=new_env_all)["url"].rstrip("/")
    check(wait_http(dbase + "/"), "the dashboard add-on did not start after the upgrade")
    rc, out, err = w.sh(["orch", "update"], env=new_env_all, timeout=900)
    check(rc == 0 and "Traceback" not in out + err, f"orch update: {(err or out)[-400:]}")
    rc, out, err = w.sh(["orch", "addon", "add", "focus", "--yes"], env=new_env_all, timeout=900)
    check(rc == 0, f"addon add focus after the upgrade: {(err or out)[-300:]}")
    rc, out, err = w.sh(["orch", "addon", "add", "automation", "--yes"], env=new_env_all, timeout=900)
    check(rc == 0, f"addon add automation after the upgrade: {(err or out)[-300:]}")
    rows = w.j("addon", "list", by=None, env=new_env_all)
    on = {r["name"] for r in rows if r.get("active")}
    check({"dashboard", "focus", "automation"} <= on, f"active add-ons after the upgrade: {sorted(on)}")
    check("scheduler" not in on, f"the old scheduler is still listed as on: {sorted(on)}")


# ------------------------------------------------------------------------------------------------ copies cleanup (B12)


@scenario("G1-CLEAN")
def g1_clean(e):
    """Separate copies are always taken back: two runs -> two copies -> Done -> count 0, folders and branches gone;
    a run killed and its ticket deleted -> the next `orch start` removes the copy."""
    w = W(e, "G1-CLEAN").init()
    w.sh(["git", "config", "user.email", "e2e@localhost"], check_rc=True)
    w.sh(["git", "config", "user.name", "e2e"], check_rc=True)
    w.sh(["git", "add", "-A"], check_rc=True)
    w.sh(["git", "commit", "-q", "--allow-empty", "-m", "init"], check_rc=True)  # orch's files stay out of git
    w.agent("--silent 4")
    w.person("config", "set", "workflow.copies", "always")  # more copies is a person's choice (ORCH-5172)
    reg = w.root / ".orch" / "run" / "worktrees.json"

    def listed() -> list[str]:
        try:
            return sorted(json.loads(reg.read_text())["tickets"])
        except (OSError, ValueError, KeyError):
            return []

    def branches() -> list[str]:
        return w.sh(["git", "branch", "--list", "orch/*", "--format=%(refname:short)"])[1].split()

    a, b = w.ticket("First change"), w.ticket("Second change")
    for t in (a, b):
        w.j("run", "start", t)
    check(listed() == sorted([a, b]), f"two copies expected in the registry, got {listed()}")
    folders = [Path(w.claim(t)["folder"]) for t in (a, b)]
    check(all(f.is_dir() and f != w.root for f in folders), f"copy folders: {folders}")
    check(len(branches()) == 2, f"branches {branches()}")
    for t in (a, b):
        w.wait_done(t)
        w.person("ticket", "status", t, "done")
    # the copy is taken back by a detached sweep after Done (like after a start): give it a moment
    check(wait_for(lambda: listed() == [] and not any(f.exists() for f in folders) and branches() == [], 40),
          f"after Done: registry {listed()}, folders {[f.exists() for f in folders]}, branches {branches()}")
    # crash case: the agent is killed, the ticket is deleted, the next `orch start` takes the copy back
    c = w.ticket("Crashing change")
    w.agent("--silent 60", name="slow")
    w.j("run", "start", c)
    claim = w.wait_claim(c)
    folder = Path(w.claim(c)["folder"])
    check(folder.is_dir() and listed() == [c], f"copy of the crashing ticket: {folder} {listed()}")
    os.kill(claim["agent_pid"], signal.SIGKILL)  # the PID the claim recorded: nothing else
    w.wait_done(c)
    (w.root / ".orch" / "tickets" / f"{c}.json").unlink()
    w.o("start", "--no-open", by=None)  # a start only schedules the (detached) sweep: give it a moment
    check(wait_for(lambda: listed() == [] and not folder.exists(), 40), f"the next start left the copy: {listed()}")
    rc, out, _ = w.o("copy", "clean", "--json", by=None)
    check(json.loads(out)["copies"] == 0, f"copies left: {out}")
