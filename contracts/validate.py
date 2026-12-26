"""Check every contract example (tickets incl. ext.automation, run records, pending input, Needs you rows,
agent adapters and their config entries, messages, workspaces, add-on manifests and views), the publish
crypto vectors, the workspace look (look.json, look/icons, vectors/look-v1.json), and the phone API v3 (every /v1/phone example in review/relay-api.examples.json against
phone-api.schema.json, plus vectors/phone-v3-v1.json), and Chat + group chat (vectors/chat-groups/*.json against message.schema.json,
chat-groups.schema.json and the host rules in cg_rules), and the transcription API (vectors/transcription-api-v1.json
against transcription-api.schema.json, the relay's reading of each answer, the result-key HKDF). Every examples/<kind>/ folder needs at least one valid-* and one invalid-* file.

Run: uv run --python ">=3.11" --with jsonschema --with rfc3339-validator --with cryptography python contracts/validate.py [<kind> ...]
With kinds (message-standard, review-card, activity, secrets, jobs, blocks, phone-results, inventory, addon-manifest, screen, counts, human, proposal, diag, tool-alert, phone-discard, sorted-phone, inbox-phone, reach, phone-find) only those draft-02 checks run.
"""
import base64
import hashlib
import json
import re
import struct
import sys

try:
    import tomllib  # Python 3.11+
except ImportError:
    sys.exit("contracts/validate.py needs Python 3.11 or newer. Run it with the uv line at the top of this file.")
import types
import unicodedata
import urllib.parse
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

HERE = Path(__file__).parent
fails = []


_CATS = {}


def _class_body(cat):
    """Python's re has no \\p{..}: expand a Unicode category (L, Zs, ...) to explicit ranges."""
    if not _CATS:
        for cp in range(sys.maxunicode + 1):
            c = unicodedata.category(chr(cp))
            _CATS.setdefault(c, []).append(cp)
            _CATS.setdefault(c[0], []).append(cp)
    out, cps = [], _CATS.get(cat, [])
    i = 0
    while i < len(cps):
        j = i
        while j + 1 < len(cps) and cps[j + 1] == cps[j] + 1:
            j += 1
        a, b = cps[i], cps[j]
        out.append(re.escape(chr(a)) if a == b else f"{re.escape(chr(a))}-{re.escape(chr(b))}")
        i = j + 1
    return "".join(out)


def _expand(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "pattern" and isinstance(v, str) and "\\p{" in v:
                node[k] = re.sub(r"\\p\{(\w+)\}", lambda m: _class_body(m.group(1)), v)
            else:
                _expand(v)
    elif isinstance(node, list):
        for v in node:
            _expand(v)
    return node


def validator(name):
    schema = _expand(json.loads((HERE / f"{name}.schema.json").read_text(encoding="utf-8")))
    return Draft202012Validator(schema, format_checker=FormatChecker())


V = {
    "ticket": validator("ticket"),
    "space": validator("space"),
    "message": validator("message"),
    "workspaces": validator("workspaces"),
    "addon-manifest": validator("addon-manifest"),
    "addon-view": validator("addon-view"),
    "run": validator("run"),
    "run-pending": validator("run-pending"),
    "needs": validator("needs"),
    "agent-adapter": validator("agent-adapter"),
    "automation-ext": validator("addons/automation/ext"),
    "focus-ext": validator("addons/focus/ext"),
    "factory-ext": validator("addons/factory/ext"),
    "pull-requests-ext": validator("addons/pull-requests/ext"),
    "factory-proposal": validator("addons/factory/proposal"),
    "lessons-list": validator("addons/lessons/list"),
    "context-item": validator("addons/context/item"),
}
# The [workspace] agent + [agents.<name>] part of .orch/config.toml: a $def of agent-adapter.schema.json.
_adapters = json.loads((HERE / "agent-adapter.schema.json").read_text(encoding="utf-8"))
V["agent-config"] = Draft202012Validator(
    {"$ref": "#/$defs/user_config", "$defs": _adapters["$defs"]}, format_checker=FormatChecker()
)
# Core schemas never name an add-on or an agent tool (provider agnostic, core works alone). Older core files that
# predate this rule (message, workspaces, addon-manifest's reserved names) are not listed here.
CORE_CLEAN = ["ticket", "space", "run", "run-pending", "needs", "agent-adapter"]
TOOL_NAMES = re.compile(r"scheduler|automation|focus|relay|dashboard|publish|claude|codex", re.I)
# Add-on ext schemas, keyed by ext name. A ticket's ext.<name> is checked with it (as the CLI does for installed add-ons).
EXT = {
    "automation": V["automation-ext"],
    "focus": V["focus-ext"],
    "factory": V["factory-ext"],
    "pull-requests": V["pull-requests-ext"],
}


SESSION_ARG = re.compile(r"^(\{session\}|--[a-z][a-z0-9-]*=\{session\})$")


def argv_errors(doc):
    """Order rules of agent-adapter.schema.json $defs/argv that JSON Schema cannot express
    (adapters.py checks the same):
    {prompt} is a whole item after a '--' item; {session} is a whole item or --flag={session}."""
    out = []
    for name, a in (doc.get("adapters") or {}).items():
        for mode in ("oneshot", "live", "answer"):
            for key, argv in (a.get(mode) or {}).items():
                if not isinstance(argv, list):
                    continue
                for i, item in enumerate(argv):
                    where = f"{name}.{mode}.{key}[{i}]"
                    if "{prompt}" in item and (item != "{prompt}" or "--" not in argv[:i]):
                        out.append(f"{where}: {{prompt}} must be a whole item after '--'")
                    if "{session}" in item and not SESSION_ARG.match(item):
                        out.append(f"{where}: {{session}} must be a whole item or --flag={{session}}")
    return [types.SimpleNamespace(message=m) for m in out]


def errors(kind, doc):
    errs = list(V[kind].iter_errors(doc))
    if kind == "agent-adapter" and not errs:
        errs += argv_errors(doc)
    if kind == "ticket" and isinstance(doc.get("ext"), dict):
        for name, data in doc["ext"].items():
            if name in EXT:
                errs += list(EXT[name].iter_errors(data))
    return errs


def load(f):
    return tomllib.loads(f.read_text(encoding="utf-8")) if f.suffix == ".toml" else json.loads(f.read_text(encoding="utf-8"))


def check(kind, doc, want_ok, label):
    errs = errors(kind, doc)
    if bool(errs) == want_ok:
        fails.append(f"{label}: expected {'valid' if want_ok else 'invalid'}, got {errs[0].message if errs else 'valid'}")



# ---------------------------------------------------------------------------------------------------------------------
# Draft 02 (Live + Insights): record, keys, jobs, blocks, inventory, screen, counts, proposals.
# `validate.py <kind> [<kind> ...]` runs only those kinds; no argument = everything (the checks above, then these).
# ---------------------------------------------------------------------------------------------------------------------
import shlex
from datetime import datetime, timedelta

SELECT = sys.argv[1:]


_W_REG = []


def _w(name, defname=None):
    """Validator for one schema (or one of its $defs); refs to other contract schemas resolve by file name."""
    if not _W_REG:
        reg = Registry()
        for f in sorted(HERE.glob("*.schema.json")):
            doc = _expand(json.loads(f.read_text(encoding="utf-8")))
            reg = reg.with_resource(doc.get("$id", f.name), Resource.from_contents(doc))
        _W_REG.append(reg)
    schema = _expand(json.loads((HERE / f"{name}.schema.json").read_text(encoding="utf-8")))
    if defname:
        schema = {"$id": schema["$id"], "$ref": f"#/$defs/{defname}", "$defs": schema["$defs"]}
    return Draft202012Validator(schema, format_checker=FormatChecker(), registry=_W_REG[0])


def _examples(folder, errfn):
    files = sorted((HERE / "examples" / folder).glob("*.*"))
    for f in files:
        errs = errfn(load(f))
        want = f.name.startswith("valid-")
        if bool(errs) == want:
            fails.append(f"examples/{folder}/{f.name}: expected {'valid' if want else 'invalid'}, got {errs[0] if errs else 'valid'}")
    for prefix in ("valid-", "invalid-"):
        if not any(f.name.startswith(prefix) for f in files):
            fails.append(f"examples/{folder}: needs at least one {prefix}* example")


def _msgs(v, doc):
    return [e.message for e in v.iter_errors(doc)]


def _vec(name):
    return json.loads((HERE / "vectors" / name).read_text(encoding="utf-8"))


def _expect(label, got, want):
    if got != want:
        fails.append(f"{label}: expected {json.dumps(want, ensure_ascii=False)[:300]}, got {json.dumps(got, ensure_ascii=False)[:300]}")


def _core_clean(*names):
    for name in names:
        hit = TOOL_NAMES.search((HERE / f"{name}.schema.json").read_text(encoding="utf-8"))
        if hit:
            fails.append(f"{name}.schema.json names an add-on or agent tool: {hit.group(0)!r}")


# --- activity (activity.md) ------------------------------------------------------------------------------------------
EVENT_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")
PRECEDENCE = {"hook": 2, "broker": 2, "job": 2, "core": 2, "log": 1}


def act_event_id(tool_call_id, run, seq):
    """The tool's own id when it is a safe id; an unsafe one is hashed (still the same for hook and log); none -> run:seq."""
    if tool_call_id is None:
        return f"{run}:{seq}"
    if EVENT_ID.match(tool_call_id):
        return tool_call_id
    return "x_" + hashlib.sha256(tool_call_id.encode()).hexdigest()[:32]


def act_detail_name(run, kind, event_id, ticket):
    """The only detail file name: 32 lowercase hex of sha256(b"orch.detail/2\\0" run \\0 kind \\0 id \\0 ticket).
    Two tickets never share a detail file. An event with no ticket has NO detail file: None."""
    if not ticket:
        return None
    data = b"orch.detail/2\0" + b"\0".join(x.encode("utf-8") for x in (run, kind, event_id, ticket))
    return hashlib.sha256(data).hexdigest()[:32]


def act_detail_path(run, kind, event_id, ticket):
    name = act_detail_name(run, kind, event_id, ticket)
    return None if name is None else f"detail/{run}/{name}.json"


def act_dedupe(lines):
    """Only hook/log share an origin. For one key the log line wins, started and finished alike: it replaces
    the hook line, and a hook line after any log line of that call (run, id, kind; started or finished) is
    dropped. When the two disagree (`used`, `text`, `files`, or both finished and the hook's not provisional:
    `ok`, and `error` unless the hook's is a fixed code) both are kept (the log line carries `conflict`).
    Repeats of one origin keep the first."""
    kept = []
    def key(line):
        via = line["via"]
        return (line["run"], line["id"], line["kind"], line.get("outcome") is not None,
                "hl" if via in ("hook", "log") else via)
    def provisional(line):
        return line["via"] == "hook" and line.get("outcome") is not None and line["outcome"].get("ok") is None
    def agree(hook, log):
        if (any(hook.get(k) != log.get(k) for k in ("used", "text"))
                or (hook.get("files") or []) != (log.get("files") or [])):
            return False
        if hook.get("outcome") is None or log.get("outcome") is None or provisional(hook):
            return True
        # a hook's fixed failure code is never the log's text: against it only `ok` counts
        keys = ("ok",) if hook["outcome"].get("error") in HOOK_ERRORS else ("ok", "error")
        return all(hook["outcome"].get(k) == log["outcome"].get(k) for k in keys)
    for i, line in enumerate(lines):
        matches = [j for j in kept if key(lines[j]) == key(line)]
        if any(lines[j]["via"] == line["via"] for j in matches):
            continue
        if line["via"] == "hook" and any(
            lines[j]["via"] == "log" and all(lines[j][k] == line[k] for k in ("run", "id", "kind")) for j in kept
        ):
            continue
        kept = [j for j in kept if not (j in matches and line["via"] == "log" and agree(lines[j], line))] + [i]
    return sorted(kept)


def _t(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")


HOOK_KINDS = ("step", "helper.start", "helper.end")  # only kinds whose line can be provisional
HOOK_ERRORS = ("tool_failed", "interrupted")  # the only `error` of a hook end: a fixed code, never the tool's text


def act_hook_accept(line):
    """What the out-of-process hook entry (orch record hook) stores: only hook kinds, always via hook. An
    outcome never says the call ended well: a claimed failure stays `ok: false` with a fixed code (any other
    error is `tool_failed`), anything else (`ok: true` included) is provisional; `ms` is always null."""
    if line.get("kind") not in HOOK_KINDS:
        return "refused"
    stored = {**line, "via": "hook"}
    outcome = line.get("outcome")
    if isinstance(outcome, dict):
        if outcome.get("ok") is False:
            error = outcome.get("error")
            stored["outcome"] = {"ok": False, "error": error if error in HOOK_ERRORS else "tool_failed", "ms": None}
        else:
            stored["outcome"] = {"ok": None, "error": None, "ms": None}
    return stored


def act_retention(case):
    now, keep, cap = _t(case["now"]), case["keep_days"], case["max_mb"]
    runs = [dict(r) for r in case["runs"]]
    out = {"delete_detail": [], "delete_run": []}
    for r in runs:
        if r["ended"] and now - _t(r["ended"]) > timedelta(days=keep):
            if r["detail_mb"]:
                out["delete_detail"].append(r["run"])
            out["delete_run"].append(r["run"])
            r["detail_mb"] = r["file_mb"] = 0
    ended = sorted((r for r in runs if r["ended"] and r["file_mb"]), key=lambda r: r["ended"])
    while sum(r["detail_mb"] + r["file_mb"] for r in runs) > cap:
        with_detail = [r for r in ended if r["detail_mb"]]
        if with_detail:
            with_detail[0]["detail_mb"] = 0
            out["delete_detail"].append(with_detail[0]["run"])
            continue
        left = [r for r in ended if r["file_mb"]]
        if not left:
            break
        left[0]["file_mb"] = 0
        out["delete_run"].append(left[0]["run"])
    out["fold_first"] = list(out["delete_run"])
    return out


def act_write_allowed(case):
    """hider: store | none | test. A store hider counts only from the trusted orch home; the test hider only when the
    tests package passes it in (entry = tests), never on a CLI entry, whatever env is set."""
    if case["hider"] == "store":
        return bool(case["home_trusted"])
    if case["hider"] == "test":
        return case["entry"] == "tests"
    return False


FILES_MAX, FILE_LEN = 8, 260


def act_file_ok(p):
    """One `files` entry (activity.md, Files): workspace-relative POSIX path, 1..260 chars, NFC, no leading /,
    no .. segment, no backslash, no start with ~ $ or a scheme/drive (file: C:), no Unicode Cc, Cf, Zl, Zp."""
    return (isinstance(p, str) and 1 <= len(p) <= FILE_LEN and unicodedata.is_normalized("NFC", p)
            and not p.startswith("/") and not re.match(r"[~$]|[A-Za-z][A-Za-z0-9+.-]*:", p) and "\\" not in p
            and ".." not in p.split("/")
            and not any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in p))


def act_files_store(kind, files):
    """What the writer stores: None = no `files` field (not a step, not a list); else the valid entries, first 8."""
    if kind != "step" or not isinstance(files, list):
        return None
    return [p for p in files if act_file_ok(p)][:FILES_MAX]


def act_workspace_file(path, root):
    """Producer normalisation (collectors, hook entry): workspace-relative or None (outside, the root, bad)."""
    import posixpath
    if not isinstance(path, str) or not path or "\\" in path or "\x00" in path:
        return None
    path = unicodedata.normalize("NFC", path)
    if path.startswith("/"):
        if not isinstance(root, str) or not root.startswith("/") or posixpath.normpath(root) == "/":
            return None
        prefix = posixpath.normpath(root).rstrip("/") + "/"
        normal = posixpath.normpath(path)
        if not normal.startswith(prefix):
            return None
        rel = normal[len(prefix):]
    else:
        rel = posixpath.normpath(path)
    if rel in ("", ".", "..") or rel.startswith("../"):
        return None
    return rel if act_file_ok(rel) else None


def _one_line(text, n):
    return " ".join(str(text).split())[:n]


def _shell_unwrap(cmd):
    try:
        parts = shlex.split(cmd)
    except ValueError:
        return cmd
    if len(parts) == 3 and Path(parts[0]).name in ("sh", "bash", "zsh") and parts[1] in ("-c", "-lc"):
        return parts[2]
    return cmd


def act_map_stream(lines, ctx):
    """Reference mapping of an item.* JSON stream (one-shot collector) to orch.activity/1 events (activity.md)."""
    run, out, turn, session = ctx["run"], [], 0, None

    def emit(**k):
        ev = {"v": 1, "id": k.pop("id", None), "seq": len(out) + 1, "run": run, "session": session, "agent": "main",
              "parent": None, "at": ctx["at"], "ticket": ctx.get("ticket"), "harness": ctx["harness"], "via": "log",
              "used": None, "outcome": None, "detail": None, "coverage": "full"}
        ev.update(k)
        if ev["id"] is None:
            ev["id"] = f"{run}:{ev['seq']}"
        out.append(ev)

    for raw in lines:
        m = json.loads(raw)
        t, item = m.get("type"), m.get("item") or {}
        if t == "thread.started":
            session = m.get("thread_id")
        elif t == "turn.started":
            turn += 1
            emit(kind="run.state", text="Working", data={"state": "working"})
        elif t in ("item.started", "item.completed") and item.get("type") == "command_execution":
            eid = f"{run}:{turn}:{item['id']}"
            used = {"kind": "tool", "name": "Run command", "action": None, "source": "builtin", "version": None}
            text = _one_line(_shell_unwrap(item.get("command", "")), 200)
            if t == "item.started":
                emit(id=eid, kind="step", text=text, used=used)
            else:
                code = item.get("exit_code")
                ok = None if code is None else code == 0
                first = (item.get("aggregated_output") or "").strip().splitlines()[:1]
                err = None if ok is not False else _one_line(f"Exit code {code}: {first[0] if first else ''}".strip(), 300)
                emit(id=eid, kind="step", text=text, used=used, outcome={"ok": ok, "error": err, "ms": None},
                     detail=act_detail_path(run, 'step', eid, ctx.get('ticket')))
        elif t == "item.completed" and item.get("type") == "agent_message":
            eid = f"{run}:{turn}:{item['id']}"
            say = _one_line(item.get("text", ""), 200)
            emit(id=eid, kind="run.state", text=say, data={"state": "working", "say": say},
                 detail=act_detail_path(run, 'run.state', eid, ctx.get('ticket')))
        elif t == "turn.completed":
            u = m.get("usage") or {}
            emit(kind="usage", text=f"Tokens: {u.get('input_tokens', 0)} in, {u.get('output_tokens', 0)} out",
                 data={"tokens_in": u.get("input_tokens", 0), "tokens_out": u.get("output_tokens", 0)})
            emit(kind="run.state", text="Idle", data={"state": "idle"})
    return out


def kind_activity():
    v = _w("activity")
    vd = _w("activity", "detail_file")
    _examples("activity", lambda d: _msgs(v, d))
    _examples("activity-detail", lambda d: _msgs(vd, d))
    va = _w("activity", "record_alert")
    _examples("activity-alert", lambda d: _msgs(va, d))
    vc = _w("activity", "record_change")
    _examples("activity-change", lambda d: _msgs(vc, d))
    _core_clean("activity")
    vec = _vec("activity-v1.json")
    vs = _w("activity", "sealed_event")
    _examples("activity-sealed", lambda d: _msgs(vs, d))
    vb = _w("activity", "event_body")
    for c in vec["record_auth"]["verify"][:1]:
        for x in c["lines"]:
            line = bytes.fromhex(x)
            doc = json.loads(line)
            for e in _msgs(vs, doc):
                fails.append(f"activity sealed_event vector line: {e}")
            body = dict(doc)
            body.pop("auth")
            for e in _msgs(vb, body):
                fails.append(f"activity event_body vector line: {e}")
            _expect("activity event_body refuses auth", bool(_msgs(vb, doc)), True)
            _expect("activity sealed_event needs auth", bool(_msgs(vs, body)), True)
    tamper = {"link", "reparse", "hardlink", "foreign_owner", "not_regular", "not_dir", "swapped"}
    for case in vec["integrity"]:
        fixture = case["fixture"]
        status = "tampered" if fixture in tamper else "ok" if fixture == "regular" else "unavailable"
        _expect(f"activity integrity {fixture}", status, case["status"])
        _expect(f"activity integrity reason {fixture}", None if fixture == "regular" else fixture, case["reason"])
    for case in vec.get("hook_namespace", []):
        value = "x_" + hashlib.sha256(b"orch.id.hook/1\0" + case["id"].encode()).hexdigest()[:32]
        _expect("activity hook namespace", value, case["stored"])

    for c in vec.get("hook_default_id", []):
        _expect("activity hook default id", "h_" + c["collector"], c["hook"])
        _expect("activity hook default id is not the collector id", c["hook"] != c["collector"], True)

    for c in vec.get("reserved_ids", []):
        _expect("activity reserved id", "x_" + hashlib.sha256(c["id"].encode()).hexdigest()[:32], c["stored"])

    for c in vec["ids"]:
        _expect(f"activity ids {c['name']}", act_event_id(c["tool_call_id"], c["run"], c["seq"]), c["id"])
    for c in vec["detail_names"]:
        _expect(f"activity detail_names {c['kind']} {c['id']} {c.get('ticket')}",
                act_detail_name(c["run"], c["kind"], c["id"], c.get("ticket")), c["file"])
    shared = {}
    for c in vec["detail_names"]:
        if c.get("ticket"):
            shared.setdefault((c["run"], c["kind"], c["id"]), {})[c["ticket"]] = c["file"]
    _expect("activity detail_names: two tickets with the same run, kind and id get different names",
            any(len(set(t.values())) == len(t) > 1 for t in shared.values()), True)
    _expect("activity detail_names: a ticketless case has no detail file",
            any(not c.get("ticket") and c["file"] is None for c in vec["detail_names"]), True)
    for c in vec["dedupe"]:
        _expect(f"activity dedupe {c['name']}", act_dedupe(c["lines"]), c["keep"])
    for c in vec["hook_entry"]:
        _expect(f"activity hook_entry {c['name']}", act_hook_accept(c["line"]), c["stored"])
    for c in vec["retention"]:
        _expect(f"activity retention {c['name']}", act_retention(c), c["expect"])
    for c in vec["fail_closed"]:
        _expect(f"activity fail_closed {c['name']}", act_write_allowed(c), c["write"])
    for c in vec["stream_mapping"]:
        got = act_map_stream(c["lines"], c["ctx"])
        for ev in got:
            for e in v.iter_errors(ev):
                fails.append(f"activity stream_mapping {c['capture']} seq {ev['seq']}: {e.message}")
        _expect(f"activity stream_mapping {c['capture']}", got, c["events"])
    for c in vec["files"]:
        ev = dict(json.loads((HERE / "examples" / "activity" / f"{c['base']}.json").read_text(encoding="utf-8")), files=c["files"])
        _expect(f"activity files schema {c['name']}", v.is_valid(ev), c["schema"])
        stored = act_files_store(ev["kind"], c["files"])
        _expect(f"activity files stored {c['name']}", stored, c["stored"])
        ev.pop("files")
        if stored is not None:
            ev["files"] = stored
        for e in v.iter_errors(ev):
            fails.append(f"activity files stored {c['name']}: {e.message}")
        if c["schema"] and c["stored"] != c["files"]:  # only NFC is beyond the schema
            _expect(f"activity files nfc {c['name']}", any(isinstance(p, str) and not unicodedata.is_normalized(
                "NFC", p) for p in c["files"]), True)
    for c in vec["files_normalise"]:
        _expect(f"activity files_normalise {c['name']}", act_workspace_file(c["path"], c["root"]), c["file"])



# --- secrets (secrets.md) --------------------------------------------------------------------------------------------
SEC_MIN_LEN = 8  # values (and derived forms) shorter than this are never hidden by exact value (secrets.md, Hiding)


def sec_b64_forms(v):
    """base64 and base64url of the value at the 3 byte alignments (0, 1, 2 bytes before it), without padding and with
    the boundary characters that depend on neighbouring bytes trimmed: matches the value anywhere inside a longer
    encoded string (e.g. Basic base64("user:token"))."""
    b, out = v.encode(), []
    for k in range(3):
        enc = base64.b64encode(b"\0" * k + b).decode().rstrip("=")
        first, last = -(-8 * k // 6), (8 * (k + len(b))) // 6  # chars fully inside the value's bits
        part = enc[first:last]
        out += [part, part.translate(str.maketrans("+/", "-_"))]
    return out


def sec_forms(v):
    """Every required form of one value (applied once; the only nested form is url-quoted base64)."""
    from urllib.parse import quote

    hx = v.encode().hex()
    b64 = sec_b64_forms(v)
    cands = [v, json.dumps(v, ensure_ascii=False)[1:-1], quote(v, safe=""), hx, hx.upper()] + b64
    cands += [quote(f, safe="") for f in b64]
    return [c for c in dict.fromkeys(cands) if len(c) >= SEC_MIN_LEN]


def sec_needles(keys):
    """[(needle, name)] for a list of {name, type, value} (value of a json key = the object), longest first."""
    out = []

    def leaves(o):
        if isinstance(o, str):
            yield o
        elif isinstance(o, dict):
            for x in o.values():
                yield from leaves(x)
        elif isinstance(o, list):
            for x in o:
                yield from leaves(x)

    def add(v, name):
        if len(v) < SEC_MIN_LEN:
            return
        out.extend((f, name) for f in sec_forms(v))
        if "\n" in v:
            out.extend((ln, name) for ln in v.splitlines() if len(ln) >= 16)

    for k in keys:
        v, name = k["value"], k["name"]
        if k["type"] == "json":
            out.append((json.dumps(v, separators=(",", ":"), ensure_ascii=False), name))
            for leaf in leaves(v):
                add(leaf, name)
        else:
            add(v, name)
    seen, uniq = set(), []
    for n, name in sorted(out, key=lambda x: (-len(x[0]), x[0])):
        if n and n not in seen:
            seen.add(n)
            uniq.append((n, name))
    return uniq


def _hide_upto(buf, needles, stop):
    """Hide matches that START before index stop; returns (output, index where unprocessed text begins)."""
    out, i = [], 0
    while i < stop:
        for n, name in needles:
            if buf.startswith(n, i):
                out.append(f"[hidden: {name}]")
                i += len(n)
                break
        else:
            out.append(buf[i])
            i += 1
    return "".join(out), i


def sec_hide(text, needles):
    return _hide_upto(text, needles, len(text))[0]


def sec_hide_stream(chunks, needles):
    longest = max((len(n) for n, _ in needles), default=1)
    buf, out = "", []
    for c in chunks:
        buf += c
        done, i = _hide_upto(buf, needles, max(0, len(buf) - (longest - 1)))
        out.append(done)
        buf = buf[i:]
    out.append(sec_hide(buf, needles))
    return out


def sec_get(case):
    if not case["key_in_profile"]:
        return "not_in_profile"
    if not case["allow_get"]:
        return "get_off"
    if case["stdout_tty"]:
        return "get_to_terminal"
    return "ok"


def sec_agent_env(case):
    """`orch secret env|file|exec` for an agent caller (one gate): allowed with agents_may_env, else only when the
    whole argv equals the profile's `run` (absolute program, no extra arguments). For `mode` exec the argv is the
    extra arguments and the whole argv is `run` + them. Non-agent callers are not restricted."""
    if not case["agent"] or case["agents_may_env"]:
        return "ok"
    run = case["run"]
    argv = (run or []) + case["argv"] if case.get("mode") == "exec" else case["argv"]
    if run and run[0].startswith("/") and argv == run:
        return "ok"
    return "agent_command"


def sec_resolve(entries):
    """Which entry is used per name ('workspace' wins) and which are shadowed."""
    used, shadowed = {}, []
    for e in entries:
        if e["name"] not in used or e["source"] == "workspace":
            if e["name"] in used:
                shadowed.append(e["name"])
            used[e["name"]] = e["source"]
        else:
            shadowed.append(e["name"])
    return {"used": dict(sorted(used.items())), "shadowed": sorted(set(shadowed))}


def kind_secrets():
    vp, vk, vl = _w("secrets", "profiles"), _w("secrets", "keys_file"), _w("secrets", "list_answer")
    _examples("secret-profiles", lambda d: _msgs(vp, d))
    _examples("secret-keys", lambda d: _msgs(vk, d))
    _examples("secret-list", lambda d: _msgs(vl, d))
    for f in sorted((HERE / "examples" / "secret-profiles").glob("valid-*")):
        if re.search(r"(?i)(dapi|ghp_|sk_live|-----BEGIN)", f.read_text(encoding="utf-8")):
            fails.append(f"examples/secret-profiles/{f.name}: a profile must hold names only")
    vec = _vec("secrets-v1.json")
    for c in vec["hide"]:
        needles = sec_needles(c["keys"])
        whole = sec_hide("".join(c["chunks"]), needles)
        _expect(f"secrets hide {c['name']} (whole)", whole, c["expect"])
        streamed = sec_hide_stream(c["chunks"], needles)
        _expect(f"secrets hide {c['name']} (streamed)", "".join(streamed), c["expect"])
        for n, _ in needles:
            if n in c["expect"]:
                fails.append(f"secrets hide {c['name']}: a hidden form survives in expect: {n[:12]}...")
    for c in vec["min_len"]:
        _expect(f"secrets min_len {c['value']!r}", bool(sec_needles([{"name": "k", "type": "token", "value": c["value"]}])), c["hidden"])
    for c in vec["agent_env"]:
        _expect(f"secrets agent_env {c['name']}", sec_agent_env(c), c["result"])
    for c in vec["get"]:
        _expect(f"secrets get {c['name']}", sec_get(c), c["result"])
    for c in vec["resolve"]:
        _expect(f"secrets resolve {c['name']}", sec_resolve(c["entries"]), c["expect"])
    for c in vec["too_short"]:
        ok = not _msgs(vk, {"schema": "orch.keys/1", "keys": {"k": {"type": "token", "source": "workspace", "value": c["value"], "added_at": "2026-11-16T09:00:00Z"}}})
        _expect(f"secrets too_short {c['value']!r}", ok, c["stored"])



# --- blocks (blocks.md) ----------------------------------------------------------------------------------------------
BLOCK_TYPES = ["summary", "steps", "progress", "stat", "kv", "table", "file", "link", "log", "chart"]


def _strings(o):
    if isinstance(o, str):
        yield o
    elif isinstance(o, dict):
        for k, x in o.items():
            yield from _strings(k)
            yield from _strings(x)
    elif isinstance(o, list):
        for x in o:
            yield from _strings(x)


def blocks_errors(v, doc):
    errs = _msgs(v, doc)
    if not errs and len(json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode()) > 65536:
        errs.append("document over 64 KB")
    return errs


def kind_blocks():
    v = _w("blocks")
    _core_clean("blocks")
    files = sorted((HERE / "vectors" / "blocks").glob("*.json"))
    seen = set()
    for f in files:
        case = json.loads(f.read_text(encoding="utf-8"))
        label = f"vectors/blocks/{f.name}"
        want = f.name.startswith("valid-")
        if case.get("valid") is not want:
            fails.append(f"{label}: valid must be {want} for a {'valid' if want else 'invalid'}-* file")
        errs = blocks_errors(v, case["doc"])
        if bool(errs) == want:
            fails.append(f"{label}: expected {'valid' if want else 'invalid'}, got {errs[0] if errs else 'valid'}")
        if want:
            texts = set(_strings(case["doc"]))
            lines = texts | {ln for t in texts for ln in t.split("\n")}
            for s in case["shows"]:
                if s not in lines:
                    fails.append(f"{label}: shows {s!r} is not a whole text (or line) of the document")
            if not case["shows"]:
                fails.append(f"{label}: a valid fixture must list what it shows")
            unknown = sum(1 for b in case["doc"]["blocks"] if b.get("type") not in BLOCK_TYPES)
            _expect(f"{label} fallback", unknown, case["fallback"])
            seen.update(b.get("type") for b in case["doc"]["blocks"])
    missing = [t for t in BLOCK_TYPES if t not in seen]
    if missing:
        fails.append(f"vectors/blocks: no valid fixture uses {missing}")
    for prefix in ("valid-", "invalid-"):
        if not any(f.name.startswith(prefix) for f in files):
            fails.append(f"vectors/blocks: needs at least one {prefix}* fixture")



# --- phone results (blocks.md, Phone; message.schema.json ticket_view.results) ------------------------------------
PHONE_KNOWN = [b for b in BLOCK_TYPES if b != "log"]  # log blocks never go to the phone


def _cj(o):
    return len(json.dumps(o, separators=(",", ":"), ensure_ascii=False).encode())


def phone_trim(r, more, result_bytes, rows):
    """Reference: what the sending workspace makes of one result for the phone (before the value hider)."""
    r = json.loads(json.dumps(r))
    out, cut = [], False
    for b in r["doc"]["blocks"]:
        t = b.get("type")
        if t not in PHONE_KNOWN:
            cut = True
            continue
        if t == "table" and len(b["rows"]) > rows:
            b["total_rows"] = b.get("total_rows", len(b["rows"]))
            b["rows"] = b["rows"][:rows]
            cut = True
        if t == "link":
            u = urllib.parse.urlsplit(b["url"])
            b["url"] = urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, "", ""))
        if t == "file":
            b["path"] = b["path"].rsplit("/", 1)[-1]
        out.append(b)
    tail = {"type": "summary", "text": more}
    if cut and out[-1:] != [tail]:
        out.append(tail)
    r["doc"]["blocks"] = out
    while _cj(r) > result_bytes or len(out) > 50:
        if out[-1:] != [tail]:
            out.append(tail)
        if len(out) == 1:
            break
        out.pop(-2)
    return r


