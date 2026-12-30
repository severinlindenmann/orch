"""ORCH-4566: a failed script gets a helper check, and the card offers Fix now."""

import json
import sys
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from conftest import add_ticket, calls, runs_started

from orch_automation import cli, fixcheck, scripts
from orch_automation.loop import Scheduler
from orch_automation.runner import load_state

GOOD_DIFF = """diff --git a/setting.txt b/setting.txt
--- a/setting.txt
+++ b/setting.txt
@@ -1 +1 @@
-bad
+good
"""
CHECK = "import sys; sys.exit(0 if open('setting.txt').read().strip() == 'good' else 1)"


@pytest.fixture(autouse=True)
def allowed_list_here(tmp_path, monkeypatch):
    monkeypatch.setattr(scripts, "_allowed_path", lambda: tmp_path / "allowed.json")


@pytest.fixture(autouse=True)
def runner_in_a_thread(ws, monkeypatch):
    threads = []

    def start(root, tid, member=None):
        extra = ["--name", member] if member else []
        th = threading.Thread(
            target=cli.main, args=(["--dir", str(root), "script", "run", tid, *extra],), daemon=True
        )
        th.start()
        threads.append(th)

    monkeypatch.setattr(scripts, "_start_runner", start)
    yield
    for th in threads:
        th.join(timeout=30)


@pytest.fixture(autouse=True)
def person(monkeypatch):
    monkeypatch.setattr(scripts, "an_agent", lambda by=None: None)


def tk(ws, tid):
    return json.loads((ws / f".orch/tickets/{tid}.json").read_text())


def wait_for(cond, secs=20):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def switch_on(ws):
    p = ws / ".orch" / "config.toml"
    text = p.read_text() if p.exists() else ""
    p.write_text(text + "\n[automation]\nfix_failed_scripts = true\n")


def setup(ws, tid="t_fix00001", code=CHECK, **ext):
    (ws / "setting.txt").write_text("bad\n")
    scripts.add(ws, "copy", [sys.executable, "-c", code])
    add_ticket(
        ws,
        tid,
        ext={"automation": {"recurring": True, "cron": "*/5 * * * *", "script": "copy", **ext}},
    )
    return tid


def run_script(ws, tid):
    return cli.main(["--dir", str(ws), "script", "run", tid])


def open_q(ws, tid):
    return [q for q in tk(ws, tid).get("questions", []) if q["answer"] is None]


def answer(ws, tid, text, by="human:sam"):
    p = ws / f".orch/tickets/{tid}.json"
    t = json.loads(p.read_text())
    for q in t["questions"]:
        if q["answer"] is None:
            q["answer"], q["answered_by"] = text, by
    t["revision"] += 1
    p.write_text(json.dumps(t))


def propose(ws, tid, diff=GOOD_DIFF, fix="Set the setting to good"):
    f = ws / "proposal.diff"
    f.write_text(diff)
    return cli.main(
        [
            "--dir",
            str(ws),
            "fix",
            "propose",
            tid,
            "--script",
            "copy",
            "--cause",
            "The setting says bad",
            "--fix",
            fix,
            "--diff",
            str(f),
        ]
    )


def test_the_helper_is_told_the_file_this_run_was_stored_under(ws):
    """ORCH-5046: a second output gets a numbered name; the brief names it, not the first failure's file."""
    switch_on(ws)
    tid = setup(ws)
    files = ws / f".orch/tickets/{tid}/artifacts"
    files.mkdir(parents=True)
    (files / "copy-output.txt").write_text("an older failure")
    assert run_script(ws, tid) == 1
    (start,) = [c["args"] for c in calls(ws) if c["args"][:2] == ["run", "start"]]
    assert "Read copy-output (2).txt in this ticket's files" in start[start.index("--text") + 1]
    assert ".orch/run/logs/" in fixcheck.brief(tid, "copy", None)  # not kept: the log itself


def test_switch_off_keeps_todays_card_and_starts_no_helper(ws):
    tid = setup(ws)
    assert run_script(ws, tid) == 1
    (q,) = open_q(ws, tid)
    assert q["options"] == ["Try again", "Leave it"] and not q["facts"]
    assert runs_started(ws) == []


