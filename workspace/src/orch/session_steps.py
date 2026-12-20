"""What a helper did in its session, step by step, next to what it said (ORCH-3273, read-only).

The Chat of a live session showed only the words of the helper's answers; what it ran and what came out (a
pull request link, a publish link, a picture, a test result) was only in the terminal. This module reads the
same saved conversation as orch.session_history (the tool's own file, where the adapter says it is) and
gives back one timeline, oldest first:

    {"t": "turn", "id", "role": "user"|"helper", "text", "at"}
    {"t": "step", "id", "at", "tool", "words", "state": "running"|"ok"|"failed"|"unknown", "exit"?, "cmd"?,
     "out", "out_lines", "plus"?, "minus"?, "test"?: {"passed", "failed", "names"}, "found": [result, ...]}

A result is something the helper MADE or NAMED, picked by a program (no AI) from the whole output of its
step before the output is cut for showing:

    {"kind": "pr", "url"}           a pull request or issue it opened or named (gh pr create, orch ref add)
    {"kind": "link", "url"}         a link orch printed for sharing (orch publish, orch services share, ...)
    {"kind": "preview", "url"}      a page orch serves on this computer (orch services, a share)
    {"kind": "file", "ticket", "where": "artifacts"|"evidence", "name"}
                                  a file of a ticket's folder it wrote or added (never a file it only read)

Only http(s) links count; a file only as a ticket folder path (the dashboard serves it through its own file
pass, which checks the ticket and the folder again). Nothing is fetched, copied or stored: the dashboard
hides secrets on every text before it leaves the computer (orch_dashboard.sessiontalk).

Reading: whole records only, from the newest MAX_BYTES of the file (a bigger file says "earlier talk not
shown"), and a file read before is read only from where the last read stopped (the cache keeps the file's
identity, the offset and an unfinished last line; a replaced or shorter file is read again). The tool's
state is never guessed from printed words: a step failed when the tool says so (its error flag or exit
code); a step with no result yet is running while it is the newest thing, else unknown.
"""

from __future__ import annotations

import json
import re
import threading
from collections import OrderedDict, deque
from pathlib import Path

from orch import adapters, session_history

MAX_BYTES = 20 * 1024 * 1024  # the newest part of a transcript read
MAX_ITEMS = 4000  # turns and steps kept per file (the newest)
TURN_TEXT = 64 * 1024  # characters of one turn kept ("Show all" reads them)
HEAD_BYTES = 512  # bytes compared to see a file written again in place
SCAN = 1024 * 1024  # characters of one step's output the pick-up reads
HEAD = 20  # lines of a step's output shown first ...
TAIL = 20  # ... and last
KEEP = 256 * 1024  # characters of a step's shown output, a command or a turn kept before the dashboard hides
# secrets and cuts what it shows: every cut here ends at white space, so a key is never split in two halves
_FILES: OrderedDict[str, dict] = OrderedDict()
_FILES_MAX = 24
_LOCK = threading.Lock()

_ESC = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-_]|[\x00-\x08\x0b-\x1f\x7f]"
)
_URL = re.compile(r"https?://[^\s<>\"'`)\]}]+")
_PR = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/(?:pull|issues)/\d+")
_TFILE = re.compile(r"\.orch/tickets/(t_[a-z0-9]{6,16})/(artifacts|evidence)/([^\s\"'`<>|;&*?]+)")
_LOOP = re.compile(r"^https?://(?:127\.0\.0\.1|localhost|\[::1\]|[\w.-]+:\d{2,5})(?:[:/]|$)")
_READONLY = {
    "cat", "head", "tail", "less", "more", "sed", "grep", "rg", "ls", "wc", "file", "stat", "open", "diff",
    "find", "tree", "jq", "awk", "cut", "sort", "uniq", "echo", "printf", "test", "du", "df",
}  # fmt: skip
_TEST_CMD = re.compile(
    r"\bpytest\b|\bnode\s+--test\b|\bcargo\s+test\b|\bnpm\s+(?:run\s+)?test\b|\bgo\s+test\b"
)


# ---- reading the file ----


def read(agent: str, sid: str, environ: dict | None = None, root: Path | None = None) -> dict:
    """{found, items, cut} of one session: `cut` says the start of the talk was not read (a big file)."""
    hit = adapters.history_file(agent, sid, root, environ)
    if hit is None:
        return {"found": False, "items": [], "cut": False}
    f, lines = hit
    try:
        st = f.stat()
    except OSError:
        return {"found": False, "items": [], "cut": False}
    with _LOCK:
        c = _FILES.get(str(f))
        ident = (st.st_dev, st.st_ino)
        if (
            c is None
            or c["ident"] != ident
            or st.st_size < c["offset"]
            or st.st_size - c["offset"] > MAX_BYTES
            or (st.st_mtime_ns != c["mtime"] and _head(f) != c["head"])
        ):
            c = _new(ident, lines, st.st_size)
            c["head"] = _head(f)
        c["mtime"] = st.st_mtime_ns
        _FILES[str(f)] = c
        _FILES.move_to_end(str(f))
        while len(_FILES) > _FILES_MAX:
            _FILES.popitem(last=False)
        try:
            _grow(f, c, st.st_size)
        except OSError:
            return {"found": False, "items": [], "cut": False}
        return {"found": True, "items": _finish(list(c["items"])), "cut": c["cut"]}


