"""The server part of a release (split off releasekeeper.py, ORCH-6977): prepare the changed servers, ask the
person on a card, and act on the answer: a deploy ticket here, or one request to the workspace that installs
(releasehandover.py). `w` is the keeper's World. Nothing here changes production."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

from orch import releasehandover
from orch.errors import Refused


def deploy_card_args(role: str, dep: dict, facts: bool = True) -> list[str]:
    """The `orch ask` words of the deploy card: one short question, each server's prepared line a fact."""
    from orch import releasekeeper as rk

    n, what, prep = dep["n"], dep["what"], dep.get("prep") or {}
    by = dep.get("by")
    yes = f"Ask {by} now" if by else "Deploy now"
    options = [yes, "Already deployed", "Later"]
    # a server prepared before the "another workspace installs" setting: no server key here to speak of
    other = {"ssh": False} if by else {}
    lines = [prep_line(x, {**(prep.get(x) or {}), **other}) for x in what.split(" and ")] if facts else []
    q = f"Release {n} {rk.DEPLOY_ASK} {what} server. "
    q += f"Shall I ask the {by} workspace to install it?" if by else "Deploy it to production now?"
    args = [role, *rk.card_question(q, lines, options)]
    for o in options:
        args += ["--option", o]
    return [*args, "--recommend", yes, "--json"]


def deploy_card(w, role: str, dep: dict) -> None:
    """The Deploy now / Already deployed / Later card for the prepared servers of a release. When `orch ask`
    refuses it, the same card without the facts is tried at once (a fact orch refuses never hides the card);
    when that fails too, the refusal is kept in ask_error and the next try waits (ask_next, ASK_WAITS_MIN)."""
    from orch import releasekeeper as rk

    dep["ask_attempts"] = int(dep.get("ask_attempts") or 0) + 1
    dep["ask_at"] = rk.now().isoformat()
    what = dep["what"]
    r = w.act(f"deploy-card:{what}", lambda: w.ask(deploy_card_args(role, dep)))
    qid = rk._asked_id(r)
    if not qid and r is not None and not w.dry and w.sim is None:
        first = rk.refusal(r)
        r = w.ask(deploy_card_args(role, dep, facts=False))
        qid = rk._asked_id(r)
        why = first if qid else (rk.refusal(r) or first)
    else:
        why = rk.refusal(r) if r is not None else ""
    if qid:
        dep["qid"] = qid
        for k in ("ask_error", "ask_next"):
            dep.pop(k, None)
    elif not w.dry and w.sim is None:
        dep["ask_error"] = "The deploy question was not saved" + (f": {why}" if why else ".")
        dep["ask_next"] = (rk.now() + rk.ask_wait(dep["ask_attempts"])).isoformat()
        w.did[-1] += " failed"
    else:
        dep["ask_next"] = (rk.now() + rk.ask_wait(dep["ask_attempts"])).isoformat()


