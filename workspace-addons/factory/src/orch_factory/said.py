"""What a Factory command says without `--json` (ORCH-6599): plain words, then the next step. `--json` prints the same
answer as data. A helper or another workspace wrote many of these texts: every one goes through render.clean, so no
control character reaches the terminal."""

from .render import clean

SHIPPED = {"done": "The order is done.", "review": "The order is in Review: a person finishes it."}


def _n(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def value(v) -> str:
    """One field in words: never brackets and quotes of a program."""
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, dict):
        return ", ".join(f"{k} {value(x)}" for k, x in v.items())
    if isinstance(v, list | tuple):
        if any(isinstance(x, dict) for x in v):
            return "".join(f"\n  - {value(x)}" for x in v)
        return ", ".join(map(value, v)) or "-"
    return clean(v, None)


def fields(result: dict) -> str:
    return "\n".join(f"{k}: {value(v)}" for k, v in result.items())


def orders(rows: list[dict]) -> str:
    if not rows:
        return 'No orders yet.\nNext: orch factory idea "<title>"'
    lines = []
    for o in rows:
        line = f"{o['order']}  {value(o.get('stage') or '-')}  {value(o.get('title') or '')}"
        if o.get("broken"):
            line += f"  (problem: {value(o['broken'])})"
        elif o.get("questions"):
            line += f"  ({_n(len(o['questions']), 'open question', 'open questions')})"
        lines.append(line)
    return "\n".join([*lines, "Next: orch factory show <order>"])


def show(o: dict) -> str:
    lines = [f"{o['order']}  {value(o.get('title') or '')}", f"stage: {value(o.get('stage'))}"]
    if o.get("proposal"):
        lines.append(f"proposal: {o['proposal']}")
    lines.append(f"started: {'yes' if o.get('started') else 'no'}")
    for q in o.get("questions") or []:
        options = " / ".join(map(value, q.get("options") or []))
        lines.append(
            f"question {q['id']}: {value(q.get('text') or '')}" + (f" ({options})" if options else "")
        )
    return "\n".join([*lines, f"Next: orch factory next {o['order']}"])


def needs(rows: list[dict]) -> str:
    if not rows:
        return "Nothing waits for you in Factory.\nNext: orch factory list"
    lines = [
        f"{value(r['title'])}: {value(r['text'])}" + (f"\n  {r['cli']}" if r.get("cli") else "") for r in rows
    ]
    return "\n".join([*lines, "Next: open them on the Factory page"])


def reconcile(result: dict) -> str:
    rows = result["orders"]
    bad = [f"{o['order']}: {value(p)}" for o in rows for p in o["problems"]]
    first = f"{_n(len(rows), 'order', 'orders')} checked, {_n(len(bad), 'problem', 'problems') if bad else 'no problems'}."
    return "\n".join([first, *bad, "Next: orch factory list"])


def watcher(cmd: str, result: dict) -> str:
    if cmd == "stop":
        if result["stopped"]:
            return "Factory is stopped.\nStart it again: orch factory start"
        if result.get("note"):
            return f"{result['note']}\nNext: orch factory status"
        return "Factory was not running.\nStart it again: orch factory start"
    if result["running"]:
        return "Factory runs in the background.\nNext: orch factory list"
    return "Factory is not running in the background.\nNext: orch factory start"


def _version(path) -> str:
    return str(path or "").replace("\\", "/").rsplit("/v", 1)[-1].removesuffix(".md")


def words(cmd: str, r) -> str:
    """The answer of one command (never start, stop and status of the watcher: watcher())."""
    if cmd in ("list", "view"):
        return orders(r)
    if cmd == "show":
        return show(r)
    if cmd == "needs":
        return needs(r)
    if cmd == "reconcile":
        return reconcile(r)
    o = r.get("order")
    if cmd == "idea":
        if r.get("draft") is None:
            return f"{o} is already a Factory order.\nNext: orch factory show {o}"
        return f"{o} is a Factory order now, with version 1 of its draft.\nNext: read it on the Factory page"
    if cmd == "draft":
        return f"Version {_version(r['draft'])} of the draft is ready.\nNext: read it on the Factory page"
    if cmd == "propose":
        return f"The plan of {o} is ready.\nNext: a person presses Start on the Factory page"
    if cmd == "autopilot":
        return f"The autopilot of {o} is proposed.\nNext: a person answers it on the Factory page"
    if cmd == "change":
        return f"The change of {o} is proposed.\nNext: a person answers it on the Factory page"
    if cmd == "stop":
        return f"The review of {o} is ready.\nNext: a person answers it on the Factory page"
    if cmd == "ship":
        return f"{SHIPPED.get(r.get('status'), 'The order is shipped.')}\nNext: orch factory list"
    if cmd == "tiny":
        return (
            f"Small change kept: {_n(r['count'], 'change', 'changes')} so far, "
            f"{_n(r['minutes'], 'minute', 'minutes')} in all.\nNext: orch factory next {o}"
        )
    if cmd == "decide":
        return f"Decided {r['q']}: {value(r['answer'])}.\nNext: orch factory next {o}"
    if cmd == "crew":
        if "created" in r:
            first = f"{r['ticket']} {'is the new ticket' if r['created'] else 'was already the ticket'} of task {value(r['task'])}."
            return f"{first}\nNext: orch factory crew start {o} {value(r['task'])}"
        return f"Task {value(r['task'])} is started on {r['ticket']}.\nNext: orch factory next {o}"
    if cmd == "ask":
        said = f" {value(r['said'])}" if r.get("said") else ""
        return f"Asked the other workspace about {o}.{said}\nNext: orch factory show {o}"
    if cmd == "act":
        return value(r["text"]) if r.get("text") else f"Done.\nNext: orch factory show {o}"
    return fields(r)  # next: its fields are the next step