def _head(f: Path) -> bytes:
    """The first bytes of the file: a file written again in place (same inode, same or larger size) starts
    differently, so the read so far no longer counts."""
    try:
        with f.open("rb") as fh:
            return fh.read(HEAD_BYTES)
    except OSError:
        return b""


def _new(ident, lines: str, size: int) -> dict:
    start = max(0, size - MAX_BYTES)
    return {
        "ident": ident,
        "lines": lines,
        "offset": start,
        "skip": start > 0,  # the first line read is the rest of a record: dropped
        "rest": b"",
        "items": deque(maxlen=MAX_ITEMS),
        "calls": {},
        "spend": {},  # ORCH-3275: message id -> (dollars, model) not yet given to an answer
        "costed": set(),  # message ids already given to an answer
        "cut": start > 0,
        "n": 0,
        "mtime": None,
        "head": b"",
    }


def _grow(f: Path, c: dict, size: int) -> None:
    if size <= c["offset"]:
        return
    with f.open("rb") as fh:
        fh.seek(c["offset"])
        data = c["rest"] + fh.read(size - c["offset"])
    c["offset"] = size
    parts = data.split(b"\n")
    c["rest"] = parts.pop()  # an unfinished last line waits for the next read
    if c["skip"] and parts:
        parts.pop(0)
        c["skip"] = False
    for raw in parts:
        try:
            ev = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            continue  # a broken or unknown record is skipped
        if isinstance(ev, dict):
            (_chat if c["lines"] == "chat" else _items)(c, ev)
    # a call whose step dropped out of the window is forgotten
    if len(c["calls"]) > MAX_ITEMS:
        keep = {id(x) for x in c["items"]}
        c["calls"] = {k: v for k, v in c["calls"].items() if id(v) in keep}


def _add(c: dict, item: dict) -> dict:
    c["n"] += 1
    item.setdefault("id", f"i{c['n']}")
    c["items"].append(item)
    return item


def _turn(c: dict, t: dict | None, key: str = "") -> None:
    if not t:
        return
    t = {"t": "turn", "role": t["role"], "text": cut_ws(t["text"], TURN_TEXT), "at": t.get("at")}
    if key:
        t["id"] = "u" + key[:40]
    _add(c, t)


def _spend(c: dict, m: dict) -> None:
    """What one assistant message cost at list price (orch.usage's table); each message id counts once."""
    from orch import usage

    u, mid = m.get("usage"), m.get("id")
    if not isinstance(u, dict) or not isinstance(mid, str) or mid in c["costed"]:
        return

    def n(k):
        v = u.get(k)
        return v if isinstance(v, int) and v > 0 else 0

    usd = usage._cost(
        m.get("model"),
        n("input_tokens"),
        n("cache_creation_input_tokens"),
        n("cache_read_input_tokens"),
        n("output_tokens"),
    )
    fam = usage.family(m.get("model"))
    c["spend"][mid] = (usd, "" if fam == "other" else fam)


def _cost_to(c: dict, turn: dict) -> None:
    """An answer gets the cost of the messages since the last answer ("cost": dollars, "model": family)."""
    if not c["spend"]:
        return
    usd = sum(v[0] for v in c["spend"].values())
    fams = [v[1] for v in c["spend"].values() if v[1]]
    c["costed"].update(c["spend"])
    if len(c["costed"]) > MAX_ITEMS * 4:
        c["costed"] = set(list(c["costed"])[-MAX_ITEMS:])
    c["spend"] = {}
    if usd > 0:
        turn["cost"] = round(usd, 4)
        if fams:
            turn["model"] = max(set(fams), key=fams.count)


def _full_text(content) -> str:
    return session_history._text(content)


# ---- "chat" lines: assistant tool_use blocks, user tool_result blocks ----


def _chat(c: dict, ev: dict) -> None:
    if ev.get("type") not in ("user", "assistant") or ev.get("isSidechain"):
        return
    m = ev.get("message")
    if not isinstance(m, dict):
        return
    at = ev.get("timestamp") if isinstance(ev.get("timestamp"), str) else None
    content = m.get("content")
    if ev["type"] == "assistant":
        _spend(c, m)
    if not ev.get("isMeta"):
        role = "user" if ev["type"] == "user" else "helper"
        text = _full_text(content).strip()
        if text and not (role == "user" and text.startswith(session_history._SKIP_START)):
            _turn(c, {"role": role, "text": text, "at": at}, str(ev.get("uuid") or ""))
            if role == "helper":
                _cost_to(c, c["items"][-1])
    if not isinstance(content, list):
        return
    for b in content:
        if not isinstance(b, dict):
            continue
        if ev["type"] == "assistant" and b.get("type") == "tool_use" and isinstance(b.get("id"), str):
            name = str(b.get("name") or "tool")
            inp = b.get("input") if isinstance(b.get("input"), dict) else {}
            c["calls"][b["id"]] = _add(c, _step_chat(b["id"], name, inp, at))
        elif ev["type"] == "user" and b.get("type") == "tool_result":
            s = c["calls"].get(b.get("tool_use_id"))
            if s is None:
                continue  # its call was before the window: an answer without a step is not shown
            out = _result_text(b.get("content"))
            image = isinstance(b.get("content"), list) and any(
                isinstance(x, dict) and x.get("type") == "image" for x in b["content"]
            )
            exit_ = _exit_of(out)
            failed = b.get("is_error") is True or (exit_ is not None and exit_ != 0)
            _done(s, out, failed, exit_, at, image)


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(x.get("text") or "") for x in content if isinstance(x, dict) and x.get("type") == "text"
        )
    return ""