def deploy_answered(w, st: dict, role: str, dep: dict) -> list[str]:
    from orch import releasekeeper as rk

    # since when it waits (orch needs): a deploy from before ORCH-4076 kept no time
    dep.setdefault("at", dep.get("ask_at") or rk.now().isoformat())
    parts = dep["what"].split(" and ")
    if dep.get("asked"):  # the other workspace was asked: wait until the servers answer with the release
        if not all(w.running(x, dep.get("sha") or "") for x in parts):
            return [f"deploy: asked {dep['by']}; {dep['what']} does not run release {dep['n']} yet"]
        st["deploy"] = None
        w.record_deployed(parts, dep["sha"], f"{dep['by']} (the server's health page)")
        w.note(role, f"Release {dep['n']}: the {dep['what']} server runs it now.")
        return [f"deploy: {dep['what']} runs release {dep['n']} now"]
    if dep.get("host") and w.cfg.deploy_by:  # waited for a server key: another workspace installs now
        dep.pop("host")
        if dep.get("sha") and all(w.running(x, dep["sha"]) for x in parts):
            st["deploy"] = None
            w.record_deployed(parts, dep["sha"], "release keeper (the server's health page)")
            w.note(role, f"Release {dep['n']}: the {dep['what']} server already runs it; nothing to install.")
            return [f"deploy: {dep['what']} already runs release {dep['n']}"]
        dep["by"] = w.cfg.deploy_by
        deploy_card(w, role, dep)
        return [f"deploy: {dep.get('ask_error') or 'deploy card asked'}"]
    if dep.get("host"):  # #2060: the card waits until the deploy host answers and runs the service
        host = w.host_problem(parts)
        if host:
            dep["host"] = host
            return [f"deploy: release {dep['n']} has no deploy card yet: {host}"]
        dep.pop("host")
        for x in parts:
            if isinstance((dep.get("prep") or {}).get(x), dict):
                dep["prep"][x]["prod"] = w.prod_sha(x)
        deploy_card(w, role, dep)
        return [f"deploy: the deploy host answers now; {dep.get('ask_error') or 'deploy card asked'}"]
    ticket = w.ticket(role)
    if not dep.get("qid"):
        # Recover a successful ask whose output was lost before trying again. Old releases kept no id.
        prefix = f"Release {dep['n']} {rk.DEPLOY_ASK} {dep['what']} server."
        question = next(
            (q for q in ticket.get("questions", []) if str(q.get("text", "")).startswith(prefix)), None
        )
        if question and question.get("id"):
            dep["qid"] = question["id"]
            for k in ("ask_error", "ask_next"):
                dep.pop(k, None)
        elif not question:
            parts = dep["what"].split(" and ")
            if dep.get("sha") and all(w.running(x, dep["sha"]) for x in parts):
                st["deploy"] = None  # deployed by hand while the card could not be saved: nothing to ask
                return [f"deploy: {dep['what']} already runs release {dep['n']}; no deploy card needed"]
            due = rk.ts(dep.get("ask_next"))
            if due and rk.now() < due:  # ORCH-4076: tried again after a growing wait, never given up
                return [
                    f"deploy: release {dep['n']} card not saved ({dep.get('ask_error') or 'no answer'}); "
                    f"next try {due.strftime('%H:%M')} UTC"
                ]
            deploy_card(w, role, dep)
            return [
                "deploy: deploy card asked"
                if dep.get("qid")
                else f"deploy: {dep.get('ask_error') or 'the question was not saved'}; it will be retried"
            ]
    ans = deploy_answer(ticket, dep["n"], dep.get("qid"), w.root if w.sim is None else None)
    by = dep.get("by")
    yes = f"Ask {by} now" if by else "Deploy now"
    if ans == yes and dep.get("sha") and all(w.running(x, dep["sha"]) for x in parts):
        st["deploy"] = None  # deployed by hand between the card and the answer: no second production deploy
        w.note(role, f"Release {dep['n']}: the {dep['what']} server already runs it; no deploy ticket.")
        return [f"deploy: {dep['what']} already runs release {dep['n']}"]
    if not ans and dep.get("qid") and dep.get("sha") and all(w.running(x, dep["sha"]) for x in parts):
        return take_back_card(w, st, role, dep)  # ORCH-7026: installed another way while the card was open
    if ans == "Already deployed":
        if dep.get("sha"):
            w.record_deployed(parts, dep["sha"], "owner (Already deployed)")
        st["deploy"] = None
        return [f"deploy: the owner said {dep['what']} is already deployed"]
    if by and ans == yes:
        return hand_over(w, st, role, dep)
    if ans == "Deploy now":
        tid = w.new_ticket(
            role,
            f"Deploy release {dep['n']} {dep['what']} to production",
            f"The owner said Deploy now. Deploy the {dep['what']} server of release {dep['n']} to "
            "production with the usual procedure (CI artifact, backup, health checks). No tests on "
            "production. When the health "
            f"checks answer, write down what runs there: orch github release-deployed "
            f"{dep['what'].replace(' and ', ',')}={dep.get('sha') or '<release commit>'}"
            + helper_steps(dep.get("prep") or {}, w.cfg.deploy_script),
            "The production health checks answer with the new version",
            priority="high",
        )
        st["deploy"] = None
        return [f"deploy go: ticket {tid}"]
    if ans:
        st["deploy"] = None
        return [f"deploy: the owner said {ans}"]
    return []


