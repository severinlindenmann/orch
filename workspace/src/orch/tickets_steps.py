"""A ticket's steps and what shows that they are done: the checklist, evidence, recorded runs, the proof
summary and the linked pull requests (ORCH-4927, moved out of tickets.py).

Callers keep saying tickets.<name>: tickets.py imports every name of this module. What another file of the
tickets owns, and what tests replace on tickets, is asked here as `tickets.<name>`. `tickets` is imported at
the bottom: tickets.py imports from here as its last step, so either module can be imported first."""

from __future__ import annotations

import contextlib
import json
import os
import re
import time
from datetime import UTC, datetime
from pathlib import Path

from orch import config, history, macheld, saferead
from orch.errors import Refused
from orch.text import clean_untrusted


def checks_done(ticket: dict) -> tuple[int, int]:
    c = ticket.get("checklist", [])
    return sum(1 for x in c if x.get("done") or x.get("wont_do")), len(c)


def checks_split(ticket: dict) -> tuple[int, int, int]:
    """(done with proof, won't do, total): a ticket's steps, declined ones counted apart."""
    c = ticket.get("checklist", [])
    return (
        sum(1 for x in c if x.get("done")),
        sum(1 for x in c if x.get("wont_do") and not x.get("done")),
        len(c),
    )


def progress_text(ticket: dict) -> str:
    """'2 of 4 done', or '3 done, 1 won't do' when steps were declined: never '4 of 4' for work not done."""
    done, wont, total = checks_split(ticket)
    if not total:
        return ""
    return f"{done} done, {wont} won't do" if wont else f"{done} of {total} done"


def _latest(evs: list[dict], key: str) -> dict | None:
    """The newest command evidence that carries `key` (a recorded run; later ones replace earlier ones)."""
    return next((e for e in reversed(evs) if e.get("type") == "command" and e.get(key) is not None), None)


_RUN_KEYS = frozenset({"exit", "ran_at", "files_sig"})  # what marks command evidence as a recorded run


def ev_failed(evs: list[dict]) -> bool:
    """A recorded failure: the newest recorded run says exit != 0. No exit recorded = unknown, never
    failed."""
    ev = _latest(evs, "exit")
    return ev is not None and type(ev["exit"]) is int and ev["exit"] != 0


def norm_words(text: str) -> str:
    return " ".join("".join(ch if ch.isalnum() else " " for ch in text.lower()).split())


def covered(part: str, cover: str) -> bool:
    """One contains the other at word boundaries (the shorter one at least 3 characters)."""
    a, b = norm_words(part), cover
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 3 and f" {short} " in f" {long_} "


def loosely_named(part: str, texts: list[str]) -> bool:
    """A task text names a Done when part by meaning, not link: at least 70% of the part's words (3+ letters,
    at least 3 of them) are in that one task's text. Lets a reworded Done when keep its finished tasks."""
    words = {w for w in norm_words(part).split() if len(w) >= 3}
    if len(words) < 3:
        return False
    return any(len(words & set(norm_words(t).split())) * 10 >= len(words) * 7 for t in texts)


_NEGATIVE_LEAD = frozenset(
    {"nothing", "no", "not", "never", "without", "nobody", "none", "dont", "doesnt", "isnt"}
)


def is_guard(part: str) -> bool:
    """A part that says what must NOT happen ("nothing changed on the server"): no task can cover it, so it
    is never asked for (ORCH-3271)."""
    words = norm_words(part.replace("'", "").replace("\u2019", "")).split()
    return bool(words) and words[0] in _NEGATIVE_LEAD


# A dot that ends no sentence, with the space and the character after it: "order no. 4711", "e.g. Inter".
_ABBR = re.compile(
    r"(?<!\w)(?:(?:e\.\s?g|i\.\s?e|z\.\s?B|d\.\s?h|u\.\s?a|bzw|vs|ca|approx|Dr|Mr|Mrs|Ms|Prof|St)\.\s+."
    r"|(?:no|nos|nr|art|fig|p|pp|vol|ch)\.\s+\d)$",
    re.I,
)


def sentences(text: str) -> list[str]:
    """The sentences of a text; the dot of an abbreviation ends none (ORCH-5160)."""
    out, start = [], 0
    for m in re.finditer(r"(?<=[.!?])\s+", text):
        if not _ABBR.search(text[: m.end() + 1]):
            out.append(text[start : m.start()])
            start = m.end()
    return [*out, text[start:]]


def done_when_parts(done_when: str) -> list[str]:
    """done_when split into its parts: one per line, ';' or sentence end. Plain and cheap on purpose."""
    parts = []
    for line in done_when.splitlines():
        for chunk in line.split(";"):
            parts += sentences(chunk.strip())
    # the "2." of a numbered list is cut off as a sentence of its own: no task can cover it (issue 7402)
    number = r"(?:[-*]\s+)?\(?\d{1,3}\."
    return [p.strip() for p in parts if norm_words(p) and not re.fullmatch(number, p.strip())]