def _base(p) -> str:
    return str(p or "").rstrip("/").split("/")[-1]


def _step_chat(cid: str, name: str, inp: dict, at) -> dict:
    s = {"t": "step", "id": "s" + cid[-40:], "at": at, "tool": name, "state": "running", "found": []}
    if name == "Bash":
        _shell(s, str(inp.get("command") or ""))
    elif name in ("Read", "NotebookRead"):
        s["words"] = "Read " + _base(inp.get("file_path") or inp.get("notebook_path"))
        s["path"] = str(inp.get("file_path") or "")
    elif name == "Write":
        p = str(inp.get("file_path") or "")
        s["words"] = "Wrote " + _base(p)
        s["plus"] = len(str(inp.get("content") or "").splitlines())
        s["path"] = p
        s["change"] = _change([("", str(inp.get("content") or ""))])
        s["found"] += _files_in(p)
    elif name in ("Edit", "MultiEdit", "NotebookEdit"):
        p = str(inp.get("file_path") or inp.get("notebook_path") or "")
        edits = inp.get("edits") if isinstance(inp.get("edits"), list) else [inp]
        s["words"] = "Edited " + _base(p)
        s["plus"] = sum(
            len(str(e.get("new_string") or "").splitlines()) for e in edits if isinstance(e, dict)
        )
        s["minus"] = sum(
            len(str(e.get("old_string") or "").splitlines()) for e in edits if isinstance(e, dict)
        )
        s["path"] = p
        s["change"] = _change(
            [
                (str(e.get("old_string") or ""), str(e.get("new_string") or ""))
                for e in edits
                if isinstance(e, dict)
            ]
        )
    elif name in ("Grep", "Glob"):
        s["words"] = "Searched for " + cut_ws(str(inp.get("pattern") or ""), 80)
    elif name == "WebFetch":
        s["words"] = "Read a web page " + _host(str(inp.get("url") or ""))
        if _URL.fullmatch(str(inp.get("url") or "")):
            s["url"] = cut_ws(str(inp["url"]), 2000)
    elif name == "WebSearch":
        s["words"] = "Searched the web for " + cut_ws(str(inp.get("query") or ""), 80)
    elif name.lower() in ("agent", "task"):  # the subagent tool (its name in lowercase: a key, no shown word)
        s["words"] = "Asked a second helper: " + cut_ws(str(inp.get("description") or ""), 80)
    elif name == "Skill":
        s["words"] = "Used the skill " + cut_ws(str(inp.get("skill") or ""), 60)
    elif name in ("TodoWrite", "TaskCreate", "TaskUpdate"):
        s["words"] = "Updated its task list"
    elif name == "ToolSearch":
        s["words"] = "Loaded tools"
    elif name.startswith("mcp__"):
        parts = name.split("__")
        s["words"] = "Used " + " ".join(p.replace("_", " ") for p in parts[1:3] if p)
    else:
        s["words"] = "Used " + cut_ws(name, 60)
    return s


def _change(edits: list[tuple[str, str]]) -> str:
    """What an edit changed, for "See change" in the Chat's Files and links (ORCH-4589): per edit the old
    lines with "- " and the new ones with "+ ", a line "@@" between edits. Cut at white space like every
    shown text (the dashboard hides secrets on the whole text before it cuts it again for showing)."""
    parts = []
    for old, new in edits:
        lines = ["- " + x for x in old.splitlines()] + ["+ " + x for x in new.splitlines()]
        if lines:
            parts.append("\n".join(lines))
    return cut_ws("\n@@\n".join(parts), KEEP)


def _host(url: str) -> str:
    m = re.match(r"https?://([^/:?#]+)", url)
    return m.group(1) if m else ""


# ---- "items" lines: function_call / custom_tool_call / local_shell_call and their outputs ----