def kind_phone_results():
    pv = _vec("phone-results-v1.json")
    bv, rv, mv = _w("blocks"), _w("message", "phone_result"), _w("message")
    trim = lambda r: phone_trim(r, pv["more_text"], pv["result_bytes"], pv["table_rows"])  # noqa: E731

    def snapshot_ok(label, r):
        for m in blocks_errors(bv, r["doc"])[:1]:
            fails.append(f"{label}: doc is not a valid orch.blocks/1 document: {m}")
        for m in _msgs(rv, r)[:1]:
            fails.append(f"{label}: not a valid ticket_view result: {m}")
        if trim(r) != r:
            fails.append(f"{label}: not in the trimmed phone form (trimming it again changes it)")
        if _cj(r) > pv["result_bytes"]:
            fails.append(f"{label}: over {pv['result_bytes']} bytes")

    for c in pv["trim"]:
        label = f"phone-results trim {c['name']}"
        for m in blocks_errors(bv, c["in"]["doc"])[:1]:
            fails.append(f"{label}: input doc invalid: {m}")
        _expect(label, trim(c["in"]), c["out"])
        snapshot_ok(label, c["out"])
    cases = [c for c in _vec("ticket-view-v1.json")["cases"] if c["name"].startswith("results-")]
    if not any(c["ok"] for c in cases) or all(c["ok"] for c in cases):
        fails.append("ticket-view vector: needs results-* cases that pass and that are refused")
    for c in cases:
        label = f"ticket-view vector {c['name']}"
        if (not _msgs(mv, c["message"])) != c["ok"]:
            fails.append(f"{label}: expected {'ok' if c['ok'] else 'refused'}")
        if not c["ok"]:
            continue
        results = c["message"]["body"]["ticket_view"].get("results", [])
        for i, r in enumerate(results):
            snapshot_ok(f"{label} results[{i}]", r)
        if [r["at"] for r in results] != sorted((r["at"] for r in results), reverse=True):
            fails.append(f"{label}: results must be newest first")
        if len({r["id"] for r in results}) != len(results):
            fails.append(f"{label}: result ids must be unique")
        if _cj(results) > pv["results_bytes"] or len(results) > pv["max_results"]:
            fails.append(f"{label}: results over {pv['results_bytes']} bytes or {pv['max_results']} items")


# --- jobs (job-events.md) --------------------------------------------------------------------------------------------
JOB_FINAL = ("ok", "failed", "cancelled", "lost")
JOB_EVENT_CAP = 2000
PROGRESS_RE = (re.compile(r"^\s*(\d+)\s*/\s*(\d+)\b"), re.compile(r"^\s*(\d{1,3}(?:\.\d+)?)\s*%"))


def job_replay(events, binding, cap=JOB_EVENT_CAP):
    """Apply input events of one job in order: [result per event], final state. result = 'ok' or a refusal code."""
    state, steps, results, stored = None, {}, [], 0
    for ev in events:
        t = ev["type"]
        if ev.get("job", binding["job"]) != binding["job"] or ev.get("run", binding["run"]) != binding["run"]:
            results.append("other_run")
            continue
        if t == "lost":
            if state == "running" and ev.get("by") == "orch":
                state = "lost"
                results.append("ok")
            else:
                results.append("ended" if state in JOB_FINAL else "not_allowed")
            continue
        if ev.get("by") is not None:
            results.append("not_allowed")
            continue
        if state is None and t != "start":
            results.append("not_started")
            continue
        if state in JOB_FINAL:
            results.append("ended")
            continue
        if t == "start" and state is not None:
            results.append("already_started")
            continue
        if stored >= cap and t != "end":  # one `end` may pass the cap so a job can always finish
            results.append("cap")
            continue
        if t == "step":
            prev = steps.get(ev["step"])
            if prev in ("done", "failed", "skipped"):
                results.append("step_finished")
                continue
            steps[ev["step"]] = ev["state"]
        if t == "progress" and ev.get("total") is not None and ev["done"] > ev["total"]:
            results.append("invalid")
            continue
        if t == "start":
            state = "running"
        if t == "end":
            state = ev["status"]
        stored += 1
        results.append("ok")
    return results, state


def job_is_lost(c):
    if c["state"] != "running":
        return False
    quiet = _t(c["now"]) - _t(c["last_event_at"]) >= timedelta(minutes=c.get("quiet_minutes", 10))
    return bool(quiet or c.get("process_gone") or c.get("run_ended"))


def job_progress_from_line(line):
    m = PROGRESS_RE[0].match(line)
    if m:
        done, total = int(m.group(1)), int(m.group(2))
        return {"done": done, "total": total} if total > 0 and done <= total else None
    m = PROGRESS_RE[1].match(line)
    if m and float(m.group(1)) <= 100:
        return {"done": float(m.group(1)), "total": 100, "unit": "%"}
    return None


def _job_stream_errors(v, doc):
    if not isinstance(doc, list) or not doc:
        return ["needs a non-empty list of events (one job)"]
    errs = [m for ev in doc for m in _msgs(v, ev)]
    if errs:
        return errs
    res, _ = job_replay(doc, {"job": doc[0]["job"], "run": doc[0]["run"]})
    if [s for s in [ev["seq"] for ev in doc]] != list(range(1, len(doc) + 1)):
        return ["seq must be 1, 2, 3 ... in a stored stream"]
    bad = [r for r in res if r != "ok"]
    return [f"stream breaks the state rules: {bad[0]}"] if bad else []


def kind_jobs():
    v, vi = _w("job-event"), _w("job-event", "input")
    _core_clean("job-event")
    _examples("job-event", lambda d: _job_stream_errors(v, d))
    _examples("job-input", lambda d: _msgs(vi, d))
    vec = _vec("jobs-v1.json")
    for c in vec["replay"]:
        for ev in c["events"]:
            if ev["type"] != "lost" and not ev.get("by"):
                for m in _msgs(vi, ev):
                    fails.append(f"jobs replay {c['name']}: input not valid: {m}")
        res, state = job_replay(c["events"], c["binding"], c.get("cap", JOB_EVENT_CAP))
        _expect(f"jobs replay {c['name']} results", res, c["results"])
        _expect(f"jobs replay {c['name']} state", state, c["state"])
    for c in vec["lost"]:
        _expect(f"jobs lost {c['name']}", job_is_lost(c), c["lost"])
    for c in vec["progress_pattern"]:
        _expect(f"jobs progress_pattern {c['line']!r}", job_progress_from_line(c["line"]), c["progress"])



# --- inventory (inventory.md) ----------------------------------------------------------------------------------------
INV_ORDER = {"skill": ["workspace", "admin", "marketplace", "builtin", "harness"],
             "connection": ["workspace", "admin", "harness"], "key": ["workspace", "admin"]}


def inv_skill_version(files):
    """files: {relative posix path: text}; dot-names are skipped."""
    h = hashlib.sha256()
    for path in sorted((p for p in files if not any(part.startswith(".") for part in p.split("/"))), key=lambda p: p.encode()):
        h.update(path.encode() + b"\0" + hashlib.sha256(files[path].encode()).hexdigest().encode() + b"\n")
    return "sha256:" + h.hexdigest()


