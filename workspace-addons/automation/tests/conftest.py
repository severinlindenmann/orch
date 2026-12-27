import json
import os
import stat
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

# The shared process helper lives in core; expose it in this add-on's standalone test env.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "workspace" / "src"))

# No test may touch the real ~/.orch-tool: autouse private HOME/ORCH_HOME + a session guard (shared helper).
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from _orch_test_guard import check_real_home, isolated_orch_home  # noqa: F401

SCHEMA = Path(__file__).resolve().parents[1] / "src" / "orch_automation" / "ext.schema.json"

FAKE_ORCH = """#!{py}
import fcntl, json, sys, os
from pathlib import Path
root = Path.cwd()
# Like core: one writer at a time (a lock), and a ticket file is replaced whole (temp file + rename), so a reader in
# another thread or process never sees it half written (ORCH-489: flaky test_scripts on CI)
_lock = open(root / "fake-orch.lock", "a")
fcntl.flock(_lock, fcntl.LOCK_EX)
args = [a for a in sys.argv[1:] if a != "--json"]
by = None
if "--by" in args:
    i = args.index("--by"); by = args[i + 1]; del args[i:i + 2]
with open(root / "calls.jsonl", "a") as f:
    f.write(json.dumps({{"args": args, "by": by}}) + "\\n")
tdir = root / ".orch" / "tickets"
def load(i): return json.loads((tdir / (i + ".json")).read_text())
def save(t):  # like core: every write moves the revision on (the --if-revision checks below see it)
    if isinstance(t.get("revision"), int): t["revision"] += 1
    p = tdir / (t["id"] + ".json"); tmp = p.with_name(p.name + ".%d.tmp" % os.getpid())
    tmp.write_text(json.dumps(t)); os.replace(tmp, p)
def note(t, text): t.setdefault("history", []).append({{"by": by, "text": text}})
if args[:2] == ["ticket", "list"]:
    ts = [json.loads(p.read_text()) for p in sorted(tdir.glob("t_*.json"))]
    if "--all" not in args: ts = [t for t in ts if t.get("status") not in ("done", "dropped")]
    if "--ext" in args: ts = [t for t in ts if args[args.index("--ext") + 1] in (t.get("ext") or {{}})]
    print(json.dumps(ts))
elif args[:2] == ["ticket", "show"]:
    if not (tdir / (args[2] + ".json")).exists(): sys.exit(2)
    print(json.dumps(load(args[2])))
elif args[:2] == ["addon", "list"]:
    print(json.dumps([{{"name": "automation", "active": not (root / "inactive").exists()}},
                      {{"name": "relay", "active": not (root / "relay-off").exists()}}]))
elif args[0] == "wait" and "--clear" in args:
    t = load(args[1]); t["waiting_on"] = None; note(t, "Wait cleared"); save(t); print("{{}}")
elif args[:2] == ["diag", "tickets"]:
    p = root / "diag-tickets.json"
    print(p.read_text() if p.exists() else json.dumps({{"opened": []}}))
    if p.exists(): p.unlink()
elif args[:3] == ["relay", "webhook", "check"]:  # ORCH-4404: check.json says core's verdict for the call
    (root / "check-stdin.txt").write_text(sys.stdin.read())
    p = root / "check.json"
    if (root / "check-fails").exists(): sys.exit(2)
    print(p.read_text() if p.exists() else json.dumps({{"checked": False}}))
elif args[:3] == ["relay", "webhook", "released"] and "--started" in args:
    p = root / "released.json"; mid = args[args.index("--started") + 1]
    p.write_text(json.dumps([r for r in json.loads(p.read_text()) if r["message"] != mid])); print("{{}}")
elif args[:3] == ["relay", "webhook", "released"]:
    p = root / "released.json"
    print(p.read_text() if p.exists() else "[]")
elif args[:2] == ["relay", "inbox"] and "--since" in args:
    p = root / "since.json"
    print(p.read_text() if p.exists() else json.dumps({{"next": int(args[args.index("--since") + 1]), "items": []}}))
elif args[:2] == ["relay", "pickups"] and "--started" in args:
    p = root / "pickups.json"; rows = json.loads(p.read_text())
    mid = args[args.index("--started") + 1]
    for r in rows:
        if r["id"] == mid and "--run" in args: r["run"] = args[args.index("--run") + 1]
        if r["id"] == mid and "--not-started" in args: r["not_started"] = args[args.index("--not-started") + 1]
    p.write_text(json.dumps(rows)); print("{{}}")
elif args[:2] == ["relay", "pickups"]:
    p = root / "pickups.json"
    rows = json.loads(p.read_text()) if p.exists() else []
    print(json.dumps([r for r in rows if "--waiting" not in args or not (r.get("run") or r.get("not_started"))]))
elif args[:2] == ["relay", "inbox"]:
    p = root / "inbox.json"
    print(p.read_text() if p.exists() else "[]")
elif args[0] == "wait" and "--until" in args:
    t = load(args[1]); t["waiting_on"] = {{"kind": "time", "until": args[args.index("--until") + 1]}}
    t["status"] = "waiting"; note(t, "Waiting"); save(t); print("{{}}")
elif args[:2] == ["relay", "done"]:
    s = root / "seen.json"
    seen = json.loads(s.read_text()) if s.exists() else []
    s.write_text(json.dumps(seen + [args[2]]))
    t = root / "done-tickets.json"
    print(json.dumps({{"ticket": json.loads(t.read_text()).get(args[2])}}) if t.exists() else "{{}}")
elif args[:2] == ["ticket", "new"]:
    n = len(list(tdir.glob("*.json"))) + 1
    # like core: the texts on stdin and the answer are UTF-8, whatever this computer's code page is (ORCH-5450)
    texts = json.loads(sys.stdin.buffer.read().decode("utf-8")) if "--texts-stdin" in args else {{"title": args[2]}}
    t = {{"id": "t_new%03d" % n, **texts, "status": "open",
         "created_at": "2026-11-01T00:00:00Z", "history": []}}
    if "--parent" in args: t["parent"] = args[args.index("--parent") + 1]
    for i, a in enumerate(args):
        if a == "--ext": k, _, v = args[i + 1].partition("="); t.setdefault("ext", {{}})[k] = json.loads(v)
    save(t); sys.stdout.reconfigure(encoding="utf-8"); print(json.dumps(t, ensure_ascii=False))
elif args[:2] == ["people", "may-start"]:  # ORCH-1161: may-start.json says no when a test writes it
    p = root / "may-start.json"
    print(p.read_text() if p.exists() else json.dumps({{"ok": True, "why": None}}))
elif args[:2] == ["ticket", "attach"]:
    want, d = args[args.index("--name") + 1], tdir / args[2] / "artifacts"
    d.mkdir(parents=True, exist_ok=True)
    (stem, dot, end), n, name = want.rpartition("."), 1, want
    while (d / name).exists():  # like core: a taken name gets a number
        n += 1; name = "%s (%d).%s" % (stem, n, end)
    data = sys.stdin.read()
    (d / name).write_text(data)
    (root / "attached.txt").write_text(name + chr(10) + data)
    print(json.dumps({{"name": name}}))
elif args[:2] == ["ticket", "status"]:
    t = load(args[2]); t["status"] = args[3]; note(t, "Status"); save(t); print(json.dumps(t))
elif args[:1] == ["ext"] and load(args[2]).get("status") in ("done", "dropped") and (root / "closed-refuses").exists():
    # like core for a helper on a closed ticket (#1771): its own words, never a bare failure
    print(json.dumps({{"error": "This ticket is closed, so the agent can't change it."}})); sys.exit(2)
elif args[:2] == ["ext", "set"]:
    t = load(args[2])
    if "--if-revision" in args and t.get("revision") != int(args[args.index("--if-revision") + 1]):
        sys.exit(2)
    ext, new = t.setdefault("ext", {{}}), json.loads(args[4])
    # like core: merged with what is there, unless --replace (the whole block)
    cur = ext.get(args[3], {{}})
    ext[args[3]] = new if "--replace" in args else {{**cur, **new}}
    # like core (ORCH-5040): the add-on itself changed only fields its schema marks as bookkeeping = no history line
    marked = {{k for k, v in json.loads(Path({schema!r}).read_text())["properties"].items() if v.get("x-orch-bookkeeping")}}
    if by != "agent:automation" or not {{k for k in {{*cur, *ext[args[3]]}} if cur.get(k) != ext[args[3]].get(k)}} <= marked: note(t, "Set ext")
    save(t); print("{{}}")
elif args[:2] == ["ext", "unset"]:
    t = load(args[2])
    if "--if-revision" in args and t.get("revision") != int(args[args.index("--if-revision") + 1]):
        sys.exit(2)
    t.get("ext", {{}}).pop(args[3], None); note(t, "Unset ext"); save(t); print("{{}}")
elif args[:2] == ["run", "start"]:
    tid = args[2]
    if (root / ".orch" / "run" / "paused.json").exists() and not (by or "").startswith("human:"):  # like core (R8.6)
        print(json.dumps({{"error": "Automation is paused in this workspace. Turn it back on with: orch resume."}})); sys.exit(2)
    if (root / "noagent").exists():
        print(json.dumps({{"error": "No agent found; set one later: orch config set workspace.agent <name>"}})); sys.exit(2)
    if (root / ("capped-" + tid)).exists():
        print(json.dumps({{"error": "This ticket already ran 20 times on its own today; start it yourself or wait until tomorrow."}})); sys.exit(2)
    if (root / ("held-" + tid)).exists():  # like core when Monitor says new helpers wait (ORCH-4047 hold)
        t = load(tid); t["status"] = "waiting"
        t["waiting_on"] = {{"kind": "external", "ref": "Monitor: Processor overloaded", "hold": "monitor", "was": "ready"}}
        save(t)
        print(json.dumps({{"error": "Not started: Monitor: Processor overloaded: new helpers wait: This computer load_per_core 1.1"}})); sys.exit(2)
    if (root / ("lined-" + tid)).exists():  # like core since ORCH-4807: held, and in line
        t = load(tid); t["status"] = "waiting"
        t["waiting_on"] = {{"kind": "external", "ref": "Monitor: Processor overloaded", "hold": "monitor", "was": "ready"}}
        save(t)
        print(json.dumps({{"error": "ORCH-1 waits in line: Monitor: Processor overloaded.", "pending": True}})); sys.exit(2)
    if (root / ("busy-" + tid)).exists():
        print(json.dumps({{"error": "An agent is already working on this ticket.", "pending": "--text" in args}})); sys.exit(2)
    log = ".orch/run/logs/" + tid + "-r1.log"
    (root / log).parent.mkdir(parents=True, exist_ok=True)
    (root / log).write_text("x")
    print(json.dumps({{"run": "r_1", "agent": "fake", "resumed": False, "log": log}}))
elif args[:2] == ["run", "tend"]:  # ORCH-4298: the wakes pass; tend-wakes.json says what core started
    p = root / "tend-wakes.json"
    print(p.read_text() if p.exists() else json.dumps({{"paused": False, "actions": [], "queue": []}}))
elif args[:2] == ["chat", "id"]:
    cf, lf = root / "chat-ticket", root / "space-leads"
    out = {{"ticket": cf.read_text().strip(), "paused": (root / "chat-paused").exists()}} if cf.exists() else {{"ticket": None}}
    print(json.dumps({{**out, "leads": json.loads(lf.read_text()) if lf.exists() else []}}))
elif args[:2] == ["run", "to-read"]:  # core's one list (orch.toread), read from the files the tests lay down:
    # pending-<ticket> a person's waiting words, pickups.json a workspace's texts, toread.json what was taken here
    f, val = root / "toread.json", lambda k: args[args.index(k) + 1]
    mine = json.loads(f.read_text()) if f.exists() else {{}}
    OFF = "the ticket's automation is switched off here"
    pk = root / "pickups.json"; texts = json.loads(pk.read_text()) if pk.exists() else []
    if "--take" in args:
        mid, kind, note = val("--take"), val("--kind"), sys.stdin.read()
        seenf = root / "seen.json"; seen = json.loads(seenf.read_text()) if seenf.exists() else []
        tid = val("--ticket") if "--ticket" in args else None
        if kind == "peer_task":
            t = root / "done-tickets.json"; tid = json.loads(t.read_text()).get(mid) if t.exists() else None
        if tid and "p_" + mid[2:] not in mine.get(tid, {{}}):
            mine.setdefault(tid, {{}})["p_" + mid[2:]] = {{"kind": kind, "msg": mid, "noted": bool(note), "phone": "--phone" in args}}
            if note: t = load(tid); note_ = t.setdefault("history", []).append({{"by": "agent:automation", "text": note}}); save(t)
            f.write_text(json.dumps(mine))
        if kind == "webhook_released":
            p = root / "released.json"
            p.write_text(json.dumps([r for r in json.loads(p.read_text()) if r["message"] != mid]))
        elif kind in ("peer_task", "webhook"):
            seenf.write_text(json.dumps(seen + [mid] + [args[i + 1] for i, a in enumerate(args) if a == "--also"]))
        print(json.dumps({{"ticket": tid}}))
    elif "--mark" in args:
        tid, ids, spent = val("--mark"), val("--ids").split(","), []
        for i in ids:
            w = mine.setdefault(tid, {{}}).setdefault(i, {{}}); person = w.get("kind") in (None, "phone_text")
            if "--wake" in args: w["kind"] = val("--wake"); continue
            st = val("--as"); run = val("--run") if "--run" in args else "already running"
            why = val("--why") if "--why" in args else "not started"
            if st == "began":
                if w.pop("run", None) and not w.pop("held", None): w["n"] = w.get("n", 0) + 1
                w["began"] = True
            elif st in ("taken", "held", "reading"):
                w["run"] = run
                if st == "held" and person: w["held"] = True
            elif st == "queued": w.pop("kind", None)
            elif st == "failed" and person:
                w.pop("kind", None); w["n"] = w.get("n", 0) + 1
                if w["n"] == 3: spent.append(i)
            elif st in ("failed", "no"): w["no"] = why
            for r in texts:
                if "p_" + r["id"][2:] != i or st == "began": continue
                if st in ("taken", "held", "reading"): r["run"] = run; r.pop("not_started", None)
                else: r["not_started"] = OFF if st == "off" else why
        f.write_text(json.dumps(mine)); pk.write_text(json.dumps(texts))
        print(json.dumps({{"ids": ids, "spent": spent}}))
    else:
        out, relay = {{}}, "--relay" in args
        chats = [(root / "chat-ticket").read_text().strip()] if (root / "chat-ticket").exists() else []
        chats += json.loads((root / "space-leads").read_text()) if (root / "space-leads").exists() else []
        def ended(t): return (root / ("ended-" + t)).exists()
        def put(t, i, kind, **more): out.setdefault(t, []).append({{"id": i, "kind": kind, **more}})
        for p in sorted(root.glob("pending-*")):
            t = p.name[8:]; sh = root / ("stop-held-" + t)
            stopped = json.loads(sh.read_text()) if sh.exists() else []
            for i in json.loads(p.read_text()):
                w = mine.get(t, {{}}).get(i, {{}})
                n = w.get("n", 0) + bool(w.get("run") and not w.get("held"))
                if not ended(t) or (isinstance(stopped, list) and i in stopped) or n >= 3: continue
                if not w.get("run") or w.get("held") or t in chats: put(t, i, w.get("kind") or "queued", phone=True)
        for r in texts if relay else []:
            if not r.get("run") and not r.get("hold") and r.get("not_started") in (None, OFF):
                put(r["ticket"], "p_" + r["id"][2:], "peer_text", off=bool(r.get("not_started")))
        for t, es in mine.items():
            for i, w in es.items():
                k = w.get("kind")
                if k is None or w.get("run") or w.get("no") or (k != "phone_ticket" and k != "phone_text" and not relay): continue
                if k != "phone_text" or i not in [x["id"] for x in out.get(t, [])]:
                    put(t, i, k, noted=w.get("noted"), began=w.get("began", False), phone=w.get("phone") or k == "phone_text")
        print(json.dumps([{{"ticket": t, "running": not ended(t) and any(x["kind"] not in ("webhook", "peer_task", "phone_ticket") for x in v), "prepare": (root / ("prepares-" + t)).exists(),
                           "run": "", "items": v}} for t, v in out.items()]))
elif args[:2] == ["run", "status"]:
    d = {{"ticket": args[2], "running": not (root / ("ended-" + args[2])).exists()}}
    pq = root / ("pending-" + args[2])
    if pq.exists(): d["human_pending_ids"] = json.loads(pq.read_text())
    if (root / ("prepares-" + args[2])).exists(): d["claim"] = {{"run": "r_prep", "prepare": True}}
    sh = root / ("stop-held-" + args[2])
    if sh.exists(): d["stop_held_ids"] = json.loads(sh.read_text())
    print(json.dumps(d))
elif args[0] == "ask" and "--take-back" in args:  # like core: the question is settled with the reason
    t = load(args[1]); qid = args[args.index("--take-back") + 1]
    reason = [a for a in args[2:] if not a.startswith("--") and a != qid][0]
    for q in t.get("questions", []):
        if q["id"] == qid and q["answer"] is None:
            q["answer"] = "Taken back: " + reason; q["taken_back"] = {{"by": by, "reason": reason}}
    if t.get("status") == "waiting" and not any(q["answer"] is None for q in t.get("questions", [])):
        t["status"], t["waiting_on"] = "ready", None  # like core: a ticket that waited only on it stops waiting
    note(t, "Taken back: " + reason); save(t); print("{{}}")
elif args[0] == "ask":
    t = load(args[1]); qs = t.setdefault("questions", [])
    q = {{"id": "q%d" % (len(qs) + 1), "text": args[2], "answer": None,
         "kind": args[args.index("--kind") + 1], "options": [args[i + 1] for i, a in enumerate(args) if a == "--option"],
         "facts": [args[i + 1] for i, a in enumerate(args) if a == "--fact"]}}
    qs.append(q); t["status"] = "waiting"; save(t); print(json.dumps(q))
elif args[0] == "log":
    t = load(args[1]); t.setdefault("history", []).append({{"by": by, "text": args[2]}}); save(t); print("{{}}")
elif args[0] == "answer" and (root / "fail-answer").exists():
    sys.exit(2)
elif args[0] == "answer":
    print("{{}}")
else:
    sys.exit(2)
"""