def _items(c: dict, ev: dict) -> None:
    p = ev.get("payload")
    if ev.get("type") != "response_item" or not isinstance(p, dict):
        return
    at = ev.get("timestamp") if isinstance(ev.get("timestamp"), str) else None
    kind = p.get("type")
    if kind == "message":
        _turn(c, _items_turn(p, at), str(p.get("id") or ""))
        return
    cid = p.get("call_id") or p.get("id")
    if not isinstance(cid, str):
        return
    if kind in ("function_call", "custom_tool_call", "local_shell_call"):
        c["calls"][cid] = _add(c, _step_items(cid, p, at))
    elif kind in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
        s = c["calls"].get(cid)
        if s is None:
            return
        out = p.get("output")
        if isinstance(out, list):
            out = "\n".join(str(x.get("text") or "") for x in out if isinstance(x, dict))
        elif isinstance(out, dict):
            out = json.dumps(out)
        out = str(out or "")
        body, exit_ = _items_output(out)
        if exit_ is None and _STILL.search(out):
            return  # the command goes on in the background (the tool gives it a session): still running
        _done(s, body, exit_ is not None and exit_ != 0, exit_, at, False)


_STILL = re.compile(r"Process running with session ID \d+")


def _items_turn(p: dict, at) -> dict | None:
    role = {"user": "user", "assistant": "helper"}.get(p.get("role"))
    text = session_history._text(p.get("content")).strip()
    if not role or not text or (role == "user" and text.startswith(session_history._SKIP_START)):
        return None
    return {"role": role, "text": text, "at": at}


def _items_output(out: str) -> tuple[str, int | None]:
    """The printed output and the exit code of an "items" tool result (JSON with metadata, or plain text)."""
    try:
        v = json.loads(out)
    except ValueError:
        v = None
    if isinstance(v, dict):
        meta = v.get("metadata") if isinstance(v.get("metadata"), dict) else {}
        code = meta.get("exit_code", v.get("exit_code"))
        return str(v.get("output") or ""), code if isinstance(code, int) else None
    m = re.search(r'"exit_code"\s*:\s*(-?\d+)', out) or re.search(
        r"(?:Exit code:?|Process exited with code|Process exit code:?)\s*(-?\d+)", out
    )
    body = out
    o = re.search(r'"output"\s*:\s*"((?:[^"\\]|\\.)*)"', out)
    if o:
        try:
            body = json.loads('"' + o.group(1) + '"')
        except ValueError:
            pass
    elif "\nOutput:\n" in out:
        body = out.split("\nOutput:\n", 1)[1]
    return body, int(m.group(1)) if m else None


def _step_items(cid: str, p: dict, at) -> dict:
    s = {
        "t": "step",
        "id": "s" + cid[-40:],
        "at": at,
        "tool": str(p.get("name") or p.get("type")),
        "state": "running",
    }
    s["found"] = []
    name = str(p.get("name") or "")
    args: dict = {}
    raw = p.get("arguments")
    if isinstance(raw, str):
        try:
            args = json.loads(raw)
        except ValueError:
            args = {}
    elif isinstance(raw, dict):
        args = raw
    action = p.get("action") if isinstance(p.get("action"), dict) else {}
    cmd = args.get("cmd") or args.get("command") or action.get("command")
    if isinstance(cmd, list):
        cmd = cmd[-1] if len(cmd) >= 3 and cmd[1] in ("-lc", "-c") else " ".join(map(str, cmd))
    text_in = str(p.get("input") or "")
    if name == "apply_patch" or text_in.startswith("*** Begin Patch"):
        files = re.findall(r"^\*\*\* (?:Update|Add) File: (.+)$", text_in, re.M)
        s["words"] = (
            "Edited "
            + (", ".join(_base(x) for x in files[:3]) or "files")
            + (f" and {len(files) - 3} more" if len(files) > 3 else "")
        )
        s["plus"] = len(re.findall(r"^\+(?!\+\+)", text_in, re.M))
        s["minus"] = len(re.findall(r"^-(?!--)", text_in, re.M))
        for x in re.findall(r"^\*\*\* Add File: (.+)$", text_in, re.M):
            s["found"] += _files_in(x)
    elif isinstance(cmd, str) and cmd:
        _shell(s, cmd)
    elif name == "exec" and text_in:
        # a script that runs commands: its first command names the step
        cmds = [_unq(x) for x in re.findall(r'\bcmd\s*:\s*"((?:[^"\\]|\\.)*)"', text_in)]
        if cmds:
            _shell(s, cmds[0])
            if len(cmds) > 1:
                s["words"] += f" and {len(cmds) - 1} more"
                s["cmd"] = cut_ws("\n".join(cmds), KEEP)
        else:
            s["words"] = "Ran a script"
    elif name == "update_plan":
        s["words"] = "Updated its task list"
    elif name == "view_image":
        s["words"] = "Looked at " + _base(args.get("path"))
    else:
        s["words"] = "Used " + cut_ws(name or "a tool", 60)
    return s


def _unq(s: str) -> str:
    try:
        return json.loads('"' + s + '"')
    except ValueError:
        return s


# ---- one step's command, its result, and what came out ----