def proof_state(ticket: dict, root: Path | None = None, cache: bool = False) -> dict:
    """Honest proof summary of a ticket. Reads files only (files_sig), runs nothing from the ticket.
    per_item: id -> passed | failed | changed | note | missing.
    failed = the newest recorded run (`orch check record`) has exit != 0 (also on a task not done);
    done + any proof that is not a note = passed; done + note proof only = note; not done = missing.
    changed (done, needs `root`): the newest recorded run has a files_sig and files_sig(root) is different now
    (a stored flag is never trusted). The current fingerprint is computed at most once per call, only when a
    recorded fingerprint exists; `cache` reuses it for a few seconds (polled pages).
    uncovered: the parts of done_when that no task `covers` (Won't do tasks cover nothing, as on the Review
    card; a part is covered when a task's covers text
    and the part contain one another, ignoring case and punctuation, or when one task's own text holds
    70% of the part's words); one hint when done_when cannot be
    split and nothing is linked. level: ok | note | warn | fail, so views never parse `line`."""
    from orch import filesig

    items = [c for c in ticket.get("checklist") or [] if isinstance(c, dict) and isinstance(c.get("id"), str)]
    per: dict[str, str] = {}
    current: list = []

    def moved(ev: dict) -> bool:
        if root is None:
            return False
        if not current:
            current.append(filesig.cached_sig(root) if cache else filesig.files_sig(root))
        return current[0] is not None and current[0] != ev["files_sig"]

    for c in items:
        evs = [e for e in c.get("evidence") or [] if isinstance(e, dict)]
        # the newest recorded run decides; one without a fingerprint (git slow or missing) is unknown, so an
        # older run's fingerprint never makes a fresh run look "changed"
        sig_ev = next((e for e in reversed(evs) if e.get("type") == "command" and _RUN_KEYS & e.keys()), None)
        if ev_failed(evs):
            per[c["id"]] = "failed"
        elif not c.get("done"):
            per[c["id"]] = "missing"
        elif sig_ev is not None and isinstance(sig_ev.get("files_sig"), str) and moved(sig_ev):
            per[c["id"]] = "changed"
        elif any(e.get("type") != "note" for e in evs):
            per[c["id"]] = "passed"
        else:
            per[c["id"]] = "note" if evs else "missing"
    done_when = ticket.get("done_when")
    # a Won't do task covers nothing: the Review card (review.check_parts) shows its part as missing, so the
    # check at the move to Review must not count it either (ORCH-4425)
    covers = [
        norm_words(c["covers"]) for c in items if isinstance(c.get("covers"), str) and not c.get("wont_do")
    ]
    # a finished task with evidence that the helper linked to a part proves it, in any words
    for c in items:
        if c.get("done") and c.get("evidence") and isinstance(c.get("proves"), list):
            covers += [norm_words(q) for q in c["proves"] if isinstance(q, str)]
    covers = [c for c in covers if c]
    uncovered: list[str] = []
    if isinstance(done_when, str) and done_when.strip():
        parts = done_when_parts(done_when)
        texts = [c["text"] for c in items if isinstance(c.get("text"), str) and not c.get("wont_do")]
        uncovered = [
            p
            for p in parts
            if not is_guard(p) and not any(covered(p, c) for c in covers) and not loosely_named(p, texts)
        ]
        if not parts and not covers:
            uncovered = ["Done when isn't linked to tasks"]
    n = {k: list(per.values()).count(k) for k in ("passed", "failed", "changed", "note")}

    def plural(count: int, word: str) -> str:
        return f"{count} {word}" + ("" if count == 1 else "s")

    if n["failed"]:
        line, level = f"{plural(n['failed'], 'task')} failed", "fail"
    elif n["changed"]:
        line, level = "Changes haven't been checked yet", "warn"
    elif uncovered:
        count = len(uncovered)
        one = count == 1 or uncovered == ["Done when isn't linked to tasks"]
        noun = "1 part" if one else f"{count} parts"
        line = f'{noun} of "Done when" {"has" if one else "have"} no task'
        level = "warn"
    elif n["passed"] or n["note"]:
        bits = ([f"{plural(n['passed'], 'task')} with evidence"] if n["passed"] else []) + (
            [plural(n["note"], "note")] if n["note"] else []
        )
        line, level = " · ".join(bits), "ok" if n["passed"] else "note"
    else:
        line, level = "No evidence yet", "note"
    return {"per_item": per, "uncovered": uncovered, "line": line, "level": level}


def _git_head(root: Path) -> str | None:
    """The workspace folder's HEAD commit, or None (no git, no commit, git unhappy). Read-only, short."""
    try:
        from orch import safegit

        rc, out, _ = safegit.run(
            ["rev-parse", "--verify", "-q", "HEAD^{commit}"], root, 3, read_only=True, filters=False
        )
    except Exception:  # noqa: BLE001 - a suggestion only: no git means no commit suggestion
        return None
    return out if rc == 0 and re.fullmatch(r"[0-9a-f]{40,64}", out or "") else None


def evidence_hints(root: Path | None, ticket: dict, cids: list[str]) -> list[str]:
    """One ready-to-run `orch check done` line per step that is done without evidence (R2.2, R2.7). The ref is
    a suggestion only: the pull request linked on the ticket, else the last commit here, else a note to fill
    in. The agent checks it fits the step before running it."""
    pr = sha = None
    if root is not None:
        from orch import reviewer

        try:
            pr = next(iter(reviewer.pr_urls(root, ticket)), None)
        except Exception:  # noqa: BLE001 - a suggestion only
            pr = None
        sha = None if pr else _git_head(root)
    ref = f"--pr {pr}" if pr else f"--commit {sha}" if sha else '--note "<what shows it is done>"'
    key = ticket.get("key") or ticket.get("id") or "<ticket>"
    return [f"  orch check done {key} {cid} {ref}" for cid in cids]


def _check_can_finish(ticket: dict, root: Path | None = None) -> None:
    open_ = [c["id"] for c in ticket["checklist"] if not c.get("done") and not c.get("wont_do")]
    if open_:
        raise Refused(
            f"Not done: {', '.join(open_)} is not checked yet. Finish it, then check it with evidence.",
            hint=f'orch check done <ticket> {open_[0]} --note "<what you did and what shows it>"',
        )
    bad = [c["id"] for c in ticket["checklist"] if not c.get("evidence") and not c.get("wont_do")]
    if bad:
        hints = evidence_hints(root, ticket, bad)
        source = "" if hints[0].endswith('"<what shows it is done>"') else " (a suggestion: check it fits)"
        raise Refused(
            f"Not done: {', '.join(bad)} is checked without evidence. "
            f"Add evidence that fits each step{source}:\n" + "\n".join(hints)
        )
    no_summary = not str(ticket.get("summary") or "").strip()
    if no_summary and ticket.get("status") not in ("review", "done"):
        # a ticket already in Review is accepted as it is: the summary was due when it got there
        raise Refused(
            "Not done: the ticket has no summary yet. Write it and finish in one command "
            "(at most 200 characters): "
            'orch ticket status <ticket> done --summary "<what was done and what is left>"'
        )


_REMOVED_STEP = re.compile(r"Removed step c([0-9]+) ")


def _next_id(items: list[dict], prefix: str) -> str:
    nums = [int(i["id"][1:]) for i in items if re.fullmatch(prefix + r"[0-9]+", str(i.get("id", "")))]
    return f"{prefix}{max(nums, default=0) + 1}"


def _next_step_id(root: Path, ticket: dict) -> str:
    """The next step id, never one a removed step had (ORCH-3725): its history lines would read as the new
    step. The removal's own history line keeps the number."""
    gone = [
        int(m.group(1))
        for h in history.lines(root, ticket)
        if isinstance(h, dict) and (m := _REMOVED_STEP.match(str(h.get("text", ""))))
    ]
    nxt = _next_id(ticket["checklist"], "c")
    return f"c{max(int(nxt[1:]), max(gone, default=0) + 1)}"


# ---------------------------------------------------------------- checklist


def _item(ticket: dict, cid: str) -> dict:
    """The task named `cid`. A plain number N is the task c<N> (checks are named c1, c2, ...)."""
    cid = str(cid)
    ids = [c["id"] for c in ticket["checklist"]]
    if cid not in ids and cid.isdecimal() and f"c{int(cid)}" in ids:
        cid = f"c{int(cid)}"
    item = next((c for c in ticket["checklist"] if c["id"] == cid), None)
    if item is None:
        have = f" This ticket has {ids[0]}..{ids[-1]}." if ids else " This ticket has no checks yet."
        raise Refused(
            f"Ticket {tickets.called(ticket)} has no check {cid}. Checks are named c1, c2, ...{have} "
            f"Run `orch ticket show {tickets.called(ticket)}` to see them."
        )
    return item