def test_a_failure_gets_the_card_at_once_and_one_helper_check(ws):
    switch_on(ws)
    tid = setup(ws)
    run_script(ws, tid)
    (q,) = open_q(ws, tid)
    assert q["options"] == ["Try again", "Leave it"] and q["facts"] == [fixcheck.LOOKING]
    assert runs_started(ws) == [tid]
    (start,) = [c for c in calls(ws) if c["args"][:2] == ["run", "start"]]
    brief = start["args"][start["args"].index("--text") + 1]
    assert "change nothing" in brief and f"orch automation fix propose {tid} --script copy" in brief
    # a second failure while the card is open: no second card, no second helper
    run_script(ws, tid)
    assert len(open_q(ws, tid)) == 1 and runs_started(ws) == [tid]


def test_the_repeat_waits_while_the_card_is_open(ws):
    switch_on(ws)
    tid = setup(ws)
    run_script(ws, tid)
    before = len(calls(ws))
    Scheduler(ws).tick(datetime.now(UTC) + timedelta(minutes=10))
    time.sleep(0.5)
    assert not scripts.busy(ws, tid)
    assert not [c for c in calls(ws)[before:] if c["args"][:2] == ["run", "start"]]


def test_a_repeat_kept_off_gets_no_check(ws):
    switch_on(ws)
    tid = setup(ws, check_failures=False)
    run_script(ws, tid)
    (q,) = open_q(ws, tid)
    assert not q["facts"] and runs_started(ws) == []


def test_the_proposal_replaces_the_card_with_fix_now(ws):
    switch_on(ws)
    tid = setup(ws)
    run_script(ws, tid)
    assert propose(ws, tid) == 0
    t = tk(ws, tid)
    assert t["questions"][0]["answer"].startswith("Taken back")
    (q,) = open_q(ws, tid)
    assert q["options"] == ["Fix now", "Try again", "Leave it"]
    assert "Cause: The setting says bad" in q["facts"]
    assert any(
        f.startswith("Changes: setting.txt (+1 \u22121). All of it: copy-fix.diff") for f in q["facts"]
    )
    assert len(q["facts"]) <= 4 and all(len(f) <= 200 for f in q["facts"])
    assert (ws / "setting.txt").read_text() == "bad\n"  # nothing changed before the click
    # a second proposal for the same check is refused
    assert propose(ws, tid) == 2


def test_fix_now_applies_the_change_and_runs_the_script_once(ws):
    switch_on(ws)
    tid = setup(ws)
    run_script(ws, tid)
    propose(ws, tid)
    answer(ws, tid, "Fix now")
    Scheduler(ws).tick(datetime.now(UTC))
    assert (ws / "setting.txt").read_text() == "good\n"
    assert wait_for(lambda: not scripts.busy(ws, tid) and load_state(ws)[tid]["fix"].get("after_fix") is None)
    assert open_q(ws, tid) == []


def test_fix_now_that_fails_again_gets_todays_card_without_a_new_check(ws):
    switch_on(ws)
    tid = setup(ws, code="import sys; sys.exit(1)")
    run_script(ws, tid)
    propose(ws, tid)
    answer(ws, tid, "Fix now")
    Scheduler(ws).tick(datetime.now(UTC))
    assert wait_for(lambda: open_q(ws, tid))
    (q,) = open_q(ws, tid)
    assert q["options"] == ["Try again", "Leave it"] and not q["facts"]
    assert runs_started(ws) == [tid]  # only the first check


def test_a_change_to_what_the_script_runs_needs_the_allow_again(ws):
    switch_on(ws)
    (ws / "job.sh").write_text("exit 1\n")
    tid = setup(ws)
    run_script(ws, tid)
    diff = "diff --git a/job.sh b/job.sh\n--- a/job.sh\n+++ b/job.sh\n@@ -1 +1 @@\n-exit 1\n+exit 0\n"
    propose(ws, tid, diff)
    answer(ws, tid, "Fix now")
    Scheduler(ws).tick(datetime.now(UTC))
    assert (ws / "job.sh").read_text() == "exit 0\n"
    assert scripts.command(ws, "copy") is None  # allow taken back
    (q,) = open_q(ws, tid)
    assert "allow it again" in q["text"]
    time.sleep(0.3)
    assert not scripts.busy(ws, tid)