def _segments(cmd: str) -> list[str]:
    """The commands of a shell line, split at && || ; | and new lines outside quotes; comments and the rest of
    a here-document are left out."""
    out, buf, q, i = [], [], "", 0
    doc = None
    lines = cmd.split("\n")
    text = []
    for ln in lines:  # drop here-document bodies and comment lines
        if doc is not None:
            if ln.strip() == doc:
                doc = None
            continue
        if ln.lstrip().startswith("#"):
            continue
        m = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", ln)
        if m:
            doc = m.group(1)
        text.append(ln)
    cmd = "\n".join(text)
    while i < len(cmd):
        ch = cmd[i]
        if q:
            if ch == q:
                q = ""
            elif ch == "\\" and q == '"':
                buf.append(ch)
                i += 1
                ch = cmd[i] if i < len(cmd) else ""
            buf.append(ch)
        elif ch in "'\"":
            q = ch
            buf.append(ch)
        elif cmd.startswith(("&&", "||"), i) or ch in ";|\n":
            out.append("".join(buf))
            buf = []
            i += 2 if cmd.startswith(("&&", "||"), i) else 1
            continue
        else:
            buf.append(ch)
        i += 1
    out.append("".join(buf))
    return [x.strip() for x in out if x.strip()]


def _program(seg: str) -> list[str]:
    """The words of one command segment without leading assignments and an env/time/sudo prefix."""
    words = seg.split()
    while words and (
        re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0])
        or words[0] in ("env", "time", "sudo", "-i", "{", "(", "!")
    ):
        words.pop(0)
    return words


def _shell(s: dict, cmd: str) -> None:
    s["cmd"] = cut_ws(cmd, KEEP)
    segs = [
        x
        for x in _segments(cmd)
        if _program(x) and _program(x)[0] not in ("cd", "export", "set", "source", ".")
    ]
    head = _program(segs[0]) if segs else _program(cmd)
    if head[:2] == ["orch", "ask"]:  # ORCH-3275: what it did, in plain words (no ticket id)
        s["words"] = "Asked you a question on the ticket"
        return
    t = _TEST_CMD.search(cmd)
    if t:
        s["words"] = "Ran " + re.sub(r"\s+", " ", t.group(0)).replace("npm run test", "npm test")
        return
    if head and head[0] in ("for", "while", "if", "until", "case"):
        s["words"] = "Ran a small script"
        return
    shown = []
    for w in head:
        if (
            w.startswith("-")
            or "/" in w
            or "=" in w
            or w.startswith(("'", '"', "$", "<", ">"))
            or len(shown) >= 3
        ):
            break
        shown.append(w)
    if shown and shown[0] in ("uv", "npx", "python", "python3") and len(shown) > 1:
        shown = shown[:3]
    s["words"] = "Ran " + (" ".join(shown) or _base(head[0]) if head else "a command")


def _readonly(cmd: str) -> bool:
    if ">" in re.sub(r"2>&1|>\s*/dev/null|[<>]=|->|=>", "", cmd):
        return False
    progs = [_program(x)[0] for x in _segments(cmd) if _program(x)]
    progs = [p for p in progs if p not in ("cd", "export")]
    return bool(progs) and all(_base(p) in _READONLY for p in progs)


def _exit_of(out: str) -> int | None:
    m = re.match(r"\s*Exit code:?\s*(-?\d+)", out)
    return int(m.group(1)) if m else None


def _done(s: dict, out: str, failed: bool, exit_, at, image: bool) -> None:
    s["state"] = "failed" if failed else "ok"
    if exit_ is not None:
        s["exit"] = exit_
    s["end"] = at
    text = _ESC.sub("", cut_ws(out, SCAN))
    if image:
        s["image"] = True
    _pick(s, text)
    lines = text.splitlines()
    s["out_lines"] = len(lines)
    if len(lines) > HEAD + TAIL:
        lines = lines[:HEAD] + [f"… {len(lines) - HEAD - TAIL} lines not shown …"] + lines[-TAIL:]
    s["out"] = cut_ws("\n".join(lines), KEEP)


def cut_ws(text: str, n: int) -> str:
    """`text` cut to about `n` characters at white space, never inside a word (a key split in two would no
    longer look like a key to the scrub that runs later); "…" marks the cut."""
    if len(text) <= n:
        return text
    i = max(text.rfind(" ", 0, n), text.rfind("\n", 0, n), text.rfind("\t", 0, n))
    return (text[:i].rstrip() if i > 0 else "") + "…"


def _files_in(text: str) -> list[dict]:
    out = []
    for m in _TFILE.finditer(text):
        name = m.group(3).rstrip(".,:)")
        if name and ".." not in name.split("/") and not name.endswith("/"):
            out.append({"kind": "file", "ticket": m.group(1), "where": m.group(2), "name": name})
    return out


_PIC = re.compile(r"\.(?:png|jpe?g|gif|webp)$", re.I)
_ADDS = re.compile(r"\borch\s+(?:check\s+done|ticket\s+attach|ticket\s+artifacts-dir)\b")
_WRITES = re.compile(r"(?:>>?|\btee(?:\s+-a)?|--output(?:=|\s+)|\s-o\s+|--path(?:=|\s+))\s*['\"]?$")