def proof_label(ev: dict) -> str:
    """Short name of one piece of proof: title, else file name, else the ref; plus its result text."""
    if ev.get("title"):
        label = str(ev["title"])
    elif ev.get("type") == "file":
        label = str(ev.get("ref", "")).replace("\\", "/").rsplit("/", 1)[-1]
    else:
        label = str(ev.get("ref", ""))
    if ev.get("text"):
        label += f" ({ev['text']})" if ev.get("type") == "file" else f" · {ev['text']}"
    return label


def _clean_covers(covers: str | None) -> str | None:
    """`covers`: the quoted part of done_when a task covers, 1 to 300 characters; None = not given."""
    if covers is None:
        return None
    line = " ".join(covers.split())
    if not 1 <= len(line) <= tickets.TEXT_FIELD_MAX:
        raise Refused(f"--covers is a short quote of 'Done when' (1 to {tickets.TEXT_FIELD_MAX} characters).")
    return line


def check_add(root: Path, tid: str, text: str, by: str, covers: str | None = None) -> tuple[dict, dict]:
    if not text.strip():
        raise Refused("A checklist item needs text. Say what to do: orch check add <ticket> '<text>'")
    covers = _clean_covers(covers)
    tickets.no_secret(root, {"text": text, "covers": covers}, "task")

    def op(ticket):
        item = {"id": _next_step_id(root, ticket), "text": text.strip(), "done": False, "evidence": []}
        if covers:
            item["covers"] = covers
        ticket["checklist"].append(item)
        tickets.add_history(ticket, by, f"Added check {item['id']}")
        return item

    return tickets.apply_op(root, tid, op, by=by)


def parse_evidence(raw: str) -> dict:
    try:
        ev = json.loads(raw)
    except ValueError:
        raise Refused('Evidence must be JSON, e.g. \'{"type":"pr","ref":"PR #88"}\'.') from None
    if not isinstance(ev, dict) or ev.get("type") not in tickets.EVIDENCE_TYPES:
        raise Refused(f"Evidence type must be one of: {', '.join(tickets.EVIDENCE_TYPES)}.")
    if not isinstance(ev.get("ref"), str) or not ev["ref"].strip():
        raise Refused(
            "Evidence needs a ref (PR, commit, file, URL, command or note text). Add one and run it again."
        )
    if "role" in ev and ev["role"] not in tickets.ROLES:
        raise Refused(f"An evidence role is one of: {', '.join(tickets.ROLES)}.")
    if "text" in ev and not isinstance(ev["text"], str):
        raise Refused("Evidence text must be a string.")
    if "summary" in ev:
        raw = ev["summary"]
        line = " ".join(raw.split()) if isinstance(raw, str) else ""
        if not 1 <= len(line) <= tickets.EVIDENCE_SUMMARY_MAX or not line.isprintable():
            raise Refused(
                f"A step summary (--summary) is one line of 1 to {tickets.EVIDENCE_SUMMARY_MAX} printable "
                f"characters; this one has {len(line)}"
                + ("" if line.isprintable() else " and a control character")
                + ". Shorten it and put the details in --note."
            )
        ev["summary"] = line
    _check_record_fields(ev)
    return ev