def test_a_change_that_no_longer_fits_changes_nothing(ws):
    switch_on(ws)
    tid = setup(ws)
    run_script(ws, tid)
    propose(ws, tid)
    (ws / "setting.txt").write_text("other\n")
    answer(ws, tid, "Fix now")
    Scheduler(ws).tick(datetime.now(UTC))
    assert (ws / "setting.txt").read_text() == "other\n"
    (q,) = open_q(ws, tid)
    assert "no longer fits" in q["text"]


def test_a_helper_that_changed_the_scripts_files_gets_no_fix_now(ws):
    switch_on(ws)
    (ws / "tools").mkdir()
    (ws / "tools" / "job.py").write_text("raise SystemExit(1)\n")
    (ws / "setting.txt").write_text("bad\n")
    scripts.add(ws, "copy", [sys.executable, "tools/job.py"])
    tid = "t_fix00009"
    add_ticket(ws, tid, ext={"automation": {"recurring": True, "cron": "*/5 * * * *", "script": "copy"}})
    run_script(ws, tid)
    (ws / "tools" / "job.py").write_text("raise SystemExit(0)\n")  # the helper "fixed" it itself
    propose(ws, tid)
    (q,) = open_q(ws, tid)
    assert "Fix now" not in q["options"]
    assert any("Changed while the helper looked: tools/job.py" in f for f in q["facts"])


def test_no_proposal_in_time_says_so(ws):
    switch_on(ws)
    tid = setup(ws)
    run_script(ws, tid)
    fixcheck.timeouts(ws, datetime.now(UTC) + timedelta(minutes=31))
    (q,) = open_q(ws, tid)
    assert q["options"] == ["Try again", "Leave it"]
    assert q["facts"] == ["A helper looked for 30 minutes and found no cause."]
    assert propose(ws, tid) == 2  # too late: the check is over


def test_a_helper_that_cannot_start_leaves_todays_card_with_why(ws):
    switch_on(ws)
    (ws / "noagent").write_text("")
    tid = setup(ws)
    run_script(ws, tid)
    (q,) = open_q(ws, tid)
    assert q["facts"][0].startswith("No helper could start")


def test_at_most_three_checks_a_day(ws):
    switch_on(ws)
    tid = setup(ws)
    for _ in range(3):
        run_script(ws, tid)
        answer(ws, tid, "Leave it")
    run_script(ws, tid)
    (q,) = open_q(ws, tid)
    assert "already looked 3 times" in q["facts"][0]
    assert len(runs_started(ws)) == 3


MOVE = "diff --git a/{old} b/old.txt\nsimilarity index 100%\n{how} from {old}\n{how} to old.txt\n"


@pytest.mark.parametrize(
    "diff,words",
    [
        (GOOD_DIFF.replace("setting.txt", ".orch/config.toml"), "orch's own files"),
        (GOOD_DIFF.replace("setting.txt", ".GIT/hooks/pre-commit"), "orch's own files"),
        (GOOD_DIFF.replace("setting.txt", "../outside.txt"), "inside the workspace"),
        ("nothing here\n", "names no file|cannot read"),
        ("diff --git a/x b/x\nGIT binary patch\n", "binary"),
        ("diff --git a/job.sh b/job.sh\nold mode 100644\nnew mode 100755\n", "file modes"),
        (MOVE.format(how="rename", old=".orch/config.toml"), "never renames"),
        (MOVE.format(how="copy", old=".orch/config.toml"), "never renames"),
        (MOVE.format(how="rename", old="job.sh"), "never renames"),
        (MOVE.format(how="rename", old="job.sh").replace("rename from", "rename old"), "never renames"),
    ],
)
def test_diffs_orch_will_not_apply_are_refused(ws, diff, words):
    with pytest.raises(fixcheck.FixError, match=words):
        fixcheck.diff_files(ws, diff.encode())