def _made_files(low: str, cmd: str, out: str) -> list[dict]:
    """Ticket files a shell step added or wrote: what orch printed when it copied a file into the ticket, the
    target of a redirect, tee, cp or mv, an --output, and a picture a screenshot command named. A file it only
    read (cat, a script reading it) is not a result."""
    found = _files_in(out) if _ADDS.search(low) else []
    for m in _TFILE.finditer(cmd):
        before = cmd[: m.start()].rstrip()
        before = re.sub(r"[\w./~$-]*$", "", before).rstrip()  # the rest of an absolute path
        seg = _segments(cmd[: m.start()] + "x")[-1:] or [""]
        prog = (_program(seg[0]) or [""])[0]
        if _WRITES.search(before + " ") or _WRITES.search(before) or prog in ("cp", "mv", "install", "rsync"):
            found += _files_in(m.group(0))
        elif _PIC.search(m.group(3)) and prog not in _READONLY:
            found += _files_in(m.group(0))
    return found


def _pick(s: dict, out: str) -> None:
    """What the step made or named, from its command and its whole output (bounded), before the cut."""
    cmd = s.get("cmd") or ""
    found: list[dict] = s["found"]
    if cmd:
        low = " ".join(cmd.split())
        made_pr = re.search(r"\bgh\s+(?:pr|issue)\s+(?:create|ready)\b", low)
        names_pr = re.search(
            r"\borch\s+(?:ref\s+add|check\s+done)\b|\bgh\s+pr\s+(?:merge|edit)\b", low
        ) or any(r["take"] == "url" for a in _orch_calls(cmd) for r in _addon_notes(a))
        if made_pr:
            found += [{"kind": "pr", "url": u} for u in _PR.findall(out)]
        if names_pr or made_pr:
            found += [{"kind": "pr", "url": u} for u in _PR.findall(cmd)]
        if re.search(
            r"\borch\s+(?:publish|services\s+(?:share|add|start|restart)|dashboard\s+share|start)\b", low
        ):
            for u in _URL.findall(out):
                u = u.rstrip(".,:;")
                if _PR.match(u):
                    continue
                found.append({"kind": "preview" if _LOOP.match(u) else "link", "url": u})
        if s["state"] == "ok" and not _readonly(cmd):
            found += _made_files(low, cmd, out)
        t = _test(out) if _TEST_CMD.search(cmd) else None
        if t:
            s["test"] = t
    elif s.get("image") and s.get("path"):
        found += _files_in(s["path"])  # a picture of the ticket's folder it looked at
    if cmd:
        n = _note(cmd, s, out)
        if n:
            s["note"] = n
    seen, keep = set(), []
    for r in found:
        k = r.get("url") or (r.get("ticket"), r.get("where"), r.get("name"))
        if k not in seen:
            seen.add(k)
            keep.append(r)
    s["found"] = keep[:24]


def _test(out: str) -> dict | None:
    """The test runner's own summary: passed and failed counts and the failing names (pytest, node, cargo)."""
    passed = failed = None
    names: list[str] = []
    for line in out.splitlines():
        ln = line.strip().strip("=").strip()
        if re.search(r"\bin [\d.]+s\b", ln) and re.search(r"\d+ (?:passed|failed|errors?)\b", ln):
            passed = sum(int(x) for x in re.findall(r"(\d+) passed", ln))
            failed = sum(int(x) for x in re.findall(r"(\d+) (?:failed|errors?)\b", ln))
        m = re.match(r"^(?:ℹ |# )(pass|fail) (\d+)$", ln)
        if m:
            if m.group(1) == "pass":
                passed = int(m.group(2))
            else:
                failed = int(m.group(2))
        m = re.match(r"^test result: \w+\. (\d+) passed; (\d+) failed", ln)
        if m:
            passed = (passed or 0) + int(m.group(1))
            failed = (failed or 0) + int(m.group(2))
        m = re.match(r"^(?:FAILED|ERROR) (\S+)", ln) or re.match(r"^not ok \d+ - (.+)$", ln)
        m = m or re.match(r"^test (\S+) \.\.\. FAILED$", ln)
        if m and len(names) < 10:
            names.append(cut_ws(m.group(1), 200))
    if passed is None and failed is None:
        return None
    return {"passed": passed or 0, "failed": failed or 0, "names": names}