def _ran_at_ok(v) -> bool:
    if not isinstance(v, str) or not tickets.RAN_AT.fullmatch(v):
        return False
    try:
        datetime.strptime(v, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return False
    return True


def _check_record_fields(ev: dict) -> None:
    """Optional fields of a recorded check (`orch check record`): exit, ran_at, files_sig, output_tail.
    Data only."""
    if "exit" in ev and (type(ev["exit"]) is not int or not -255 <= ev["exit"] <= 255):
        raise Refused("A recorded exit code is a whole number from -255 to 255.")
    if "ran_at" in ev and not _ran_at_ok(ev["ran_at"]):
        raise Refused("ran_at is a UTC time like 2026-11-09T14:30:00Z.")
    if "files_sig" in ev and not (
        isinstance(ev["files_sig"], str) and tickets.SIG.fullmatch(ev["files_sig"])
    ):
        raise Refused("files_sig is a hex string of 16 to 128 characters.")
    if "output_tail" in ev and not (
        isinstance(ev["output_tail"], str) and len(ev["output_tail"]) <= tickets.TAIL_MAX
    ):
        raise Refused(f"output_tail is text of at most {tickets.TAIL_MAX} characters.")
    for k in ("ref", "output_tail"):
        if isinstance(ev.get(k), str) and tickets.UNSAFE_TEXT.search(ev[k]):
            raise Refused(f"{k} must not contain control or direction-changing characters.")


def canon(entry) -> str:
    return json.dumps(entry, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _is_run(e) -> bool:
    return isinstance(e, dict) and e.get("type") == "command" and _ran_at_ok(e.get("ran_at"))


def trim_runs(evidence: list) -> list:
    """Recorded runs (command evidence with a well-formed ran_at, see _ran_at_ok): keep the newest
    RUNS_PER_REF per command text and at most RUNS_PER_CHECK runs per check, oldest runs dropped first, so a
    loop of `orch check record` cannot grow a ticket without bound. Order of runs: (ran_at, canonical JSON).
    Notes and every other kind of proof are never dropped because of runs. The sync add-on's merge has the
    same rule (orch_sync.merge.trim_runs, parity-tested) so every replica ends with the same entries."""
    key = lambda i: (evidence[i]["ran_at"], canon(evidence[i]))  # noqa: E731
    by_ref: dict[str, list[int]] = {}
    for i, e in enumerate(evidence):
        if _is_run(e):
            by_ref.setdefault(str(e.get("ref")), []).append(i)
    drop: set[int] = set()
    for idx in by_ref.values():
        idx.sort(key=key)
        drop.update(idx[: -tickets.RUNS_PER_REF])
    live = sorted((i for idx in by_ref.values() for i in idx if i not in drop), key=key)
    drop.update(
        live[: -tickets.RUNS_PER_CHECK]
    )  # over the cap only the oldest runs go; other proof is never touched
    return [e for i, e in enumerate(evidence) if i not in drop]


def _clear_doing(item: dict) -> None:
    for k in ("state", "by", "at"):
        item.pop(k, None)


# how an evidence field reads in a refusal; `ref` reads by the evidence type
_EVIDENCE_REF_WORDS = {
    "note": "note",
    "command": "command",
    "url": "link",
    "pr": "pull request",
    "commit": "commit",
    "file": "file name",
}
_EVIDENCE_FIELD_WORDS = {"output_tail": "output", "summary": "summary", "title": "title", "text": "text"}
# fields parse_evidence checks against a fixed shape (a list, an int, a time, hex), so they hold no free text.
# `by` and `at` are NOT here: a caller can set them (--evidence JSON) and nothing checks their shape.
_EVIDENCE_NOT_SCANNED = {"type", "role", "exit", "ran_at", "files_sig"}


def refuse_secret_in_evidence(root: Path, evidence: list) -> None:
    """R5.2 (#942): evidence can leave this computer later (sync, the relay, a phone, a share), so every
    evidence write runs the one scanner first. `evidence`: evidence objects or their JSON text (anything else
    is left to parse_evidence). A hit refuses with the kind and the field, never the value; nothing is
    written. Strict: saved keys that cannot be compared refuse too (the send-only skip is not for writes)."""
    from orch import secretscan

    for raw in evidence:
        ev = raw
        if isinstance(raw, str):
            try:
                ev = json.loads(raw)
            except ValueError:
                ev = raw  # not JSON: still scanned as text, parse_evidence refuses it afterwards
        if not isinstance(ev, dict):
            secretscan.refuse_if_secret_in(root, {"evidence": str(ev)}, "evidence", verb="saved", strict=True)
            continue
        body = {}
        for k, v in ev.items():
            if k in _EVIDENCE_NOT_SCANNED and not isinstance(v, (dict, list)):
                continue
            word = (
                _EVIDENCE_REF_WORDS.get(str(ev.get("type")), "text")
                if k == "ref"
                else _EVIDENCE_FIELD_WORDS.get(k, k)
            )
            key = word
            while key in body:  # never overwrite a field already in the body: every value is scanned
                key += " "
            body[key] = v
        try:
            secretscan.refuse_if_secret_in(root, body, "evidence", verb="saved", strict=True)
        except Refused as e:
            hint = tickets.app_link_hint(root, body)
            if hint and "could not" not in str(e):
                raise Refused(f"{e} {hint}") from None
            raise


def check_done(
    root: Path,
    tid: str,
    cid: str,
    evidence: list[str],
    by: str,
    proves: list[str] | None = None,
    summary: str | None = None,
) -> tuple[dict, dict]:
    """`proves`: quoted parts of Done when this finished task shows; the evidence decides, not the wording.
    `summary`: the line typed with the command; it only picks the words of a refusal."""
    proved = [q for q in (_clean_covers(p) for p in proves or []) if q]
    ticket = tickets.load(root, tid)  # a missing ticket is reported before anything else
    if not evidence:
        name = ticket.get("key") or tid
        if (summary or "").strip():  # ORCH-6368: a summary is added to evidence, it never is evidence
            raise Refused(
                "A task is done only with evidence, and a summary alone is not evidence. Add what shows it, "
                f'for example orch check done {name} {cid} --summary "what came out" --note "what you did" '
                "(or --file, --url, --command, --pr, --commit)."
            )
        raise Refused(
            "A task is done only with evidence. Say what shows it, for example "
            f'orch check done {name} {cid} --note "what you did" or --file <file> '
            "(also --url, --command, --pr, --commit)."
        )
    tickets.refuse_secret_in_evidence(root, evidence)
    if proved:
        tickets.no_secret(root, {"proves": "\n".join(proved)}, "task")  # R5.2: kept on the step like its text
    evs = [parse_evidence(e) for e in evidence]
    _item(ticket, cid)
    from orch import copyfiles

    copyfiles.gather(root, ticket["id"])  # ORCH-4726: files made in a working copy show on the ticket

    def op(t):
        item = _item(t, cid)
        _refuse_if_wont_do(item, tid, cid)
        for ev in evs:
            ev["by"], ev["at"] = by, tickets.now()  # the core sets who and when, whatever the item says
        tickets.add_evidence(item, evs)
        item["done"] = True
        if proved:
            item["proves"] = list(dict.fromkeys([*item.get("proves", []), *proved]))
        _clear_doing(item)
        tickets.note_results(root, t, tickets._result_by(by))
        tickets.add_history(t, by, f"Check {item['id']} done")
        tickets._note_run_task(t, item["id"])
        tickets._drop_step_questions(root, t, by)
        return item

    return tickets.apply_op(root, tid, op, by=by)


WONT_DO_AGENT = (
    "Only a person marks a step as won't do. Ask them, and say where the step would run if they say no: "
    'orch ask {tid} "Mark step {cid} as won\'t do?" --option yes '
    '--option "No, run it in CI" --check {cid}'
    ' (several steps: one question, "Mark steps c2 and c3 as won\'t do?" with --check c2 --check c3)'
)

_TEST_WORD_RE = re.compile(
    r"\b(test|tests|tested|testing|pytest|try[- ]?out|trial|experiment)\b", re.IGNORECASE
)


def _guard_question(
    root: Path, text: str, options: list[str], recommended: str | None, check: list[str] | None
) -> None:
    """Two plain refusals (ORCH-332). A question never offers a protected (production) machine for a test.
    A question that asks whether to skip a step must name where it would run if the answer is no (a bare
    yes/no was once read as "run it now, on production")."""
    said = [" ".join(str(o).split()).casefold() for o in options or []]
    if "" in said:
        raise Refused("An answer option is empty. Give every --option the words the person should read.")
    if len(set(said)) != len(said):  # ORCH-4802: two equal buttons ask nothing
        raise Refused("Two answer options read the same. Give each --option its own words.")
    parts = [text, *options, *([recommended] if recommended else [])]
    machines = config.protected_machines(root)
    if machines:
        from orch import protected

        names = protected.expand(machines)

        def find(blob: str) -> str | None:
            blob = blob.lower()
            return next(
                (
                    n
                    for n in sorted(names)
                    if re.search(rf"(?<![a-z0-9.-]){re.escape(n)}(?![a-z0-9.-])", blob)
                ),
                None,
            )

        offered = find(" ".join(parts[1:]))  # an option or the recommended answer
        mentioned = find(text) if _TEST_WORD_RE.search(text) else None
        deploy = re.search(r"\b(release|deploy|deployment|ship)\b", text, re.IGNORECASE)
        hit = mentioned or (offered if not deploy else None)
        if hit:
            raise Refused(
                f"{hit} is a protected machine (production): a question never offers it for a test or as a "
                "place to run something. Offer the CI job or a throwaway server, or skip the step."
            )
    if (
        check is not None
        and _asks_to_leave_out(text, check)
        and options
        and all(o.strip().lower() in {"yes", "no", "y", "n"} for o in options)
    ):
        raise Refused(
            "A question about skipping a step must say where it would run if the answer is no. "
            'Use options such as yes and "No, run it in CI", not a bare yes and no.'
        )
    if (
        check is not None
        and _asks_to_leave_out(text, check)
        and any(isinstance(o, str) and _YES.fullmatch(o.strip()) for o in options or [])
        and not _wont_do_canon(check).fullmatch(text.strip())
    ):
        steps = _wont_do_steps(check)
        # ORCH-3942: only these exact words mark the step on a yes (wont_do_yes); any other wording was taken
        # and its yes then left the step open without a word.
        raise Refused(
            f"A yes marks {steps} as won't do only when the question is exactly "
            f'"Mark step{"s" if len(check) > 1 else ""} {steps} as won\'t do?". '
            f"Ask it in those words; give the reason in the no option or first in a note on the step "
            f'(orch check note <ticket> {check[0]} "<why>").'
        )
    if check and len(check) > 1 and not _wont_do_canon(check).fullmatch(text.strip()):
        raise Refused(
            "--check more than once goes only with the question "
            f'"Mark steps {_wont_do_steps(check)} as won\'t do?". Tie any other question to one step.'
        )


def _refuse_if_wont_do(item: dict, tid: str, cid: str) -> None:
    if item.get("wont_do"):
        raise Refused(f"{cid} was marked won't do by a person. Only a person opens it again.")


def _person_only(by: str, item: dict, tid: str, cid: str) -> None:
    """A step marked Won't do is a person's decision: only a person edits, removes or reopens it."""
    if item.get("wont_do") and not tickets.is_person(by):
        _refuse_if_wont_do(item, tid, cid)


def check_wont_do(root: Path, tid: str, cid: str, by: str, reason: str | None = None) -> tuple[dict, dict]:
    """A person decides a step will not be done. Person only, enforced here like accept_review: `by` must be
    human: and no agent tool may be in the environment; an agent can only ask (orch ask ...). The step stays
    done=false (it is not done) and counts as resolved. It is stored plain: wont_do, wont_by, wont_at. Calling
    again changes the reason."""
    if not tickets.is_person(by):
        raise Refused(WONT_DO_AGENT.format(tid=tid, cid=cid))
    why = " ".join((reason or "").split())
    if len(why) > 200 or (why and not why.isprintable()):
        raise Refused("The reason is one line of at most 200 characters.")
    tickets.no_secret(root, {"reason": why}, "task")  # R5.2

    def op(t):
        item = _mark_wont_do(t, cid, by, why)
        tickets._drop_step_questions(root, t, by)
        return item

    return tickets.apply_op(root, tid, op, by=by)


def _mark_wont_do(t: dict, cid: str, by: str, why: str = "") -> dict:
    """Inside an apply_op: mark step `cid` won't do for the person `by` (check_wont_do, or their yes to a
    "won't do?" question tied to the step)."""
    item = _item(t, cid)
    if item.get("done"):
        raise Refused(f"{item['id']} is already done. Open it again first.")
    item["evidence"] = []
    _clear_doing(item)
    item["wont_do"] = True
    if why:
        item["reason"] = why
    else:
        item.pop("reason", None)
    item.update({"by": by, "at": tickets.now(), "wont_by": by, "wont_at": tickets.now()})
    history.created("steps", item)  # the step mark is core's own (like check_start)
    tickets.add_history(t, by, f"Marked {item['id']} as won't do")
    return item


def _open_wont_do(t: dict, item: dict, by: str) -> dict:
    """Inside an apply_op: a won't-do step is open again (check_reopen, or a yes changed to a no)."""
    for k in ("wont_do", "reason", "wont_by", "wont_at"):
        item.pop(k, None)
    _clear_doing(item)
    tickets.add_history(t, by, f"Reopened {item['id']}")
    return item


def answered_wont_do_yes(q: dict) -> bool:
    """This answered entry is a yes to its won't-do question: the option picked on a card or on Review
    (decision.picked), else the plain answer."""
    d = q.get("decision") or {}
    said = (
        d.get("picked") if d.get("action") == "use" and isinstance(d.get("picked"), str) else q.get("answer")
    )
    return isinstance(said, str) and wont_do_yes(q, said)


def wont_do_from_yes(ticket: dict, q: dict) -> dict | None:
    """The step that is won't do BECAUSE of a yes to `q` or to an answer `q` replaced (its reason is that
    yes), else None. A step the person marked themselves, or gave their own reason, is not this one."""
    qs = {x.get("id"): x for x in ticket.get("questions") or [] if isinstance(x, dict)}
    ids, x = set(), q
    while isinstance(x, dict) and x.get("id") not in ids:
        ids.add(x.get("id"))
        x = qs.get((x.get("decision") or {}).get("replaces"))
    for c in ticket.get("checklist") or []:
        if isinstance(c, dict) and c.get("id") == q.get("check") and c.get("wont_do"):
            return c if c.get("reason") in {f"Answered yes to {i}" for i in ids} else None
    return None


def _follow_changed_answer(ticket: dict, old: dict, new: dict, by: str) -> None:
    """Inside an apply_op, ORCH-5491: a changed answer to "Mark step cN as won't do?" moves the step with it.
    A new yes marks it; a yes changed to another answer opens it again, when it is won't do because of that
    yes (wont_do_from_yes)."""
    if answered_wont_do_yes(new):
        item = next((c for c in ticket.get("checklist") or [] if c.get("id") == new.get("check")), None)
        if item is not None and not item.get("done") and not item.get("wont_do"):
            _mark_wont_do(ticket, item["id"], by, f"Answered yes to {new['id']}")
    elif answered_wont_do_yes(old) and (item := wont_do_from_yes(ticket, old)) is not None:
        _open_wont_do(ticket, item, by)


_YES = re.compile(r"yes(?:\s*:.*)?", re.IGNORECASE | re.DOTALL)  # "yes", or "Yes: <why>" (#2309)


_WONT_WORDS_RE = re.compile(
    r"\b(?:won['\u2019]?t[ _-](?:be )?do(?:ne)?|will not (?:be )?do(?:ne)?)\b", re.IGNORECASE
)
_SKIP_RE = re.compile(r"\bskip(?:ped|ping)?\b", re.IGNORECASE)


def _asks_to_leave_out(text: str, cids: list[str]) -> bool:
    """A question that asks to leave its step out (the guards in _guard_question): "won't do" in any of the
    usual words, or "skip" together with the step itself ("c3", "step 3", "this step", "this item"). "Should
    the wizard skip the intro page?" is about the product, not the step (ORCH-5467)."""
    if _WONT_WORDS_RE.search(text):
        return True
    numbers = "|".join(re.escape(c.removeprefix("c")) for c in cids)
    step = rf"\b(?:(?:this|these) (?:step|item|task)s?|c\d+|(?:step|item|task)s? (?:{numbers}))\b"
    return bool(_SKIP_RE.search(text) and re.search(step, text, re.IGNORECASE))


def checks_of(q: dict) -> list[str]:
    """The steps a question belongs to: `checks` (one won't-do card for several, ORCH-4722), else `check`."""
    many = q.get("checks")
    if isinstance(many, list) and many and all(isinstance(c, str) for c in many):
        return list(many)
    return [q["check"]] if isinstance(q.get("check"), str) else []


def _wont_do_steps(cids: list[str]) -> str:
    """ "c2", "c2 and c3", "c2, c3 and c4"."""
    return cids[0] if len(cids) == 1 else ", ".join(cids[:-1]) + " and " + cids[-1]


def _wont_do_canon(cids: list[str]) -> re.Pattern:
    """The one won't-do question a yes counts for (WONT_DO_AGENT's words), for exactly these steps."""
    steps = re.escape(_wont_do_steps(cids))
    return re.compile(
        rf"Mark step{'s' if len(cids) > 1 else ''} {steps} as won['\u2019]t do\??", re.IGNORECASE
    )


def wont_do_yes(q: dict, ans: str) -> bool:
    """A person's yes to exactly the question WONT_DO_AGENT tells helpers to ask ("Mark step c2 as won't do?",
    tied to that step, with a yes option). ORCH-267: the yes marks the step; no second click. Only that exact
    wording counts, so a helper cannot word another question so that its yes also drops a step. A yes option
    is "yes" or "Yes: <why>"; the answer is that option (or a plain yes)."""
    cids, text = checks_of(q), q.get("text")
    if not cids or not isinstance(text, str) or q.get("card") is not None:  # ORCH-5881: never a card
        return False
    canon = _wont_do_canon(cids)
    yeses = [
        o.strip().casefold()
        for o in q.get("options") or []
        if isinstance(o, str) and _YES.fullmatch(o.strip())
    ]
    said = ans.strip().casefold()
    return bool(canon.fullmatch(text.strip())) and bool(yeses) and (said in yeses or said == "yes")


def _output_tail(root: Path, source: str | None, tid: str | None = None) -> str | None:
    """The last TAIL_MAX characters of a plain log file inside the workspace, or inside this ticket's own
    working copy (ORCH-2511: a helper that works in the copy writes its logs there; the copy only, never
    another ticket's), control characters removed. Only read as text, never run. All file rules live in
    saferead.safe_read_tail (no stdin, no dotfiles, no links) and hold inside the copy as well."""
    if source is None:
        return None
    base = root
    own = tickets.own_copy(root, tid) if tid else None
    if own is not None:
        real = Path(os.path.realpath(Path.cwd() / source))  # where the file really is (a link is followed)
        if real.is_relative_to(own) and not real.is_relative_to(Path(root).resolve()):
            base = own
    data = saferead.safe_read_tail(base, source, 8192)
    if macheld.file_held(root, Path.cwd() / source):  # mac.md §2.1: the whole file, not only its end
        raise Refused(f"The output file: {macheld.KEPT_TEXT}")
    return clean_untrusted(data.decode("utf-8", "replace"), 100_000)[-tickets.TAIL_MAX :]


def check_record(
    root: Path,
    tid: str,
    cid: str,
    cmd: str,
    exit_code: int | None,
    output: str | None,
    by: str,
) -> tuple[dict, dict]:
    """Record that a command ran for a task: ONE `command` evidence with exit, ran_at, files_sig (when
    the folder
    is under git) and the output tail. It only stores what the agent says; `cmd` and the output are data,
    never
    run. The task is not marked done (that stays `orch check done`)."""
    from orch import filesig

    line = " ".join(clean_untrusted(cmd or "", 500).split())
    if not line:
        raise Refused('Say what ran, e.g. --cmd "uv run pytest -q".')
    # a wrong ticket or task is refused before anything is read; so is a step a person set aside
    _refuse_if_wont_do(_item(tickets.load(root, tid), cid), tid, cid)
    ev: dict = {"type": "command", "ref": line}
    if exit_code is not None:
        ev["exit"] = exit_code
    ev["ran_at"] = tickets.now()
    sig = filesig.files_sig(root)
    if sig:
        ev["files_sig"] = sig
    tail = _output_tail(root, output, tid)
    if tail:
        ev["output_tail"] = tail
    # as given and as it would be kept
    tickets.refuse_secret_in_evidence(root, [{"type": "command", "ref": cmd}, ev])
    parse_evidence(json.dumps(ev))  # same checks as every proof
    ev["by"], ev["at"] = by, tickets.now()

    def op(t):
        item = _item(t, cid)
        _refuse_if_wont_do(item, tid, cid)  # as check_note: its run would read as a failed task
        tickets.add_evidence(item, [ev], trim=True)
        tickets.add_history(
            t,
            by,
            f"Recorded a check run for {item['id']}"
            + (f" (exit {exit_code})" if exit_code is not None else ""),
        )
        return item

    t, item = tickets.apply_op(root, tid, op, by=by)
    if exit_code and _failed_twice(item):
        _up_after_failures(root, tid, item)
    return t, item


def check_note(root: Path, tid: str, cid: str, text: str, by: str) -> tuple[dict, dict]:
    """ORCH-2513: a note on a step that is still open (a hand-over, what is left, where to look): ONE `note`
    evidence. The step is not marked done (that stays `orch check done`), and a done step keeps its state."""
    if not isinstance(text, str) or not text.strip():
        raise Refused('Say what the note is, e.g. orch check note <id> <step> "what is left to do".')
    raw = json.dumps({"type": "note", "ref": text.strip()})
    _item(tickets.load(root, tid), cid)  # a wrong ticket or step is refused before anything else
    tickets.refuse_secret_in_evidence(root, [raw])
    ev = parse_evidence(raw)  # same checks as every proof
    ev["by"], ev["at"] = by, tickets.now()

    def op(t):
        item = _item(t, cid)
        _refuse_if_wont_do(item, tid, cid)
        tickets.add_evidence(item, [ev])
        tickets.add_history(t, by, f"Note on {item['id']}")
        return item

    return tickets.apply_op(root, tid, op, by=by)


def _failed_twice(item: dict) -> bool:
    """The step's last two recorded check runs both failed (a non-zero exit)."""
    runs_ = [e for e in item.get("evidence") or [] if e.get("type") == "command" and "exit" in e]
    return len(runs_) >= 2 and all(e.get("exit") not in (0, None) for e in runs_[-2:])


def _up_after_failures(root: Path, tid: str, item: dict) -> None:
    """Two failed checks on one step: a ticket orch put on Sonnet moves up to Opus by itself. Never fails
    the record (a person's choice stays; a live session switches at its next turn end)."""
    from orch import modelpick, runs_switch

    t = tickets.load(root, tid)
    cur = modelpick.chosen(t)
    if not cur or cur["name"] not in modelpick.SMALL or modelpick.by_person(t):
        return
    step = " ".join(str(item.get("text") or "").split())[:80]
    why = f'two checks failed on the step "{step}"' if step else "two checks failed on one step"
    with contextlib.suppress(Refused):
        t, moved = tickets.move_up(root, tid, why, "orch")
        if moved:
            with contextlib.suppress(Exception):
                runs_switch.switch_model(root, tid, "opus", "orch")


def check_exists(root: Path, tid: str, cid: str) -> None:
    _item(tickets.load(root, tid), cid)


def check_takes_evidence(
    root: Path, tid: str, cid: str, evidence: list[str], proves: list[str] | None = None
) -> None:
    """Before `orch check done` copies a file: the step exists, no person set it aside, every other evidence
    of the call is well-formed and `proves` holds no secret. A refusal after the copy left the file in
    evidence/ with no step."""
    _refuse_if_wont_do(_item(tickets.load(root, tid), cid), tid, cid)
    tickets.no_secret(root, {"proves": "\n".join(proves or [])}, "task")
    for e in evidence:
        parse_evidence(e)


def check_edit(
    root: Path,
    tid: str,
    cid: str,
    text: str | None,
    by: str,
    if_revision: int | None = None,
    was: str | None = None,
    covers: str | None = None,
) -> tuple[dict, dict]:
    if text is None and covers is None:
        raise Refused("Say the new text or --covers.")
    if text is not None and not text.strip():
        raise Refused("A checklist item needs text. Say what to do: orch check add <ticket> '<text>'")
    covers = _clean_covers(covers)
    tickets.no_secret(root, {"text": text, "covers": covers}, "task")  # R5.2, as check_add

    def op(t):
        item = _item(t, cid)
        _person_only(by, item, tid, cid)
        if text is not None:
            before = item.get("text")
            item["text"] = text.strip()
            # ORCH-240: the Activity shows the old and the new task text
            tickets.add_history(
                t,
                by,
                f"Renamed {item['id']} (was: {tickets._edit_snip(before)} | "
                f"now: {tickets._edit_snip(item['text'])})",
            )
        if covers is not None:
            item["covers"] = covers
            if text is None:
                tickets.add_history(t, by, f"Linked {item['id']} to Done when")
        return item

    expect = None
    if was is not None:  # ORCH-5120: the step as stored (c1), also when it was named by its number (1)
        expect = (f"checklist.{_item(tickets.load(root, tid), cid)['id']}.text", was)
    return tickets.apply_op(root, tid, op, expect=expect, if_revision=if_revision, by=by)


def check_move(root: Path, tid: str, cid: str, after: str, by: str) -> tuple[dict, dict]:
    def op(t):
        item = _item(t, cid)
        other = _item(t, after)  # ORCH-5120: either may be named by its plain number
        if other is item:
            raise Refused("A check cannot follow itself.")
        t["checklist"].remove(item)
        t["checklist"].insert(t["checklist"].index(other) + 1, item)
        tickets.add_history(t, by, f"Moved {item['id']} after {other['id']}")
        return item

    return tickets.apply_op(root, tid, op, by=by)


def check_remove(root: Path, tid: str, cid: str, by: str) -> tuple[dict, dict]:
    """Allowed, except a Won't do step: that is a person's decision (decided under the lock). The history line
    keeps the step text and its proof."""

    def op(t):
        item = _item(t, cid)
        _person_only(by, item, tid, cid)  # an agent cannot delete a person's decision
        t["checklist"].remove(item)
        proof = ", ".join(proof_label(e) for e in item.get("evidence", []))
        state = "was done" if item.get("done") else "was open"
        tickets.add_history(
            t,
            by,
            # the id as stored: _next_step_id reads this line, so the number is never handed out again
            f"Removed step {item['id']} '{item['text']}' ({state}"
            + (f"; evidence: {proof})" if proof else ")"),
        )
        return item

    return tickets.apply_op(root, tid, op, by=by)


def check_reopen(root: Path, tid: str, cid: str, by: str) -> tuple[dict, dict]:
    """Open again; the old proof stays in the history line. A Won't do step is a person's decision: only a
    person undoes it. Decided HERE, under the ticket lock, on the ticket as it is now (no check-then-act
    gap, and a ticket that cannot be read refuses)."""

    def op(t):
        item = _item(t, cid)
        if item.get("wont_do"):
            _person_only(by, item, tid, cid)
            return _open_wont_do(t, item, by)
        proof = ", ".join(proof_label(e) for e in item.get("evidence", []))
        item["done"] = False
        item["evidence"] = []
        _clear_doing(item)
        tickets.add_history(t, by, f"Reopened {item['id']}" + (f" (old evidence: {proof})" if proof else ""))
        return item

    return tickets.apply_op(root, tid, op, by=by)


def check_start(root: Path, tid: str, cid: str, by: str) -> tuple[dict, dict]:
    """Mark a step as being worked on; the mark on any other step goes."""

    def op(t):
        item = _item(t, cid)
        if item.get("done"):
            raise Refused(f"{cid} is already done. Reopen it first: orch check reopen {tid} {cid}")
        _refuse_if_wont_do(item, tid, cid)
        for c in t["checklist"]:
            _clear_doing(c)
        item.update({"state": "doing", "by": by, "at": tickets.now()})
        history.created("steps", item)  # the step-start point: this mark is core's own (like evidence)
        return item

    return tickets.apply_op(root, tid, op, by=by)


def check_stop(root: Path, tid: str, cid: str, by: str) -> tuple[dict, dict]:
    def op(t):
        item = _item(t, cid)
        _clear_doing(item)
        return item

    return tickets.apply_op(root, tid, op, by=by)


def doing_stale(root: Path, ticket: dict, item: dict, at: float | None = None) -> bool:
    """A 'doing' mark that is older than 2 h, or while a run record exists without a live process."""
    try:
        age = (at or time.time()) - datetime.strptime(item["at"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=UTC
        ).timestamp()
    except (KeyError, ValueError):
        return True
    if age > tickets.DOING_STALE_SECONDS:
        return True
    if not tickets.ID_RE.match(str(ticket.get("id", ""))):
        return False  # never build a path from anything that is not a ticket id
    rec = root / ".orch" / "run" / "tickets" / f"{ticket['id']}.json"
    if rec.is_file():
        from orch import services

        try:
            pid = json.loads(rec.read_text(encoding="utf-8")).get("pid")
        except (OSError, ValueError, AttributeError):
            return False
        return not services.pid_alive(pid)
    return False


def ref_add(
    root: Path, tid: str, target: str, by: str, kind: str | None = None, title: str | None = None, kinds=()
) -> tuple[dict, dict, bool]:
    from orch import refs

    t = tickets.load(root, tid)
    value = refs.detect(root, t["id"], target, kind, title, kinds)
    tickets.no_secret(root, {k: v for k, v in value.items() if isinstance(v, str)}, "reference")
    identity = {k: v for k, v in value.items() if k != "title" and (k != "kind" or "url" not in value)}
    added = True
    result = None

    def op(ticket):
        nonlocal added, result
        values = refs.local_refs_to_write(root, ticket["id"]) if value.get("local") else ticket["refs"]
        result = next((r for r in values if all(r.get(k) == v for k, v in identity.items())), None)
        if result is not None:
            added = False
            if value.get("kind") == "url" and kind is None:
                value["kind"] = result["kind"]
            if all(result.get(k) == v for k, v in value.items()):
                return tickets.NO_WRITE
            result.update(value)
            verb = "Changed link"
        else:
            result = {**value, "at": tickets.now(), "by": by}
            values.append(result)
            history.created("refs", result)  # the ref-add point: this exact object is core's
            verb = "Added link"
        if value.get("local"):
            refs.write_local(root, ticket["id"], values)
            return tickets.NO_WRITE
        tickets.add_history(ticket, by, f"{verb} {refs.target(result)}")
        return result

    t, _ = tickets.apply_op(root, t["id"], op, by=by)
    return t, result, added


def ref_remove(root: Path, tid: str, target: str, by: str) -> tuple[dict, dict]:
    from orch import refs

    t = tickets.load(root, tid)
    wanted = None
    if not target.isdecimal():
        try:
            wanted = refs.detect(root, t["id"], target, check_exists=False)
        except Refused:  # a file that became a link is refused by detect: match its stored text instead
            import posixpath

            text = target.replace("\\", "/")
            line = re.fullmatch(r"(.+):([0-9]+)", text)
            wanted = dict(path=posixpath.normpath(line[1] if line else text))
            if line:
                wanted["line"] = int(line[2])
    result = None

    def op(ticket):
        nonlocal result
        values = refs.numbered({"refs": ticket["refs"] + refs.local_refs(root, ticket["id"])})
        result = next(
            (
                r
                for n, r in values
                if isinstance(r, dict)
                and (
                    n == int(target)
                    if target.isdecimal()
                    else all(r.get(k) == v for k, v in wanted.items() if k != "kind")
                )
            ),
            None,
        )
        if result is None:
            raise Refused(f"{ticket.get('key') or ticket['id']} has no link {target}.")
        if result.get("local"):
            local = refs.local_refs_to_write(root, ticket["id"])
            local.remove(result)
            refs.write_local(root, ticket["id"], local)
            return tickets.NO_WRITE
        ticket["refs"].remove(result)
        tickets.add_history(ticket, by, f"Removed link {refs.target(result)}")
        return result

    t, _ = tickets.apply_op(root, t["id"], op, by=by)
    return t, result


def ref_set(root: Path, tid: str, target: str, status: str, by: str) -> tuple[dict, dict, bool]:
    """Record the state of a web reference as the helper last saw it: `status` and `seen_at`; `at` and `by`
    keep who added it. `status` is a lower-case word (refs.STATUS_RE) or "" to clear it. Returns
    (ticket, reference, changed); nothing is written when the state is already that."""
    from orch import refs

    status = status.strip()
    if status and not refs.STATUS_RE.fullmatch(status):
        raise Refused("A state is a short lower-case word such as open, closed, merged or in review.")
    t = tickets.load(root, tid)
    key = t.get("key") or t["id"]
    wanted = None
    if not target.isdecimal():
        try:
            wanted = refs.detect(root, t["id"], target, check_exists=False)
        except Refused:
            wanted = None
    result, changed = None, False

    def op(ticket):
        nonlocal result, changed
        values = refs.numbered({"refs": ticket["refs"] + refs.local_refs(root, ticket["id"])})
        result = next(
            (
                r
                for n, r in values
                if isinstance(r, dict)
                and (
                    n == int(target)
                    if target.isdecimal()
                    else wanted is not None and all(r.get(k) == v for k, v in wanted.items() if k != "kind")
                )
            ),
            None,
        )
        if result is None:
            raise Refused(f"{key} has no link {target}. See them: orch ref list {key}")
        if "url" not in result or result.get("local"):
            raise Refused("That link is not a web address. Only web links have a state.")
        old = result.get("status") or ""
        if old == status:
            return tickets.NO_WRITE
        changed = True
        if status:
            result["status"] = status
        else:
            result.pop("status", None)
        result["seen_at"] = tickets.now()
        name = refs.ref_name(result, root)
        tickets.add_history(ticket, by, f"Link {name}: status {old or 'none'} -> {status or 'none'}")
        return result

    t, _ = tickets.apply_op(root, t["id"], op, by=by)
    return t, result, changed


def merge_refresh(
    root: Path, tid: str, addon: str, out: dict, by: str, schema: dict | None
) -> tuple[dict, list]:
    """Merge what an add-on's refresh act printed: links matched by url change only title, status and thumb;
    ext only under the add-on's own name (checked with its schema). One history line per change.
    Returns (ticket, changes) with changes = [{what, url?, field, old, new}]."""
    from orch import refs, startnote

    if not isinstance(out, dict):
        raise Refused(f"The {addon} add-on did not say what to update.")
    upd = out.get("refs") or []
    ext = out.get("ext") or {}
    if not isinstance(upd, list) or not isinstance(ext, dict) or set(ext) - {addon}:
        raise Refused(f"The {addon} add-on may only update refs and ext.{addon}.")
    mine = ext.get(addon) or {}
    if not isinstance(mine, dict):
        raise Refused(f"The {addon} add-on sent ext.{addon} that is not an object.")

    def op(t):
        changes = []
        for u in upd:
            if not isinstance(u, dict) or not isinstance(u.get("url"), str):
                continue
            cur = next((ln for ln in t["refs"] if isinstance(ln, dict) and ln.get("url") == u["url"]), None)
            if cur is None:
                continue
            name = refs.one_line(cur.get("title") or refs.short_url(cur["url"]))
            for f in ("title", "status", "thumb"):
                v = u.get(f)
                if f not in u or v == cur.get(f):
                    continue
                if v is not None and not isinstance(v, str):
                    continue
                if f == "title" and v is not None:
                    v = refs.one_line(v) or None
                    if v == cur.get(f):
                        continue
                if f == "status" and v is not None and not refs.STATUS_RE.fullmatch(v):
                    continue
                if f == "thumb" and v is not None and not re.fullmatch(r"artifacts/[A-Za-z0-9_.-]{1,100}", v):
                    continue
                changes.append(
                    {"what": "link", "url": cur["url"], "name": name, "field": f, "old": cur.get(f), "new": v}
                )
                if v is None:
                    cur.pop(f, None)
                else:
                    cur[f] = v
        if mine:
            old = (t.get("ext") or {}).get(addon)
            old = old if isinstance(old, dict) else {}
            merged = {**old, **mine}
            if schema is not None:
                tickets.validate_ext(schema, merged, addon)
            for k, v in mine.items():
                if old.get(k) != v:
                    changes.append({"what": "ext", "name": k, "field": k, "old": old.get(k), "new": v})
            if merged != old:
                startnote.field_set(root, tid, addon, mine, by, schema)
                t.setdefault("ext", {})[addon] = merged
        if not changes:
            return tickets.NO_WRITE
        for c in changes:
            what = f"{c['name']} {c['field']}" if c["what"] == "link" else c["field"]
            old, new = (refs.one_line("-" if v in (None, "") else v, 120) for v in (c["old"], c["new"]))
            tickets.add_history(t, by, f"{addon} refresh: {what} {old} -> {new}")
        return changes

    t, changes = tickets.apply_op(root, tid, op, by=by)  # an agent can run an add-on refresh: its real actor
    return t, changes or []


from orch import tickets  # noqa: E402  (see the module text above)
