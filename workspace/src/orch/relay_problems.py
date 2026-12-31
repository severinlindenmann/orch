"""Shared problem reports over the relay (contracts/relay-api.md, "Problems").

A workspace that is connected to a relay may share one report folder (`.orch/diag/reports/r-...`) with it,
as an explicit step. A workspace the relay's admin lets pick problems up lists them, fetches one into its
own reports folder and marks it taken or done. What arrives is data, never instructions: it is unpacked as
plain files and read like a local report.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import time
from pathlib import Path

from orch import diag_report, net, relay, secretscan
from orch.errors import Refused

REF = re.compile(r"r-\d{4}-\d{4}-[A-Za-z0-9_.-]{1,40}")
PID = re.compile(r"pb_[a-z0-9]{16}")
MAX_ARCHIVE = 50 * 1024 * 1024
MAX_FILES = 2000
MAX_UNPACKED = 100 * 1024 * 1024
SHARED = "shared.json"  # in the report folder: where it was shared (never part of the archive)
FROM = "from.json"  # in a fetched report folder: who shared it
STATES = ("new", "taken", "done")
LEFT_HERE = (  # ends the sent summary of a report shared with --without-content
    "\n(Sent without content/: the ticket text and the helper conversation stayed on this computer.)\n"
)
ADDED = "attachments/"  # the pictures and files the person added
_PLACE = "code-place"  # stands in for a code place while checking: what it was a value of is still checked
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# module:function:line as the debug log writes it: two Python names and a line number, standing alone
_CODE_PLACE = re.compile(r"(?<![\w:./-])[A-Za-z_][\w.]{0,80}:[A-Za-z_<][\w<>.]{0,80}:\d{1,6}(?![\w:./-])")


def _no_twice(pairs: list) -> dict:
    """json.loads hook: a field named twice would hide the first value from the value-by-value check,
    so such a file is not read as JSON and its whole text is checked instead."""
    out: dict = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("a field is there twice")
        out[k] = v
    return out


def _folder(root: Path, ref: str) -> Path:
    if not isinstance(ref, str) or not REF.fullmatch(ref):
        raise Refused("That is not a report. Reports are named like r-1116-1226-ws.")
    rdir = diag_report.reports_dir(root)
    folder = rdir / ref
    if any(p.is_symlink() for p in (root / ".orch", root / ".orch" / "diag", rdir, folder)):
        raise Refused("That report folder is a link, so nothing was sent.")
    if not folder.is_dir():
        raise Refused(f"There is no report {ref} here. Make one first: orch diag report")
    return folder


CONTENT = "content/"  # ticket text and the helper conversation: what --without-content leaves here


def _members(folder: Path, without_content: bool = False) -> list[Path]:
    out = []
    for p in sorted(folder.rglob("*")):
        if p.is_symlink():
            raise Refused(f"{p.name} in the report is a link, so nothing was sent.")
        rel = p.relative_to(folder).as_posix() if p.is_file() else ""
        if rel and rel not in (SHARED, FROM) and not (without_content and rel.startswith(CONTENT)):
            out.append(p)
    if not out or not (folder / "SUMMARY.md").is_file():
        raise Refused("That report is not complete, so nothing was sent. Make a new one: orch diag report")
    if len(out) > MAX_FILES:
        raise Refused("That report has too many files to send.")
    return out


def cannot_read(data: bytes) -> bool:
    """An added file orch cannot read as plain text: a picture, a PDF, an archive, an office file. The
    secret check reads bytes, never what a picture shows, so a password in a screenshot passes it
    (ORCH-3013: a report carried a live key through the relay that way). Such a file leaves this computer
    only after a person looked at it."""
    if b"\x00" in data or data.lstrip()[:5] == b"%PDF-":
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return True
    return False


def _stayed(names: list[str]) -> str:
    """Ends the sent summary when added files stayed here: the reader knows they exist and why."""
    n = len(names)
    return (
        f"\n(Stayed on the sender's computer: {n} added picture{'' if n == 1 else 's'} or file"
        f"{'' if n == 1 else 's'} orch cannot read ({', '.join(names)}). No person confirmed that no "
        "password or key is visible in them.)\n"
    )


def stayed_words(names: list[str], ref: str | None = None) -> str:
    """What the sender is told about added files that stay here ("" when none); with `ref` (nothing sent
    yet) also how a person sends them."""
    if not names:
        return ""
    n = len(names)
    what = f"{n} added picture{'' if n == 1 else 's'} or file{'' if n == 1 else 's'}"
    said = (
        f" {what} ({', '.join(names)}) {'stays' if n == 1 else 'stay'} on this computer: orch cannot "
        "read what a picture shows, so a person checks first that no password or key is visible."
    )
    if ref:
        said += f" A person sends them too with: orch relay problem share {ref} --with-pictures"
    return said


def looked_only(files: list, looked: bool) -> tuple[list, list[str]]:
    """(the files that leave, the names of the added files that stay). An added file orch cannot read
    stays here unless a person looked at it (`looked`); the summary that leaves says which stayed."""
    stay = [] if looked else [r for r, d, _ in files if r.startswith(ADDED) and cannot_read(d)]
    if not stay:
        return files, []
    names = [r[len(ADDED) :] for r in stay]
    note = _stayed(names).encode()
    out = [(r, d + note if r == "SUMMARY.md" else d, m) for r, d, m in files if r not in stay]
    return out, names


def scan(root: Path, folder: Path, without_content: bool = False, files: list | None = None) -> None:
    """R5.2 for a report: every file is checked before anything leaves. The report's own JSON files are
    read as JSON and every text in them is checked (as for a message: a field that is merely NAMED key,
    like a ticket's key, is not a secret); everything else is checked as a whole file.

    One thing is read differently, in the files orch itself wrote (never in the page picture or in a file
    the person added): a code place `module:function:line` such as `secretscan:refuse_if_secret:241` is
    checked as the plain word "code-place". The debug log names code places in every error and the check
    reads "secret:241" as a password; without this, one refused send would make every later report
    unsendable. The text around it is checked unchanged, so `password: a:b:1` is still refused.

    A refusal in content/ names the row and how to send the report without it (ORCH-1772).

    What is checked is what would leave: the files as `payload` gives them (lines sent before left out)."""
    from orch import macheld

    for rel, data, _ in files if files is not None else payload(folder, without_content)[0]:
        macheld.refuse_if_held(root, data)  # a file from This Mac stays on the workspace, in a report too
        p = Path(rel)
        own = not rel.startswith(ADDED)
        wrote = own and not rel.startswith("screen/")  # orch's own writer made it
        try:
            if own and p.suffix in (".json", ".jsonl"):
                text = data.decode("utf-8")
                doc = (
                    json.loads(text, object_pairs_hook=_no_twice)
                    if p.suffix == ".json"
                    else [
                        json.loads(line, object_pairs_hook=_no_twice)
                        for line in text.splitlines()
                        if line.strip()
                    ]
                )
                if rel.startswith("state/"):
                    doc = _no_id_names(doc)
                _check(
                    root,
                    folder.name,
                    rel,
                    lambda d=doc, r=rel: secretscan.refuse_if_secret_in(
                        root, _no_code_places(root, d), f"report file {r}"
                    ),
                    doc if p.suffix == ".jsonl" else None,
                )
                continue
        except ValueError:
            pass  # not what its name says: checked as a plain file
        if wrote and p.suffix == ".md":
            data = _swap(root, data.decode("utf-8", "replace")).encode()
        what = f"report file {rel}" if own else f"added file {p.name}"
        _check(root, folder.name, rel, lambda d=data, w=what: secretscan.refuse_if_secret(d, w, root))


def _check(root: Path, ref: str, rel: str, check, rows: list | None = None) -> None:
    """Run one file's check. A refusal in content/ says which row (for a .jsonl) and how to send without it;
    any other refusal is raised as it is (its code place stays the scanner's own)."""
    if not rel.startswith(CONTENT):
        check()
        return
    try:
        check()
    except Refused as e:
        said = _row_refusal(root, ref, rel, rows) if rows is not None else None
        raise Refused(said or str(e) + _without(ref, rel)) from None


def _without(ref: str, rel: str) -> str:
    """The way out for a hit in the ticket text or the helper conversation."""
    if not rel.startswith(CONTENT):
        return ""
    return (
        " To send the report without the ticket text and the helper conversation: "
        f"orch relay problem share {ref} --without-content"
    )


def _row_refusal(root: Path, ref: str, rel: str, rows: list) -> str | None:
    """One sentence naming the first row (from 1) the check refuses and the kind it found, never the value."""
    for n, row in enumerate(rows, 1):
        try:
            secretscan.refuse_if_secret_in(root, _no_code_places(root, row), f"report file {rel}")
        except Refused as e:
            kind = next((w for w in secretscan.WORDS.values() if f" has {w} in " in str(e)), "a secret")
            return f"Row {n} of the report file {rel} has {kind}, so nothing was sent." + _without(ref, rel)
    return None


_names_ok: dict[str, bool] = {}


def _swap(root: Path, text: str) -> str:
    """Code places in text as the word "code-place", but only where both names pass the secret check by
    themselves: a real token used as a "module" or "function" stays in the text and is caught."""

    def one(m):
        names = m.group(0).rsplit(":", 1)[0]
        if names not in _names_ok:
            if len(_names_ok) > 5000:
                _names_ok.clear()
            try:
                _names_ok[names] = not secretscan.find(names.replace(":", "\n"), root, strict=False)
            except Exception:  # noqa: BLE001 - a check that cannot run is never a pass
                _names_ok[names] = False
        return _PLACE if _names_ok[names] else m.group(0)

    return _CODE_PLACE.sub(one, text)


# the tables of a report's state files that are keyed by ticket or run ids (diag_collect)
_ID_KEYED = ("tickets", "runs", "pending_input", "pending_record_writes")


def _no_id_names(doc):
    """A state file for the check, its id-keyed tables without the ids as field names: an id that ends in pw
    (`t_06f8pw`) is no password field (ORCH-6875). Every value and every other name is checked as before."""
    from orch import tickets

    def table(rows):
        if not isinstance(rows, dict):
            return rows
        ids = {k for k in rows if tickets.ID_RE.fullmatch(k) or tickets.RUN_ID_RE.fullmatch(k)}
        return [[rows[k] for k in rows if k in ids], {k: v for k, v in rows.items() if k not in ids}]

    if not isinstance(doc, dict):
        return doc
    out = {k: table(v) if k == "revision" else v for k, v in doc.items()}
    if isinstance(data := doc.get("data"), dict):
        out["data"] = {k: table(v) if k in _ID_KEYED else v for k, v in data.items()}
    return out


def _no_code_places(root: Path, doc):
    if isinstance(doc, str):
        return _swap(root, doc)
    if isinstance(doc, dict):
        return {k: _no_code_places(root, v) for k, v in doc.items()}
    if isinstance(doc, list):
        return [_no_code_places(root, v) for v in doc]
    return doc


SENT_WITHIN = 86400  # reports shared from here in this window count as "sent before" (the relay's day)
LEFT = "left"  # in shared.json: the log lines this report did not send (sent before), see _left
SENT_AGAIN = ("logs/", "record/")  # line files orch wrote; a line sent before is not sent again (ORCH-2915)


def _earlier(folder: Path) -> list[tuple[Path, str, dict]]:
    """(folder, problem id, the lines it left out) of the reports shared from here in the last day, newest
    first: never this report, never a fetched one. A report that was shared before itself sends again
    exactly what it would send without them (its retry is the same send)."""
    if (folder / SHARED).exists():
        return []
    out = []
    for f in folder.parent.glob("r-*/" + SHARED):
        d = f.parent
        if d == folder or f.is_symlink() or d.is_symlink() or (d / FROM).exists():
            continue
        try:
            at = f.stat().st_mtime
        except OSError:
            continue
        got = net.read_json(f, None)
        if time.time() - at <= SENT_WITHIN and isinstance(got, dict) and PID.fullmatch(str(got.get("id"))):
            left = got.get(LEFT)
            out.append((at, d, got["id"], left if isinstance(left, dict) else {}))
    return [(d, pid, left) for _, d, pid, left in sorted(out, key=lambda x: x[0], reverse=True)]


def _lines(path: Path) -> list[bytes]:
    try:
        if path.is_symlink() or not path.is_file():
            return []
        return path.read_bytes().splitlines()
    except OSError:
        return []


def _sent_lines(path: Path, left) -> set[bytes]:
    """The lines of this file an earlier report really sent: its file here without the lines that report
    left out itself (`left`, as _left wrote it). The folder here keeps every line, the archive did not
    (ORCH-5638). A note that cannot be read counts the whole file as not sent: its lines travel again."""
    lines = _lines(path)
    if left is None:
        return set(lines)
    try:
        gone = {i for a, b in left for i in range(int(a), int(b) + 1)}
    except (TypeError, ValueError):
        return set()
    return {line for i, line in enumerate(lines, 1) if i not in gone}


def _left(folder: Path, files: list[tuple[str, bytes, int]]) -> dict[str, list[list[int]]]:
    """Which lines of this report's log files did not travel in `files`: {path: [[first, last], ...]},
    line numbers in the file here, counted from 1. Kept in shared.json, so a later report compares its
    lines with what this one sent, not with what its folder holds."""
    sent = {rel: set(data.splitlines()) for rel, data, _ in files}
    out = {}
    for p in _members(folder):
        rel = p.relative_to(folder).as_posix()
        if not (rel.startswith(SENT_AGAIN) and rel.endswith(".jsonl")):
            continue
        spans: list[list[int]] = []
        for i, line in enumerate(_lines(p), 1):
            if line in sent.get(rel, ()):
                continue
            if spans and spans[-1][1] == i - 1:
                spans[-1][1] = i
            else:
                spans.append([i, i])
        if spans:
            out[rel] = spans
    return out


def _sent_before(n: int, files: int, used: list[tuple[str, str]]) -> str:
    where = ", ".join(f"{ref} (problem {pid})" for ref, pid in used)
    return (
        f"\n(Sent before: {n} log lines in {files} files were already shared from this workspace with "
        f"{where}, so they were not sent again.)\n"
    )


def payload(folder: Path, without_content: bool = False) -> tuple[list[tuple[str, bytes, int]], str]:
    """What leaves this computer: [(path in the report, bytes, mtime)] and the note added to SUMMARY.md
    ("" when nothing was left out). Many reports made in a row carry the same log lines (each takes the
    last hours): a line of logs/ or record/ that a report shared from here in the last day already holds in
    the same file is left out, and a file with nothing new is not sent at all. SUMMARY.md says which
    reports hold them. "Holds" means that report sent the line: a line it left out itself is not counted
    (ORCH-5638), so the note never names a report without the line."""
    earlier = _earlier(folder)
    out, left, files, used = [], 0, 0, []
    for p in _members(folder, without_content):
        rel = p.relative_to(folder).as_posix()
        data, mtime = p.read_bytes(), int(p.stat().st_mtime)
        if earlier and rel.startswith(SENT_AGAIN) and rel.endswith(".jsonl"):
            at = rel.split("/")
            sent = [(d, pid, _sent_lines(d.joinpath(*at), left.get(rel))) for d, pid, left in earlier]
            keep = []
            for line in data.splitlines(keepends=True):
                hit = next((x for x in sent if line.rstrip(b"\r\n") in x[2]), None)
                if hit is None:
                    keep.append(line)
                elif (hit[0].name, hit[1]) not in used:
                    used.append((hit[0].name, hit[1]))
            dropped = len(data.splitlines()) - len(keep)
            if dropped:
                left, files, data = left + dropped, files + 1, b"".join(keep)
                if not data:
                    continue
        out.append((rel, data, mtime))
    note = _sent_before(left, files, used) if left else ""
    if note:
        out = [(r, d + note.encode() if r == "SUMMARY.md" else d, m) for r, d, m in out]
    return out, note


def pack(folder: Path, without_content: bool = False, files: list | None = None) -> tuple[bytes, int]:
    """(a plain .tar of the report folder, number of files). Not compressed, so each file stays readable."""
    ref, buf = folder.name, io.BytesIO()
    files = files if files is not None else payload(folder, without_content)[0]
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel, data, mtime in files:
            info = tarfile.TarInfo(f"{ref}/{rel}")
            info.size, info.mode, info.mtime = len(data), 0o600, mtime
            tar.addfile(info, io.BytesIO(data))
    data = buf.getvalue()
    if len(data) > MAX_ARCHIVE:
        raise Refused(
            f"The report is bigger than {MAX_ARCHIVE // 1024 // 1024} MB, so it was not sent. "
            "Make a new one with fewer added files."
        )
    return data, len(files)


def shared(root: Path, ref: str) -> dict | None:
    """Where this report was shared, or None."""
    try:
        got = net.read_json(_folder(root, ref) / SHARED, None)
    except Refused:
        return None
    return got if isinstance(got, dict) and PID.fullmatch(str(got.get("id"))) else None


def preview(root: Path, ref: str, without_content: bool = False, looked: bool = False) -> dict:
    """What would leave this computer: nothing is sent."""
    folder = _folder(root, ref)
    files, note = payload(folder, without_content)
    files, stay = looked_only(files, looked)
    man = net.read_json(folder / "manifest.json", {}) or {}
    return {
        "ref": ref,
        "files": len(files),
        "size": sum(len(d) for _, d, _ in files),
        "sent_before": bool(note),
        "content": bool(man.get("content")) and not without_content,
        "attachments": [r[len(ADDED) :] for r, _, _ in files if r.startswith(ADDED)],
        "stayed": stay,
        "page": (folder / "screen" / "page.html").is_file(),
    }


def share(root: Path, ref: str, without_content: bool = False, looked: bool = False) -> dict:
    """Send one report to the relay. The same report again changes nothing there. without_content leaves
    content/ (ticket text, helper conversation) on this computer and says so in the summary. An added
    picture or file orch cannot read leaves only when a person looked at it (`looked`); otherwise it
    stays here, the rest is sent and the summary says so (R5.2, ORCH-3013)."""
    folder = _folder(root, ref)
    man = net.read_json(folder / "manifest.json", None)
    if not isinstance(man, dict) or man.get("kind") != "report":
        raise Refused("Only a report a person or helper made can be shared. Make one: orch diag report")
    net.load_service(root, "relay")  # a clear "not connected" before any work
    files, note = payload(folder, without_content)  # read once: what is checked is exactly what is sent
    files, stay = looked_only(files, looked)
    scan(root, folder, without_content, files)
    data, n = pack(folder, without_content, files)
    tail = note + (_stayed(stay) if stay else "") + (LEFT_HERE if without_content else "")
    cfg = net.load_service(root, "relay")
    # not through relay._api: its whole-file check reads the archive as one text and takes every JSON
    # field named
    # "key" for a secret. scan() above checked each file of this archive instead.
    blob = net.call_json("POST", cfg["url"] + "/v1/blobs", net.auth_headers(cfg), data, 300)[1]
    sha = hashlib.sha256(data).hexdigest()
    if blob.get("sha256") != sha or blob.get("size") != len(data):
        raise Refused("The relay stored something different from the report. Not sent. Try again.")
    scope = man.get("scope") if isinstance(man.get("scope"), dict) else {}
    body = {
        "ref": ref,
        # a feature wish says so; a report from before kinds existed is a problem (and sends no field)
        "about": "feature" if man.get("about") == "feature" else None,
        "created_at": man.get("created_at"),
        "scope": {"ticket": scope.get("ticket"), "addon": scope.get("addon")},
        "note": man.get("note"),
        "expected": man.get("expected"),
        "more": man.get("more"),
        "problems": [str(x)[:60] for x in (man.get("problems") or [])][:20],
        "summary": (folder / "SUMMARY.md").read_text(encoding="utf-8", errors="replace")[: 20000 - len(tail)]
        + tail,
        "blob_id": blob["blob_id"],
        "size": len(data),
        "sha256": sha,
        "files": n,
        "attachments": sum(1 for r, _, _ in files if r.startswith(ADDED)),
        "orch_version": str(man.get("orch_version") or "")[:40] or None,
        "os": str(man.get("os") or "")[:80] or None,
    }
    body = {k: v for k, v in body.items() if v is not None}
    # The summary is SUMMARY.md again: checked like the file (scan), the person's own words unchanged.
    secretscan.refuse_if_secret_in(root, {**body, "summary": _swap(root, body["summary"])}, "report")
    got = net.call_json("POST", cfg["url"] + "/v1/problems", net.auth_headers(cfg), body, 60)[1]
    pid = got.get("id") if isinstance(got, dict) else None
    if not PID.fullmatch(str(pid)):
        raise Refused("The relay did not confirm the report. Try again.")
    host = net.load_service(root, "relay")["url"].split("://", 1)[-1].split("/", 1)[0]
    # The same report again changes nothing on the relay: its archive there is still the first one, so
    # the note of what that one left out stays.
    was = net.read_json(folder / SHARED, None)
    left = was.get(LEFT) if isinstance(was, dict) and was.get("id") == pid else _left(folder, files)
    done = {"id": pid, "to": host, "files": n, "size": len(data)} | ({LEFT: left} if left else {})
    net.write_json(folder / SHARED, done, private=True)
    return {"id": pid, "ref": ref, "files": n, "size": len(data), "to": host, "stayed": stay}


def shared_here(root: Path) -> dict[str, str]:
    """problem id -> name of the report folder here that was shared as it (its shared.json)."""
    rdir = diag_report.reports_dir(root)
    if any(p.is_symlink() for p in (root / ".orch", root / ".orch" / "diag", rdir)) or not rdir.is_dir():
        return {}
    out = {}
    for f in sorted(rdir.glob("r-*/" + SHARED)):
        if f.is_symlink() or f.parent.is_symlink() or (f.parent / FROM).exists():
            continue  # a fetched report is never "shared from here", whatever files it holds
        got = net.read_json(f, None)
        if isinstance(got, dict) and PID.fullmatch(str(got.get("id"))):
            out.setdefault(got["id"], f.parent.name)
    return out


def _own_workspace(root: Path) -> str | None:
    try:
        return net.load_service(root, "relay").get("workspace")
    except Refused:
        return None


def _mark(p: dict, here: dict[str, str], own: str | None) -> dict:
    """A problem this workspace shared itself is no new work for it (ORCH-86): `mine`, and `report` = the
    report folder here it came from, when that is still here."""
    ref = here.get(p.get("id"))
    return {
        **p,
        "mine": bool(ref) or (own is not None and p.get("from") == own),
        **({"report": ref} if ref else {}),
    }


def listing(root: Path, status: str = "new") -> list[dict]:
    if status not in (*STATES, "all"):
        raise Refused("Use new, taken, done or all.")
    items = [
        p
        for p in net.items(relay._api(root, "GET", f"/v1/problems?status={status}")[1])
        if isinstance(p, dict)
    ]
    here, own = shared_here(root), _own_workspace(root)
    return [_mark(p, here, own) for p in items]


def _pid(pid: str) -> str:
    if not PID.fullmatch(str(pid)):
        raise Refused("That is not a shared problem. Their ids start with pb_: orch relay problem list")
    return pid


def set_status(root: Path, pid: str, status: str) -> dict:
    return relay._api(root, "POST", f"/v1/problems/{_pid(pid)}/status", {"status": status})[1]


def _unpack(data: bytes, ref: str, dest: Path) -> int:
    """Plain files of `<ref>/...` into dest (a new folder). Anything else in the archive refuses the
    whole fetch."""
    total = n = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
        for m in tar:
            parts = m.name.split("/")
            if (
                not m.isfile()
                or len(parts) < 2
                or parts[0] != ref
                or any(
                    p in ("", ".", "..") or "\\" in p or ":" in p or p != p.strip(" .") or _CONTROL.search(p)
                    for p in parts
                )
                or m.name.startswith("/")
                or (len(parts) == 2 and parts[1] in (SHARED, FROM))  # only orch writes these, never a sender
            ):
                raise Refused(
                    "That shared problem holds something that is not a plain file. Nothing was kept."
                )
            n, total = n + 1, total + m.size
            if n > MAX_FILES or total > MAX_UNPACKED:
                raise Refused("That shared problem is too big to fetch. Nothing was kept.")
            target = dest.joinpath(*parts[1:])
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            src = tar.extractfile(m)
            flags = (
                os.O_WRONLY
                | os.O_CREAT
                | os.O_EXCL
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_BINARY", 0)
            )
            with os.fdopen(os.open(target, flags, 0o600), "wb") as f:
                shutil.copyfileobj(src, f)
    if n == 0:
        raise Refused("That shared problem is empty. Nothing was kept.")
    return n


def fetch(root: Path, pid: str) -> dict:
    """Fetch a shared problem into this workspace's reports folder. Returns {ref, path, problem, new, mine}.
    A problem shared from this workspace gives its own report folder back: nothing is fetched again."""
    meta = relay._api(root, "GET", f"/v1/problems/{_pid(pid)}")[1]
    ref = meta.get("ref") if isinstance(meta, dict) else None
    if not isinstance(ref, str) or not REF.fullmatch(ref):
        raise Refused("The relay sent a problem this orch cannot read. Update orch and try again.")
    rdir = diag_report.reports_dir(root)
    for part in (root / ".orch", root / ".orch" / "diag", rdir):
        if part.is_symlink():
            raise Refused(f"{part} is a link. Nothing was fetched.")
    mine = _mark({**meta, "id": pid}, shared_here(root), _own_workspace(root))
    if mine.get("report"):  # shared from here: the report is here already, no second copy (ORCH-86)
        folder = rdir / mine["report"]
        return {"ref": folder.name, "path": str(folder), "problem": meta, "new": False, "mine": True}
    for old in rdir.glob("r-*/" + FROM) if rdir.is_dir() else ():
        got = net.read_json(old, None)
        if isinstance(got, dict) and got.get("id") == pid:  # fetched before: the same folder again
            return {
                "ref": old.parent.name,
                "path": str(old.parent),
                "problem": meta,
                "new": False,
                "mine": mine["mine"],
            }
    cfg = net.load_service(root, "relay")
    _, data = net.call(
        "GET", f"{cfg['url']}/v1/problems/{pid}/file", net.auth_headers(cfg), timeout=300, limit=MAX_ARCHIVE
    )
    if not isinstance(data, bytes) or len(data) != meta.get("size"):
        raise Refused("The report did not arrive whole. Try again.")
    if hashlib.sha256(data).hexdigest() != str(meta.get("sha256")).lower():
        raise Refused("The report changed on the way. Nothing was kept. Try again.")
    rdir.mkdir(parents=True, exist_ok=True, mode=0o700)
    folder = None
    for i in range(1, 50):
        name = ref if i == 1 else f"{ref[:36]}-{i}"
        try:
            (rdir / name).mkdir(mode=0o700)
            folder = rdir / name
            break
        except FileExistsError:
            continue
    if folder is None:
        raise Refused("Too many reports with this name here. Delete old ones: orch diag delete reports")
    try:
        # first who it is from: a half-fetched report never looks like one made here
        keep = ("id", "ref", "from", "from_name", "shared_at", "created_at")
        (folder / FROM).write_text(
            json.dumps({k: meta.get(k) for k in keep}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        try:
            n = _unpack(data, ref, folder)
        except (tarfile.TarError, ValueError, OSError):
            raise Refused("That shared problem could not be read. Nothing was kept.") from None
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)  # exactly the folder this call made
        raise
    return {
        "ref": folder.name,
        "path": str(folder),
        "problem": meta,
        "files": n,
        "new": True,
        "mine": mine["mine"],
    }