def test_a_path_with_spaces_and_a_comment_line_are_read_as_git_reads_them(ws):
    (ws / "my notes.sql").write_text("-- old\nselect 1;\n")
    diff = (
        "diff --git a/my notes.sql b/my notes.sql\n--- a/my notes.sql\n+++ b/my notes.sql\n"
        "@@ -1,2 +1,2 @@\n--- old\n+-- new\n select 1;\n"
    )
    assert fixcheck.diff_files(ws, diff.encode()) == {"my notes.sql": [1, 1]}
    assert fixcheck.runs_something(ws, "requirements.txt", []) and fixcheck.runs_something(ws, "app.json", [])
    assert not fixcheck.runs_something(ws, "data/setting.txt", [])
    assert fixcheck.runs_something(ws, "my notes.sql", [])  # .sql is not plain data: the allow is asked again


def test_fix_now_chosen_by_a_helper_changes_nothing_and_asks_the_person(ws):
    switch_on(ws)
    tid = setup(ws)
    run_script(ws, tid)
    propose(ws, tid)
    answer(ws, tid, "Fix now", by="agent:helper")
    Scheduler(ws).tick(datetime.now(UTC))
    assert (ws / "setting.txt").read_text() == "bad\n"
    (q,) = open_q(ws, tid)
    assert q["options"] == ["Fix now", "Try again", "Leave it"] and q["facts"][0] == fixcheck.PERSON_ONLY
    answer(ws, tid, "Fix now")
    Scheduler(ws).tick(datetime.now(UTC))
    assert (ws / "setting.txt").read_text() == "good\n"


def test_a_settings_file_tools_read_needs_the_allow_again(ws):
    switch_on(ws)
    (ws / "package.json").write_text('{"scripts": {"x": "false"}}\n')
    tid = setup(ws)
    run_script(ws, tid)
    diff = (
        "diff --git a/package.json b/package.json\n--- a/package.json\n+++ b/package.json\n"
        '@@ -1 +1 @@\n-{"scripts": {"x": "false"}}\n+{"scripts": {"x": "true"}}\n'
    )
    propose(ws, tid, diff)
    answer(ws, tid, "Fix now")
    Scheduler(ws).tick(datetime.now(UTC))
    assert scripts.command(ws, "copy") is None
    (q,) = open_q(ws, tid)
    assert "allow it again" in q["text"]


def test_a_proposal_after_the_person_answered_is_not_used(ws):
    switch_on(ws)
    tid = setup(ws)
    run_script(ws, tid)
    answer(ws, tid, "Leave it")
    assert propose(ws, tid) == 2
    assert open_q(ws, tid) == []
    fixcheck.timeouts(ws, datetime.now(UTC) + timedelta(minutes=31))
    assert open_q(ws, tid) == []  # no late card on a card the person dealt with


def test_only_a_person_turns_it_on(ws, monkeypatch, capsys):
    monkeypatch.setattr(scripts, "an_agent", lambda by=None: "helper")
    assert cli.main(["--dir", str(ws), "fix-failed", "on"]) == 2
    assert not fixcheck.turned_on(ws)
    monkeypatch.setattr(scripts, "an_agent", lambda by=None: None)
    assert cli.main(["--dir", str(ws), "fix-failed", "on"]) == 0
    assert fixcheck.turned_on(ws)
    assert cli.main(["--dir", str(ws), "fix-failed", "off"]) == 0
    assert not fixcheck.turned_on(ws)


def test_the_page_shows_the_switch_only_with_a_script_repeat_and_it_flips(ws):
    from orch_automation import actions, view

    assert not [b for b in view.build(ws)["blocks"] if b.get("title") == "When a script fails"]
    setup(ws)
    (b,) = [b for b in view.build(ws)["blocks"] if b.get("title") == "When a script fails"]
    (row,) = b["items"]
    assert row["toggle"]["on"] is False
    assert row["toggle"]["action"]["args"] == {"verb": "fix-failed", "target": "w_workspace"}
    assert actions.act(ws, "fix-failed", "w_workspace", "human:sam")["on"] is True
    assert fixcheck.turned_on(ws)
    assert actions.act(ws, "fix-failed", "w_workspace", "human:sam")["on"] is False
    with pytest.raises(actions.Bad):
        actions.act(ws, "fix-failed", "t_fix00001", "human:sam")