def T(h=0, m=0, d=4):
    return datetime(2026, 11, d, h, m, tzinfo=UTC)


@pytest.fixture
def set_tz():
    """Set this process's zone ($TZ + tzset) for one test; the previous zone is restored afterwards."""
    import os
    import time

    old = os.environ.get("TZ")

    def set_(name: str) -> None:
        os.environ["TZ"] = name
        time.tzset()

    yield set_
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


@pytest.fixture
def ws(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    (root / ".orch" / "tickets").mkdir(parents=True)
    (root / ".orch" / "addons" / "automation").mkdir(parents=True)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    orch = bin_ / "orch"
    orch.write_text(FAKE_ORCH.format(py=sys.executable, schema=str(SCHEMA)))
    orch.chmod(orch.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("ORCH_BIN", str(orch))
    # the loop started in the background (`python -m orch_automation ... run`) imports core like an install does
    core = str(Path(__file__).resolve().parents[3] / "workspace" / "src")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(p for p in (core, os.environ.get("PYTHONPATH")) if p))
    return root


def add_ticket(root: Path, tid: str, **kw):
    t = {
        "schema": "orch.ticket/1",
        "id": tid,
        "title": "T " + tid,
        "status": "open",
        "revision": 1,
        "created_at": "2026-11-01T00:00:00Z",
        "updated_at": "2026-11-01T00:00:00Z",
        "checklist": [],
        "refs": [],
        "questions": [],
        "history": [],
    }
    t.update(kw)
    (root / ".orch" / "tickets" / f"{tid}.json").write_text(json.dumps(t))
    return t


def calls(root: Path):
    p = root / "calls.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def runs_started(root: Path):
    """Ticket ids `orch run start` was called for, in order."""
    return [c["args"][2] for c in calls(root) if c["args"][:2] == ["run", "start"]]


# --- No server outlives its test (0909 leak fix) ------------------------------------------------
# Every `python -m orch_automation` process the tests start is recorded through its Popen handle and killed
# at teardown by its exact PID (it is our own child, never a pid read from a file). At the end of the
# session any such process still alive fails the run.
_STARTED: list = []


@pytest.fixture(autouse=True)
def _reap_started_servers(monkeypatch):
    import contextlib
    import os
    import signal
    import subprocess

    real = subprocess.Popen

    class Recording(real):
        def __init__(self, args, *a, **kw):
            super().__init__(args, *a, **kw)
            if isinstance(args, (list, tuple)) and "orch_automation" in [str(x) for x in args]:
                _STARTED.append(self)

    monkeypatch.setattr(subprocess, "Popen", Recording)
    before = len(_STARTED)
    yield
    for p in _STARTED[before:]:
        if p.poll() is None:
            try:
                os.kill(p.pid, signal.SIGKILL)
            except OSError:
                pass
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.wait(timeout=10)


def pytest_sessionfinish(session, exitstatus):
    check_real_home(session)
    alive = [p.pid for p in _STARTED if p.poll() is None]
    if alive:
        print(f"\nLEAK: orch_automation servers started by the tests are still alive: {alive}")
        session.exitstatus = 1