# ---- what kind of step it was, for the Chat's own widgets (ORCH-3275) ----
# A step can carry one note: {"kind": ...} picked by a program from its command and its whole output (no AI):
#   refused   {"why"}: orch said no (an orch command printed "Refused: ...", or its before-tool check)
#   handover  {"ticket"}: the helper wrote its handover (orch ticket summary)
#   ticket    {"what": "made"|"moved"|"answered", "ticket"?, "title"?, "to"?}: it made or changed a ticket
#   review    {"by", "findings": [{"sev": "high"|"medium"|"low", "text", "file"?, "fixed"?}]}: 2nd opinion
#   push      {"branch", "new"?}: it pushed commits
#   sent      {"to"}: it sent a message to another workspace
#   secret    {"ok"}: it ran the secret check on a text (ok False: the check stopped the text)
# An add-on's own commands get their note from its manifest (chat_notes in contracts/addon-manifest.md):
#   <kind>    {"url"}: the pull request link among its words; {"text"}: its first word that is no flag (exit 0
#             only); {"why"}: the output line that holds the manifest's `line` (any exit)
#   (a review finding's "fixed": the file it names was edited after it, so likely fixed, not proven)
# Each note also keeps "src": the whole command or output line its texts were taken from. The dashboard
# hides secrets on that whole text and drops the note's texts when anything in it was hidden (a key next to
# its label would no longer look like one once cut out), then leaves "src" out.
_REFUSED = re.compile(r"^\s*Refused:\s*(.+)$", re.M)
_HOOK_NO = re.compile(
    r"(\S+ is a protected machine \(production\)[^\n]*|This would start [^\n]* on this computer\.[^\n]*)"
)
_SEVW = r"(critical|blocker|high|major|medium|moderate|minor|low|nit|p[0-3])"
_SEV = re.compile(  # "1. **High** - text", "[Medium] text", "- Low: text", "Severity: high — text"
    r"^\s*(?:[-*•]|\d+[.)])?\s*(?:severity\s*:\s*)?"
    r"(?:(?:\*\*|\[|\()\s*" + _SEVW + r"\s*(?:\*\*|\]|\))\s*[:\-–—)]*|" + _SEVW + r"\s*[:\-–—)]+)\s*(.+)$",
    re.I,
)
_SEV_OF = {"critical": "high", "blocker": "high", "high": "high", "major": "high", "p0": "high", "p1": "high",
           "medium": "medium", "moderate": "medium", "p2": "medium",
           "minor": "low", "low": "low", "nit": "low", "p3": "low"}  # fmt: skip
_FILEREF = re.compile(r"([\w./-]+\.[A-Za-z]{1,6}):\d+")
_KEY = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d+)\b")
_TID = re.compile(r"\bt_[a-z0-9]{6,16}\b")


def _args(seg: str) -> list[str]:
    import shlex

    try:
        return shlex.split(seg)
    except ValueError:
        return seg.split()


def _orch_calls(cmd: str) -> list[list[str]]:
    """The argument lists of every `orch ...` command in a shell line (after the word orch)."""
    out = []
    for seg in _segments(cmd):
        words = _args(seg)
        while words and (
            re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]) or words[0] in ("env", "time", "{", "(", "!")
        ):
            words.pop(0)
        if words and _base(words[0]) == "orch":
            out.append(words[1:])
    return out


def _first_free(words: list[str]) -> str:
    """The first word that is no flag (and not a flag's value)."""
    skip = False
    for w in words:
        if skip:
            skip = False
            continue
        if w.startswith("--"):
            skip = "=" not in w and w not in ("--json", "--first", "--yes")
            continue
        if w.startswith("-") and len(w) > 1:
            continue
        return w
    return ""


def _findings(out: str) -> list[dict]:
    got = []
    for line in out.splitlines():
        m = _SEV.match(line)
        if not m:
            continue
        sev, body = (m.group(1) or m.group(2)), m.group(3)
        text = re.sub(r"\*\*|`", "", body).strip(" -–—:")
        if len(text) < 8:
            continue
        f = {"sev": _SEV_OF[sev.lower()], "text": cut_ws(text, 400), "line": line}
        r = _FILEREF.search(body)
        if r:
            f["file"] = r.group(1)
        got.append(f)
        if len(got) >= 20:
            break
    return got


def _reviewer(low: str) -> str | None:
    """Who gave a second opinion in a command: a built-in agent tool's one-shot run ("<tool> exec"), a
    script that calls a vendor's API on credit ("<vendor>-api-run"), or orch review. The tool names come
    from the adapters."""
    for name in adapters.builtin_names():
        if name != "generic" and re.search(rf"\b{re.escape(name)}\s+exec\b", low, re.I):
            try:
                return adapters.load(name)["label"]
            except Exception:
                return name
    m = re.search(r"\b([a-z]+)-api-run\b", low, re.I)
    if m:
        vendor = m.group(1).lower()
        return {"openai": "OpenAI"}.get(vendor, vendor.capitalize()) + " API credit"
    return "orch review" if re.search(r"\borch\s+review\b", low) else None


_NOTES: dict = {"at": float("-inf"), "rows": []}
_NOTES_TTL = 30.0  # seconds the installed add-ons' chat_notes are kept before they are read again


def _chat_notes() -> list[dict]:
    """The installed add-ons' chat_notes (orch.addons), read again at most every _NOTES_TTL seconds."""
    import time

    from orch import addons

    now = time.monotonic()
    if now - _NOTES["at"] > _NOTES_TTL:
        try:
            _NOTES["rows"] = addons.chat_notes()
        except Exception:  # a broken add-on setup never breaks the Chat: its commands just get no note
            _NOTES["rows"] = []
        _NOTES["at"] = now
    return _NOTES["rows"]