def take_back_card(w, st: dict, role: str, dep: dict) -> list[str]:
    """The servers run the release without an answer: the open card leaves the person's list."""
    from orch import releasekeeper as rk

    n, what = dep["n"], dep["what"]
    why = f"The {what} server already runs release {n}."
    r = w.act(f"take-back:{dep['qid']}", lambda: w.ask([role, "--take-back", dep["qid"], why]))
    if w.dry:
        return [f"deploy: would take back the card of release {n}: {what} already runs it"]
    if r is not None and r.returncode != 0:  # kept: the next pass tries again
        return [f"deploy: release {n} card not taken back: {rk.refusal(r) or 'no answer'}"]
    st["deploy"] = None
    w.note(role, f"Release {n}: the {what} server already runs it; the install question is taken back.")
    return [f"deploy: {what} already runs release {n}; card taken back"]


def hand_over(w, st: dict, role: str, dep: dict) -> list[str]:
    """The owner's yes: one text to the workspace that installs. Not sent: kept and tried again after growing
    waits. Sent: with health pages the deploy waits until the servers answer with the release (orch needs
    turns it red after a day); without them the note on the role ticket is the end of it."""
    from orch import releasekeeper as rk

    by, what, n = dep["by"], dep["what"], dep["n"]
    due = rk.ts(dep.get("send_next"))
    if due and rk.now() < due:
        return [f"deploy: release {n} not sent to {by} ({dep.get('send_error')}); next try {due:%H:%M} UTC"]
    text, summary = releasehandover.message(dep, role, w.cfg.repo, w.cfg.health)
    args = ["relay", "send", by, text, "--summary", summary, "--ticket", role, "--by", rk.BY]

    def send():
        try:
            return w.orch(args)
        except (subprocess.TimeoutExpired, OSError) as e:
            return SimpleNamespace(returncode=1, stdout="", stderr=str(e))

    r = w.act(f"send:{by} release {n}", send)
    if w.dry:
        return [f"deploy: would ask {by} to install release {n}"]
    if r is not None and r.returncode != 0:
        dep["send_attempts"] = int(dep.get("send_attempts") or 0) + 1
        dep["send_error"] = rk.refusal(r) or "no answer"
        dep["send_next"] = (rk.now() + rk.ask_wait(dep["send_attempts"])).isoformat()
        w.did[-1] += " failed"
        return [f"deploy: release {n} not sent to {by} ({dep['send_error']}); it will be retried"]
    for k in ("send_error", "send_next"):
        dep.pop(k, None)
    w.note(role, f"Release {n}: asked {by} to install the {what} server.")
    if all(x in w.cfg.health for x in what.split(" and ")):
        dep["asked"] = rk.now().isoformat()
    else:
        st["deploy"] = None
    return [f"deploy: asked {by} to install release {n}"]