def test_a_helper_edit_of_a_file_changed_already_is_seen(ws):
    import subprocess

    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], cwd=ws, check=True, capture_output=True)
    (ws / "notes.txt").write_text("one\n")
    subprocess.run([*git, "add", "notes.txt"], cwd=ws, check=True, capture_output=True)
    subprocess.run([*git, "commit", "-qm", "x"], cwd=ws, check=True, capture_output=True)
    switch_on(ws)
    (ws / "notes.txt").write_text("two\n")  # changed already before the check
    tid = setup(ws)
    run_script(ws, tid)
    (ws / "notes.txt").write_text("three\n")  # the helper changed it again: git status looks the same
    propose(ws, tid)
    (q,) = open_q(ws, tid)
    assert "Fix now" not in q["options"]
    assert any("files of this workspace" in f for f in q["facts"])


@pytest.mark.skipif(sys.platform == "win32", reason="the planted programs are sh one-liners")
def test_git_in_the_workspace_runs_no_program_from_its_config(ws, tmp_path):
    """ORCH-5173: .git/config is a file a helper can write; what it names must not run in the automation."""
    import subprocess

    def git(*a):
        subprocess.run(
            ["git", "-c", "user.email=t@t", "-c", "user.name=t", *a], cwd=ws, check=True, capture_output=True
        )

    git("init", "-q")
    (ws / "notes.txt").write_text("one\n")
    (ws / ".gitattributes").write_text("*.txt filter=f diff=d\n")
    git("add", "notes.txt", ".gitattributes")
    git("commit", "-qm", "x")
    ran = tmp_path / "ran"
    git("config", "core.fsmonitor", f"echo monitor >> '{ran}'; false")
    git("config", "filter.f.clean", f"echo filter >> '{ran}'; cat")
    git("config", "diff.d.textconv", f"echo textconv >> '{ran}'; cat")
    git("config", "diff.external", f"echo external >> '{ran}'")
    git("status")  # the plant works: plain git runs it
    assert ran.exists()
    ran.unlink()
    (ws / "notes.txt").write_text("two\n")
    one = fixcheck._git_state(ws)
    (ws / "notes.txt").write_text("three\n")
    assert one and fixcheck._git_state(ws) not in (None, one)  # and an edit is still seen
    (ws / "notes.txt").write_text("one\n")
    diff = (
        b"diff --git a/notes.txt b/notes.txt\n--- a/notes.txt\n+++ b/notes.txt\n@@ -1 +1 @@\n-one\n+fixed\n"
    )
    done = fixcheck._git(ws, "apply", "-p1", data=diff)
    assert done.returncode == 0, done.stderr
    assert (ws / "notes.txt").read_text() == "fixed\n"
    assert not ran.exists(), ran.read_text()


