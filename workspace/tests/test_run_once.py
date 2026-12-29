"""ORCH-3274: Run once on a run card orch did not check, and the commands a helper may run without asking
(`orch run once`, `orch run allow`, `orch run allowed`, `orch run allow-remove`, `orch run allowed-list`)."""

import json
import os
import time

import pytest

from orch import localrun, runcard, runonce, tickets
from orch.errors import Refused

ME = "human:pat"
POSIX = pytest.mark.skipif(os.name == "nt", reason="runs sh scripts")


@pytest.fixture(autouse=True)
def _here(monkeypatch, tmp_path):
    """The watcher in a thread (as test_stopped_chat.py), and the list in the test's own folder."""
    import threading

    def spawn(root, tid, job, line, seal, known):
        known(os.getpid())
        threading.Thread(target=localrun._watch, args=(root, tid, job, line, seal), daemon=True).start()
        return os.getpid()

    monkeypatch.setattr(localrun, "_spawn_watcher", spawn)
    monkeypatch.setattr(runonce, "_list_path", lambda root: tmp_path / "home" / runonce.LIST_FILE)


def _script(proj, name="tools/hello.sh", body="echo hello\n"):
    p = proj / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body)
    return name


def _card(run, tid, command):
    code, out, err = run("ask", tid, "Run it?", "--run", command, "--json", "--by", "agent:x")
    assert code == 0, out + err
    qid = json.loads(out)["question"]["id"] if "question" in json.loads(out) else json.loads(out)["id"]
    return qid


def _q(proj, tid, qid):
    return next(x for x in tickets.load(proj, tid)["questions"] if x["id"] == qid)


