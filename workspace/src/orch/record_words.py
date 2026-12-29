"""What `orch record …` and `orch job list|show` say to a person (ORCH-6599). `--json` keeps the contract
shapes; here are the same answers in words, each with its next step. A helper wrote the texts: one line each,
no control characters."""

from orch.net import when
from orch.refs import one_line


def event(e: dict) -> str:
    out = e.get("outcome") or {}
    how = (
        f"  (failed: {one_line(str(out.get('error') or 'no reason given'), 120)})"
        if out.get("ok") is False
        else ""
    )
    who = e.get("ticket") or e["run"]
    return f"{when(e['at'])}  {who}  {one_line(str(e.get('text') or e['kind']), 160)}{how}"


def stream_line(line: dict) -> str | None:
    """One line of `orch record tail`; None for the ones only a program needs."""
    if line["type"] == "event":
        return event(line["event"])
    if line["type"] == "unavailable":
        return f"{line.get('run') or 'The record'}: {line['message']}"
    return None


def _problems(rows: list[dict]) -> list[str]:
    return [f"{p.get('run') or 'The record'}: {p['message']}" for p in rows]


def query(page: dict) -> str:
    if "items" not in page:  # --detail: one step's stored text is for programs
        return "This step has stored details. Read them with --json.\nNext: orch activity"
    lines = [event(e) for e in page["items"]] or ["Nothing is recorded for this."]
    lines += _problems(page["unavailable"])
    more = f"older lines: orch record query --after {page['next']}" if page["next"] else "orch record counts"
    return "\n".join([*lines, f"Next: {more}"])


def counts(c: dict) -> str:
    runs, tickets = c["runs"], c["tickets"]
    lines = [
        f"{c['from']} to {c['to']}: {runs} {'session' if runs == 1 else 'sessions'} on "
        f"{tickets} {'ticket' if tickets == 1 else 'tickets'}."
    ]
    used = sorted((i for i in c["items"] if i["uses"]), key=lambda i: (-i["uses"], i["kind"], i["name"]))
    for i in used[:20]:
        failed = f", {i['failed']} failed" if i["failed"] else ""
        lines.append(f"{i['uses']:>6}  {i['kind']} {one_line(i['name'], 80)}{failed}")
    if len(used) > 20:
        lines.append(f"        and {len(used) - 20} more, all of them with --json")
    return "\n".join([*lines, *_problems(c["unavailable"]), "Next: orch record query"])


def settings(s: dict) -> str:
    lines = [f"Kept for {s['keep_days']} days, at most {s['max_mb']} MB."]
    if s.get("message"):
        lines.append(s["message"])
    else:
        word = "session" if s["runs"] == 1 else "sessions"
        lines.append(f"Now: {s['runs']} {word}, {s['record_mb'] + s['detail_mb']} MB.")
    return "\n".join([*lines, "Next: change it with orch config set insights.keep_days <days>"])


def deleted(d: dict) -> str:
    n = d["deleted"]
    return (
        f"Deleted the stored details of {n} {'session' if n == 1 else 'sessions'} of {d['ticket']}. "
        "The lines and counts stay.\nNext: orch record settings"
    )


def _job(j: dict) -> str:
    if j["status"] != "ok":
        return f"{j['job']}  {one_line(str(j.get('message') or j['status']), 160)}"
    p = j.get("progress") or {}
    far = ""
    if "done" in p:
        of = f" of {p['total']:g}" if p.get("total") is not None else ""
        far = f", {p['done']:g}{of}{' ' + one_line(p['unit'], 30) if p.get('unit') else ''}"
    title = one_line(j.get("title") or "", 120)
    return f"{j['job']}  {j['state']}{far}  {title}  ({j['ticket']}, {when(j['last_at'])})"


def jobs(rows: list[dict]) -> str:
    if not rows:
        return "No jobs here yet. A helper reports a long job while it works.\nNext: orch run list"
    return "\n".join([*map(_job, rows), "Next: orch job show <job>"])


def _entry(e: dict) -> str:
    what = e.get("text") or e.get("summary") or e.get("label") or e.get("title") or e.get("name") or ""
    if e["type"] == "progress":
        what = f"{e['done']:g}{' of ' + format(e['total'], 'g') if e.get('total') is not None else ''} {what}"
    state = e.get("state") or e.get("status") or ""
    return f"{when(e['at'])}  {' '.join(x for x in (e['type'], state, one_line(str(what), 160)) if x)}"


def job(got: dict) -> str:
    j = got["job"]
    return "\n".join(
        [_job({"status": "ok", **j}), *map(_entry, got["events"]), f"Next: orch ticket show {j['ticket']}"]
    )