def prepare(w, part: str, n: int, sha: str, base: str) -> dict:
    """Deploy preparation of one server, no production change: {"ready", "run", "path", "sha256", "prod",
    "live", "needs", "why"}. A step that cannot be done says why; the deploy helper then does it by hand."""
    out: dict = {"ready": False}
    rec = w.deployed().get(part)
    known = rec["sha"] if isinstance(rec, dict) and rec.get("sha") else base
    if w.cfg.deploy_by:
        out["ssh"] = False  # the card says nothing about a server key
        out["unread"] = part in w.cfg.health and not w.live_commit(part)
    try:
        out["needs"] = w.needs_person(w.live_commit(part) or known, sha, part)
    except (Refused, OSError, subprocess.TimeoutExpired) as e:
        out["needs"] = [f"could not compare: {str(e)[:80]}"]
    try:
        run = w.built_run(part, sha)
        if not run:
            out["why"] = f"no green {part} build of this tree yet"
            return out
        out["run"] = run.get("databaseId")
        dest = w.cfg.stage_dir / f"{part}-r{n}"
        of = str(run.get("headSha") or "")
        got = w.act(f"fetch:{part} run {out['run']}", lambda: w.fetch_built(part, out["run"], dest, of))
        if got is None and w.sim is not None:
            got = w.fetch_built(part, out["run"], dest, of)
        if got is None:  # dry run
            out["why"] = "dry run: not fetched"
            return out
        if not got.get("linux"):
            out["why"] = "the built program is not for Linux x86_64"
            return out
        if not got.get("commit"):
            out["why"] = "the built program does not name the commit of its run"
            return out
        out.update(path=got.get("path"), sha256=got.get("sha256"), commit=of, ready=True)
        w.drop_old_stages(part)
    except (Refused, OSError, subprocess.TimeoutExpired, ValueError) as e:
        out["why"] = f"fetch failed: {str(e)[:120]}"
        return out
    out["prod"] = w.prod_sha(part)
    out["live"] = bool(out["prod"] and out["prod"] == out.get("sha256"))
    return out


def prep_line(part: str, p: dict) -> str:
    """One plain sentence for the deploy card."""

    if not p.get("ready"):
        return f"The {part} server is not prepared ({p.get('why') or 'unknown'}); it is fetched at install."
    needs = "; ".join(p.get("needs") or []) or "no new settings or data changes"
    line = f"The {part} server is fetched and checked ({needs})."
    if p.get("unread"):
        line += f" What the {part} server runs now could not be read from its health page."
    if p.get("ssh", True) and not p.get(
        "prod"
    ):  # after the 19 Nov server move the deploy host pointed at the stopped server, unnoticed
        line += (
            f" Production's {part} program could not be read over ssh: check that the deploy host and key "
            "settings (github.release_deploy_host, github.release_deploy_key) point at the server that runs "
            "it now."
        )
    return line


def helper_steps(prep: dict, script: str | None = None) -> str:
    """The prepared facts for the deploy helper, so the go costs a short run."""
    lines = []
    for part, p in prep.items():
        if p.get("ready"):
            how = f"install with {script} {part} {p['path']}" if script else "install it"
            lines.append(
                f"\n{part}: prepared program {p['path']} (sha256 {p['sha256']}, CI run {p.get('run')}); "
                f"production runs sha256 {p.get('prod') or 'unknown'}. Back up the program and the "
                f"database first, then {how}."
            )
        else:
            lines.append(
                f"\n{part}: not prepared ({p.get('why') or 'unknown'}): fetch the CI artifact yourself, "
                "only from a ci run of a push to develop or main."
            )
        if p.get("needs"):
            lines.append(f" Look at: {'; '.join(p['needs'])}.")
    return "".join(lines)


def deploy_answer(ticket: dict, n: int, qid: str | None = None, root: Path | None = None) -> str | None:
    """A person's answer to the deploy card: the very question the keeper asked (its id; the words only for a
    card asked before ids were kept), answered by a human:. Anything else is no answer: "Deploy now" leads to
    production, so an agent's answer never counts, and with `root` the ticket is read through
    history.acted_ticket, where an answer this computer cannot prove (a synced one, one a limited helper
    wrote) is not a human: one."""
    from orch import releasekeeper as rk

    if root is not None:
        from orch import history

        ticket = history.acted_ticket(root, ticket)
    for q in ticket.get("questions") or []:
        if qid is not None and q.get("id") != qid:
            continue
        if qid is None and f"Release {n} {rk.DEPLOY_ASK}" not in (q.get("text") or ""):
            continue
        if not q.get("answer") or not str(q.get("answered_by") or "").startswith("human:"):
            continue
        return q["answer"]
    return None