def inv_conn_version(server):
    clean = {k: v for k, v in server.items() if k not in ("env", "headers")}
    return "sha256:" + hashlib.sha256(json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def inv_winners(kind, entries):
    order = INV_ORDER[kind]
    best = {}
    for e in entries:
        if e["name"] not in best or order.index(e["source"]) < order.index(best[e["name"]]):
            best[e["name"]] = e["source"]
    return dict(sorted(best.items()))


def inv_classify(c):
    """Source of a skill/connection found on disk; everything unproven is workspace."""
    name, version = c["name"], c["version"]
    if c.get("from_harness_settings"):
        return "harness"
    if [name, version] in c["refresh_items"]:
        return "admin"
    if c["shipped"].get(name) == version:
        return "builtin"
    if c["marketplace_index"].get(name) == version:
        return "marketplace"
    return "workspace"


def inv_allowed(c):
    """Allowed actions of one connection: the .orch/mcp.json entry counts only where it matches the proof-made grant
    (human-proof.md); no entry or no grant = nothing allowed (P1)."""
    entry, grant, actions = c.get("file"), c.get("grant"), c["actions"]
    if entry is None or grant is None:
        return []

    def expand(x):
        return set(actions) if x == "*" else set(x)

    return sorted(expand(entry) & expand(grant) & set(actions))


def inv_settle_allow(c):
    """Allow list over time: a proof sets file and grant; a file edit sets the file and NARROWS the grant to file ∩ grant
    (a list tombstone), never widens it. Effective after each event = file ∩ grant ∩ known actions."""
    actions = set(c["actions"])

    def expand(x):
        return set(actions) if x == "*" else set(x or [])

    file_val, grant, out = None, None, []
    for ev in c["events"]:
        if ev["by"] == "proof":
            file_val = grant = ev["value"]
        else:
            file_val = ev["value"]
            if grant is not None:
                grant = sorted(expand(grant) & expand(file_val))
        out.append(sorted(expand(file_val) & expand(grant) & actions) if grant is not None else [])
    return out


def kind_inventory():
    vi, vm, vp = _w("inventory", "inventory"), _w("inventory", "mcp_file"), _w("inventory", "conn_page")
    _core_clean("inventory")
    _examples("inventory", lambda d: _msgs(vi, d))
    _examples("mcp-file", lambda d: _msgs(vm, d))
    _examples("conn-page", lambda d: _msgs(vp, d))
    vec = _vec("inventory-v1.json")
    for c in vec["skill_version"]:
        _expect(f"inventory skill_version {c['name']}", inv_skill_version(c["files"]), c["version"])
    for c in vec["conn_version"]:
        _expect(f"inventory conn_version {c['name']}", inv_conn_version(c["server"]), c["version"])
    for c in vec["precedence"]:
        _expect(f"inventory precedence {c['name']}", inv_winners(c["kind"], c["entries"]), c["winners"])
    for c in vec["classify"]:
        _expect(f"inventory classify {c['name_case']}", inv_classify(c), c["source"])
    for c in vec["allow_settle"]:
        _expect(f"inventory allow_settle {c['name']}", inv_settle_allow(c), c["effective"])
    for c in vec["allowed"]:
        _expect(f"inventory allowed {c['name']}", inv_allowed(c), c["allowed"])



# --- addon-manifest amendment (addon-manifest.md, Reserved core commands) --------------------------------------------
RESERVED_W2B = ["record", "job", "secret", "conn", "run", "screen", "type"]


def kind_addon_manifest():
    if SELECT:  # without arguments the generic example loop above already checked these
        for f in sorted((HERE / "examples" / "addon-manifest").glob("*.toml")):
            check("addon-manifest", load(f), f.name.startswith("valid-"), f"examples/addon-manifest/{f.name}")
        check("addon-manifest", load(HERE / "review" / "automation.orch-addon.toml"), True, "review/automation.orch-addon")
    names = json.loads((HERE / "addon-manifest.schema.json").read_text(encoding="utf-8"))["properties"]["name"]["not"]["enum"]
    for n in RESERVED_W2B:
        if n not in names:
            fails.append(f"addon-manifest.schema.json: {n!r} must be a reserved core name")
    vpage, verr = _w("cli-answer", "page"), _w("cli-answer", "error")
    _examples("cli-page", lambda d: _msgs(vpage, d))
    _examples("cli-error", lambda d: _msgs(verr, d))



# --- screen (screen.md) ----------------------------------------------------------------------------------------------
import codecs

ALT_RE = re.compile(r"\x1b\[\?(1049|1047|47)([hl])")
LAYOUT_RE = re.compile(r",(\d+)x(\d+),")
OCTAL_RE = re.compile(rb"\\([0-7]{3})")


def scr_unescape(data):
    """tmux control mode: bytes below 0x20 and '\\' arrive as \\ooo; everything else raw."""
    return OCTAL_RE.sub(lambda m: bytes([int(m.group(1), 8)]), data)


class ScrStrip:
    """Streaming filter: drops every OSC (ESC ] / 0x9d), DCS (ESC P / 0x90), APC (ESC _ / 0x9f), PM (ESC ^ / 0x9e) and
    SOS (ESC X / 0x98) string up to its terminator (BEL, ESC \\ or 0x9c), also when split across chunks. P1: none of these
    are needed to draw the screen; they carry clipboard writes, links, titles, notifications and query replies."""

    STARTS = {"]": "osc", "P": "str", "_": "str", "^": "str", "X": "str"}
    C1 = {"\x9d": "osc", "\x90": "str", "\x9f": "str", "\x9e": "str", "\x98": "str"}

    def __init__(self):
        self.mode, self.pending = None, ""

    def feed(self, text, final=False):
        out, s, i = [], self.pending + text, 0
        self.pending = ""
        while i < len(s):
            ch = s[i]
            if self.mode:
                if (ch == "\x07" and self.mode == "osc") or ch == "\x9c":
                    self.mode = None
                elif ch == "\x1b":
                    if i + 1 >= len(s):
                        self.pending = ch if not final else ""
                        break
                    if s[i + 1] == "\\":
                        self.mode = None
                        i += 1
                i += 1
                continue
            if ch == "\x1b":
                if i + 1 >= len(s):
                    if not final:
                        self.pending = ch
                    else:
                        out.append(ch)
                    break
                if s[i + 1] in self.STARTS:
                    self.mode = self.STARTS[s[i + 1]]
                    i += 2
                    continue
            if ch in self.C1:
                self.mode = self.C1[ch]
                i += 1
                continue
            out.append(ch)
            i += 1
        return "".join(out)


def scr_from_control(lines, needles=()):
    """Control-mode lines (bytes, without newline) -> stream lines after hello/snapshot (seq from 1)."""
    out, dec, alt, size = [], codecs.getincrementaldecoder("utf-8")("replace"), False, None
    longest = max((len(n) for n, _ in needles), default=1)
    hold = [""]
    strip = ScrStrip()

    def emit(**k):
        out.append({"v": 1, "seq": len(out) + 1, **k})

    for raw in lines:
        if raw.startswith(b"%output "):
            parts = raw.split(b" ", 2)
            text = strip.feed(dec.decode(scr_unescape(parts[2] if len(parts) > 2 else b"")))
            buf = hold[0] + text
            done, i = _hide_upto(buf, list(needles), max(0, len(buf) - (longest - 1)))
            hold[0] = buf[i:]
            if done:
                emit(type="output", data=done)
            for m in ALT_RE.finditer(text):
                on = m.group(2) == "h"
                if on != alt:
                    alt = on
                    emit(type="alt", on=on)
        elif raw.startswith(b"%layout-change "):
            m = LAYOUT_RE.search(raw.decode("utf-8", "replace"))
            if m and (int(m.group(1)), int(m.group(2))) != size:
                size = (int(m.group(1)), int(m.group(2)))
                emit(type="resize", cols=size[0], rows=size[1])
        elif raw.startswith(b"%exit"):
            emit(type="end", reason="session-gone")
    rest = hold[0] + strip.feed(dec.decode(b"", final=True), final=True)
    if rest:
        emit(type="output", data=sec_hide(rest, list(needles)))
    return out


def scr_takeover(c):
    """c["proof"] = the hp_verify result of the call (human-proof.md); c["proof_by"] = by from the proof. No flag is read."""
    if not c["live_session"] or not c["session_typing"]:
        return "switched_off"
    if c["admin_lock"]:
        return "locked_by_admin"
    if c["proof"] != "ok":
        return "not_allowed"
    if not c["live"]:
        return "not_available"
    if c["held_by"] and c["held_by"] != c["proof_by"] and _t(c["now"]) < _t(c["expires_at"]):
        return "conflict"
    return "ok"


def scr_expired(c):
    return _t(c["now"]) >= _t(c["last_input_at"]) + timedelta(seconds=120)


def _screen_stream_errors(v, doc):
    if not isinstance(doc, list) or not doc:
        return ["needs a non-empty list of stream lines"]
    errs = [m for ln in doc for m in _msgs(v, ln)]
    if errs:
        return errs
    if [ln["seq"] for ln in doc] != list(range(1, len(doc) + 1)):
        return ["seq must be 1, 2, 3 ..."]
    if doc[0]["type"] != "hello" and not (len(doc) == 1 and doc[0]["type"] == "error"):
        return ["the first line must be hello (or a refusal: one error line)"]
    ends = [i for i, ln in enumerate(doc) if ln["type"] in ("end", "error")]
    if ends and ends[0] != len(doc) - 1:
        return ["end or error must be the last line"]
    return []


def kind_screen():
    v, vt = _w("screen"), _w("screen", "type_input")
    _examples("screen", lambda d: _screen_stream_errors(v, d))
    _examples("type-input", lambda d: _msgs(vt, d))
    for f in sorted((HERE / "examples" / "run").glob("*takeover*")):
        check("run", load(f), f.name.startswith("valid-"), f"examples/run/{f.name}")
    vec = _vec("screen-v1.json")
    for c in vec["control_mode"]:
        lines = [ln.encode() for ln in c["lines"]]
        got = scr_from_control(lines, sec_needles(c.get("keys", [])))
        for ln in got:
            for m in _msgs(v, ln):
                fails.append(f"screen control_mode {c['name']} seq {ln['seq']}: {m}")
        if "frames" in c:
            _expect(f"screen control_mode {c['name']}", got, c["frames"])
        if "joined" in c:
            _expect(f"screen control_mode {c['name']} joined", "".join(x.get("data", "") for x in got), c["joined"])
    for c in vec["utf8_split"]:
        got = scr_from_control([b"%output %0 " + bytes.fromhex(h) for h in c["chunks_hex"]])
        _expect(f"screen utf8_split {c['name']}", [x["data"] for x in got if x["type"] == "output"], c["data"])
    for c in vec["takeover"]:
        _expect(f"screen takeover {c['name']}", scr_takeover(c), c["result"])
    for c in vec["expiry"]:
        _expect(f"screen expiry {c['name']}", scr_expired(c), c["expired"])



# --- counts (counts.md, usage-counts.md) -----------------------------------------------------------------------------
import hmac

CNT_FIELDS = ("kind", "name", "source", "runs", "uses", "ok", "failed", "refused", "unknown", "seen")
NAMES_ALWAYS_SENT = ("admin", "builtin", "marketplace")  # P1: anything else (workspace, harness, none, unknown) is hidden


def cnt_items(case):
    """Reference counting with denominators: runs[].sees = kinds the run's agent tool can report."""
    runs, items = case["runs"], {}
    for inv in case.get("inventory", []):
        items.setdefault((inv["kind"], inv["name"], inv["source"]), {"uses": 0, "ok": 0, "failed": 0, "refused": 0, "unknown": 0, "used_runs": set()})
    for r in runs:
        for ev in r["events"]:
            it = items.setdefault((ev["kind"], ev["name"], ev["source"]), {"uses": 0, "ok": 0, "failed": 0, "refused": 0, "unknown": 0, "used_runs": set()})
            it["uses"] += 1
            it["used_runs"].add(r["run"])
            if ev.get("refused"):
                it["refused"] += 1
            elif ev["ok"] is True:
                it["ok"] += 1
            elif ev["ok"] is False:
                it["failed"] += 1
            else:
                it["unknown"] += 1
    out = []
    for (kind, name, source), it in sorted(items.items()):
        of = sum(1 for r in runs if kind in r["sees"])
        used = len(it["used_runs"])
        seen = "yes" if it["uses"] else ("not_seen" if of else "unknown")
        out.append({"kind": kind, "name": name, "source": source, "runs": {"used": used, "of": max(of, used), "unseen": len(runs) - max(of, used)},
                    "uses": it["uses"], "ok": it["ok"], "failed": it["failed"], "refused": it["refused"], "unknown": it["unknown"], "seen": seen})
    return out


def usage_name(kind, name, source, share_names, salt):
    if source in NAMES_ALWAYS_SENT or share_names:
        return {"name": name, "ref": None}
    return {"name": None, "ref": "h_" + hmac.new(salt.encode(), f"{kind}:{name}".encode(), hashlib.sha256).hexdigest()[:16]}


def usage_queue(c):
    if not c["share_counts"] or c["policy"] == "off":
        return {"send": [], "drop": sorted(c["pending"])}
    today = datetime.strptime(c["today"], "%Y-%m-%d")
    old = [d for d in c["pending"] if (today - datetime.strptime(d, "%Y-%m-%d")).days > 60]
    keep = sorted(d for d in c["pending"] if d not in old and d != c["today"])
    return {"send": keep if c["connected"] else [], "drop": sorted(old)}


def kind_counts():
    va, vd, vu, vp = (_w("counts", d) for d in ("answer", "day_file", "upload", "policy"))
    _core_clean("counts")
    _examples("counts", lambda d: _msgs(va, d))
    _examples("counts-day", lambda d: _msgs(vd, d))
    _examples("usage-upload", lambda d: _msgs(vu, d))
    _examples("usage-policy", lambda d: _msgs(vp, d))
    vec = _vec("counts-v1.json")
    for c in vec["denominators"]:
        _expect(f"counts denominators {c['name']}", cnt_items(c), c["items"])
    for c in vec["names"]:
        _expect(f"counts names {c['name']}", usage_name(c["kind"], c["item"], c["source"], c["share_names"], c["salt"]), c["sent"])
    for c in vec["queue"]:
        _expect(f"counts queue {c['name']}", usage_queue(c), c["expect"])
    for c in vec["idempotent"]:
        store = {}
        results = []
        for put in c["puts"]:
            key = (put["workspace"], put["day"])
            results.append("replaced" if key in store else "stored")
            store[key] = put["body"]
        _expect(f"counts idempotent {c['name']}", {"results": results, "days": len(store)}, c["expect"])



# --- human proof (human-proof.md, invariant H1) ----------------------------------------------------------------------
HP_MAX_LIFE = 60


def _b64u(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def hp_mint(key_hex, payload):
    body = "hp1." + _b64u(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    return body + "." + _b64u(hmac.new(bytes.fromhex(key_hex), body.encode(), hashlib.sha256).digest())


def hp_verify(c):
    """Reference check of a human-only call. Flags (--by, --from) and the environment are never trusted."""
    if c.get("agent_env"):
        return "agent_env"
    if c.get("home_trusted") is False:  # key, nonce store or settings came from an env-chosen orch home
        return "forged"
    proof = c.get("proof")
    if not proof:
        return "missing"
    parts = proof.split(".")
    if len(parts) != 3 or parts[0] != "hp1":
        return "forged"
    try:
        p = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except ValueError:
        return "forged"
    if not isinstance(p, dict) or _msgs(_w("human-proof", "payload"), p):
        return "forged"
    if p.get("dev"):  # test-human proof: only on a workspace with a dev RECORD in the guarded home (never a file)
        if not c.get("dev_record"):
            return "dev_on_real"
        key = c.get("dev_key")
        if not key or p["by"] != "human:test-human":
            return "forged"
    else:
        key = c["key"]
    want = _b64u(hmac.new(bytes.fromhex(key), f"hp1.{parts[1]}".encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(want, parts[2]):
        return "forged"
    if c.get("by_flag") is not None and c["by_flag"] != p["by"]:
        return "forged"
    if p["op"] != c["op"]:
        return "wrong_op"
    if p["target"] != c["target"]:
        return "wrong_target"
    if p["exp"] - p["iat"] > HP_MAX_LIFE or not p["iat"] <= c["now"] < p["exp"]:
        return "expired"
    if p["nonce"] in c.get("used_nonces", []):
        return "replayed"
    return "ok"


SETTING_DEFAULTS = {"focus.live_session": True, "focus.session_typing": False, "insights.share_counts": True,
                    "insights.share_names": False, "secret.allow_get": False, "conn.allow": False,
                    "workflow.agents_may_finish": False}


def hp_settle(c):
    """Effective value after each event. file:v = someone edited the file; proof:v = a person set it with a proof (the core
    writes file and record). Lowering in the file writes a tombstone record (false). Effective = file AND (record, or the
    default when no record ever existed)."""
    default = SETTING_DEFAULTS[c["setting"]]
    file_val, record, out = default, None, []
    for ev in c["events"]:
        if ev["by"] == "proof":
            file_val = record = ev["value"]
        else:
            file_val = ev["value"]
            if ev["value"] is False:
                record = False
        out.append(bool(file_val and (record if record is not None else default)))
    return out


def _pending_mac(key, workspace, ticket, line):
    canon = json.dumps({k: x for k, x in line.items() if k not in ("mac", "delivered_at", "human")}, sort_keys=True,
                       separators=(",", ":"), ensure_ascii=False)
    return _b64u(hmac.new(bytes.fromhex(key), f"pending1.{workspace}.{ticket}.{canon}".encode(), hashlib.sha256).digest())


def pending_is_human(c):
    """A pending line is a person's only with a valid MAC bound to this workspace and ticket; by/via/human are ignored."""
    line = c["line"]
    mac = line.get("mac")
    if not mac or line.get("kind") not in ("answer", "message", "text"):
        return False
    return hmac.compare_digest(_pending_mac(c["key"], c["workspace"], c["ticket"], line), mac)


def pending_deliver(c):
    """Deliver a line only when its id is not in the guarded delivered record (delivered_at is display only)."""
    return c["line"]["id"] not in c["delivered_ids"]


def _wontdo_mac(key, workspace, ticket, decision):
    """wontdo1.<workspace id>.<ticket id>.<canonical decision {check, wont_do, reason, text, covers, nonce}>: binds
    WHERE the decision belongs (ticket, step) and WHAT it is about (the step's text and covers); the nonce makes
    equal decisions differ. Freshness (replays, reused step ids) is the ledger's job, not the MAC's."""
    canon = json.dumps(decision, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return _b64u(hmac.new(bytes.fromhex(key), f"wontdo1.{workspace}.{ticket}.{canon}".encode(), hashlib.sha256).digest())


def wontdo_is_human(c):
    """A synced won't-do is a person's only via the receiving core's relay-authenticated sender or its own wontdo1 MAC."""
    if c.get("relay_authenticated_sender"):
        return True
    m = c.get("mac")
    return bool(m) and hmac.compare_digest(m, _wontdo_mac(c["key"], c["workspace"], c["ticket"], c["decision"]))


def verdict_checks(checklist):
    """sha256 hex of canonical JSON [[id, text, done is true, wont_do is true], ...]: WHAT a verdict accepted."""
    rows = [[x.get("id"), x.get("text"), x.get("done") is True, x.get("wont_do") is True] for x in checklist]
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def verdict_is_human(c):
    """Done needs a signed verdict (human-proof.md): a ticket entry counts only when the ledger is readable, the entry's
    MAC is the receiving core's own verdict1 MAC = HMAC-SHA256(human.key, "verdict1." + workspace id + "." + ticket id + "."
    + canonical JSON of {status: "done", kind, checks, nonce}) over the ticket's CURRENT checklist (`checks`), AND it is the
    CURRENT ledger entry for the ticket (a tombstone or a newer MAC makes it stale)."""
    m, cur = c.get("mac"), c.get("ledger_current")
    if c.get("ledger") != "ok" or not isinstance(m, str) or not m or not isinstance(cur, str):
        return False
    if c.get("kind") not in ("person", "agent"):
        return False
    record = {"status": "done", "kind": c["kind"], "checks": verdict_checks(c["checklist"]), "nonce": c["nonce"]}
    canon = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    want = _b64u(hmac.new(bytes.fromhex(c["key"]), f"verdict1.{c['workspace']}.{c['ticket']}.{canon}".encode(), hashlib.sha256).digest())
    return hmac.compare_digest(m, want) and hmac.compare_digest(m, cur)


def relay_conn(c):
    """Where relay calls go: only the record in the guarded home; a differing workspace file refuses; env never used."""
    rec = c.get("record")
    if not rec:
        return "not_connected"
    f = c.get("file")
    if f is not None and (f.get("url") != rec["url"] or f.get("workspace") != rec["workspace"]):
        return "refused"
    return {"url": rec["url"], "workspace": rec["workspace"], "token_from": "record", "proxy": None, "trust": "fixed"}


def dev_can_mark(c):
    """A workspace becomes dev only when a dev install creates it, and never once it has a human key."""
    return bool(c["install_dev"] and c["creating"] and not c["has_human_key"])


def _under(path, prefix):
    """Component-wise: is realpath `path` inside the literal `prefix` (both absolute POSIX strings)?"""
    pp, xp = [x for x in path.split("/") if x], [x for x in prefix.split("/") if x]
    return len(pp) > len(xp) and pp[: len(xp)] == xp


def home_ok(c):
    """Guarded orch home rule (secrets.md). Test paths exist only on a dev/test install, under the literal
    <account home>/.orch-test/ that lstats as a real directory owned by the user; paths are compared by realpath."""
    prefix = c["account_home"].rstrip("/") + "/.orch-test"
    active = c["install"] in ("dev", "test") and c["prefix_real_dir"]
    ws_test = active and _under(c["workspace_realpath"], prefix)
    default_home = c["account_home"].rstrip("/") + "/.orch-tool"
    if c["home_realpath"] == default_home:
        home = "default"
    elif active and _under(c["home_realpath"], prefix):
        home = "test"
    else:
        home = "other"
    return (not ws_test and home == "default") or (ws_test and home == "test")


def kind_human():
    vs = _w("human-proof", "settings_record")
    _examples("human-settings", lambda d: _msgs(vs, d))
    vec = _vec("human-proof-v1.json")
    for c in vec["verify"]:
        _expect(f"human verify {c['name']}", hp_verify(c), c["result"])
    for c in vec["concurrent"]:  # one nonce store under the key lock: the first call wins, the second is a replay
        used, got = [], []
        for call in c["calls"]:
            r = hp_verify({**call, "used_nonces": list(used)})
            if r == "ok":
                used.append(json.loads(base64.urlsafe_b64decode(call["proof"].split(".")[1] + "=="))["nonce"])
            got.append(r)
        _expect(f"human concurrent {c['name']}", got, c["results"])
    for c in vec["pending"]:
        _expect(f"human pending {c['name']}", pending_is_human(c), c["human"])
    for c in vec["deliver"]:
        _expect(f"human deliver {c['name']}", pending_deliver(c), c["deliver"])
    for c in vec["wont_do"]:
        _expect(f"human wont_do {c['name']}", wontdo_is_human(c), c["human"])
    for c in vec["verdict"]:
        _expect(f"human verdict {c['name']}", verdict_is_human(c), c["human"])
    for c in vec["relay"]:
        _expect(f"human relay {c['name']}", relay_conn(c), c["expect"])
    for c in vec["dev_mark"]:
        _expect(f"human dev_mark {c['name']}", dev_can_mark(c), c["ok"])
    for c in vec["home"]:
        _expect(f"human home {c['name']}", home_ok(c), c["ok"])
    for c in vec["settle"]:
        _expect(f"human settle {c['name']}", hp_settle(c), c["effective"])
    if set(SETTING_DEFAULTS) != set(json.loads((HERE / "vectors" / "human-proof-v1.json").read_text(encoding="utf-8"))["settings"]):
        fails.append("human: SETTING_DEFAULTS and vectors settings differ")



# --- proposals (proposal.md) -----------------------------------------------------------------------------------------
CHECKUP_ALLOWED = {("record", "query"), ("record", "tail"), ("record", "counts"), ("insights", "propose"), ("ticket", "list"),
                   ("ticket", "show"), ("conn", "list"), ("log", None), ("check", None)}
SHELL_META = re.compile(r"[;&|`$<>\\\n(){}*?~]")


def checkup_allowed(c):
    """The read-only list of a check-up run (an agent without one runs normally): the whole shell command must be
    `orch <cmd> [<sub>] ...` from the list, no shell syntax; log/check only on the check-up's own ticket."""
    cmd = c["command"]
    if SHELL_META.search(cmd):
        return False
    try:
        argv = shlex.split(cmd)
    except ValueError:
        return False
    if len(argv) < 2 or argv[0] != "orch":
        return False
    top, sub = argv[1], (argv[2] if len(argv) > 2 else None)
    if (top, sub) not in CHECKUP_ALLOWED and (top, None) not in CHECKUP_ALLOWED:
        return False
    if top in ("log", "check"):
        rest = [a for a in argv[2:] if not a.startswith("-")]
        tick = rest[1] if top == "check" and len(rest) > 1 and rest[0] in ("add", "done", "start") else (rest[0] if rest else None)
        if tick != c["own_ticket"]:
            return False
    return True


def change_sha256(change):
    if change is None:
        return None
    return "sha256:" + hashlib.sha256(json.dumps(change["files"], sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def proposal_from_draft(draft, ctx):
    """`orch insights propose` builds the stored proposal; the agent's draft supplies only its own fields. 'refused:<why>'."""
    if _msgs(_w("proposal", "draft"), draft):
        return "refused:invalid"
    if ctx.get("checkup") is None:
        return "refused:not_checkup"
    t = draft["target"]
    if draft["kind"] == "skill.new" and (t["name"].startswith("orch") or t["name"] in ctx["existing_names"]):
        return "refused:name_taken"
    files = None
    if draft["change"] is not None:
        files = [{"path": f["path"], "before": ctx["file_hashes"].get(f["path"]), "after": f["after"]} for f in draft["change"]["files"]]
    change = None if files is None else {"files": files}
    return {"schema": "orch.proposal/1", "id": ctx["id"], "created_at": ctx["now"], "checkup": ctx["checkup"],
            "kind": draft["kind"], "title": draft["title"], "plain": draft["plain"], "likely": draft["likely"],
            "evidence": draft["evidence"],
            "target": {"kind": t["kind"], "name": t["name"], "source": "new" if draft["kind"] == "skill.new" else ctx["source"],
                       "version": None if draft["kind"] == "skill.new" else ctx["version"]},
            "change": change, "change_sha256": change_sha256(change),
            "tests": {"state": "not_run", "cases": [], "ran_at": None, "hash": None}, "status": "proposed", "decided": None, "applied": None}


def proposal_hash(doc):
    """sha256 over what a person reads and what gets written (id, kind, title, plain, likely, evidence, target, change),
    canonical JSON. The test records it; Accept refuses when the file no longer hashes to it."""
    core = {k: doc.get(k) for k in ("id", "kind", "title", "plain", "likely", "evidence", "target", "change")}
    return "sha256:" + hashlib.sha256(json.dumps(core, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def proposal_step(c):
    """One decision on the proposal file (c["file"]); c["status"], c["tests"] (state), c["tests_hash"] (what the test saw),
    c["current_version"] (the skill now), c["applied_after"]. Returns the new status or a refusal code."""
    act, st = c["action"], c["status"]
    if act == "skill_changed":
        return "stale" if st in ("proposed", "tested") else st
    if act == "tests_done":
        return "tested" if st == "proposed" and c["tests"] == "passed" else st
    if act == "reject":
        return "rejected" if st in ("proposed", "tested", "stale") else "conflict"
    if act == "accept":
        if c["file"]["target"]["source"] == "admin":
            return "admin_only"
        if st != "tested" or c["tests"] != "passed":
            return "not_tested"
        if c["tests_hash"] != proposal_hash(c["file"]):
            return "changed"
        if c["current_version"] != c["file"]["target"]["version"]:
            return "stale"
        return "accepted"
    if act == "rollback":
        if st != "accepted":
            return "conflict"
        return "rolled_back" if c["current_version"] == c["applied_after"] else "conflict"
    return "invalid"


def kind_proposal():
    v = _w("proposal")
    _examples("proposal", lambda d: _msgs(v, d))
    vec = _vec("proposal-v1.json")
    for c in vec["steps"]:
        _expect(f"proposal steps {c['name']}", proposal_step(c), c["result"])
    vd = _w("proposal", "draft")
    _examples("proposal-draft", lambda d: _msgs(vd, d))
    for c in vec["checkup_commands"]:
        _expect(f"proposal checkup_commands {c['command']!r}", checkup_allowed(c), c["allowed"])
    for c in vec["from_draft"]:
        got = proposal_from_draft(c["draft"], c["ctx"])
        if isinstance(got, dict):
            for m in _msgs(v, got):
                fails.append(f"proposal from_draft {c['name']}: stored proposal not valid: {m}")
        _expect(f"proposal from_draft {c['name']}", got, c["expect"])


# --- diag (diag.md) --------------------------------------------------------------------------------------------------
def kind_diag():
    ve = _w("diag")
    _core_clean("diag")
    _examples("diag", lambda d: _msgs(ve, d))
    vec = _vec("diag-v1.json")
    for c in vec["events"]:
        _expect(f"diag vector {c['name']}", not _msgs(ve, c["event"]), c["valid"])
    name = re.compile(ve.schema["$defs"]["event"]["properties"]["ev"]["pattern"])
    for c in vec["names"]:
        _expect(f"diag event name {c['ev']!r}", bool(name.fullmatch(c["ev"])), c["valid"])


# --- review cards on the phone (relay-api.md "Review cards on the phone") --------------------------------------------
RC_CARD_MAX, RC_VERDICT_MAX, RC_FILES_MAX = 65536, 8192, 20 * 1024 * 1024
RC_RESULT_TEXT = {"applied": "Got it", "changed": "This changed. Look at it again", "decided": "Already decided"}


def _rc_bytes(o):
    return len(json.dumps(o, separators=(",", ":"), ensure_ascii=False).encode())


def _rc_srcs(pv):
    """Every card_src in a wire preview (leaf src, compare sides, option previews)."""
    if not isinstance(pv, dict):
        return []
    out = [pv["src"]] if isinstance(pv.get("src"), dict) else []
    for side in ("before", "after"):
        out += _rc_srcs(pv.get(side))
    for o in pv.get("options") or []:
        out += _rc_srcs(o.get("preview"))
    return out


def _rc_tables(pv):
    if not isinstance(pv, dict):
        return []
    out = [pv] if pv.get("type") == "table" else []
    for side in ("before", "after"):
        out += _rc_tables(pv.get(side))
    for o in pv.get("options") or []:
        out += _rc_tables(o.get("preview"))
    return out


def rc_relay_question(msg, blobs, vmsg):
    """Reference intake of a question with a card: (status, error)."""
    if _msgs(vmsg, msg):
        return 422, "invalid"
    b = msg["body"]
    card, files = b.get("card"), b.get("card_files") or []
    if card is None:
        return 201, None
    if _rc_bytes(card) > RC_CARD_MAX:
        return 422, "invalid"
    pv = card.get("preview") or {}
    ids = [o["id"] for o in pv.get("options") or []]
    if len(ids) != len(set(ids)):
        return 422, "invalid"
    if any(len(r) != len(t["cols"]) for t in _rc_tables(pv) for r in t["rows"]):
        return 422, "invalid"
    if any(s.get("file") is not None and s["file"] >= len(files) for s in _rc_srcs(pv)):
        return 422, "invalid"
    for f in files:
        st = blobs.get(f["blob_id"])
        if st is None or st["uploader"] != msg["from"]:
            return 404, "not_found"
        if st["size"] != f["size"] or st["sha256"] != f["sha256"]:
            return 422, "invalid"
    if sum(f["size"] for f in files) > RC_FILES_MAX:
        return 422, "invalid"
    return 201, None


def rc_relay_answer(req, phone, paired, questions, answered, blobs, vreq):
    """Reference POST /v1/phone/answer for the verdict rules: (status, error)."""
    if _msgs(vreq, req):
        return 422, "invalid"
    q = questions.get(req["question_message_id"])
    if q is None or q["from"] not in paired.get(phone, {}).get("workspaces", []) or q["to"] not in ("phones", phone):
        return 404, "not_found"
    if q["id"] in answered:
        return 409, "already_answered"
    v = req.get("verdict")
    if v is not None:
        if "digest" not in q["body"] or v["digest"] != q["body"]["digest"] or _rc_bytes(v) > RC_VERDICT_MAX:
            return 422, "invalid"
        for vo in ((v.get("note") or {}).get("words") or {}).get("voice") or []:
            st = blobs.get(vo["blob_id"])
            if st is None or st["uploader"] != phone:
                return 404, "not_found"
        for f in (v.get("note") or {}).get("files") or []:
            st = blobs.get(f["blob_id"])
            if st is None or st["uploader"] != phone:
                return 404, "not_found"
            if st["size"] != f["size"]:
                return 422, "invalid"
    return 201, None


def kind_review_card():
    vm, vreq, vverdict = _w("message"), _w("phone-api", "answer_request"), _w("message", "verdict")
    vec = _vec("review-card-v1.json")
    for s in vec["question_shapes"] + vec["review_result_shapes"]:
        _expect(f"review-card shape {s['name']}", not _msgs(vm, s["message"]), s["schema"])
    for s in vec["answer_requests"]:
        _expect(f"review-card answer_request {s['name']}", not _msgs(vreq, s["request"]), s["schema"])
    ra = vec["relay_answer"]
    _expect("review-card relay_answer valid", _msgs(vm, ra["message"]), [])
    _expect("review-card relay_answer verdict copied", ra["message"]["body"]["verdict"], ra["request"]["verdict"])
    for q in vec["stored_questions"]:
        hit = next(s["message"] for s in vec["question_shapes"] if s["message"]["body"].get("question_id") == q["id"])
        sent = {k: q.get(k) for k in ("id", "text", "options", "kind", "action", "recommended")}
        sent.update({k: q[k] for k in ("card", "shown") if q.get(k) is not None})
        dg = hashlib.sha256(json.dumps(sent, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        _expect(f"review-card digest {q['id']}", (hit["body"]["digest"], vec["digests"][q["id"]]), (dg, dg))
    rl = vec["relay"]
    questions = {m["id"]: m for m in [s["message"] for s in vec["question_shapes"][:3]] + [rl["plain_question"]]}
    answered = set()
    for c in rl["cases"]:
        if c["call"] == "POST /v1/messages" and c["body"].get("type") == "question":
            got = rc_relay_question(c["body"], rl["blobs"], vm)
            if c["name"] == "question-files-over-20mb":  # the vector's note: blobs of these ids are 8 MB each
                big = {**rl["blobs"], **{f["blob_id"]: {**rl["blobs"][f["blob_id"]], "size": f["size"]} for f in c["body"]["body"]["card_files"]}}
                got = rc_relay_question(c["body"], big, vm)
            _expect(f"review-card relay {c['name']}", list(got), [c["status"], c.get("error")])
        elif c["call"] == "POST /v1/phone/answer":
            got = rc_relay_answer(c["body"], c["as"], rl["paired"], questions, answered, rl["blobs"], vreq)
            _expect(f"review-card relay {c['name']}", list(got), [c["status"], c.get("error")])
            if got[0] == 201:
                answered.add(c["body"]["question_message_id"])
        elif c["call"] == "POST /v1/messages":  # a review_result: the schema part of the relay rules
            schema_ok = not _msgs(vm, c["body"])
            _expect(f"review-card relay {c['name']} schema", schema_ok, c["status"] != 422 or c["name"] == "result-ticket-differs")
    for c in vec["workspace"]:
        r = c["expect"].get("review_result")
        if r is not None:
            key = (r["result"], r.get("reason")) if r["result"] == "refused" else r["result"]
            text = RC_RESULT_TEXT.get(key, "Couldn't use your answer")
            m = {"schema": "orch.msg/1", "id": "m_wsres00000000001", "from": vec["workspace_id"], "to": c["from"], "type": "text",
                 "created_at": "2026-11-15T09:02:00Z", "ticket": vec["ticket"], "reply_to": "m_card000000000004", "body": {"text": text, "review_result": r}}
            for e in _msgs(vm, m):
                fails.append(f"review-card workspace {c['name']}: review_result not valid: {e}")
        if "verdict" in c["body"]:
            for e in _msgs(vverdict, c["body"]["verdict"]):
                fails.append(f"review-card workspace {c['name']}: verdict not valid: {e}")
    rq = _vec("review-question-v1.json")
    _expect("review-question question (old)", _msgs(vm, rq["question"]), [])
    _expect("review-question question_with_digest", _msgs(vm, rq["question_with_digest"]), [])
    for c in rq["verdict_cases"]:
        for e in _msgs(vverdict, c["verdict"]):
            fails.append(f"review-question verdict_cases {c['name']}: {e}")
        if c["result"] is not None:
            r = c["result"]
            key = (r["result"], r.get("reason")) if r["result"] == "refused" else r["result"]
            m = {"schema": "orch.msg/1", "id": "m_wsres00000000002", "from": rq["question"]["from"], "to": "ph_iphone0001", "type": "text",
                 "created_at": "2026-11-15T09:02:00Z", "ticket": rq["question"]["ticket"], "reply_to": rq["question_with_digest"]["id"],
                 "body": {"text": RC_RESULT_TEXT.get(key, "Couldn't use your answer"), "review_result": r}}
            for e in _msgs(vm, m):
                fails.append(f"review-question verdict_cases {c['name']}: result not valid: {e}")


def kind_phone_discard():
    """Discard on the phone (ORCH-3336): answer_request shapes, the answer bodies the relay builds, the workspace cases."""
    vm, vreq = _w("message"), _w("phone-api", "answer_request")
    vec = _vec("phone-discard-v1.json")
    for s in vec["answer_requests"]:
        _expect(f"phone-discard answer_request {s['name']}", not _msgs(vreq, s["request"]), s["schema"])
    qs = {q["id"]: q for q in vec["questions"]}
    for c in vec["relay"]:
        q = qs[c["question"]]
        ok = not _msgs(vreq, c["request"])
        if ok and c["request"].get("discard") is True and not re.fullmatch(r"q[0-9]+", q["question_id"]):
            ok = False  # the relay rule beyond the schema: only a ticket question
        _expect(f"phone-discard relay {c['name']}", [201 if ok else 422, None if ok else "invalid"], [c["status"], c.get("error")])
        if ok:
            body = {"question_id": q["question_id"], "answer": c["request"]["answer"]}
            if c["request"].get("discard") is True:
                body["discard"] = True
            _expect(f"phone-discard relay {c['name']} body", body, c["body"])
    for c in vec["workspace"] + [{"name": "old-workspace", "from": vec["phone_id"], "body": vec["old_workspace"]["body"]}]:
        m = {"schema": "orch.msg/1", "id": "m_dans000000000001", "from": c["from"], "to": vec["workspace_id"], "type": "answer",
             "created_at": "2026-11-15T09:02:00Z", "ticket": vec["ticket"], "reply_to": "m_dq00000000000001", "body": c["body"]}
        _expect(f"phone-discard workspace {c['name']} valid", _msgs(vm, m), [])


def kind_tool_alert():
    """Tool warning on the phone (tool-alert.md, vectors/tool-alert-v1.json): every valid / invalid message, and every
    body the workspace sends, against message.schema.json."""
    vm = _w("message")
    vec = _vec("tool-alert-v1.json")
    for c in vec["valid"]:
        _expect(f"tool-alert valid {c['name']}", _msgs(vm, c["message"]), [])
    for c in vec["invalid"]:
        _expect(f"tool-alert invalid {c['name']} is refused", bool(_msgs(vm, c["message"])), True)
    for c in vec["workspace"]:
        for n, body in enumerate(c["send"]):
            m = {"schema": "orch.msg/1", "id": f"m_alertws{n:09d}", "from": vec["workspace_id"], "to": "phones",
                 "type": "text", "created_at": vec["now"], "body": body}
            _expect(f"tool-alert workspace {c['name']} send {n}", _msgs(vm, m), [])
    for c in vec["phone"]:
        for item in c["messages"]:
            if "tool_alert" in item["message"]["body"] and c["name"] != "malformed-ignored":
                _expect(f"tool-alert phone {c['name']} {item['message']['id']}", _msgs(vm, item["message"]), [])


def kind_sorted_phone():
    """Sorted for you on the phone (ORCH-3430, vectors/sorted-phone-v1.json): every valid / invalid message, every
    message a relay case sends, every phone send request (phone-api.schema.json) and every body the workspace sends,
    against the schemas."""
    vm, vp = _w("message"), _w("phone-api", "send_request")
    vec = _vec("sorted-phone-v1.json")
    for c in vec["valid"]:
        _expect(f"sorted-phone valid {c['name']}", _msgs(vm, c["message"]), [])
    for c in vec["invalid"]:
        _expect(f"sorted-phone invalid {c['name']} is refused", bool(_msgs(vm, c["message"])), True)
    for c in vec["relay"]:
        if "message" in c:
            ok = not _msgs(vm, c["message"])
            want = c.get("error") != "invalid" or c.get("beyond_schema", False)  # beyond: the relay's size cap
            _expect(f"sorted-phone relay {c['name']} schema", ok, want)
        else:
            ok = not _msgs(vp, c["request"])
            _expect(f"sorted-phone relay {c['name']} request", ok, c.get("error") != "invalid")
    for c in vec["workspace"]:
        if c["sorted"] is None:
            continue
        m = {"schema": "orch.msg/1", "id": "m_sw00000000000001", "from": vec["workspace_id"], "to": vec["phone_id"],
             "type": "text", "created_at": "2026-12-09T10:00:00Z", "reply_to": c["view"]["id"] if c["view"] else "m_so00000000000001",
             "body": {"text": c["text"], "general": True, "update": {"kind": "note"}, "sorted": c["sorted"]}}
        _expect(f"sorted-phone workspace {c['name']}", _msgs(vm, m), [])


def kind_inbox_phone():
    """The Inbox on the phone (ORCH-4005, vectors/inbox-phone-v1.json): every valid / invalid message, every message a
    relay case sends and every phone send request (phone-api.schema.json) against the schemas."""
    vm, vp = _w("message"), _w("phone-api", "send_request")
    vec = _vec("inbox-phone-v1.json")
    for c in vec["valid"]:
        _expect(f"inbox-phone valid {c['name']}", _msgs(vm, c["message"]), [])
    for c in vec["invalid"]:
        _expect(f"inbox-phone invalid {c['name']} is refused", bool(_msgs(vm, c["message"])), True)
    for c in vec["relay"]:
        if "message" in c:
            ok = not _msgs(vm, c["message"])
            want = c.get("error") != "invalid" or c.get("beyond_schema", False)  # beyond: the relay's size cap
            _expect(f"inbox-phone relay {c['name']} schema", ok, want)
        else:
            ok = not _msgs(vp, c["request"])
            _expect(f"inbox-phone relay {c['name']} request", ok, c.get("error") != "invalid")


def kind_phone_find():
    """Find a ticket (ORCH-5923, vectors/phone-find-v1.json): every phone request, the body the relay stores for it and
    every answer against the schemas."""
    vm, vp, v2 = _w("message"), _w("phone-api", "send_request"), _w("message-v2")
    vec = _vec("phone-find-v1.json")
    for c in vec["requests"]:
        _expect(f"phone-find request {c['name']}", not _msgs(vp, c["request"]), c["expect"] == 201)
        if "stored_body" in c:
            m = {"schema": "orch.msg/1", "id": "m_ff00000000000001", "from": "ph_iphone0001", "to": c["request"]["to"],
                 "type": "text", "created_at": "2026-12-25T10:00:00Z", "body": c["stored_body"]}
            _expect(f"phone-find stored {c['name']}", _msgs(vm, m), [])
            _expect(f"phone-find from a workspace {c['name']}", bool(_msgs(vm, {**m, "from": "ws_pilatus001"})), True)
    for c in vec["answers"]:
        _expect(f"phone-find answer {c['name']}", not _msgs(v2, c["message"]), c["ok"])


# --- message standard (message-standard.md, message-v2.schema.json, vectors/message-standard-v1.json; §12 below) -----
# These functions are the contract's model of each rule (what must come out), not the relay's code: the relay and the
# workspace keep the records durable and atomic (§6.4); the model says which answer each case must get.
MS_SETTLED = {"answered", "allowed", "refused", "expired", "taken_back"}  # §6.2: the request or command is decided
MS_NEXT = {  # state value -> values it may move to (§6.2)
    "open": {"read", "answered", "allowed", "refused", "expired", "taken_back"},
    "read": {"answered", "allowed", "refused", "expired", "taken_back"},
    "allowed": {"started", "expired", "taken_back"},
    "started": {"finished", "failed"},
}
MS_WHERE_WORDS = {"workspace": "in the workspace", "phone": "on the phone", "browser": "in the browser", "other_workspace": "in another workspace", "orch": "by orch"}
MS_PAIR = {"message": "text", "files": "files", "request": "text", "open_chat": "talk", "make_ticket": "delegate", "start_ticket": "start"}
MS_COMMANDS = ("open_chat", "make_ticket", "start_ticket", "stop_ticket")
MS_CTRL = r"[\u0000-\u0009\u000b-\u001f\u007f-\u009f​-‏  ‪-‮⁦-⁩﻿]"


def ms_summary(text):
    """§4.1: required, 1..200 code points after NFC, at most one line break, no table row or code fence."""
    if not isinstance(text, str) or not text.strip():
        return "empty"
    t = unicodedata.normalize("NFC", text)
    if len(t) > 200:
        return "too_long"
    if t.count("\n") > 1:
        return "too_many_lines"
    if "```" in t or re.search(r"^\s*\|.*\|\s*$", t, re.M):
        return "table_or_code"
    if re.search(MS_CTRL, t):
        return "control_char"
    return "ok"


def ms_limits(m):
    """§3.6: byte caps, counted as compact UTF-8."""
    if len(m.get("details", "").encode("utf-8")) > 65536:
        return "details_too_big"
    tv = (m.get("state") or {}).get("ticket_view")
    if tv is not None and len(json.dumps(tv, separators=(",", ":"), ensure_ascii=False).encode("utf-8")) > 16384:
        return "ticket_view_too_big"
    return "ok"


def ms_fallback_summary(text):
    """§4.3: an older message without summary: its first non-empty line, cut at 199 code points plus an ellipsis."""
    line = next((ln.strip() for ln in unicodedata.normalize("NFC", text or "").splitlines() if ln.strip()), "")
    line = re.sub(r"[\u0000-\u001f\u007f-\u009f​-‏  ‪-‮⁦-⁩﻿]", "", line).lstrip("#>*- ").strip()
    if not line:
        return "(no text)"
    return line if len(line) <= 200 else line[:199] + "…"


def ms_rest(text, summary):
    """§4.3: Details of an older message = its text without the line that became the summary (no repeat)."""
    t = (text or "").strip()
    first = next((ln for ln in t.splitlines() if ln.strip()), "")
    if ms_fallback_summary(first) == summary and not summary.endswith("…"):
        t = t[t.index(first) + len(first):].strip()
    return t


def ms_params_sha(m):
    c = m["command"]
    p = {"subtype": m["subtype"], "target": c["target"], "chat": m["chat"]}
    for k in ("title", "task", "ticket", "members", "limits", "run"):
        if k in c:
            p[k] = c[k]
    return hashlib.sha256(json.dumps(p, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def ms_actions(m):
    """§5.1: the permissions a message needs, every one checked on its own; attachments need files on every kind."""
    if m["kind"] == "command":
        acts = [m["subtype"]] if m["subtype"] in MS_COMMANDS else ["unknown"]
    else:
        acts = ["request" if m["kind"] == "request" else "message"]
    if any(a.get("kind") != "link" for a in m.get("attachments", [])):
        acts.append("files")
    return acts


def ms_file_refs_ok(m):
    """§4.5: every file an option shows must be one of the message's own attachments (one place to check)."""
    ids = {a.get("id") for a in m.get("attachments", []) if a.get("id")}
    return all(o["file"] in ids for o in (m.get("request") or {}).get("options", []) if "file" in o)


def ms_grant_live(g, now):
    return "taken_back_at" not in g and ("expires_at" not in g or g["expires_at"] > now)


def ms_grant_covers(g, m):
    """§5.5: does the grant's scope cover this command? Only hashed fields count; an unknown scope never matches."""
    sc = g["scope"]
    if sc["of"] == "chat":
        return sc.get("chat") == m["chat"]
    if sc["of"] == "ticket":
        t = m["command"].get("ticket") or {}
        return t.get("owner") == g["receiver"] and sc.get("ticket") == t.get("id")
    return sc["of"] == "workspace"


def ms_grant_fits(g, sender, m, now):
    return (ms_grant_live(g, now) and g["sender"] == sender and g["receiver"] == m["command"]["target"]
            and g["action"] == m["subtype"] and ms_grant_covers(g, m))


def ms_authorize(c):
    """§5: relay check (sender = sign-in, pair rule per action, membership, file references), then the receiver's check."""
    m, now = c["message"], c["now"]
    sender = c["signed_in"]
    if m["from"] != sender or "via" in m:
        return "refused_sender"
    acts = ms_actions(m)
    if "unknown" in acts:
        return "refused_unknown_action"
    if not ms_file_refs_ok(m):
        return "refused_file_ref"
    if m.get("chat") and c.get("members") is not None and sender not in c["members"]:
        return "refused_not_member"
    kind = sender.split("_")[0] if not sender.startswith("webhook:") else "webhook"
    if "stop_ticket" in acts and kind != "ph":
        return "refused_pair"  # only a person's own device stops a helper (ORCH-5928)
    for a in acts:
        if kind == "ws":
            if MS_PAIR[a] not in c.get("pair", {}).get(f"{sender}>{m['to']}", []):
                return "refused_pair"
        elif kind == "ph":
            if m["to"] not in c.get("phone_list", []):
                return "refused_pair"
        elif kind == "webhook":
            if a not in c.get("webhook_actions", ["message"]):
                return "refused_pair"
        else:  # admin, sub_, phones or anything new: no chat item from them through this path
            return "refused_sender"
    if m["kind"] == "state":
        return "deliver" if ms_state_writer(c) == "ok" else "refused_state_writer"
    if m["kind"] != "command":
        return "deliver"
    cmd = m["command"]
    if cmd["target"] != m["to"]:
        return "refused_target"
    if cmd["params_sha256"] != ms_params_sha(m):
        return "refused_params"
    if "expires_at" in cmd and cmd["expires_at"] <= now:
        return "refused_expired"
    if m["subtype"] == "stop_ticket":
        # never a card, never an Always: who may start work here may stop it (the relay does not know: may_start absent)
        return "run" if c.get("may_start", True) else "refused_right"
    if any(ms_grant_fits(g, sender, m, now) for g in c.get("grants", [])):
        return "run"
    if kind == "ws":
        return "ask_person"
    if kind == "ph":
        return "run" if any(ms_grant_fits(g, sender, m, now) for g in c.get("phone_rights", [])) else "ask_person"
    return "refused_pair"


def ms_state_writer(c):
    """§6.5: who may write which state. The item's owner (the requester of a request, the target of a command) for
    item; the person themself for read; the receiving workspace for grant; the ticket's owner for ticket."""
    m, who = c["message"], c["signed_in"]
    st, sub = m["state"], m["subtype"]
    if sub == "item":
        it = c.get("items", {}).get(st.get("of"))
        if not it:
            return "unknown_item"
        owner = it["from"] if it["kind"] == "request" else it["target"] if it["kind"] == "command" else it["from"]
        if who != owner:
            return "not_owner"
        if it["kind"] == "command" and st["value"] in ("allowed", "refused"):  # backed by a person's decision or a grant
            if c.get("decided", {}).get(st["of"]) != st["value"]:
                return "no_decision"
        return "ok"
    if sub == "read":
        if st["reader"] != c.get("signed_in_person"):
            return "not_reader"
        return "ok" if st["read_up_to"] <= c.get("last_seq", 0) else "beyond_last"
    if sub == "grant":  # a new grant needs the person's Always decision it came from; Take back needs a person
        g = st["grant"]
        if who != g["receiver"]:
            return "not_receiver"
        d = c.get("decisions", {}).get(g["id"])
        if "taken_back_at" in g:  # a grant on record, taken back by a person who may decide, as recorded
            tb = c.get("take_backs", {}).get(g["id"])
            ok = g["id"] in c.get("grants_on_record", []) and tb and tb["by"] == g.get("taken_back_by") and tb["by"] in c.get("deciders", [])
            return "ok" if ok else "no_decision"
        return "ok" if d and d["choice"] == "always" and d["by"] == g["created_by"] else "no_decision"
    if sub == "ticket":  # the owner comes from the receiver's own record of that ticket, never from the message
        known = c.get("tickets", {}).get((m.get("ticket") or {}).get("id"))
        if not known:
            return "unknown_ticket"
        return "ok" if known["owner"] == who == m["ticket"]["owner"] else "not_owner"
    if sub == "found":  # the workspace a phone asked answers about its own tickets
        return "ok" if who == m["from"] and re.fullmatch(MS_WS, who) else "not_owner"
    return "unknown_subtype"


def ms_decide(c):
    """§5.3-5.5: a decision resolves exactly one pending command; only a person who may decide at the target, logged
    in as themself; Always is a grant whose scope covers the command."""
    cmd, d, st = c["command"], c["decision"], c.get("state", "open")
    by = d["decision"].get("by", "")
    if not by.startswith("human:") or by != c.get("signed_in_person") or by not in c.get("deciders", []):
        return "refused_not_person"
    if d.get("reply_to") != cmd["id"]:
        return "refused_wrong_command"
    if st in MS_SETTLED or st in ("started", "finished", "failed"):
        return "refused_resolved"
    if "expires_at" in cmd["command"] and cmd["command"]["expires_at"] <= c["now"]:
        return "refused_expired"
    if d["decision"]["params_sha256"] != cmd["command"]["params_sha256"] or cmd["command"]["params_sha256"] != ms_params_sha(cmd):
        return "refused_params"
    ch = d["decision"]["choice"]
    if ch == "no":
        return "refused"
    if ch == "always":
        g = d["decision"].get("grant")
        if (not g or g["sender"] != cmd["from"] or g["receiver"] != cmd["command"]["target"] or g["action"] != cmd["subtype"]
                or g["created_by"] != by or not ms_grant_live(g, c["now"]) or not ms_grant_covers(g, cmd)):
            return "refused_grant_scope"
    return "allowed"


def ms_answer(c):
    """§6.2: an answer counts only from a listed respondent signed in as themself, with an option of that request (or
    own words where free_text), while the request is open and not expired; a phone answer needs its client_id."""
    r, a, st = c["request"], c["answer"], c.get("state", "open")
    by = a["answer"].get("by", "")
    resp = [c.get("owner_person") if x == "human:owner" else x for x in r["request"]["respondents"]]
    if by not in resp or by != c.get("signed_in_person", c.get("signed_in")):
        return "refused_not_respondent"
    if a.get("reply_to") != r["id"]:
        return "refused_wrong_request"
    if st in MS_SETTLED:
        return "refused_resolved"
    if "expires_at" in r["request"] and r["request"]["expires_at"] <= c["now"]:
        return "refused_expired"
    opt = a["answer"]["option"]
    if opt == "other":
        if not r["request"].get("free_text") or not a["answer"].get("text"):
            return "refused_option"
    elif opt not in {o["id"] for o in r["request"]["options"]}:
        return "refused_option"
    if a.get("via", {}).get("by") == "phone" and "client_id" not in a["answer"]:
        return "refused_no_client_id"
    return "answered"


def ms_fold(events):
    """§6.2: fold the state events of one item in the owner's `rev` order (the owner is the one sequencer). Values only
    move forward; once settled, another settled value is ignored. A missing rev = `gap` (ask the owner for the state)."""
    cur = {"value": "open", "where": None, "ignored": 0, "gap": False}
    evs = sorted(events, key=lambda e: e.get("rev", 0))
    revs = [e["rev"] for e in evs if "rev" in e]
    cur["gap"] = bool(revs) and revs != list(range(revs[0], revs[0] + len(revs)))
    for e in evs:
        v = e["value"]
        if v in MS_NEXT.get(cur["value"], set()):
            cur.update(value=v, where=e.get("where"))
        else:
            cur["ignored"] += 1
    v, w = cur["value"], cur["where"]
    words = {"answered": "Answered", "allowed": "Allowed", "refused": "Not allowed", "expired": "No longer needed",
             "taken_back": "No longer needed", "finished": "Finished", "failed": "Failed", "started": "Started"}
    label = words.get(v, "Open" if v == "open" else "Read")
    if v in ("answered", "allowed", "refused") and w:
        label = f"{label} {MS_WHERE_WORDS[w]}"
    cur["label"] = label
    return cur


def ms_read(marks, last_seq):
    """§6.3: read marks per reader only grow and never pass the chat's last seq; the highest wins in any order."""
    out = {}
    for mk in marks:
        out[mk["reader"]] = min(last_seq, max(out.get(mk["reader"], 0), mk["read_up_to"]))
    return out


def ms_runs(deliveries):
    """§6.4: one execution record per (sender, command id); a retry or a second device never runs it twice."""
    seen, runs = {}, 0
    for d in deliveries:
        k = (d["from"], d["id"])
        if k in seen:
            if seen[k] != d["params_sha256"]:
                return "conflict"
            continue
        seen[k] = d["params_sha256"]
        runs += 1
    return runs


def ms_route(c):
    """§3.5: what the receiving workspace does with an arriving message (the ORCH-2575 router reads only these fields).
    State and commands go to their own handlers first; only messages and requests reach ticket routing."""
    m, me = c["message"], c["me"]
    if m["kind"] == "state":
        return "state"
    if m["kind"] == "command":
        return "new_request" if m["subtype"] == "make_ticket" else "command"
    open_t, conn = c.get("open_tickets", []), c.get("connected", {})
    t = m.get("ticket")
    if t and t["owner"] == me and t["id"] in open_t:
        return "connected_ticket" if m["from"] in conn.get(t["id"], []) else "new_request"
    rt = c.get("sent_by_ticket", {}).get(m.get("reply_to"))
    if rt:
        return "connected_ticket" if rt in open_t and m["from"] in conn.get(rt, []) else "chat"
    return "chat"


def ms_down(m):
    """§7.3: translate one v2 message for a receiver that speaks only orch.msg/1. None = not sendable to it (the
    sender's card says the receiver needs an update)."""
    base = {"schema": "orch.msg/1", "id": m["id"], "from": m["from"], "to": m["to"], "created_at": m["created_at"]}
    if m.get("ticket"):
        base["ticket"] = m["ticket"]["id"]
        if "key" in m["ticket"]:
            base["key"] = m["ticket"]["key"]
    if m.get("reply_to"):
        base["reply_to"] = m["reply_to"]
    k, s = m["kind"], m["subtype"]
    text = m.get("summary", "")
    if m.get("details"):
        text = (text + "\n\n" + m["details"])[:20000]
    lines = [("Link: " + a["name"] + " " + a["url"]) if a["kind"] == "link" else ("Attachment: " + a["name"]) for a in m.get("attachments", [])]
    if lines:
        text = (text + "\n\n" + "\n".join(lines))[:20000]
    if k == "message" and s in ("note", "result", "digest", "update", "receipt", "file"):
        body = {"text": text}
        if s == "update":
            body["update"] = m["body"]["update"]
        elif s in ("result", "digest", "receipt"):
            body["update"] = {"kind": {"result": "result", "digest": "note", "receipt": "ack"}[s]}
        return {**base, "type": "text", "body": body}
    if k == "request" and s in ("question", "pick", "review"):
        r = m["request"]
        labels = [o["label"] for o in r["options"]]
        if (not m.get("ticket") or r["respondents"] != ["human:owner"] or "expires_at" in r or any("file" in o for o in r["options"])
                or len(set(labels)) != len(labels) or "question_id" not in r):
            return None
        rec = next((o["label"] for o in r["options"] if o.get("recommended")), None)
        body = {"question_id": r["question_id"], "text": text, "options": labels, "recommended": rec}
        if s == "review":  # ORCH-4159: an older phone knows the review round only by this flag
            body["review"] = True
        return {**base, "type": "question", "body": body}
    if k == "message" and s == "answer":
        a = m["answer"]
        if "question_id" not in m.get("body", {}):
            return None
        return {**base, "type": "answer", "body": {"question_id": m["body"]["question_id"],
                                                   "answer": a.get("text") or a.get("label") or a["option"], "answered_by": a.get("by", "human:unknown")}}
    if k == "command":
        c = m["command"]
        if "expires_at" in c or c.get("ticket") or s == "open_chat":
            return None
        if s == "make_ticket":
            return {**base, "type": "delegate", "body": {"title": c["title"], "text": c["task"]}}
        return {**base, "type": "start", "body": {"key": "ms-" + m["id"][2:], "text": c["task"]}}
    if k == "state" and s == "item":
        st = m["state"]
        if st.get("value") not in ("taken_back", "expired", "answered") or m["to"] != "phones" or not m.get("ticket"):
            return None
        reason = st.get("reason") or {"answered": "Answered " + MS_WHERE_WORDS.get(st.get("where"), "elsewhere"),
                                      "expired": "No longer needed", "taken_back": "No longer needed"}[st["value"]]
        return {**base, "reply_to": st["of"], "type": "text", "body": {"text": "Taken back: " + reason, "taken_back": {"reason": reason}}}
    if k == "state" and s == "ticket" and m.get("ticket"):
        return {**base, "type": "text", "body": {"text": m["state"]["ticket_view"].get("title") or "Ticket update",
                                                 "update": {"kind": "note"}, "ticket_view": m["state"]["ticket_view"]}}
    return None


def ms_option_ids(labels):
    """§7.4: option ids for an older question: from the label, made unique with the position."""
    out = []
    for i, o in enumerate(labels):
        base = (re.sub(r"[^a-z0-9_]", "_", o.lower()).strip("_") or "o")[:28]
        out.append(base if base not in out else f"{base}_{i}")
    return out


def ms_up(v1):
    """§7.4: read one orch.msg/1 message as v2 (for views and the router). The receiver passes the chat id of that
    ticket (_chat), the ticket's owner (_owner), its arrival number (_seq, used as rev of a snapshot) and, for an
    allow, the workspace its own delegate/start went to (_sent_to). Every state it returns still goes through
    ms_state_writer before a view or ms_fold uses it."""
    b = v1.get("body", {})
    m = {"schema": "orch.msg/2", "id": v1["id"], "from": v1["from"], "to": v1["to"], "chat": v1["_chat"], "created_at": v1["created_at"]}
    if v1.get("ticket"):
        m["ticket"] = {"id": v1["ticket"], "owner": v1["_owner"]}
        if v1.get("key"):
            m["ticket"]["key"] = v1["key"]
    if v1.get("reply_to"):
        m["reply_to"] = v1["reply_to"]
    t = v1["type"]
    if v1["from"].startswith("webhook:"):
        m["via"] = {"by": "webhook"}
    if t == "text" and "taken_back" in b:  # only the question's (= the ticket's) owner takes it back
        if v1["from"] != v1.get("_owner"):
            return None
        return {**m, "kind": "state", "subtype": "item", "state": {"of": v1["reply_to"], "value": "taken_back", "reason": b["taken_back"]["reason"], "at": v1["created_at"]}}
    if t == "text" and "ticket_view" in b:  # only the ticket's owner; rev = that sender's arrival order on the relay
        if v1["from"] != v1.get("_owner"):
            return None
        return {**m, "kind": "state", "subtype": "ticket", "state": {"ticket_view": b["ticket_view"], "rev": v1["_seq"], "at": v1["created_at"]}}
    if t == "text":
        out = {**m, "kind": "message", "subtype": "update" if "update" in b else "note",
               "summary": ms_fallback_summary(b.get("text", "")), "summary_source": "first_line"}
        rest = ms_rest(b.get("text", ""), out["summary"])
        if rest:
            out["details"] = rest[:65536]
        if "update" in b:
            out["body"] = {"update": b["update"]}
        return out
    if t == "webhook":
        return {**m, "kind": "message", "subtype": "note", "summary": ms_fallback_summary("Webhook call: " + b.get("method", "POST")),
                "summary_source": "orch", "body": {"webhook": b}}
    if t == "file":
        return {**m, "kind": "message", "subtype": "file", "summary": ms_fallback_summary(b.get("text") or b["name"]), "summary_source": "first_line",
                "attachments": [{"kind": "file", "id": b["blob_id"], "name": b["name"][:200], "size": b["size"], "sha256": b["sha256"]}]}
    if t == "question":
        ids = ms_option_ids(b.get("options", []))
        opts = [{"id": i, "label": o[:80], **({"recommended": True} if o == b.get("recommended") else {})} for i, o in zip(ids, b.get("options", []))]
        req = {"options": opts, "respondents": ["human:owner"]}
        if re.fullmatch(r"q[0-9]{1,4}", b["question_id"]):
            req["question_id"] = b["question_id"]
        out = {**m, "kind": "request", "subtype": "review" if b.get("review") else "question",
               "summary": ms_fallback_summary(b["text"]), "summary_source": "first_line", "request": req, "body": {"question_id": b["question_id"]}}
        rest = ms_rest(b["text"], out["summary"])
        if rest:
            out["details"] = rest[:65536]
        return out
    if t == "answer":
        return {**m, "kind": "message", "subtype": "answer", "summary": ms_fallback_summary("Answer: " + b["answer"]), "summary_source": "orch",
                "answer": {"option": "other", "text": b["answer"], "by": b["answered_by"]}, "body": {"question_id": b["question_id"]}}
    if t == "allow":  # only from the workspace the asked-for delegate/start went to (the receiver's own outbox says so)
        if v1.get("_sent_to") != v1["from"]:
            return None
        return {**m, "kind": "state", "subtype": "item", "state": {"of": v1["reply_to"], "value": "allowed", "where": "other_workspace", "at": v1["created_at"]}}
    if t in ("delegate", "start"):
        cmd = {"target": v1["to"], "title": (b.get("title") or b.get("key"))[:120], "task": (b.get("text") or "")[:8000]}
        out = {**m, "kind": "command", "subtype": "make_ticket" if t == "delegate" else "start_ticket",
               "summary": ms_fallback_summary(b.get("title") or b.get("text") or b.get("key")), "summary_source": "first_line", "command": cmd}
        cmd["params_sha256"] = ms_params_sha(out)
        return out
    return None


# --- relay fan-out (message-standard.md §12, vectors/message-standard-fanout-v1.json) --------------------------------
# The model of §12: where one stored message goes, how the relay settles a device's answer or decision, how relay-written
# and owner-written state fold, read marks per person per chat, device keys, subscriber events, and the cut-over.
MS_WS = r"ws_[a-z0-9]{10}"
MS_DEVICE = r"ph_[a-z0-9]{10}"  # a phone or a browser: both are devices with a `ph_` id (relay-api.md Browser sign-in)
MS_CHAT = r"c_[a-z0-9]{16}"
MS_RUN = {"started", "finished", "failed"}


def ms_chat_id(workspace, ticket):
    """§6.3: the id of a ticket's chat: `c_` + the first 16 hex characters of SHA-256("<workspace id>/<ticket id>")."""
    return "c_" + hashlib.sha256(f"{workspace}/{ticket}".encode()).hexdigest()[:16]


def ms_chat_register(c):
    """§12.1: the host tells the relay who is in a group chat. Only the workspace the chat id is made from (the ticket's
    workspace, D6) may do it, and every member must be connected with it for group chats (`talk` both ways)."""
    host, chat, members = c["signed_in"], c["chat"], c["members"]
    if chat != ms_chat_id(host, c["ticket"]):
        return "refused_not_host"
    if host not in members or len(set(members)) != len(members) or not 2 <= len(members) <= 8:
        return "refused_members"
    talk = c.get("talk", [])
    if any(f"{host}>{w}" not in talk or f"{w}>{host}" not in talk for w in members if w != host):
        return "refused_pair"
    return "ok"


def ms_cutover(m):
    """§12.9: after the cut-over the relay takes only `orch.msg/2`, addressed to a workspace, `person` or the chat.
    Phones are no targets any more; a device or a webhook writes only to a workspace."""
    if m.get("schema") != "orch.msg/2":
        return "refused_old_format"
    frm, to = m.get("from", ""), m.get("to", "")
    if re.fullmatch(MS_WS, to):
        return "ok"
    if not re.fullmatch(MS_WS, frm):  # a device, a webhook
        return "refused_target"
    if to == "person" or (re.fullmatch(MS_CHAT, to) and to == m.get("chat")):
        return "ok"
    return "refused_target"


MS_SEQ_MAX = 2**53 - 1  # the largest whole number every JSON reader keeps exactly


def ms_next_seq(c):
    """§12.11 (ORCH-3186): the `seq` a host gives its next item in one chat: the last one it gave plus one, in a
    ticket chat never below the ticket's chat lines at send time (§6.3). `c`: {last, lines}."""
    return max(int(c.get("last") or 0) + 1, int(c.get("lines") or 0))


def ms_host_seq(c):
    """§12.11 (ORCH-3186): may the relay take this workspace item's `seq` on top of its envelope bytes? `c`:
    {message: the item as posted without `envelope`, covered: the bytes the envelope covers, host: the chat's host
    or null}. The item equal to its envelope bytes is always the old rule ("ok"). Otherwise only `seq` may come on top, on a
    message, request or command to `person` (or to the chat, from its host), a whole number from 1 to 2^53-1."""
    m, sg = c["message"], c["covered"]
    if m == sg:
        return "ok"
    if "seq" not in m or "seq" in sg or {k: v for k, v in m.items() if k != "seq"} != sg:
        return "refused_mismatch"
    seq = m["seq"]
    if not isinstance(seq, int) or isinstance(seq, bool) or not 1 <= seq <= MS_SEQ_MAX:
        return "refused_bad_seq"
    if m.get("kind") not in ("message", "request", "command"):
        return "refused_seq_on_state"
    to = m.get("to")
    if to == "person" or (to == m.get("chat") and c.get("host") is not None and c.get("host") == m.get("from")):
        return "ok"
    return "refused_not_host"


def ms_ingress(m):
    """§12.3, §12.9: what the relay takes from any sender (workspace, device, webhook) after the cut-over. Provenance is
    the relay's own: a sender's `via` or `relay` field is refused (422) before anything else, so no sender can make its
    state look settled by the relay. Then the cut-over rules (format and target)."""
    if "via" in m or "relay" in m:
        return "refused_relay_field"
    return ms_cutover(m)


def _ms_reach(c, m):
    """(inboxes, workspaces whose devices see it, workspaces whose subscribers see it) of one message, or an error."""
    if ms_cutover(m) != "ok":
        return ms_cutover(m)
    frm, to = m["from"], m["to"]
    ch = c.get("chats", {}).get(m["chat"])
    if to == "person":  # the sender's own dashboard has it already (local)
        return set(), {frm}, {frm}
    if to == m["chat"] and not re.fullmatch(MS_WS, to):
        if not ch:
            return "unknown_chat"
        if frm not in ch["members"]:
            return "refused_not_member"
        if frm != ch["host"]:  # a member's own item goes to the host first: it gives the seq and sends it on (D6)
            return {ch["host"]}, set(), set()
        mem = set(ch["members"])
        return mem - {frm}, mem, mem
    # to one workspace: its inbox. A command's card and what a device sent also show on that workspace's devices.
    seen = {to} if m["kind"] == "command" or re.fullmatch(MS_DEVICE, frm) else set()
    return {to}, seen, set()


def ms_fanout_targets(c):
    """§12.1, §12.2: the one stored message is read by these inboxes, device feeds and subscribers (a read view, never
    copies). State of an item goes to everything that got the item, its sender, and the rest of its group chat; a read
    mark goes to the whole conversation. The writer's own inbox is left out (it has it)."""
    m = c["message"]
    frm = m["from"]
    by_relay = bool(m.get("relay"))  # set only by the relay on its own state (§12.3); a sender's is refused at ingress
    if m["kind"] == "state" and m["subtype"] in ("item", "read"):
        ch = c.get("chats", {}).get(m["chat"])
        if m["subtype"] == "item":
            it = c.get("items", {}).get(m["state"]["of"])
            if not it:
                return "unknown_item"
            r = _ms_reach(c, it)
            if isinstance(r, str):
                return r
            inb, dev, sub = (set(x) for x in r)
            if re.fullmatch(MS_WS, it["from"]):
                inb.add(it["from"])
            ch = c.get("chats", {}).get(it["chat"])
        else:  # read: the person's conversation with one workspace, or the group chat
            w = frm if re.fullmatch(MS_WS, frm) else m["to"]
            inb, dev, sub = {w}, {w}, {w}
        if ch:
            mem = set(ch["members"])
            inb, dev, sub = inb | mem, dev | mem, sub | mem
    else:
        r = _ms_reach(c, m)
        if isinstance(r, str):
            return r
        inb, dev, sub = r
        if m["kind"] == "state" and m["subtype"] in ("grant", "found"):
            sub = set()  # an Always and a phone's search are never told to another system
    if not by_relay:
        inb = inb - {frm}
    return {"inboxes": sorted(inb),
            "feeds": sorted(d["id"] for d in c.get("devices", []) if set(d["workspaces"]) & dev),
            "subscribers": sorted(s["id"] for s in c.get("subscribers", []) if set(s["workspaces"]) & sub)}


def ms_feed(c):
    """§12.2: one device's feed = the stored rows it is a target of, in the relay's store order, after the cursor,
    filtered by its list as it is now, only rows stored since it was paired. `next` is the cursor to send back."""
    dev = c["device"]
    rows = []
    for n, m in enumerate(c["rows"], start=1):
        if n <= c.get("after", 0) or n < dev.get("since", 1):
            continue
        t = ms_fanout_targets({**c, "devices": [dev], "message": m})
        if not isinstance(t, str) and dev["id"] in t["feeds"]:
            rows.append((n, m["id"]))
    page = rows[:c.get("limit", 100)]
    return {"items": [i for _, i in page], "next": page[-1][0] if page else None, "more": len(rows) > len(page)}


def ms_device_key(c):
    """§12.5: a device's key is set only by its pairing (phone and browser alike, D4); a bad key refuses the pairing
    and keeps the code unused; a pairing without a key gives a device that reads but never answers, decides or marks."""
    if c["route"] != "pair":
        return "refused_route"
    if "public_key" not in c:
        return "paired_read_only"
    return "paired_with_key" if c.get("key_ok") else "refused_key"


def ms_device_write(w, devices):
    """§12.5: every device write is signed by that device's own registered key (msgsig.md envelope, purpose `msg`)."""
    d = devices.get(w["message"]["from"])
    if not d:
        return "refused_device"
    if not d.get("key_id"):
        return "refused_no_key"
    env = w.get("envelope") or {}
    if env.get("key_id") != d["key_id"] or not env.get("sig_ok"):
        return "refused_signature"
    return "ok"


def ms_relay_settle(c):
    """§12.3 (D1): the relay settles a device's answer or decision at once, with compare-and-set on its item state.
    The first settled value wins; a later one gets already_answered / already_decided with where and when. A settle
    writes one `state` `item` event with the next `rev` and `where` = the device's kind; the relay adds its own envelope
    field `relay: {settled: true, at}` on delivery (never in a sender's message, see ms_ingress)."""
    item = c["item"]
    is_cmd = item["kind"] == "command"
    owner = item["command"]["target"] if is_cmd else item["from"]
    cur = dict(c.get("state") or {"value": "open", "rev": 0})
    seen, out = {}, []
    for w in c["writes"]:
        m = w["message"]
        chk = ms_device_write(w, c["devices"])
        if chk != "ok":
            out.append({"code": chk})
            continue
        dev = c["devices"][m["from"]]
        sub = m["subtype"]
        if (sub == "decision") != is_cmd or m.get("to") != owner or owner not in dev["workspaces"]:
            out.append({"code": "refused_pair"})
            continue
        cid = m[sub].get("client_id")
        if not cid:
            out.append({"code": "refused_no_client_id"})
            continue
        key = (m["from"], cid)
        content = json.dumps({"reply_to": m.get("reply_to"), sub: m[sub]}, sort_keys=True)
        if key in seen:  # a retry of the same write gets the first answer again; other content under the same id is a conflict
            out.append({**seen[key][1], "duplicate": True} if seen[key][0] == content else {"code": "conflict"})
            continue
        person = "human:" + m["from"]  # the device's person, set by the relay from the sign-in (§3.2)
        signed = {**m, sub: {**m[sub], "by": person}}
        now = w.get("now", c["now"])
        if is_cmd:
            r = ms_decide({"command": item, "decision": signed, "state": cur["value"], "now": now,
                           "signed_in_person": person, "deciders": [person]})
        else:
            r = ms_answer({"request": item, "answer": signed, "state": cur["value"], "now": now,
                           "owner_person": person, "signed_in_person": person})
        if r in ("answered", "allowed", "refused"):
            cur = {"value": r, "rev": cur["rev"] + 1, "where": dev["kind"], "by": person, "at": now}
            res = {"code": "settled", "event": {"of": item["id"], **cur}, "relay": {"settled": True, "at": now}}
        elif r == "refused_resolved":
            res = {"code": "already_decided" if is_cmd else "already_answered",
                   "settled": {k: cur[k] for k in ("value", "where", "at") if k in cur}}
        else:
            res = {"code": r}
        seen[key] = (content, res)
        out.append(res)
    return out


def ms_owner_recheck(c):
    """§12.3: the owning workspace checks the signed answer or decision again before it acts (an Allow runs nothing
    without this). It then confirms the relay's state, or overrides it, always with a `rev` above every rev it saw."""
    item, w, ev = c["item"], c["write"], c["relay_event"]
    is_cmd = item["kind"] == "command"
    m, sub = w["message"], w["message"]["subtype"]
    person = "human:" + m["from"]
    signed = {**m, sub: {**m[sub], "by": person}}
    local = c.get("local") or {"value": "open", "rev": 0}
    rev = max(ev["rev"], local["rev"]) + 1
    fail = "refused" if is_cmd else "expired"
    if local["value"] in MS_SETTLED | MS_RUN:  # settled here first (dashboard, a grant taken back, the helper moved on)
        return {"act": False, "value": local["value"], "rev": rev, "where": local.get("where", "workspace")}
    if ms_device_write(w, c["accepted_devices"]) != "ok":  # the key must be one this workspace accepted for that device
        return {"act": False, "value": fail, "rev": rev, "where": "orch", "reason": "Could not check who answered"}
    if is_cmd:
        r = ms_decide({"command": item, "decision": signed, "state": "open", "now": c["now"],
                       "signed_in_person": person, "deciders": c.get("deciders", [])})
    else:
        r = ms_answer({"request": item, "answer": signed, "state": "open", "now": c["now"],
                       "owner_person": person if person in c.get("deciders", []) else None, "signed_in_person": person})
    if r != ev["value"]:
        return {"act": False, "value": fail, "rev": rev, "where": "orch", "reason": "The workspace did not accept it"}
    return {"act": r in ("answered", "allowed"), "value": r, "rev": rev, "where": ev["where"]}


def ms_fold_relay(events):
    """§12.4: fold the state events of one item when the relay and the owner both write. Order: `rev`, and at the
    same `rev` the owner's event after the relay's. The relay only moves a value forward and never over a settled one.
    The owner moves forward too, confirms the relay's value, or overrides it (never back to open or read). `from_relay`
    stays true until the owner's event is applied. An event is the relay's when it carries the relay's own `relay`
    envelope field (§12.3), never because of anything in `state`."""
    cur = {"value": "open", "where": None, "from_relay": False, "ignored": 0}
    evs = sorted(events, key=lambda e: (e["rev"], 0 if e.get("relay") else 1))
    revs = sorted({e["rev"] for e in evs})
    cur["gap"] = bool(revs) and revs != list(range(revs[0], revs[0] + len(revs)))
    for e in evs:
        v, relay = e["value"], bool(e.get("relay"))
        forward = v in MS_NEXT.get(cur["value"], set())
        owner_over = not relay and cur["from_relay"] and v in MS_SETTLED | MS_RUN
        if forward or owner_over:
            cur.update(value=v, where=e.get("where"), from_relay=relay)
        else:
            cur["ignored"] += 1
    v, w = cur["value"], cur["where"]
    words = {"answered": "Answered", "allowed": "Allowed", "refused": "Not allowed", "expired": "No longer needed",
             "taken_back": "No longer needed", "finished": "Finished", "failed": "Failed", "started": "Started"}
    label = words.get(v, "Open" if v == "open" else "Read")
    if v in ("answered", "allowed", "refused") and w:
        label = f"{label} {MS_WHERE_WORDS[w]}"
    cur["label"] = label + (" · from the relay" if cur["from_relay"] else "")
    return cur


def ms_reader(w):
    """§12.6: whose mark a read write moves, from the sign-in alone: a device -> its person (`human:<device id>`, as the
    relay sets `by`, §3.2); a workspace -> its own dashboard (`<ws id>/human:workspace`). `state.reader` in a device's
    message is never used; a workspace may only name `human:workspace`."""
    m = w["message"]
    if re.fullmatch(MS_DEVICE, m["from"]):
        return "human:" + m["from"]
    if re.fullmatch(MS_WS, m["from"]) and m["state"].get("reader") == "human:workspace":
        return m["from"] + "/human:workspace"
    return None


def ms_read_marks(c):
    """§12.6: one read mark per (reader, chat); a write only moves its own reader's mark (ms_reader). A device sets it
    for a chat of a workspace on its list (signed, §12.5); a workspace sends its dashboard's mark for a chat it is in.
    The relay keeps the highest, never past the chat's last seq, and fans it out only when the mark grew. `marks` keys
    are "<reader> <chat>"."""
    marks, out = dict(c.get("marks", {})), []
    for w in c["writes"]:
        m = w["message"]
        frm, chat, upto = m["from"], m["chat"], m["state"]["read_up_to"]
        ch = c.get("chats", {}).get(chat)  # a group chat its host registered, or one workspace's own chat the relay
        conv = c.get("conversations", {}).get(chat)  # stored rows for (`conversations`: chat -> that workspace)
        if not ch and not conv:
            out.append("refused_unknown_chat")
            continue
        inside = ch["members"] if ch else [conv]
        if re.fullmatch(MS_DEVICE, frm):
            chk = ms_device_write(w, c["devices"])
            if chk != "ok":
                out.append(chk)
                continue
            ok = bool(set(c["devices"][frm]["workspaces"]) & set(inside))
        else:
            ok = frm in inside
        reader = ms_reader(w)
        if not ok or not reader:
            out.append("refused_not_reader")
            continue
        key = f"{reader} {chat}"
        if upto > c["last_seq"].get(chat, 0):
            out.append("refused_beyond_last")
        elif upto <= marks.get(key, 0):
            out.append("kept")
        else:
            marks[key] = upto
            out.append("moved")
    return {"results": out, "marks": marks}


MS_SUB_KEEP = ("schema", "id", "from", "to", "chat", "ticket", "reply_to", "created_at", "seq", "kind", "subtype", "summary", "via", "relay")
MS_SUB_STATE = {"item": ("of", "value", "where", "rev", "at"), "read": ("reader", "read_up_to", "at")}
MS_SUB_RECEIVES = {"update": "updates", "receipt": "updates", "result": "results", "digest": "results"}


def ms_secret_mark(text):
    """Does `text` name a file key (`#k=`) or an app view token (`apv_`) in any spelling: any ASCII case, any `%XX`
    escape decoded again and again? Still changing after 8 rounds of decoding counts as a mark (fail closed)."""
    t = text.encode("utf-8")
    for rnd in range(9):
        low = t.lower()
        if b"#k=" in low or b"apv_" in low:
            return True
        u = re.sub(rb"%([0-9A-Fa-f]{2})", lambda x: bytes([int(x.group(1), 16)]), t)
        if u == t:
            return False
        t = u
    return True


def ms_sub_text(text):
    """§12.7 (ORCH-5632): a text of a subscriber event never holds a file key or an app view token. Every word
    (split at a space) with such a mark is cut at its first `?`, `#` or `%`: a link keeps its address. A word that is
    no link up to there, or still holds a mark, reads "link". A text without a mark stays as it is."""
    if not ms_secret_mark(text):
        return text
    words = []
    for w in text.split(" "):
        if ms_secret_mark(w):
            cut = re.split(r"[?#%]", w, maxsplit=1)[0]
            w = cut if "://" in cut and not ms_secret_mark(cut) else "link"
        words.append(w)
    return " ".join(words)


def ms_sub_event(c):
    """§12.7 (D5): a subscriber event is the stored `orch.msg/2` item, reduced: ids, links, kind, subtype, summary and
    `via`; of state only the value line, the read mark, or the ticket's title and status. Never details, attachments,
    options, a task, an answer's words, a grant or `body`, and never a file key or an app view token in the summary or
    the title (`ms_sub_text`). None = no event for this subscriber."""
    m, rec = c["message"], c.get("receives", [])
    if ms_cutover(m) != "ok" or not re.fullmatch(MS_WS, m["from"]) or re.fullmatch(MS_WS, m["to"]):
        return None  # only what a workspace sent to its person or to a chat
    kind, sub = m["kind"], m["subtype"]
    out = {k: m[k] for k in MS_SUB_KEEP if k in m}
    if isinstance(out.get("summary"), str):
        out["summary"] = ms_sub_text(out["summary"])
    if kind == "state":
        st = m["state"]
        if sub == "ticket":
            if "updates" not in rec:
                return None
            tv = st["ticket_view"]
            light = {k: ms_sub_text(tv[k]) if isinstance(tv[k], str) else tv[k] for k in ("title", "status") if k in tv}
            out["state"] = {"ticket_view": light, "rev": st["rev"], "at": st["at"]}
        elif sub in MS_SUB_STATE:
            if sub == "item" and c.get("of_kind") == "request" and "questions" not in rec:
                return None
            out["state"] = {k: st[k] for k in MS_SUB_STATE[sub] if k in st}
        else:
            return None
    elif kind == "request":
        if "questions" not in rec:
            return None
    elif kind == "message" and sub in MS_SUB_RECEIVES and MS_SUB_RECEIVES[sub] not in rec:
        return None
    return {"id": m["id"], "workspace": {"id": m["from"], "name": c["workspace_name"]}, "message": out}


def kind_message_standard():
    vm2, vm1 = _w("message-v2"), _w("message")
    vec = _vec("message-standard-v1.json")
    for c in vec["valid"]:
        _expect(f"message-standard valid {c['name']}", _msgs(vm2, c["message"]), [])
        _expect(f"message-standard valid {c['name']} limits", ms_limits(c["message"]), "ok")
        if c["message"].get("summary"):
            _expect(f"message-standard valid {c['name']} summary", ms_summary(c["message"]["summary"]), "ok")
        if c["message"]["kind"] == "command":
            _expect(f"message-standard valid {c['name']} params", c["message"]["command"]["params_sha256"], ms_params_sha(c["message"]))
    for c in vec["invalid"]:
        _expect(f"message-standard invalid {c['name']} is refused", bool(_msgs(vm2, c["message"])), True)
    for c in vec["limits"]:
        _expect(f"message-standard limits {c['name']}", ms_limits(c["message"]), c["result"])
    for c in vec["summary"]:
        _expect(f"message-standard summary {c['name']}", ms_summary(c["text"]), c["result"])
    for c in vec["fallback"]:
        _expect(f"message-standard fallback {c['name']}", ms_fallback_summary(c["text"]), c["summary"])
    for c in vec["authorize"]:
        _expect(f"message-standard authorize {c['name']}", ms_authorize(c), c["result"])
    for c in vec["state_writer"]:
        _expect(f"message-standard state_writer {c['name']}", ms_state_writer(c), c["result"])
    for c in vec["decide"]:
        _expect(f"message-standard decide {c['name']}", ms_decide(c), c["result"])
    for c in vec["answer"]:
        _expect(f"message-standard answer {c['name']}", ms_answer(c), c["result"])
    for c in vec["fold"]:
        got = ms_fold(c["events"])
        _expect(f"message-standard fold {c['name']}", {k: got[k] for k in c["result"]}, c["result"])
    for c in vec["read"]:
        _expect(f"message-standard read {c['name']}", ms_read(c["marks"], c["last_seq"]), c["result"])
    for c in vec["runs"]:
        _expect(f"message-standard runs {c['name']}", ms_runs(c["deliveries"]), c["result"])
    for c in vec["route"]:
        _expect(f"message-standard route {c['name']}", ms_route(c), c["result"])
    for c in vec["down"]:
        got = ms_down(c["message"])
        _expect(f"message-standard down {c['name']}", got, c["v1"])
        if got is not None:
            _expect(f"message-standard down {c['name']} is a valid orch.msg/1", _msgs(vm1, got), [])
    for c in vec["up"]:
        got = ms_up(c["v1"])
        _expect(f"message-standard up {c['name']}", got, c["v2"])
        if got is not None:
            _expect(f"message-standard up {c['name']} is a valid orch.msg/2", _msgs(vm2, got), [])

    fan = _vec("message-standard-fanout-v1.json")  # §12 relay fan-out
    for c in fan["valid"]:
        _expect(f"message-standard fanout valid {c['name']}", _msgs(vm2, c["message"]), [])
        _expect(f"message-standard fanout valid {c['name']} ingress", ms_ingress(c["message"]), "ok")
    for c in fan["delivered"]:  # what the relay hands out may carry its own `relay` field; no sender may send it
        _expect(f"message-standard fanout delivered {c['name']}", _msgs(vm2, c["message"]), [])
        _expect(f"message-standard fanout delivered {c['name']} refused from a sender", ms_ingress(c["message"]), "refused_relay_field")
    for c in fan["invalid"]:
        _expect(f"message-standard fanout invalid {c['name']} is refused", bool(_msgs(vm2, c["message"])), True)
    for c in fan["cutover"]:
        _expect(f"message-standard fanout cutover {c['name']}", ms_ingress(c["message"]), c["result"])
    for c in fan["chat_register"]:
        _expect(f"message-standard fanout chat_register {c['name']}", ms_chat_register(c), c["result"])
    for c in fan["targets"]:
        _expect(f"message-standard fanout targets {c['name']}", ms_fanout_targets({**fan["world"], **c}), c["result"])
    for c in fan["feed"]:
        _expect(f"message-standard fanout feed {c['name']}", ms_feed({**fan["world"], **c}), c["result"])
    for c in fan["device_key"]:
        _expect(f"message-standard fanout device_key {c['name']}", ms_device_key(c), c["result"])
    for c in fan["settle"]:
        got = ms_relay_settle({"devices": fan["world"]["device_keys"], **c})
        _expect(f"message-standard fanout settle {c['name']}", got, c["result"])
        for w in c["writes"]:
            _expect(f"message-standard fanout settle {c['name']} {w['message']['id']} is a valid orch.msg/2", _msgs(vm2, w["message"]), [])
        for r in got:
            if "event" in r:
                ev = {"schema": "orch.msg/2", "id": "m_0000000000relay1", "from": c["item"]["command"]["target"] if c["item"]["kind"] == "command" else c["item"]["from"],
                      "to": c["item"]["to"], "chat": c["item"]["chat"], "created_at": r["event"]["at"], "kind": "state", "subtype": "item",
                      "state": r["event"], "relay": r["relay"]}
                _expect(f"message-standard fanout settle {c['name']} event is a valid orch.msg/2", _msgs(vm2, ev), [])
    for c in fan["recheck"]:
        _expect(f"message-standard fanout recheck {c['name']}", ms_owner_recheck({"accepted_devices": fan["world"]["device_keys"], **c}), c["result"])
    for c in fan["fold"]:
        got = ms_fold_relay(c["events"])
        _expect(f"message-standard fanout fold {c['name']}", {k: got[k] for k in c["result"]}, c["result"])
    for c in fan["read"]:
        _expect(f"message-standard fanout read {c['name']}", ms_read_marks({"devices": fan["world"]["device_keys"], "chats": fan["world"]["chats"],
                                                                                    "conversations": fan["world"]["conversations"], **c}), c["result"])
        for w in c["writes"]:
            _expect(f"message-standard fanout read {c['name']} {w['message']['id']} is a valid orch.msg/2", _msgs(vm2, w["message"]), [])
    for c in fan["subscriber"]:
        _expect(f"message-standard fanout subscriber {c['name']}", ms_sub_event(c), c["event"])
    for c in fan["next_seq"]:
        _expect(f"message-standard fanout next_seq {c['name']}", ms_next_seq(c), c["result"])
    for c in fan["host_seq"]:
        _expect(f"message-standard fanout host_seq {c['name']}", ms_host_seq(c), c["result"])
        if c["result"] == "ok":
            _expect(f"message-standard fanout host_seq {c['name']} is a valid orch.msg/2", _msgs(vm2, c["message"]), [])


# --- dispatch (keep last in this block) ------------------------------------------------------------------------------
def _rp_b64(s):
    if not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9_-]*", s) or len(s) % 4 == 1:
        return None
    raw = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    return raw if base64.urlsafe_b64encode(raw).rstrip(b"=").decode() == s else None


def _rp_json(b):
    def pairs(kv):
        d = {}
        for k, v in kv:
            if k in d:
                raise ValueError("duplicate key")
            d[k] = v
        return d

    def no_float(_):
        raise ValueError("number with a fraction")

    def safe_int(t):
        if t.startswith("-0") or abs(int(t)) > 2**53 - 1:
            raise ValueError("integer out of range")
        return int(t)

    try:
        v = json.loads(b.decode("utf-8"), object_pairs_hook=pairs, parse_float=no_float, parse_constant=no_float,
                       parse_int=safe_int)
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None

    def no_surrogate(x):
        if isinstance(x, str):
            return not any(0xD800 <= ord(c) <= 0xDFFF for c in x)
        if isinstance(x, dict):
            return all(no_surrogate(k) and no_surrogate(w) for k, w in x.items())
        return all(no_surrogate(w) for w in x) if isinstance(x, list) else True

    if not no_surrogate(v):
        return None
    return v if isinstance(v, dict) else None


_RP_P = 2**255 - 19
_RP_SMALL_Y = {0, 1, _RP_P - 1,
               0x7A03AC9277FDC74EC6CC392CFA53202A0F67100D760B3CBA4FD84D3D706A17C7,
               0x05FC536D880238B13933C6D305ACDFD5F098EFF289F4C345B027B2C28F95E826}


# --- Ed25519 point arithmetic, only to check the signing key rule (on the curve, no torsion part)
_RPQ = 2**255 - 19
_RPD = -121665 * pow(121666, _RPQ - 2, _RPQ) % _RPQ
_RPI = pow(2, (_RPQ - 1) // 4, _RPQ)
_RPL = 2**252 + 27742317777372353535851937790883648493


def _rp_ed_add(p, q):
    (x1, y1), (x2, y2) = p, q
    t = _RPD * x1 * x2 * y1 * y2 % _RPQ
    return ((x1 * y2 + x2 * y1) * pow(1 + t, _RPQ - 2, _RPQ) % _RPQ, (y1 * y2 + x1 * x2) * pow(1 - t, _RPQ - 2, _RPQ) % _RPQ)


def _rp_ed_mul(n, p):
    r = (0, 1)
    while n:
        if n & 1:
            r = _rp_ed_add(r, p)
        p, n = _rp_ed_add(p, p), n >> 1
    return r


def _rp_ed_decode(k):
    """The point of a 32-byte key, or None when it is not on the curve or not written the canonical way."""
    y = int.from_bytes(k, "little") & ((1 << 255) - 1)
    sign = k[31] >> 7
    if y >= _RPQ:
        return None
    xx = (y * y - 1) * pow(_RPD * y * y + 1, _RPQ - 2, _RPQ) % _RPQ
    x = pow(xx, (_RPQ + 3) // 8, _RPQ)
    if (x * x - xx) % _RPQ:
        x = x * _RPI % _RPQ
    if (x * x - xx) % _RPQ:
        return None
    if x == 0 and sign:
        return None
    if x & 1 != sign:
        x = _RPQ - x
    return (x, y)



def rp_origin(s):
    """The one spelling of an origin (relay-partners.md 3.1), or None."""
    s = s.strip()
    if not s.isascii():
        return None
    s = s.lower()
    s = s[:-1] if s.endswith("/") else s
    scheme, sep, rest = s.partition("://")
    if not sep or scheme not in ("https", "http"):
        return None
    host, _, port = rest.partition(":")
    host = host[:-1] if host.endswith(".") else host
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if len(host) > 253 or not re.fullmatch(rf"{label}(?:\.{label})*", host):
        return None
    if _:
        if not re.fullmatch(r"[1-9][0-9]{0,4}", port) or int(port) > 65535:
            return None
        if int(port) == (443 if scheme == "https" else 80):
            port = ""
    return f"{scheme}://{host}" + (f":{port}" if port else "")


def rp_box_ok(k):
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey

    if len(k) != 32 or k[31] & 0x80 or int.from_bytes(k, "little") >= _RP_P:
        return False
    try:
        X25519PrivateKey.from_private_bytes(hashlib.sha256(b"probe").digest()).exchange(
            X25519PublicKey.from_public_bytes(k))
    except ValueError:
        return False
    return True


def rp_sign_ok(k):
    y = int.from_bytes(k, "little") & ((1 << 255) - 1)
    if len(k) != 32 or y >= _RP_P or y in _RP_SMALL_Y:
        return False
    pt = _rp_ed_decode(k)
    return pt is not None and _rp_ed_mul(_RPL, pt) == (0, 1)


def rp_fpr(k):
    n = int.from_bytes(hashlib.sha256(b"ed25519" + k).digest()[:20], "big")
    s = "".join("0123456789ABCDEFGHJKMNPQRSTVWXYZ"[(n >> (155 - 5 * i)) & 31] for i in range(32))
    return " ".join(s[i : i + 4] for i in range(0, 32, 4))


_RP_INVISIBLE = ((0x034F, 0x034F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x2800, 0x2800),
                 (0x3164, 0x3164), (0x2065, 0x2065), (0xFE00, 0xFE0F), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8),
                 (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF))


def rp_plain_name(n):
    """relay-partners.md 3 (ORCH-3668): NFC; no Cc, Cf, Co, Cs, Zl, Zp; no space but U+0020; none of the listed invisibles."""
    if unicodedata.normalize("NFC", n) != n:
        return False
    for ch in n:
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp") or (cat == "Zs" and ch != " "):
            return False
        if any(lo <= ord(ch) <= hi for lo, hi in _RP_INVISIBLE):
            return False
    return True


def rp_card(body, expect):
    """relay-partners.md 3.1: read a served card body; 'ok' or the refusal code."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if len(body) > 8192:
        return "too_big"
    outer = _rp_json(body)
    if outer is None:
        return "bad_json"
    if set(outer) != {"card", "sig"}:
        return "bad_field"
    card, sig = _rp_b64(outer["card"]), _rp_b64(outer["sig"])
    if card is None or sig is None:
        return "bad_field"
    if len(card) > 4096:
        return "too_big"
    if len(sig) != 64:
        return "bad_field"
    m = _rp_json(card)
    if m is None:
        return "bad_json"
    fields = ["v", "type", "relay_id", "name", "origin", "sign_key", "box_key", "created_ms", "seq"]
    if set(m) != set(fields):
        return "bad_field"
    if type(m["v"]) is not int or m["v"] != 1 or m["type"] != "relay-card":
        return "bad_field"
    if not isinstance(m["relay_id"], str) or not re.fullmatch(r"rl_[a-z0-9]{10}", m["relay_id"]):
        return "bad_field"
    n = m["name"]
    if not isinstance(n, str) or not n or n != n.strip() or len(n) > 80 or not rp_plain_name(n):
        return "bad_field"
    o = m["origin"]
    if not isinstance(o, str) or not o.startswith("https://") or rp_origin(o) != o:
        return "bad_field"
    for k, lo in (("created_ms", 0), ("seq", 1)):
        if type(m[k]) is not int or not lo <= m[k] <= 2**53 - 1:
            return "bad_field"
    sk, bk = _rp_b64(m["sign_key"]) if isinstance(m["sign_key"], str) else None, None
    if sk is None or len(sk) != 32:
        return "bad_field"
    if not rp_sign_ok(sk):
        return "bad_key"
    bk = _rp_b64(m["box_key"]) if isinstance(m["box_key"], str) else None
    if bk is None or len(bk) != 32:
        return "bad_field"
    if not rp_box_ok(bk):
        return "bad_box_key"
    try:
        Ed25519PublicKey.from_public_bytes(sk).verify(sig, b"orch-sig-v1\x00relay-card\x00" + card)
    except (InvalidSignature, ValueError):
        return "bad_signature"
    if expect.get("origin") is not None and rp_origin(expect["origin"]) != o:
        return "wrong_origin"
    if expect.get("fingerprint") is not None:
        norm = lambda f: re.sub(r"[\s-]", "", f).upper()  # noqa: E731
        if norm(expect["fingerprint"]) != norm(rp_fpr(sk)):
            return "wrong_fingerprint"
    if expect.get("relay_id") is not None and expect["relay_id"] != m["relay_id"]:
        return "wrong_relay"
    return "ok"


def rp_statement(c):
    """relay-partners.md section 6: read a hello, accept, state or link statement; 'ok' or the refusal code."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    b, sig, key = _rp_b64(c["bytes"]), _rp_b64(c["sig"]), _rp_b64(c["key"])
    m = _rp_json(b)
    if m is None:
        return "bad_json"
    fields = c["fields"]
    if set(m) != set(fields) or len(m) != len(fields):
        return "bad_field"
    if type(m["v"]) is not int or m["v"] != 1 or m["type"] != c["purpose"]:
        return "bad_field"
    if type(m["created_ms"]) is not int or not 0 <= m["created_ms"] <= 2**53 - 1:
        return "bad_field"
    if "ver" in m and (type(m["ver"]) is not int or m["ver"] < 1):
        return "bad_field"
    if any(not isinstance(v, str) for k, v in m.items() if k not in ("v", "created_ms", "ver")):
        return "bad_field"
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(sig, b"orch-sig-v1\x00" + c["purpose"].encode() + b"\x00" + b)
    except (InvalidSignature, ValueError):
        return "bad_signature"
    return "ok"


def rp_invite(text):
    """relay-partners.md section 5: the parts of an invite text, or None."""
    t = "".join(text.split())
    if not t.startswith("orch-partner:1:"):
        return None
    parts = t[len("orch-partner:1:"):].rsplit(":", 4)
    if len(parts) != 5:
        return None
    origin, relay_id, fp, invite_id, secret = parts
    sec = _rp_b64(secret)
    if (rp_origin(origin) != origin or not re.fullmatch(r"rl_[a-z0-9]{10}", relay_id)
            or not re.fullmatch(r"[0-9A-Z]{32}", fp) or not re.fullmatch(r"pi_[a-z0-9]{10}", invite_id)
            or sec is None or len(sec) != 32):
        return None
    return {"origin": origin, "relay_id": relay_id, "fingerprint": fp, "invite_id": invite_id, "secret": secret}


def kind_relay_partners():
    """relay-partners.md (ORCH-3383): the relay card vectors, read by an independent Python reading."""
    vec = _vec("relay-partners-v1.json")
    for c in vec["cards"]:
        _expect(f"relay-partners card {c['name']}", rp_card(c["body"].encode(), c["expect"]), c["result"])
    for k in vec["box_keys"]:
        _expect(f"relay-partners box key {k['name']}", rp_box_ok(_rp_b64(k["key"])), k["ok"])
    for f in vec["fingerprints"]:
        _expect(f"relay-partners fingerprint {f['name']}", rp_fpr(_rp_b64(f["sign_key"])), f["fingerprint"])
    for o in vec["origins"]:
        _expect(f"relay-partners origin {o['in']}", rp_origin(o["in"]), o["out"])
    for want in ("ok", "bad_signature", "bad_key", "bad_box_key", "bad_field", "bad_json", "too_big",
                 "wrong_origin", "wrong_fingerprint", "wrong_relay"):
        if not any(c["result"] == want for c in vec["cards"]):
            fails.append(f"vectors/relay-partners-v1.json: no card case with result {want}")
    if len({c["name"] for c in vec["cards"]}) != len(vec["cards"]):
        fails.append("vectors/relay-partners-v1.json: duplicate case names")
    # ORCH-3384: statements and invite texts
    for c in vec.get("statements", []):
        _expect(f"relay-partners statement {c['name']}", rp_statement(c), c["result"])
    for i in vec.get("invites", []):
        got = rp_invite(i["text"])
        want = {k: i[k] for k in ("origin", "relay_id", "fingerprint", "invite_id", "secret")} if i["ok"] else None
        _expect(f"relay-partners invite {i['text'][:40]}", got, want)
    k = vec.get("connect")
    if k:
        _expect("relay-partners conn_id", base64.urlsafe_b64encode(hashlib.sha256(_rp_b64(k["hello_bytes"])).digest())
                .rstrip(b"=").decode(), k["conn_id"])
    # ORCH-3385: a second, independent reading of section 9 (its own file: it names the protocol's header words)
    import validate_relay_fed

    f = vec.get("fed")
    if f:
        validate_relay_fed.check(f, _expect, _rp_b64, _rp_json)


# ---------------------------------------------------------------------------------------------------------------------
# Context item (contracts/addons/context/README.md, orch.context/1): the contract's model of reading, writing, sending
# and receiving one item file. The Context add-on and the later Send from Personal run replay vectors/context-item-v1.json.

CX_ORDER = ("id", "kind", "title", "from", "sent_at", "source", "source_id", "added_at", "added_by", "tickets",
            "proposed", "choice", "choice_by", "choice_at", "via", "via_from", "via_name", "via_message", "via_item")
CX_TEXT = ("title", "from", "source", "source_id", "via_name")  # always written as JSON strings
CX_LISTS = ("tickets", "proposed")
CX_LOCAL = ("tickets", "proposed", "choice", "choice_by", "choice_at", "via", "via_from", "via_name", "via_message",
            "via_item")  # never leave the workspace; dropped from a received header too
CX_TEXT_MAX = 256 * 1024
CX_KEY = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
CX_ID = re.compile(r"^cx_[a-z0-9]{10}$")
CX_LIST = re.compile(r"^\[\s*([A-Za-z0-9_]+(\s*,\s*[A-Za-z0-9_]+)*)?\s*\]$")


def cx_parse(text):
    """One item file -> (header, raw, body) or an error word. `raw` keeps each key's value as written, so unknown
    keys are written back unchanged."""
    if text.startswith("﻿"):
        text = text[1:]
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return "no_header"
    end = text.find("\n---\n", 3)
    if end < 0:
        if text.endswith("\n---"):
            end, body = len(text) - 4, ""
        else:
            return "no_header"
    else:
        body = text[end + 5:]
    header, raw = {}, {}
    for line in text[4:end].split("\n") if end > 4 else []:
        if ": " not in line and not line.endswith(":"):
            return "bad_line"
        key, _, val = line.partition(":")
        val = val.strip()
        if not CX_KEY.match(key):
            return "bad_key"
        if key in header:
            return "duplicate_key"
        raw[key] = val
        if val.startswith('"'):
            try:
                val = json.loads(val)
            except ValueError:
                return "bad_string"
            if not isinstance(val, str):
                return "bad_string"
        elif key in CX_LISTS:
            m = CX_LIST.match(val)
            if not m:
                return "bad_list"
            val = [v.strip() for v in val[1:-1].split(",") if v.strip()]
        header[key] = val
    if len(body.encode("utf-8")) > CX_TEXT_MAX:
        return "text_too_long"
    return header, raw, body


def cx_write(header, raw, body):
    """Header + text -> the file text orch writes: known keys in CX_ORDER, free text as JSON strings, lists only when
    not empty, then unknown keys as they were written, in their order."""
    lines = []
    for k in CX_ORDER:
        if k not in header:
            continue
        v = header[k]
        if k in CX_LISTS:
            if v:
                lines.append(f"{k}: [{', '.join(v)}]")
        elif k in CX_TEXT:
            lines.append(f"{k}: {json.dumps(v, ensure_ascii=False)}")
        else:
            lines.append(f"{k}: {v}")
    lines += [f"{k}: {raw[k]}" for k in raw if k not in CX_ORDER]
    return "---\n" + "\n".join(lines) + "\n---\n" + body


def cx_send(text, *, message_id, sender, to, chat, created_at, blob):
    """The item as it leaves: its file without the local keys, and the one v2 file message that carries it."""
    header, raw, body = cx_parse(text)
    h = {k: v for k, v in header.items() if k not in CX_LOCAL}
    r = {k: v for k, v in raw.items() if k not in CX_LOCAL}
    out = cx_write(h, r, body)
    data = out.encode("utf-8")
    msg = {"schema": "orch.msg/2", "id": message_id, "from": sender, "to": to, "chat": chat, "created_at": created_at,
           "kind": "message", "subtype": "file", "summary": header["title"],
           "attachments": [{"kind": "file", "id": blob, "name": f"{header['id']}.md", "mime": "text/markdown",
                            "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}],
           "body": {"context": {"schema": "orch.context/1", "item": header["id"], "kind": header["kind"]}}}
    return out, msg


def cx_receive(msg, text, *, new_id, now, via_name, stored=()):
    """A received message (+ its first attachment's text) -> the new local item file, `"duplicate"`, or None when it
    is not an item (it then stays a normal file message in Chat). `stored` = (via_message, via_from, via_item) of the
    items already here."""
    ctx = (msg.get("body") or {}).get("context")
    att = msg.get("attachments") or []
    if not isinstance(ctx, dict) or ctx.get("schema") != "orch.context/1" or not att:
        return None
    item = ctx.get("item")
    if not isinstance(item, str) or not CX_ID.match(item) or att[0].get("name") != f"{item}.md":
        return None
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != att[0].get("sha256"):
        return None
    got = cx_parse(text)
    if isinstance(got, str):
        return None
    header, raw, body = got
    if header.get("id") != item:
        return None
    for vm, vf, vi in stored:
        if vm == msg["id"] or (vf, vi) == (msg["from"], item):
            return "duplicate"
    h = {k: v for k, v in header.items() if k not in CX_LOCAL}
    r = {k: v for k, v in raw.items() if k not in CX_LOCAL}
    h.update({"id": new_id, "added_at": now, "added_by": "orch", "choice": "open", "via": "workspace",
              "via_from": msg["from"], "via_name": via_name, "via_message": msg["id"], "via_item": item})
    return cx_write(h, r, body)


def kind_context_item():
    """Context item (contracts/addons/context/README.md, vectors/context-item-v1.json): every item file in
    addons/context/files reads, is named after its id and fits item.schema.json; every parse case; the travel case
    (send -> one v2 file message that fits message-v2.schema.json -> the received file, byte for byte); every receive
    case (local keys dropped, not an item, duplicates)."""
    vi, vm = V["context-item"], _w("message-v2")
    vec = _vec("context-item-v1.json")
    files = HERE / "addons" / "context" / "files"
    for f in sorted(files.glob("cx_*.md")):
        got = cx_parse(f.read_text(encoding="utf-8"))
        if isinstance(got, str):
            fails.append(f"context-item {f.name}: unreadable ({got})")
            continue
        _expect(f"context-item {f.name} id is the file name", got[0].get("id"), f.stem)
        _expect(f"context-item {f.name} fits the schema", _msgs(vi, got[0]), [])
        _expect(f"context-item {f.name} writes back the same", cx_write(got[0], got[1], got[2]),
                f.read_text(encoding="utf-8"))
    for c in vec["parse"]:
        got = cx_parse(c["text"] + "x" * c.get("pad", 0))
        if "error" in c:
            _expect(f"context-item parse {c['name']}", got, c["error"])
        else:
            _expect(f"context-item parse {c['name']}", (got[0], got[2]) if not isinstance(got, str) else got,
                    (c["header"], c["body"]))
    t = vec["travel"]
    out, msg = cx_send((HERE / "addons" / "context" / t["source"]).read_text(encoding="utf-8"), **t["send"])
    _expect("context-item travel sent file", out, t["sent_file"])
    _expect("context-item travel message", msg, t["message"])
    _expect("context-item travel message fits message-v2", _msgs(vm, msg), [])
    _expect("context-item travel summary rule", ms_summary(msg["summary"]), "ok")
    _expect("context-item travel received file", cx_receive(msg, out, **t["receive"]),
            (HERE / "addons" / "context" / t["received"]).read_text(encoding="utf-8"))
    for c in vec["receive"]:
        _expect(f"context-item receive {c['name']} message fits message-v2", _msgs(vm, c["message"]), [])
        got = cx_receive(c["message"], c["text"], stored=[tuple(x) for x in c.get("stored", [])], **t["receive"])
        _expect(f"context-item receive {c['name']}", got, c["want"])


def kind_reach():
    for folder, name in (("reach-request", "request"), ("reach-run-body", "run_body"), ("reach-end-body", "end_body"),
                         ("reach-result", "result"), ("reach-result-body", "result_body")):
        check = _w("reach", name)
        _examples(folder, lambda d, check=check: _msgs(check, d))
    _core_clean("reach")


KINDS = {
    "reach": kind_reach,
    "review-card": kind_review_card,
    "activity": kind_activity,
    "secrets": kind_secrets,
    "jobs": kind_jobs,
    "blocks": kind_blocks,
    "phone-results": kind_phone_results,
    "inventory": kind_inventory,
    "addon-manifest": kind_addon_manifest,
    "screen": kind_screen,
    "counts": kind_counts,
    "human": kind_human,
    "proposal": kind_proposal,
    "diag": kind_diag,
    "tool-alert": kind_tool_alert,
    "sorted-phone": kind_sorted_phone,
    "inbox-phone": kind_inbox_phone,
    "phone-find": kind_phone_find,
    "phone-discard": kind_phone_discard,
    "message-standard": kind_message_standard,
    "relay-partners": kind_relay_partners,
    "context-item": kind_context_item,
}


def _finish(label):
    if fails:
        print("\n".join("FAIL " + f for f in fails))
        sys.exit(1)
    print(f"{label}: ALL OK")
    sys.exit(0)


if SELECT:
    _unknown = [k for k in SELECT if k not in KINDS]
    if _unknown:
        print(f"Unknown kind: {', '.join(_unknown)}. Kinds: {', '.join(KINDS)}")
        sys.exit(2)
    for _k in dict.fromkeys(SELECT):
        KINDS[_k]()
    _finish("contracts " + " ".join(dict.fromkeys(SELECT)))
# ---------------------------------------------------------------------------------------------------------------------


for kind in V:
    files = sorted((HERE / "examples" / kind).glob("*.*"))
    for f in files:
        check(kind, load(f), f.name.startswith("valid-"), f"examples/{kind}/{f.name}")
    for prefix in ("valid-", "invalid-"):
        if not any(f.name.startswith(prefix) for f in files):
            fails.append(f"examples/{kind}: needs at least one {prefix}* example")

for name in CORE_CLEAN:
    hit = TOOL_NAMES.search((HERE / f"{name}.schema.json").read_text(encoding="utf-8"))
    if hit:
        fails.append(f"{name}.schema.json names an add-on or agent tool: {hit.group(0)!r}")

review = HERE / "review"
check("ticket", json.loads((review / "ticket.example.json").read_text(encoding="utf-8")), True, "review/ticket")
check("workspaces", json.loads((review / "workspaces.example.json").read_text(encoding="utf-8")), True, "review/workspaces")
check("addon-manifest", load(review / "automation.orch-addon.toml"), True, "review/automation.orch-addon")
check("addon-view", load(review / "scheduler.view.example.json"), True, "review/scheduler.view")
for i, m in enumerate(json.loads((review / "message.examples.json").read_text(encoding="utf-8"))):
    check("message", m, True, f"review/message[{i}]")


def decrypt(key_b64, blob):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = base64.urlsafe_b64decode(key_b64 + "=" * (-len(key_b64) % 4))
    if blob[:4] != b"OPF1" or len(blob) < 32:
        raise ValueError("bad magic")
    plain = AESGCM(key).decrypt(blob[4:16], blob[16:], b"OPF1")
    (n,) = struct.unpack(">I", plain[:4])
    if not 1 <= n <= 65536:
        raise ValueError("bad header length")
    header = json.loads(plain[4 : 4 + n].decode())
    body = plain[4 + n :]
    if header["size"] != len(body):
        raise ValueError("size mismatch")
    return header, body


vec = json.loads((HERE / "vectors" / "publish-blob-v1.json").read_text(encoding="utf-8"))
g = vec["good"]
for gname in ("good", "good_with_note"):
    g = vec[gname]
    try:
        h, body = decrypt(g["key_b64url"], bytes.fromhex(g["blob_hex"]))
        if body.decode() != g["content_utf8"]:
            fails.append(f"vector {gname}: content differs")
        if json.dumps(h, ensure_ascii=False, separators=(",", ":")) != g["header_json"]:
            fails.append(f"vector {gname}: header differs")
    except Exception as e:  # noqa: BLE001
        fails.append(f"vector {gname}: {e!r}")
for case in vec["must_fail"]:
    try:
        decrypt(case["key_b64url"], bytes.fromhex(case["blob_hex"]))
        fails.append(f"vector {case['name']}: decrypted but must fail")
    except Exception:  # noqa: BLE001
        pass


def open_pieces(key_b64, blob):
    """Reader rules of crypto.md "Blob format v2"."""
    key = base64.urlsafe_b64decode(key_b64 + "=" * (-len(key_b64) % 4))
    if blob[:4] != b"OPF2":
        raise ValueError("bad magic")
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    inner = AESGCM(AESGCM(key).decrypt(blob[4:16], blob[16:64], b"OPF2"))
    at = 68 + struct.unpack(">I", blob[64:68])[0]
    head = json.loads(inner.decrypt(bytes(12), blob[68:at], blob[:68]))
    size, piece = head["size"], 1 << 20
    if type(size) is not int or size < 0 or len(blob) != at + size + 16 * -(-size // piece):
        raise ValueError("size mismatch")
    bind = hashlib.sha256(blob[:at]).digest()
    parts = range(at, len(blob), piece + 16)
    return head, b"".join(inner.decrypt((i + 1).to_bytes(12, "big"), blob[a : a + piece + 16], bind) for i, a in enumerate(parts))


vec2 = json.loads((HERE / "vectors" / "publish-blob-v2.json").read_text(encoding="utf-8"))
for gname in ("good", "good_with_note", "good_empty"):
    g = vec2[gname]
    try:
        h, body = open_pieces(g["key_b64url"], bytes.fromhex(g["blob_hex"]))
        if body.decode() != g["content_utf8"] or json.dumps(h, ensure_ascii=False, separators=(",", ":")) != g["header_json"]:
            fails.append(f"vector v2 {gname}: header or content differs")
    except Exception as e:  # noqa: BLE001
        fails.append(f"vector v2 {gname}: {e!r}")
for case in vec2["must_fail"]:
    try:
        open_pieces(case["key_b64url"], bytes.fromhex(case["blob_hex"]))
        fails.append(f"vector v2 {case['name']}: opened but must fail")
    except Exception:  # noqa: BLE001
        pass


def unbundle(raw):
    """Reader rules of crypto.md "Folder bundle". Returns {path: bytes}."""
    (m,) = struct.unpack(">I", raw[:4])
    if not 1 <= m <= 1 << 20 or 4 + m > len(raw):
        raise ValueError("bad index length")
    idx = json.loads(raw[4 : 4 + m].decode())
    files, out, pos = idx["files"], {}, 4 + m
    if idx.get("v") != 1 or not 1 <= len(files) <= 2000 or not str(idx.get("entry", "")).lower().endswith((".html", ".htm")):
        raise ValueError("bad index")
    for f in files:
        p, n = f["path"], f["size"]
        segs = p.split("/")
        bad = not 1 <= len(p) <= 255 or "\\" in p or "\0" in p or any(x in ("", ".", "..") for x in segs)
        if bad or p in out or not isinstance(n, int) or n < 0:
            raise ValueError("bad path or size: " + p)
        out[p] = raw[pos : pos + n]
        pos += n
    if pos != len(raw) or idx["entry"] not in out:
        raise ValueError("sizes do not add up")
    return out


bvec = json.loads((HERE / "vectors" / "publish-bundle-v1.json").read_text(encoding="utf-8"))
for gname in ("good", "good_no_index"):
    try:
        raw = bytes.fromhex(bvec[gname]["bundle_hex"])
        got = unbundle(raw)
        want = {f["path"]: f["content_utf8"].encode() for f in bvec[gname]["files"]}
        (m,) = struct.unpack(">I", raw[:4])
        if got != want or json.loads(raw[4 : 4 + m])["entry"] != bvec[gname]["entry"]:
            fails.append(f"bundle vector {gname}: files or entry differ")
    except Exception as e:  # noqa: BLE001
        fails.append(f"bundle vector {gname}: {e!r}")
for case in bvec["must_fail"]:
    try:
        unbundle(bytes.fromhex(case["bundle_hex"]))
        fails.append(f"bundle vector {case['name']}: unpacked but must fail")
    except Exception:  # noqa: BLE001
        pass

# clean_untrusted (SA-14): reference rules of vectors/clean-untrusted-v1.json;
# workspace/src/orch/text.py must give the same outputs. Order matters: drop invisible characters FIRST
# (so they cannot split a comment marker), then remove comments until nothing changes, then an open "<!--" tail.
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_OPEN_TAIL = re.compile(r"<!--.*\Z", re.S)
# Default_Ignorable_Code_Point (Unicode DerivedCoreProperties), dropped whatever their category.
_DROP = (
    {0x00AD, 0x034F, 0x061C, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFEFF, 0xFFA0}
    | set(range(0x180B, 0x1810))
    | set(range(0x200B, 0x2010))
    | set(range(0x202A, 0x202F))
    | set(range(0x2060, 0x2070))
    | set(range(0xFE00, 0xFE10))
    | set(range(0xFFF0, 0xFFF9))
    | set(range(0x1BCA0, 0x1BCA4))
    | set(range(0x1D173, 0x1D17B))
    | set(range(0xE0000, 0xE1000))
    | {0x2800}  # braille blank: looks empty, not ignorable
)


def clean_untrusted(text, limit=2000):
    text = unicodedata.normalize("NFC", text).replace("\u2028", "\n").replace("\u2029", "\n")
    text = "".join(
        ch
        for ch in text
        if ch in "\n\t" or (unicodedata.category(ch) not in ("Cc", "Cf", "Cn", "Cs") and ord(ch) not in _DROP)
    )
    while True:
        cut = _COMMENT.sub("", text)
        if cut == text:
            break
        text = cut
    return _OPEN_TAIL.sub("", text)[:limit]


cvec = json.loads((HERE / "vectors" / "clean-untrusted-v1.json").read_text(encoding="utf-8"))
if len(cvec["cases"]) < 3:
    fails.append("clean-untrusted vector: needs at least three cases")
for case in cvec["cases"]:
    if clean_untrusted(case["in"]) != case["out"]:
        fails.append(f"clean-untrusted vector {case['name']}: output differs")

# ticket_view (mobile chat): schema + the 16 KB cap on body.ticket_view as compact UTF-8 JSON.
# The relay (relay/tests/ticket_view.rs) and the workspace (workspace/tests/test_ticket_view.py) replay the same cases.
tvec = json.loads((HERE / "vectors" / "ticket-view-v1.json").read_text(encoding="utf-8"))
for case in tvec["cases"]:
    m = case["message"]
    view = m["body"].get("ticket_view")
    big = view is not None and len(json.dumps(view, separators=(",", ":"), ensure_ascii=False).encode()) > tvec["cap_bytes"]
    ok = not errors("message", m) and not big
    if ok != case["ok"]:
        fails.append(f"ticket-view vector {case['name']}: expected {'ok' if case['ok'] else 'refused'}")


# Ticket keys: reference rule for the code suggested from a folder name (workspace/src/orch/config.py
# suggest_code gives the same) and the key pattern of ticket.schema.json.
def suggest_code(name):
    """Initials of the words (up to 4); one word gives its first 3 characters. ASCII letters and digits only,
    uppercase; fewer than 2 characters are filled up with W, S (empty name -> WS)."""
    words = re.findall(r"[A-Za-z0-9]+", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode())
    code = ("".join(w[0] for w in words[:4]) if len(words) > 1 else (words[0][:3] if words else "")).upper()
    return (code + "WS")[:2] if len(code) < 2 else code


kvec = json.loads((HERE / "vectors" / "ticket-key-v1.json").read_text(encoding="utf-8"))
_ts = json.loads((HERE / "ticket.schema.json").read_text(encoding="utf-8"))["$defs"]
_KEY, _CODE = re.compile(_ts["key"]["pattern"]), re.compile(_ts["code"]["pattern"])
for name, want in kvec["suggest"]:
    got = suggest_code(name)
    if got != want or not _CODE.match(got):
        fails.append(f"ticket-key vector suggest {name!r}: got {got!r}, want {want!r}")
for k in kvec["valid_keys"]:
    if not _KEY.match(k):
        fails.append(f"ticket-key vector: {k!r} must be a valid key")
for k in kvec["invalid_keys"]:
    if _KEY.match(k):
        fails.append(f"ticket-key vector: {k!r} must be refused")


# Phone API v3 (relay-api.md, Phone API): request/response bodies in phone-api.schema.json, which points into
# message.schema.json. Every /v1/phone example and the phone-v3 vector are checked against it.
_msg_schema = _expand(json.loads((HERE / "message.schema.json").read_text(encoding="utf-8")))
_phone_schema = _expand(json.loads((HERE / "phone-api.schema.json").read_text(encoding="utf-8")))
_look_schema = json.loads((HERE / "look.schema.json").read_text(encoding="utf-8"))
_reg = Registry().with_resources(
    [(s["$id"], Resource.from_contents(s)) for s in (_msg_schema, _phone_schema, _look_schema)]
)


def phone_errors(defname, doc):
    v = Draft202012Validator({"$ref": f"{_phone_schema['$id']}#/$defs/{defname}"}, registry=_reg, format_checker=FormatChecker())
    return list(v.iter_errors(doc))


# (method, path regex, request $def or None, {status: response $def}); error statuses use $defs/error.
PHONE_ROUTES = [
    ("POST", r"/v1/phone/send", "send_request", {201: "send_response", 200: "send_response"}),
    ("POST", r"/v1/phone/answer", "answer_request", {201: "answer_response", 200: "answer_response"}),
    ("POST", r"/v1/phone/blobs", None, {201: "blob_response"}),
    ("GET", r"/v1/phone/messages(\?.*)?", None, {200: "messages_response"}),
    ("GET", r"/v1/phone/workspaces", None, {200: "workspaces_response"}),
    ("PATCH", r"/v1/phone/workspaces/ws_[a-z0-9]{10}", "workspace_patch_request", {200: "workspace_item"}),
    ("GET", r"/v1/phone/settings", None, {200: "settings"}),
    ("PATCH", r"/v1/phone/settings", "settings_patch_request", {200: "settings"}),
    ("PATCH", r"/v1/phone/groups/ws_[a-z0-9]{10}/grp_t_[a-z0-9]{6,16}", "group_mute_request", {200: "group_mute_response"}),
    ("POST", r"/v1/phone/invitations/redeem", "redeem_request", {200: "redeem_response"}),
    ("POST", r"/v1/phone/transcribe(\?.*)?", None, {200: "transcribe_response"}),
    ("PUT", r"/v1/me/pins", "pins_put_request", {200: "pins_response"}),  # ORCH-3542 Start tab
    ("PUT", r"/v1/me/spaces", "spaces_put_request", {200: "spaces_response"}),  # ORCH-4228 Spaces on the phone
]
NEW_PHONE_PATHS = ["/v1/phone/blobs", "/v1/phone/speech/", "/v1/phone/settings", "/v1/phone/invitations/redeem", "/v1/phone/groups/"]
_seen_new = set()
for i, ex in enumerate(json.loads((review / "relay-api.examples.json").read_text(encoding="utf-8"))):
    req, resp = ex["request"], ex["response"]
    for np in NEW_PHONE_PATHS:
        if req["path"].startswith(np):
            _seen_new.add(np)
    for method, rx, reqdef, respdefs in PHONE_ROUTES:
        if req["method"] != method or not re.fullmatch(rx, req["path"]):
            continue
        label = f"review/relay-api[{i}] {method} {req['path']} {resp['status']}"
        if reqdef and req["body"] is not None:
            for e in phone_errors(reqdef, req["body"])[:1]:
                if resp["status"] < 400 or resp["status"] in (409, 410, 404):
                    fails.append(f"{label}: request: {e.message}")
        if resp["status"] >= 400:
            for e in phone_errors("error", resp["body"])[:1]:
                fails.append(f"{label}: error body: {e.message}")
        elif resp["status"] in respdefs:
            for e in phone_errors(respdefs[resp["status"]], resp["body"])[:1]:
                fails.append(f"{label}: response: {e.message}")
for np in NEW_PHONE_PATHS:
    if np not in _seen_new:
        fails.append(f"review/relay-api: needs an example for {np}")

canvec = json.loads((HERE / "vectors" / "phone-can-v1.json").read_text(encoding="utf-8"))
for case in canvec["workspaces"]:
    errs = phone_errors("workspaces_response", case["response"])
    if bool(errs) == case["ok"]:
        fails.append(f"phone-can vector {case['name']}: expected {'ok' if case['ok'] else 'refused'}, got {errs[0].message if errs else 'valid'}")

pvec = json.loads((HERE / "vectors" / "phone-v3-v1.json").read_text(encoding="utf-8"))


def build_phone_text(phone, req):
    """Reference: the text message the relay stores for POST /v1/phone/send (without id and created_at)."""
    m = {"schema": "orch.msg/1", "from": phone, "to": req["to"], "type": "text"}
    if req.get("ticket"):
        m["ticket"] = req["ticket"]
    if req.get("reply_to"):
        m["reply_to"] = req["reply_to"]
    body = {"client_id": req["client_id"]} if "client_id" in req else {}
    if req.get("general") is True:
        body["general"] = True
    for k in ("text", "attachments", "voice", "location", "feedback", "load", "load_file", "join"):
        if k in req:
            body[k] = req[k]
    m["body"] = body
    return m


for case in pvec["send"]:
    ok = not phone_errors("send_request", case["request"])
    if ok != case["ok"]:
        fails.append(f"phone-v3 vector send {case['name']}: expected {'ok' if case['ok'] else 'refused'}")
    if case["ok"]:
        built = build_phone_text(pvec["phone"], case["request"])
        if built != case.get("built"):
            fails.append(f"phone-v3 vector send {case['name']}: built message differs")
        stored = {**built, "id": "m_0000000000000001", "created_at": "2026-11-06T20:00:00Z"}
        for e in errors("message", stored)[:1]:
            fails.append(f"phone-v3 vector send {case['name']}: built message invalid: {e.message}")
for sect, defname in (("answer", "answer_request"), ("settings_patch", "settings_patch_request"), ("workspace_patch", "workspace_patch_request")):
    for case in pvec[sect]:
        if (not phone_errors(defname, case["request"])) != case["ok"]:
            fails.append(f"phone-v3 vector {sect} {case['name']}: expected {'ok' if case['ok'] else 'refused'}")


# Mute (relay-api.md, Muted): push yes/no for a phone's mutes. Reference rule below; relay and phone replay the cases.
def _active(until, now):
    return until == "forever" or (isinstance(until, str) and until > now)


def mute_push(case):
    m, ph, now = case["message"], case["phone"], case["now"]
    if _active(ph.get("mute_all_until"), now):
        return False
    if _active(ph.get("workspace_mutes", {}).get(m["from"]), now):
        return False
    body = m.get("body", {})
    keys = [k for k in (body.get("group"), body.get("group_ref")) if isinstance(k, dict)]
    for g in ph.get("group_mutes", []):
        if _active(g["muted_until"], now) and any(k.get("host") == g["host"] and k.get("id") == g["id"] for k in keys):
            return False
    return True


mvec = json.loads((HERE / "vectors" / "mute-v1.json").read_text(encoding="utf-8"))
for case in mvec["cases"]:
    if mute_push(case) != case["push"]:
        fails.append(f"mute vector {case['name']}: expected push={case['push']}")
    for g in case["phone"].get("group_mutes", []):
        for e in phone_errors("group_mute", g)[:1]:
            fails.append(f"mute vector {case['name']}: group_mutes item: {e.message}")
for case in mvec["patch"]:
    if (not phone_errors(case["def"], case["request"])) != case["ok"]:
        fails.append(f"mute vector patch {case['name']}: expected {'ok' if case['ok'] else 'refused'}")


def news_push(case):
    """relay-api.md, What rings: only "Done" (a result whose ticket page says done) needs the ticket's news on."""
    m = case["message"]
    b = m["body"]
    status = m.get("status") or b.get("ticket_view", {}).get("status")
    finished = m["type"] == "text" and b.get("update", {}).get("kind") == "result" and status == "done"
    return case["news"] or not finished


def news_words(push):
    n, key = push.get("news"), push.get("key")
    if type(n) is not int or n < 1 or not re.fullmatch(r"[A-Z0-9]{2,4}-[1-9][0-9]{0,8}", str(key or "")):
        return None
    return f"News in {key}" if n == 1 else f"{n} new lines in {key}"


tnvec = json.loads((HERE / "vectors" / "ticket-news-v1.json").read_text(encoding="utf-8"))
for case in tnvec["cases"]:
    if news_push(case) != case["push"]:
        fails.append(f"ticket-news vector {case['name']}: expected push={case['push']}")
for case in tnvec["words"]:
    if news_words(case["push"]) != case["body"]:
        fails.append(f"ticket-news vector words {case['name']}: expected {case['body']!r}")
for case in tnvec["patch"]:
    if (not phone_errors("ticket_news_request", case["request"])) != case["ok"]:
        fails.append(f"ticket-news vector patch {case['name']}: expected {'ok' if case['ok'] else 'refused'}")


# Review question (relay-api.md, Review question): the question validates; the cases are fixed outcomes.
rqvec = json.loads((HERE / "vectors" / "review-question-v1.json").read_text(encoding="utf-8"))
check("message", rqvec["question"], True, "review-question vector: question")
for case in rqvec["cases"]:
    if case["do"] not in ("accept", "changes", "nothing") or (case["do"] == "changes" and not case.get("note")):
        fails.append(f"review-question vector {case['name']}: bad outcome")

# Decision-first lines of a question (relay-api.md, Questions; ORCH-2187): additive, and the schema bounds them.
dfvec = json.loads((HERE / "vectors" / "question-decision-first-v1.json").read_text(encoding="utf-8"))
for v in dfvec["valid"]:
    check("message", v["message"], True, f"question-decision-first vector valid {v['name']}")
for v in dfvec["invalid"]:
    bad = {**dfvec["valid"][0]["message"], "body": {**dfvec["valid"][0]["message"]["body"], **v["body"]}}
    check("message", bad, False, f"question-decision-first vector invalid {v['name']}")

# Ticket proposal question (relay-api.md, Ticket proposal question).
pqvec = json.loads((HERE / "vectors" / "proposal-question-v1.json").read_text(encoding="utf-8"))
for v in pqvec["valid"]:
    check("message", v["message"], True, f"proposal-question vector valid {v['name']}")
for v in pqvec["invalid"]:
    if v["name"] in ("question-id-not-own-id", "with-ticket", "prefix-without-marker", "null-marker"):  # relay-only rules, not schema
        continue
    check("message", v["message"], False, f"proposal-question vector invalid {v['name']}")
for case in pqvec["cases"]:
    if case["do"] not in ("make", "not_now", "nothing") or (case["do"] != "nothing" and not case.get("by")):
        fails.append(f"proposal-question vector {case['name']}: bad outcome")

# Ticket proposal result (relay-api.md, Ticket proposal result).
prvec = json.loads((HERE / "vectors" / "proposal-result-v1.json").read_text(encoding="utf-8"))


def _pr_text(r):
    """The one text a proposal result may carry (relay-api.md): derived from the result, never free."""
    if r["result"] == "made" or (r["result"] == "decided" and r.get("key")):
        return "Ticket made: " + r["key"]
    return "Couldn't make the ticket" if r["result"] == "refused" else "Already decided"


_ms = json.loads((HERE / "message.schema.json").read_text(encoding="utf-8"))
_key_pat = _ms["$defs"]["display_key"]["pattern"]
_text_rule = json.dumps(_ms["allOf"])
if "^Ticket made: " + _key_pat[1:] not in _text_rule.replace("\\\\", "\\"):
    fails.append("proposal-result: the canonical-text pattern must copy display_key's pattern exactly")
for _s in ("Ticket made: DM1-12", "Couldn't make the ticket", "Already decided"):
    if not _s.isascii() or _s.endswith(".") or "  " in _s:
        fails.append(f"proposal-result: canonical string {_s!r} must be plain ASCII, no period, single spaces")
for v in prvec["valid"]:
    if v["message"]["body"]["text"] != _pr_text(v["message"]["body"]["proposal_result"]):
        fails.append(f"proposal-result vector valid {v['name']}: body.text is not the canonical line")
for v in prvec["valid"]:
    check("message", v["message"], True, f"proposal-result vector valid {v['name']}")
for v in prvec["invalid"]:
    check("message", v["message"], False, f"proposal-result vector invalid {v['name']}")
for v in prvec["relay"]:
    if "message" in v:  # relay rules (reply_to, routing, one result per proposal) are replayed by the relay's own tests
        check("message", v["message"], True, f"proposal-result vector relay (schema-valid) {v['name']}")
    if "message" in v and v["name"] != "text-names-another-key" and v["message"]["body"]["text"] != _pr_text(v["message"]["body"]["proposal_result"]):
        fails.append(f"proposal-result vector relay {v['name']}: body.text is not the canonical line")
    if v["name"] == "text-names-another-key" and v["message"]["body"]["text"] == _pr_text(v["message"]["body"]["proposal_result"]):
        fails.append("proposal-result vector relay text-names-another-key: text must differ from the canonical line")
    if "request" in v and (phone_errors("send_request", v["request"]) or "proposal_result" not in v["request"] or v.get("stored_body_lacks") != "proposal_result"):
        fails.append(f"proposal-result vector relay {v['name']}: the request must be a valid send_request that names the field the relay ignores")
    if v["expect"] not in (200, 201, 403, 404, 409, 422) or ("message" not in v and "request" not in v):
        fails.append(f"proposal-result vector relay {v['name']}: bad expect or entry")
_pr_to = {"made": "phones"}
for case in prvec["cases"]:
    n, snd, st = f"proposal-result vector case {case['name']}", case["send"], case["state"]
    if st not in ("open", "made", "gone", "answered_make", "answered_not_now", "result_recorded"):
        fails.append(f"{n}: bad state")
    should_send = case["authorised"] and case["answer"].strip().casefold() == "make" and not case.get("skipped")
    if (snd is not None) != should_send or (snd is None) != (case["to"] is None):
        fails.append(f"{n}: a result is sent exactly for an authorised make answer (and then has a `to`)")
    if snd is None:
        continue
    check("message", {"schema": "orch.msg/1", "id": "m_pres000000000099", "from": "ws_pilatus001", "to": case["to"], "type": "text",
                      "reply_to": "m_pr00000000000001", "created_at": "2026-11-09T10:42:00Z", "body": {"text": _pr_text(snd), "proposal_result": snd}},
          True, f"{n}: send body and routing")
    if case["to"] != _pr_to.get(snd["result"], case["from"]):
        fails.append(f"{n}: made goes to phones, refused/decided to the answering phone")
    if st in ("made", "gone", "answered_make", "answered_not_now") and snd["result"] != "decided":
        fails.append(f"{n}: a proposal that is not open gets decided")
    if st in ("made", "answered_make") and snd.get("key") != case.get("key"):
        fails.append(f"{n}: the decided result carries the key of the ticket the proposal became")
    if st in ("gone", "answered_not_now") and "key" in snd:
        fails.append(f"{n}: no ticket, no key")
    if st == "open":
        want = {"ok": {"result": "made", "key": case.get("key")}, "refused:human_proof": {"result": "refused", "reason": "needs_person"},
                "refused:other": {"result": "refused", "reason": "unavailable"}}.get(case.get("make"))
        if snd != want:
            fails.append(f"{n}: make outcome {case.get('make')} maps to {want}")
    if st == "made" and case.get("got_it_ack") is not False:
        fails.append(f"{n}: decided replaces the Got it ack")


def _proposal_card(events):
    card, final = "idle", False
    for e in events:
        if e == "answer_make":
            card = "making"
        elif e == "answer_not_now":
            card = "closed"
        elif e in ("2_min", "workspace_not_live"):
            card = "waiting" if card == "making" else card
        elif isinstance(e, dict) and e.get("reply_to") != "unknown" and not final:
            r = e["result"]
            card = "made" if r == "made" or (r == "decided" and e.get("key")) else "failed" if r == "refused" else "closed"
            final = card == "made" and r == "made"
    return card


for case in prvec["phone"]:
    if _proposal_card(case["events"]) != case["card"]:
        fails.append(f"proposal-result vector phone {case['name']}: card should be {case['card']}")

def _holds_secret_mark(s):
    """Reference twin of the relay's phone.rs holds_secret_mark (the push, vectors/push-text-v1.json): an app
    view token (apv_) or a file key (#k=) in any spelling: any ASCII case, any %XX escape decoded again and
    again; still changing after 8 rounds of decoding counts as a mark."""
    t = s.encode("utf-8", "surrogatepass")
    for _ in range(9):
        low = t.lower()
        if b"#k=" in low or b"apv_" in low:
            return True
        u = re.sub(rb"%([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), t)
        if u == t:
            return False
        t = u
    return True


def speech_text(body, limit):
    """Reference (relay-api.md, Speech): summary else text; a word holding ://, token= or a view token or file
    key in any spelling (after dropping * and `) -> 'link'; drop * ` #; one space per whitespace run;
    longer than limit: cut after the last . ! ? that is followed by a space within the limit, else before the last
    space within the limit, else hard at the limit."""
    src = (body.get("speak") or {}).get("summary") or body["text"]
    # a word with a link anywhere ("(https://…)"), a view token or a file key is "link" (ORCH-3693); a token or
    # key with no link around it, in any spelling, is the push's check on the word as written and as spoken (ORCH-5472)
    words = []
    for w in src.split():
        written = re.sub(r"[*`]", "", w)
        probe = written.lower()
        if ("://" in probe.replace("#", "") or "token=" in probe
                or _holds_secret_mark(written) or _holds_secret_mark(written.replace("#", ""))):
            words.append("link")
        elif re.sub(r"[*`#]", "", w):
            words.append(re.sub(r"[*`#]", "", w))
    src = " ".join(words)
    if len(src) <= limit:
        return src
    ends = [i for i in range(limit) if src[i] in ".!?" and src[i + 1] == " "]
    if ends:
        return src[: ends[-1] + 1]
    spaces = [i for i in range(limit + 1) if src[i] == " "]
    return src[: spaces[-1]] if spaces else src[:limit]


for case in pvec["speech_text"]:
    got = speech_text(case["body"], pvec["speech_max_chars"])
    if got != case["spoken"]:
        fails.append(f"phone-v3 vector speech_text {case['name']}: got {got!r}")
for case in pvec["general_updates"]:
    if (not errors("message", case["message"])) != case["ok"]:
        fails.append(f"phone-v3 vector general_updates {case['name']}: expected {'ok' if case['ok'] else 'refused'}")
for case in pvec["artifact_ids"]:
    got = "a_" + hashlib.sha256(f"{case['source']}\n{case['ref']}".encode()).hexdigest()[:12]
    if got != case["id"] or not re.fullmatch(_msg_schema["$defs"]["artifact_id"]["pattern"], got):
        fails.append(f"phone-v3 vector artifact_ids {case['ref']}: got {got}")

# Subscriber events and push signatures (relay-api.md, Subscribers).
import hmac as _hmac

_sub_v = validator("subscriber-event")
svec = json.loads((HERE / "vectors" / "subscriber-v1.json").read_text(encoding="utf-8"))
for ev in svec["valid_events"]:
    for e in _sub_v.iter_errors(ev):
        fails.append(f"subscriber vector {ev['id']}: {e.message}")
for case in svec["invalid_events"]:
    if not list(_sub_v.iter_errors(case["event"])):
        fails.append(f"subscriber vector invalid {case['name']}: accepted")
for case in svec["signatures"]:
    mac = _hmac.new(case["secret"].encode(), f"{case['timestamp']}.{case['body']}".encode(), hashlib.sha256).hexdigest()
    if "v1=" + mac != case["signature"]:
        fails.append(f"subscriber vector signature {case['name']}: got v1={mac}")


# Workspace look (look.md): allowlists in look.json, drawings in look/icons/, schema enums, vectors/look-v1.json.
look = json.loads((HERE / "look.json").read_text(encoding="utf-8"))
LOOK_ICONS = [i["id"] for i in look["icons"]]
LOOK_COLORS = [c["id"] for c in look["colors"]]
_cats = {c["id"] for c in look["categories"]}
if len(LOOK_ICONS) != 100 or len(set(LOOK_ICONS)) != 100:
    fails.append(f"look.json: needs 100 unique icon ids, has {len(set(LOOK_ICONS))}")
if len(LOOK_COLORS) != 12 or len(set(LOOK_COLORS)) != 12:
    fails.append("look.json: needs 12 unique colour tokens")
_svg_ok = re.compile(r'^<svg xmlns="http://www\.w3\.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">(<(path|circle|rect|line|polyline|polygon|ellipse)( (d|cx|cy|r|rx|ry|x|y|x1|y1|x2|y2|width|height|points|fill)="[-0-9a-zA-Z. ,]*")+/>)+</svg>\n$')
for i in look["icons"]:
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,23}", i["id"]) or i["category"] not in _cats or not i["label"]:
        fails.append(f"look.json icon {i['id']}: bad id, category or label")
    f = HERE / "look" / "icons" / f"{i['id']}.svg"
    if not f.is_file() or not _svg_ok.match(f.read_text(encoding="utf-8")):
        fails.append(f"look/icons/{i['id']}.svg: missing, or not a plain 24px line drawing (shapes and numbers only)")
_extra = {f.stem for f in (HERE / "look" / "icons").glob("*")} - set(LOOK_ICONS)
if _extra:
    fails.append(f"look/icons: files without an id in look.json: {sorted(_extra)}")


def _lum(hx):
    c = [int(hx[k:k + 2], 16) / 255 for k in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def _contrast(a, b):
    x, y = sorted((_lum(a), _lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def _mix(fg, bg, alpha):
    f = [int(fg[k:k + 2], 16) for k in (1, 3, 5)]
    g = [int(bg[k:k + 2], 16) for k in (1, 3, 5)]
    return "#" + "".join(f"{round(g[k] + (f[k] - g[k]) * alpha):02x}" for k in range(3))


for c in look["colors"]:
    for tone, key in (("dark", "tint_dark"), ("light", "tint_light")):
        hx, t = c[tone], look["badge"][key]
        if not re.fullmatch(r"#[0-9a-f]{6}", hx) or _contrast(hx, _mix(hx, t["surface"], t["alpha"])) < 4.5:
            fails.append(f"look.json colour {c['id']} {tone}: not #rrggbb or below 4.5:1 on its badge background")
if _look_schema["$defs"]["icon"]["oneOf"][0]["enum"] != LOOK_ICONS or _look_schema["$defs"]["color"]["oneOf"][0]["enum"] != LOOK_COLORS:
    fails.append("look.schema.json: icon/color enums differ from look.json")


def look_errors(defname, doc):
    v = Draft202012Validator({"$ref": f"{_look_schema['$id']}#/$defs/{defname}"}, registry=_reg)
    return list(v.iter_errors(doc))


def look_clean(name):
    return unicodedata.normalize("NFC", name).strip()


def look_default_color(name):
    h = 5381
    for b in look_clean(name).encode("utf-8"):
        h = (h * 33 + b) & 0xFFFFFFFF
    return h, LOOK_COLORS[h % len(LOOK_COLORS)]


def look_letter(name):
    for ch in look_clean(name):
        if unicodedata.category(ch)[0] in "LN":
            up = ch.upper()
            return up if len(up) == 1 else ch
    return "?"


def look_me_patch(stored, body, service):
    """PATCH /v1/me with look fields on relay or publish: (status, record after)."""
    if not isinstance(body, dict) or look_errors("me_look_patch" if service == "relay" else "publish_me_patch", body):
        return 422, stored
    after = {**stored, **body}
    if "icon" in body or "color" in body:
        after["look_by"] = "workspace"
    return 200, after


def look_meta(rec):
    return {"workspace": {k: rec[k] for k in ("name", "icon", "color")} if rec["show_on_shared_pages"] else None}


def look_local_set(local, caller, req):
    """orch look set / the dashboard: (ok, local after). An agent never overrides the person's pick."""
    if look_errors("admin_look_patch", req) or not req or (caller == "agent" and local["set_by"] == "human"):
        return False, local
    return True, {**local, **req, "set_by": caller}


def look_admin_patch(stored, body):
    """The look part of PATCH /admin/api/workspaces/<id>: (status, record after)."""
    part = {k: v for k, v in body.items() if k in ("icon", "color")}
    if not part:
        return 200, stored
    if look_errors("admin_look_patch", part):
        return 422, stored
    if stored["look_by"] == "workspace":
        return 409, stored
    return 200, {**stored, **part, "look_by": "admin"}


def look_render(name, icon, color):
    return {"icon": icon if icon in LOOK_ICONS else None,
            "color": color if color in LOOK_COLORS else look_default_color(name)[1], "letter": look_letter(name)}


def look_connect(local, remote):
    """On connect: (value written to .orch/config.toml or None, PATCH /v1/me body)."""
    if local["icon"] is None and local["color"] is None and remote["look_by"] == "admin":
        adopted = {"icon": remote["icon"], "color": remote["color"]}
        return {**adopted, "set_by": "human"}, adopted
    return None, {"icon": local["icon"], "color": local["color"]}


lvec = json.loads((HERE / "vectors" / "look-v1.json").read_text(encoding="utf-8"))
for case in lvec["default"]:
    if look_default_color(case["name"]) != (case["djb2_32"], case["color"]) or look_letter(case["name"]) != case["letter"]:
        fails.append(f"look vector default {case['name']!r}: got {look_default_color(case['name'])} {look_letter(case['name'])!r}")
for case in lvec["me_patch"]:
    if look_me_patch(case["stored"], case["body"], case["service"]) != (case["status"], case["after"]):
        fails.append(f"look vector me_patch {case['name']}: got {look_me_patch(case['stored'], case['body'], case['service'])}")
for case in lvec["admin_patch"]:
    if look_admin_patch(case["stored"], case["body"]) != (case["status"], case["after"]):
        fails.append(f"look vector admin_patch {case['name']}: got {look_admin_patch(case['stored'], case['body'])}")
for case in lvec["meta"]:
    if look_meta(case["record"]) != case["meta"] or look_errors("file_meta", case["meta"]):
        fails.append(f"look vector meta {case['name']}: got {look_meta(case['record'])}")
for case in lvec["shared_pages_set"]:
    ok = case["caller"] == "human" and isinstance(case["request"], bool)
    if (ok, case["request"] if ok else case["local"]) != (case["ok"], case["after"]):
        fails.append(f"look vector shared_pages_set {case['name']}: expected the core to {'allow' if case['ok'] else 'refuse'} it")
for case in lvec["local_set"]:
    if look_local_set(case["local"], case["caller"], case["request"]) != (case["ok"], case["after"]):
        fails.append(f"look vector local_set {case['name']}: got {look_local_set(case['local'], case['caller'], case['request'])}")
for case in lvec["render"]:
    got = look_render(case["name"], None if case.get("missing") else case["icon"], None if case.get("missing") else case["color"])
    if got != case["shown"]:
        fails.append(f"look vector render {case['why']}: got {got}")
for case in lvec["connect"]:
    if look_connect(case["local"], case["remote"]) != (case["write_local"], case["send"]):
        fails.append(f"look vector connect {case['name']}: got {look_connect(case['local'], case['remote'])}")
if not {200, 422}.issubset({c["status"] for c in lvec["me_patch"]}) or 409 not in {c["status"] for c in lvec["admin_patch"]}:
    fails.append("look vectors: need 200 and 422 me_patch cases and a 409 admin_patch case")

# Chat and group chat across workspaces (chat-groups.md): every vectors/chat-groups/*.json is one orch.msg/1 message
# (+ optional `context`: what the receiver already holds, and `expect`) that must pass message.schema.json,
# chat-groups.schema.json, the message rules (cg_rules) and the receiver rules (cg_receive); valid-* pass, invalid-* fail.
_msg_schema = _expand(json.loads((HERE / "message.schema.json").read_text(encoding="utf-8")))
_cg_schema = _expand(json.loads((HERE / "chat-groups.schema.json").read_text(encoding="utf-8")))
V_CG = Draft202012Validator(
    _cg_schema,
    registry=Registry().with_resource(_msg_schema["$id"], Resource.from_contents(_msg_schema)),
    format_checker=FormatChecker(),
)
CG_HOST_ONLY = ("group_event", "shared_ticket", "shared_chat", "origin", "echo_of", "shared_files", "question_kind", "own_seq")
CG_MEMBER_ONLY = ("seen", "leave", "member_version")
CG_FILE_MAX = 26214400
# task.status order: a status may repeat or move right, never left; the last column is final.
CG_TASK_RANK = {"waiting_start": 0, "waiting_approval": 1, "queued": 2, "working": 3, "done": 4, "failed": 4, "denied": 4}
CG_ALLOW_OPTIONS = ["once", "always", "no"]  # wire values; the UI shows "Allow once / Always / No"
CG_ORDER_BUFFER = 50
CG_ORDER_MAX_JUMP = 1000  # a forward jump above this over applied_seq is a gap skip
CG_ORDER_TIMEOUT_S = 600  # quiet group: skip a gap after 10 minutes
CG_MAX_OPEN_GROUPS_PER_HOST = 20
CG_CREATED_PER_HOUR = 5
# allow answer (wire) -> allow message -> group_event.approved.mode / denied
CG_ALLOW_MAP = {"once": {"allow_mode": "once", "approved_mode": "once"}, "always": {"allow_mode": "permanent", "approved_mode": "always"}, "no": {"status": "denied"}}
CG_LEGACY_WORDS = {"allow once": "once", "once": "once", "always": "always", "ignore": "no", "no": "no"}
CG_RATE = {"msgs_per_min": 20, "files_per_min": 3}


def cg_fanout_id(host, origin_id, to):
    """Id of the host's copy of a group message for one recipient: retries give the same id (relay: 200 no-op)."""
    return "m_" + hashlib.sha256(f"{host}\n{origin_id}\n{to}".encode()).hexdigest()[:16]


def cg_members(g):
    return [x.get("ws") for x in g.get("members", []) if isinstance(x, dict)]


def cg_targeted(m):
    """A host message for one member only (not a copy of a group-wide message): it carries no group.seq."""
    b = m.get("body") or {}
    return m.get("type") in ("delegate", "question") or "shared_ticket" in b


def cg_quiet(m):
    """Copies to phones are pushed only for: questions, approval_needed, member_added for no one (quiet), task done /
    failed, closed, and texts addressed to the person (body.to_person). Everything else is quiet (update.kind note)."""
    b = m.get("body") or {}
    ev = (b.get("group_event") or {}).get("kind")
    st = (b.get("task") or {}).get("status")
    return not (m.get("type") == "question" or ev in ("approval_needed", "closed") or st in ("done", "failed") or b.get("to_person") is True)


def cg_rules(m, ctx=None):
    """Message rules JSON Schema cannot express (chat-groups.md, Security G1-G8). Returns plain messages."""
    ctx = ctx or {}
    b, out = m.get("body") or {}, []
    g = b.get("group")
    if m.get("type") == "question" and b.get("allow_question") is True and b.get("options") != CG_ALLOW_OPTIONS:
        out.append("a permission (allow) question has the wire options once, always, no (UI words are only shown)")
    if not isinstance(g, dict):
        if "mentions" in b or "member_version" in b:
            out.append("mentions and member_version ride only on a group message (body.group)")
        return out
    host, frm, to = g.get("host"), m.get("from"), m.get("to")
    if len(set(cg_members(g))) != len(cg_members(g)):
        out.append("group.members: each ws once")
    if host not in cg_members(g):
        out.append("group.members must include the host")
    out += cg_v2_rules(m, g)
    if frm == host:
        if g.get("id") != "grp_" + str(m.get("ticket")):
            out.append("host message: group.id must be grp_ + the message's ticket (the host ticket)")
        if cg_targeted(m) and "seq" in g:
            out.append("a targeted host message (delegate, question, shared_ticket) carries no group.seq")
        if not cg_targeted(m) and "seq" not in g:
            out.append("a group-wide host message needs group.seq")
        if m.get("type") == "question" and b.get("question_kind") != "info":
            out.append("a host question to a member must be question_kind info")
        o = b.get("origin")
        hs0 = ctx.get("host_state") or {}
        if isinstance(o, dict) and str(o.get("from")).startswith("ph_") and "paired_phones" in hs0 and o["from"] not in hs0["paired_phones"]:
            out.append("origin.from is a ph_ only for a phone paired to this host workspace")
        if b.get("by") == "you":
            if b.get("via") == "phone" and not (isinstance(o, dict) and o.get("from") == b.get("phone")):
                out.append("by you via phone: origin.from must be that phone")
            if b.get("via") == "dashboard" and isinstance(o, dict) and o.get("from") != "dashboard":
                out.append("by you via dashboard: origin.from must be dashboard")
        if isinstance(b.get("task"), dict) and b["task"].get("ws") == host:
            out.append("task.ws is the member that got the task, never the host")
        if isinstance(o, dict) and (str(to).startswith("ws_") or to == "phones") and m.get("id") != cg_fanout_id(host, o["id"], to):
            out.append("host copy: id must be the fan-out id of (host, origin.id, to)")
        if "own_seq" in b and not (b["own_seq"] is True and m.get("type") == "text" and "seq" in g and isinstance(o, dict) and o.get("from") == to and str(to).startswith("ws_")):
            out.append("own_seq: only a text to the workspace that sent origin, with group.seq")
        if to == "phones" and m.get("type") == "text" and cg_quiet(m) and (b.get("update") or {}).get("kind") != "note":
            out.append("copy to phones outside the push set must be quiet (update.kind note)")
        if str(to).startswith("ws_"):
            if to not in cg_members(g):
                out.append("host sends group messages only to members")
            if "ticket_view" in b or "shared_files" in b:
                out.append("ticket_view and shared_files never go to workspaces")
        for k in CG_MEMBER_ONLY:
            if k in b:
                out.append(f"body.{k} is for members only")
        if "shared_files" in b:
            have = {x.get("blob_id") for x in (b.get("ticket_view") or {}).get("attachments", [])}
            if not set(b["shared_files"]) <= have:
                out.append("shared_files must be blob ids of body.ticket_view.attachments")
        st = b.get("shared_ticket")
        if isinstance(st, dict):
            if st.get("ticket") != m.get("ticket"):
                out.append("shared_ticket must describe the host ticket")
            if len(json.dumps(st, separators=(",", ":"), ensure_ascii=False).encode()) > 4096:
                out.append("shared_ticket is over 4096 bytes")
        if "shared_chat" in b:
            if m.get("type") != "text" or not str(to).startswith("ws_") or "shared_ticket" not in b:
                out.append("shared_chat rides only on the ticket card (shared_ticket) to one member workspace")
            if len(json.dumps(b["shared_chat"], separators=(",", ":"), ensure_ascii=False).encode()) > 32768:
                out.append("shared_chat is over 32768 bytes")
    elif str(frm).startswith("ws_"):
        if to != host:
            out.append("members send group messages only to the host (only the host fans out)")
        if frm not in cg_members(g):
            out.append("sender is not a member")
        if b.get("by") != frm:
            out.append("a member's message is by the member itself (never by 'you')")
        if "seq" in g:
            out.append("only the host sets group.seq")
        for k in CG_HOST_ONLY + ("ticket_view",):
            if k in b:
                out.append(f"body.{k} is sent only by the host")
        if isinstance(b.get("task"), dict):
            if b["task"].get("ws") != frm:
                out.append("task.ws must be the sending member")
            if b["task"].get("status") == "waiting_start":
                out.append("only the host says waiting_start")
    else:
        out.append("only workspaces send body.group (phones write to the host ticket; the relay builds phone texts)")
    if m.get("type") == "allow":
        out.append("allow messages carry no body.group (the host matches them by reply_to)")
    if m.get("type") == "file" and "share" in b and int(b.get("size", 0)) > CG_FILE_MAX:
        out.append("a shared file is at most 25 MB")
    return out


def cg_v2_rules(m, g):
    """Version 2 rules (chat-groups.md §6): mentions, who changed the member list, member versions."""
    b, host, out = m.get("body") or {}, g.get("host"), []
    ms = cg_members(g)
    if "mentions" in b:
        men = b["mentions"] if isinstance(b["mentions"], list) else []
        if m.get("type") != "text":
            out.append("mentions ride only on a group text")
        if any(x not in ms for x in men):
            out.append("mentions: every named workspace is a member of the group")
        if str(b.get("by")).startswith("ws_") and b.get("by") in men:
            out.append("mentions: the writer never names itself")
    for x in g.get("members", []):
        if isinstance(x, dict) and "added_by" in x:
            if x.get("ws") == host:
                out.append("group.members: the host's own entry has no added_by")
            elif x["added_by"] not in ("you", host):
                out.append("group.members: added_by is you or the host")
    ev = b.get("group_event")
    if isinstance(ev, dict):
        if "added_by" in ev and (ev.get("kind") != "member_added" or ev["added_by"] not in ("you", host)):
            out.append("group_event.added_by: only on member_added, and it is you or the host")
        if "removed_by" in ev and (
            ev.get("kind") != "member_left" or ev.get("reason") != "removed" or ev["removed_by"] not in ("you", host)
        ):
            out.append("group_event.removed_by: only on member_left with reason removed, and it is you or the host")
    return out


def cg_receive(m, ctx):
    """What the receiver checks against what it already holds (context). Returns plain messages (= drop + log)."""
    b, out = m.get("body") or {}, []
    g = b.get("group") if isinstance(b.get("group"), dict) else None
    if g:
        if ctx.get("receiver_role") in ("member", "phone") and m.get("from") != g.get("host"):
            out.append("G3: at a member or phone, from != group.host is always dropped (also for a known group)")
        if m.get("from") == g.get("host") and cg_store(m, ctx)[1] == "new":
            # any group creation counts: an explicit `created` or the first message seen from the host
            if ctx.get("open_groups_of_host", 0) >= CG_MAX_OPEN_GROUPS_PER_HOST:
                out.append("dropped: this host already has 20 open groups here")
            recent = [t for t in ctx.get("creations_recv_s", []) if ctx.get("now_s", 0) - t < 3600]  # receive times, not created_at
            if len(recent) >= CG_CREATED_PER_HOUR:
                out.append("dropped: this host is over 5 `created` events an hour")
        # The group key is (host, id): an id held under another host is a different group, never a conflict.
        o = b.get("origin")
        if isinstance(o, dict) and [g.get("host"), g.get("id"), o.get("id")] in [list(x) for x in ctx.get("seen_origins", [])]:
            out.append("duplicate: this (host, group.id, origin.id) was already stored")
    hs = ctx.get("host_state")
    if g and hs is not None and m.get("from") != g.get("host"):
        frm = m.get("from")
        if frm not in hs.get("members", []):
            out.append("dropped: not a current member (left, removed or never added)")
        if hs.get("closed"):
            out.append("dropped: the group is closed")
        rate = hs.get("last_minute", {}).get(frm, {})
        if rate.get("msgs", 0) >= CG_RATE["msgs_per_min"] or (m.get("type") == "file" and rate.get("files", 0) >= CG_RATE["files_per_min"]):
            out.append("dropped: member over its rate limit")
        if isinstance(b.get("mentions"), list) and any(x not in hs.get("members", []) for x in b["mentions"]):
            out.append("mentions: every named workspace is a current member (the host's list, not the sender's)")
        t = b.get("task")
        if isinstance(t, dict):
            if t.get("delegate") not in hs.get("delegates_sent", {}).get(frm, []):
                out.append("task.delegate is not a delegate the host sent to this member")
            old = hs.get("task_status", {}).get(t.get("delegate"))
            if old is not None:
                ro, rn = CG_TASK_RANK[old], CG_TASK_RANK.get(t.get("status"), -1)
                if rn < ro or (ro == 4 and t.get("status") != old):
                    out.append(f"task status may not go from {old} to {t.get('status')}")
    return out


def cg_parse_allow_answer(text):
    """Wire value is exact lowercase once|always|no. Old clients: trimmed, case-insensitive, single spaces:
    'Allow once', 'Always', 'Ignore', 'No'. Anything else: None (not an allow answer)."""
    if text in CG_ALLOW_OPTIONS:
        return text
    return CG_LEGACY_WORDS.get(" ".join(str(text).split()).casefold())


def cg_card(q, ctx, sender=None):
    """Phone approval card for a member's allow question: buttons only for the wire options; old wording -> 'Answer in Bank'."""
    if not (q.get("allow_question") is True and q.get("options") == CG_ALLOW_OPTIONS):
        return "answer_in_bank"
    shown = (ctx or {}).get("shown_in_group")
    if shown is not None:

        def key(r):  # same as chat_groups._ref_key: non-strings are invalid (None); stripped, lower-cased
            if not (isinstance(r, dict) and isinstance(r.get("host"), str) and isinstance(r.get("id"), str)):
                return None
            return r["host"].strip().lower(), r["id"].strip().lower()

        if key(q.get("group_ref")) is None or key(q.get("group_ref")) != key(shown):  # one group only
            return "answer_in_bank"
        members = (ctx or {}).get("group_members")
        if not isinstance(members, list) or sender not in members:  # unknown members: no buttons
            return "answer_in_bank"
    return "buttons"


def cg_store(m, ctx):
    """Receiver stores a group under (host, id). Returns (key, 'new'|'existing'); never a conflict between hosts."""
    g = m["body"]["group"]
    key = [g["host"], g["id"]]
    return key, ("existing" if key in [[k["host"], k["id"]] for k in ctx.get("known_groups", [])] else "new")


def cg_applied_after(m, ctx):
    """applied_seq after this message (see cg_order)."""
    od, seq = ctx["order"], m["body"]["group"]["seq"]
    out = cg_order(m, ctx)
    ap = od.get("applied_seq")
    if ap is None:
        ap = seq - 1  # first seen seq - 1; from_seq is display only, never trusted
    if out in ("apply", "skip_jump_and_apply"):
        return seq
    if out == "skip_gap_and_apply":
        # skip to just below the lowest buffered seq (or this one), apply the contiguous run
        have = sorted(set(od.get("buffered", [])) | {seq})
        cur = have[0]
        for x in have[1:]:
            if x == cur + 1:
                cur = x
            else:
                break
        return cur
    return ap


def cg_order(m, ctx):
    """Stateful checks (G9 task status, closed, membership) run in group.seq order (G12). Returns:
    apply | buffer | skip_jump_and_apply (jump > 1000 over applied_seq: applied_seq = seq - 1, log, apply; no per-seq gap entries, gaps are ranges) | skip_gap_and_apply (buffer of 50 full, or 10 min on the receiver clock since the earliest-received message still in the buffer (first_buffered_recv_s, recomputed after a partial flush): skip the gap,
    apply the contiguous run, late seqs below applied_seq count as old) | late_show_no_state (seq <= applied_seq:
    shown, but changes no state). Initial applied_seq = first seen seq - 1 (from_seq is never used). Time = the receiver's own clock (now_s, first_buffered_recv_s), never a message's created_at. None when no seq/context."""
    seq, od = ((m.get("body") or {}).get("group") or {}).get("seq"), ctx.get("order")
    if seq is None or od is None:
        return None
    ap = od.get("applied_seq")
    if ap is None:
        ap = seq - 1  # first seen seq - 1; from_seq is display only, never trusted
    if seq <= ap:
        return "late_show_no_state"
    if seq == ap + 1:
        return "apply"
    if seq - ap > CG_ORDER_MAX_JUMP:
        return "skip_jump_and_apply"
    if len(od.get("buffered", [])) >= CG_ORDER_BUFFER or (od.get("buffered") and od.get("now_s", 0) - od.get("first_buffered_recv_s", od.get("now_s", 0)) >= CG_ORDER_TIMEOUT_S):
        return "skip_gap_and_apply"
    return "buffer"


def cg_shown_as(m, ctx):
    """How a phone labels a copy. Only a host copy with by: you is 'You' (origin = a phone of its own account or the
    host's dashboard); any other ph_ is 'Other phone'. None when the message is not by: you."""
    b = m.get("body") or {}
    if b.get("by") != "you":
        return None
    o = b.get("origin") or {}
    g = b.get("group") or {}
    if m.get("from") != g.get("host"):
        return "Other phone"
    return "You" if o.get("from") == "dashboard" or o.get("from") in ctx.get("own_phones", []) else "Other phone"


def cg_phone_group(m, ctx):
    """True when a phone text joins the group: it goes to the host ticket and reply_to names a group copy the host
    sent to phones (the group composer always sets it). Otherwise it is a host-only note (rule G8)."""
    hs = ctx.get("host_state") or {}
    return (
        str(m.get("from")).startswith("ph_")
        and m.get("type") == "text"
        and m.get("ticket") == hs.get("ticket")
        and m.get("reply_to") in hs.get("group_copies", [])
    )


cg_dir = HERE / "vectors" / "chat-groups"
cg_files = sorted(cg_dir.glob("*.json"))
for f in cg_files:
    case = json.loads(f.read_text(encoding="utf-8"))
    m, ctx = case["message"], case.get("context") or {}
    errs = [e.message for e in V["message"].iter_errors(m)] + [e.message for e in V_CG.iter_errors(m)]
    errs += cg_rules(m, ctx) + cg_receive(m, ctx)
    exp = case.get("expect") or {}
    if "group_text" in exp and cg_phone_group(m, ctx) != exp["group_text"]:
        errs.append(f"phone text group_text expected {exp['group_text']}")
    if "shown_as" in exp and cg_shown_as(m, ctx) != exp["shown_as"]:
        errs.append(f"expected shown_as {exp['shown_as']}")
    if "order" in exp and cg_order(m, ctx) != exp["order"]:
        errs.append(f"expected order {exp['order']}, got {cg_order(m, ctx)}")
    if "applied_after" in exp and cg_applied_after(m, ctx) != exp["applied_after"]:
        errs.append(f"expected applied_seq {exp['applied_after']}, got {cg_applied_after(m, ctx)}")
    if "stored_as" in exp and (cg_store(m, ctx)[0] != exp["stored_as"] or cg_store(m, ctx)[1] != exp.get("store", "new")):
        errs.append(f"expected store {exp['stored_as']} {exp.get('store', 'new')}, got {cg_store(m, ctx)}")
    if "card" in exp and cg_card(m["body"], ctx, m.get("from")) != exp["card"]:
        errs.append(f"expected card {exp['card']}")
    for ans, want_ in (exp.get("parse") or {}).items():
        if cg_parse_allow_answer(ans) != want_:
            errs.append(f"parse {ans!r} expected {want_}")
    if "map" in exp:
        mp = exp["map"]
        if CG_ALLOW_MAP.get(cg_parse_allow_answer(mp["answer"])) != {k: v for k, v in mp.items() if k != "answer"}:
            errs.append("allow answer mapping differs from the table")
        ge = (m["body"].get("group_event") or {})
        if ge.get("kind") == "approved" and ge.get("mode") != mp.get("approved_mode"):
            errs.append("approved.mode must be the mapped value")
        if ge.get("kind") == "denied" and mp.get("status") != "denied":
            errs.append("denied event needs answer no")
    want = f.name.startswith("valid-")
    if bool(errs) == want:
        fails.append(f"vectors/chat-groups/{f.name}: expected {'valid' if want else 'invalid'}, got {errs[0] if errs else 'valid'}")
for prefix in ("valid-", "invalid-"):
    if not any(f.name.startswith(prefix) for f in cg_files):
        fails.append(f"vectors/chat-groups: needs at least one {prefix}* vector")

# The phone tests read copies of some vector files (the test bundle cannot reach this folder). A copy
# that is not the same file tests an older contract and stays green (ORCH-3693 added speech cases the
# copy never got), so every copy with a file of the same name here must be that file.
_phone_copies = HERE.parent / "mobile" / "OrchMobileTests" / "Fixtures"
for _copy in sorted(_phone_copies.glob("*.json")):
    _src = HERE / "vectors" / _copy.name
    if _src.exists() and _copy.read_bytes() != _src.read_bytes():
        fails.append(f"vectors/{_copy.name}: the phone copy in mobile/OrchMobileTests/Fixtures differs "
                     f"(copy the file there and run the phone tests)")

# Message envelope v1 (msgsig.md): the phone tests read a copy that must be the same file,
# and every case family the contract names is there. The behaviour itself runs in the three languages' tests.
_sig_path = HERE / "vectors" / "msgsig-v1.json"
_sig_copy = HERE.parent / "mobile" / "OrchMobileTests" / "Fixtures" / "msgsig-v1.json"
if not _sig_copy.exists() or _sig_copy.read_bytes() != _sig_path.read_bytes():
    fails.append("vectors/msgsig-v1.json: the phone copy in mobile/OrchMobileTests/Fixtures differs (run scripts/gen_msgsig_vectors.py)")
_sig = json.loads(_sig_path.read_text(encoding="utf-8"))
_sig_names = [c["name"] for c in _sig["messages"]]
for _fam in ("good_", "wrong_", "missing_", "changed_", "replayed", "redirected", "strict_", "field_", "envelope_"):
    if not any(n.startswith(_fam) for n in _sig_names):
        fails.append(f"vectors/msgsig-v1.json: no {_fam}* case")
if len(set(_sig_names)) != len(_sig_names):
    fails.append("vectors/msgsig-v1.json: duplicate case names")
if _sig["wycheproof"]["count"] != len(_sig["wycheproof"]["cases"]) or _sig["wycheproof"]["count"] < 200:
    fails.append("vectors/msgsig-v1.json: Wycheproof cases missing")

# orch-transcription API (transcription-api.md): every pair in vectors/transcription-api-v1.json against
# transcription-api.schema.json, the relay's reading of each POST /v1/transcribe answer, and the result key.
_tr_schema = json.loads((HERE / "transcription-api.schema.json").read_text(encoding="utf-8"))
_TR_AUDIO_TYPES = {"audio/m4a", "audio/x-m4a", "audio/mp4", "audio/aac", "audio/wav", "audio/x-wav", "audio/webm",
                   "audio/ogg", "audio/mpeg", "audio/flac"}


def tr_errors(defname, doc):
    v = Draft202012Validator({**_tr_schema, "$ref": f"#/$defs/{defname}"}, format_checker=FormatChecker())
    return list(v.iter_errors(doc))


# (method, path regex, {status: response $def}); 4xx/5xx use $defs/error.
TR_ROUTES = [
    ("GET", r"/v1/health", {200: "health"}),
    ("POST", r"/v1/transcribe(\?.*)?", {200: "transcribe_response"}),
    ("POST", r"/v1/jobs(\?.*)?", {202: "job_created"}),
    ("GET", r"/v1/jobs/j_[a-z0-9]{16}", {200: "job"}),
    ("POST", r"/v1/jobs/j_[a-z0-9]{16}/key", {200: "job_key_response"}),
    ("GET", r"/v1/jobs/j_[a-z0-9]{16}/result", {}),
    ("DELETE", r"/v1/jobs/j_[a-z0-9]{16}", {204: None}),
]


def tr_relay_reads(status, body):
    """Reference: what the relay makes of an answer to POST /v1/transcribe (relay/src/transcribe.rs SelfHosted)."""
    if status == 200:
        return {"transcript": {"text": (body.get("text") or "").strip(), "language": body.get("language"),
                               "duration": body.get("duration", 0.0)}}
    return {"error": {413: "too_large", 415: "unreadable", 422: "unreadable"}.get(status, "unavailable")}


def check_transcription():
    trv = json.loads((HERE / "vectors" / "transcription-api-v1.json").read_text(encoding="utf-8"))
    names = [x["name"] for x in trv["exchanges"] + trv["transcript_files"] + trv["must_fail"]]
    if len(set(names)) != len(names):
        fails.append("vectors/transcription-api-v1.json: duplicate names")
    seen = set()
    for ex in trv["exchanges"]:
        req, resp = ex["request"], ex["response"]
        label = f"vectors/transcription-api-v1 {ex['name']}"
        if ex.get("service") not in ("exact", "shape", "none"):
            fails.append(f"{label}: service must be exact, shape or none")
        route = next((r for r in TR_ROUTES if r[0] == req["method"] and re.fullmatch(r[1], req["path"])), None)
        if route is None:
            fails.append(f"{label}: {req['method']} {req['path']} is not a route of transcription-api.md")
            continue
        seen.add((route[0], route[1]))
        st = resp["status"]
        if st >= 400:
            defname = "error"
        elif st in route[2]:
            defname = route[2][st]
        else:
            fails.append(f"{label}: status {st} is not an answer of {req['method']} {req['path']}")
            continue
        if defname:
            for e in tr_errors(defname, resp["body"])[:1]:
                fails.append(f"{label}: {defname}: {e.message}")
        is_transcribe = route[1].startswith(r"/v1/transcribe")
        if is_transcribe != ("relay" in ex):
            fails.append(f"{label}: every POST /v1/transcribe pair needs `relay`, no other pair has one")
        elif is_transcribe and tr_relay_reads(st, resp["body"]) != ex["relay"]:
            fails.append(f"{label}: relay expected {tr_relay_reads(st, resp['body'])}, vector says {ex['relay']}")
    for st_ in (200, 401, 413, 415, 422, 429, 500, 503):
        if not any(x["request"]["path"].startswith("/v1/transcribe") and x["response"]["status"] == st_ for x in trv["exchanges"]):
            fails.append(f"vectors/transcription-api-v1: no POST /v1/transcribe pair answered {st_}")
    for m, rx, _ in TR_ROUTES[:5]:
        if (m, rx) not in seen:
            fails.append(f"vectors/transcription-api-v1: no pair for {m} {rx}")
    for tf in trv["transcript_files"]:
        for e in tr_errors("transcript_file", tf["file"])[:1]:
            fails.append(f"vectors/transcription-api-v1 {tf['name']}: {e.message}")
    for mf in trv["must_fail"]:
        if not tr_errors(mf["def"], mf["body"]):
            fails.append(f"vectors/transcription-api-v1 must_fail {mf['name']}: the schema lets it through")
    for rt in trv["relay_sends_types"]:
        if rt not in _TR_AUDIO_TYPES:
            fails.append(f"vectors/transcription-api-v1: the relay sends {rt}, which transcription-api.md does not take")

    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    def b64u(s):
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))

    for c in json.loads((HERE / "vectors" / "transcription-result-key-v1.json").read_text(encoding="utf-8"))["cases"]:
        got = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"orch-transcription result v1").derive(b64u(c["job_key_b64url"]))
        if got != b64u(c["result_key_b64url"]):
            fails.append(f"vectors/transcription-result-key-v1 {c['name']}: HKDF gives a different result key")


check_transcription()

for _fn in KINDS.values():
    _fn()
if fails:
    print("\n".join("FAIL " + f for f in fails))
    sys.exit(1)
print("contracts: ALL OK")