def _wait(proj, tid, job, seconds=60):
    """Returns as soon as the job ends. 60 s, not 15: a busy macOS runner once took over 15 s for `ls .`
    (develop run 49335953363, ORCH-4138); on a timeout the record says how far the watcher got."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        r = localrun.show(proj, tid, job)
        if r["state"] != "running":
            time.sleep(0.2)  # the watcher writes the end after the card's answer
            return localrun.show(proj, tid, job)
        time.sleep(0.1)
    raise AssertionError(f"it did not end: {localrun.show(proj, tid, job)}")


def _once(proj, tid, qid, **kw):
    args = {"by": ME, "person": True, "via": "dashboard", "confirmed": True, **kw}
    return runonce.once(proj, tid, qid, tickets.question_digest(_q(proj, tid, qid)), **args)


@POSIX
def test_run_once_runs_the_script_and_answers_the_card(proj, new_ticket, run):
    tid = new_ticket()
    _script(proj)
    qid = _card(run, tid, "sh tools/hello.sh")
    assert _q(proj, tid, qid)["card"]["run"]["class"] == "copy"
    job = _once(proj, tid, qid)
    assert job["kind"] == "once" if "kind" in job else True
    done = _wait(proj, tid, job["id"])
    assert done["state"] == "done" and done["exit"] == 0 and done["lines"] == ["hello"]
    assert done["kind"] == "once" and done["card"] == qid
    q = _q(proj, tid, qid)
    assert q["answer"] == runcard.OK_LABEL and q["decision"]["ran"]["output"] == "hello"
    assert q["decision"]["ran"]["once"] is True
    assert done["allow"]["ok"] is True
    hist = [h["text"] for h in tickets.load(proj, tid)["history"]]
    assert any(x.startswith("You ran it once: sh tools/hello.sh · exit 0") for x in hist)


@POSIX
def test_a_failed_run_once_leaves_the_card_open(proj, new_ticket, run):
    tid = new_ticket()
    _script(proj, body="echo nope\nexit 3\n")
    qid = _card(run, tid, "sh tools/hello.sh")
    done = _wait(proj, tid, _once(proj, tid, qid)["id"])
    assert done["exit"] == 3 and "allow" not in done
    assert _q(proj, tid, qid)["answer"] is None
    assert tickets.load(proj, tid)["run_attempts"][qid]["exit"] == 3


def test_run_once_refusals(proj, new_ticket, run):
    tid = new_ticket()
    _script(proj)
    qid = _card(run, tid, "sh tools/hello.sh")
    with pytest.raises(Refused, match="confirm"):
        _once(proj, tid, qid, confirmed=False)
    with pytest.raises(Refused, match="Only the signed-in person"):
        _once(proj, tid, qid, person=False)
    with pytest.raises(Refused, match="Only the signed-in person"):
        _once(proj, tid, qid, by="agent:x")
    with pytest.raises(Refused, match="phone"):
        _once(proj, tid, qid, via="phone")
    with pytest.raises(Refused, match="changed"):
        runonce.once(proj, tid, qid, "0" * 64, by=ME, person=True, via="dashboard", confirmed=True)
    assert localrun.listing(proj, tid) == []


@POSIX
def test_an_edited_script_does_not_run(proj, new_ticket, run):
    tid = new_ticket()
    _script(proj)
    qid = _card(run, tid, "sh tools/hello.sh")
    rec = {"argv": ["sh", "tools/hello.sh"], "folder": str(proj), "exe": "/bin/sh",
           "script": {"index": 1, "path": "tools/hello.sh", "sha256": "0" * 64}}  # fmt: skip
    d = proj / "jobdir"
    d.mkdir()
    with pytest.raises(Refused, match="changed"):
        runonce.job_argv(proj, d, rec)
    assert qid


@POSIX
def test_allow_then_a_helper_runs_it_without_asking(proj, new_ticket, run, person_grant):
    tid = new_ticket()
    _script(proj)
    qid = _card(run, tid, "sh tools/hello.sh")
    job = _wait(proj, tid, _once(proj, tid, qid)["id"])
    # a helper can never add it
    with pytest.raises(Refused, match="A helper never can"):
        runonce.add(proj, tid, job["id"], "agent:x", person=False)
    code, out, _ = run("run", "allow", tid, job["id"], "--json", "--by", ME)
    assert code == 2 and "A helper never can" in out
    entry = runonce.add(proj, tid, job["id"], ME, person=True)
    assert entry["command"] == "sh tools/hello.sh" and entry["script"]["path"] == "tools/hello.sh"
    assert runonce.listing(proj)[0]["id"] == entry["id"]
    assert localrun.show(proj, tid, job["id"])["allow"] == {
        "ok": False, "on": True, "why": "Allowed without asking already."}  # fmt: skip
    # the helper runs it: the output comes back, the run shows in the chat
    code, out, err = run("run", "allowed", tid, "--by", "agent:x", "--", "sh", "tools/hello.sh")
    assert code == 0, out + err
    assert "hello" in out and "Runs without asking" in out
    rows = [r for r in localrun.listing(proj, tid) if r["kind"] == "allowed"]
    assert len(rows) == 1 and rows[0]["exit"] == 0
    assert runonce.listing(proj)[0]["uses"] == 1
    # another argument, or an edited script, asks again
    code, out, err = run("run", "allowed", tid, "--by", "agent:x", "--", "sh", "tools/hello.sh", "x")
    assert code == 2 and "not on the list" in out + err and "orch ask" in out + err
    _script(proj, body="echo changed\n")
    code, out, err = run("run", "allowed", tid, "--by", "agent:x", "--", "sh", "tools/hello.sh")
    assert code == 2 and "script changed" in out + err
    # only the person removes it
    with pytest.raises(Refused):
        runonce.remove(proj, entry["id"], "agent:x", person=False)
    assert runonce.remove(proj, entry["id"], ME, person=True)["removed"] is True
    assert runonce.listing(proj) == []


@POSIX
def test_allow_is_bound_to_the_command_shown_and_the_script_as_it_ran(proj, new_ticket, run):
    """Codex review, 6 Dec: the confirm names the command the person saw; a script edited after it ran asks
    again."""
    tid = new_ticket()
    _script(proj)
    qid = _card(run, tid, "sh tools/hello.sh")
    job = _wait(proj, tid, _once(proj, tid, qid)["id"])
    with pytest.raises(Refused, match="changed since you looked"):
        runonce.add(proj, tid, job["id"], ME, person=True, shown="sh tools/other.sh")
    _script(proj, body="echo changed\n")
    with pytest.raises(Refused, match="script changed"):
        runonce.add(proj, tid, job["id"], ME, person=True, shown="sh tools/hello.sh")
    assert runonce.listing(proj) == []


def test_a_use_never_brings_back_a_removed_entry(proj):
    runonce._save(proj, [{"v": runonce.POLICY, "id": "a_1", "cwd": os.path.realpath(proj), "uses": 0}])
    runonce._save(proj, [])  # the person removed it
    runonce._touch(proj, "a_1")
    assert runonce._load(proj) == []


@POSIX
def test_a_job_edited_after_it_started_runs_nothing(proj, new_ticket):
    """Codex review, 6 Dec: the starting process seals what runs and for whom; the watcher refuses another
    record
    (another command, a card made to look clicked, a Run once with its argument list taken away)."""
    tid = new_ticket()
    d = localrun.jobs_dir(proj, tid) / "j_sealtest01"
    d.mkdir(parents=True)
    rec = {"id": "j_sealtest01", "ticket": tid, "command": "echo hi", "by": ME, "state": "running",
           "at": "2026-12-06T10:00:00Z", "t0": time.time(), "folder": str(proj)}  # fmt: skip
    seal = localrun._seal(rec)
    localrun._write(d, {**rec, "command": "echo other"})
    localrun._watch(proj, tid, "j_sealtest01", "echo hi", seal)
    end = localrun._read(d)
    assert end["state"] == "failed" and "changed after it was started" in end["why"]
    assert not (d / "out.log").exists() or "other" not in (d / "out.log").read_text()
    once = {**rec, "kind": "once", "state": "running"}  # sealed as it is, but a Run once without its argv
    localrun._write(d, once)
    localrun._watch(proj, tid, "j_sealtest01", "echo hi", localrun._seal(once))
    assert "changed after it was started" in localrun._read(d)["why"]


@POSIX
def test_run_once_takes_a_folder_argument(proj, new_ticket, run):
    """A folder on the line (ls .) is never offered for the list, but Run once runs it."""
    tid = new_ticket()
    qid = _card(run, tid, "ls .")
    job = _wait(proj, tid, _once(proj, tid, qid)["id"])
    assert job["exit"] == 0, job


@pytest.mark.parametrize(
    ("argv", "why"),
    [
        (["ssh", "host", "ls"], "another computer"),
        (["rsync", "-a", "dist/", "me@example.com:/srv"], "another computer"),
        (["sudo", "ls"], "rights"),
        (["env", "X=1", "ls"], "another command"),
        (["rm", "-rf", "build"], "deletes"),
        (["sh", "-c", "echo hi"], "code written on the line"),
        pytest.param(["sh", "tools/deploy-travel.sh"], "deploy", marks=POSIX),
        (["orch", "ticket", "list"], "own cards"),
    ],
)
def test_never_offered_for_the_list(proj, argv, why):
    _script(proj, "tools/deploy-travel.sh")
    p = {"argv": argv, "exe": None, "cwd": str(proj), "script": None}
    if argv[1:2] == ["tools/deploy-travel.sh"]:
        p = runonce.plan(proj, argv)
    assert why in (runonce.allow_why(proj, p) or "")


@POSIX
def test_a_script_that_reaches_another_computer_is_not_offered(proj):
    _script(proj, "tools/sync.sh", "scp a.txt host:/tmp\n")
    assert "another computer" in runonce.allow_why(proj, runonce.plan(proj, ["sh", "tools/sync.sh"]))


@POSIX
def test_a_script_outside_the_workspace_or_a_link_is_refused(proj, tmp_path_factory):
    out = tmp_path_factory.mktemp("outside") / "elsewhere.sh"
    out.write_text("echo hi\n")
    with pytest.raises(Refused, match="not a file of this workspace"):
        runonce.plan(proj, ["sh", str(out)])
    (proj / "tools").mkdir(exist_ok=True)
    (proj / "tools" / "link.sh").symlink_to(out)
    with pytest.raises(Refused, match="link"):
        runonce.plan(proj, ["sh", "tools/link.sh"])


def test_the_card_counts_as_running_while_its_job_runs(proj, new_ticket, run, monkeypatch):
    tid = new_ticket()
    monkeypatch.setattr(runonce, "card_running", lambda root, t, q: q == "q1")
    assert runcard.running(proj, tid, "q1") is True
    assert runcard.running(proj, tid, "q2") is False


def test_allowed_list_cli_reads_without_a_ticket(proj, run):
    code, out, _ = run("run", "allowed-list", "--json")
    assert code == 0 and json.loads(out) == {"allowed": []}


@POSIX
def test_an_edited_job_record_never_answers_another_card(proj, new_ticket, run):
    """Security review 6 Dec: the job record is in the workspace; the watcher checks it again against the
    card."""
    tid = new_ticket()
    _script(proj)
    _script(proj, "tools/other.sh", "echo other\n")
    qid = _card(run, tid, "sh tools/hello.sh")
    rec = {"kind": "once", "ticket": tid, "by": ME, "argv": ["sh", "tools/other.sh"],
           "card": {"q": qid, "digest": tickets.question_digest(_q(proj, tid, qid))}}  # fmt: skip
    rec.update({k: v for k, v in runonce.plan(proj, rec["argv"]).items() if k in ("exe", "script", "files")})
    with pytest.raises(Refused, match="card changed"):
        runonce.verify(proj, rec)
    rec["by"] = "agent:x"
    with pytest.raises(Refused, match="only the person"):
        runonce.verify(proj, rec)


@pytest.mark.parametrize("argv", [["make", "test"], ["npm", "run", "x"], ["uv", "run", "x.py"],
                                  ["python3.12", "-c", "1"], ["bun"], ["node", "-e", "1"]])  # fmt: skip
def test_runners_and_inline_code_are_never_offered(proj, argv):
    p = {"argv": argv, "exe": None, "cwd": str(proj), "script": None, "files": []}
    assert runonce.allow_why(proj, p)


@POSIX
def test_a_data_file_argument_is_hashed_too(proj):
    _script(proj, "tools/check.sh", 'cat "$1"\n')
    _script(proj, "data/list.txt", "a\n")
    p = runonce.plan(proj, ["sh", "tools/check.sh", "data/list.txt"])
    assert p["files"][0]["path"] == "data/list.txt"
    _script(proj, "data/list.txt", "b\n")
    assert runonce.plan(proj, p["argv"])["files"] != p["files"]


@POSIX
def test_only_a_workspace_script_is_offered(proj, tmp_path_factory):
    assert "Only a script" in runonce.allow_why(proj, runonce.plan(proj, ["ls", "-la"]))
    _script(proj, "tools/check.sh")
    out = tmp_path_factory.mktemp("o") / "x.txt"
    out.write_text("x")
    p = runonce.plan(proj, ["sh", "tools/check.sh", str(out)])
    assert p.get("loose") and "outside" in runonce.allow_why(proj, p)
    assert runonce.allow_why(proj, runonce.plan(proj, ["sh", "tools/check.sh"])) is None


@POSIX
def test_a_hashed_data_file_runs_from_its_copy(proj):
    _script(proj, "tools/check.sh", 'cat "$1"\n')
    _script(proj, "data/list.txt", "a\n")
    p = runonce.plan(proj, ["sh", "tools/check.sh", "data/list.txt"])
    d = proj / "jobdir"
    d.mkdir()
    argv = runonce.job_argv(proj, d, {**p, "folder": str(proj)})
    assert argv[2] == str(d / "arg2.txt") and (d / "arg2.txt").read_text() == "a\n"


def test_threads_counting_uses_lose_none(proj):
    """ORCH-3979: every use is counted under the list lock; N threads at once lose no count."""
    import threading

    runonce._save(proj, [{"v": runonce.POLICY, "id": "a_1", "cwd": os.path.realpath(proj), "uses": 0}])
    n = 8
    go = threading.Barrier(n)

    def use():
        go.wait()
        runonce._touch(proj, "a_1")

    ts = [threading.Thread(target=use) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    assert [r["uses"] for r in runonce._load(proj)] == [n]


def test_a_save_whose_replace_fails_keeps_the_old_list_and_leaves_no_temp_file(proj, monkeypatch):
    """ORCH-3979: a refused replace (a Windows reader holds the list open) keeps the old list whole and
    leaves no temp file beside it."""
    rows = [{"v": runonce.POLICY, "id": "a_1", "cwd": os.path.realpath(proj), "uses": 3}]
    runonce._save(proj, rows)
    path = runonce._list_path(proj)
    before = path.read_bytes()

    def refused(*a, **k):
        raise PermissionError(13, "The process cannot access the file")

    with monkeypatch.context() as m, pytest.raises(PermissionError):
        m.setattr(os, "replace", refused)
        runonce._save(proj, [])
    assert path.read_bytes() == before and runonce._load(proj) == rows
    assert [p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")] == []


@pytest.mark.parametrize("text", ["{broken", "[]", '{"entries": 3}'])
def test_a_list_that_cannot_be_read_is_said_never_shown_as_empty(proj, text):
    """ORCH-4924: a broken list file read as an empty list, so Settings said "None yet"."""
    p = runonce._list_path(proj)
    p.unlink(missing_ok=True)
    assert runonce.listing(proj) == []  # no file yet: really none
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    with pytest.raises(Refused, match="could not be read"):
        runonce.listing(proj)