@pytest.mark.skipif(sys.platform == "win32", reason="the planted program is an sh one-liner")
def test_a_submodules_own_filter_does_not_run_and_its_edit_is_seen(ws, tmp_path):
    import subprocess

    def git(at, *a):
        who = ["-c", "user.email=t@t", "-c", "user.name=t", "-c", "protocol.file.allow=always"]
        subprocess.run(["git", *who, *a], cwd=at, check=True, capture_output=True)

    lib, ran = tmp_path / "lib", tmp_path / "ran"
    lib.mkdir()
    (lib / "a.txt").write_text("one\n")
    (lib / ".gitattributes").write_text("*.txt filter=f\n")
    for at, *a in ((lib, "init", "-q"), (lib, "add", "."), (lib, "commit", "-qm", "x"), (ws, "init", "-q")):
        git(at, *a)
    git(ws, "submodule", "add", "-q", str(lib), "sub")
    git(ws, "commit", "-qm", "x")
    git(ws / "sub", "config", "filter.f.clean", f"echo filter >> '{ran}'; cat")
    (ws / "sub" / "a.txt").write_text("two\n")
    one = fixcheck._git_state(ws)
    (ws / "sub" / "a.txt").write_text("six\n")  # the same size: git has to read it, through the filter
    assert one and fixcheck._git_state(ws) not in (None, one)
    assert not ran.exists(), ran.read_text()
    git(ws, "status")  # the plant works: plain git runs it
    assert ran.exists()
    ran.unlink()
    git(ws / "sub", "commit", "-qam", "y")  # `diff.submodule=diff` would run git diff inside the submodule
    ran.unlink(missing_ok=True)
    git(ws, "config", "diff.submodule", "diff")
    git(ws / "sub", "config", "diff.external", f"echo external >> '{ran}'")
    assert fixcheck._git_state(ws)
    assert not ran.exists(), ran.read_text()
    (ws / "sub").rename(tmp_path / "moved")
    (ws / "sub").symlink_to(ws)  # a link back to the workspace: looked at once, not for ever
    assert fixcheck._git_state(ws)


def test_a_shallow_clone_still_shows_a_helpers_edit(ws):
    import subprocess

    subprocess.run(["git", "init", "-q"], cwd=ws, check=True, capture_output=True)
    (ws / ".git" / "shallow").write_text("")
    one = fixcheck._git_state(ws)
    (ws / "new.txt").write_text("x\n")
    assert one and fixcheck._git_state(ws) not in (None, one)


def test_a_diff_from_the_mac_makes_no_card(ws):
    """mac.md §2.1: the card names what is in the diff and goes to the phone."""
    from orch import macheld

    switch_on(ws)
    tid = setup(ws)
    run_script(ws, tid)
    before = open_q(ws, tid)
    macheld.add(ws, GOOD_DIFF.encode())
    assert propose(ws, tid) != 0
    assert open_q(ws, tid) == before


def test_a_diff_that_moves_the_scripts_own_file_gets_no_card(ws):
    """ORCH-4850: git's list names only the new file, so the card would show a harmless name."""
    switch_on(ws)
    (ws / "job.sh").write_text("exit 1\n")
    tid = setup(ws)
    run_script(ws, tid)
    assert propose(ws, tid, MOVE.format(how="rename", old="job.sh")) == 2
    (q,) = open_q(ws, tid)
    assert "Fix now" not in q["options"] and (ws / "job.sh").exists()


def test_a_file_someone_else_changed_is_not_blamed_on_the_helper(ws):
    import subprocess

    subprocess.run(["git", "init", "-q"], cwd=ws, check=True, capture_output=True)
    git = ["git", "-c", "user.email=t@t", "-c", "user.name=t"]
    subprocess.run([*git, "commit", "-qm", "x", "--allow-empty"], cwd=ws, check=True, capture_output=True)
    switch_on(ws)
    tid = setup(ws)
    run_script(ws, tid)
    (ws / "notes.txt").write_text("the person wrote this\n")
    propose(ws, tid)
    (q,) = open_q(ws, tid)
    assert "Fix now" not in q["options"]
    assert not any("helper changed" in f.lower() for f in q["facts"])
    assert (
        "Changed while the helper looked: files of this workspace. So Fix now is not offered." in q["facts"]
    )


JOB_DIFF = "diff --git a/job.sh b/job.sh\n--- a/job.sh\n+++ b/job.sh\n@@ -1 +1 @@\n-exit 1\n+exit 0\n"


def allow_taken_back(ws):
    """Fix now changed a file the script runs: its allow is taken back and a card asks for it again."""
    switch_on(ws)
    (ws / "job.sh").write_text("exit 1\n")
    tid = setup(ws, code="import sys; sys.exit(0 if open('job.sh').read().strip() == 'exit 0' else 1)")
    run_script(ws, tid)
    propose(ws, tid, JOB_DIFF)
    answer(ws, tid, "Fix now")
    Scheduler(ws).tick(datetime.now(UTC))
    assert scripts.command(ws, "copy") is None and len(open_q(ws, tid)) == 1
    return tid