def _addon_notes(a: list[str]) -> list[dict]:
    """The chat_notes whose command the words after `orch` start with."""
    return [r for r in _chat_notes() if a[: len(r["argv"])] == r["argv"]]


def _addon_note(r: dict, a: list[str], ok: bool, out: str, cmd: str) -> dict | None:
    rest = a[len(r["argv"]) :]
    if r["take"] == "line":
        m = re.search(rf"^.*{re.escape(r['line'])}.*$", out, re.M | re.I)
        if m:
            return {"kind": r["kind"], "why": cut_ws(m.group(0).strip(), 300), "src": m.group(0)}
        return None
    if not ok:
        return None
    if r["take"] == "url":
        u = next((w for w in rest if _PR.match(w)), "")
        return {"kind": r["kind"], "url": _PR.match(u).group(0), "src": cmd} if u else None
    t = _first_free(rest)
    return {"kind": r["kind"], "text": cut_ws(t, 300), "src": cmd} if t else None


def _note(cmd: str, s: dict, out: str) -> dict | None:
    calls = _orch_calls(cmd)
    ok = s["state"] == "ok"
    no = _REFUSED.search(out) if calls else None
    hook = _HOOK_NO.search(out) if s["state"] == "failed" else None
    if no or hook:
        why = (no.group(1) if no else hook.group(1)).strip()
        return {"kind": "refused", "why": cut_ws(why, 400), "src": (no or hook).group(0)}
    low = " ".join(cmd.split())
    by = _reviewer(low) if ok else None
    if by:
        f = _findings(out)
        if f:
            return {"kind": "review", "by": by, "findings": f, "src": "\n".join(x.pop("line") for x in f)}
    for a in calls:
        head = a[:2]
        for r in _addon_notes(a):
            n = _addon_note(r, a, ok, out, cmd)
            if n:
                return n
        if not ok:
            continue
        if head == ["ticket", "summary"]:
            return {"kind": "handover", "ticket": _first_free(a[2:]), "src": cmd}
        if head == ["ticket", "new"]:
            n = {"kind": "ticket", "what": "made", "title": cut_ws(_first_free(a[2:]), 200), "src": cmd}
            k = _KEY.search(out) or _TID.search(out)
            if k:
                n["ticket"] = k.group(0) if k.re is _TID else k.group(1)
            return n
        if head == ["ticket", "status"]:
            rest = [w for w in a[2:] if not w.startswith("-")]
            if len(rest) >= 2:
                return {"kind": "ticket", "what": "moved", "ticket": rest[0], "to": rest[1], "src": cmd}
        if a[:1] == ["answer"]:
            t = _first_free(a[1:])
            if t:
                return {"kind": "ticket", "what": "answered", "ticket": t, "src": cmd}
        if head == ["relay", "send"]:
            to = _first_free(a[2:])
            if to:
                return {"kind": "sent", "to": cut_ws(to, 80), "src": cmd}
    for a in calls:
        if a[:2] == ["secret", "scan"]:
            return {"kind": "secret", "ok": ok, "src": cmd}
    if ok and re.search(r"(?:^|[;&|(\s])git\s+push\b(?!.*--dry-run)", low):
        m = re.findall(
            r"^\s*[*+!\- ]?\s*(\[new branch\]|[0-9a-f]{7,}\.\.\.?[0-9a-f]{7,})?\s*\S+\s+->\s+(\S+)", out, re.M
        )
        src = cut_ws(out, KEEP)  # the branch is cut from the output: the dashboard hides it with the output
        if m:
            new = {"new": True} if m[-1][0] == "[new branch]" else {}
            return {"kind": "push", "branch": m[-1][1], **new, "src": src}
        if "Everything up-to-date" not in out:
            return {"kind": "push", "branch": "", "src": src}
    return None


def _fixed(items: list[dict]) -> None:
    """A second opinion's finding that names a file counts as fixed once a later step edited that file."""
    for i, it in enumerate(items):
        n = it.get("note") if it["t"] == "step" else None
        if not n or n.get("kind") != "review":
            continue
        later = [
            str(x.get("path") or "")
            for x in items[i + 1 :]
            if x["t"] == "step" and x.get("state") == "ok" and x.get("tool") in ("Edit", "MultiEdit", "Write")
        ]
        fs = []
        for f in n["findings"]:
            f = dict(f)
            if f.get("file") and any(
                p.endswith("/" + f["file"].lstrip("./")) or p == f["file"] for p in later
            ):
                f["fixed"] = True
            fs.append(f)
        it["note"] = {**n, "findings": fs}


def _finish(items: list[dict]) -> list[dict]:
    """Copies, with a step that never got its result marked unknown once something newer has one."""
    out = []
    later = False
    for it in reversed(items):
        x = dict(it)
        if x["t"] == "step":
            if x["state"] == "running" and later:
                x["state"] = "unknown"
            if x["state"] != "running":
                later = True
            x["found"] = list(x.get("found") or [])
        else:
            if x["role"] == "helper":
                later = True
        out.append(x)
    out.reverse()
    _fixed(out)
    return out