def allow_on_page(ws, tid):
    from orch_automation import actions

    actions.act(ws, "allow-script", tid, "human:sam", scripts.key(ws, "copy", scripts.load(ws)["copy"]))


def script_starts(ws, monkeypatch):
    started = []
    monkeypatch.setattr(scripts, "_start_runner", lambda root, tid, member=None: started.append(tid))
    return started


def test_allow_this_script_settles_the_card_and_the_repeat_goes_on(ws, monkeypatch):
    """ORCH-5424: the card says to allow the script; doing exactly that is the whole answer."""
    tid = allow_taken_back(ws)
    started = script_starts(ws, monkeypatch)
    Scheduler(ws).tick(datetime.now(UTC) + timedelta(minutes=10))
    assert started == [] and len(open_q(ws, tid)) == 1  # not allowed yet: it waits, with its card
    allow_on_page(ws, tid)
    assert open_q(ws, tid) == []
    assert tk(ws, tid)["questions"][-1]["answer"] == "Taken back: " + fixcheck.ALLOWED
    Scheduler(ws).tick(datetime.now(UTC) + timedelta(minutes=20))
    assert started == [tid]


def test_an_allow_given_in_the_terminal_settles_the_card_too(ws, monkeypatch):
    tid = allow_taken_back(ws)
    started = script_starts(ws, monkeypatch)
    key = scripts.key(ws, "copy", scripts.load(ws)["copy"])
    assert cli.main(["--dir", str(ws), "script", "allow", "copy", "--expect", key, "--by", "human:sam"]) == 0
    assert open_q(ws, tid) == []
    Scheduler(ws).tick(datetime.now(UTC) + timedelta(minutes=10))
    assert started == [tid]


def test_a_card_left_from_before_is_settled_on_the_next_pass(ws, monkeypatch):
    tid = allow_taken_back(ws)
    started = script_starts(ws, monkeypatch)
    scripts.allow(ws, "copy", scripts.key(ws, "copy", scripts.load(ws)["copy"]))  # an older orch: card stays
    assert len(open_q(ws, tid)) == 1
    Scheduler(ws).tick(datetime.now(UTC) + timedelta(minutes=10))
    assert open_q(ws, tid) == [] and started == [tid]


def test_try_again_before_the_allow_does_not_hold_the_repeat_after_it(ws, monkeypatch):
    tid = allow_taken_back(ws)
    started = script_starts(ws, monkeypatch)
    answer(ws, tid, "Try again")
    Scheduler(ws).tick(datetime.now(UTC))
    (q,) = open_q(ws, tid)
    assert "not allowed on this computer yet" in q["text"]
    allow_on_page(ws, tid)
    assert open_q(ws, tid) == []
    Scheduler(ws).tick(datetime.now(UTC) + timedelta(minutes=10))
    assert started == [tid]


def test_allowing_a_script_leaves_a_card_about_something_else(ws):
    switch_on(ws)
    tid = setup(ws)
    run_script(ws, tid)
    propose(ws, tid)
    before = open_q(ws, tid)
    allow_on_page(ws, tid)
    Scheduler(ws).tick(datetime.now(UTC))
    assert open_q(ws, tid) == before


def in_line(ws, tid, **item):
    """What core keeps for a start that waits (.orch/run/pending): the brief, not read by a helper yet."""
    d = ws / ".orch" / "run" / "pending"
    d.mkdir(parents=True, exist_ok=True)
    (start,) = [c["args"] for c in calls(ws) if c["args"][:2] == ["run", "start"]]
    row = {"id": "p_line000001", "text": start[start.index("--text") + 1], "via": "slots", **item}
    (d / f"{tid}.jsonl").write_text(json.dumps(row) + "\n")


def stamp(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_the_time_of_a_check_that_waits_in_line_counts_from_its_real_start(ws):
    """ORCH-5424: no helper was free, so none looked; the one that starts later may still propose."""
    switch_on(ws)
    tid = setup(ws)
    (ws / f"lined-{tid}").write_text("")
    run_script(ws, tid)
    in_line(ws, tid)
    now = datetime.now(UTC)
    first = open_q(ws, tid)
    fixcheck.timeouts(ws, now + timedelta(hours=5))
    assert open_q(ws, tid) == first and first[0]["facts"] == [fixcheck.LOOKING]
    in_line(ws, tid, delivered_at=stamp(now + timedelta(hours=5)))  # a helper is free: it starts
    fixcheck.timeouts(ws, now + timedelta(hours=5, minutes=29))
    assert open_q(ws, tid) == first
    assert propose(ws, tid) == 0
    (q,) = open_q(ws, tid)
    assert q["options"][0] == "Fix now"


def test_a_check_that_started_late_and_found_nothing_says_so_after_its_own_30_minutes(ws):
    switch_on(ws)
    tid = setup(ws)
    (ws / f"lined-{tid}").write_text("")
    run_script(ws, tid)
    now = datetime.now(UTC)
    in_line(ws, tid, delivered_at=stamp(now + timedelta(hours=5)))
    fixcheck.timeouts(ws, now + timedelta(hours=5, minutes=31))
    (q,) = open_q(ws, tid)
    assert q["facts"] == ["A helper looked for 30 minutes and found no cause."]


def test_a_waiting_start_that_will_never_come_says_no_helper_was_free(ws):
    switch_on(ws)
    tid = setup(ws)
    (ws / f"busy-{tid}").write_text("")
    run_script(ws, tid)
    now = datetime.now(UTC)
    in_line(ws, tid, via=None)  # the note waits for the run that is on the ticket now
    fixcheck.timeouts(ws, now + timedelta(minutes=31))
    assert open_q(ws, tid)[0]["facts"] == [fixcheck.LOOKING]
    (ws / f"ended-{tid}").write_text("")  # that run ended without reading it: nothing starts one for it
    fixcheck.timeouts(ws, now + timedelta(minutes=32))
    (q,) = open_q(ws, tid)
    assert q["facts"] == [fixcheck.NONE_FREE]


def test_a_start_taken_out_of_the_line_says_no_helper_was_free(ws):
    switch_on(ws)
    tid = setup(ws)
    (ws / f"lined-{tid}").write_text("")
    run_script(ws, tid)
    fixcheck.timeouts(ws, datetime.now(UTC) + timedelta(minutes=31))
    (q,) = open_q(ws, tid)
    assert q["facts"] == [fixcheck.NONE_FREE]


def test_a_script_changed_after_its_allow_goes_on_once_it_is_allowed(ws, monkeypatch):
    """ORCH-6729: no helper ever checked it, so the allow did not settle its card and the repeat stood still."""
    switch_on(ws)
    tid = setup(ws)
    scripts.revoke(ws, "copy")  # what a changed command comes to: not allowed here
    started = script_starts(ws, monkeypatch)
    now = datetime.now(UTC)
    Scheduler(ws).tick(now + timedelta(minutes=10))
    (q,) = open_q(ws, tid)
    assert "not allowed on this computer yet" in q["text"] and started == []
    allow_on_page(ws, tid)
    assert open_q(ws, tid) == []
    Scheduler(ws).tick(now + timedelta(minutes=20))
    assert started == [tid]


def test_a_repeat_held_by_its_question_promises_no_next_run(ws, monkeypatch):
    """ORCH-6729: "Next run in 1 min" stood there for 30 minutes."""
    from orch_automation import service
    from orch_automation.view import build

    monkeypatch.setattr(service, "running_pid", lambda root, clean=False: 1)

    def shown():
        s = cli._role_schedule(ws, tk(ws, tid))
        (table,) = [b for b in build(ws)["blocks"] if b.get("title") == "Repeating"]
        return s["asks"], len(s["next"]), table["rows"][0]["cells"]["next"] == "After your answer"

    switch_on(ws)
    tid = setup(ws)
    assert shown() == (False, 3, False)
    run_script(ws, tid)
    assert len(open_q(ws, tid)) == 1 and shown() == (True, 0, True)
    fixcheck.set_switch(ws, False)  # off: the card holds nothing, the next run comes
    assert shown() == (False, 3, False)
